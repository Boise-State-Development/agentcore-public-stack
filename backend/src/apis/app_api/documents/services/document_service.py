"""Document service layer for DynamoDB operations

This service handles storing and retrieving document data using
single-table design with adjacency lists.

DynamoDB Schema:
- PK: AST#{assistant_id}
- SK: DOC#{document_id}
- GSI for status queries (optional)
"""

import asyncio
import logging
import os
import uuid
from typing import Optional, Tuple, List
from datetime import datetime, timezone

from apis.app_api.documents.models import Document, DocumentProvenance, DocumentStatus

logger = logging.getLogger(__name__)

# Documents stuck in a processing state longer than this are considered stale.
# Must exceed the Lambda timeout (900s / 15min) to avoid killing in-flight jobs.
STALE_PROCESSING_TIMEOUT_MINUTES = 20
PROCESSING_STATES: set[DocumentStatus] = {'uploading', 'chunking', 'embedding'}


def _generate_document_id() -> str:
    """Generate a unique document ID with DOC prefix"""
    return f"DOC-{uuid.uuid4().hex[:12]}"


def _get_current_timestamp() -> str:
    """Get current timestamp in ISO 8601 format"""
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _is_document_stale(document: Document) -> bool:
    """
    Check if a document in a processing state has gone stale.
    
    A document is stale if it's in a non-terminal state (uploading, chunking, embedding)
    and its updatedAt timestamp is older than STALE_PROCESSING_TIMEOUT_MINUTES.
    
    This catches cases where the Lambda ingestion pipeline crashed, timed out,
    or otherwise failed without updating the document status to 'failed'.
    """
    if document.status not in PROCESSING_STATES:
        return False
    
    try:
        # Parse the updatedAt timestamp (ISO 8601 with Z suffix)
        updated_str = document.updated_at.rstrip('Z')
        updated_at = datetime.fromisoformat(updated_str).replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        elapsed_minutes = (now - updated_at).total_seconds() / 60
        return elapsed_minutes > STALE_PROCESSING_TIMEOUT_MINUTES
    except (ValueError, AttributeError) as e:
        logger.warning(f"Failed to parse updatedAt for document {document.document_id}: {e}")
        # Don't auto-fail on unparseable timestamps — the 5-min poll timeout
        # on the frontend is still a backstop, and we'd rather not nuke a
        # brand-new document with a malformed timestamp.
        return False


async def _auto_fail_stale_document(document: Document) -> Document:
    """
    Mark a stale processing document as failed and return the updated document.
    
    This is called when we detect a document stuck in a processing state
    past the staleness threshold. The backend becomes the source of truth
    so the frontend stops polling.
    """
    logger.warning(
        f"Document {document.document_id} is stale (status={document.status}, "
        f"updatedAt={document.updated_at}). Auto-marking as failed."
    )
    updated = await update_document_status(
        assistant_id=document.assistant_id,
        document_id=document.document_id,
        status='failed',
        error_message='Processing timed out. The document may need to be re-uploaded.',
        error_details=f'Document was stuck in "{document.status}" state since {document.updated_at}',
    )
    # A document that timed out in a processing state never reached the ingestion
    # consumer's terminal reconcile, so its request-time byte reservation (managed
    # KBs only) would leak. Return it (Requirement 12.6); settle_once keeps this
    # idempotent against a concurrent client-reported failure on the same document.
    await release_reservation_if_managed(document)
    return updated if updated else document


