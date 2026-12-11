"""``GET /files`` carries a document's token estimate from its row's facts (workflow-runs spec §19, PR-W.1)."""

from decimal import Decimal

from apis.shared.files.models import FileMetadata, FileResponse


def _meta(mime: str = "application/pdf", *, facts=None, page_count=None) -> FileMetadata:
    return FileMetadata(
        upload_id="up-1",
        user_id="u1",
        session_id="s1",
        filename="proposal.pdf",
        mime_type=mime,
        size_bytes=134_392,
        s3_key="k",
        s3_bucket="b",
        status="ready",
        facts=facts,
        page_count=page_count,
    )


def test_a_prepared_pdf_reports_text_plus_page_images_and_its_pages():
    facts = {"version": Decimal(1), "tokens": {"text": Decimal(29_954), "native": Decimal(36_000)}, "pages": Decimal(24)}
    resp = FileResponse.from_metadata(_meta(facts=facts)).model_dump(by_alias=True)
    assert (resp["estimatedTokens"], resp["pages"]) == (65_954, 24)


def test_a_docx_reports_its_text_only():
    facts = {"version": 1, "tokens": {"text": 4_000, "native": 9_000}, "pages": None}
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    resp = FileResponse.from_metadata(_meta(mime, facts=facts)).model_dump(by_alias=True)
    assert (resp["estimatedTokens"], resp["pages"]) == (4_000, None)


def test_a_file_without_facts_reports_none_and_never_reads_the_file():
    resp = FileResponse.from_metadata(_meta(page_count=12)).model_dump(by_alias=True)
    assert (resp["estimatedTokens"], resp["pages"]) == (None, 12)
    assert (resp["textTokens"], resp["pageImageTokens"]) == (None, None)


def test_a_pdf_reports_the_parts_a_model_is_billed_for():
    """The 32-page, 509 KB PDF of the dev run of 2026-12-01: ``estimatedTokens`` is floored by
    bytes / 4 and said 148,667; Sonnet 5.5 and Opus 5.5 were billed about 80,000 for it."""
    from apis.shared.files.document_estimate import facts_tokens, token_facts
    from apis.shared.files.tokenizer_costs import PDF_PAGE_IMAGE_TOKENS, text_cost, tokenizer_factor

    facts = {"version": 1, "tokens": {"text": 21_427, "native": 127_240}, "pages": 32}
    meta = _meta(facts=facts)
    resp = FileResponse.from_metadata(meta).model_dump(by_alias=True)

    assert resp["estimatedTokens"] == 148_667
    assert (resp["textTokens"], resp["pageImageTokens"]) == (21_427, 32 * PDF_PAGE_IMAGE_TOKENS)
    # The parts add up to the planner's own per-model cost, whichever tokenizer the model uses.
    for model_id in ("us.anthropic.claude-sonnet-5-5", "us.anthropic.claude-haiku-4-5-20251001-v1:0"):
        billed = text_cost(resp["textTokens"], tokenizer_factor(model_id)) + resp["pageImageTokens"]
        assert billed == facts_tokens(token_facts(meta), model_id=model_id)
    assert text_cost(21_427, tokenizer_factor("us.anthropic.claude-sonnet-5-5")) + resp["pageImageTokens"] == 80_078


def test_a_pdf_with_no_page_count_falls_back_to_the_rows_image_estimate():
    facts = {"version": 1, "tokens": {"text": 1_000, "native": 9_000}, "pages": None}
    resp = FileResponse.from_metadata(_meta(facts=facts)).model_dump(by_alias=True)
    assert (resp["textTokens"], resp["pageImageTokens"]) == (1_000, 9_000)


def test_a_docx_has_no_page_images():
    facts = {"version": 1, "tokens": {"text": 4_000, "native": 9_000}, "pages": None}
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    resp = FileResponse.from_metadata(_meta(mime, facts=facts)).model_dump(by_alias=True)
    assert (resp["textTokens"], resp["pageImageTokens"]) == (4_000, 0)
