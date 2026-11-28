# Bootstrap handler for the push-sender Lambda.
#
# See the Dockerfile in this directory. It acknowledges every record without
# sending anything: a push is a best-effort nudge and the inbox row is the
# record, so a row that arrives before the real image is live is simply not
# pushed. Failing instead would hold the stream's shard back until the real
# image arrived, then send a burst of stale notifications.
#
# DO NOT add functionality here.

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def lambda_handler(event: Any, context: Any) -> dict:
    records = (event or {}).get("Records") or []
    logger.info(
        "push-sender bootstrap stub invoked; real image not yet deployed; "
        f"acknowledging {len(records)} record(s) without sending"
    )
    return {"sent": 0}
