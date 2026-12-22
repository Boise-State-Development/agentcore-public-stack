"""Is there a newer aps-tui, and how to install it.

The client is distributed as a wheel attached to each GitHub Release and
installed with ``uv tool install <wheel-url>`` (steering: "Distribution"). That
gives two facts this module relies on:

* **Where to look.** ``uv tool install`` writes ``uv-receipt.toml`` into the
  tool's environment (``sys.prefix``), recording the URL it installed from:
  ``https://github.com/<owner>/<repo>/releases/download/v<ver>/<wheel>``. The
  repo in that URL is whichever fork the user installed from, so nothing has to
  be baked into the build and nothing names upstream. ``update_repo`` in the
  config file overrides it, for installs with no receipt.
* **How to update.** Run the same command against the newer wheel's URL, with
  ``--force``. Only possible when there is a receipt (so this *is* a uv tool
  install, not a source checkout or a pip install) and ``uv`` is on PATH.
  Otherwise the caller shows the command instead of running it.

"Latest" is GitHub's ``releases/latest``, which never returns a pre-release.
The answer is cached in the state file for a day: the unauthenticated API
allows 60 requests an hour per IP, and a launch must never wait on it.

Every network or parsing failure is reported as a reason, never raised: an
update check is a courtesy and must not stop anyone from chatting.
"""

from __future__ import annotations

import logging
import re
import shutil
import sys
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import __version__
from .state import read_state, state_path, write_state

logger = logging.getLogger(__name__)

#: How long a check's answer is trusted before GitHub is asked again.
CACHE_SECONDS = 24 * 60 * 60

#: Short: a startup check runs in the background, and `/update` is waited on.
TIMEOUT_SECONDS = 8.0

GITHUB_API = "https://api.github.com"

_RELEASE_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/releases/download/")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")

_CACHE_KEY = "update_check"


@dataclass(frozen=True)
class Release:
    """A published release that carries an aps-tui wheel."""

    version: str
    wheel_url: str
    page_url: str


@dataclass(frozen=True)
class Installation:
    """How this copy was installed, as far as can be told."""

    #: ``uv-receipt.toml`` beside the running interpreter, when there is one.
    receipt: Path | None
    #: ``owner/repo`` of the release the receipt's URL points at.
    repo: str | None
    #: The ``uv`` executable, when it is on PATH.
    uv: str | None

    @property
    def can_self_update(self) -> bool:
        return self.receipt is not None and self.uv is not None


@dataclass(frozen=True)
class CheckResult:
    """The latest release, or why it could not be found."""

    latest: Release | None
    error: str | None = None

    def newer_than(self, current: str) -> Release | None:
        """The latest release when it is newer than ``current``, else None."""
        if self.latest is not None and is_newer(self.latest.version, current):
            return self.latest
        return None


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


def _key(version: str) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]] | None:
    """A sortable key for ``MAJOR.MINOR.PATCH[-PRE]`` (SemVer), or None.

    A release outranks its own pre-releases (``1.2.0`` > ``1.2.0-rc.1``), and
    pre-release parts compare numerically when both are numbers.
    """
    match = _VERSION.match(version.strip())
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    if pre is None:
        return int(major), int(minor), int(patch), 1, ()
    parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split("."))
    return int(major), int(minor), int(patch), 0, parts


def is_newer(candidate: str, current: str) -> bool:
    """True when ``candidate`` is a later version than ``current``.

    False whenever either does not parse: offering an "update" from a version
    nobody can compare is worse than offering nothing.
    """
    a, b = _key(candidate), _key(current)
    return a is not None and b is not None and a > b


# ---------------------------------------------------------------------------
# Where this copy came from
# ---------------------------------------------------------------------------


def detect_installation(prefix: Path | None = None, which: Callable[[str], str | None] = shutil.which) -> Installation:
    """Read the uv receipt for the running environment, if there is one."""
    receipt = (prefix or Path(sys.prefix)) / "uv-receipt.toml"
    uv = which("uv")
    if not receipt.is_file():
        return Installation(receipt=None, repo=None, uv=uv)
    try:
        with receipt.open("rb") as handle:
            requirements = tomllib.load(handle).get("tool", {}).get("requirements", [])
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.info("unreadable uv receipt %s: %s", receipt, exc)
        return Installation(receipt=None, repo=None, uv=uv)
    repo = None
    for requirement in requirements:
        if isinstance(requirement, dict) and requirement.get("name") == "aps-tui":
            match = _RELEASE_URL.match(str(requirement.get("url", "")))
            repo = match.group(1) if match else None
    return Installation(receipt=receipt, repo=repo, uv=uv)


