"""The inference route renders a turn's non-PDF attachments off the event loop.

With ``CONVERSE_DOCUMENTS_AS_TEXT_ENABLED`` on, the document-cap projection
sends every docx, txt, md, csv and html block to a Converse model as text. The
projection runs inside the model call, on the event loop, so the route renders
the new attachments in worker threads first and the projection only reads the
memo. These tests pin when that pre-render runs (flag on, Converse model, a
renderable attachment) and that it is what the projection later finds.
"""

import base64
import threading

import pytest

from apis.inference_api.chat import routes
from apis.inference_api.chat.routes import TurnAttachments, TurnModel, _prerender_documents_as_text
from apis.shared.models import document_cap
from tests.shared.test_document_read import build_docx


class _File:
    def __init__(self, filename: str, content_type: str, raw: bytes = b"x"):
        self.filename = filename
        self.content_type = content_type
        self.bytes = base64.b64encode(raw).decode()


def _model(provider="bedrock", model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0") -> TurnModel:
    return TurnModel(
        model_id=model_id,
        provider=provider,
        caching_enabled=None,
        inference_params={},
        mantle_api_mode=None,
        mantle_region=None,
    )


@pytest.fixture
def rendered(monkeypatch):
    """Record each pre-render's format and the thread it ran on."""
    calls = []

    def record(fmt, raw):
        calls.append((fmt, raw, threading.current_thread() is threading.main_thread()))
        return True

    monkeypatch.setattr(document_cap, "prerender_document_text", record)
    return calls


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv("CONVERSE_DOCUMENTS_AS_TEXT_ENABLED", "true")


def _attachments(*files, profile=None) -> TurnAttachments:
    """The inline set as `_resolve_turn_attachments` plans it (model not yet known)."""
    from apis.shared.files.attachment_plan import MODE_NATIVE, current_limits_profile, plan_attachments

    profile = profile or current_limits_profile()
    facts = [routes._file_facts(f, {}) for f in files]
    plan = plan_attachments(facts, None, profile=profile)
    inline = plan.indices(MODE_NATIVE)
    return TurnAttachments(
        files_to_send=[files[i] for i in inline],
        marker_names=[f.filename for f in files],
        plan=plan,
        plan_facts=facts,
        inline_indices=inline,
        profile=profile,
    )


@pytest.mark.asyncio
async def test_off_by_default(monkeypatch, rendered):
    monkeypatch.delenv("CONVERSE_DOCUMENTS_AS_TEXT_ENABLED", raising=False)
    await _prerender_documents_as_text(_attachments(_File("a.docx", "application/octet-stream")), _model())
    assert rendered == []


@pytest.mark.asyncio
async def test_renders_each_renderable_attachment_in_a_worker_thread(flag_on, rendered):
    files = [
        _File("Minutes.DOCX", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"d"),
        _File("notes.md", "text/markdown", b"m"),
        _File("page.html", "text/html", b"h"),
        _File("data.csv", "text/csv", b"c"),
        _File("log.txt", "text/plain", b"t"),
        _File("scan.pdf", "application/pdf"),
        _File("photo.png", "image/png"),
        _File("old.doc", "application/msword"),
    ]
    await _prerender_documents_as_text(_attachments(*files), _model())
    # Threads finish in any order. A CSV is tabular: the planner sends it to
    # the spreadsheet tools, so it is never inline and never pre-rendered.
    assert sorted((fmt, raw) for fmt, raw, _ in rendered) == [
        ("docx", b"d"), ("html", b"h"), ("md", b"m"), ("txt", b"t"),
    ]
    assert not any(on_main for *_, on_main in rendered), "the parse never runs on the event loop's thread"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model",
    [
        _model(provider="mantle", model_id="openai.gpt-oss-120b"),
        _model(provider="bedrock-responses", model_id="openai.gpt-5.4"),
        _model(provider="openai", model_id="gpt-5"),
        _model(provider=None, model_id="gemini-2.5-pro"),
    ],
)
async def test_a_model_off_converse_is_rendered_whatever_the_flag(monkeypatch, rendered, model):
    """Every other provider's projection renders non-PDF documents as text
    (``agent_factory``), so the route renders them in worker threads too."""
    monkeypatch.delenv("CONVERSE_DOCUMENTS_AS_TEXT_ENABLED", raising=False)
    await _prerender_documents_as_text(_attachments(_File("a.txt", "text/plain")), model)
    assert [(fmt, on_main) for fmt, _, on_main in rendered] == [("txt", False)]


@pytest.mark.asyncio
async def test_a_model_without_a_provider_is_converse(flag_on, rendered):
    await _prerender_documents_as_text(_attachments(_File("a.txt", "text/plain")), _model(provider=None))
    assert len(rendered) == 1


