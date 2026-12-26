"""
Shared fixtures for session submodule tests.

Provides moto-backed DynamoDB table with SessionLookupIndex GSI,
mock AgentCore Memory components, and message builder helpers.
"""

import json
import threading
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

from agents.main_agent.session.compaction_models import CompactionConfig, CompactionState


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TABLE_NAME = "test-sessions-metadata"
REGION = "us-east-1"
TEST_SESSION_ID = "session-test-001"
TEST_USER_ID = "user-test-001"
TEST_MEMORY_ID = "mem-test-001"
TEST_ACTOR_ID = "actor-test-001"


# ---------------------------------------------------------------------------
# Message builder helpers
# ---------------------------------------------------------------------------

def make_user_message(text: str) -> dict:
    return {"role": "user", "content": [{"text": text}]}


def make_assistant_message(text: str) -> dict:
    return {"role": "assistant", "content": [{"text": text}]}


def make_tool_use_message(tool_id: str, name: str, tool_input: dict) -> dict:
    return {
        "role": "assistant",
        "content": [{"toolUse": {"toolUseId": tool_id, "name": name, "input": tool_input}}],
    }


def make_tool_result_message(tool_id: str, text: str) -> dict:
    return {
        "role": "user",
        "content": [{"toolResult": {"toolUseId": tool_id, "content": [{"text": text}]}}],
    }


def make_tool_result_json_message(tool_id: str, json_content: dict) -> dict:
    return {
        "role": "user",
        "content": [{"toolResult": {"toolUseId": tool_id, "content": [{"json": json_content}]}}],
    }


def make_tool_result_image_message(
    tool_id: str, image_bytes: bytes = b"fake-img", fmt: str = "png"
) -> dict:
    return {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": tool_id,
                    "content": [{"image": {"format": fmt, "source": {"bytes": image_bytes}}}],
                }
            }
        ],
    }


def make_image_message(image_bytes: bytes = b"fake-img", fmt: str = "png") -> dict:
    return {
        "role": "user",
        "content": [{"image": {"format": fmt, "source": {"bytes": image_bytes}}}],
    }


def make_tool_use_string_input_message(tool_id: str, name: str, string_input: str) -> dict:
    return {
        "role": "assistant",
        "content": [{"toolUse": {"toolUseId": tool_id, "name": name, "input": string_input}}],
    }


def make_conversation(num_turns: int) -> list:
    """Build a multi-turn conversation: [user, assistant, user, assistant, ...]."""
    messages = []
    for i in range(num_turns):
        messages.append(make_user_message(f"Question {i}"))
        messages.append(make_assistant_message(f"Answer {i}"))
    return messages


# ---------------------------------------------------------------------------
# Mock AgentCore Memory config
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_agentcore_config():
    config = MagicMock()
    config.session_id = TEST_SESSION_ID
    config.memory_id = TEST_MEMORY_ID
    config.actor_id = TEST_ACTOR_ID
    config.batch_size = 1
    config.flush_interval_seconds = None
    return config


# ---------------------------------------------------------------------------
# Compaction config fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def compaction_config() -> CompactionConfig:
    return CompactionConfig(
        enabled=True,
        token_threshold=1000,
        protected_turns=3,
        max_tool_content_length=50,
        # These suites pin the immediate-apply path (checkpoint moves at turn
        # end). Paid-when-free deferral is the default in prod and has its own
        # suite: test_compaction_deferred_apply.py.
        deferred_apply_enabled=False,
    )


@pytest.fixture
def compaction_config_disabled() -> CompactionConfig:
    return CompactionConfig(enabled=False)


# ---------------------------------------------------------------------------
# Moto DynamoDB table with SessionLookupIndex GSI
# ---------------------------------------------------------------------------

