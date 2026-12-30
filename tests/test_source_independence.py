from __future__ import annotations

import json
from itertools import permutations

import pytest

from research_workflow.answer_benchmark import evaluate_answer_case
from research_workflow.audit import _check_high_risk_policy
from research_workflow.citation_guard import citation_risks
from research_workflow.factcheck import verify_claims
from research_workflow.models import Claim, Evidence, Verdict
from research_workflow.pipeline import run_research_pipeline
from research_workflow.quality import quality_for_report
from research_workflow.source_independence import assess_source_independence


CLAIM = "The observatory recorded 218 transits in 2025."
ORIGINAL = CLAIM + " An unlabelled spool found under the brass dial was included after the night shift."
SEPARATE = CLAIM + " The lighthouse crew made a pencil tally of every eastbound crossing from shore."


def item(sid, text, **extra):
    return {"id": "e-" + sid, "source_id": sid, "quote_or_paraphrase": text,
            "support_direction": "supported", **extra}


def pair(other=SEPARATE, left=None, right=None):
    return assess_source_independence(
        [item("a", ORIGINAL), item("b", other)], {"a": left or {}, "b": right or {}}, claim=CLAIM,
    )


@pytest.mark.parametrize(("left", "right"), [
    ({"url": "http://NEWS.example:80/Issue/?a=1&b=2"}, {"url": "https://news.example/Issue?b=2&utm_campaign=x&a=1#p"}),
    ({"canonical_url": "https://a.example/7"}, {"provider_metadata": {"original_url": "https://a.example/7"}}),
    ({"artifact_id": "paper-308"}, {"artifact_id": "paper-308"}),
    ({"artifact_sha256": "1f" * 32}, {"content_hash": "sha256:" + "1f" * 32}),
    ({"doi": "10.1010/XY"}, {"doi": "10.1010/xy"}),
    ({"provider_metadata": {"press_release_id": "doc7"}}, {"press_release_id": "doc7"}),
    ({"dataset_id": "harbour/2025"}, {"dataset_id": "harbour/2025"}),
    ({}, {"parent_source_id": "a"}),
    ({"upstream_source_id": "desk"}, {"original_source_id": "desk"}),
])
def test_lineage_overrides_new_ids_and_dissimilar_wording(left, right):
    result = pair(left=left, right=right)
    assert result["source_count"] == 2 and result["support_count"] == 1
    assert result["families"][0]["reasons"]
    assert result["families"][0]["evidence_ids"] == ["e-a", "e-b"]
    assert "observatory" not in json.dumps(result) and "https://" not in json.dumps(result)


@pytest.mark.parametrize("suffix", [
    " An unlabelled spool found under the brass dial was included after the night shift.",
    " An unlabelled spool found under the brass dial.",
    " AN UNLABELLED spool found under the brass dial was included after the NIGHT-SHIFT!",
    " The newsroom noted an unlabelled spool found under the brass dial was included after the night shift.",
    "An unlabelled spool found under the brass dial was included following the night shift.",
])
def test_copy_excerpt_and_light_edit(suffix):
    assert pair(CLAIM + suffix)["family_count"] == 1


def test_shared_claim_topic_publisher_or_title_does_not_establish_reuse():
    shared = {"publisher": "Institute", "title": "Annual freight review", "artifact_id": "unknown"}
    result = pair(left=dict(shared, url="https://a.example/page?id=1"),
                  right=dict(shared, url="https://a.example/page?id=2"))
    assert result["family_count"] == result["support_count"] == 2
    assert all(not family["reasons"] for family in result["families"])
    assert pair(left={"url": "https://a.example/Post"}, right={"url": "https://a.example/post"})["support_count"] == 2


def test_counter_is_a_separate_dimension_even_when_one_document_takes_both_sides():
    a = item("a", ORIGINAL)
    b = item("b", "The dock gates recorded only 119 departures.", support_direction="contradicted")
    apart = assess_source_independence([a, b])
    assert (apart["family_count"], apart["support_count"], apart["independent_counter_count"]) == (2, 1, 1)
    linked = assess_source_independence([a, dict(b, parent_source_id="a")])
    assert linked["family_count"] == linked["support_count"] == linked["counter_count"] == 1
    assert linked["independent_counter_count"] == 0
    assert linked["families"][0]["contradicting_source_ids"] == ["b"]


def test_transitive_mixed_provenance_is_invariant_to_input_order():
    evidence = [item("a", ORIGINAL), item("b", SEPARATE, original_source_id="a"),
                item("c", SEPARATE), item("d", "Separate coastguard log from another station.")]
    outcomes = [assess_source_independence(ordering, claim=CLAIM) for ordering in permutations(evidence)]
    assert all(outcome == outcomes[0] for outcome in outcomes)
    assert outcomes[0]["support_count"] == 2
    assert outcomes[0]["families"][0]["source_ids"] == ["a", "b", "c"]


