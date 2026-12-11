"""Document read service (apis/shared/files/document_read.py).

The retrieval primitive behind ``document_read``: PDF page ranges re-assembled
as native document blocks (bounded by ``max_pages``), pattern search over the
text layer with page numbers, bounded text for DOCX and text-family files, the
session listing, and the tool-injection gate. Fixtures are hand-built PDFs
and DOCX archives — never user files — rendered through the same pypdfium2
the service uses, so page identity under re-assembly is exercised for real.
"""

from __future__ import annotations

import io
import zipfile
from unittest.mock import AsyncMock, MagicMock

import pytest

from apis.shared.files import document_read as dr
from apis.shared.files.models import FileMetadata, FileStatus
from apis.shared.files.workspace import WorkspaceFileNotFoundError, WorkspaceValidationError

MODULE = "apis.shared.files.document_read"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def build_pdf(page_texts):
    """A minimal multi-page PDF with one Helvetica text line per page."""
    objs = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    contents = []
    for text in page_texts:
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({esc}) Tj ET".encode()
        contents.append(add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"))
    pages_id = len(objs) + len(page_texts) + 1
    page_ids = [
        add(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {c} 0 R >>".encode()
        )
        for c in contents
    ]
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    assert add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()) == pages_id
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n")
    for o in offsets:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def build_docx(paragraphs):
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document {ns}><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


PAGES = [f"Page {i} alpha beta" for i in range(1, 11)] + ["The termination clause survives", "Page 12 end"]


def _meta(upload_id="up-1", filename="policy.pdf", mime="application/pdf", size=1000, user="u1", session="s1"):
    return FileMetadata(
        upload_id=upload_id, user_id=user, session_id=session, filename=filename, mime_type=mime,
        size_bytes=size, s3_key=f"user-files/{user}/{session}/{upload_id}/{filename}", s3_bucket="b",
        status=FileStatus.READY,
    )


def patch_store(monkeypatch):
    """Patch the metadata lookup and the S3 fetch; returns a setter."""
    state = {}

    async def _owned(user_id, upload_id):
        meta = state.get("meta")
        if meta is None or meta.user_id != user_id or meta.upload_id != upload_id:
            raise WorkspaceFileNotFoundError(f"No file with id '{upload_id}'")
        return meta

    monkeypatch.setattr(f"{MODULE}._get_owned_ready_file", _owned)
    monkeypatch.setattr(f"{MODULE}._get_object_bytes", lambda bucket, key: state["raw"])

    def _set(meta, raw):
        state["meta"], state["raw"] = meta, raw

    return _set


@pytest.fixture
def stored(monkeypatch):
    return patch_store(monkeypatch)


# ---------------------------------------------------------------------------
# Classification and argument parsing
# ---------------------------------------------------------------------------


class TestClassification:
    @pytest.mark.parametrize(
        "mime,filename,expected",
        [
            ("application/pdf", "a.pdf", "pdf"),
            ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "a.docx", "docx"),
            ("text/plain", "a.txt", "txt"),
            ("text/markdown", "a.md", "md"),
            ("text/html", "a.html", "html"),
            ("text/csv", "a.csv", None),  # spreadsheet tools
            ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "a.xlsx", None),
            ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "a.pptx", None),
            ("image/png", "a.png", None),
        ],
    )
    def test_document_class(self, mime, filename, expected):
        assert dr.document_format_for(mime, filename) == expected
        assert dr.is_document_class(mime, filename) is (expected is not None)

    @pytest.mark.parametrize(
        "value,expected",
        [("4-7", (4, 7)), ("4", (4, 4)), (" 4 .. 7 ", (4, 7)), ("4:7", (4, 7)), ({"start": 2, "end": 3}, (2, 3)),
         ([5, 6], (5, 6)), (3, (3, 3)), ("", None), (None, None)],
    )
    def test_parse_page_range(self, value, expected):
        assert dr.parse_page_range(value) == expected

    @pytest.mark.parametrize("value", ["0-3", "7-4", "abc", "1-2-3"])
    def test_bad_page_range_is_a_validation_error(self, value):
        with pytest.raises(WorkspaceValidationError):
            dr.parse_page_range(value)

    def test_max_pages_is_clamped_to_the_hard_cap(self):
        assert dr.clamp_max_pages(None) == dr.DOCUMENT_READ_MAX_PAGES
        assert dr.clamp_max_pages(0) == 1
        assert dr.clamp_max_pages(10_000) == dr.DOCUMENT_READ_HARD_MAX_PAGES
        assert dr.clamp_max_pages("x") == dr.DOCUMENT_READ_MAX_PAGES


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


