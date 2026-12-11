"""Pin how the invocation route calls ``get_agent`` for memory-bound agents.

The route handler is too large to drive end to end in a unit test, and the two
properties below fail silently (an orphaned paused agent; a tool-less agent in
a live cache slot), so they are pinned at the call sites. Shared Projects 2.1.
"""

import ast
from pathlib import Path

ROUTES = Path(__file__).resolve().parents[3] / "src" / "apis" / "inference_api" / "chat" / "routes.py"


def _get_agent_calls():
    tree = ast.parse(ROUTES.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "get_agent":
            yield {kw.arg: kw.value for kw in node.keywords if kw.arg}


def _is_true(value):
    return isinstance(value, ast.Constant) and value.value is True


def _is_false(value):
    return isinstance(value, ast.Constant) and value.value is False


def test_resume_replays_the_memory_binding_and_never_writes_the_cache():
    resumes = [kw for kw in _get_agent_calls() if _is_true(kw.get("is_resume"))]
    assert len(resumes) == 1
    kw = resumes[0]
    assert ast.unparse(kw["memory_binding"]) == "snapshot.memory_binding"
    assert _is_false(kw.get("cache_write")), "a resume miss would seed a tool-less agent"


def test_the_main_turn_passes_the_binding_it_built_tools_from():
    mains = [
        kw for kw in _get_agent_calls()
        if _is_false(kw.get("is_resume")) and "extra_tools_key_described" in kw
    ]
    assert len(mains) == 1
    assert ast.unparse(mains[0]["memory_binding"]) == "turn_tools.memory_binding_key"


def test_memory_context_is_passed_on_the_main_turn_and_replayed_on_resume():
    calls = list(_get_agent_calls())
    resume = [kw for kw in calls if _is_true(kw.get("is_resume"))][0]
    main = [kw for kw in calls if _is_false(kw.get("is_resume")) and "extra_tools_key_described" in kw][0]
    assert ast.unparse(resume["memory_context"]) == "snapshot.memory_context"
    assert ast.unparse(main["memory_context"]) == "memory_context"


def test_a_harness_keys_on_the_scopes_its_tools_were_built_from():
    """Shared Projects 2.4b: the harness's tools and its key element come from one object.

    ``build_project_memory_tools(project_memory, …)`` and
    ``project_memory.binding_key()`` must both be driven by the same
    ``project_memory``, or a cached agent could hold tools for other spaces.
    """
    source = ROUTES.read_text()
    tree = ast.parse(source)
    assigned = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigned.setdefault(node.targets[0].id, []).append(ast.unparse(node.value))
    assert any("project_memory.binding_key()" in v for v in assigned["memory_binding_key"])
    assert "build_project_memory_tools(project_memory, current_user)" in source
    assert "project_memory.memory_context or None" in assigned["memory_context"]
    # PA.3: a personal copy's tools and key come from one object too.
    assert any("personal_memory.binding_key()" in v for v in assigned["memory_binding_key"])
    assert "build_personal_memory_tools(personal_memory, current_user)" in source


def test_every_turn_build_carries_the_text_only_flag():
    """Dropped on any of these, a text-only model is sent the media blocks in
    history and fails the turn. The main turn and the App dispatch share a
    cache slot; resume replays the snapshot."""
    calls = list(_get_agent_calls())
    resume = [kw for kw in calls if _is_true(kw.get("is_resume"))][0]
    main = [kw for kw in calls if _is_false(kw.get("is_resume")) and "extra_tools_key_described" in kw][0]
    dispatch = [kw for kw in calls if _is_false(kw.get("is_resume")) and "extra_tools_key_described" not in kw]
    assert ast.unparse(main["text_only_model"]) == "turn_model.text_only"
    assert ast.unparse(resume["text_only_model"]) == "bool(snapshot.text_only_model)"
    assert len(dispatch) == 1
    assert ast.unparse(dispatch[0]["text_only_model"]) == "is_text_only_model(input_modalities)"


def test_a_task_runs_agent_is_never_cached():
    """A task card's run carries its write gate (chief-of-staff-thread.md §9.4), registered on the
    agent. Cached, a later attended turn in the task's conversation would be gated too."""
    main = [kw for kw in _get_agent_calls() if _is_false(kw.get("is_resume")) and "extra_tools_key_described" in kw]
    assert ast.unparse(main[0]["cache_write"]) == "not _is_task_run(input_data)"
