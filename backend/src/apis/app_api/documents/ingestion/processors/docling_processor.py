import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Coroutine, List, Optional

logger = logging.getLogger(__name__)

# Set environment variables for model caching and performance
# We do this conditionally, but since we set these in the Dockerfile,
# this acts as a failsafe for local testing vs Lambda.
if os.environ.get("AWS_EXECUTION_ENV"):
    os.environ.setdefault("DOCLING_ARTIFACTS_PATH", "/opt/ml/models/docling-artifacts")
    os.environ.setdefault("HF_HOME", "/opt/ml/models/huggingface")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("USE_NNPACK", "0")


def _ensure_tiktoken_cache():
    """
    Copy baked tiktoken files from Read-Only /opt to Writable /tmp
    This prevents the 'Read-only file system' error.
    """
    # Where we baked them in Docker
    source_dir = Path("/opt/ml/models/tiktoken_cache")
    # Where tiktoken is looking (from ENV var)
    target_dir = Path("/tmp/tiktoken_cache")

    if not target_dir.exists():
        if source_dir.exists():
            logger.info(f"Copying tiktoken cache from {source_dir} to {target_dir}")
            shutil.copytree(source_dir, target_dir)
        else:
            logger.warning(f"Baked tiktoken cache not found at {source_dir}. Library may try to download (and fail offline).")


DOCLING_SUPPORTED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/msword",
    "application/vnd.oasis.opendocument.text",
    "text/plain",
    "text/rtf",
    "text/markdown",
    "text/csv",
    "text/html",
    "text/xml",
    "application/json",
    "application/xml",
    "application/xhtml+xml",
    "text/asciidoc",
}

DOCLING_SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".pptx",
    ".xlsx",
    ".doc",
    ".odt",
    ".txt",
    ".md",
    ".sql",
    ".rtf",
    ".markdown",
    ".csv",
    ".html",
    ".htm",
    ".xhtml",
    ".xml",
    ".json",
    ".asciidoc",
    ".adoc",
    ".asc",
}

TEXT_BASED_MIME_TYPES = {
    "text/plain",
    "text/markdown",
    "text/csv",
    "text/html",
    "text/xml",
    "application/json",
    "application/xml",
    "application/xhtml+xml",
    "text/asciidoc",
}


def _get_file_extension(filename: Optional[str], mime_type: str) -> str:
    # (Your existing logic is fine here)
    if filename:
        ext = os.path.splitext(filename)[1].lower()
        if ext in DOCLING_SUPPORTED_EXTENSIONS:
            return ext

    mime_to_ext = {
        "application/pdf": ".pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
        "application/msword": ".doc",
        "application/vnd.oasis.opendocument.text": ".odt",
        "text/plain": ".txt",
        "text/markdown": ".md",
        "text/rtf": ".rtf",
        "text/csv": ".csv",
        "text/html": ".html",
        "application/xhtml+xml": ".xhtml",
        "text/xml": ".xml",
        "application/xml": ".xml",
        "application/json": ".json",
        "text/asciidoc": ".asciidoc",
    }
    return mime_to_ext.get(mime_type, ".txt")


def _ensure_utf8_bytes(file_bytes: bytes, mime_type: str) -> bytes:
    """
    Ensure the file content is valid UTF-8.
    If not, attempt to decode with other common encodings and re-encode to UTF-8.
    """
    # 1. Try UTF-8 first (fast path)
    try:
        file_bytes.decode("utf-8")
        return file_bytes
    except UnicodeDecodeError:
        pass

    logger.info(f"File ({mime_type}) is not valid UTF-8. Attempting to detect encoding...")

    # 2. Try other common encodings
    encodings_to_try = ["cp1252", "latin-1", "utf-16"]

    for enc in encodings_to_try:
        try:
            text = file_bytes.decode(enc)
            logger.info(f"Successfully decoded file using {enc}. converting to UTF-8.")
            return text.encode("utf-8")
        except UnicodeDecodeError:
            continue

    # 3. Last resort: Force UTF-8 with replacement
    logger.warning(f"Could not detect encoding for {mime_type}. Forcing UTF-8 with replacement (potential data loss).")
    return file_bytes.decode("utf-8", errors="replace").encode("utf-8")


# A leading "---" fenced block, matched the way Docling's Markdown backend does.
_FRONT_MATTER = re.compile(
    rb"\A(?:\xef\xbb\xbf)?---[ \t]*\r?\n(?![ \t]*\r?\n)(.*?)^(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)",
    re.DOTALL | re.MULTILINE,
)