def _release_reservation_if_managed_sync(document: Document) -> None:
    """Return a managed-KB byte reservation for a document abandoned before its
    bytes were settled by the ingestion consumer (Requirement 12.6).

    Exactly-once via ``byte_cap.settle_once``: the request-time reservation is
    released by whichever terminal path the document reaches first — a
    client-reported upload failure, this stale sweep, or the ingestion consumer's
    own failure path — and the guard stops two of them double-crediting the
    allowance. A no-op for legacy knowledge bases (uncapped) and for rows that
    reserved nothing: zero-size rows, and imported, crawled or synced documents,
    whose ``sizeBytes`` is real but was never reserved
    (``byte_cap.reserved_at_request``).

    ``app_kb_id == assistant_id`` this phase. Every call here is blocking boto3, so
    the async entry point (:func:`release_reservation_if_managed`) runs this in a
    worker thread.
    """
    from apis.shared.kb_backend import byte_cap
    from apis.shared.kb_backend.records import ENGINE_MANAGED, get_kb_record, resolve_engine

    size_bytes = byte_cap.reserved_at_request(document.size_bytes, document.source_adapter_key)
    if size_bytes <= 0:
        return
    assistant_id = document.assistant_id
    try:
        record = get_kb_record(assistant_id, assistant_id)
        if resolve_engine(record) != ENGINE_MANAGED:
            return
        if not byte_cap.settle_once(assistant_id, document.document_id):
            return
        byte_cap.release(assistant_id, assistant_id, size_bytes)
    except Exception as e:  # noqa: BLE001 - a bookkeeping failure must not break the status write
        logger.error(
            f"Failed to release byte reservation for document {document.document_id}: {e}",
            exc_info=True,
        )


async def release_reservation_if_managed(document: Document) -> None:
    """Return an abandoned document's managed-KB byte reservation, off the event loop.

    See :func:`_release_reservation_if_managed_sync`; its KB-record read and
    byte-cap writes are three blocking DynamoDB calls.
    """
    await asyncio.to_thread(_release_reservation_if_managed_sync, document)


def _settle_bytes_on_delete_sync(document: Document, previous_status: Optional[str]) -> None:
    """Give a deleted document's bytes back to its managed-KB allowance.

    Which bytes depends on how far the document got, and the ``DOC#`` markers say
    which, so this never guesses from the status alone:

    * **It committed** (``committedBytes`` is stamped): refund exactly that from
      ``storedBytes`` and ``totalBytes``, once (``byte_cap.refund_once``). Before
      this existed a completed document's bytes were never returned — verified in
      dev, a 98-byte document uploaded, completed and deleted left both counters
      98 higher for good, so every delete permanently shrank the allowance.
    * **It never settled** (an upload still in flight): release its request-time
      reservation through ``settle_once`` (:func:`release_reservation_if_managed`).
      Nothing else would: the other release paths are ingestion reaching a terminal
      state, a client-reported upload failure and the stale sweep, and a deleted
      document reaches none of them.

    The release is skipped for a document deleted from ``failed``. Every managed
    failure path settles its reservation before it writes ``failed``, so an
    unsettled ``failed`` row never reserved anything — prod carries such rows from
    before their knowledge base migrated, with multi-megabyte ``sizeBytes`` — and
    releasing it would credit the owner allowance they never had. Also skipped for
    a re-delete (``deleting``): the first delete already made this decision.

    Refund runs first. A row can hold both markers only because a consumer settled
    it, and then it has nothing left to release.

    Independently, a document deleted while a KB sync's changed source was being
    re-ingested holds the growth reserved for that version
    (``byte_cap.claim_reingest``). The consumer's completion is refused on a
    ``deleting`` row, so this is the only path left to return it.
    """
    from apis.shared.kb_backend import byte_cap

    assistant_id = document.assistant_id
    try:
        reingest_reserved = byte_cap.release_reingest_once(assistant_id, document.document_id)
        if reingest_reserved:
            byte_cap.release(assistant_id, assistant_id, reingest_reserved)
    except Exception as e:  # noqa: BLE001 - a bookkeeping failure must not break the delete
        logger.error(
            f"Failed to release re-ingest reservation for document {document.document_id}: {e}",
            exc_info=True,
        )

    try:
        refunded = byte_cap.refund_once(assistant_id, document.document_id)
        if refunded:
            byte_cap.refund(assistant_id, assistant_id, refunded)
            return
    except Exception as e:  # noqa: BLE001 - a bookkeeping failure must not break the delete
        logger.error(
            f"Failed to refund committed bytes for document {document.document_id}: {e}",
            exc_info=True,
        )
        return

    if previous_status in ('failed', 'deleting'):
        return
    _release_reservation_if_managed_sync(document)


