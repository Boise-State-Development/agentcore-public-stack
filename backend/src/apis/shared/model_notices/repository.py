"""DynamoDB storage for model-notice confirmations: ``USER#{userId}`` / ``MODEL_NOTICES`` on user-settings.

An item of its own, never a field on the ``SETTINGS`` item: that item is read
before every first token, and a field on it would be read (and rewritten by
every settings save) for every user to serve the handful who choose a
``provider_review`` model. This item is read only on a turn whose model is
``provider_review`` and when the SPA asks. The boto3 calls run in a worker
thread so a slow read never stalls the loop.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Dict, Optional

from pydantic import BaseModel, ConfigDict, Field

from apis.shared.timestamps import utc_now_iso

logger = logging.getLogger(__name__)

SK = "MODEL_NOTICES"

#: Bounds the map. Only provider_review models are ever recorded, and a
#: catalog has a handful; past the cap the oldest confirmation is dropped.
MAX_ACKNOWLEDGEMENTS = 50


class ModelNoticeAcknowledgement(BaseModel):
    """The user confirmed a model's notice at ``acknowledged_at``. The digest is
    the server's, taken from the catalog when the confirmation was written, so a
    reworded notice no longer matches and is asked again."""

    model_config = ConfigDict(populate_by_name=True)

    acknowledged_at: str = Field(..., alias="acknowledgedAt")
    notice_digest: Optional[str] = Field(None, alias="noticeDigest")


class ModelNoticeRepository:
    def __init__(self, table_name: Optional[str] = None):
        if table_name is None:
            table_name = os.getenv("DYNAMODB_USER_SETTINGS_TABLE_NAME", "")
        self.table_name = table_name
        self._table = None

    @property
    def enabled(self) -> bool:
        return bool(self.table_name)

    @property
    def table(self):
        if self._table is None:
            import boto3

            self._table = boto3.resource("dynamodb").Table(self.table_name)
        return self._table

    @staticmethod
    def _key(user_id: str) -> Dict[str, str]:
        return {"PK": f"USER#{user_id}", "SK": SK}

    def _get(self, user_id: str) -> Dict[str, ModelNoticeAcknowledgement]:
        item = self.table.get_item(
            Key=self._key(user_id),
            ProjectionExpression="#a",
            ExpressionAttributeNames={"#a": "acknowledgements"},
        ).get("Item") or {}
        stored = item.get("acknowledgements") or {}
        out: Dict[str, ModelNoticeAcknowledgement] = {}
        for model_id, entry in stored.items():
            try:
                out[model_id] = ModelNoticeAcknowledgement.model_validate(entry)
            except Exception:
                # A malformed entry reads as unconfirmed: the notice is asked again.
                continue
        return out

    async def get(self, user_id: str) -> Dict[str, ModelNoticeAcknowledgement]:
        """modelId -> the confirmation; empty when there are none (or no table)."""
        if not self.enabled or not user_id:
            return {}
        return await asyncio.to_thread(self._get, user_id)

    def _acknowledge(self, user_id: str, model_id: str, digest: Optional[str]) -> Dict[str, ModelNoticeAcknowledgement]:
        current = self._get(user_id)
        current.pop(model_id, None)
        current[model_id] = ModelNoticeAcknowledgement(acknowledged_at=utc_now_iso(), notice_digest=digest)
        # Oldest first by confirmation time; drop the oldest past the cap.
        ordered = sorted(current.items(), key=lambda kv: kv[1].acknowledged_at)
        kept = dict(ordered[-MAX_ACKNOWLEDGEMENTS:])
        self.table.put_item(
            Item={
                **self._key(user_id),
                "acknowledgements": {
                    mid: ack.model_dump(by_alias=True, exclude_none=True) for mid, ack in kept.items()
                },
                "updatedAt": utc_now_iso(),
            }
        )
        return kept

    async def acknowledge(
        self, user_id: str, model_id: str, digest: Optional[str]
    ) -> Dict[str, ModelNoticeAcknowledgement]:
        """Record that the user confirmed ``model_id``'s notice at ``digest``."""
        return await asyncio.to_thread(self._acknowledge, user_id, model_id, digest)


_repository: Optional[ModelNoticeRepository] = None


def get_model_notice_repository() -> ModelNoticeRepository:
    """The process-wide repository; overridden in tests."""
    global _repository
    if _repository is None:
        _repository = ModelNoticeRepository()
    return _repository