class TestPdf:
    @pytest.mark.asyncio
    async def test_page_range_returns_only_those_pages_as_a_native_block(self, stored):
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", page_range="4-7")

        assert result.mode == "pages"
        assert result.pages_returned == 4
        assert result.payload["pages"] == {"start": 4, "end": 7}
        assert result.payload["page_count"] == 12
        assert result.payload["truncated_to_max_pages"] is False
        block = result.document_block
        assert block["document"]["format"] == "pdf"
        assert block["document"]["name"].startswith("policy p4-7 ")
        # The slice really is pages 4–7 of the original, in order.
        import pypdfium2 as pdfium

        sub = pdfium.PdfDocument(io.BytesIO(block["document"]["source"]["bytes"]))
        assert len(sub) == 4
        assert dr._pdf_page_text(sub, 0) == "Page 4 alpha beta"
        assert dr._pdf_page_text(sub, 3) == "Page 7 alpha beta"
        sub.close()
        assert "page k is original page 4 + k - 1" in result.payload["page_numbering"]

    @pytest.mark.asyncio
    async def test_text_only_page_range_returns_text_and_no_document_block(self, stored):
        # A TEXT-only model (zai.glm-5) rejects any document block, so the
        # same range comes back as the pages' text layers instead.
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", page_range="4-5", text_only=True)

        assert result.mode == "pages_text"
        assert result.document_block is None
        assert result.extra_blocks == []
        assert result.pages_returned == 2
        assert result.payload["page_texts"] == [
            {"page": 4, "text": "Page 4 alpha beta"},
            {"page": 5, "text": "Page 5 alpha beta"},
        ]
        assert result.bytes_returned == len(b"Page 4 alpha beta") * 2

    @pytest.mark.asyncio
    async def test_pdf_as_text_page_range_returns_text_and_no_document_block(self, stored):
        # A model that reads images but refuses PDFs (the GPT-6.2 family)
        # 400s on a native PDF block, so the range comes back as text too.
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", page_range="4-5", pdf_as_text=True)

        assert result.mode == "pages_text"
        assert result.document_block is None
        assert [p["page"] for p in result.payload["page_texts"]] == [4, 5]

    @pytest.mark.asyncio
    async def test_text_only_page_range_keeps_the_max_pages_cap(self, stored):
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", page_range="1-12", max_pages=3, text_only=True)
        assert [p["page"] for p in result.payload["page_texts"]] == [1, 2, 3]
        assert result.payload["truncated_to_max_pages"] is True
        assert result.payload["next_start"] == 4

    @pytest.mark.asyncio
    async def test_max_pages_caps_a_range_and_points_at_the_continuation(self, stored):
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", page_range="1-12", max_pages=3)
        assert result.pages_returned == 3
        assert result.payload["pages"] == {"start": 1, "end": 3}
        assert result.payload["truncated_to_max_pages"] is True
        assert result.payload["next_start"] == 4

    @pytest.mark.asyncio
    async def test_hard_cap_holds_whatever_the_model_asks(self, stored):
        stored(_meta(), build_pdf([f"p{i}" for i in range(1, 41)]))
        result = await dr.read_document("u1", "s1", "up-1", page_range="1-40", max_pages=999)
        assert result.pages_returned == dr.DOCUMENT_READ_HARD_MAX_PAGES

    @pytest.mark.asyncio
    async def test_range_past_the_end_clips_or_rejects(self, stored):
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", page_range="11-30")
        assert result.payload["pages"] == {"start": 11, "end": 12}
        with pytest.raises(WorkspaceValidationError):
            await dr.read_document("u1", "s1", "up-1", page_range="13-14")

    @pytest.mark.asyncio
    async def test_pattern_returns_page_numbers_and_context(self, stored):
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1", pattern="TERMINATION clause")
        assert result.mode == "pattern"
        assert result.document_block is None
        assert result.payload["pages_matched"] == [11]
        assert result.payload["matches"][0]["page"] == 11
        assert "termination" in result.payload["matches"][0]["text"].lower()

    @pytest.mark.asyncio
    async def test_invalid_regex_falls_back_to_a_literal_search(self, stored):
        stored(_meta(), build_pdf(["cost (usd", "other"]))
        result = await dr.read_document("u1", "s1", "up-1", pattern="cost (usd")
        assert result.payload["pages_matched"] == [1]

    @pytest.mark.asyncio
    async def test_no_range_no_pattern_returns_a_bounded_page_index(self, stored, monkeypatch):
        monkeypatch.setattr(dr, "DOCUMENT_READ_INDEX_PAGES", 5)
        stored(_meta(), build_pdf(PAGES))
        result = await dr.read_document("u1", "s1", "up-1")
        assert result.mode == "index"
        assert result.payload["page_count"] == 12
        assert len(result.payload["page_index"]) == 5
        assert result.payload["page_index"][0] == {"page": 1, "snippet": "Page 1 alpha beta"}
        assert result.payload["index_truncated"] is True

    @pytest.mark.asyncio
    async def test_corrupt_pdf_is_a_conversational_error(self, stored):
        stored(_meta(), b"not a pdf")
        with pytest.raises(dr.DocumentReadError):
            await dr.read_document("u1", "s1", "up-1", page_range="1")

    def test_slice_names_are_bedrock_safe_and_never_collide(self):
        a = dr._unique_document_name("BBR 5.0 Policy_Form (final).pdf", "p4-7")
        b = dr._unique_document_name("BBR 5.0 Policy_Form (final).pdf", "p4-7")
        assert a != b
        assert a.startswith("BBR 5 0 Policy Form (final) p4-7 ")
        import re

        assert re.fullmatch(r"[a-zA-Z0-9\s\-\(\)\[\]]+", a) and "  " not in a