async def settle_bytes_on_delete(document: Document, previous_status: Optional[str]) -> None:
    """Give a deleted document's bytes back to its allowance, off the event loop.

    See :func:`_settle_bytes_on_delete_sync`. Every document delete runs it, and
    it makes up to five blocking DynamoDB calls; on the loop, a bulk delete of a
    few hundred documents stalled every request on the task (2026-11-16).
    """
    await asyncio.to_thread(_settle_bytes_on_delete_sync, document, previous_status)


async def create_document(
    assistant_id: str,
    filename: str,
    content_type: str,
    size_bytes: int,
    s3_key: str,
    document_id: Optional[str] = None,
    provenance: Optional[DocumentProvenance] = None,
    status: DocumentStatus = 'uploading',
    added_by_user_id: Optional[str] = None,
) -> Document:
    """
    Create a new document record in DynamoDB

    Initial status is 'uploading'. Lambda will update to 'chunking' after
    S3 event is received.

    Args:
        assistant_id: Parent assistant identifier
        filename: Original filename
        content_type: MIME type
        size_bytes: File size in bytes
        s3_key: S3 object key where file will be uploaded
        document_id: Optional pre-generated document identifier
        provenance: Optional file-source origin metadata. Set only for
            documents imported from an external connector; None for device
            uploads.
        status: Initial status. Defaults to 'uploading' — the only caller that
            overrides it is the born-managed first upload, which uses
            'provisioning' because the knowledge base its document is bound for
            is still being created (MANAGED_KB_NEW_DEFAULT). Passing it in rather
            than patching the row afterwards keeps the document from ever being
            visible as 'uploading' to a poller, which is what would make the
            managed ingestion consumer's defer look like a stuck upload.
        added_by_user_id: Who is adding the document. Defaults to the importer
            in ``provenance``, so only a device upload has to pass it.

    Returns:
        Document object with the requested initial status
    """
    try:
        import boto3
        from botocore.exceptions import ClientError
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        raise
    
    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        raise ValueError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
    
    if not document_id:
        document_id = _generate_document_id()
    now = _get_current_timestamp()
    
    document = Document(
        document_id=document_id,
        assistant_id=assistant_id,
        filename=filename,
        content_type=content_type,
        size_bytes=size_bytes,
        s3_key=s3_key,
        status=status,
        created_at=now,
        updated_at=now,
        source_connector_id=provenance.source_connector_id if provenance else None,
        source_adapter_key=provenance.source_adapter_key if provenance else None,
        source_file_id=provenance.source_file_id if provenance else None,
        source_etag=provenance.source_etag if provenance else None,
        imported_by_user_id=provenance.imported_by_user_id if provenance else None,
        added_by_user_id=added_by_user_id or (provenance.imported_by_user_id if provenance else None),
    )
    
    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)
    
    item = document.model_dump(by_alias=True, exclude_none=True)
    item['PK'] = f'AST#{assistant_id}'
    item['SK'] = f'DOC#{document_id}'
    
    try:
        await asyncio.to_thread(table.put_item, Item=item)
        logger.info(f"Created document {document_id} for assistant {assistant_id}")
        return document
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        logger.error(f"Failed to create document in DynamoDB: {error_code} - {e}")
        raise


async def get_document(
    assistant_id: str,
    document_id: str,
    owner_id: str
) -> Optional[Document]:
    """
    Retrieve document by ID with ownership verification
    
    Args:
        assistant_id: Parent assistant identifier
        document_id: Document identifier
        owner_id: User identifier (for ownership verification)
    
    Returns:
        Document object if found and user owns parent assistant, None otherwise
    """
    try:
        import boto3
        from botocore.exceptions import ClientError
        from apis.shared.assistants.service import get_assistant
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return None
    
    # Verify assistant ownership first
    assistant = await get_assistant(assistant_id, owner_id)
    if not assistant:
        logger.warning(f"Access denied: assistant {assistant_id} not owned by user {owner_id}")
        return None
    
    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return None
    
    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)
    
    try:
        response = await asyncio.to_thread(table.get_item,
            Key={
                'PK': f'AST#{assistant_id}',
                'SK': f'DOC#{document_id}'
            }
        )
        
        if 'Item' not in response:
            logger.info(f"Document {document_id} not found for assistant {assistant_id}")
            return None
        
        item = response['Item']
        document = Document.model_validate(item)
        
        # Auto-fail stale processing documents
        if _is_document_stale(document):
            document = await _auto_fail_stale_document(document)
        
        return document
    
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        if error_code == 'ResourceNotFoundException':
            logger.warning(f"Table {table_name} not found")
        else:
            logger.error(f"Failed to retrieve document from DynamoDB: {error_code} - {e}")
        return None
    except Exception as e:
        logger.error(f"Failed to retrieve document: {e}", exc_info=True)
        return None


