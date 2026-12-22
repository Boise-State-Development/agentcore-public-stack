"""The legacy pipeline hands Docling an annotated copy of a tracked-changes .docx.

Docling is not installed in the test environment (it lives in the rag-ingestion
image only), so `converter_input` stubs it and returns the bytes it was given.
That is the whole contract here: what Docling does with a well-formed .docx is
Docling's business; which .docx it receives is ours.
"""

from __future__ import annotations

import pytest

from tests.shared.docx_fixtures import (
    build_docx,
    deleted,
    inserted,
    paragraph,
    python_docx_paragraphs,
    run,
)


@pytest.mark.asyncio
async def test_a_redline_is_converted_from_an_annotated_copy(converter_input):
    redline = build_docx(
        paragraph(run("Payment within "), deleted("thirty (30)"), inserted("ninety (90)"), run(" days."))
    )

    converted = await converter_input(redline)

    assert converted != redline
    assert python_docx_paragraphs(converted)[1:] == [
        "Payment within [deleted: thirty (30)][inserted: ninety (90)] days."
    ]


@pytest.mark.asyncio
async def test_a_docx_without_revisions_is_converted_from_its_original_bytes(converter_input):
    plain = build_docx(paragraph(run("Nothing changed here.")))

    assert await converter_input(plain) == plain


@pytest.mark.asyncio
async def test_a_docx_identified_by_mime_type_alone_is_annotated(converter_input):
    redline = build_docx(paragraph(deleted("old"), inserted("new")))

    converted = await converter_input(redline, filename=None)

    assert "[deleted: old][inserted: new]" in python_docx_paragraphs(converted)[1]