def test_empty_and_nonadmitted_cards_do_not_inflate_the_denominator():
    assert assess_source_independence([])["family_count"] == 0
    evidence = [item("a", ORIGINAL), item("b", "  "), item("c", SEPARATE, status="rejected"),
                item("d", "the context", support_direction="context"), item("e", "no source")]
    result = assess_source_independence(evidence, {key: {} for key in "abcd"})
    assert result["support_count"] == 1
    assert result["excluded_evidence_ids"] == ["e-b", "e-c", "e-d", "e-e"]


def test_news_flood_does_not_displace_an_independent_finding_or_counter():
    rows = [Evidence(**item(s, ORIGINAL)) for s in "abc"]

    def check():
        return verify_claims([Claim(CLAIM, risk_level="high")], rows)[0]

    assert check().verdict == Verdict.PARTIAL
    rows.append(Evidence(**item("d", SEPARATE)))
    found = check()
    assert found.verdict == Verdict.SUPPORTED
    assert "e-d" in found.evidence_ids and len(found.evidence_ids) == 3
    rows.append(Evidence(**item("e", CLAIM.replace("218", "217"), support_direction="contradicted")))
    contested = check()
    assert contested.verdict != Verdict.SUPPORTED and "e-e" in contested.evidence_ids
    assert contested.citation_conflicts
    assert "e-d" in contested.evidence_ids and len(contested.evidence_ids) == 3


@pytest.mark.parametrize("order", ["abcx", "xabc", "axbc", "abxc"])
def test_low_overlap_counter_and_independent_support_survive_three_slot_limit(order):
    text = "十月16日，水文站记录的过闸船只数量为215。"
    mirrored = text + "工作人员把闸机清单放在中控室的复印机旁，盖上了红色印章。"
    cards = {
        "a": item("a", mirrored),
        "b": item("b", mirrored),
        "c": item("c", text + "海事人员在下游独立架设相机，把每艘船的船名逐行记入表格。"),
        "x": item("x", "十月16日，水文站的过闸船只只有199。", support_direction="contradicted"),
    }
    checked, = verify_claims([Claim(text, risk_level="high")], [Evidence(**cards[k]) for k in order])
    assert checked.verdict == Verdict.PARTIAL and len(checked.evidence_ids) == 3
    assert {"e-c", "e-x"} <= set(checked.evidence_ids)
    assert any(row["evidence_id"] == "e-x" for row in checked.citation_conflicts)


def test_short_shared_fact_requires_positive_lineage_signals_to_merge():
    rows = [Evidence(s, CLAIM, id=s) for s in "ab"]
    assert verify_claims([Claim(CLAIM, risk_level="high")], rows)[0].verdict == Verdict.SUPPORTED
    sources = [{"id": s, "origin_id": "single-record"} for s in "ab"]
    blocked = verify_claims([Claim(CLAIM, risk_level="high")], rows, sources=sources)[0]
    assert blocked.verdict == Verdict.PARTIAL and blocked.confidence <= 0.54


def test_chinese_date_binding_preserves_real_disagreements():
    text = "十月16日，水文站记录的过闸船只数量为215。"
    assert not citation_risks(text, text + "夜班已完成签章。")
    for old, new in [("16日", "17日"), ("215", "218"), ("十月", "九月")]:
        assert "quantity_or_unit_changed" in citation_risks(text, text.replace(old, new) + "当天有雾。")
    opposing = Evidence("b", "十月16日，水文站的过闸船只只有199。", id="e2",
                        support_direction=Verdict.CONTRADICTED)
    claim = verify_claims([Claim(text, risk_level="high")], [Evidence("a", text, id="e1"), opposing])[0]
    assert claim.verdict == Verdict.PARTIAL and "e2" in claim.evidence_ids
    assert claim.citation_conflicts[0]["reasons"] == ["contradicting_evidence"]


@pytest.mark.parametrize("shared", [True, False])
def test_offline_manual_pipeline_counts_origins_without_dropping_evidence(tmp_path, shared):
    evidence = [{"text": ORIGINAL, "url": "https://east.example/raw"},
                {"text": SEPARATE, "url": "https://west.example/report"}]
    if shared:
        evidence[1]["original_url"] = evidence[0]["url"]
    result = run_research_pipeline(topic="Transit log", data_dir=tmp_path, mode="daily", no_network=True,
                                   text_to_verify=CLAIM, manual_evidence=evidence)
    report = json.loads(result.report_json)
    claim, = report["claim_table"]
    assert claim["verdict"] == ("partial" if shared else "supported")
    assert len(claim["evidence_ids"]) == len(report["claim_citations"][0]["source_ids"]) == 2
    assert report["claim_citations"][0]["source_diversity"] == (1 if shared else 2)
    assert (CLAIM in report["findings"]) is (not shared)
    assert (tmp_path / "runs.jsonl").is_file()