async def update_document_status(
    assistant_id: str,
    document_id: str,
    status: DocumentStatus,
    vector_store_id: Optional[str] = None,
    chunk_count: Optional[int] = None,
    error_message: Optional[str] = None,
    error_details: Optional[str] = None,
    table_name: Optional[str] = None
) -> Optional[Document]:
    """
    Update document processing status
    
    Called by Lambda during processing pipeline:
    - 'uploading' -> 'chunking' (after S3 upload)
    - 'chunking' -> 'embedding' (after text extraction and chunking)
    - 'embedding' -> 'complete' (after embeddings stored in vector store)
    - any status -> 'failed' (on error)
    
    Args:
        assistant_id: Parent assistant identifier
        document_id: Document identifier
        status: New processing status
        vector_store_id: Optional S3 vector store identifier
        chunk_count: Optional number of chunks created
        error_message: Optional user-friendly error message if status='failed'
        error_details: Optional technical error details if status='failed'
        table_name: Optional DynamoDB table name (defaults to DYNAMODB_ASSISTANTS_TABLE_NAME env var)
    
    Returns:
        Updated Document object if found, None otherwise. A document that was
        deleted, or is being deleted, is left alone: without the condition below
        the write would bring its row back.
    """
    try:
        import boto3
        from botocore.exceptions import ClientError
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return None
    
    # Get table name from parameter or environment
    if not table_name:
        table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
        if not table_name:
            logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
            return None
    
    # Initialize DynamoDB resource
    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)
    
    # Build update expression and attribute values
    set_parts = []
    remove_attributes = []
    expression_attribute_values = {}
    expression_attribute_names = {}
    
    # Always update status and updated_at
    set_parts.append("#status = :status")
    set_parts.append("updatedAt = :updated_at")
    expression_attribute_names["#status"] = "status"  # 'status' is a reserved word
    expression_attribute_values[":status"] = status
    expression_attribute_values[":deleting"] = "deleting"
    expression_attribute_values[":updated_at"] = _get_current_timestamp()
    
    # Add optional fields
    if chunk_count is not None:
        set_parts.append("chunkCount = :chunk_count")
        expression_attribute_values[":chunk_count"] = chunk_count
    
    if vector_store_id is not None:
        set_parts.append("vectorStoreId = :vector_store_id")
        expression_attribute_values[":vector_store_id"] = vector_store_id
    
    # Handle error fields
    if status == 'failed':
        # Set error fields if provided
        if error_message is not None:
            set_parts.append("errorMessage = :error_message")
            expression_attribute_values[":error_message"] = error_message
        if error_details is not None:
            set_parts.append("errorDetails = :error_details")
            expression_attribute_values[":error_details"] = error_details
    else:
        # Remove error fields when status is not 'failed' (e.g., on retry)
        remove_attributes.extend(["errorMessage", "errorDetails"])
    
    # Build update expression
    update_expression_parts = []
    if set_parts:
        update_expression_parts.append("SET " + ", ".join(set_parts))
    if remove_attributes:
        update_expression_parts.append("REMOVE " + ", ".join(remove_attributes))
    
    update_expression = " ".join(update_expression_parts)
    
    # Perform update
    try:
        update_params = {
            'Key': {
                'PK': f'AST#{assistant_id}',
                'SK': f'DOC#{document_id}'
            },
            'UpdateExpression': update_expression,
            'ConditionExpression': 'attribute_exists(PK) AND #status <> :deleting',
            'ExpressionAttributeValues': expression_attribute_values,
            'ReturnValues': 'ALL_NEW'
        }
        
        # Only include ExpressionAttributeNames if we have reserved words
        if expression_attribute_names:
            update_params['ExpressionAttributeNames'] = expression_attribute_names
        
        response = await asyncio.to_thread(table.update_item, **update_params)
        
        # Parse response and return Document object
        if 'Attributes' in response:
            item = response['Attributes']
            try:
                return Document.model_validate(item)
            except Exception as e:
                logger.warning(f"Failed to parse document from DynamoDB response: {e}")
                return None
        
        return None
        
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        if error_code == 'ConditionalCheckFailedException':
            logger.info(f"Document {document_id} was deleted; not marking it {status}")
        elif error_code == 'ResourceNotFoundException':
            logger.warning(f"Document not found: assistant_id={assistant_id}, document_id={document_id}")
        else:
            logger.error(f"Failed to update document status in DynamoDB: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error updating document status: {e}", exc_info=True)
        return None


