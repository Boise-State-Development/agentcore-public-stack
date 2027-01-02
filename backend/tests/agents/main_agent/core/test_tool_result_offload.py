"""Tool-result offload at intake — thresholds spec §3.6 (PR-4)."""

import json
import re
import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agents.main_agent.core import tool_result_offload as tro
from agents.main_agent.core.tool_result_offload import (
    PREFILTER_RATIO,
    build_tool_result_offloader,
    offload_prefix,
    tool_result_offload_enabled,
)


class _FakeStorage:
    """Unified-Storage-shaped in-memory backend (write/read), like strands.storage."""

    def __init__(self):
        self.objects = {}

    async def write(self, key, data):
        self.objects[key] = data

    async def read(self, key):
        return self.objects.get(key)

    async def delete(self, key):
        self.objects.pop(key, None)

    async def list(self, query=""):
        return [k for k in self.objects if k.startswith(query)]


class _Agent:
    """Weak-referenceable stand-in (the plugin keys WeakKeyDictionaries on the agent)."""

    def __init__(self, model=None):
        self.model = model
        self.event_loop_metrics = SimpleNamespace(cycle_count=1)
        self.storage = None
        self.sandbox = None
        #: ``(callback, event_type, order)`` for every ``add_hook`` call, the way
        #: the plugin registers its tool-result callback since strands 1.63.0.
        self.added_hooks = []

    def add_hook(self, callback, event_type=None, order=None):
        self.added_hooks.append((callback, event_type, order))