def _keep_front_matter(file_bytes: bytes) -> bytes:
    """
    Turn leading YAML front matter into an ordinary paragraph.

    Docling drops the block, so a title, owner or effective date held there would
    never reach the knowledge base. Only the two fences are removed: left in, the
    closing one would make the block a heading, which is dropped when it has no body.
    """
    return _FRONT_MATTER.sub(lambda match: match.group(1) + b"\n", file_bytes, count=1)


# Changed return type hint to allow returning list of chunks (Preferred)
# or string (Legacy)
async def process_with_docling(
    file_bytes: bytes, mime_type: str, filename: Optional[str] = None, progress_callback: Optional[Callable[[int], Coroutine[Any, Any, None]]] = None
) -> List[str]:
    """
    Extract and chunk text using Docling.

    Args:
        file_bytes: Document file content
        mime_type: MIME type of the document
        filename: Optional filename
        progress_callback: Optional async callback function(chunk_count) called periodically during chunking

    Returns: A LIST of text chunks (preserving semantic boundaries).
    """

    logger.info(f"Docling processor initialized...starting to process document...")

    # SQL is plain text. Browsers label it application/sql or nothing, so route it by extension.
    if filename and filename.lower().endswith(".sql"):
        mime_type = "text/plain"

    # Normalize text encoding if it's a text format
    if mime_type in TEXT_BASED_MIME_TYPES:
        file_bytes = _ensure_utf8_bytes(file_bytes, mime_type)

    # CSV-specific path: bypass Docling, use row-based chunker
    if mime_type == "text/csv" or (filename and filename.lower().endswith(".csv")):
        logger.info("Detected CSV file, using CSV-specific chunker (bypassing Docling)")
        _ensure_tiktoken_cache()
        from .csv_chunker import chunk_csv

        chunks = chunk_csv(file_bytes, max_tokens=900)

        if progress_callback:
            await progress_callback(len(chunks))

        logger.info(f"CSV chunking complete. Total chunks: {len(chunks)}")
        return chunks

    # XLSX-specific path: convert sheets to CSV, then use row-based chunker
    if mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" or (filename and filename.lower().endswith(".xlsx")):
        logger.info("Detected XLSX file, using XLSX-specific chunker (bypassing Docling)")
        _ensure_tiktoken_cache()
        from .xlsx_chunker import chunk_xlsx

        chunks = chunk_xlsx(file_bytes, max_tokens=900)

        if progress_callback:
            await progress_callback(len(chunks))

        logger.info(f"XLSX chunking complete. Total chunks: {len(chunks)}")
        return chunks

    # Import inside function to avoid heavy load at cold start if not needed immediately
    import torch

    # Disable NNPACK if available (not present in CPU-only PyTorch builds)
    if hasattr(torch.backends, "nnpack"):
        torch.backends.nnpack.enabled = False
        logger.info(f"Disabled torch.backends.nnpack (torch.backends.nnpack.enabled = {torch.backends.nnpack.enabled})")
    else:
        logger.info("torch.backends.nnpack not available in this PyTorch build (CPU-only version)")

    import tiktoken
    from docling.chunking import HybridChunker
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableStructureOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.transforms.chunker.tokenizer.openai import OpenAITokenizer

    ext = _get_file_extension(filename, mime_type)

    # Plain text has no InputFormat of its own in Docling 2.x. A ".txt" suffix is
    # listed under both MD and XML_USPTO, so Docling refuses to pick from the
    # extension, sniffs the content, and only resolves text/plain to XML_USPTO
    # when the bytes start with "PATN". Anything else yields format=None and
    # DocumentConverter.convert raises "File format not allowed", which failed
    # every ordinary .txt upload. Writing the temp file as ".md" routes it to the
    # Markdown backend unambiguously; plain prose is valid Markdown, so the
    # extracted text is unchanged.
    if ext == ".txt" or mime_type == "text/plain":
        logger.info("Plain text input detected; handing to Docling as Markdown so it resolves to a supported format")
        ext = ".md"

    if ext in (".md", ".markdown"):
        file_bytes = _keep_front_matter(file_bytes)

    # Docling reads Word paragraphs through python-docx, which only sees runs that
    # are direct children of the paragraph. Tracked changes sit one level down,
    # inside w:ins / w:del, so both sides of every change would vanish. Writing
    # them out as "[deleted: ...]" / "[inserted: ...]" text first keeps the redline
    # readable. Documents without tracked changes come back as None and convert
    # from their original bytes.
    if ext == ".docx":
        from apis.shared.kb_backend.docx_revisions import annotate_tracked_changes

        annotated = annotate_tracked_changes(file_bytes)
        if annotated is not None:
            logger.info("Word document has tracked changes; converting an annotated copy")
            file_bytes = annotated

    # Create a temp file
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp_file:
        try:
            tmp_file.write(file_bytes)
            tmp_file.flush()
            tmp_file_path = tmp_file.name
            # Close our handle before the converter reopens the file by path and
            # before the unlink below; Windows refuses both while it is open.
            # The context manager's own close() is then a no-op.
            tmp_file.close()

            if mime_type == "application/pdf" or tmp_file_path.lower().endswith(".pdf"):
                logger.info(f"Using PDF specific options...")
                pipeline_options = PdfPipelineOptions(
                    do_ocr=False,  # Disable OCR
                    do_table_structure=False,  # Disable table structure detection
                    generate_page_images=False,  # Don't generate page images
                    images_scale=0.5,
                )

                # Create converter with PDF-specific options
                converter = DocumentConverter(
                    allowed_formats=[InputFormat.PDF], format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)}
                )
                logger.info(f"PDF specific options configured: OCR disabled, table structure disabled")
            else:
                logger.info(f"Using standard DocumentConverter for {mime_type}")
                converter = DocumentConverter()

            logger.info(f"Converting document {filename or 'temp'}...")

            # NOW this works because both branches created a 'DocumentConverter'
            result = converter.convert(tmp_file_path)
            dl_doc = result.document

            # Different formats have different structures
            page_count = len(dl_doc.pages) if dl_doc.pages else 0
            if page_count > 0:
                logger.info(f"Document converted successfully. Pages: {page_count}")
            else:
                # DOCX, TXT, etc. don't have explicit pages
                logger.info(f"Document converted successfully. Format: {mime_type}")

            _ensure_tiktoken_cache()
            enc = tiktoken.get_encoding("cl100k_base")

            tokenizer = OpenAITokenizer(tokenizer=enc, max_tokens=8192)

            chunker = HybridChunker(tokenizer=tokenizer, max_tokens=1024, merge_peers=True)

            logger.info(f"Starting chunking process...")
            logger.info(f"Progress callback provided: {progress_callback is not None}")
            chunk_iter = chunker.chunk(dl_doc=dl_doc)

            text_parts = []
            chunk_count = 0
            last_update_time = time.time()
            UPDATE_INTERVAL_SECONDS = 2.0  # Update at most every 2 seconds
            UPDATE_INTERVAL_CHUNKS = 10  # Update every 10 chunks

            for chunk in chunk_iter:
                enriched_text = chunker.contextualize(chunk=chunk)
                if enriched_text:
                    text_parts.append(enriched_text)
                    chunk_count += 1

                    # Check if we should update progress
                    current_time = time.time()
                    time_since_update = current_time - last_update_time
                    should_update = chunk_count % UPDATE_INTERVAL_CHUNKS == 0 or time_since_update >= UPDATE_INTERVAL_SECONDS

                    if should_update and progress_callback:
                        try:
                            logger.debug(f"Calling progress callback for {chunk_count} chunks")
                            # Call progress callback with current count
                            await progress_callback(chunk_count)
                            last_update_time = current_time
                            logger.debug(f"Progress callback completed for {chunk_count} chunks")
                        except Exception as e:
                            # Log but don't fail chunking if status update fails
                            logger.error(f"Failed to update chunking progress: {e}", exc_info=True)

                    # Log progress every 10 chunks to avoid excessive logging
                    if chunk_count % 10 == 0:
                        logger.info(f"Processed {chunk_count} chunks so far...")

            logger.info(f"Chunking complete. Total chunks created: {len(text_parts)}")

            if not text_parts:
                logger.warning(f"No text extracted from {mime_type}")
                return []

            return text_parts

        except Exception as e:
            logger.error(f"Docling processing failed: {str(e)}")
            raise e
        finally:
            if os.path.exists(tmp_file_path):
                os.unlink(tmp_file_path)


def is_docling_supported(mime_type: str, filename: Optional[str] = None) -> bool:
    if mime_type in DOCLING_SUPPORTED_MIME_TYPES:
        return True
    if filename:
        ext = os.path.splitext(filename)[1].lower()
        return ext in DOCLING_SUPPORTED_EXTENSIONS
    return False