async def update_document_import_metadata(
    assistant_id: str,
    document_id: str,
    *,
    filename: str,
    content_type: str,
    size_bytes: int,
    s3_key: str,
    source_etag: Optional[str] = None,
    content_hash: Optional[str] = None,
) -> Optional[Document]:
    """
    Backfill a document's file metadata after an async import download.

    The import endpoint creates the record with provisional values (the
    browser-supplied name, a placeholder content type, zero size) before the
    bytes are fetched. Once the adapter download completes, the real
    filename, content type, size, and S3 key are known — and for
    Google-native docs the extension changes on export — so they are written
    here just before the bytes are PUT to S3.

    Status is intentionally left untouched: the S3-event ingestion Lambda
    owns the 'uploading' -> 'chunking' transition once the object lands.

    Args:
        assistant_id: Parent assistant identifier
        document_id: Document identifier
        filename: Real filename after any provider-native export
        content_type: Real MIME type of the downloaded bytes
        size_bytes: Size of the downloaded bytes
        s3_key: Final S3 object key the bytes are PUT to
        source_etag: Provider-side version stamp at import time, if known
        content_hash: SHA-256 of the staged bytes, if known. Written so a KB
            sync's first run can hash-match instead of re-ingesting the page

    Returns:
        Updated Document object, or None if the record no longer exists
        (e.g. deleted between import request and download).
    """
    try:
        import boto3
        from botocore.exceptions import ClientError
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return None

    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return None

    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)

    set_parts = [
        "filename = :filename",
        "contentType = :content_type",
        "sizeBytes = :size_bytes",
        "s3Key = :s3_key",
        "updatedAt = :updated_at",
    ]
    expression_attribute_values = {
        ":filename": filename,
        ":content_type": content_type,
        ":size_bytes": size_bytes,
        ":s3_key": s3_key,
        ":updated_at": _get_current_timestamp(),
    }
    if source_etag is not None:
        set_parts.append("sourceEtag = :source_etag")
        expression_attribute_values[":source_etag"] = source_etag
    if content_hash is not None:
        set_parts.append("contentHash = :content_hash")
        expression_attribute_values[":content_hash"] = content_hash

    try:
        response = await asyncio.to_thread(table.update_item,
            Key={
                'PK': f'AST#{assistant_id}',
                'SK': f'DOC#{document_id}'
            },
            UpdateExpression="SET " + ", ".join(set_parts),
            ExpressionAttributeValues=expression_attribute_values,
            ConditionExpression='attribute_exists(PK)',
            ReturnValues='ALL_NEW',
        )
        if 'Attributes' in response:
            try:
                return Document.model_validate(response['Attributes'])
            except Exception as e:
                logger.warning(f"Failed to parse document from DynamoDB response: {e}")
                return None
        return None
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        if error_code == 'ConditionalCheckFailedException':
            logger.info(f"Document {document_id} no longer exists, skipping import metadata update")
            return None
        logger.error(f"Failed to update document import metadata in DynamoDB: {error_code} - {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error updating document import metadata: {e}", exc_info=True)
        return None


