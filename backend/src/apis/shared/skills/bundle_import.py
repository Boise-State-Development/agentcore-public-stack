"""Read an agentskills.io bundle out of a zip archive (docs/specs/skill-bundle-import.md).

One parser for both sources: a ``.zip`` a user uploads and the archive GitHub
serves for a repository. It is pure (bytes in, a :class:`ParsedBundle` out) and
does no I/O beyond reading the archive in memory, so app-api runs it in a worker
thread and the tests drive it without AWS.

Security bounds refuse the whole archive (:class:`BundleImportError`); content
rules skip one file and say why (spec D6). Nothing here decides access: the
caller has already resolved the owned skill, and every write still goes through
``SkillBundleFiles`` (its filename rule, type allowlist and field-set check are
reused here so the preview reports exactly what a write would refuse).
"""

from __future__ import annotations

import difflib
import hashlib
import io
import json
import posixpath
import re
import stat
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from apis.shared.extraction.field_sets import validate_field_set_upload
from apis.shared.workflows.field_set_refs import field_sets_in_files
from apis.shared.workflows.format import validate_workflow_upload
from apis.shared.skills.bundle import KIND_DIRS
from apis.shared.skills.bundle_files import (
    MAX_RESOURCE_BYTES,
    MAX_RESOURCES_PER_SKILL,
    SkillBundleFiles,
)
from apis.shared.skills.models import (
    SKILL_DESCRIPTION_MAX_LENGTH,
    SKILL_INSTRUCTIONS_MAX_BYTES,
    SkillDefinition,
)
from apis.shared.skills.skill_md import (
    MAX_FRONTMATTER_NODES,
    Diagnostic,
    SkillMdError,
    unsafe_character_problem,
)
from apis.shared.skills.skill_md import parse_skill_md as _parse_skill_md
from apis.shared.skills.resource_paths import MAX_PATH_SEGMENTS
from apis.shared.skills.resource_store import compute_content_hash
from apis.shared.skills.resource_types import (
    SkillResourceTypeError,
    is_text_content_type,
    resolve_upload_content_type,
)

# Bounds (spec §5). The archive caps are the caller's (an upload and a GitHub
# download differ); these apply to what is inside.
MAX_UPLOAD_ARCHIVE_BYTES = 10 * 1024 * 1024
MAX_GITHUB_ARCHIVE_BYTES = 25 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 5_000
# SKILL.md becomes the row's ``instructions``, which shares a 400 KB DynamoDB
# item with the manifest: the same cap as every other write of instructions.
MAX_SKILL_MD_BYTES = SKILL_INSTRUCTIONS_MAX_BYTES
MAX_IMPORT_TOTAL_BYTES = 20 * 1024 * 1024
MAX_DISPLAY_NAME_LENGTH = 100

SKILL_MD = "SKILL.md"
# A zipped skill linked by URL (GitHub's file view). ``.skill`` is Claude's
# packaged-skill extension, which is a zip.
ARCHIVE_FILE_SUFFIXES = (".zip", ".skill")

# First directory → kind. ``reference/`` (singular) is common in the wild
# (anthropics/skills' mcp-builder uses it).
_KIND_BY_DIR = {
    "references": "reference",
    "reference": "reference",
    "scripts": "script",
    "assets": "asset",
}

# Frontmatter keys the projection owns (mirrors ``bundle._RESERVED_METADATA_KEYS``).
_RESERVED_KEYS = frozenset({"name", "description", "allowed-tools", "instructions"})

_DRIVE_LETTER = re.compile(r"^[A-Za-z]:")
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_ZIP_ENCRYPTED_FLAG = 0x1
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

FILE_STATUSES = ("added", "changed", "unchanged", "removed", "skipped")


class BundleImportError(ValueError):
    """The archive cannot be imported at all (400). The message is shown as is."""


