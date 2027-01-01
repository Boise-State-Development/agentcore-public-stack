"""The archive cleanup (scripts/dedupe_conversation_archive.py) and its matching rules."""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import dedupe_conversation_archive as dedupe  # noqa: E402
from conversation_archive_alignment import StoredTurn, find_duplicates, may_hold_duplicates  # noqa: E402

from apis.shared.conversation_archive import ArchivedTurn  # noqa: E402

T0 = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)
FIRST_RUN = datetime(2026, 10, 9, tzinfo=timezone.utc)
SECOND_RUN = datetime(2026, 12, 26, tzinfo=timezone.utc)
THIRD_RUN = datetime(2026, 12, 28, tzinfo=timezone.utc)


def _stored(index, ended, stored_at, question="q", reply="a") -> StoredTurn:
    turn = ArchivedTurn(
        user_id="u", session_id="s", message_index=index, user_text=question, assistant_text=reply,
        created_at=ended.isoformat(), project_id=None, assistant_id=None,
    )
    return StoredTurn(turn, stored_at)


def _pairs(*stored):
    return [(copy.index, original.index) for copy, original in find_duplicates(stored)]


def test_a_copy_from_each_later_run_is_found():
    original = _stored(20, T0, FIRST_RUN)
    assert _pairs(original, _stored(12, T0, SECOND_RUN), _stored(8, T0, THIRD_RUN)) == [(8, 20), (12, 20)]


def test_a_copy_that_picked_up_another_turns_question_is_still_a_copy():
    assert _pairs(_stored(20, T0, FIRST_RUN), _stored(12, T0, SECOND_RUN, question="someone else's")) == [(12, 20)]


def test_a_copy_of_a_live_write_is_found_despite_the_later_stamp():
    live = _stored(20, T0 + timedelta(seconds=3), T0 + timedelta(seconds=4))
    assert _pairs(live, _stored(12, T0, SECOND_RUN)) == [(12, 20)]


@pytest.mark.parametrize(
    "other",
    [
        _stored(12, T0, SECOND_RUN, reply="another answer"),
        _stored(12, T0 - timedelta(seconds=1), SECOND_RUN),  # the same failure twice, a second apart
        _stored(22, T0, SECOND_RUN),                         # above it: renumbering only moves turns down
        _stored(12, T0, FIRST_RUN - timedelta(days=1)),      # stored first
    ],
)
def test_anything_less_certain_is_kept(other):
    assert _pairs(_stored(20, T0, FIRST_RUN), other) == []


def test_two_failed_turns_without_replies_need_the_same_question():
    assert _pairs(_stored(20, T0, FIRST_RUN, "one", ""), _stored(12, T0, SECOND_RUN, "two", "")) == []


def test_a_question_repeated_before_a_live_turn_keeps_its_own_object():
    """``12`` is the live turn's copy. ``10`` is an earlier turn with the same words."""
    live = _stored(20, T0 + timedelta(seconds=2), T0 + timedelta(seconds=3))
    earlier = _stored(10, T0 - timedelta(seconds=60), SECOND_RUN)
    assert _pairs(live, _stored(12, T0, SECOND_RUN), earlier) == [(12, 20)]


def test_a_live_turn_is_never_a_copy():
    first = _stored(12, T0, T0 + timedelta(seconds=1))
    assert _pairs(_stored(20, T0, T0), first) == []


def test_only_conversations_stored_out_of_order_need_reading():
    assert not may_hold_duplicates([(0, FIRST_RUN), (2, FIRST_RUN), (4, SECOND_RUN)])
    assert may_hold_duplicates([(4, FIRST_RUN), (2, SECOND_RUN)])


# ── the script ───────────────────────────────────────────────────────────────
@pytest.fixture()
def bucket(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="archive")
        original = _stored(20, T0, FIRST_RUN).turn
        for turn in (original, replace(original, message_index=12), replace(original, session_id="other")):
            s3.put_object(Bucket="archive", Key=turn.key, Body=turn.to_json())
        yield s3


@pytest.fixture()
def dated(monkeypatch):
    """moto stamps every put with now; give the copy a later time than the original."""
    real = dedupe.list_archive

    def _list(*args, **kwargs):
        return {
            owner: [(i, SECOND_RUN if i == 12 else FIRST_RUN, etag) for i, _, etag in listed]
            for owner, listed in real(*args, **kwargs).items()
        }

    monkeypatch.setattr(dedupe, "list_archive", _list)


def _keys(s3):
    return sorted(o["Key"] for o in s3.list_objects_v2(Bucket="archive").get("Contents", []))


def test_a_dry_run_counts_and_deletes_nothing(bucket, dated):
    before, plan = _keys(bucket), []
    report = dedupe.run(s3=bucket, bucket="archive", apply=False, plan=plan)
    assert (report.objects, report.conversations, report.conversations_read, report.copies) == (3, 2, 1, 1)
    assert plan == [{"userId": "u", "sessionId": "s", "copy": 12, "original": 20}]
    assert _keys(bucket) == before


def test_apply_deletes_only_the_copy_and_a_rerun_finds_nothing(bucket, dated):
    assert dedupe.run(s3=bucket, bucket="archive", apply=True).deleted == 1
    assert _keys(bucket) == ["conversations/u/other/000020.json", "conversations/u/s/000020.json"]
    assert dedupe.run(s3=bucket, bucket="archive", apply=True).copies == 0


def test_an_unreadable_object_skips_its_whole_conversation(bucket, dated):
    bucket.put_object(Bucket="archive", Key="conversations/u/s/000014.json", Body=b"not json")
    report = dedupe.run(s3=bucket, bucket="archive", apply=True)
    assert (report.failed_conversations, report.deleted) == (1, 0)


def test_apply_requires_the_confirm_prefix():
    with pytest.raises(SystemExit):
        dedupe.main(["--project-prefix", "p", "--apply"])