async def assistant_has_documents(assistant_id: str) -> bool:
    """Whether this assistant already has any ``DOC#`` rows.

    A cheap existence probe — ``Select='COUNT'`` with ``Limit=1`` so DynamoDB
    stops at the first match and returns no item bodies. Deliberately does NOT run
    the ownership check ``list_assistant_documents`` does: the only caller
    (born-managed) has already authorised the upload, and this answers a question
    about the data, not about access.

    Born-managed uses this to tell a genuinely new agent (no documents → provision
    a managed knowledge base) apart from an established legacy agent (already has
    documents on the shared S3-Vectors index → must stay legacy). Legacy knowledge
    bases are not first-class and carry no ``KB_Record``, so the absence of a
    record cannot make that distinction on its own.

    Fails toward "has documents" (returns ``True``) on any error or missing table
    config. That is the safe direction: wrongly provisioning managed on an
    established legacy agent silently breaks retrieval of its existing corpus,
    whereas wrongly staying legacy on a new agent is benign (it can still Upgrade).
    """

    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error(
            "assistant_has_documents: DYNAMODB_ASSISTANTS_TABLE_NAME unset; "
            "assuming documents exist so born-managed stays on legacy"
        )
        return True

    def _count() -> bool:
        import boto3
        from boto3.dynamodb.conditions import Key

        table = boto3.resource('dynamodb').Table(table_name)
        resp = table.query(
            KeyConditionExpression=Key('PK').eq(f'AST#{assistant_id}')
            & Key('SK').begins_with('DOC#'),
            Select='COUNT',
            Limit=1,
        )
        return int(resp.get('Count', 0)) > 0

    try:
        return await asyncio.to_thread(_count)
    except Exception as e:  # noqa: BLE001 — fail toward legacy, never fail the upload
        logger.warning(
            f"assistant_has_documents: existence probe for {assistant_id} failed "
            f"({e}); assuming documents exist so born-managed stays on legacy",
            exc_info=True,
        )
        return True


async def list_assistant_documents(
    assistant_id: str,
    owner_id: str,
    limit: Optional[int] = None,
    next_token: Optional[str] = None
) -> Tuple[List[Document], Optional[str]]:
    """
    List all documents for an assistant with pagination
    
    Query pattern:
    - PK = AST#{assistant_id}
    - SK begins_with DOC#
    
    Args:
        assistant_id: Parent assistant identifier
        owner_id: User identifier (for ownership verification)
        limit: Maximum number of documents to return
        next_token: Pagination token
    
    Returns:
        Tuple of (list of Document objects, next_token if more exist)
    """
    try:
        import boto3
        import json
        import base64
        from boto3.dynamodb.conditions import Key
        from botocore.exceptions import ClientError
        from apis.shared.assistants.service import get_assistant
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return [], None
    
    # Verify assistant ownership first
    assistant = await get_assistant(assistant_id, owner_id)
    if not assistant:
        logger.warning(f"Access denied: assistant {assistant_id} not owned by user {owner_id}")
        return [], None
    
    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return [], None
    
    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)
    
    # Decode next_token for ExclusiveStartKey
    exclusive_start_key = None
    if next_token:
        try:
            decoded = base64.b64decode(next_token).decode('utf-8')
            exclusive_start_key = json.loads(decoded)
        except Exception as e:
            logger.warning(f"Invalid next_token: {e}, ignoring pagination")
    
    query_params = {
        'KeyConditionExpression': Key('PK').eq(f'AST#{assistant_id}') & Key('SK').begins_with('DOC#'),
    }
    
    if limit and limit > 0:
        query_params['Limit'] = limit
    
    if exclusive_start_key:
        query_params['ExclusiveStartKey'] = exclusive_start_key
    
    try:
        response = await asyncio.to_thread(table.query, **query_params)
        
        documents = []
        for item in response.get('Items', []):
            try:
                doc = Document.model_validate(item)
            except Exception as e:
                logger.warning(f"Failed to parse document item: {e}")
                continue
            
            # Auto-fail stale processing documents (separate from parse errors
            # so a DynamoDB write failure doesn't silently drop the document)
            try:
                if _is_document_stale(doc):
                    doc = await _auto_fail_stale_document(doc)
            except Exception as e:
                logger.error(f"Failed to auto-fail stale document {doc.document_id}: {e}")
            
            # Skip documents in "deleting" status (soft-deleted, invisible to users)
            if doc.status == "deleting":
                continue
            
            documents.append(doc)
        
        # Generate next_token from LastEvaluatedKey
        next_page_token = None
        if 'LastEvaluatedKey' in response:
            encoded = json.dumps(response['LastEvaluatedKey'])
            next_page_token = base64.b64encode(encoded.encode('utf-8')).decode('utf-8')
        
        logger.info(f"Listed {len(documents)} documents for assistant {assistant_id}")
        return documents, next_page_token
    
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        logger.error(f"Failed to list documents from DynamoDB: {error_code} - {e}")
        return [], None
    except Exception as e:
        logger.error(f"Failed to list documents: {e}", exc_info=True)
        return [], None