@dataclass(frozen=True)
class BundleFile:
    """One file the import would write."""

    path: str  # relative to the bundle root, as the author wrote it
    filename: str  # the manifest name (§4): the last segment of resource_path
    kind: str
    content: bytes
    content_type: str
    content_hash: str
    # Where it is stored below its kind directory (``legal/nda.md``); equals
    # ``filename`` for a file at the top of its directory.
    resource_path: str = ""

    def __post_init__(self) -> None:
        if not self.resource_path:
            object.__setattr__(self, "resource_path", self.filename)

    @property
    def size(self) -> int:
        return len(self.content)


@dataclass(frozen=True)
class SkippedFile:
    """One file the import leaves out, and why."""

    path: str
    reason: str
    size: int = 0


@dataclass
class ParsedBundle:
    """A bundle read out of an archive, ready to diff or write."""

    root: str
    name: str
    display_name: str
    description: str
    instructions: str
    allowed_tools: List[str]
    skill_metadata: Dict[str, Any]
    files: List[BundleFile]
    skipped: List[SkippedFile]
    commit_sha: Optional[str] = None
    bundle_hash: str = ""
    # The SKILL.md frontmatter as parsed, and the parser's own notes, for the
    # preview's diagnostics. Neither is written; the hash ignores both.
    frontmatter: Dict[str, Any] = field(default_factory=dict)
    parse_diagnostics: List[Diagnostic] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.bundle_hash:
            self.bundle_hash = _bundle_hash(self)


@dataclass
class BundleLoad:
    """What reading an archive found: one bundle, or the skills to choose from."""

    bundle: Optional[ParsedBundle] = None
    candidates: List[str] = field(default_factory=list)
    commit_sha: Optional[str] = None


@dataclass(frozen=True)
class FileChange:
    path: str
    status: str
    filename: Optional[str] = None
    kind: Optional[str] = None
    size: int = 0
    reason: Optional[str] = None


@dataclass(frozen=True)
class FieldChanges:
    description: bool
    instructions: bool
    allowed_tools: bool
    skill_metadata: bool


# =============================================================================
# Reading the archive
# =============================================================================


def load_bundle(data: bytes, *, path: Optional[str] = None) -> BundleLoad:
    """Read ``data`` (a zip) and return the bundle at ``path``.

    ``path`` is the bundle's directory inside the archive, after the single
    top-level folder is stripped (for GitHub, a path in the repository). Without
    one, an archive holding exactly one ``SKILL.md`` imports it; one holding
    several returns their directories as ``candidates`` and no bundle.

    Raises:
        BundleImportError: The archive is not a zip, breaks a security bound, has
            no ``SKILL.md`` where asked, or the bundle breaks a size bound.
    """
    archive, entries, commit_sha = _open_archive(data)
    with archive:
        skill_dirs = sorted(
            {posixpath.dirname(name) for name, _ in entries if posixpath.basename(name) == SKILL_MD}
        )
        root = _choose_root(skill_dirs, path)
        if root is None:
            return BundleLoad(candidates=skill_dirs, commit_sha=commit_sha)

        bundle = _read_bundle(archive, entries, root)
        bundle.commit_sha = commit_sha
        return BundleLoad(bundle=bundle, commit_sha=commit_sha)


def is_archive_path(path: Optional[str]) -> bool:
    """True when ``path`` names a zipped skill (``….zip`` or ``….skill``), not a folder."""
    return (path or "").lower().endswith(ARCHIVE_FILE_SUFFIXES)


def load_nested_bundle(
    data: bytes, *, member: str, path: Optional[str] = None
) -> BundleLoad:
    """Read the zipped skill at ``member`` inside ``data``, then its bundle at ``path``.

    For a GitHub URL that links a ``.zip`` or ``.skill`` file in a repository:
    ``data`` is the repository's archive and ``member`` the file's path in it
    (after the top folder is stripped). The inner archive is held to the upload
    cap, since it is what a user would otherwise upload, and goes through
    :func:`load_bundle` with every bound. The commit SHA is the repository's.

    Raises:
        BundleImportError: No such file, it is too large, or :func:`load_bundle`
            refuses it.
    """
    wanted = normalize_bundle_path(member)
    archive, entries, commit_sha = _open_archive(data)
    with archive:
        info = next((i for name, i in entries if name == wanted), None)
        if info is None:
            raise BundleImportError(f"No file at '{wanted}'.")
        inner = _read_bounded(archive, info, MAX_UPLOAD_ARCHIVE_BYTES)
    if inner is None:
        raise BundleImportError(
            f"'{posixpath.basename(wanted)}' is larger than "
            f"{MAX_UPLOAD_ARCHIVE_BYTES // (1024 * 1024)} MiB."
        )
    try:
        load = load_bundle(inner, path=path)
    except BundleImportError as exc:
        raise BundleImportError(f"{posixpath.basename(wanted)}: {exc}") from None
    load.commit_sha = commit_sha
    if load.bundle is not None:
        load.bundle.commit_sha = commit_sha
    return load


