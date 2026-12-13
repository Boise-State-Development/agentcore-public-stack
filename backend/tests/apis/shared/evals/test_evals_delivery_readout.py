"""The attachment_delivery readout (unified-attachment-delivery §8.5)."""

from __future__ import annotations

import pytest

from apis.shared.evals.delivery_readout import delivery_readout, format_delivery_readout
from apis.shared.evals.report import ReportError, merge_family_baseline

MODEL = "us.anthropic.claude-haiku-5-5"


def _row(case, sample, passed, session, *, status="completed", first=1000, turn=4000, upload=300):
    return {"case_id": f"attachment_delivery.{case}", "family": "attachment_delivery", "sample": sample,
            "passed": passed, "status": status, "session_id": session, "model_id": MODEL, "upload_ms": upload,
            "timing": [{"firstTokenMs": first, "turnDurationMs": turn, "clientFirstTokenMs": first + 200,
                        "clientDurationMs": turn + 200}]}


def _call(status, cost, **extra):
    return {"cacheStatus": status, "cost": {"total": cost}, "modelInfo": {"modelId": MODEL}, **extra}


def test_readout_per_case_pass_rate_cost_timing_and_context():
    rows = [
        _row("follow_up_30k", 0, True, "s0", first=1000),
        _row("follow_up_30k", 1, True, "s1", first=3000),
        _row("follow_up_30k", 2, False, "s2", first=2000, status="error"),
    ]
    two_turns = [
        _call("first_write", 0.01, documentTokens=30500, documentsAttached=1, turnDurationMs=4000),
        _call("hit", 0.002, documentTokens=30500, turnDurationMs=2000,
              compactionEvents=[{"kind": "document_offload"}]),
    ]
    calls = {"s0": two_turns, "s1": two_turns, "s2": [_call("first_write", 0.01, turnDurationMs=1)]}
    (readout,) = delivery_readout(rows, calls)
    assert (readout.samples, readout.passes) == (3, 2)
    assert readout.cost_per_sample == pytest.approx((0.012 * 2 + 0.01) / 3)
    assert readout.first_token_ms == 2000 and readout.turn_duration_ms == 4000 and readout.upload_ms == 300
    assert readout.document_tokens == 30500
    assert readout.delivery == {"inline": 2, "none": 1}
    assert readout.second_turn_cache == {"hit": 2}
    assert readout.offloads == {"document_offload": 2} and readout.offloads_per_sample == pytest.approx(2 / 3)
    assert readout.failures == {"error": 1}
    table = format_delivery_readout([readout], title="Haiku 5.5")
    assert "| follow_up_30k | — | — | 2/3 |" in table and "2.0s" in table and "30,500" in table
    assert "s0" not in table and "s0" not in str(readout.to_dict())


def test_readout_without_cost_rows_still_reports_quality_and_timing():
    (readout,) = delivery_readout([_row("lookup_md_5k", 0, False, "s0")], None)
    assert readout.cost_per_sample is None and readout.failures == {"wrong answer": 1}
    assert "—" in format_delivery_readout([readout])


def test_the_plan_names_the_delivery_when_rows_carry_one():
    calls = {"s0": [_call("first_write", 0.01, attachmentPlan=[{"mode": "on_demand", "tokens": 300000}],
                          documentReads={"calls": 2, "pages": 9, "bytes": 1})]}
    (readout,) = delivery_readout([_row("lookup_md_300k", 0, True, "s0")], calls)
    assert readout.delivery == {"on_demand": 1}


def _baseline(families, cases, **extra):
    return {"schemaVersion": 1, "modelId": MODEL, "k": 3, "families": families, "promotedAt": "t",
            "source": {"gitCommit": "abc"}, "cases": cases, **extra}


def test_merging_a_family_replaces_only_that_familys_cases():
    existing = _baseline(["document_qa", "attachment_delivery"], {
        "document_qa.a": {"family": "document_qa", "passed": True},
        "attachment_delivery.gone": {"family": "attachment_delivery", "passed": False},
    }, judgeScores={"document_qa.a": {"grounded": 1.0}})
    promoted = _baseline(["attachment_delivery"], {
        "attachment_delivery.lookup_md_5k": {"family": "attachment_delivery", "passed": True}})
    merged = merge_family_baseline(existing, promoted)
    assert sorted(merged["cases"]) == ["attachment_delivery.lookup_md_5k", "document_qa.a"]
    assert merged["families"] == ["document_qa", "attachment_delivery"]
    assert merged["judgeScores"] == {"document_qa.a": {"grounded": 1.0}}
    assert merged["familyPromotions"]["attachment_delivery"]["source"] == {"gitCommit": "abc"}
    assert existing["cases"]["attachment_delivery.gone"]  # the input is not mutated