@pytest.mark.asyncio
async def test_nothing_to_render(flag_on, rendered):
    await _prerender_documents_as_text(_attachments(), _model())
    await _prerender_documents_as_text(_attachments(_File("scan.pdf", "application/pdf")), _model())
    assert rendered == []


@pytest.mark.asyncio
async def test_a_failed_render_never_fails_the_turn(flag_on, monkeypatch):
    def boom(fmt, raw):
        raise RuntimeError("renderer bug")

    monkeypatch.setattr(document_cap, "prerender_document_text", boom)
    await _prerender_documents_as_text(_attachments(_File("a.docx", "application/octet-stream")), _model())


@pytest.mark.asyncio
async def test_the_projection_finds_what_the_route_rendered(flag_on, monkeypatch):
    """End to end over the real memo: the route decodes the upload, PromptBuilder
    decodes it again into another bytes object, and the projection's lookup hits."""
    from apis.shared.files import docx_markdown

    monkeypatch.setattr(document_cap, "_TEXT_CACHE", type(document_cap._TEXT_CACHE)())
    monkeypatch.setattr(document_cap, "_text_cache_bytes", 0)
    calls = []
    real = docx_markdown.docx_to_markdown
    monkeypatch.setattr(docx_markdown, "docx_to_markdown", lambda b: calls.append(1) or real(b))

    raw = build_docx(["Quarterly figures."])
    upload = _File("report.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", raw)
    await _prerender_documents_as_text(_attachments(upload), _model())

    block_bytes = base64.b64decode(upload.bytes)
    history = [{"role": "user", "content": [{"text": "Summarize."}, {"document": {"format": "docx", "name": "report_docx", "source": {"bytes": block_bytes}}}]}]
    projected = document_cap.project_document_cap(history, as_text=True)

    assert "Quarterly figures." in projected[0]["content"][1]["text"]
    assert len(calls) == 1


def test_the_route_wires_the_phase_after_the_model_is_known():
    import inspect

    source = inspect.getsource(routes)
    adapt = source.index("await _adapt_attachments_for_model(attachments, turn_model)")
    token = source.index("_carry_out_token_plan(attachments, turn_model)")
    prerender = source.index("await _prerender_documents_as_text(attachments, turn_model)")
    # The token plan's on-demand move sits between them (phase 3), before the prerender.
    assert 0 < token - adapt < prerender - adapt < 600


# ---------------------------------------------------------------------------
# An eval fixture's forced native / text rows (unified-attachment-delivery §8.4)
# ---------------------------------------------------------------------------


class _Row:
    def __init__(self, name: str, override):
        self.upload_id = f"up-{name}"
        self.delivery_override = override


def _forced(*pairs, profile=None):
    """``(file, override)`` pairs as uploads whose rows carry the fixture-only override."""
    from apis.shared.files.attachment_plan import MODE_NATIVE, MODE_TEXT, current_limits_profile, plan_attachments

    profile = profile or current_limits_profile()
    files = [f for f, _ in pairs]
    rows = {id(f): _Row(f.filename, o) for f, o in pairs}
    facts = [routes._file_facts(f, rows) for f in files]
    plan = plan_attachments(facts, None, profile=profile)
    inline = plan.indices(MODE_NATIVE, MODE_TEXT)
    return TurnAttachments(
        files_to_send=[files[i] for i in inline],
        marker_names=[f.filename for f in files],
        plan=plan,
        plan_facts=facts,
        inline_indices=inline,
        profile=profile,
    )


@pytest.mark.asyncio
async def test_a_user_turn_returns_at_once(flag_on, monkeypatch):
    pins = []
    monkeypatch.setattr(document_cap, "pin_native", lambda fmt, raw: pins.append(fmt))
    attachments = _attachments(_File("a.docx", "application/octet-stream", build_docx(["Hi."])))
    before = list(attachments.files_to_send)
    await routes._carry_out_forced_modes(attachments, _model())
    assert pins == [] and attachments.files_to_send == before and attachments.extracted_documents == []


@pytest.mark.asyncio
async def test_forced_native_is_pinned_so_documents_as_text_leaves_the_block(flag_on, monkeypatch):
    monkeypatch.setattr(document_cap, "_NATIVE_PINS", type(document_cap._NATIVE_PINS)())
    raw = build_docx(["Forced native."])
    attachments = _forced((_File("memo.docx", "application/octet-stream", raw), "native"))
    await routes._carry_out_forced_modes(attachments, _model())
    assert [e.mode for e in attachments.plan.entries] == ["native"]
    projected = document_cap.project_document_cap(
        [{"role": "user", "content": [{"document": {"format": "docx", "name": "memo", "source": {"bytes": raw}}}]}],
        as_text=True,
    )
    assert "document" in projected[0]["content"][0]


