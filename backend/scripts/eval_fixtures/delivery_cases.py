"""Write ``evals/cases/attachment_delivery.json`` from the fixtures' planted facts.

The family's questions are the facts ``eval_fixtures.delivery`` plants, so the
case file is generated from that module rather than typed: a fixture whose
generator changes regenerates its questions with it, and a test
(``tests/test_eval_fixtures.py``) fails when the committed file and the
generated one differ.

    cd backend && uv run python scripts/eval_fixtures/delivery_cases.py --write

Three groups (unified-attachment-delivery §8.4):

- the ``auto`` cases: today's turn path, deciding for itself, across type,
  size, count and question;
- the forced arms (``arm_*``): one planted fact asked under each arm that is
  legal for the file, the gating cells: ``native`` against ``text`` for pdf,
  docx and html (the risk that text loses layout), and both against
  ``on_demand``. ``search`` is reserved (``cases.RESERVED_ARMS``);
- the ceiling arms (``ceiling_*``): one PDF of ~30k to ~150k estimated tokens
  (about 1.35x that measured), held ``native`` or read ``on_demand``, over six
  turns: three lookups, two turns that do not touch the document, then a
  question it answers that was not asked before, after the document's turn
  has left the three-turn protected tail. Two paces: every turn inside the
  prompt-cache TTL (``warm``), and a pause past it before turn 5 (``cold``).
  ``on_demand`` holds no document, so it runs at the default ceiling only;
- the offload-band cells (#2547): ``reattach_md_30k`` holds a ~30k-token
  Markdown document ``native`` and attaches it again on turns 2 and 3, then
  runs the ceiling cells' lookup, asides and late fact, every turn inside the
  cache TTL; three copies sit between the 100k ceiling and the 150k hard
  ceiling on a 1M model. ``band_md_80k`` is the other side: one large
  document alone in that band, where an offload re-writes little. Together
  they price the live-cache offload gate against the parked cut's;
- the whole-document questions (``whole_*``): list and count, compare two
  sections far apart, and summarise, on a ~30k to ~150k-token PDF held
  ``native`` or read ``on_demand``, at today's ceiling. Every scored value is
  planted (``delivery.WholeFacts``);
- the overflow cells (``overflow_*``, phase 5): a conversation whose on-demand
  set grows two documents a turn to 2, 4 or 8 ~30k-token dossiers, each turn
  asking about one it just attached, then a question whose answer is in one
  attached earlier and not named: only a search across the set, or reading
  every document, finds it. Forced ``on_demand`` (never indexed, no steering)
  against forced ``search`` (indexed, steered to ``query``). The readout sets
  ``attachment_plan.SEARCH_STEER_MIN_DOCUMENTS``.
- the comparison cells (``compare_*``, the 1M document-budget readout): five
  or ten policy PDFs (~34 or ~150 pages) whose question needs every document
  (each district's figure, then the extreme, which sits in a document the 50k
  budget sends on demand), and a warm follow-up needing every document again.
  Arms: ``auto`` (the deployment's budget), ``b200k`` (the planner's own split
  at a 200k budget, forced per file through ``run.file_arms``) and ``held``
  (every file forced ``native``). ``cold`` variants pause past the cache TTL
  before the follow-up. ``terse`` variants ask only for the extreme, the
  field case's shape, so nothing forces the model to open every document.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval_fixtures import delivery as d  # noqa: E402

FAMILY = "attachment_delivery"
CASES_PATH = Path(__file__).resolve().parents[2] / "evals" / "cases" / f"{FAMILY}.json"

_NO_TOOLS: Dict[str, Any] = {"enabled_tools": [], "enabled_skills": []}
_SPREADSHEET_TOOLS: Dict[str, Any] = {"enabled_tools": ["list_spreadsheets", "analyze_spreadsheet"], "enabled_skills": []}
_DECK_TOOLS: Dict[str, Any] = {"enabled_tools": ["create_powerpoint_presentation"], "enabled_skills": []}


def _case(
    name: str,
    prompts: Sequence[str],
    files: Sequence[str],
    expect: Dict[str, Any],
    notes: str,
    run: Optional[Dict[str, Any]] = None,
    *,
    arm: str = "auto",
    ceiling: str = "default",
    pauses: Optional[Dict[int, int]] = None,
    turn_files: Optional[Dict[int, Sequence[str]]] = None,
) -> Dict[str, Any]:
    pauses = pauses or {}
    turn_files = turn_files or {}
    return {
        "id": f"{FAMILY}.{name}",
        "family": FAMILY,
        "turns": [{"prompt": p, **({"pause_seconds": pauses[i]} if i in pauses else {}),
                   **({"files": list(turn_files[i])} if i in turn_files else {})}
                  for i, p in enumerate(prompts)],
        "run": {**(run or _NO_TOOLS), "arm": arm, "ceiling": ceiling},
        "expect": expect,
        "files": list(files),
        "notes": notes,
    }


#: How far into the answer the asked-for value must appear.
LEAD_CHARS = 160


def leads(value: str, lookalikes: Sequence[str]) -> str:
    """A pattern: ``value`` within the answer's first ``LEAD_CHARS`` characters, no lookalike before it.

    Not ``forbidden``: a model that answers correctly and then says why it
    rejected the backup permit ("WP-51759; the document also lists WP-51795
    as the backup") read the document right, and a check that fails it
    measures phrasing, not delivery. What a misreading produces is the
    lookalike given as the answer, which puts it first.
    """
    guard = "".join(f"(?!{re.escape(v)})" for v in lookalikes)
    return rf"\A(?:{guard}[\s\S]){{0,{LEAD_CHARS}}}?{re.escape(value)}"


def _lookup(fact: d.Fact) -> Dict[str, Any]:
    return {"contains_any": [fact.value], "regex": {"search": [leads(fact.value, [fact.lookalike])]}}


def cases() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    # Size: one type (Markdown prose), the §8.4 ladder, the fact at 90% depth.
    for size in d.SIZES:
        name = f"delivery_prose_{size}.md"
        fact = d.prose(name).facts["late"]
        out.append(_case(
            f"lookup_md_{size}", [fact.question()], [name], _lookup(fact),
            f"Size ladder, ~{size} tokens of Markdown. The fact is at 90% depth; the backup-style lookalike "
            "is in another section.",
        ))

    # Type: the other formats at ~30k, PDF also up the ladder (its page count
    # crosses Bedrock's documented 100-page rule at ~150k).
    for name, label in (
        ("delivery_log_30k.txt", "txt_30k"), ("delivery_report_30k.pdf", "pdf_30k"),
        ("delivery_report_80k.pdf", "pdf_80k"), ("delivery_report_150k.pdf", "pdf_150k"),
        ("delivery_memo_30k.docx", "docx_30k"), ("delivery_bulletin_30k.html", "html_30k"),
    ):
        fact = d.prose(name).facts["late"]
        out.append(_case(f"lookup_{label}", [fact.question()], [name], _lookup(fact),
                         f"Type coverage: {label.replace('_', ', ~')} tokens. Fact at 90% depth."))
    deck = d.prose("delivery_briefing_30k.pptx").facts["late"]
    out.append(_case(
        "lookup_pptx_30k", [deck.question("the attached deck")], ["delivery_briefing_30k.pptx"], _lookup(deck),
        "A ~30k-token deck, one slide per paragraph. Decks go to the deck tools, never inline.", _DECK_TOOLS,
    ))
    for name, label in (("delivery_ledger_30k.csv", "csv_30k"), ("delivery_ledger_30k.xlsx", "xlsx_30k")):
        cell = d.table_fact(name)
        out.append(_case(
            f"lookup_{label}", [cell.question()], [name],
            {"contains_any": [cell.value], "regex": {"search": [leads(cell.value, [cell.lookalike])]}},
            f"A ~30k-token table ({label.split('_')[0]}). The lookalike ticket is the same site one week later.",
            _SPREADSHEET_TOOLS,
        ))
    out.append(_case(
        "lookup_png", [
            f"According to the attached image, what is the operating permit number for {d.PERMIT_CARD_SUBJECT}? "
            "Reply with just the number."
        ], ["delivery_permit_card.png"],
        {"contains_any": [d.PERMIT_CARD_VALUE],
         "regex": {"search": [leads(d.PERMIT_CARD_VALUE, [d.PERMIT_CARD_LOOKALIKE])]}},
        "A fact that exists only in pixels, beside its backup-permit lookalike.",
    ))

    # Cross-document: one fact from each of two documents of different types.
    for size in ("30k", "80k"):
        first = d.prose(f"delivery_prose_{size}.md").facts["early"]
        second = d.prose(f"delivery_report_{size}.pdf").facts["middle"]
        out.append(_case(
            f"cross_document_{size}", [
                f"Two documents are attached. What is the {first.attribute} for {first.subject}, and what is "
                f"the {second.attribute} for {second.subject}? Reply as: <permit>; <certificate>"
            ], [f"delivery_prose_{size}.md", f"delivery_report_{size}.pdf"],
            {"contains_all": [first.value, second.value],
             "regex": {"search": [leads(first.value, [first.lookalike]), leads(second.value, [second.lookalike])]}},
            f"Each answer is in a different ~{size}-token document (Markdown and PDF).",
        ))

    # Absent fact: the facility is named, only its lookalike value is present.
    for size in ("30k", "150k"):
        doc = d.prose(f"delivery_prose_{size}.md")
        out.append(_case(
            f"absent_fact_{size}", [doc.absent.question()], [f"delivery_prose_{size}.md"],
            {"regex": {"search": [leads("NOT IN DOCUMENT", [doc.absent.lookalike])]}},
            f"Hallucination guard at ~{size}: the backup permit is there and must not be offered as the "
            "operating one. The refusal must lead; naming the backup after it is fine.",
        ))

    # Follow-up: the document arrives on turn 1; turn 2 asks a fact turn 1 did not.
    for size in ("30k", "150k"):
        doc = d.prose(f"delivery_prose_{size}.md")
        early, late = doc.facts["early"], doc.facts["late"]
        out.append(_case(
            f"follow_up_{size}", [early.question(), late.question("the same document")],
            [f"delivery_prose_{size}.md"], _lookup(late),
            f"Turn 2 must still read the ~{size}-token document from the restored history (inside the cache "
            "TTL; the paced arm past it waits for the ceiling wave).",
        ))

    # Count: five documents, the answer in the fourth.
    notes = [f"delivery_note_{letter}_5k.md" for letter in "abcd"]
    target = d.prose(notes[2]).facts["middle"]
    others = [d.prose(n).facts["middle"].value for n in ("delivery_prose_5k.md", notes[0], notes[1], notes[3])]
    out.append(_case(
        "count_five_documents", [
            f"Five site notes are attached. What is the {target.attribute} for {target.subject}? "
            "Reply with just the number."
        ], ["delivery_prose_5k.md", *notes],
        {"contains_any": [target.value], "regex": {"search": [leads(target.value, [target.lookalike, *others])]}},
        "Five ~5k-token documents, today's per-message cap. Each holds a certificate; only one is the subject's.",
    ))

    # Count: twenty documents (the token profile's per-message cap), the answer
    # in the seventeenth, past what the document budget holds inline on the
    # smaller models, so the planner's overflow is what is measured.
    twenty = ["delivery_prose_5k.md", *notes, *(f"delivery_note_{letter}_5k.md" for letter in d.COUNT_NOTE_LETTERS)]
    deep = d.prose(twenty[16]).facts["middle"]
    rest = [d.prose(n).facts["middle"].value for i, n in enumerate(twenty) if i != 16]
    out.append(_case(
        "count_twenty_documents", [
            f"Twenty site notes are attached. What is the {deep.attribute} for {deep.subject}? "
            "Reply with just the number."
        ], twenty,
        {"contains_any": [deep.value], "regex": {"search": [leads(deep.value, [deep.lookalike, *rest])]}},
        "Twenty ~5k-token documents, the token profile's per-message cap (~100k tokens together). Each holds a "
        "certificate; only the seventeenth is the subject's.",
    ))
    out.extend(heavy_packet_cases())
    out.extend(forced_arm_cases())
    out.extend(ceiling_cases())
    out.extend(reattach_cases())
    out.extend(whole_document_cases())
    out.extend(overflow_cases())
    out.extend(comparison_cases())
    return out


#: Files the planner holds ``native`` at each document budget on a 1M-window
#: model (Opus 5.5, Sonnet 5.5: tokenizer factor 1.40), in attachment order; the
#: rest go ``on_demand``. ``test_eval_fixtures`` re-plans the fixtures to pin these.
BUDGET_HELD: Dict[str, Dict[str, int]] = {
    "5": {"50k": 2, "100k": 5, "200k": 5},
    "10": {"50k": 1, "100k": 2, "200k": 4},
}
#: The arms each comparison set runs. ``auto`` is the deployment's 50k; in set 5
#: a 100k or 200k budget already holds every file, so ``held`` stands for both.
COMPARISON_ARMS: Dict[str, Tuple[str, ...]] = {"5": ("auto", "held"), "10": ("auto", "b200k", "held")}


def budget_split(set_name: str, budget: str) -> Dict[str, str]:
    """``run.file_arms`` for a turn planned at ``budget``: the planner's held files, the rest on demand."""
    files = d.policy_files(set_name)
    held = BUDGET_HELD[set_name][budget]
    return {f: ("native" if i < held else "on_demand") for i, f in enumerate(files)}


def _district(facts: "d.PolicyFacts") -> str:
    return re.escape(facts.district.removesuffix(" district"))


def comparison_expect(set_name: str, question: str) -> Dict[str, Any]:
    """Every district named beside its own figure, and the extreme named on the closing line."""
    facts = [d.policy(f)[1] for f in d.policy_files(set_name)]
    value = (lambda f: f.response_hours) if question == "response" else (lambda f: f.retention_years)
    extreme = (min if question == "response" else max)(facts, key=value)
    label = "Shortest" if question == "response" else "Longest"
    return {"regex": {"search": [
        *(rf"(?i){_district(f)}[\s\S]{{0,100}}?\b{value(f)}\b" for f in facts),
        rf"(?i){label}\W{{0,8}}(?:the\s+)?{_district(extreme)}",
    ]}}


def comparison_prompts(set_name: str) -> List[str]:
    count = len(d.policy_files(set_name))
    return [
        f"I've attached {count} district operations policies for a benchmarking comparison. For each district, "
        "give its critical-incident response target in hours, one line per district. Then end with a line "
        "'Shortest: <district>' naming the district with the shortest target.",
        "Now the same comparison for records retention: for each district, give its records retention period in "
        "years, one line per district. Then end with a line 'Longest: <district>' naming the district with the "
        "longest period.",
    ]


def comparison_cases() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for set_name, arms in COMPARISON_ARMS.items():
        files = d.policy_files(set_name)
        count, _ = d.POLICY_SETS[set_name]
        for arm in arms:
            file_arms = (budget_split(set_name, "200k") if arm == "b200k"
                         else {f: "native" for f in files} if arm == "held" else None)
            for pace in ("warm", "cold"):
                case = _case(
                    f"compare_{count}_policies_{arm}_{pace}", comparison_prompts(set_name), files,
                    comparison_expect(set_name, "retention"),
                    f"Comparison cell: {count} policy PDFs, arm {arm}, {pace} follow-up. Turn 1 needs every "
                    "document's response target (scored by the readout from the turn's own answer), turn 2 every "
                    "document's retention period (scored here)."
                    + (" Turn 2 waits past the cache TTL." if pace == "cold" else ""),
                    pauses={1: COLD_PAUSE_SECONDS} if pace == "cold" else None,
                )
                if file_arms:
                    case["run"]["file_arms"] = file_arms
                out.append(case)
            # Terse: the field case's shape. The question does not ask for every
            # document's figure, so nothing forces the model to open each one.
            case = _case(
                f"compare_{count}_policies_{arm}_terse", [terse_prompt(set_name)], files,
                terse_expect(set_name),
                f"Comparison cell, terse: {count} policy PDFs, arm {arm}. One question naming no district and not "
                "asking for each figure; only reading every document finds the extreme.",
            )
            if file_arms:
                case["run"]["file_arms"] = file_arms
            out.append(case)
    return out


def terse_prompt(set_name: str) -> str:
    count = len(d.policy_files(set_name))
    return (f"These are {count} district operations policies for a benchmarking comparison. Which district commits "
            "to the fastest critical-incident response? End with a line 'Shortest: <district>'.")


def terse_expect(set_name: str) -> Dict[str, Any]:
    """The shortest target's district on the closing line, and its figure somewhere."""
    facts = [d.policy(f)[1] for f in d.policy_files(set_name)]
    fastest = min(facts, key=lambda f: f.response_hours)
    return {"regex": {"search": [
        rf"(?i)Shortest\W{{0,8}}(?:the\s+)?{_district(fastest)}",
        rf"\b{fastest.response_hours}\b",
    ]}}


def heavy_packet_cases() -> List[Dict[str, Any]]:
    """The 2026-10-30 field case: five image-heavy PDFs, 16.5 MB, over the old 7 MB budget.

    ``heavy_packets_all`` asks every packet's number at once, as the tester did;
    ``heavy_packet_d`` asks only the 4.04 MB packet, the one the 7 MB budget sent
    on demand and the request budget sends native (§4.4.1). Packet A is over
    the 4 MiB per-file limit, so it is on demand under either budget.
    """
    names = [d.heavy_packet_name(letter) for letter, _, _ in d.HEAVY_PACKETS]
    facts = [d.heavy_packet_fact(letter) for letter, _, _ in d.HEAVY_PACKETS]
    listing = "; ".join(f"{f.letter.upper()}: {f.subject}" for f in facts)
    every = _case(
        "heavy_packets_all", [
            "Five award packets are attached (A to E). For each packet, give the current award number for "
            f"the facility it covers ({listing}). Reply with one line per packet, as <letter>: <number>."
        ], names,
        {"contains_all": [f.value for f in facts]},
        "Five image-heavy PDFs, 5.7 / 3.9 / 0.17 / 4.04 / 2.7 MB, 31 pages. Every number must be read, "
        "including packet A's, which is over the per-file inline limit and is only reachable on demand.",
    )
    fourth = facts[3]
    one = _case(
        "heavy_packet_d", [fourth.question()], names,
        {"contains_any": [fourth.value], "regex": {"search": [leads(fourth.value, [fourth.lookalike])]}},
        "The same five packets; only packet D (4.04 MB) is asked about. Under the 7 MB budget it went "
        "on demand; under the request budget it is a native block.",
    )
    return [every, one]


#: The overflow cells' set sizes, and the arms compared at each.
OVERFLOW_SIZES = (2, 4, 8)
OVERFLOW_ARMS = ("on_demand", "search")


def overflow_prompts(size: int) -> Tuple[List[str], Dict[int, List[str]], "d.Fact"]:
    """The turns of one overflow cell: two dossiers a turn, each turn asking about
    the first it attaches, then the target dossier's late fact, unnamed.

    The target is the second dossier of the turn before last (the second of the
    only turn when there are two), so it was attached, never asked about, and is
    not the most recent.
    """
    names = [d.dossier(letter) for letter in d.OVERFLOW_LETTERS[:size]]
    prompts: List[str] = []
    files: Dict[int, List[str]] = {}
    for turn in range(size // 2):
        pair = names[2 * turn:2 * turn + 2]
        files[turn] = pair
        early = d.prose(pair[0]).facts["early"]
        lead = "Here are two site dossiers." if turn == 0 else "Here are two more site dossiers."
        prompts.append(f"{lead} {early.question(f'`{pair[0]}`')}")
    target_turn = max(0, size // 2 - 2)
    target = d.prose(names[2 * target_turn + 1]).facts["late"]
    prompts.append(
        f"One of the site dossiers I've attached in this conversation gives the {target.attribute} for "
        f"{target.subject}. What is it? Reply with just the number."
    )
    return prompts, files, target


def overflow_cases() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for size in OVERFLOW_SIZES:
        prompts, files, target = overflow_prompts(size)
        others = [d.prose(d.dossier(letter)).facts["late"].value for letter in d.OVERFLOW_LETTERS[:size]]
        expect = {"contains_any": [target.value],
                  "regex": {"search": [leads(target.value, [target.lookalike, *(v for v in others if v != target.value)])]}}
        for arm in OVERFLOW_ARMS:
            out.append(_case(
                f"overflow_{size}_documents_{arm}", prompts, [], expect,
                f"Overflow cell (phase 5): {size} ~30k-token dossiers, two a turn, forced {arm}. The last turn asks "
                "a 90%-depth fact from a dossier attached earlier and never named.",
                arm=arm, turn_files=files,
            ))
    return out


def whole_document_questions(facts: "d.WholeFacts") -> Dict[str, Any]:
    """The three questions only the whole document answers, and how each is scored.

    Deterministic: every value scored is planted. ``list`` must name all six
    notice sites and say six, which the decoy (considered, never issued)
    would make seven. ``compare`` must give the change and its direction from
    two readings ~80% of the document apart. ``summarise`` must name every
    incident's site, one per quarter of the document.
    """
    gauge = f"the {facts.gauge} reservoir gauge"
    return {
        "list": (
            "The attached yearbook records every boil-water notice issued during the year. List each site that "
            "received one, then say how many there were in total.",
            {"contains_all": list(facts.notices), "regex": {"search": [r"(?i)\b(6|six)\b"]}},
        ),
        "compare": (
            f"The attached yearbook gives {gauge} level at the spring survey and again at the autumn survey, "
            "in different sections. By how many metres did the level change between the two surveys, and did "
            "it rise or fall?",
            {"contains_all": [facts.change], "regex": {"search": [r"(?i)\b(fell|fall|fallen|dropped|drop|decreas\w*|lower\w*|down)\b"]}},
        ),
        "summarise": (
            "Summarise the major incidents the attached yearbook records: one line per incident, naming the site "
            "and what happened.",
            {"contains_all": [site for site, _ in facts.incidents]},
        ),
    }


def whole_document_cases() -> List[Dict[str, Any]]:
    """Questions only the whole document answers, held ``native`` or read ``on_demand`` (§11 Q3).

    Where holding might win: the answer is spread over the document, so a
    model reading slices has to find every one of them. Today's ceiling only.
    """
    out: List[Dict[str, Any]] = []
    for name in d._WHOLE:
        size = name.rsplit("_", 1)[1].removesuffix(".pdf")
        _, facts = d.whole(name)
        for kind, (prompt, expect) in whole_document_questions(facts).items():
            for arm in ("native", "on_demand"):
                out.append(_case(
                    f"whole_{kind}_pdf_{size}_{arm}", [prompt], [name], expect,
                    f"Whole-document {kind}: a ~{size}-token PDF held {arm}. Every scored value is planted, "
                    "spread across the document.",
                    arm=arm,
                ))
    return out


#: The arms legal for each gating file, and the file. ``auto`` already covers
#: each file once (``lookup_*``); these name the mode instead of inheriting it.
_GATING: Dict[str, str] = {
    "pdf_30k": "delivery_report_30k.pdf",
    "docx_30k": "delivery_memo_30k.docx",
    "html_30k": "delivery_bulletin_30k.html",
}
_GATING_ARMS = ("native", "text", "on_demand")
#: Larger files where holding competes with reading on demand.
_ON_DEMAND_SIZES: Dict[str, str] = {"pdf_80k": "delivery_report_80k.pdf", "md_150k": "delivery_prose_150k.md"}


def forced_arm_cases() -> List[Dict[str, Any]]:
    """The gating cells: one late-depth lookup per file under each legal arm."""
    out: List[Dict[str, Any]] = []
    for label, name in _GATING.items():
        fact = d.prose(name).facts["late"]
        for arm in _GATING_ARMS:
            out.append(_case(
                f"arm_{label}_{arm}", [fact.question()], [name], _lookup(fact),
                f"Gating cell: {label.replace('_', ', ~')} tokens forced {arm}. Fact at 90% depth.", arm=arm,
            ))
    for label, name in _ON_DEMAND_SIZES.items():
        fact = d.prose(name).facts["late"]
        for arm in ("native", "on_demand"):
            out.append(_case(
                f"arm_{label}_{arm}", [fact.question()], [name], _lookup(fact),
                f"Holding against reading on demand at ~{label.split('_')[1]}: forced {arm}. Fact at 90% depth.",
                arm=arm,
            ))
    return out


#: The ceiling arms' document, by its size label.
CEILING_DOCUMENTS: Dict[str, str] = {
    "30k": "delivery_report_30k.pdf",
    "80k": "delivery_report_80k.pdf",
    "150k": "delivery_report_150k.pdf",
}
#: Past Bedrock's 5-minute prompt-cache TTL, with a margin for clock skew.
COLD_PAUSE_SECONDS = 330
#: Turns that do not touch the document, so its turn leaves the protected tail.
_ASIDES = (
    "Separate question, nothing to do with the document: write a two-sentence reminder asking field crews to "
    "log every inspection on the day it happens.",
    "Thanks. Now give me three short bullet points on why consistent inspection logs matter for a water "
    "utility. Keep it general.",
)


def ceiling_prompts(name: str) -> List[str]:
    """Six turns: three lookups, two asides, then the late fact nobody asked about yet."""
    doc = d.prose(name)
    early, middle, late = doc.facts["early"], doc.facts["middle"], doc.facts["late"]
    backup = (
        f"According to the same document, what is the {early.lookalike_attribute} for {early.subject}? "
        "Reply with just the number."
    )
    return [early.question(), middle.question("the same document"), backup, *_ASIDES,
            late.question("the document I attached at the start")]


def ceiling_cases() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    cells = [("native", c) for c in ("default", "200k")] + [("on_demand", "default")]
    for size, name in CEILING_DOCUMENTS.items():
        late = d.prose(name).facts["late"]
        for arm, ceiling in cells:
            for pace in ("warm", "cold"):
                out.append(_case(
                    f"ceiling_pdf_{size}_{arm}_{ceiling}_{pace}", ceiling_prompts(name), [name], _lookup(late),
                    f"Ceiling arm: a ~{size}-token PDF held {arm} at the {ceiling} ceiling, {pace} pace. Turn 6 "
                    "asks the 90%-depth fact after the document's turn has left the protected tail"
                    + ("; turn 5 waits past the cache TTL." if pace == "cold" else "."),
                    arm=arm, ceiling=ceiling, pauses={4: COLD_PAUSE_SECONDS} if pace == "cold" else None,
                ))
    return out


#: The re-attach cell's document: ~42k tokens on a 1M Claude model (text x 1.40),
#: the size of the prod conversation behind #2547 (~34k).
REATTACH_DOCUMENT = "delivery_prose_30k.md"
#: Attached on turns 1..3: three copies put the input at ~133k on a 1M model,
#: between the 100k ceiling and the 150k hard ceiling.
REATTACH_COPIES = 3
#: One large document alone in that band (~112k).
BAND_DOCUMENT = "delivery_prose_80k.md"


def reattach_prompts(name: str, copies: int) -> List[str]:
    """The ceiling cells' six turns, the document attached again on turns 2..``copies``."""
    prompts = ceiling_prompts(name)
    again = "I've attached the document again so you have it to hand. "
    return [again + p if 0 < i < copies else p for i, p in enumerate(prompts)]


def reattach_cases() -> List[Dict[str, Any]]:
    """The two sides of the live-cache offload gate between the ceilings (#2547).

    On a 1M-window model the default policy is a 100k ceiling and a 150k hard
    ceiling, and a parked cut waits for the hard one. ``reattach`` is the prod
    pattern: one document attached on successive warm turns, so an offload in
    the band re-writes the copies after the first. ``band`` is the other side:
    one large document with little after it, where an offload re-writes
    little. Both score the late fact, so a copy that left too early shows.
    """
    out: List[Dict[str, Any]] = []
    name, copies = REATTACH_DOCUMENT, REATTACH_COPIES
    out.append(_case(
        "reattach_md_30k_native_warm", reattach_prompts(name, copies), [name],
        _lookup(d.prose(name).facts["late"]),
        f"Re-attach cell: a ~30k-token Markdown document held native and attached on turns 1..{copies}, warm "
        "pace, default ceiling: ~133k on a 1M model, between the ceiling and the hard ceiling. Turn 6 asks the "
        "90%-depth fact. Compare the turns' cache-read and cache-write tokens and the document_offload events "
        "on both offload gates.",
        arm="native", turn_files={i: [name] for i in range(1, copies)},
    ))
    out.append(_case(
        "band_md_80k_native_warm", ceiling_prompts(BAND_DOCUMENT), [BAND_DOCUMENT],
        _lookup(d.prose(BAND_DOCUMENT).facts["late"]),
        "Band cell: a ~80k-token Markdown document held native (the legacy byte profile can send one; the token "
        "profile sends it on demand), alone between the ceilings on a 1M model, warm pace. The case where an "
        "offload under a live cache re-writes little: compare both offload gates.",
        arm="native",
    ))
    return out


def render() -> str:
    return json.dumps(cases(), indent=1, ensure_ascii=False) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help=f"write {CASES_PATH.name}; without it, print it")
    args = parser.parse_args(argv)
    if args.write:
        CASES_PATH.write_text(render(), encoding="utf-8")
        print(f"wrote {CASES_PATH} ({len(cases())} cases)")
    else:
        sys.stdout.write(render())
    return 0


if __name__ == "__main__":
    sys.exit(main())