def _open_archive(
    data: bytes,
) -> Tuple[zipfile.ZipFile, List[Tuple[str, zipfile.ZipInfo]], Optional[str]]:
    """Open ``data``, check every entry, and list its files below the top folder.

    The caller closes the archive. Returns it, its non-ignored file entries with
    the single wrapping folder stripped, and the commit SHA from its comment.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise BundleImportError("That file is not a valid .zip archive.") from None
    try:
        infos = archive.infolist()
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise BundleImportError(
                f"The archive has {len(infos):,} entries; the limit is "
                f"{MAX_ARCHIVE_ENTRIES:,}. Import a smaller archive or a path "
                "inside the repository."
            )
        for info in infos:
            _check_entry(info)
    except BaseException:
        archive.close()
        raise

    comment = archive.comment.decode("ascii", errors="ignore").strip()
    commit_sha = comment if _SHA_RE.match(comment) else None
    entries = _strip_top_folder([(info.filename, info) for info in infos if not info.is_dir()])
    entries = [(name, info) for name, info in entries if not _is_ignored(name)]
    return archive, entries, commit_sha


def normalize_bundle_path(path: Optional[str]) -> str:
    """``/skills/pdf/SKILL.md`` → ``skills/pdf``; refuses traversal."""
    cleaned = (path or "").strip().strip("/")
    if cleaned == SKILL_MD or cleaned.endswith("/" + SKILL_MD):
        cleaned = posixpath.dirname(cleaned)
    if not cleaned:
        return ""
    if "\\" in cleaned or "\x00" in cleaned or any(
        seg in ("", ".", "..") for seg in cleaned.split("/")
    ):
        raise BundleImportError(f"'{path}' is not a valid path inside the archive.")
    return cleaned


def _check_entry(info: zipfile.ZipInfo) -> None:
    """Refuse an entry no well-formed bundle has (spec D6)."""
    name = info.filename
    if (
        not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or _DRIVE_LETTER.match(name)
        or ".." in name.split("/")
    ):
        raise BundleImportError(
            "The archive contains an unsafe path and was not imported."
        )
    if info.flag_bits & _ZIP_ENCRYPTED_FLAG:
        raise BundleImportError(
            "The archive contains encrypted files, which cannot be imported."
        )


def _strip_top_folder(
    entries: List[Tuple[str, zipfile.ZipInfo]],
) -> List[Tuple[str, zipfile.ZipInfo]]:
    """Drop one folder that wraps everything (GitHub's ``repo-ref/``, zip tools')."""
    if not entries:
        return entries
    firsts = {name.split("/", 1)[0] for name, _ in entries}
    if len(firsts) == 1 and all("/" in name for name, _ in entries):
        prefix = next(iter(firsts)) + "/"
        return [(name[len(prefix):], info) for name, info in entries]
    return entries


def _is_ignored(name: str) -> bool:
    return any(seg.startswith(".") or seg == "__MACOSX" for seg in name.split("/"))


# How many skill folders the "No SKILL.md at …" message names before "and N more".
_MAX_NAMED_SKILL_DIRS = 10


def _largest_folders_hint(files: List["BundleFile"]) -> str:
    """`` Most are in csharp/ (12), go/ (9).`` — where an over-the-cap bundle's files are.

    Counted by the file's first folder in the bundle, so the author can see which
    part to leave out. Empty when every file is at the top level.
    """
    counts: Dict[str, int] = {}
    for f in files:
        head, sep, _ = f.path.partition("/")
        if sep:
            counts[head] = counts.get(head, 0) + 1
    if not counts:
        return ""
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    return " Most are in " + ", ".join(f"{name}/ ({n})" for name, n in ranked) + "."


def _choose_root(skill_dirs: List[str], path: Optional[str]) -> Optional[str]:
    """The bundle root: ``path`` when given (``""`` is the top level), else the only one."""
    if path is not None:
        wanted = normalize_bundle_path(path)
        if wanted in skill_dirs:
            return wanted
        hint = ""
        if skill_dirs:
            shown = ", ".join(d or "(top level)" for d in skill_dirs[:_MAX_NAMED_SKILL_DIRS])
            extra = len(skill_dirs) - _MAX_NAMED_SKILL_DIRS
            if extra > 0:
                shown += f" and {extra} more"
            hint = f" Skills found: {shown}."
        raise BundleImportError(f"No SKILL.md at '{wanted or '/'}'.{hint}")
    if not skill_dirs:
        raise BundleImportError(
            "No SKILL.md found. A skill bundle needs a SKILL.md at its top level."
        )
    if len(skill_dirs) == 1:
        return skill_dirs[0]
    return None


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _read_bounded(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> Optional[bytes]:
    """The entry's bytes, or ``None`` past ``limit`` — whatever its header claims."""
    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    return None if len(data) > limit else data