async def delete_document(
    assistant_id: str,
    document_id: str,
    owner_id: str
) -> bool:
    """
    Delete document record from DynamoDB
    
    Note: Caller should also delete S3 objects (source file and vector store data)
    
    Args:
        assistant_id: Parent assistant identifier
        document_id: Document identifier
        owner_id: User identifier (for ownership verification)
    
    Returns:
        True if deleted successfully, False otherwise
    """
    try:
        import boto3
        from botocore.exceptions import ClientError
        from apis.shared.assistants.service import get_assistant
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return False
    
    # Verify assistant ownership first
    assistant = await get_assistant(assistant_id, owner_id)
    if not assistant:
        logger.warning(f"Access denied: assistant {assistant_id} not owned by user {owner_id}")
        return False
    
    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return False
    
    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)
    
    try:
        await asyncio.to_thread(table.delete_item,
            Key={
                'PK': f'AST#{assistant_id}',
                'SK': f'DOC#{document_id}'
            }
        )
        
        logger.info(f"Deleted document {document_id} for assistant {assistant_id}")
        return True
    
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        if error_code == 'ResourceNotFoundException':
            logger.warning(f"Document {document_id} not found")
        else:
            logger.error(f"Failed to delete document from DynamoDB: {error_code} - {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to delete document: {e}", exc_info=True)
        return False


async def soft_delete_document(
    assistant_id: str,
    document_id: str,
    owner_id: str,
    ttl_days: int = 7,
) -> Optional[Document]:
    """
    Atomically mark a document as 'deleting' and set a TTL for auto-expiry.

    Returns the document (with chunk_count, s3_key) needed for cleanup.
    Returns None if document not found or not owned by user.
    Re-deleting a document already in "deleting" status is idempotent.

    Args:
        assistant_id: Parent assistant identifier
        document_id: Document identifier
        owner_id: User identifier (for ownership verification)
        ttl_days: Number of days until DynamoDB TTL auto-expires the record

    Returns:
        Updated Document object if found and owned, None otherwise
    """
    import time

    try:
        import boto3
        from botocore.exceptions import ClientError
        from apis.shared.assistants.service import get_assistant
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return None

    # Verify assistant ownership first
    assistant = await get_assistant(assistant_id, owner_id)
    if not assistant:
        logger.warning(f"Access denied: assistant {assistant_id} not owned by user {owner_id}")
        return None

    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return None

    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)

    now = _get_current_timestamp()
    ttl_value = int(time.time()) + ttl_days * 86400

    try:
        response = await asyncio.to_thread(table.update_item,
            Key={
                'PK': f'AST#{assistant_id}',
                'SK': f'DOC#{document_id}'
            },
            UpdateExpression='SET #status = :deleting, updatedAt = :now, #ttl = :ttl_value',
            ExpressionAttributeNames={
                '#status': 'status',
                '#ttl': 'ttl'
            },
            ExpressionAttributeValues={
                ':deleting': 'deleting',
                ':now': now,
                ':ttl_value': ttl_value
            },
            ConditionExpression='attribute_exists(PK)',
            # The row as it was, so the byte settlement below knows the status the
            # document was deleted FROM; the returned document is patched to match
            # what was written.
            ReturnValues='ALL_OLD'
        )

        if 'Attributes' in response:
            previous = response['Attributes']
            try:
                document = Document.model_validate(
                    {**previous, 'status': 'deleting', 'updatedAt': now, 'ttl': ttl_value}
                )
            except Exception as e:
                logger.warning(f"Failed to parse document from DynamoDB response: {e}")
                return None

            await settle_bytes_on_delete(document, previous.get('status'))

            return document

        return None

    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        if error_code == 'ConditionalCheckFailedException':
            logger.info(f"Document {document_id} not found for assistant {assistant_id}")
            return None
        logger.error(f"Failed to soft-delete document in DynamoDB: {error_code} - {e}")
        return None
    except Exception as e:
        logger.error(f"Failed to soft-delete document: {e}", exc_info=True)
        return None