# ---------------------------------------------------------------------------
# DOCX and text
# ---------------------------------------------------------------------------


class TestDocxAndText:
    DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    @pytest.mark.asyncio
    async def test_docx_text_is_bounded_with_offset_continuation(self, stored, monkeypatch):
        monkeypatch.setattr(dr, "WORKSPACE_READ_MAX_BYTES", 20)
        stored(_meta(filename="memo.docx", mime=self.DOCX_MIME), build_docx(["Alpha paragraph", "Beta paragraph"]))
        first = await dr.read_document("u1", "s1", "up-1")
        assert first.mode == "text" and first.payload["paragraph_count"] == 2
        assert first.payload["truncated"] is True and first.payload["next_offset"] == 20
        second = await dr.read_document("u1", "s1", "up-1", offset=first.payload["next_offset"])
        assert first.payload["content"] + second.payload["content"] == "Alpha paragraph\n\nBeta paragraph"
        assert second.payload["truncated"] is False

    @pytest.mark.asyncio
    async def test_docx_pattern_reports_paragraph_numbers(self, stored):
        stored(_meta(filename="memo.docx", mime=self.DOCX_MIME), build_docx(["Intro", "Budget is 4 million", "Close"]))
        result = await dr.read_document("u1", "s1", "up-1", pattern=r"\d+ million")
        assert result.payload["unit"] == "paragraph"
        assert result.payload["matches"] == [
            {"line": 2, "text": "Budget is 4 million", "before": ["Intro"], "after": ["Close"]}
        ]
        assert result.format == "docx"

    @pytest.mark.asyncio
    async def test_a_match_late_in_a_long_paragraph_is_in_the_returned_text(self, stored):
        # A Word paragraph is one line; cutting it from the start hid any match
        # past the first 200 characters, so the model saw a hit it could not read.
        filler = "The records office archives meeting minutes through the internal portal. " * 8
        stored(_meta(filename="handbook.docx", mime=self.DOCX_MIME),
               build_docx(["Intro", filler + "Each member may borrow up to 17 items at any one time.", "Close"]))
        result = await dr.read_document("u1", "s1", "up-1", pattern=r"up to \d+ items")
        (match,) = result.payload["matches"]
        assert "up to 17 items" in match["text"]
        assert match["text"].startswith("…") and len(match["text"]) <= dr._LINE_CHARS + 2

    @pytest.mark.parametrize("line,pattern,expected", [
        ("short line with fish", "fish", "short line with fish"),
        ("x" * 300 + "fish" + "y" * 300, "fish", None),
        ("fish" + "y" * 500, "fish", None),
        ("x" * 500 + "fish", "fish", None),
    ])
    def test_excerpt_is_bounded_and_always_holds_the_match(self, line, pattern, expected):
        import re

        excerpt = dr._excerpt(line, re.search(pattern, line))
        if expected is not None:
            assert excerpt == expected
            return
        assert pattern in excerpt and len(excerpt.strip("…")) == dr._LINE_CHARS
        assert excerpt.startswith("…") == (not line.startswith(pattern))
        assert excerpt.endswith("…") == (not line.endswith(pattern))

    @pytest.mark.asyncio
    async def test_page_range_on_a_non_pdf_is_rejected(self, stored):
        stored(_meta(filename="memo.docx", mime=self.DOCX_MIME), build_docx(["x"]))
        with pytest.raises(WorkspaceValidationError):
            await dr.read_document("u1", "s1", "up-1", page_range="1-2")

    @pytest.mark.asyncio
    async def test_text_family_delegates_to_the_workspace_read(self, stored, monkeypatch):
        stored(_meta(filename="notes.md", mime="text/markdown"), b"# heading\nbody line\n")
        delegate = AsyncMock(return_value={"content": "# heading", "offset": 0, "truncated": True, "next_offset": 9})
        monkeypatch.setattr(f"{MODULE}.read_workspace_file", delegate)
        result = await dr.read_document("u1", "s1", "up-1")
        delegate.assert_awaited_once_with("u1", "up-1", offset=0)
        assert result.payload["content"] == "# heading" and result.payload["next_offset"] == 9

    @pytest.mark.asyncio
    async def test_text_family_pattern_greps_lines(self, stored):
        stored(_meta(filename="notes.txt", mime="text/plain"), b"one\ntwo Fish\nthree\n")
        result = await dr.read_document("u1", "s1", "up-1", pattern="fish")
        assert result.payload["matches"][0]["line"] == 2

    @pytest.mark.asyncio
    async def test_non_document_files_are_refused(self, stored):
        stored(_meta(filename="data.csv", mime="text/csv"), b"a,b\n")
        with pytest.raises(dr.DocumentReadError):
            await dr.read_document("u1", "s1", "up-1")

    @pytest.mark.asyncio
    async def test_missing_upload_id_and_negative_offset_are_validation_errors(self):
        with pytest.raises(WorkspaceValidationError):
            await dr.read_document("u1", "s1", "")
        with pytest.raises(WorkspaceValidationError):
            await dr.read_document("u1", "s1", "up-1", offset=-1)