def _read_bundle(
    archive: zipfile.ZipFile,
    entries: List[Tuple[str, zipfile.ZipInfo]],
    root: str,
) -> ParsedBundle:
    prefix = f"{root}/" if root else ""
    members = [(name[len(prefix):], info) for name, info in entries if name.startswith(prefix)]

    skill_md_info = next(info for rel, info in members if rel == SKILL_MD)
    raw = _read_bounded(archive, skill_md_info, MAX_SKILL_MD_BYTES)
    if raw is None:
        raise BundleImportError(
            f"SKILL.md is larger than {MAX_SKILL_MD_BYTES // 1024} KiB."
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BundleImportError("SKILL.md is not UTF-8 text.") from None
    try:
        parsed = _parse_skill_md(text)
    except SkillMdError as exc:
        raise BundleImportError(str(exc)) from None
    frontmatter, instructions = parsed.frontmatter, parsed.body
    parse_diagnostics = parsed.diagnostics

    skipped: List[SkippedFile] = []
    planned: List[Tuple[str, str, List[str], str, zipfile.ZipInfo]] = []
    for rel, info in sorted(members, key=lambda m: m[0]):
        if rel == SKILL_MD:
            continue
        if posixpath.basename(rel) == SKILL_MD:
            skipped.append(SkippedFile(rel, "another skill's SKILL.md", info.file_size))
            continue
        if _is_symlink(info):
            skipped.append(SkippedFile(rel, "symbolic link", 0))
            continue
        try:
            content_type = resolve_upload_content_type(posixpath.basename(rel))
        except SkillResourceTypeError:
            ext = posixpath.splitext(rel)[1] or "no extension"
            skipped.append(SkippedFile(rel, f"file type not allowed ({ext})", info.file_size))
            continue
        segments = rel.split("/")
        kind = _KIND_BY_DIR.get(segments[0]) if len(segments) > 1 else None
        sub = segments[1:] if kind else segments
        if kind is None:
            kind = "reference" if is_text_content_type(content_type) else "asset"
        planned.append((rel, kind, sub, content_type, info))

    files = _name_and_read(archive, planned, skipped)

    if len(files) > MAX_RESOURCES_PER_SKILL:
        raise BundleImportError(
            f"This skill has {len(files)} files to import; a skill holds at most "
            f"{MAX_RESOURCES_PER_SKILL}.{_largest_folders_hint(files)} Upload a .zip "
            "of the skill without the files it can do without."
        )
    total = sum(f.size for f in files)
    if total > MAX_IMPORT_TOTAL_BYTES:
        raise BundleImportError(
            f"This skill's files add up to {total // (1024 * 1024)} MiB; the limit "
            f"is {MAX_IMPORT_TOTAL_BYTES // (1024 * 1024)} MiB."
        )

    fields = skill_fields_from_frontmatter(
        frontmatter, instructions, fallback_name=posixpath.basename(root)
    )
    description = fields.description
    if not description:
        raise BundleImportError(
            "SKILL.md has no description in its frontmatter. The description is "
            "the line the agent reads when deciding whether to use the skill."
        )
    if len(description) > SKILL_DESCRIPTION_MAX_LENGTH:
        raise BundleImportError(
            f"SKILL.md's description is {len(description)} characters; the limit "
            f"is {SKILL_DESCRIPTION_MAX_LENGTH}."
        )
    for label, value in (
        ("SKILL.md's description", description),
        ("SKILL.md's name", fields.display_name),
    ):
        unsafe = unsafe_character_problem(label, value)
        if unsafe:
            raise BundleImportError(unsafe[0].upper() + unsafe[1:] + ".")

    return ParsedBundle(
        root=root,
        name=fields.name,
        display_name=fields.display_name,
        description=description,
        instructions=fields.instructions,
        allowed_tools=fields.allowed_tools,
        skill_metadata=fields.skill_metadata,
        files=sorted(files, key=lambda f: (f.filename, f.resource_path)),
        skipped=skipped,
        frontmatter=frontmatter,
        parse_diagnostics=list(parse_diagnostics),
    )


def _name_and_read(
    archive: zipfile.ZipFile,
    planned: List[Tuple[str, str, List[str], str, zipfile.ZipInfo]],
    skipped: List[SkippedFile],
) -> List[BundleFile]:
    """Pick each file's manifest path (§4), then read it within bounds.

    A file keeps its place below its kind directory (``references/legal/nda.md``
    is stored at ``legal/nda.md``), each segment cleaned by the manifest's
    filename rule as a flat name always was. A path deeper than
    :data:`MAX_PATH_SEGMENTS`, one with a segment that cannot be made to fit, or
    one already taken (paths are unique across kinds) is skipped with the reason.
    ``planned`` is in archive order, so which of two same-path files is kept is
    deterministic: the first.
    """
    files: List[BundleFile] = []
    taken: Dict[str, str] = {}
    for rel, kind, sub, content_type, info in planned:
        if len(sub) > MAX_PATH_SEGMENTS:
            skipped.append(
                SkippedFile(
                    rel,
                    f"more than {MAX_PATH_SEGMENTS} folders deep inside {KIND_DIRS[kind]}/",
                    info.file_size,
                )
            )
            continue
        segments = [_flat_name(seg) for seg in sub]
        if any(seg is None for seg in segments):
            skipped.append(SkippedFile(rel, "name is not allowed", info.file_size))
            continue
        resource_path = "/".join(segments)  # type: ignore[arg-type]
        if resource_path in taken:
            skipped.append(
                SkippedFile(
                    rel,
                    f"same path as '{taken[resource_path]}' "
                    f"({KIND_DIRS[kind]}/{resource_path}); a skill holds one file per path",
                    info.file_size,
                )
            )
            continue
        filename = segments[-1]  # type: ignore[assignment]
        if info.file_size > MAX_RESOURCE_BYTES:
            skipped.append(SkippedFile(rel, "larger than 1 MiB", info.file_size))
            continue
        content = _read_bounded(archive, info, MAX_RESOURCE_BYTES)
        if content is None:
            skipped.append(SkippedFile(rel, "larger than 1 MiB", info.file_size))
            continue
        if not content:
            skipped.append(SkippedFile(rel, "empty file", 0))
            continue
        if kind == "reference" and len(segments) == 1:
            # Only a top-level reference is read as a field set or a workflow.
            try:
                validate_field_set_upload(filename, content)
            except ValueError as e:
                skipped.append(SkippedFile(rel, f"invalid field set: {e}", len(content)))
                continue
            try:
                validate_workflow_upload(filename, content)
            except ValueError as e:
                skipped.append(SkippedFile(rel, f"invalid workflow: {e}", len(content)))
                continue
        taken[resource_path] = rel
        files.append(
            BundleFile(
                path=rel,
                filename=filename,
                kind=kind,
                content=content,
                content_type=content_type,
                content_hash=compute_content_hash(content),
                resource_path=resource_path,
            )
        )
    return _with_checked_checklists(files, skipped)


def _with_checked_checklists(files: List[BundleFile], skipped: List[SkippedFile]) -> List[BundleFile]:
    """Skip a workflow whose checklist step names a field set the import doesn't hold (§22.3).

    An import replaces the skill's files, so the sets a checklist step may run are the import's
    own. Checked once every file is read, since a workflow may come before its sets in the archive.
    """
    sets = field_sets_in_files(files)
    kept: List[BundleFile] = []
    for f in files:
        if f.kind == "reference" and "/" not in (f.resource_path or f.filename):
            try:
                validate_workflow_upload(f.filename, f.content, field_sets=sets)
            except ValueError as e:
                skipped.append(SkippedFile(f.path, f"invalid workflow: {e}", len(f.content)))
                continue
        kept.append(f)
    return kept


def _flat_name(candidate: str) -> Optional[str]:
    """One segment if it passes the manifest's filename rule, else a cleaned form."""
    for name in (candidate, _UNSAFE_NAME_CHARS.sub("_", candidate).lstrip("._-")):
        try:
            SkillBundleFiles.validate_filename(name)
        except ValueError:
            continue
        return name
    return None


# =============================================================================
# SKILL.md
# =============================================================================


def parse_skill_md(text: str) -> Tuple[Dict[str, Any], str]:
    """Split a SKILL.md into its YAML frontmatter and its body.

    A thin wrapper over :func:`apis.shared.skills.skill_md.parse_skill_md`. No
    frontmatter means an empty mapping and the whole text as the body.

    Raises:
        BundleImportError: The frontmatter cannot be read (not valid YAML, not a
            mapping, over a size, node or depth bound, or uses an alias).
    """
    try:
        parsed = _parse_skill_md(text)
    except SkillMdError as exc:
        raise BundleImportError(str(exc)) from None
    return parsed.frontmatter, parsed.body


@dataclass(frozen=True)
class SkillMdFields:
    """The skill fields a ``SKILL.md`` maps to, before any rule is applied."""

    name: str
    display_name: str
    description: str
    instructions: str
    allowed_tools: List[str]
    skill_metadata: Dict[str, Any]


def skill_fields_from_frontmatter(
    frontmatter: Dict[str, Any], body: str, *, fallback_name: str = ""
) -> SkillMdFields:
    """The one mapping from a parsed ``SKILL.md`` to a skill's fields.

    Bundle import and the single-file parse endpoints both use it, so a
    ``SKILL.md`` fills the same fields whichever way it arrives. ``name`` falls
    back to ``fallback_name`` (a bundle's directory). ``allowed-tools`` becomes a
    list of names; every key the row does not own (``license``,
    ``compatibility``, ``metadata`` and anything else) is kept in
    ``skill_metadata``, nested values intact. It checks nothing: callers decide
    what to refuse and what to report.
    """
    name = str(frontmatter.get("name") or fallback_name or "").strip()
    return SkillMdFields(
        name=name,
        display_name=humanize_skill_name(name),
        description=str(frontmatter.get("description") or "").strip(),
        instructions=body,
        allowed_tools=_allowed_tools(frontmatter.get("allowed-tools")),
        skill_metadata=_dynamo_safe(
            {k: v for k, v in frontmatter.items() if k not in _RESERVED_KEYS}
        ),
    )


def humanize_skill_name(name: str) -> str:
    """``mcp-builder`` → ``Mcp builder``, capped at the display-name limit."""
    words = re.sub(r"[-_\s]+", " ", name or "").strip()
    if not words:
        return "Imported skill"
    return (words[0].upper() + words[1:])[:MAX_DISPLAY_NAME_LENGTH].strip()


def _allowed_tools(value: Any) -> List[str]:
    """``Read, Write`` / ``Read Write`` / ``[Read, Write]`` → names (advisory, D4)."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value)
    parts = text.split(",") if "," in text else text.split()
    return [p.strip() for p in parts if p.strip()]


def _dynamo_safe(value: Any) -> Any:
    """Frontmatter values as types a DynamoDB put accepts (no floats, no dates).

    Walks at most :data:`MAX_FRONTMATTER_NODES` values. The parser already
    bounds what it hands over; this keeps the walk bounded for a structure that
    came from anywhere else.
    """
    budget = [MAX_FRONTMATTER_NODES]
    return _dynamo_safe_value(value, budget)


def _dynamo_safe_value(value: Any, budget: List[int]) -> Any:
    budget[0] -= 1
    if budget[0] < 0:
        raise BundleImportError(
            f"SKILL.md's frontmatter has more than {MAX_FRONTMATTER_NODES:,} values."
        )
    if isinstance(value, dict):
        return {str(k): _dynamo_safe_value(v, budget) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dynamo_safe_value(v, budget) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


# =============================================================================
# Hash and diff
# =============================================================================


def _bundle_hash(bundle: ParsedBundle) -> str:
    """What apply compares to the preview's (spec D3): everything it would write."""
    payload = {
        "description": bundle.description,
        "instructions": bundle.instructions,
        "allowedTools": bundle.allowed_tools,
        "skillMetadata": bundle.skill_metadata,
        # The stored path joins a file's entry only when it is nested, so a flat
        # bundle hashes as it did before nested paths.
        "files": [
            [f.filename, f.kind, f.content_hash]
            + ([f.resource_path] if f.resource_path != f.filename else [])
            for f in bundle.files
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def diff_files(bundle: ParsedBundle, target: Optional[SkillDefinition]) -> List[FileChange]:
    """One row per file: what the import does to it against ``target`` (spec §3)."""
    # Keyed by path: unique across kinds, so a file moved to another kind
    # directory is "changed", not one removed and one added.
    existing = {r.path: r for r in (target.resources if target else [])}
    rows: List[FileChange] = []
    for f in bundle.files:
        ref = existing.get(f.resource_path)
        if ref is None:
            status = "added"
        elif ref.content_hash == f.content_hash and ref.kind == f.kind:
            status = "unchanged"
        else:
            status = "changed"
        rows.append(FileChange(f.path, status, f.filename, f.kind, f.size))
    imported = {f.resource_path for f in bundle.files}
    for path in sorted(set(existing) - imported, key=lambda p: (existing[p].filename, p)):
        ref = existing[path]
        subdir = KIND_DIRS.get(ref.kind, "references")
        rows.append(FileChange(f"{subdir}/{path}", "removed", ref.filename, ref.kind, ref.size))
    for s in bundle.skipped:
        rows.append(FileChange(s.path, "skipped", size=s.size, reason=s.reason))
    return rows


def diff_fields(bundle: ParsedBundle, target: SkillDefinition) -> FieldChanges:
    return FieldChanges(
        description=bundle.description != target.description,
        instructions=bundle.instructions != (target.instructions or "").strip(),
        allowed_tools=bundle.allowed_tools != list(target.allowed_tools),
        skill_metadata=bundle.skill_metadata != dict(target.skill_metadata),
    )


# A diff longer than this many lines is cut, and says so.
MAX_DIFF_LINES = 400


@dataclass(frozen=True)
class TextDiff:
    """A unified diff of one text field, empty when nothing changed."""

    diff: str
    truncated: bool = False


def text_diff(old: str, new: str, *, label: str) -> TextDiff:
    """``old`` → ``new`` as a unified diff (3 lines of context, at most :data:`MAX_DIFF_LINES`).

    What a refresh would change in a field a person reviews before applying it
    (S4). ``label`` names both sides of the header (``a/instructions``).
    """
    lines = list(
        difflib.unified_diff(
            (old or "").splitlines(),
            (new or "").splitlines(),
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
            n=3,
            lineterm="",
        )
    )
    truncated = len(lines) > MAX_DIFF_LINES
    return TextDiff("\n".join(lines[:MAX_DIFF_LINES]), truncated)
