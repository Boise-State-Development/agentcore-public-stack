"""A notification payload's numbers read back as numbers, not strings.

DynamoDB returns every number as a ``Decimal``, which the API serialized as a
string, so ``GET /notifications`` showed ``"scheduleCount": "6"`` for a row
written with ``6``. Money is written as decimal strings on purpose and must
stay a string. moto DynamoDB with the real notifications code.
"""

from __future__ import annotations

import json

import boto3
import pytest
from moto import mock_aws

from apis.shared.notifications import NotificationService
from apis.shared.notifications.service import _plain_numbers

REGION = "us-west-2"
TABLE = "test-projects"
EMAIL = "member@example.edu"


@pytest.fixture()
def service(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    with mock_aws():
        boto3.client("dynamodb", region_name=REGION).create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield NotificationService(table_name=TABLE)


def test_a_count_reads_back_as_a_json_number(service):
    service.notify_own(
        recipient_email=EMAIL,
        kind="connection_expiring",
        payload={"scope": "grant", "expiresAt": "2026-12-01T00:00:00Z", "scheduleCount": 6},
    )
    (row,), _ = service.list(EMAIL)

    assert row.payload["scheduleCount"] == 6
    assert type(row.payload["scheduleCount"]) is int
    assert json.loads(row.model_dump_json(by_alias=True))["payload"]["scheduleCount"] == 6


def test_money_strings_stay_strings_and_nested_counts_convert(service):
    service.notify_own(
        recipient_email=EMAIL,
        kind="agent_needs_approval",
        payload={"amount": "12.50", "promptCount": 2, "prompts": [{"index": 1, "line": "x"}]},
    )
    (row,), _ = service.list(EMAIL)
    payload = json.loads(row.model_dump_json(by_alias=True))["payload"]

    assert payload["amount"] == "12.50"
    assert payload["promptCount"] == 2
    assert payload["prompts"] == [{"index": 1, "line": "x"}]


def test_a_fractional_number_becomes_a_float():
    from decimal import Decimal

    assert _plain_numbers({"a": Decimal("1.5"), "b": [Decimal("3")], "c": True}) == {"a": 1.5, "b": [3], "c": True}
