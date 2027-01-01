"""scripts/idle_return_eval.py (docs/one-pagers/idle-return-policy.md). No AWS: the client is a stub."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, List

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import idle_return_eval as ev  # noqa: E402
from compaction_quality.arms import Arm  # noqa: E402
from compaction_quality.corpus import CorpusConfig, build_transcript, message_text  # noqa: E402

SONNET = "us.anthropic.claude-sonnet-5-6"


class StubBedrock:
    """Plays back ``script``; a missing entry answers UNKNOWN."""

    def __init__(self, *script: Dict[str, Any]) -> None:
        self.script, self.requests = list(script), []

    def converse(self, **request: Any) -> Dict[str, Any]:
        self.requests.append(request)
        block = self.script.pop(0) if self.script else {"text": "UNKNOWN"}
        return {
            "output": {"message": {"role": "assistant", "content": [block]}},
            "stopReason": "tool_use" if "toolUse" in block else "end_turn",
            "usage": {"inputTokens": 1_000, "outputTokens": 100, "cacheWriteInputTokens": 10_000},
        }


def _use(**arguments: Any) -> Dict[str, Any]:
    name = "retrieve_offloaded_content" if "reference" in arguments else "search_sources"
    return {"toolUse": {"toolUseId": "t1", "name": name, "input": arguments}}


@pytest.fixture(scope="module")
def transcript():
    return build_transcript(0, CorpusConfig(turns=30))


@pytest.fixture(scope="module")
def histories(transcript):
    # No summary model: the cut, not the wording, is under test.
    arms = {
        "full": Arm("full", None, ""),
        "today": Arm("today", ev.CompactionConfig(summary_model_enabled=False), ""),
        "trim": Arm("trim", ev.CompactionConfig(
            ceiling_cap_tokens=ev.TRIGGER_TOKENS, floor_ratio=ev.FLOOR_RATIO, summary_model_enabled=False), ""),
    }
    records = [{"startTurn": 0, "endTurn": 1, "text": "A record."}]
    built = ev.build_histories(transcript, records, arms, window=1_000_000, pointer=ev.POINTERS["original"])
    return {b["arm"]: b for b in built}


class TestHistories:
    def test_every_arm_is_built(self, histories):
        assert sorted(histories) == sorted(ev.ARM_NAMES)

    def test_the_recoverable_arm_differs_only_by_the_pointer(self, histories):
        for plain, pointed in (("trim", "trim_ref"), ("trim_fb", "trim_ref_fb")):
            before, after = histories[plain], histories[pointed]
            assert after["history"][1:] == before["history"][1:]
            text = message_text(after["history"][0])
            assert text.replace(ev.POINTERS["original"], "", 1) == message_text(before["history"][0])
            assert before["store"] is None

    def test_the_store_holds_the_dropped_turns_and_no_other(self, histories, transcript):
        built = histories["trim_ref"]
        assert built["dropped"]
        for index, turn in enumerate(transcript.turns):
            assert (message_text(turn[-1]) in built["store"]) is (index in built["dropped"])

    def test_a_history_without_a_summary_is_refused(self):
        with pytest.raises(ValueError):
            ev.add_pointer([{"role": "user", "content": [{"text": "hi"}]}], "summary", "pointer")


class TestLookup:
    STORE = "one\ntwo needle\nthree"

    def test_pattern_range_and_full(self):
        assert "needle" in ev.lookup(self.STORE, {"reference": ev.REFERENCE, "pattern": "needle"})
        assert "needle" not in ev.lookup(self.STORE, {"reference": ev.REFERENCE, "line_range": {"start": 3, "end": 3}})
        assert ev.lookup(self.STORE, {"reference": f"`{ev.REFERENCE}`"}) == self.STORE

    def test_an_arm_without_a_store_and_a_wrong_reference_both_fail(self):
        with pytest.raises(ValueError):
            ev.lookup(None, {"reference": ev.REFERENCE})
        with pytest.raises(ValueError):
            ev.lookup(self.STORE, {"reference": "other"})


class TestSpending:
    def test_price_per_bucket_and_past_the_long_context_line(self):
        million = 1_000_000
        assert ev.price(SONNET, {"inputTokens": million}) == pytest.approx(2.20)
        assert ev.price(SONNET, {"cacheReadInputTokens": million}) == pytest.approx(0.11)
        assert ev.price(SONNET, {"cacheWriteInputTokens": million}) == pytest.approx(2.75)
        assert ev.price(SONNET, {"outputTokens": million}) == pytest.approx(11.00)
        assert ev.price(ev.HAIKU_5_5, {"inputTokens": 100_000}) == pytest.approx(0.011)
        assert ev.price(ev.HAIKU_5_5, {"inputTokens": 200_000}) == pytest.approx(0.11)

    def test_the_cap_stops_the_next_call_and_survives_a_restart(self, tmp_path):
        ledger, stub = tmp_path / "spend.jsonl", StubBedrock()
        ev.MeteredClient(stub, ledger, 0.01).converse(modelId=SONNET)
        again = ev.MeteredClient(stub, ledger, 0.01)
        assert again.spent > 0.01
        with pytest.raises(ev.CapReached):
            again.converse(modelId=SONNET)
        assert len(stub.requests) == 1

    def test_run_refuses_without_yes_or_rates(self, tmp_path, capsys):
        base = ["run", "--out", str(tmp_path / "x"), "--cap", "1"]
        assert ev.main(base) == 1
        assert "--yes" in capsys.readouterr().out
        assert ev.main([*base, "--yes", "--model-id", "unknown"]) == 2
        assert ev.main([*base, "--yes", "--arms", "nope"]) == 2
        assert not (tmp_path / "x").exists()


class TestAsk:
    def _ask(self, tmp_path, built, plant, *script):
        stub = StubBedrock(*script)
        client = ev.MeteredClient(stub, tmp_path / "spend.jsonl", 100)
        return ev.ask(client, SONNET, built, plant, 0), stub

    def test_a_lookup_is_answered_from_the_store(self, tmp_path, histories, transcript):
        built = histories["trim_ref_fb"]
        plant = next(p for p in transcript.plants if p.turn in built["dropped"])
        value = plant.expected[0]
        row, stub = self._ask(
            tmp_path, built, plant, _use(reference=ev.REFERENCE, pattern=ev.re.escape(value)), {"text": value})
        assert row["correct"] and row["dropped"] and row["calls"][0]["found"]
        assert value in stub.requests[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
        assert row["usd"] == pytest.approx(2 * row["first"]["usd"])

    def test_a_failed_lookup_and_the_source_library_are_told_apart(self, tmp_path, histories, transcript):
        row, _ = self._ask(
            tmp_path, histories["trim"], transcript.plants[0], _use(reference=ev.REFERENCE), _use(query="x"))
        assert [(c["name"], c["status"]) for c in row["calls"]] == [
            ("retrieve_offloaded_content", "error"), ("search_sources", "success")]
        assert row["abstained"] and not row["correct"]


def test_run_eval_resumes_without_repeating_a_question(tmp_path):
    args = argparse.Namespace(
        conversations="30:1", window=1_000_000, pointer="original", k=1, model_id=SONNET)
    (tmp_path / "records-30-0.json").write_text("[]")
    stub = StubBedrock()
    client = ev.MeteredClient(stub, tmp_path / "spend.jsonl", 100)
    ev.run_eval(client, args, tmp_path, ["full", "trim_ref_fb"])
    rows = ev.read_jsonl(tmp_path / "results.jsonl")
    assert len(rows) == len({r["key"] for r in rows}) == 18
    asked = len(stub.requests)
    ev.run_eval(client, args, tmp_path, ["full", "trim_ref_fb"])
    assert len(stub.requests) == asked


def _row(arm: str, plant: str, answer: str, expected: str = "the Annex", **extra: Any) -> Dict[str, Any]:
    return {
        "arm": arm, "turns": 30, "variant": 0, "plantId": plant, "answer": answer, "expected": [expected],
        "correct": answer == expected, "abstained": answer == "UNKNOWN", "calls": [], "usd": 0.5,
        "first": {"usd": 0.5, "cacheWriteInputTokens": 100}, **extra,
    }


def test_score_pairs_facts_by_majority_and_prices_lookups():
    rows: List[Dict[str, Any]] = [
        _row("full", "a", "the Annex"), _row("full", "b", "the Annex"),
        _row("trim", "a", "Annex"),  # the same value without "the"
        _row("trim", "b", "the Annex"), _row("trim", "b", "UNKNOWN"),
        _row("trim", "b", "UNKNOWN", usd=0.75, calls=[{"name": "x"}]),
    ]
    full, trim = ev.score(rows)
    assert (full["recalled"], full["facts"]) == (2, 2)
    assert (trim["recalled"], trim["right"], trim["losses"], trim["wins"], trim["abstained"]) == (1, 2, 1, 0, 2)
    assert trim["usdPerAnswerWithCalls"] == pytest.approx(0.25)


def test_a_wrong_value_is_not_excused():
    assert not ev.is_right(_row("trim", "a", "the Library"))
    assert not ev.is_right(_row("trim", "a", "IEEE", expected="IEEE numeric"))