def valid_repo(value: str) -> bool:
    return bool(_REPO.match(value))


def resolve_repo(override: str | None, installation: Installation) -> str | None:
    """``update_repo`` from config when set, else the repo the receipt names."""
    return override or installation.repo


# ---------------------------------------------------------------------------
# What is latest
# ---------------------------------------------------------------------------


async def fetch_latest(repo: str, *, client: httpx.AsyncClient | None = None) -> CheckResult:
    """Ask GitHub for the latest release of ``repo`` that has an aps-tui wheel."""
    url = f"{GITHUB_API}/repos/{repo}/releases/latest"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"aps-tui/{__version__}"}
    try:
        async with client or httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=True) as http:
            response = await http.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return CheckResult(None, f"could not reach GitHub ({type(exc).__name__})")
    if response.status_code == 404:
        return CheckResult(None, f"{repo} has no published release (or is private)")
    if response.status_code in (403, 429):
        return CheckResult(None, "GitHub is rate-limiting update checks; try again later")
    if response.status_code != 200:
        return CheckResult(None, f"GitHub answered HTTP {response.status_code}")
    try:
        body = response.json()
        version = str(body["tag_name"]).removeprefix("v")
        wheel = f"aps_tui-{version}-py3-none-any.whl"
        assets = {asset["name"]: asset["browser_download_url"] for asset in body.get("assets", [])}
        page = str(body.get("html_url") or f"https://github.com/{repo}/releases")
    except (ValueError, KeyError, TypeError) as exc:
        return CheckResult(None, f"unexpected answer from GitHub ({type(exc).__name__})")
    if _key(version) is None:
        return CheckResult(None, f"the latest release's tag {body.get('tag_name')!r} is not a version")
    if wheel not in assets:
        return CheckResult(None, f"release {version} has no {wheel}")
    return CheckResult(Release(version=version, wheel_url=str(assets[wheel]), page_url=page))


def _state_file() -> Path:
    """Indirection so tests can point the cache somewhere private."""
    return state_path()


async def check(repo: str, *, force: bool = False, now: float | None = None) -> CheckResult:
    """The latest release, from the day-old cache unless ``force`` or stale.

    A failed check is cached as well, so a host with no route to GitHub tries
    once a day rather than on every launch. ``force`` (what ``/update`` uses)
    always asks.
    """
    now = time.time() if now is None else now
    path = _state_file()
    cached = read_state(path).get(_CACHE_KEY)
    if not force and isinstance(cached, dict) and cached.get("repo") == repo:
        checked_at = cached.get("checked_at")
        if isinstance(checked_at, (int, float)) and 0 <= now - checked_at < CACHE_SECONDS:
            latest = cached.get("latest")
            if isinstance(latest, dict):
                try:
                    return CheckResult(Release(**{k: str(latest[k]) for k in ("version", "wheel_url", "page_url")}))
                except KeyError:
                    pass
            else:
                return CheckResult(None, str(cached.get("error") or "no release found"))

    result = await fetch_latest(repo)
    if result.error:
        logger.info("update check for %s: %s", repo, result.error)
    entry: dict[str, object] = {"repo": repo, "checked_at": now}
    if result.latest:
        entry["latest"] = {"version": result.latest.version, "wheel_url": result.latest.wheel_url, "page_url": result.latest.page_url}
    else:
        entry["error"] = result.error
    write_state({_CACHE_KEY: entry}, path)
    return result


# ---------------------------------------------------------------------------
# Installing
# ---------------------------------------------------------------------------


def install_command(release: Release, uv: str | None = None) -> list[str]:
    """The command that replaces this install with ``release``."""
    return [uv or "uv", "tool", "install", "--force", release.wheel_url]


@dataclass(frozen=True)
class UpdateRequest:
    """Returned by the app when ``/update`` asks to install and restart.

    Installing happens in the CLI after the app has exited: the terminal is
    then a terminal again, so uv's progress is visible, and the new code can
    only be loaded by a fresh process anyway.
    """

    release: Release
    command: tuple[str, ...]