@pytest.mark.asyncio
async def test_forced_text_pdf_becomes_its_extracted_text(monkeypatch):
    from apis.inference_api.chat.routes import ExtractedDocument, _build_extracted_documents_section

    monkeypatch.setattr(routes, "_extract_document_text", lambda f, fmt, limit: ExtractedDocument(
        filename=f.filename, text=f"{fmt}:{limit}", truncated=False, unit="page", count=2))
    pdf = _File("report.pdf", "application/pdf", b"%PDF-1.4")
    docx = _File("memo.docx", "application/octet-stream", build_docx(["x"]))
    attachments = _forced((pdf, "text"), (docx, None))
    await routes._carry_out_forced_modes(attachments, _model())
    assert [f.filename for f in attachments.files_to_send] == ["memo.docx"]
    assert attachments.inline_indices == [1]
    [doc] = attachments.extracted_documents
    assert doc.forced and doc.text == f"pdf:{routes.FORCED_TEXT_MAX_CHARS}"
    section = _build_extracted_documents_section(attachments.extracted_documents, document_read_available=True)
    assert "reads text only" not in section and section.startswith("_The attached document(s) below")


@pytest.mark.asyncio
async def test_forced_text_docx_rides_the_projection_where_it_renders(flag_on, rendered):
    raw = build_docx(["Forced text."])
    attachments = _forced((_File("memo.docx", "application/octet-stream", raw), "text"))
    await routes._carry_out_forced_modes(attachments, _model())
    assert [f.filename for f in attachments.files_to_send] == ["memo.docx"] and not attachments.extracted_documents
    await _prerender_documents_as_text(attachments, _model())
    assert [(fmt, data) for fmt, data, _ in rendered] == [("docx", raw)]


@pytest.mark.asyncio
@pytest.mark.parametrize("token_profile", [False, True])
async def test_a_pdf_for_a_model_that_refuses_pdfs_becomes_its_text(monkeypatch, token_profile):
    """The GPT-6.2 family 400s on a native PDF ("does not support PDF input");
    the PDF goes as its extracted text and the image beside it stays native."""
    from apis.inference_api.chat.routes import ExtractedDocument, _build_extracted_documents_section
    from apis.shared.files.attachment_plan import legacy_profile, no_native_pdf_text_limit, token_profile as tp

    calls = []

    def extract(f, fmt, limit):
        calls.append((f.filename, fmt, limit))
        return ExtractedDocument(filename=f.filename, text="TOKEN-ZX9", truncated=False, unit="page", count=1)

    monkeypatch.setattr(routes, "_extract_document_text", extract)
    profile = tp() if token_profile else legacy_profile()
    pdf = _File("smoke.pdf", "application/pdf", b"%PDF-1.4 tiny")
    image = _File("p.png", "image/png", b"\x89PNG")
    attachments = _attachments(pdf, image, profile=profile)
    model = _model(provider="bedrock-responses", model_id="us.openai.gpt-6.2-sol")

    await routes._adapt_attachments_for_model(attachments, model)
    routes._carry_out_token_plan(attachments, model)
    await routes._carry_out_forced_modes(attachments, model)

    assert [f.filename for f in attachments.files_to_send] == ["p.png"]
    assert [e.reason for e in attachments.plan.entries][0] == "no_native_pdf"
    [(name, fmt, limit)] = calls
    assert (name, fmt) == ("smoke.pdf", "pdf")
    assert limit == no_native_pdf_text_limit(attachments.model_facts, profile)
    [doc] = attachments.extracted_documents
    assert doc.pdf_as_text and not doc.forced
    section = _build_extracted_documents_section(attachments.extracted_documents, document_read_available=True)
    assert section.startswith("_The selected model can't read PDF files")
    assert "TOKEN-ZX9" in section


@pytest.mark.asyncio
async def test_a_model_that_reads_pdfs_keeps_them_native(monkeypatch):
    monkeypatch.setattr(routes, "_extract_document_text", lambda *a: pytest.fail("no extraction"))
    pdf = _File("smoke.pdf", "application/pdf", b"%PDF-1.4 tiny")
    attachments = _attachments(pdf)
    model = _model(provider="bedrock-responses", model_id="us.openai.gpt-6.1-sol")

    await routes._carry_out_forced_modes(attachments, model)

    assert [f.filename for f in attachments.files_to_send] == ["smoke.pdf"]
    assert attachments.model_facts.native_pdf is True