# ---------------------------------------------------------------------------
# Listing and the injection gate
# ---------------------------------------------------------------------------


class TestListingAndGate:
    def _repo(self, monkeypatch, files):
        repo = MagicMock()
        repo.list_session_files = AsyncMock(return_value=files)
        monkeypatch.setattr(f"{MODULE}.get_file_upload_repository", lambda: repo)
        return repo

    @pytest.mark.asyncio
    async def test_listing_keeps_only_this_users_readable_documents(self, monkeypatch):
        repo = self._repo(monkeypatch, [
            _meta("up-1", "policy.pdf"),
            _meta("up-2", "data.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            _meta("up-3", "other.pdf", user="someone-else"),
            _meta("up-4", "notes.md", "text/markdown"),
        ])
        listing = await dr.list_session_documents("u1", "s1")
        repo.list_session_files.assert_awaited_once_with("s1", status=FileStatus.READY)
        assert [d["upload_id"] for d in listing["documents"]] == ["up-1", "up-4"]
        assert listing["documents"][0]["modes"] == ["page_range", "pattern"]
        assert listing["documents"][1]["modes"] == ["pattern", "text"]
        assert listing["count"] == 2

    @pytest.mark.asyncio
    async def test_gate_is_true_only_with_a_readable_document(self, monkeypatch):
        self._repo(monkeypatch, [_meta("up-2", "data.csv", "text/csv")])
        assert await dr.session_has_documents("u1", "s1") is False
        self._repo(monkeypatch, [_meta("up-2", "data.csv", "text/csv"), _meta("up-1", "a.pdf")])
        assert await dr.session_has_documents("u1", "s1") is True

    @pytest.mark.asyncio
    async def test_attachment_kind_prefers_documents_then_images(self, monkeypatch):
        self._repo(monkeypatch, [_meta("up-2", "data.csv", "text/csv")])
        assert await dr.session_attachment_kind("u1", "s1") == ""
        self._repo(monkeypatch, [_meta("up-2", "data.csv", "text/csv"), _meta("up-3", "a.png", "image/png")])
        assert await dr.session_attachment_kind("u1", "s1") == "images"
        assert await dr.session_has_documents("u1", "s1") is False
        self._repo(monkeypatch, [_meta("up-3", "a.png", "image/png"), _meta("up-1", "a.pdf")])
        assert await dr.session_attachment_kind("u1", "s1") == "documents"

    @pytest.mark.asyncio
    async def test_attachment_kind_ignores_another_users_rows(self, monkeypatch):
        self._repo(monkeypatch, [_meta("up-3", "a.png", "image/png", user="u2")])
        assert await dr.session_attachment_kind("u1", "s1") == ""

    @pytest.mark.asyncio
    async def test_identity_is_mandatory(self):
        with pytest.raises(Exception):
            await dr.list_session_documents("", "s1")
        with pytest.raises(Exception):
            await dr.session_has_documents("u1", "")


class TestListingFolderPaths:
    """A folder file carries ``path`` (drive-folder spec §4.4); everything else
    lists exactly as before, and a listing without folder files reads no folder row."""

    def _setup(self, monkeypatch, files, folders):
        from apis.shared.files import folder_repository

        repo = MagicMock()
        repo.list_session_files = AsyncMock(return_value=files)
        monkeypatch.setattr(f"{MODULE}.get_file_upload_repository", lambda: repo)
        folder_repo = MagicMock()
        folder_repo.list_session_folders = (
            AsyncMock(side_effect=folders) if isinstance(folders, Exception) else AsyncMock(return_value=folders)
        )
        monkeypatch.setattr(folder_repository, "get_folder_attachment_repository", lambda: folder_repo)
        return folder_repo

    def _folder(self, user="u1"):
        from apis.shared.files.folder_attachments import FolderAttachment, FolderFileEntry

        return FolderAttachment(
            folder_attach_id="fa-1", session_id="s1", user_id=user, connector_id="google-drive",
            provider_folder_id="p", folder_name="BIO 101",
            files=[FolderFileEntry(provider_file_id="d1", name="rubric.docx", relative_path="week 1/rubric.docx",
                                   mime_type="application/pdf", upload_id="up-2", status="attached")],
        )

    @pytest.mark.asyncio
    async def test_folder_files_carry_their_path(self, monkeypatch):
        own = _meta("up-1", "policy.pdf")
        from_folder = _meta("up-2", "rubric.docx").model_copy(update={"source": "connector:google-drive:folder:fa-1"})
        folder_repo = self._setup(monkeypatch, [own, from_folder], [self._folder()])

        listing = await dr.list_session_documents("u1", "s1")

        folder_repo.list_session_folders.assert_awaited_once_with("s1")
        assert "path" not in listing["documents"][0]
        assert listing["documents"][1]["path"] == "BIO 101/week 1/rubric.docx"

    @pytest.mark.asyncio
    async def test_no_folder_files_no_folder_read(self, monkeypatch):
        folder_repo = self._setup(monkeypatch, [_meta("up-1", "policy.pdf")], [self._folder()])
        listing = await dr.list_session_documents("u1", "s1")
        folder_repo.list_session_folders.assert_not_awaited()
        assert "path" not in listing["documents"][0]

    @pytest.mark.asyncio
    async def test_another_users_folder_and_a_failed_read_add_nothing(self, monkeypatch):
        from_folder = _meta("up-2", "rubric.docx").model_copy(update={"source": "connector:google-drive:folder:fa-1"})
        self._setup(monkeypatch, [from_folder], [self._folder(user="someone-else")])
        assert "path" not in (await dr.list_session_documents("u1", "s1"))["documents"][0]
        self._setup(monkeypatch, [from_folder], RuntimeError("throttled"))
        assert "path" not in (await dr.list_session_documents("u1", "s1"))["documents"][0]



def test_pattern_mode_reaches_every_match_in_a_minified_html_page():
    """A minified page is one raw line, so the pattern used to return only the
    first match in the whole document, cut to 200 characters around it. A fact
    planted after its lookalike could never be reached (attachment_delivery
    ``arm_html_30k_on_demand``, 0/3 on Haiku 5.5)."""
    from apis.shared.files.document_read import _text_pattern, text_lines

    filler = "<p>" + "Routine inspection, nothing to note. " * 20 + "</p>"
    page = (
        f"<html><body>{filler}<p>The cancelled work order for Thorn Gap is WO-58779.</p>{filler}"
        f"<p>For the record, the work order for Thorn Gap is WO-58797.</p>{filler}</body></html>"
    ).encode()
    assert len(page.decode().splitlines()) == 1
    text = "\n".join(text_lines("html", page))
    result = _text_pattern(text, "Thorn Gap", {}, "line")
    found = str(result.payload)
    assert "WO-58779" in found and "WO-58797" in found
    assert "<p>" not in found


def test_pdf_pattern_finds_a_phrase_the_layout_wrapped_across_two_lines():
    """A PDF page's lines are layout wraps, so a phrase can be split by one."""
    import re as _re

    from apis.shared.files.document_read import _grep_lines

    lines = [
        "Staff reviewed the shift roster and confirmed it matched the posted procedure. Major",
        "incident: at Thorn Flats, a lightning strike tripped the intake screens; crews restored",
        "service the same day. Major incident: at Wren Crossing, a contractor breached a main.",
    ]
    regex = _re.compile("Major incident", _re.IGNORECASE)
    hits = _grep_lines(lines, regex, 10, across_wraps=True)
    assert [h["line"] for h in hits] == [1, 3]
    assert "Thorn Flats" in hits[0]["text"]
    # Line-oriented formats keep matching one line at a time.
    assert [h["line"] for h in _grep_lines(lines, regex, 10)] == [3]


# ---------------------------------------------------------------------------
# Images: listed, and returned whole as their compact copy (read_image)
# ---------------------------------------------------------------------------
#
# The failure this pins (dev QA, 2026-11-13): compaction summarized the turn
# that carried eight PNGs, a PDF and eleven text files. The PDF stayed
# readable through this tool; the PNGs were gone, and the model told the user
# one "isn't attached to this conversation". An image now answers to its
# upload id with the stored compact copy, and the listing names it.


def _image_meta(upload_id="img-1", filename="qa-badge-3.png", mime="image/png", model_image=None):
    meta = _meta(upload_id, filename, mime, size=2_000_000)
    return meta.model_copy(update={"model_image": model_image}) if model_image is not None else meta


def _model_image(meta, compact=True):
    base = meta.s3_key.rsplit("/", 1)[0]
    record = {"key": f"{base}/_model/high.png", "mimeType": "image/png", "sizeBytes": 900_000}
    record["compact"] = (
        {"key": f"{base}/_model/compact.jpg", "mimeType": "image/jpeg", "sizeBytes": 200_000} if compact else None
    )
    return record


def patch_objects(monkeypatch, meta, objects):
    """The owned-row lookup returns ``meta``; S3 serves ``objects`` by key and records reads."""
    reads = []

    async def _owned(user_id, upload_id):
        if meta.user_id != user_id or meta.upload_id != upload_id:
            raise WorkspaceFileNotFoundError(f"No file with id '{upload_id}'")
        return meta

    def _get(bucket, key):
        reads.append((bucket, key))
        return objects[key]

    monkeypatch.setattr(f"{MODULE}._get_owned_ready_file", _owned)
    monkeypatch.setattr(f"{MODULE}._get_object_bytes", _get)
    return reads


class TestImages:
    @pytest.mark.parametrize("mime, expected", [
        ("image/png", "png"), ("image/jpeg", "jpeg"), ("image/webp", "webp"), ("image/gif", "gif"),
        ("application/pdf", None), ("text/plain", None), ("", None),
    ])
    def test_image_format(self, mime, expected):
        assert dr.image_format_for(mime) == expected

    @pytest.mark.asyncio
    async def test_an_image_returns_its_compact_copy_as_a_native_block(self, monkeypatch):
        meta = _image_meta()
        meta = meta.model_copy(update={"model_image": _model_image(meta)})
        compact = b"\xff\xd8compact-bytes"
        reads = patch_objects(monkeypatch, meta, {meta.model_image["compact"]["key"]: compact})

        result = await dr.read_document("u1", "s1", "img-1")

        assert reads == [("b", meta.model_image["compact"]["key"])]
        assert result.mode == "image" and result.document_block is None
        assert result.extra_blocks == [{"image": {"format": "jpeg", "source": {"bytes": compact}}}]
        assert result.bytes_returned == len(compact)
        assert result.payload == {
            "upload_id": "img-1", "filename": "qa-badge-3.png", "format": "jpeg",
            "size_bytes": len(compact), "variant": "compact",
        }

    @pytest.mark.asyncio
    async def test_without_a_compact_copy_the_high_copy_then_the_original(self, monkeypatch):
        meta = _image_meta()
        meta = meta.model_copy(update={"model_image": _model_image(meta, compact=False)})
        patch_objects(monkeypatch, meta, {meta.model_image["key"]: b"high"})
        result = await dr.read_document("u1", "s1", "img-1")
        assert result.payload["variant"] == "high" and result.format == "png"

        legacy = _image_meta()
        patch_objects(monkeypatch, legacy, {legacy.s3_key: b"orig"})
        result = await dr.read_document("u1", "s1", "img-1")
        assert result.payload["variant"] == "original"
        assert result.extra_blocks[0]["image"]["source"]["bytes"] == b"orig"

    @pytest.mark.asyncio
    async def test_the_other_modes_do_not_apply_to_an_image(self, monkeypatch):
        """An image has no pages or text: a page range or pattern still returns the image."""
        meta = _image_meta()
        patch_objects(monkeypatch, meta, {meta.s3_key: b"orig"})
        result = await dr.read_document("u1", "s1", "img-1", page_range="1-2", pattern="badge")
        assert result.mode == "image"

    @pytest.mark.asyncio
    async def test_a_text_only_model_is_told_it_cannot_view_it(self, monkeypatch):
        meta = _image_meta()
        reads = patch_objects(monkeypatch, meta, {meta.s3_key: b"orig"})
        with pytest.raises(dr.DocumentReadError, match="text only"):
            await dr.read_document("u1", "s1", "img-1", text_only=True)
        assert reads == []

    @pytest.mark.asyncio
    async def test_pdf_as_text_still_returns_an_image(self, monkeypatch):
        """Only PDFs go as text for a model that refuses them: it reads images."""
        meta = _image_meta()
        patch_objects(monkeypatch, meta, {meta.s3_key: b"orig"})
        result = await dr.read_document("u1", "s1", "img-1", pdf_as_text=True)
        assert result.mode == "image"

    @pytest.mark.asyncio
    async def test_an_image_past_the_rounds_budget_or_bedrocks_limit_is_refused(self, monkeypatch):
        from apis.shared.files.image_downscale import MODEL_IMAGE_MAX_BYTES

        meta = _image_meta()
        patch_objects(monkeypatch, meta, {meta.s3_key: b"x" * 1000})
        with pytest.raises(dr.DocumentReadError, match="call of its own"):
            await dr.read_document("u1", "s1", "img-1", max_document_bytes=999)
        assert (await dr.read_document("u1", "s1", "img-1", max_document_bytes=1000)).mode == "image"

        patch_objects(monkeypatch, meta, {meta.s3_key: b"x" * (MODEL_IMAGE_MAX_BYTES + 1)})
        with pytest.raises(dr.DocumentReadError, match="too large"):
            await dr.read_document("u1", "s1", "img-1")

    @pytest.mark.asyncio
    async def test_another_users_image_is_not_found(self, monkeypatch):
        patch_objects(monkeypatch, _image_meta(), {})
        with pytest.raises(WorkspaceFileNotFoundError):
            await dr.read_document("someone-else", "s1", "img-1")

    @pytest.mark.asyncio
    async def test_the_tool_listing_names_images_and_document_callers_never_see_them(self, monkeypatch):
        repo = MagicMock()
        repo.list_session_files = AsyncMock(return_value=[
            _meta("up-1", "memo.pdf"),
            _image_meta("img-1", "qa-badge-3.png"),
            _image_meta("img-2", "photo.jpg", "image/jpeg"),
            _meta("img-3", "theirs.png", "image/png", user="someone-else"),
        ])
        monkeypatch.setattr(f"{MODULE}.get_file_upload_repository", lambda: repo)

        listing = await dr.list_session_documents("u1", "s1", include_images=True)
        assert [d["upload_id"] for d in listing["documents"]] == ["up-1"]
        assert listing["count"] == 1
        assert listing["images"] == [
            {"upload_id": "img-1", "filename": "qa-badge-3.png", "format": "png", "size_bytes": 2_000_000},
            {"upload_id": "img-2", "filename": "photo.jpg", "format": "jpeg", "size_bytes": 2_000_000},
        ]

        # verify_sources and document_extract resolve documents from this listing.
        assert "images" not in await dr.list_session_documents("u1", "s1")

    @pytest.mark.asyncio
    async def test_no_images_no_key(self, monkeypatch):
        repo = MagicMock()
        repo.list_session_files = AsyncMock(return_value=[_meta("up-1", "memo.pdf")])
        monkeypatch.setattr(f"{MODULE}.get_file_upload_repository", lambda: repo)
        assert "images" not in await dr.list_session_documents("u1", "s1", include_images=True)