def test_report_cannot_pad_diversity_with_an_unbound_source_or_stale_quality():
    report = {
        "sources": [{"id": sid, "url": f"https://{sid}.example"} for sid in "abc"],
        "evidence": [item("a", ORIGINAL), item("b", ORIGINAL)],
        "claim_table": [{"id": "c", "verdict": "supported", "risk_level": "high", "text": CLAIM,
                         "evidence_ids": ["e-a", "e-b"]}],
        "claim_citations": [{"claim_id": "c", "source_ids": ["a", "b", "c"], "source_diversity": 3}],
    }
    assert _check_high_risk_policy(report).status == "error"
    row, = quality_for_report(report)["claim_quality"]
    assert row["source_diversity"] == 1 and "high_risk_needs_two_sources" in row["weak_reasons"]
    assert row["evidence_strength"] != "strong"
    case = {"id": "padded", "question": "What happened?", "answer_claims": report["claim_table"],
            "sources": report["sources"], "evidence": [dict(r, claim_id="c", citation="local") for r in report["evidence"]]}
    answer = evaluate_answer_case(case)
    assert answer["readiness"] != "ready" and answer["vocabulary"]["source_diversity"] == 1


@pytest.mark.parametrize(("left", "right", "count"), [
    ("沿南侧栈道安装的27个计数器来自晴谷所，43个异常回波在次日补记到手写登记簿。",
     "晴谷所上周沿南侧栈道布设了27个计数器，隔天一本手写登记簿内又补录了43个异常回波。", 1),
    ("来源：临湾港务局九月客流通报。入港客轮比上月少。",
     "据临湾港务局九月客流通报，多条航线在台风过境时停航了。", 1),
    ("According to the Lumen Survey weekly bulletin, several teams walked to the site.",
     "Source: Lumen Survey weekly bulletin. Submissions were made on foot.", 1),
    ("Wire notice 皖交〔2024〕第133号：通航。", "转述皖交〔2024〕第133号文，码头恢复使用。", 1),
    ("城北科考队对万花林的27棵松树各量了43处针叶样品，按重量复算。",
     "城南科考队根据同样的设计抽取27棵云杉，取43组小枝，用色谱法测定。", 2),
    ("The orange helicopters carried 26 people and 74 boxes from the survey site.",
     "At the same survey site 26 local volunteers sorted 74 new parcels.", 2),
    ("Per the common testing standard all counters must run at 50 Hz continuously for 60 seconds. Indigo compared raw tape spools.",
     "Per the common testing standard all counters must run at 50 Hz continuously for 60 seconds. Bronze filmed a separate run.", 2),
    ("据双桥港务处2026年3月月报，鲜货进场三十箱。", "据双桥港务处2026年4月月报，冷库仍有三十箱鲜货。", 2),
])
def test_textual_attribution_and_distinct_observations(left, right, count):
    result = assess_source_independence([item("a", left), item("b", right)])
    assert result["support_count"] == count


@pytest.mark.parametrize("cycle", [False, True])
def test_uncited_links_connect_origins_but_never_add_votes(cycle):
    sources = {"a": {"original_source_id": "middle"}, "middle": {"original_url": "https://site.example/A"},
               "b": {"url": "https://site.example/A"}, "untouched": {}}
    if cycle:
        sources["b"]["parent_source_id"] = "a"
    result = assess_source_independence([item("a", ORIGINAL), item("b", SEPARATE)], sources)
    assert result["support_count"] == 1 and result["families"][0]["source_ids"] == ["a", "b"]


def test_explicit_attribution_retains_url_path_case():
    original = {"url": "https://desk.example/Jan/U30"}
    assert pair("Reprinted from https://desk.example/Jan/U30?utm_source=a", original)["support_count"] == 1
    assert pair("Reprinted from https://desk.example/jan/u30?utm_source=a", original)["support_count"] == 2


def test_ambiguous_and_unknown_evidence_cannot_supply_support():
    one = item("a", ORIGINAL)
    duplicate_id = dict(item("b", SEPARATE), id=one["id"])
    unknown = item("c", SEPARATE, support_direction="unknown")
    outcome = assess_source_independence([one, duplicate_id, unknown])
    assert outcome["support_count"] == 0 and set(outcome["excluded_evidence_ids"]) == {"e-a", "e-c"}


def test_an_uncited_connecting_excerpt_cannot_allow_a_false_positive():
    a = CLAIM + " Ink stains on the third page led the crew to retrieve a spare copy."
    b = CLAIM + " Pencil marks in the margin were aligned with the northern signal post."
    rows = [Evidence(**item(key, text)) for key, text in [("a", a), ("b", b), ("c", a), ("d", a + b)]]
    result = verify_claims([Claim(CLAIM, risk_level="high")], rows)[0]
    assert result.verdict == Verdict.PARTIAL and len(result.evidence_ids) <= 3
