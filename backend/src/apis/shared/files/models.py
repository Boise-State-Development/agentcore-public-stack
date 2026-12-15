"""
File Upload Models

Pydantic models for file upload metadata, requests, and responses.
Supports the pre-signed URL upload flow for S3.
"""

import os
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, ConfigDict
from apis.shared.timestamps import from_iso, to_iso


class FileStatus(str, Enum):
    """Upload status for a file."""
    PENDING = "pending"  # Pre-signed URL generated, awaiting upload
    READY = "ready"      # Upload complete, file is ready for use
    FAILED = "failed"    # Upload failed or timed out


# =============================================================================
# Allowed File Types (Bedrock-compliant)
# =============================================================================

ALLOWED_MIME_TYPES = {
    # Documents
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/plain": "txt",
    "text/html": "html",
    "text/csv": "csv",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "text/markdown": "md",
    # Images (Bedrock-supported)
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/gif": "gif",
    "image/webp": "webp",
}

ALLOWED_EXTENSIONS = {
    # Documents
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".html": "text/html",
    ".csv": "text/csv",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".md": "text/markdown",
    ".sql": "text/plain",
    # Images
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


#: Images no model reads, accepted for a chat upload only because admission
#: always converts them: the upload stores a PNG/JPEG/WebP model copy beside
#: the original (``image_downscale``) under every limits profile, and refuses
#: the file if it cannot. They stay out of :data:`ALLOWED_MIME_TYPES`, which
#: folder walks, KB documents and ``run_code`` saves also read, and which
#: would send the bytes on as uploaded.
CONVERTED_IMAGE_MIME_TYPES = {
    "image/avif": "avif",
}

CONVERTED_IMAGE_EXTENSIONS = {
    ".avif": "image/avif",
}


def is_converted_image_mime_type(mime_type: str) -> bool:
    """An image format a chat upload converts before any model sees it."""
    return (mime_type or "").lower().split(";")[0].strip() in CONVERTED_IMAGE_MIME_TYPES


def get_file_format(mime_type: str) -> Optional[str]:
    """Get Bedrock document format from MIME type."""
    return ALLOWED_MIME_TYPES.get(mime_type)


def is_allowed_mime_type(mime_type: str) -> bool:
    """Check if MIME type is allowed for upload."""
    return mime_type in ALLOWED_MIME_TYPES


# =============================================================================
# Tabular File Detection
# =============================================================================

# Tabular files (CSV, XLSX) are routed to the spreadsheet analysis tools
# (list_spreadsheets, analyze_spreadsheet) instead of being sent inline as
# Bedrock document content blocks. Two reasons:
#   1. XLSX files compress well on disk but expand dramatically when Bedrock
#      parses them internally. A 1.4MB xlsx can exceed Bedrock's 4.5MB
#      document-content limit and crash the turn with ValidationException
#      (see #206).
#   2. Even when under the limit, sending raw tabular bytes as a document
#      block is wasteful — the model does pandas-quality aggregation poorly
#      from text-rendered tables. analyze_spreadsheet runs real Python on
#      the real file and is cheaper in tokens and more accurate.

TABULAR_MIME_TYPES = frozenset({
    "text/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
})

TABULAR_EXTENSIONS = frozenset({".csv", ".xls", ".xlsx"})


def is_tabular_file(filename: str, mime_type: str) -> bool:
    """Return True when the file should be handled by spreadsheet tools
    rather than sent inline as a Bedrock document block.
    """
    if mime_type and mime_type.lower() in TABULAR_MIME_TYPES:
        return True
    if filename:
        lower = filename.lower()
        for ext in TABULAR_EXTENSIONS:
            if lower.endswith(ext):
                return True
    return False


def spreadsheet_max_file_size() -> int:
    """Upload cap for a tabular file (csv, xls, xlsx).

    A spreadsheet never goes inline: it is read by ``analyze_spreadsheet`` in
    Code Interpreter, whose own download cap is ``ANALYZE_MAX_FILE_SIZE_BYTES``
    (25 MB). The 4 MB general cap is sized for an inline document block, so
    applying it here refused files the tool would have read. Same default as
    the tool, so admission is never the smaller of the two.
    """
    return int(os.environ.get("FILE_UPLOAD_MAX_SIZE_BYTES_SPREADSHEET", 25 * 1024 * 1024))


# =============================================================================
# Presentation File Detection
# =============================================================================

# PowerPoint files are routed to the PowerPoint presentation tools
# (list_powerpoint_presentations, read_powerpoint_presentation) instead of
# being sent inline as Bedrock document content blocks. Unlike the tabular
# carve-out below, this one is not a size optimization — it is mandatory:
# Bedrock's Converse `DocumentFormat` enum has no `pptx` member (pdf, csv,
# doc, docx, xls, xlsx, html, txt, md are the only accepted values), so an
# inline .pptx fails the whole turn with a ValidationException. The tools are
# the only path that works.
#
# read_powerpoint_presentation extracts slide text, tables and speaker notes
# with python-pptx inside Code Interpreter, which is also far cheaper in
# tokens than shipping raw OOXML bytes would be even if Bedrock accepted them.
#
# Uploads are gated to keep this reachable: `.pptx` is in ALLOWED_MIME_TYPES
# above, and the frontend allowlist in `file-upload.service.ts` must stay in
# sync — drift there is what made .pptx un-uploadable while the create-deck
# tool's own error text told users to "upload a .pptx template first".

PRESENTATION_MIME_TYPES = frozenset({
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
})

PRESENTATION_EXTENSIONS = frozenset({".pptx"})


def is_presentation_file(filename: str, mime_type: str) -> bool:
    """Return True when the file should be handled by the PowerPoint tools
    rather than sent inline as a Bedrock document block.
    """
    if mime_type and mime_type.lower() in PRESENTATION_MIME_TYPES:
        return True
    if filename:
        lower = filename.lower()
        for ext in PRESENTATION_EXTENSIONS:
            if lower.endswith(ext):
                return True
    return False


# Bedrock's /ConverseStream imposes a 4.5MB hard limit on each document
# content block's *internal* representation. Non-tabular formats (PDF, docx,
# txt, md) don't inflate much, but we leave margin for per-request overhead
# and for cumulative size across attachments. Rejecting inline files above
# this threshold with a friendly message is better than a raw AWS
# ValidationException mid-stream.
INLINE_DOCUMENT_MAX_BYTES = int(
    os.environ.get("INLINE_DOCUMENT_MAX_BYTES", 4 * 1024 * 1024)  # 4MB
)

# Ceiling for a reference-class document (docs/specs/large-document-attachments.md
# §4 "Size classes", §9 D1). A product choice, not an AWS limit: it bounds the
# preparation Lambda's memory and time, the size of the ``_derived/`` sidecars
# ``document_read`` reads, and per-user storage. Raising it means re-measuring
# preparation, nothing else (the managed KB connector's own default is 500 MB).
LARGE_DOCUMENT_MAX_BYTES = int(
    os.environ.get("LARGE_DOCUMENT_MAX_BYTES", 50 * 1024 * 1024)  # 50MB
)

# How a file row reaches the model (drive-folder spec §4.3). ``inline`` is the
# default and what every row written before the field existed reads as: the
# size rule alone decides. ``reference`` is set at import for a file from an
# attached folder, so it is prepared and read on demand whatever its size.
DELIVERY_INLINE = "inline"
DELIVERY_REFERENCE = "reference"
Delivery = Literal["inline", "reference"]

# The fixture-only override (docs/specs/unified-attachment-delivery.md §8.2):
# DynamoDB ``deliveryOverride`` on a file row forces the planner's mode for that
# file (``attachment_plan.FORCEABLE_MODES``), so an eval can hold a question
# fixed and vary only the delivery. Separate from ``delivery`` above, which the
# folder import sets for real users. Only a direct row write sets it: no request
# field, no app-api route and no ``FileUploadService`` method takes it
# (``tests/apis/shared/files/test_delivery_override_is_fixture_only.py``).
DELIVERY_OVERRIDE_VALUES = frozenset({"native", "text", "on_demand", "search"})


def is_reference_document(meta: "FileMetadata") -> bool:
    """Whether ``meta`` is attached by reference rather than inline.

    The one predicate for the reference class (large-document spec §4): a
    document ``document_read`` can read (pdf, docx, txt, md, html) that either
    was stored with ``delivery="reference"`` (a file from an attached folder,
    drive-folder spec §4.3: by reference whatever its size) or whose size is
    over ``INLINE_DOCUMENT_MAX_BYTES`` and at most ``LARGE_DOCUMENT_MAX_BYTES``.
    Such a file never rides inline: the upload enqueues it for preparation
    instead of building a digest in-process, and ``document_read`` reads its
    ``_derived/`` sidecars. Other documents stay inline-class; larger ones are
    refused at upload. ``delivery`` never promotes a spreadsheet, a deck or an
    image: those have no sidecars to read, and their tools read the original.
    """
    # Function-local: document_read imports this module, and the format
    # classification (tabular and presentation carve-outs included) must stay
    # the one ``document_read`` itself uses.
    from .document_read import document_format_for

    if document_format_for(meta.mime_type, meta.filename) is None:
        return False
    if meta.delivery == DELIVERY_REFERENCE:
        return True
    return INLINE_DOCUMENT_MAX_BYTES < meta.size_bytes <= LARGE_DOCUMENT_MAX_BYTES


# A turn's inline attachments are persisted as ONE message, and the message —
# not the file — is what AgentCore Memory bounds. Anything over the SDK's
# ~72 KB conversational limit is written as a base64 ``blob`` payload, so raw
# attachment bytes inflate by 4/3 on the way in and are then held to the
# 10 MB event quota. 10 MB × 3/4 = 7.5 MB of raw bytes per turn is the break
# point. Above it ``create_message`` raises ``SessionException`` — a hole in
# history — which is strictly worse than the per-file oversized note, so the
# turn is trimmed to this budget *before* it is built. Prod measurement
# (docs/specs/document-context-offload-validation.md, Claim 7): ~1.3–1.4% of
# attachment turns exceed it, several with only 3–4 files, so the per-file
# cap above and the SPA's 5-file cap do not protect on their own.
# ``0`` (or any non-positive value) disables the aggregate budget.
#
# Why 7.0 MB and not the 7.5 MB the arithmetic above suggests: base64 of N raw
# bytes is ``4*ceil(N/3)``, so 7,500,000 encodes to **exactly 10,000,000** — the
# quota itself, with nothing left for the event's JSON envelope (role, content
# keys, the prompt text block, per-file metadata, the wrapper). A guard whose
# default sits precisely on the break point it exists to stay under does not
# prevent the failure it was written for. 7,000,000 encodes to 9,333,336 and
# leaves ~666 KB of headroom, which comfortably covers the envelope while still
# admitting every attachment turn measured in prod (p90 cluster 2.58 MB, largest
# legitimate 29.89 MB — already over either number and correctly trimmed).
INLINE_ATTACHMENTS_MAX_TOTAL_BYTES = int(
    os.environ.get("INLINE_ATTACHMENTS_MAX_TOTAL_BYTES", 7_000_000)  # 7.0MB
)

# Characters of extracted text one turn hands a model whose catalog row
# declares TEXT input only, across every document attached to that turn
# (``_adapt_attachments_for_model`` in ``inference_api/chat/routes.py``). Such a
# model rejects document blocks outright, so the text layer goes in the user
# message instead — where, unlike a document block, restore does not swap it
# for a digest, so it stays in the prefix for the life of the session (cached
# reads after the first turn, until compaction rolls it up). 60,000 chars is
# ~15k tokens at chars/4: a ~20-page text PDF whole. A longer document gets an
# excerpt (``document_digest.text_sample``), and ``document_read`` fetches the
# exact part.
TEXT_ONLY_DOCUMENTS_MAX_CHARS = int(
    os.environ.get("TEXT_ONLY_DOCUMENTS_MAX_CHARS", 60_000)
)

# Files per message. The SPA enforces the same number client-side
# (``MAX_FILES_PER_MESSAGE`` in file-upload.service.ts); this is the server
# side of it, shared by the ``file_upload_ids`` resolver and the direct
# ``files`` path so a sixth file is reported to the user instead of silently
# truncated. ``0`` (or any non-positive value) disables the count cap.
MAX_FILES_PER_MESSAGE = int(
    os.environ.get("FILE_UPLOAD_MAX_FILES_PER_MESSAGE", 5)
)


# A file shared into a linked conversation by reference (handoffs spec §4.9).
# The reference row is an ordinary file row in the receiving conversation with
# ``source = "linked"`` and ``linkedFrom`` naming the original; it shares the
# original's ``s3Key`` and never owns bytes, quota or derived state.
SOURCE_LINKED = "linked"


class LinkedFrom(BaseModel):
    """The original a reference row points at (``linkedFrom`` on the row)."""

    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(..., alias="sessionId", description="The conversation the original lives in")
    upload_id: str = Field(..., alias="uploadId", description="The original's upload id")
    from_title: str = Field("", alias="fromTitle", description="That conversation's title when the reference was made")

    def to_item(self) -> dict:
        return {"sessionId": self.session_id, "uploadId": self.upload_id, "fromTitle": self.from_title}

    @classmethod
    def from_item(cls, value: Any) -> Optional["LinkedFrom"]:
        if not isinstance(value, dict):
            return None
        session_id, upload_id = value.get("sessionId"), value.get("uploadId")
        if not (isinstance(session_id, str) and session_id and isinstance(upload_id, str) and upload_id):
            return None
        title = value.get("fromTitle")
        return cls(session_id=session_id, upload_id=upload_id, from_title=title if isinstance(title, str) else "")


def is_linked_reference(meta: "FileMetadata") -> bool:
    """Whether ``meta`` is a reference to a file in another conversation (handoffs spec §4.9).

    The one predicate the reference rules key on: deleting such a row removes the row only (never
    the shared S3 object, thumbnail or ``_derived/`` sidecars) and touches no quota; a tool that
    would change a file in place writes a new file instead; and a reader that needs derived state
    first resolves it to the original with ``resolve_linked_file``.
    """
    return getattr(meta, "linked_from", None) is not None


# =============================================================================
# Database Models (stored in DynamoDB)
# =============================================================================


def _optional_int(value) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class FileMetadata(BaseModel):
    """
    File metadata stored in DynamoDB.

    Key Schema:
      PK: USER#{userId}
      SK: FILE#{uploadId}
      GSI1PK: CONV#{sessionId}
      GSI1SK: FILE#{uploadId}
    """

    # Identity
    upload_id: str = Field(..., description="Unique identifier (timestamp-prefixed UUID)")
    user_id: str = Field(..., description="Owner user ID")
    session_id: str = Field(..., description="Associated conversation session")

    # File metadata
    filename: str = Field(..., description="Original filename")
    mime_type: str = Field(..., description="MIME type (e.g., application/pdf)")
    size_bytes: int = Field(..., description="File size in bytes")

    # S3 location
    s3_key: str = Field(..., description="Full S3 object key")
    s3_bucket: str = Field(..., description="S3 bucket name")

    # Status
    status: FileStatus = Field(default=FileStatus.PENDING)

    # Provenance: "upload" (SPA attachment flow) or the id of the agent tool
    # that produced the file (e.g. "agent", "word_document"). Display-only —
    # never part of an access decision.
    source: str = Field(default="upload", description="Origin of the file")

    # How the file reaches the model (drive-folder spec §4.3): ``inline`` lets
    # the size rule decide, as every row did before this field; ``reference``
    # makes a document-class file reference-class whatever its size, so it is
    # prepared and read through ``document_read``. Set once at import, never
    # changed. Absent on older rows, which read as ``inline``.
    delivery: Delivery = Field(default=DELIVERY_INLINE, description="inline or reference delivery")

    # Fixture-only: forces the attachment planner's mode for this file (see
    # ``DELIVERY_OVERRIDE_VALUES``). ``None`` on every row a user produced.
    delivery_override: Optional[str] = Field(None, description="Eval fixture only: forced delivery mode")

    # DocumentDigest (docs/specs/document-context-offload.md §4A), built once
    # when a document upload completes and stored as a plain map — see
    # ``apis.shared.files.document_digest``. ``None`` = never generated (files
    # uploaded before PR-2, non-documents, or the flag off). Carries model
    # prose (``abstract``) and heading text (``sections``): content-bearing,
    # denylisted in the admin projections.
    digest: Optional[dict] = Field(None, description="DocumentDigest map, when generated")

    # Preparation of a reference-class document (large-document spec §4C):
    # ``{status: pending|ready|failed, pageCount, shardPages, textBytes,
    # error?}``, written by app-api (pending) and the large-document-prepare
    # Lambda (ready / failed). ``None`` for every inline-class file. Numeric and
    # status fields only: never content.
    preparation: Optional[dict] = Field(None, description="Large-document preparation state, when queued")

    # The reference-class document's state in the shared ``attachments``
    # managed knowledge base (large-document spec §4E): ``{status:
    # queued|indexing|indexed|failed|skipped_cap|evicted|removed, indexedAt?,
    # updatedAt, error?}``, written only by the large-document pipeline.
    # ``None`` = never queued for indexing. Status fields only: never content.
    kb_index: Optional[dict] = Field(None, description="Attachments-KB index state, when queued")

    # File facts (unified-attachment-delivery spec §4.1): ``{version, class,
    # tokens: {text, native}, pages, hasTextLayer, units}``, written once per
    # set of bytes by preparation (``apis.shared.files.file_facts``). ``None``
    # until prepared, for non-documents, and with large-document attachments
    # off. Numbers and enums only: never content.
    facts: Optional[dict] = Field(None, description="File facts, once prepared")

    # The image a model is sent (unified-attachment-delivery spec §4.3,
    # ``apis.shared.files.image_downscale``): ``{version, key, mimeType,
    # sizeBytes, width, height, sourceWidth, sourceHeight, downscaled}``,
    # written once per set of bytes when an image upload completes under the
    # ``token`` profile. ``key`` is the stored downscaled copy, or the original
    # when it was sent as uploaded. ``None`` for every other file and for an
    # image uploaded under the ``legacy`` profile, which is sent as uploaded.
    model_image: Optional[dict] = Field(None, description="Model copy of an image, when one was planned")

    # A PDF's page count, read at admission under the ``token`` profile
    # (``apis.shared.files.pdf_page_count``) so a turn that arrives before the
    # file's facts can judge it by its pages. ``None`` for every other file,
    # under the ``legacy`` profile, and when the count could not be read.
    page_count: Optional[int] = Field(None, description="PDF page count read at admission")

    # A reference to a file in another of the user's conversations (handoffs
    # spec §4.9), set only on a ``source = "linked"`` row. ``None`` on every
    # file that owns its bytes. See ``is_linked_reference``.
    linked_from: Optional[LinkedFrom] = Field(None, description="The original this row references, when it is a reference")

    # Timestamps
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # TTL for DynamoDB (365 days from creation)
    ttl: Optional[int] = Field(None, description="Unix epoch for TTL expiration")

    model_config = ConfigDict(use_enum_values=True)

    @property
    def file_format(self) -> Optional[str]:
        """Get Bedrock document format from MIME type."""
        return get_file_format(self.mime_type)

    def to_dynamo_item(self) -> dict:
        """Convert to DynamoDB item format."""
        # Calculate TTL: 365 days from creation
        ttl_value = self.ttl
        if ttl_value is None:
            ttl_value = int(self.created_at.timestamp()) + (365 * 24 * 60 * 60)

        item = {
            "PK": f"USER#{self.user_id}",
            "SK": f"FILE#{self.upload_id}",
            "GSI1PK": f"CONV#{self.session_id}",
            "GSI1SK": f"FILE#{self.upload_id}",
            "uploadId": self.upload_id,
            "userId": self.user_id,
            "sessionId": self.session_id,
            "filename": self.filename,
            "mimeType": self.mime_type,
            "sizeBytes": self.size_bytes,
            "s3Key": self.s3_key,
            "s3Bucket": self.s3_bucket,
            "source": self.source,
            "status": self.status if isinstance(self.status, str) else self.status.value,
            "createdAt": to_iso(self.created_at),
            "updatedAt": to_iso(self.updated_at),
            "ttl": ttl_value,
        }
        if self.delivery != DELIVERY_INLINE:
            item["delivery"] = self.delivery
        if self.delivery_override in DELIVERY_OVERRIDE_VALUES:
            item["deliveryOverride"] = self.delivery_override
        if self.digest:
            item["digest"] = self.digest
        if self.preparation:
            item["preparation"] = self.preparation
        if self.kb_index:
            item["kbIndex"] = self.kb_index
        if self.facts:
            item["facts"] = self.facts
        if self.model_image:
            item["modelImage"] = self.model_image
        if self.page_count is not None:
            item["pageCount"] = int(self.page_count)
        if self.linked_from is not None:
            item["linkedFrom"] = self.linked_from.to_item()
        return item

    @classmethod
    def from_dynamo_item(cls, item: dict) -> "FileMetadata":
        """Create from DynamoDB item."""
        created_at = item.get("createdAt", "")
        updated_at = item.get("updatedAt", "")

        return cls(
            upload_id=item.get("uploadId", ""),
            user_id=item.get("userId", ""),
            session_id=item.get("sessionId", ""),
            filename=item.get("filename", ""),
            mime_type=item.get("mimeType", ""),
            size_bytes=int(item.get("sizeBytes", 0)),
            s3_key=item.get("s3Key", ""),
            s3_bucket=item.get("s3Bucket", ""),
            status=item.get("status", FileStatus.PENDING),
            source=item.get("source", "upload"),
            delivery=(
                DELIVERY_REFERENCE
                if item.get("delivery") == DELIVERY_REFERENCE
                else DELIVERY_INLINE
            ),
            delivery_override=(
                item.get("deliveryOverride")
                if item.get("deliveryOverride") in DELIVERY_OVERRIDE_VALUES
                else None
            ),
            created_at=from_iso(created_at) if created_at else datetime.now(timezone.utc),
            updated_at=from_iso(updated_at) if updated_at else datetime.now(timezone.utc),
            ttl=item.get("ttl"),
            digest=item.get("digest") if isinstance(item.get("digest"), dict) else None,
            preparation=item.get("preparation") if isinstance(item.get("preparation"), dict) else None,
            kb_index=item.get("kbIndex") if isinstance(item.get("kbIndex"), dict) else None,
            facts=item.get("facts") if isinstance(item.get("facts"), dict) else None,
            model_image=item.get("modelImage") if isinstance(item.get("modelImage"), dict) else None,
            page_count=_optional_int(item.get("pageCount")),
            linked_from=LinkedFrom.from_item(item.get("linkedFrom")),
        )


class UserFileQuota(BaseModel):
    """
    User's file storage quota tracking.

    Key Schema:
      PK: USER#{userId}
      SK: QUOTA
    """

    user_id: str
    total_bytes: int = Field(default=0, description="Current usage in bytes")
    file_count: int = Field(default=0, description="Total number of files")
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dynamo_item(self) -> dict:
        """Convert to DynamoDB item format."""
        return {
            "PK": f"USER#{self.user_id}",
            "SK": "QUOTA",
            "userId": self.user_id,
            "totalBytes": self.total_bytes,
            "fileCount": self.file_count,
            "updatedAt": to_iso(self.updated_at),
        }

    @classmethod
    def from_dynamo_item(cls, item: dict) -> "UserFileQuota":
        """Create from DynamoDB item."""
        updated_at = item.get("updatedAt", "")
        return cls(
            user_id=item.get("userId", ""),
            total_bytes=int(item.get("totalBytes", 0)),
            file_count=int(item.get("fileCount", 0)),
            updated_at=from_iso(updated_at) if updated_at else datetime.now(timezone.utc),
        )


# =============================================================================
# API Request Models
# =============================================================================


class PresignRequest(BaseModel):
    """Request body for POST /api/files/presign."""

    session_id: str = Field(..., validation_alias="sessionId", description="Conversation session ID")
    filename: str = Field(..., min_length=1, max_length=255, description="Original filename")
    mime_type: str = Field(..., validation_alias="mimeType", description="File MIME type")
    size_bytes: int = Field(..., validation_alias="sizeBytes", gt=0, description="File size in bytes")

    model_config = ConfigDict(populate_by_name=True)


class ImportFileRequest(BaseModel):
    """Request body for POST /api/files/import.

    Attach a file from a connected file source (a connector an admin mapped
    to a file-source adapter) to a conversation. app-api downloads it with
    the user's vaulted OAuth token and stores it exactly as a device upload.
    """

    session_id: str = Field(..., validation_alias="sessionId", description="Conversation session ID")
    connector_id: str = Field(..., validation_alias="connectorId", min_length=1, description="File-source connector id")
    file_id: str = Field(..., validation_alias="fileId", min_length=1, description="Provider-side file id")

    model_config = ConfigDict(populate_by_name=True)


# =============================================================================
# API Response Models
# =============================================================================


class PresignResponse(BaseModel):
    """Response for POST /api/files/presign."""

    upload_id: str = Field(..., alias="uploadId")
    presigned_url: str = Field(..., alias="presignedUrl")
    expires_at: str = Field(..., alias="expiresAt", description="ISO8601 expiration time")

    model_config = ConfigDict(populate_by_name=True)


class CompleteUploadResponse(BaseModel):
    """Response for POST /api/files/{uploadId}/complete."""

    upload_id: str = Field(..., alias="uploadId")
    status: str
    filename: str
    size_bytes: int = Field(..., alias="sizeBytes")

    model_config = ConfigDict(populate_by_name=True)


class PreviewUrlResponse(BaseModel):
    """Response for GET /api/files/{uploadId}/preview-url."""

    upload_id: str = Field(..., alias="uploadId")
    url: str = Field(..., description="Short-lived presigned GET URL")
    expires_at: str = Field(..., alias="expiresAt", description="ISO8601 expiration time")
    mime_type: str = Field(..., alias="mimeType")
    filename: str

    model_config = ConfigDict(populate_by_name=True)


class TextSnippetResponse(BaseModel):
    """Response for GET /api/files/{uploadId}/text-snippet."""

    upload_id: str = Field(..., alias="uploadId")
    snippet: str = Field(..., description="UTF-8 decoded text from the start of the file")
    truncated: bool = Field(..., description="True if the file was longer than the snippet limit")
    mime_type: str = Field(..., alias="mimeType")

    model_config = ConfigDict(populate_by_name=True)


class SheetPreview(BaseModel):
    """One worksheet, read into display-ready strings."""

    name: str = Field(..., description="Worksheet name as it appears on the tab")
    headers: List[str] = Field(
        ..., description="First row of the sheet, used as column labels"
    )
    rows: List[List[str]] = Field(
        ..., description="Body rows, each padded to len(headers)"
    )
    total_rows: int = Field(
        ...,
        alias="totalRows",
        description="Body rows the sheet claims to have, which may exceed len(rows)",
    )
    truncated: bool = Field(
        ..., description="True when a cap stopped the read short of the sheet's end"
    )
    truncated_by: Optional[str] = Field(
        None,
        alias="truncatedBy",
        description="Which cap fired: 'rows' or 'columns'",
    )

    model_config = ConfigDict(populate_by_name=True)


class SheetPreviewResponse(BaseModel):
    """Response for GET /api/files/{uploadId}/sheet-preview."""

    upload_id: str = Field(..., alias="uploadId")
    filename: str
    sheets: List[SheetPreview] = Field(
        ..., description="Visible worksheets, in workbook order"
    )
    truncated: bool = Field(
        ...,
        description="True when any sheet was cut short or sheets were dropped",
    )

    model_config = ConfigDict(populate_by_name=True)


# MIME types the spreadsheet reader can turn into a grid. Deliberately
# only OOXML: the pre-2007 .xls binary format needs a different library
# (xlrd), and it is not worth one for a format nothing in the product
# generates.
SHEET_PREVIEW_MIME_TYPES = frozenset({
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
})


# MIME types the thumbnail renderer can currently produce a preview image for.
# Callers should consult this set before invoking the thumbnail endpoint to
# avoid hammering the service for unsupported types.
THUMBNAIL_SUPPORTED_MIME_TYPES = frozenset({
    "application/pdf",
})


class ThumbnailResponse(BaseModel):
    """Response for GET /api/files/{uploadId}/thumbnail."""

    upload_id: str = Field(..., alias="uploadId")
    url: str = Field(..., description="Short-lived presigned GET URL for a PNG thumbnail")
    expires_at: str = Field(..., alias="expiresAt", description="ISO8601 expiration time")
    cached: bool = Field(..., description="True if served from cache, False if newly rendered")

    model_config = ConfigDict(populate_by_name=True)


#: Most ids one ``GET /files/previews`` call answers: a message's attachment limit.
MAX_PREVIEW_IDS = 20


class AttachmentPreviewsResponse(BaseModel):
    """Response for GET /api/files/previews.

    ``previews`` maps each asked id to its card preview
    (``apis/shared/files/attachment_preview.py``) or ``null``: not the
    caller's, not ready, no preview format, or not written yet (a file
    uploaded before previews existed, or one still being prepared).
    """

    previews: Dict[str, Optional[Dict[str, Any]]]


class SearchStatusResponse(BaseModel):
    """Response for GET /api/files/{upload_id}/search-status.

    Drives the SPA's large-document chip: ``preparing`` and ``indexing`` (poll
    again), ``searchable``, ``evicted`` (re-indexing on conversation open, so
    shown as indexing), ``unavailable`` and ``off`` (read on demand only).
    """

    upload_id: str = Field(..., alias="uploadId")
    status: str

    model_config = ConfigDict(populate_by_name=True)


class FileResponse(BaseModel):
    """Single file in list response."""

    upload_id: str = Field(..., alias="uploadId")
    filename: str
    mime_type: str = Field(..., alias="mimeType")
    size_bytes: int = Field(..., alias="sizeBytes")
    session_id: str = Field(..., alias="sessionId")
    status: str
    created_at: str = Field(..., alias="createdAt")
    # A reference to a file in another of the user's conversations (handoffs
    # spec §4.9): the Files panel marks it "From {fromTitle}". Absent otherwise.
    linked_from: Optional[LinkedFrom] = Field(None, alias="linkedFrom")
    # For a reference: whether its original still exists. ``None`` for every other file.
    original_available: Optional[bool] = Field(None, alias="originalAvailable")
    # What the document weighs to a model, from the row's own facts
    # (``document_estimate.facts_tokens`` with no model: ``tokens.text``, plus
    # ``tokens.native`` for a PDF sent natively), never by reading the file.
    # For an estimate shown to the user (workflow-runs spec §4, §11). ``None``
    # until the file is prepared, for a non-document, and for a reference row
    # (its facts are on the original).
    estimated_tokens: Optional[int] = Field(None, alias="estimatedTokens")
    # The same document as a model is billed for it, in the two parts a price
    # needs (``document_estimate.facts_token_parts``): its text (characters / 4,
    # billed at each model's tokenizer factor) and, for a PDF, its page images
    # (``PDF_PAGE_IMAGE_TOKENS`` a page on every model; 0 for any other
    # format). ``estimatedTokens`` is the model-neutral count, whose PDF image
    # part is floored by bytes / 4 and ran 2.5x over what a 32-page, 509 KB PDF
    # was billed on dev (2026-12-01), so a price is made from these instead.
    # ``None`` wherever ``estimatedTokens`` is.
    text_tokens: Optional[int] = Field(None, alias="textTokens")
    page_image_tokens: Optional[int] = Field(None, alias="pageImageTokens")
    # A document's pages: the facts' ``pages``, else the PDF page count read at
    # admission. ``None`` when neither is known.
    pages: Optional[int] = None

    model_config = ConfigDict(populate_by_name=True)

    @classmethod
    def from_metadata(cls, meta: FileMetadata) -> "FileResponse":
        """Create from FileMetadata."""
        from apis.shared.files.document_estimate import facts_token_parts, facts_tokens, token_facts

        facts = token_facts(meta)
        text_tokens, page_image_tokens = facts_token_parts(facts) if facts is not None else (None, None)
        return cls(
            upload_id=meta.upload_id,
            filename=meta.filename,
            mime_type=meta.mime_type,
            size_bytes=meta.size_bytes,
            session_id=meta.session_id,
            status=meta.status if isinstance(meta.status, str) else meta.status.value,
            created_at=to_iso(meta.created_at),
            linked_from=meta.linked_from,
            estimated_tokens=facts_tokens(facts) if facts is not None else None,
            text_tokens=text_tokens,
            page_image_tokens=page_image_tokens,
            pages=(facts.pages if facts is not None and facts.pages else None) or meta.page_count,
        )


class FileListResponse(BaseModel):
    """Response for GET /api/files."""

    files: List[FileResponse]
    next_cursor: Optional[str] = Field(None, alias="nextCursor")
    total_count: Optional[int] = Field(None, alias="totalCount")

    model_config = ConfigDict(populate_by_name=True)


class QuotaResponse(BaseModel):
    """Response for GET /api/files/quota."""

    used_bytes: int = Field(..., alias="usedBytes")
    max_bytes: int = Field(..., alias="maxBytes")
    file_count: int = Field(..., alias="fileCount")

    model_config = ConfigDict(populate_by_name=True)


class AttachmentClassMaxBytes(BaseModel):
    """Per-class upload ceilings in bytes. ``largeDocument`` is null while off."""

    document: int
    image: int
    spreadsheet: int
    presentation: int
    large_document: Optional[int] = Field(None, alias="largeDocument")

    model_config = ConfigDict(populate_by_name=True)


class AttachmentFolderLimits(BaseModel):
    enabled: bool
    per_message: Optional[int] = Field(None, alias="perMessage")

    model_config = ConfigDict(populate_by_name=True)


class AttachmentLimitsResponse(BaseModel):
    """Response for GET /files/limits (unified-attachment-delivery §4.4).

    Built by ``attachment_plan.client_limits`` from the active limits profile.
    A null limit means none applies. ``imagesPerMessage`` and ``pdfMaxPages``
    belong to the ``token`` profile and are null under ``legacy``.
    """

    profile: str
    files_per_message: Optional[int] = Field(None, alias="filesPerMessage")
    images_per_message: Optional[int] = Field(None, alias="imagesPerMessage")
    pdf_max_pages: Optional[int] = Field(None, alias="pdfMaxPages")
    inline_document_max_bytes: int = Field(..., alias="inlineDocumentMaxBytes")
    inline_budget_bytes: Optional[int] = Field(None, alias="inlineBudgetBytes")
    max_bytes: AttachmentClassMaxBytes = Field(..., alias="maxBytes")
    large_documents: bool = Field(..., alias="largeDocuments")
    folders: AttachmentFolderLimits

    model_config = ConfigDict(populate_by_name=True)


class QuotaExceededError(BaseModel):
    """Error response when quota is exceeded."""

    error: str = "QUOTA_EXCEEDED"
    message: str = "Storage quota exceeded"
    current_usage: int = Field(..., alias="currentUsage")
    max_allowed: int = Field(..., alias="maxAllowed")
    required_space: int = Field(..., alias="requiredSpace")

    model_config = ConfigDict(populate_by_name=True)