def _event(text, tool_name="gmail_search", count_tokens=None):
    result = {"toolUseId": "t1", "status": "success", "content": [{"text": text}]}
    model = SimpleNamespace(count_tokens=count_tokens or AsyncMock(return_value=len(text) // 4))
    agent = _Agent(model)
    return SimpleNamespace(
        result=result,
        tool_use={"toolUseId": "t1", "name": tool_name},
        selected_tool=None,
        cancel_message=None,
        agent=agent,
    )


@pytest.fixture
def offloader(monkeypatch):
    monkeypatch.setenv("AGENTCORE_TOOL_RESULT_OFFLOAD_MAX_TOKENS", "1000")
    monkeypatch.setenv("AGENTCORE_TOOL_RESULT_OFFLOAD_PREVIEW_TOKENS", "100")
    storage = _FakeStorage()
    plugin = build_tool_result_offloader(session_id="s1", user_id="u1", storage=storage)
    assert plugin is not None
    # Bind storage the way init_agent would.
    agent = _Agent()
    plugin.init_agent(agent)
    plugin.test_agent = agent
    return plugin, storage


class TestBuilder:
    def test_flag_default_on_only_literal_false_off(self, monkeypatch):
        monkeypatch.delenv("AGENTCORE_TOOL_RESULT_OFFLOAD_ENABLED", raising=False)
        assert tool_result_offload_enabled() is True
        monkeypatch.setenv("AGENTCORE_TOOL_RESULT_OFFLOAD_ENABLED", "false")
        assert tool_result_offload_enabled() is False
        assert build_tool_result_offloader(session_id="s", user_id="u", storage=_FakeStorage()) is None

    def test_no_bucket_means_no_plugin(self, monkeypatch):
        monkeypatch.delenv("S3_USER_FILES_BUCKET_NAME", raising=False)
        assert build_tool_result_offloader(session_id="s", user_id="u") is None

    def test_s3_backend_is_scoped_per_user_and_session(self, monkeypatch):
        monkeypatch.setenv("S3_USER_FILES_BUCKET_NAME", "files-bucket")
        captured = {}

        class FakeS3Storage:
            def __init__(self, bucket, *, prefix="", region_name=None, **kw):
                captured.update(bucket=bucket, prefix=prefix, region=region_name)

            async def write(self, k, d): ...
            async def read(self, k): ...
            async def delete(self, k): ...
            async def list(self, q=""): return []

        monkeypatch.setitem(sys.modules, "strands.storage", types.SimpleNamespace(S3Storage=FakeS3Storage))
        plugin = build_tool_result_offloader(session_id="sess", user_id="usr", region="us-west-2")
        assert plugin is not None
        assert captured == {"bucket": "files-bucket", "prefix": "compaction-offload/usr/sess", "region": "us-west-2"}
        assert offload_prefix("usr", "sess") == "compaction-offload/usr/sess"

    def test_configuration(self, offloader):
        plugin, _ = offloader
        assert plugin._max_result_tokens == 1000
        assert plugin._preview_tokens == 100
        assert plugin._evict_after_cycles is None  # no eviction from the model path
        assert plugin._include_retrieval_tool is True
        assert type(plugin).__name__ == "BoundedToolResultOffloader"

    def test_preview_is_clamped_below_gate(self, monkeypatch):
        monkeypatch.setenv("AGENTCORE_TOOL_RESULT_OFFLOAD_MAX_TOKENS", "500")
        monkeypatch.setenv("AGENTCORE_TOOL_RESULT_OFFLOAD_PREVIEW_TOKENS", "9000")
        plugin = build_tool_result_offloader(session_id="s", user_id="u", storage=_FakeStorage())
        assert plugin._preview_tokens == 499


class TestPrefilterAndOffload:
    @pytest.mark.asyncio
    async def test_small_result_skips_count_tokens_and_is_untouched(self, offloader):
        plugin, storage = offloader
        counter = AsyncMock(return_value=10)
        ev = _event("short result", count_tokens=counter)
        before = ev.result
        await plugin._handle_tool_result(ev)
        counter.assert_not_called()
        assert ev.result is before and storage.objects == {}

    @pytest.mark.asyncio
    async def test_borderline_result_is_measured_by_count_tokens(self, offloader):
        plugin, _ = offloader
        # ~600 estimated tokens: over the pre-filter (500) but under the gate (1000).
        counter = AsyncMock(return_value=600)
        ev = _event("x" * 2400, count_tokens=counter)
        before = ev.result
        await plugin._handle_tool_result(ev)
        counter.assert_called_once()
        assert ev.result is before

    @pytest.mark.asyncio
    async def test_oversized_result_is_offloaded_with_preview_and_reference(self, offloader, monkeypatch):
        plugin, storage = offloader
        import apis.shared.observability.emf as emf
        emitted = []
        monkeypatch.setattr(emf, "emit_emf_metrics", lambda ns, metrics, properties=None, units=None: emitted.append((ns, metrics, properties)))
        monkeypatch.delenv("PROMPT_CACHE_OBSERVABILITY_ENABLED", raising=False)

        body = "header line\n" + ("row data " * 2000)
        ev = _event(body, count_tokens=AsyncMock(return_value=5000))
        await plugin._handle_tool_result(ev)

        text = ev.result["content"][0]["text"]
        assert text.startswith("[Offloaded:")
        assert "retrieve_offloaded_content" in text
        assert "header line" in text  # preview keeps the head
        assert len(text) < len(body) // 4
        assert len(storage.objects) == 1  # the full block landed in storage
        assert ev.result["toolUseId"] == "t1" and ev.result["status"] == "success"
        assert emitted and emitted[0][0] == "AgentCoreStack/Compaction"
        assert emitted[0][1]["ToolResultOffloaded"] == 1
        assert emitted[0][2]["toolName"] == "gmail_search"
        assert "row data" not in str(emitted[0][2])  # content-free

    @pytest.mark.asyncio
    async def test_storage_failure_keeps_original_result(self, offloader):
        plugin, storage = offloader

        async def boom(key, data):
            raise RuntimeError("s3 down")

        storage.write = boom
        ev = _event("y" * 20000, count_tokens=AsyncMock(return_value=5000))
        before = ev.result
        await plugin._handle_tool_result(ev)
        assert ev.result is before

    @pytest.mark.asyncio
    async def test_count_tokens_failure_keeps_original_result(self, offloader):
        plugin, _ = offloader
        ev = _event("z" * 20000, count_tokens=AsyncMock(side_effect=RuntimeError("AccessDenied")))
        before = ev.result
        await plugin._handle_tool_result(ev)
        assert ev.result is before

    def test_prefilter_ratio_is_half_the_gate(self):
        assert PREFILTER_RATIO == 0.5


class TestOneLineJson:
    """MCP servers send JSON as one line, and the retrieval tool searches by line."""

    @staticmethod
    def _payload(count=400):
        items = [{"number": n, "title": f"Issue {n:04d}", "state": "open"} for n in range(count)]
        return json.dumps({"items": items}, separators=(",", ":"))

    @pytest.mark.asyncio
    async def test_a_record_deep_in_the_payload_is_found_by_pattern(self, offloader):
        plugin, _ = offloader
        payload = self._payload()
        ev = _event(payload, count_tokens=AsyncMock(return_value=8000))
        await plugin._handle_tool_result(ev)

        # The reference as the model reads it, not the storage key behind it.
        reference = re.search(r"^  (\S+) \(text,", ev.result["content"][0]["text"], re.M).group(1)
        found = await plugin.retrieve_offloaded_content._tool_func(
            reference=reference,
            pattern="Issue 0377",
            context_lines=0,
            tool_context=SimpleNamespace(agent=ev.agent),
        )
        assert '{"number":377,"title":"Issue 0377","state":"open"}' in found
        assert len(found) < 200

        whole = await plugin.retrieve_offloaded_content._tool_func(
            reference=reference, tool_context=SimpleNamespace(agent=ev.agent)
        )
        assert json.loads(whole) == json.loads(payload)

    @pytest.mark.asyncio
    async def test_a_result_under_the_gate_keeps_the_servers_text(self, offloader):
        plugin, storage = offloader
        ev = _event(self._payload(), count_tokens=AsyncMock(return_value=900))
        before = ev.result
        await plugin._handle_tool_result(ev)
        assert ev.result is before and storage.objects == {}

    @pytest.mark.asyncio
    async def test_a_failed_store_keeps_the_servers_text(self, offloader):
        plugin, storage = offloader
        storage.write = AsyncMock(side_effect=RuntimeError("s3 down"))
        ev = _event(self._payload(), count_tokens=AsyncMock(return_value=8000))
        before = ev.result
        await plugin._handle_tool_result(ev)
        assert ev.result is before

    @pytest.mark.asyncio
    async def test_a_failed_count_keeps_the_servers_text(self, offloader):
        plugin, _ = offloader
        ev = _event(self._payload(), count_tokens=AsyncMock(side_effect=RuntimeError("AccessDenied")))
        before = ev.result
        await plugin._handle_tool_result(ev)
        assert ev.result is before


class TestReadOffloadedResult:
    """What ``run_code`` reads: written by the real plugin, so a key or framing change upstream fails here."""

    @staticmethod
    async def _offload(plugin, *blocks):
        ev = _event("")
        ev.result["content"] = list(blocks)
        ev.agent.model.count_tokens = AsyncMock(return_value=8000)
        await plugin._handle_tool_result(ev)
        return re.findall(r"^  (\S+) \(", ev.result["content"][0]["text"], re.M)

    @pytest.mark.asyncio
    async def test_every_block_reads_back_by_the_reference_the_model_sees(self, offloader):
        plugin, storage = offloader
        references = await self._offload(
            plugin,
            {"text": "row\n" * 4000},
            {"json": {"a": [1, 2]}},
            {"image": {"format": "png", "source": {"bytes": b"png-bytes"}}},
        )
        found = [await tro.read_offloaded_result("u1", "s1", ref, storage=storage) for ref in references]
        assert found[0] == (("row\n" * 4000).encode(), "text/plain")
        assert (json.loads(found[1][0]), found[1][1]) == ({"a": [1, 2]}, "application/json")
        assert found[2] == (b"png-bytes", "image/png")

    @pytest.mark.asyncio
    async def test_s3_reads_are_scoped_to_the_callers_user_and_conversation(self, offloader, monkeypatch):
        plugin, written = offloader
        (reference,) = await self._offload(plugin, {"text": "secret\n" * 4000})
        objects = {f"{offload_prefix('u1', 's1')}/{key}": data for key, data in written.objects.items()}

        class FakeS3Storage:
            def __init__(self, bucket, *, prefix="", region_name=None):
                self.prefix = prefix

            async def read(self, key):
                return objects.get(f"{self.prefix}/{key}")

        monkeypatch.setenv("S3_USER_FILES_BUCKET_NAME", "files-bucket")
        import strands.storage

        monkeypatch.setattr(strands.storage, "S3Storage", FakeS3Storage)
        assert await tro.read_offloaded_result("u1", "s1", reference)
        assert await tro.read_offloaded_result("u2", "s1", reference) is None
        assert await tro.read_offloaded_result("u1", "s2", reference) is None

    @pytest.mark.parametrize("reference", ["", "../s2/t1_0", "a/b", "a\\b", "..", "x" * 600])
    @pytest.mark.asyncio
    async def test_a_reference_that_could_leave_the_prefix_is_never_read(self, reference):
        storage = SimpleNamespace(read=AsyncMock(side_effect=AssertionError("read")))
        assert await tro.read_offloaded_result("u1", "s1", reference, storage=storage) is None

    @pytest.mark.asyncio
    async def test_no_bucket_is_not_found_and_a_storage_failure_raises(self, monkeypatch):
        monkeypatch.delenv("S3_USER_FILES_BUCKET_NAME", raising=False)
        assert await tro.read_offloaded_result("u1", "s1", "t1_0") is None
        with pytest.raises(RuntimeError):
            await tro.read_offloaded_result(
                "u1", "s1", "t1_0", storage=SimpleNamespace(read=AsyncMock(side_effect=RuntimeError("s3 down")))
            )


class TestRunCodeHint:
    """The preview names ``run_code`` only to an agent that has it."""

    @staticmethod
    async def _preview(plugin, tools, block=None):
        ev = _event("")
        ev.result["content"] = [block or {"text": "row\n" * 4000}]
        ev.agent.model.count_tokens = AsyncMock(return_value=8000)
        ev.agent.tool_registry = SimpleNamespace(registry=dict.fromkeys(tools))
        await plugin._handle_tool_result(ev)
        return ev.result["content"][0]["text"]

    def test_the_name_is_the_real_tools(self):
        from agents.builtin_tools.code_sandbox import TOOL_NAME

        assert tro.RUN_CODE_TOOL == TOOL_NAME

    @pytest.mark.asyncio
    async def test_it_is_the_last_line_only_with_run_code(self, offloader):
        plugin, _ = offloader
        without = await self._preview(plugin, ["gmail_search"])
        with_it = await self._preview(plugin, ["gmail_search", "run_code"])
        assert "run_code" not in without
        assert with_it == f"{without}\n{tro.RUN_CODE_HINT}"

    @pytest.mark.asyncio
    async def test_an_image_has_nothing_to_count(self, offloader):
        plugin, _ = offloader
        image = {"image": {"format": "png", "source": {"bytes": b"x" * 20000}}}
        preview = await self._preview(plugin, ["run_code"], image)
        assert preview.startswith("[Offloaded:") and "run_code" not in preview


class TestSkillsExemption:
    """A skill's instructions are followed verbatim — never swapped for a preview."""

    def test_exempt_name_matches_the_strands_skills_tool(self):
        # Pinned to the real plugin so a rename in a Strands upgrade fails here
        # instead of silently re-enabling offload for skill instructions.
        from strands import AgentSkills, Skill

        plugin = AgentSkills(skills=[Skill(name="a-skill", description="d", instructions="i")])
        assert plugin.skills.tool_name in tro.OFFLOAD_EXEMPT_TOOLS

    def test_read_skill_file_is_not_exempt(self):
        assert "read_skill_file" not in tro.OFFLOAD_EXEMPT_TOOLS
        assert "read_skill_file" in tro.SKILL_FILE_INLINE_TOOLS


class TestSkillFileInlineBound:
    """A skill's reference file is read whole up to its own bound, offloaded past it."""

    @pytest.mark.asyncio
    async def test_a_reference_over_the_gate_but_under_the_bound_stays_inline(self, offloader, monkeypatch):
        monkeypatch.setenv("AGENTCORE_SKILL_FILE_INLINE_MAX_TOKENS", "8000")
        plugin, storage = offloader
        counter = AsyncMock(return_value=5000)
        playbook = "=== START AI RULES ===\n" + ("[Mandatory] Payment Tied to Acceptance. " * 450)
        ev = _event(playbook, tool_name="read_skill_file", count_tokens=counter)
        before = ev.result
        await plugin._handle_tool_result(ev)
        counter.assert_not_called()
        assert ev.result is before and storage.objects == {}

    @pytest.mark.asyncio
    async def test_a_reference_over_the_bound_is_still_offloaded(self, offloader, monkeypatch):
        monkeypatch.setenv("AGENTCORE_SKILL_FILE_INLINE_MAX_TOKENS", "2000")
        plugin, storage = offloader
        data = "id,value\n" + ("1234,abcdefgh\n" * 1200)
        ev = _event(data, tool_name="read_skill_file", count_tokens=AsyncMock(return_value=4500))
        await plugin._handle_tool_result(ev)
        assert ev.result["content"][0]["text"].startswith("[Offloaded:")
        assert len(storage.objects) == 1

    @pytest.mark.asyncio
    async def test_zero_restores_the_ordinary_gate(self, offloader, monkeypatch):
        monkeypatch.setenv("AGENTCORE_SKILL_FILE_INLINE_MAX_TOKENS", "0")
        plugin, storage = offloader
        ev = _event("x" * 20000, tool_name="read_skill_file", count_tokens=AsyncMock(return_value=5000))
        await plugin._handle_tool_result(ev)
        assert ev.result["content"][0]["text"].startswith("[Offloaded:")

    @pytest.mark.asyncio
    async def test_the_bound_is_only_for_skill_files(self, offloader, monkeypatch):
        monkeypatch.setenv("AGENTCORE_SKILL_FILE_INLINE_MAX_TOKENS", "8000")
        plugin, storage = offloader
        ev = _event("x" * 20000, tool_name="gmail_search", count_tokens=AsyncMock(return_value=5000))
        await plugin._handle_tool_result(ev)
        assert ev.result["content"][0]["text"].startswith("[Offloaded:")

    def test_the_default_bound_covers_a_large_playbook_and_no_more(self, monkeypatch):
        monkeypatch.delenv("AGENTCORE_SKILL_FILE_INLINE_MAX_TOKENS", raising=False)
        # ~48 KB of playbook text is ~12k tokens; a 1 MiB reference is ~260k.
        assert 12_000 < tro._skill_file_inline_max_tokens() < 260_000

    @pytest.mark.asyncio
    async def test_oversized_skills_result_is_not_offloaded(self, offloader):
        plugin, storage = offloader
        counter = AsyncMock(return_value=5000)
        instructions = "# Brand deck\n" + ("Always use the approved palette. " * 800)
        ev = _event(instructions, tool_name="skills", count_tokens=counter)
        before = ev.result
        await plugin._handle_tool_result(ev)
        counter.assert_not_called()
        assert ev.result is before
        assert ev.result["content"][0]["text"] == instructions
        assert storage.objects == {}


class TestKnowledgeBaseFilesExemption:
    """``project_files`` / ``knowledge_files`` reads stay whole: the tool already pages.

    Offloaded, a read came back as a preview of a ``json`` block the plugin
    stores as one escaped line, so line-pattern retrieval could not reach a
    section past the preview (eval case ``project_kb.large_read_file_by_name``).
    """

    def test_both_voices_are_exempt_by_their_real_names(self):
        from agents.builtin_tools.project_files_tool import KNOWLEDGE_FILES_TOOL_NAME, PROJECT_FILES_TOOL_NAME

        assert PROJECT_FILES_TOOL_NAME in tro.OFFLOAD_EXEMPT_TOOLS
        assert KNOWLEDGE_FILES_TOOL_NAME in tro.OFFLOAD_EXEMPT_TOOLS
        assert tro._should_offload(PROJECT_FILES_TOOL_NAME, 90_000) is False
        assert tro._should_offload(KNOWLEDGE_FILES_TOOL_NAME, 90_000) is False

    def test_the_exemption_rests_on_a_bounded_page(self):
        # The per-call page is what keeps an exempt read out of the
        # unbounded-pass-through class: 48 KB measured 9,149 tokens on Haiku 4.5.
        # Raising it raises every read's share of the cached prefix; revisit
        # the exemption if this moves.
        from apis.shared.files.workspace import WORKSPACE_READ_MAX_BYTES

        assert WORKSPACE_READ_MAX_BYTES <= 48 * 1024

    @pytest.mark.parametrize("voice", ["project", "knowledge"])
    @pytest.mark.asyncio
    async def test_a_full_page_read_reaches_the_model_whole(self, offloader, monkeypatch, voice):
        from agents.builtin_tools import project_files_tool as pf
        from apis.shared.assistants.kb_access import granted
        from apis.shared.auth.models import User
        from apis.shared.files.workspace import WORKSPACE_READ_MAX_BYTES

        user = User(user_id="u1", email="u1@example.edu", name="U", roles=["default"])
        sections = "".join(
            f"## Section {i}\n\n" + ("Policy text that fills the section. " * 40) + "\n\n" for i in range(1, 60)
        )
        assert len(sections.encode()) > WORKSPACE_READ_MAX_BYTES
        doc = {
            "documentId": "d1", "assistantId": "ast_1", "filename": "hr_handbook.md", "contentType": "text/markdown",
            "sizeBytes": len(sections), "s3Key": "assistants/ast_1/documents/d1/hr_handbook.md", "status": "complete",
        }
        monkeypatch.setattr(pf, "list_kb_documents", lambda assistant_id: [doc])
        monkeypatch.setattr(pf, "kb_document_text", lambda d, fmt, limit: sections)
        monkeypatch.setattr(
            "apis.shared.assistants.kb_access.resolve_kb_access", AsyncMock(return_value=granted("ast_1", "u1", "viewer"))
        )
        if voice == "project":
            files_tool, name = pf.make_project_files_tool("prj_1", "ast_1", user), pf.PROJECT_FILES_TOOL_NAME
        else:
            files_tool, name = pf.make_knowledge_files_tool("ast_1", user), pf.KNOWLEDGE_FILES_TOOL_NAME
        tool_result = await files_tool(filename="hr_handbook.md")
        result = {"toolUseId": "t1", **tool_result}

        plugin, storage = offloader
        counter = AsyncMock(return_value=12_000)  # well over the fixture's 1,000-token gate
        event = SimpleNamespace(
            result=result,
            tool_use={"toolUseId": "t1", "name": name},
            selected_tool=None,
            cancel_message=None,
            agent=_Agent(SimpleNamespace(count_tokens=counter)),
        )
        await plugin._handle_tool_result(event)

        counter.assert_not_called()
        assert event.result is result and storage.objects == {}
        page = event.result["content"][0]["json"]["content"]
        assert len(page.encode()) == WORKSPACE_READ_MAX_BYTES
        assert "## Section 7\n" in page

    @pytest.mark.asyncio
    async def test_a_tool_that_is_not_exempt_is_still_offloaded(self, offloader):
        # The exemption is by name, not by shape: a json result from any other tool still offloads.
        plugin, storage = offloader
        result = {"toolUseId": "t1", "status": "success", "content": [{"json": {"content": "line\n" * 5000}}]}
        event = SimpleNamespace(
            result=result,
            tool_use={"toolUseId": "t1", "name": "gmail_search"},
            selected_tool=None,
            cancel_message=None,
            agent=_Agent(SimpleNamespace(count_tokens=AsyncMock(return_value=5000))),
        )
        await plugin._handle_tool_result(event)
        assert event.result["content"][0]["text"].startswith("[Offloaded:")
        assert len(storage.objects) == 1


class TestChatAgentWiring:
    def test_chat_agent_adds_the_offloader_plugin(self, monkeypatch):
        from unittest.mock import MagicMock
        from agents.main_agent.chat_agent import ChatAgent
        from agents.main_agent.core import AgentFactory

        monkeypatch.setenv("S3_USER_FILES_BUCKET_NAME", "files-bucket")

        class FakeS3Storage:
            def __init__(self, bucket, *, prefix="", region_name=None, **kw):
                self.prefix = prefix

            async def write(self, k, d): ...
            async def read(self, k): ...
            async def delete(self, k): ...
            async def list(self, q=""): return []

        monkeypatch.setitem(sys.modules, "strands.storage", types.SimpleNamespace(S3Storage=FakeS3Storage))
        captured = {}
        monkeypatch.setattr(AgentFactory, "create_agent", staticmethod(lambda **kw: captured.update(kw) or MagicMock()))

        agent = ChatAgent.__new__(ChatAgent)
        agent.system_prompt = "BASE"
        agent.model_config = MagicMock()
        agent.session_manager = MagicMock()
        agent.session_id = "sess"
        agent.user_id = "usr"
        agent._accessible_skill_ids = None
        monkeypatch.setattr(ChatAgent, "_build_filtered_tools", lambda self: [], raising=False)
        monkeypatch.setattr(ChatAgent, "_create_hooks", lambda self: [], raising=False)

        agent._create_agent()

        plugins = captured["plugins"]
        assert plugins and type(plugins[0]).__name__ == "BoundedToolResultOffloader"
        assert plugins[0]._storage._prefix if hasattr(plugins[0]._storage, "_prefix") else True

    def test_chat_agent_without_bucket_passes_no_plugins(self, monkeypatch):
        from unittest.mock import MagicMock
        from agents.main_agent.chat_agent import ChatAgent
        from agents.main_agent.core import AgentFactory

        monkeypatch.delenv("S3_USER_FILES_BUCKET_NAME", raising=False)
        captured = {}
        monkeypatch.setattr(AgentFactory, "create_agent", staticmethod(lambda **kw: captured.update(kw) or MagicMock()))
        agent = ChatAgent.__new__(ChatAgent)
        agent.system_prompt = "BASE"
        agent.model_config = MagicMock()
        agent.session_manager = MagicMock()
        agent.session_id = "sess"
        agent.user_id = "usr"
        agent._accessible_skill_ids = None
        monkeypatch.setattr(ChatAgent, "_build_filtered_tools", lambda self: [], raising=False)
        monkeypatch.setattr(ChatAgent, "_create_hooks", lambda self: [], raising=False)
        agent._create_agent()
        # No offloader without a bucket. The action audit's middleware (on by default,
        # inert on an interactive turn) is the one plugin left; with it off, none.
        from agents.main_agent.core.action_audit import HeadlessActionAudit

        assert [type(p) for p in captured["plugins"] or []] == [HeadlessActionAudit]
        monkeypatch.setenv("HEADLESS_ACTION_AUDIT_ENABLED", "false")
        captured.clear()
        agent._create_agent()
        assert captured["plugins"] is None


class TestHookRegistration:
    """The plugin is only useful if Strands actually calls it.

    Every other test in this file invokes ``_handle_tool_result`` directly, so
    all of them passed while the callback was never registered with an agent.
    Through strands 1.62 the base's method was a discovered ``@hook``, and the
    mixin's undecorated override shadowed it by name: discovery found no
    ``_hook_event_types`` and dropped it. In prod that meant a 107k-token tool
    result reaching the prompt with the offloader loaded. Since 1.63.0
    ``init_agent`` registers the callback explicitly, so these tests pin
    exactly one registration, of our override, and none through discovery.
    """

    def _tool_result_registrations(self, plugin):
        return [h for h in plugin.test_agent.added_hooks if h[0].__name__ == "_handle_tool_result"]

    def test_init_agent_registers_our_override_once(self, offloader):
        from strands.hooks.events import AfterToolCallEvent

        plugin, _ = offloader
        registrations = self._tool_result_registrations(plugin)
        assert len(registrations) == 1, (
            "the tool-result callback is not registered by init_agent; if upstream "
            "moved it back to @hook discovery, the override must carry the marker again"
        )
        callback, event_type, _order = registrations[0]
        assert event_type is AfterToolCallEvent
        assert callback.__func__ is tro._OffloaderMixin._handle_tool_result

    def test_discovery_does_not_register_it_a_second_time(self, offloader):
        from strands.plugins._discovery import discover_hooks

        plugin, _ = offloader
        names = {h.__name__ for h in discover_hooks(plugin, "offload")}
        assert "_handle_tool_result" not in names, "registered twice: discovery and init_agent"
        # The eviction callback is still a discovered hook on the base; if it
        # goes missing, discovery itself changed shape.
        assert "_on_before_model_call" in names

    @pytest.mark.asyncio
    async def test_registered_callback_still_offloads(self, offloader):
        """The registered bound method is the real path, not just a marker."""
        plugin, storage = offloader
        callback = self._tool_result_registrations(plugin)[0][0]

        ev = _event("x" * 40_000, count_tokens=AsyncMock(return_value=10_000))
        before = ev.result
        await callback(ev)

        assert ev.result is not before, "the registered callback did not replace the oversized result"
        assert storage.objects, "nothing was written to storage"
