"""Offloaded tool results follow their conversation: deleted with it, copied into a fork."""

import asyncio
import logging
from unittest.mock import MagicMock

import boto3
import pytest
from moto import mock_aws

from apis.shared.aws_clients import reset_cached_clients
from apis.shared.sessions import offloaded_results as mod

BUCKET = "user-files"
USER = "user-1"
PARENT = "sess-1"
CHILD = "sess-child"


@pytest.fixture
def s3(monkeypatch):
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_REGION": "us-west-2",
        "S3_USER_FILES_BUCKET_NAME": BUCKET,
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        reset_cached_clients()
        client = boto3.client("s3", region_name="us-west-2")
        client.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "us-west-2"})
        yield client
    reset_cached_clients()


def _put(s3, *keys):
    for key in keys:
        s3.put_object(Bucket=BUCKET, Key=key, Body=key.encode())


def _keys(s3):
    return sorted(o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", []))


def _key(session, ref, user=USER):
    return f"compaction-offload/{user}/{session}/offloader/{ref}"


class TestDelete:
    def test_removes_the_sessions_objects_and_no_one_elses(self, s3):
        survivors = [
            _key("sess-10", "tool-a_0"),  # a longer id sharing the prefix
            _key(PARENT, "tool-a_0", user="user-2"),
            f"user-files/{USER}/{PARENT}/upload.pdf",
        ]
        _put(s3, _key(PARENT, "tool-a_0"), _key(PARENT, "tool-b_0"), *survivors)

        assert mod.delete_offloaded_results(USER, PARENT) == 2
        assert _keys(s3) == sorted(survivors)

    def test_reaches_past_one_list_page(self, s3):
        _put(s3, *(_key(PARENT, f"tool-{i}_0") for i in range(1001)))

        assert mod.delete_offloaded_results(USER, PARENT) == 1001
        assert _keys(s3) == []

    @pytest.mark.parametrize("user, session", [("", PARENT), (USER, ""), (USER, "a/b"), ("a/b", PARENT)])
    def test_an_id_that_would_widen_the_prefix_deletes_nothing(self, s3, user, session):
        _put(s3, _key(PARENT, "tool-a_0"), _key("a", "tool-a_0"))

        assert mod.delete_offloaded_results(user, session) == 0
        assert len(_keys(s3)) == 2

    def test_no_bucket_is_a_no_op(self, monkeypatch):
        monkeypatch.delenv("S3_USER_FILES_BUCKET_NAME", raising=False)
        monkeypatch.setattr(mod, "get_client", MagicMock(side_effect=AssertionError("no client without a bucket")))

        assert mod.delete_offloaded_results(USER, PARENT) == 0

    def test_a_storage_failure_never_raises_or_names_the_ids(self, monkeypatch, caplog):
        monkeypatch.setenv("S3_USER_FILES_BUCKET_NAME", BUCKET)
        monkeypatch.setattr(mod, "get_client", MagicMock(side_effect=RuntimeError("down")))

        with caplog.at_level(logging.INFO):
            assert mod.delete_offloaded_results("user-secret", "sess-secret") == 0
        assert "secret" not in caplog.text


class TestCopy:
    def test_copies_only_what_the_content_refers_to(self, s3):
        parent = [_key(PARENT, ref) for ref in ("kept_0", "summary_0", "after-the-cut_0")]
        _put(s3, *parent)
        messages = [{"role": "user", "content": [{"toolResult": {"content": [{"text": "refs:\n  kept_0 (text)"}]}}]}]

        copied = mod.copy_referenced_results(USER, PARENT, CHILD, [messages, {"summary": "x summary_0", "checkpoint": 2}])

        assert copied == 2
        assert _keys(s3) == sorted([*parent, _key(CHILD, "kept_0"), _key(CHILD, "summary_0")])

    def test_one_failed_copy_does_not_stop_the_rest(self, monkeypatch):
        monkeypatch.setenv("S3_USER_FILES_BUCKET_NAME", BUCKET)
        client = MagicMock()
        client.get_paginator.return_value.paginate.return_value = [
            {"Contents": [{"Key": _key(PARENT, "a_0")}, {"Key": _key(PARENT, "b_0")}]}
        ]

        def copy_object(**kwargs):
            if kwargs["Key"].endswith("a_0"):
                raise RuntimeError("gone")

        client.copy_object.side_effect = copy_object
        monkeypatch.setattr(mod, "get_client", lambda *_: client)

        assert mod.copy_referenced_results(USER, PARENT, CHILD, "a_0 b_0") == 1

    def test_a_fork_reads_a_copied_result_after_the_parent_is_deleted(self, s3):
        """Through the real offloader, so a Strands change to its key layout or
        reference format fails here instead of leaving forks with dead references."""
        from agents.main_agent.core.tool_result_offload import build_tool_result_offloader

        body = "\n".join(f"line {i}: budget detail" for i in range(4000))
        message = asyncio.run(_offload(build_tool_result_offloader(session_id=PARENT, user_id=USER), body))
        reference = _keys(s3)[0].rsplit("/", 1)[-1]
        assert reference in str(message)

        assert mod.copy_referenced_results(USER, PARENT, CHILD, [[message], None]) == 1
        mod.delete_offloaded_results(USER, PARENT)

        child = build_tool_result_offloader(session_id=CHILD, user_id=USER)
        assert "line 3999: budget detail" in asyncio.run(_retrieve(child, reference))


async def _offload(plugin, body):
    from strands.hooks.events import AfterToolCallEvent

    agent = _agent(plugin)
    event = AfterToolCallEvent(
        agent=agent,
        selected_tool=None,
        tool_use={"toolUseId": "tooluse_abc", "name": "search", "input": {}},
        invocation_state={},
        result={"toolUseId": "tooluse_abc", "status": "success", "content": [{"text": body}]},
    )
    await plugin._handle_tool_result(event)
    return {"role": "user", "content": [{"toolResult": event.result}]}


async def _retrieve(plugin, reference):
    from strands.vended_plugins.context_offloader.plugin import _retrieve_content

    content, _ = await _retrieve_content(plugin._storage_for_agent(_agent(plugin)), reference)
    return content.decode()


def _agent(plugin):
    from unittest.mock import AsyncMock

    agent = MagicMock()
    agent.model.count_tokens = AsyncMock(return_value=25_000)
    agent.event_loop_metrics.cycle_count = 1
    plugin.init_agent(agent)
    return agent