def test_a_partial_merge_replaces_only_the_promoted_cases_of_the_family():
    """``baseline --family X --match Y``: the family's unmatched cases keep their entries."""
    existing = _baseline(["document_qa", "personal_assistant"], {
        "document_qa.a": {"family": "document_qa", "passed": True},
        "personal_assistant.loop_closed_reply": {"family": "personal_assistant", "passed": False},
        "personal_assistant.loop_task_closed": {"family": "personal_assistant", "passed": False},
        "personal_assistant.checkin_quiet": {"family": "personal_assistant", "passed": True},
    }, judgeScores={"personal_assistant.loop_closed_reply": {"grounded": 0.0},
                    "personal_assistant.checkin_quiet": {"grounded": 1.0}},
        familyPromotions={"personal_assistant": {"promotedAt": "earlier", "source": {"gitCommit": "old"}}})
    promoted = {**_baseline(["personal_assistant"], {
        "personal_assistant.loop_closed_reply": {"family": "personal_assistant", "passed": True},
        "personal_assistant.loop_task_closed": {"family": "personal_assistant", "passed": True},
    }), "promotedAt": "now"}
    merged = merge_family_baseline(existing, promoted, partial=True)
    assert sorted(merged["cases"]) == ["document_qa.a", "personal_assistant.checkin_quiet",
                                       "personal_assistant.loop_closed_reply", "personal_assistant.loop_task_closed"]
    assert merged["cases"]["personal_assistant.loop_closed_reply"]["passed"]
    assert merged["cases"]["personal_assistant.loop_task_closed"]["passed"]
    assert merged["cases"]["personal_assistant.checkin_quiet"] == {"family": "personal_assistant", "passed": True}
    # A replaced case's old judge score goes with it; the kept case keeps its own.
    assert merged["judgeScores"] == {"personal_assistant.checkin_quiet": {"grounded": 1.0}}
    # The family's record still describes the cases left alone; the replaced ones carry their own.
    assert merged["familyPromotions"]["personal_assistant"]["promotedAt"] == "earlier"
    assert sorted(merged["casePromotions"]) == ["personal_assistant.loop_closed_reply",
                                                "personal_assistant.loop_task_closed"]
    assert merged["casePromotions"]["personal_assistant.loop_task_closed"]["promotedAt"] == "now"

    # A later whole-family promotion replaces the family and clears its case records.
    whole = merge_family_baseline(merged, {**_baseline(["personal_assistant"], {
        "personal_assistant.checkin_quiet": {"family": "personal_assistant", "passed": True}}), "promotedAt": "later"})
    assert sorted(whole["cases"]) == ["document_qa.a", "personal_assistant.checkin_quiet"]
    assert "casePromotions" not in whole and "judgeScores" not in whole
    assert whole["familyPromotions"]["personal_assistant"]["promotedAt"] == "later"


def test_merging_refuses_another_model_or_k():
    with pytest.raises(ReportError, match="the baseline is for"):
        merge_family_baseline(_baseline([], {}), {**_baseline([], {}), "modelId": "other"})
    with pytest.raises(ReportError, match="k=3"):
        merge_family_baseline(_baseline([], {}), {**_baseline([], {}), "k": 1})


def test_the_readout_counts_input_tokens_and_the_last_turns_read_modes():
    from apis.shared.evals.delivery_readout import delivery_readout, format_delivery_readout, read_mode

    assert [read_mode(x) for x in ({"query": "permit"}, {"upload_id": "u", "pattern": "WO-"}, {"upload_id": "u", "page_range": "3"},
                                   {"upload_id": "u"}, {})] == ["query", "pattern", "page_range", "read", "list"]
    rows = [
        {"case_id": "attachment_delivery.overflow_4_documents_search", "session_id": "s1", "passed": True,
         "arm": "search", "turns": [{}, {"tool_trace": [{"name": "document_read", "input": {"query": "x"}}]}]},
        {"case_id": "attachment_delivery.overflow_4_documents_search", "session_id": "s2", "passed": True,
         "arm": "search", "turns": [{"tool_trace": [{"name": "document_read", "input": {"query": "x"},
                                                     }, {"name": "document_read", "input": {"upload_id": "u", "pattern": "y"}}]}]},
    ]
    calls = {
        "s1": [{"tokenUsage": {"inputTokens": 100, "cacheReadInputTokens": 1_000, "cacheWriteInputTokens": 50}}],
        "s2": [{"tokenUsage": {"inputTokens": 300, "cacheReadInputTokens": 2_000}}],
    }
    [readout] = delivery_readout(rows, calls)
    assert readout.input_tokens == 1_725  # median of 1,150 and 2,300
    assert readout.last_turn_reads == {"query": 2, "pattern": 1} and readout.last_turn_read_calls == 1
    table = format_delivery_readout([readout])
    assert "1,725" in table and "pattern 1, query 2" in table