@pytest.fixture
def dynamodb_sessions_table():
    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name=REGION)
        table = dynamodb.create_table(
            TableName=TABLE_NAME,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
                {"AttributeName": "GSI_PK", "AttributeType": "S"},
                {"AttributeName": "GSI_SK", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "SessionLookupIndex",
                    "KeySchema": [
                        {"AttributeName": "GSI_PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI_SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        table.meta.client.get_waiter("table_exists").wait(TableName=TABLE_NAME)
        yield table


def seed_session_record(table, session_id: str, user_id: str, compaction=None) -> dict:
    """Insert a session metadata record into the moto table."""
    item = {
        "PK": f"USER#{user_id}",
        "SK": f"S#ACTIVE#2026-03-08T00:00:00Z#{session_id}",
        "GSI_PK": f"SESSION#{session_id}",
        "GSI_SK": "META",
        "userId": user_id,
        "sessionId": session_id,
    }
    if compaction is not None:
        item["compaction"] = compaction
    table.put_item(Item=item)
    return item


# ---------------------------------------------------------------------------
# Mock parent __init__ — sets required attributes without AWS calls
# ---------------------------------------------------------------------------

def _mock_parent_init(config):
    """Return a replacement __init__ for AgentCoreMemorySessionManager."""
    def _init(self, agentcore_memory_config=None, region_name=None, **kwargs):
        cfg = agentcore_memory_config or config
        self.config = cfg
        self.memory_client = MagicMock()
        self.session_repository = self
        self.session_id = cfg.session_id
        self._is_new_session = True
        self.session = MagicMock()
        self._latest_agent_message = {}
        self._last_synced_internal_state = {}
        self.has_existing_agent = False
        self.converter = MagicMock()
        self._message_buffer = []
        self._message_lock = threading.Lock()
        self._agent_state_buffer = []
        self._agent_state_lock = threading.Lock()
        self._agent_created_at_cache = {}
        self._flush_timer = None
        self._timer_lock = threading.Lock()
        self._shutdown = False
    return _init


# ---------------------------------------------------------------------------
# TurnBasedSessionManager factory fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def make_session_manager(mock_agentcore_config):
    """
    Factory fixture — returns a callable that creates a TurnBasedSessionManager
    with AgentCoreMemorySessionManager.__init__ and .initialize() mocked out
    so no AWS calls are made.

    The parent's initialize() is replaced with a shim that simulates the SDK
    behavior: read the agent, load messages from list_messages(), and populate
    agent.messages. This allows tests to control the loaded messages by setting
    mgr.read_agent and mgr.list_messages before calling mgr.initialize(agent).
    """
    active_patches = []

    def _factory(compaction_config=None, user_id=TEST_USER_ID, **kwargs):
        from bedrock_agentcore.memory.integrations.strands.session_manager import (
            AgentCoreMemorySessionManager,
        )
        from agents.main_agent.session.turn_based_session_manager import TurnBasedSessionManager

        # Reset class-level state between tests
        TurnBasedSessionManager._dynamodb_table = None
        TurnBasedSessionManager._dynamodb_table_name = None

        _initialized_agent_ids = set()

        def _mock_sdk_initialize(self_inner, agent, **kw):
            """Simulate what the SDK's initialize() does: load messages into agent."""
            from strands.types.exceptions import SessionException

            # SDK tracks agent_ids and raises on duplicate
            if agent.agent_id in _initialized_agent_ids:
                raise SessionException(f"Agent ID must be unique: {agent.agent_id}")
            _initialized_agent_ids.add(agent.agent_id)

            session_agent = self_inner.read_agent(agent.agent_id)
            if session_agent is None:
                self_inner.create_agent(agent.agent_id)
            else:
                session_messages = self_inner.list_messages(agent.agent_id)
                loaded = [sm.to_message() for sm in session_messages]
                agent.messages = loaded

            # SDK always sets these after initialization
            self_inner.has_existing_agent = True
            self_inner._is_new_session = False

        with patch.object(
            AgentCoreMemorySessionManager,
            "__init__",
            _mock_parent_init(mock_agentcore_config),
        ):
            mgr = TurnBasedSessionManager(
                agentcore_memory_config=mock_agentcore_config,
                region_name=REGION,
                compaction_config=compaction_config,
                user_id=user_id,
                **kwargs,
            )

        # Patch the parent's initialize so super().initialize() uses our shim.
        # Keep the patch active for the lifetime of the test.
        p = patch.object(
            AgentCoreMemorySessionManager,
            "initialize",
            _mock_sdk_initialize,
        )
        p.start()
        active_patches.append(p)

        # Set up mock methods for session repository operations
        # (These are inherited from AgentCoreMemorySessionManager and called via self)
        mgr.read_agent = MagicMock(return_value=None)
        mgr.list_messages = MagicMock(return_value=[])
        mgr.create_agent = MagicMock()
        mgr.create_message = MagicMock()

        return mgr

    yield _factory

    # Newest first: each patch restores what it replaced, so with two managers
    # the other order leaves the first one's shim on the SDK class for good.
    for p in reversed(active_patches):
        p.stop()
    active_patches.clear()