async def hard_delete_document(
    assistant_id: str,
    document_id: str,
) -> bool:
    """
    Unconditionally remove the DynamoDB record. Called after successful
    cleanup of S3 and vectors. No ownership check needed — caller has
    already verified ownership during soft-delete.

    Args:
        assistant_id: Parent assistant identifier
        document_id: Document identifier

    Returns:
        True if deleted successfully, False otherwise
    """
    try:
        import boto3
        from botocore.exceptions import ClientError
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return False

    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return False

    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)

    try:
        await asyncio.to_thread(table.delete_item,
            Key={
                'PK': f'AST#{assistant_id}',
                'SK': f'DOC#{document_id}'
            }
        )

        logger.info(f"Hard-deleted document {document_id} for assistant {assistant_id}")
        return True

    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', 'Unknown')
        logger.error(f"Failed to hard-delete document from DynamoDB: {error_code} - {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to hard-delete document: {e}", exc_info=True)
        return False


async def batch_soft_delete_documents(
    assistant_id: str,
    document_ids: list[str],
    ttl_days: int = 7,
) -> int:
    """
    Batch soft-delete multiple documents for an assistant.
    Used during assistant deletion. Returns count of documents marked.

    No ownership check — caller (assistant delete endpoint) has already
    verified ownership.

    Args:
        assistant_id: Parent assistant identifier
        document_ids: List of document IDs to soft-delete
        ttl_days: Number of days until DynamoDB TTL auto-expires the records

    Returns:
        Count of documents successfully marked as "deleting"
    """
    import time

    try:
        import boto3
        from botocore.exceptions import ClientError
    except ImportError:
        logger.error("boto3 is required for DynamoDB operations")
        return 0

    table_name = os.environ.get('DYNAMODB_ASSISTANTS_TABLE_NAME')
    if not table_name:
        logger.error("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable not set")
        return 0

    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)

    now = _get_current_timestamp()
    ttl_value = int(time.time()) + ttl_days * 86400

    marked_count = 0
    for document_id in document_ids:
        try:
            await asyncio.to_thread(table.update_item,
                Key={
                    'PK': f'AST#{assistant_id}',
                    'SK': f'DOC#{document_id}'
                },
                UpdateExpression='SET #status = :deleting, updatedAt = :now, #ttl = :ttl_value',
                ExpressionAttributeNames={
                    '#status': 'status',
                    '#ttl': 'ttl'
                },
                ExpressionAttributeValues={
                    ':deleting': 'deleting',
                    ':now': now,
                    ':ttl_value': ttl_value
                },
                ConditionExpression='attribute_exists(PK)',
            )
            marked_count += 1
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            if error_code == 'ConditionalCheckFailedException':
                logger.info(f"Document {document_id} not found for assistant {assistant_id}, skipping")
                continue
            logger.error(f"Failed to soft-delete document {document_id}: {error_code} - {e}")
        except Exception as e:
            logger.error(f"Unexpected error soft-deleting document {document_id}: {e}", exc_info=True)

    logger.info(f"Batch soft-deleted {marked_count}/{len(document_ids)} documents for assistant {assistant_id}")
    return marked_count
