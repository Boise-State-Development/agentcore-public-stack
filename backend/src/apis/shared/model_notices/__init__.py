"""A user's confirmations of model data-handling notices, and the turn gate
that reads them (``apis/shared/models/data_handling.py``)."""

from .gate import ModelNoticeRequired, model_notice_message, unconfirmed_model_notice
from .repository import (
    MAX_ACKNOWLEDGEMENTS,
    ModelNoticeAcknowledgement,
    ModelNoticeRepository,
    get_model_notice_repository,
)

__all__ = [
    "MAX_ACKNOWLEDGEMENTS",
    "ModelNoticeAcknowledgement",
    "ModelNoticeRepository",
    "ModelNoticeRequired",
    "get_model_notice_repository",
    "model_notice_message",
    "unconfirmed_model_notice",
]
