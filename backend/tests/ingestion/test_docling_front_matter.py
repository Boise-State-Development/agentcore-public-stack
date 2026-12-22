"""Leading YAML front matter reaches Docling as ordinary text.

Docling 2.159 drops a leading `---` block from Markdown, which plain text is also
converted as, so a title, owner or date held there would vanish from the
knowledge base.
"""

from __future__ import annotations

import pytest

MARKDOWN = "text/markdown"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "mime"),
    [("policy.md", MARKDOWN), ("policy.markdown", MARKDOWN), ("memo.txt", "text/plain")],
)
async def test_front_matter_loses_only_its_fences(converter_input, filename, mime):
    source = b"---\ntitle: Travel policy\nowner: Finance\n---\n# Travel\n\nBody.\n"

    converted = await converter_input(source, filename, mime)

    assert converted == b"title: Travel policy\nowner: Finance\n\n# Travel\n\nBody.\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (b"\xef\xbb\xbf---\ntitle: A\n---\nBody.\n", b"title: A\n\nBody.\n"),
        (b"---\r\ntitle: A\r\n---\r\nBody.\r\n", b"title: A\r\n\nBody.\r\n"),
        (b"---\ntitle: A\n...\nBody.\n", b"title: A\n\nBody.\n"),
    ],
    ids=["byte-order-mark", "windows-newlines", "dots-close-the-block"],
)
async def test_front_matter_variants(converter_input, source, expected):
    assert await converter_input(source, "policy.md", MARKDOWN) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source",
    [
        b"# Title\n\n---\nkey: value\n---\n\nBody.\n",
        b"---\n\nA rule, then text.\n\n---\n",
        b"---\nnever closed\n",
    ],
    ids=["not-leading", "thematic-break", "unclosed"],
)
async def test_other_dashes_are_untouched(converter_input, source):
    assert await converter_input(source, "policy.md", MARKDOWN) == source
