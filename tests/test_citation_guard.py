"""Citation discrepancies are review signals, never a new source of support."""
from __future__ import annotations

import json
from pathlib import Path
import runpy

import pytest

from research_workflow.answer_benchmark import evaluate_answer_case
from research_workflow.audit import _check_claim_citations, _check_claim_evidence_links, _check_evidence_source_links
from research_workflow.citation_guard import citation_risks
from research_workflow.evidence import ParsedPage, extract_evidence_from_sources
from research_workflow.factcheck import verify_claims
from research_workflow.models import Claim, Evidence, Report, Source, Verdict
from research_workflow.pipeline import manual_evidence_records
from research_workflow.report import report_to_json
from research_workflow.research_integrity import evaluate_research_integrity


def _report(text: str, quote: str) -> dict:
    report = Report(
        "Synthetic citation check", "", [text],
        [Claim(text, id="c", verdict=Verdict.SUPPORTED, evidence_ids=["e"])], [],
        [Source("local://source", id="s")],
        [Evidence("s", quote, id="e", support_direction=Verdict.SUPPORTED)],
    )
    data = json.loads(report_to_json(report))
    data["sources"][0]["verification_status"] = "verified"
    data["evidence"][0]["verification_status"] = "verified"
    data["claim_citations"] = [{"claim_id": "c", "claim": text, "evidence_ids": ["e"],
                                "source_ids": ["s"], "citations": ["local://source"]}]
    return data


def test_valid_location_does_not_certify_reversed_claim():
    # Both statements refer to the very same source and line.
    original = "繁殖期禁止游客登岛。"
    data = _report("繁殖期允许游客登岛。", original)
    assert _check_evidence_source_links(data).status == "ok"
    audit = _check_claim_evidence_links(data)
    assert audit.status == "error" and not audit.details["broken"]
    conflict = audit.details["citation_conflicts"][0]
    assert conflict["claim_id"] == "c" and conflict["evidence"][0]["evidence_id"] == "e"
    assert "polarity_reversal" in conflict["evidence"][0]["reasons"]
    assert original not in str(audit.details)
    gate = evaluate_research_integrity(data)
    assert gate["status"] == "blocked" and not gate["deliverable_ready"]
    assert gate["claim_checks"][0]["citation_existence"] == "verified"
    assert gate["claim_checks"][0]["claim_support"] == "needs_review"
    assert not gate["material_gaps"]
    assert evaluate_research_integrity(_report(original, original))["deliverable_ready"]


@pytest.mark.parametrize(("claim", "quote", "reason"), [
    ("阅读器支持写入。", "阅读器并不支持写入。", "polarity_reversal"),
    ("湿度下降8%。", "湿度提高8%。", "direction_reversal"),
    ("最多借2本。", "至少借两本。", "bound_changed"),
    ("周四，每人至多领10张。", "周四每人不超过十张。", "qualification_changed"),
    ("排队时间增加至30分钟。", "排队时间增加了30分钟。", "qualification_changed"),
    ("能耗降低了10%。", "能耗降低了10个百分点。", "quantity_or_unit_changed"),
    ("新增12万名用户。", "新增12名用户。", "quantity_or_unit_changed"),
    ("预算增加一百万元。", "预算增加十万元。", "quantity_or_unit_changed"),
    ("样本中有201人。", "样本中有二百零二人。", "quantity_or_unit_changed"),
    ("寒潮期间为5℃。", "寒潮期间为−5℃。", "quantity_or_unit_changed"),
    ("南站准时率为99%。", "北站准时率为99%。南站准时率为82%。", "quantity_or_unit_changed"),
    ("访客可以进场。", "访客可以进场，但仅限已预约者。", "scope_changed"),
    ("所有材料都可用。", "部分材料可用。", "scope_changed"),
    ("Alpha may publish results.", "Alpha may not publish results.", "polarity_reversal"),
    ("Access is enabled.", "Access isn't enabled.", "polarity_reversal"),
    ("Guests can enter.", "Guests can enter only if accompanied.", "scope_changed"),
    ("The van carried 15 kg.", "The van carried 15 g.", "quantity_or_unit_changed"),
    ("The pipe grew by 20%.", "The pipe fell by 20%.", "direction_reversal"),
    ("Solar output increased by 8%.", "Solar output increased to 8%.", "subject_or_context_changed"),
    ("Ravi thanked Mei.", "Mei thanked Ravi.", "role_reversal"),
    ("东镇资助了西镇。", "西镇资助了东镇。", "role_reversal"),
    ("免费通行。", "免费……通行。", "truncated_context"),
    ("Alice won.", "Bob won.", "subject_or_context_changed"),
    ("东门关闭，西门开放。", "东门开放，西门关闭。", "role_reversal"),
    ("考试开始。", "考试开始。更正：考试推迟。", "scope_changed"),
    ("票价下降20%。", "票价下降20%。以上折扣仅限会员。", "scope_changed"),
    ("Visitors may enter.", "Visitors may enter on weekdays.", "scope_changed"),
    ("Access is granted.", "Access is granted provided that an adult is present.", "scope_changed"),
    ("", "正常开放。", "missing_text"),
    ("正常开放。", " ", "missing_text"),
])
def test_review_codes(claim, quote, reason):
    assert reason in citation_risks(claim, quote)


@pytest.mark.parametrize(("claim", "quote"), [
    ("储量上升了2.50千克。", "储量增加2.5千克。"),
    ("周四，每人至多10张。", "周四每人不超过十张。"),
    ("周四，每人至多领10张。", "周四每人领不超过十张。"),
    ("报名人数至少200人。", "报名人数不低于二百人。"),
    ("水温低于1.50度。", "水温不到一点五度。"),
    ("全班有1200名学员。", "全班有１，２００名学员。"),
    ("通过率上升8%。", "通过率提高百分之八。"),
    ("通过率为12.5%。", "通过率为百分之十二点五。"),
    ("调查结束时对照组少了2人。", "对照组在调查结束时少了两人。"),
    ("甲组完成4份。", "甲组完成4份。乙组未完成任务。"),
    ("入口未关闭。", "入口没有关闭。"),
    ("每周三有两班车。", "每周三有2班车。"),
    ("No more than 30 seats.", "Up to 30 seats."),
    ("At least 5 samples.", "No fewer than 5 samples."),
    ("At most 4 seats.", "A maximum of four seats."),
    ("故障率≤3%。", "故障率不超过3%。"),
    ("星期二票价是20元。", "周二票价为20元。"),
    ("游客不得入内。", "游客不可以入内。"),
    ("南站如果下雨，每天检查4次。", "如果下雨，南站每天检查4次。"),
    ("Sales fell 10%.", "Sales decreased by 10%."),
    ("Wind speed decreased by 4%.", "Wind speed fell by 4%."),
    ("Logins are not required.", "Logins aren't required."),
    ("At noon, the ferry carries 14 cars.", "The ferry carries 14 cars at noon."),
])
def test_faithful_restatements(claim, quote):
    assert citation_risks(claim, quote) == ()


def test_explicit_context_binds_the_actual_quote():
    quote = "允许入馆"
    assert citation_risks(quote, quote, context="仅在周二允许入馆。")
    assert citation_risks(quote, quote, context="仅限登记读者。允许入馆。")
    assert citation_risks(quote, quote, context="允许入馆。但仅限晚间。")
    assert citation_risks(quote, quote, context="不允许入馆。")  # inside a negation
    assert not citation_risks("仅在周二允许入馆", quote, context="仅在周二允许入馆。")
    assert citation_risks(quote, quote, context="允许入馆。允许入馆。") == ("context_binding",)
    assert citation_risks(quote, quote, context="别处。") == ("context_binding",)


def test_provider_context_and_overlapping_description_are_not_lost(monkeypatch):
    sentence = "Visitors to the west wing may use the new lift."
    body = sentence + " However, this applies only on Tuesdays."
    source = Source("local://notice", id="s", provider_metadata={
        "passages": [{"text": sentence, "quote_context": body}],
    })
    rows = extract_evidence_from_sources([source])
    assert rows[0].quote_context == body
    assert verify_claims([Claim(sentence)], rows)[0].verdict == Verdict.PARTIAL
    page = ParsedPage(text=body, description=sentence)
    monkeypatch.setattr("research_workflow.evidence.fetch_page", lambda _url: page)
    fetched = extract_evidence_from_sources([source], fetch=True)
    assert fetched[0].quote_or_paraphrase == sentence
    assert fetched[0].context_truncated


def test_missing_qualifier_cannot_be_hidden_by_unrelated_context():
    claim = "Visitors may enter."
    quote = "Visitors may enter"
    context = "Visitors may enter only on Fridays. Staff may enter every day."
    _, rows = manual_evidence_records([{"text": quote, "quote_context": context}])
    assert rows[0].quote_context == context
    assert verify_claims([Claim(claim)], rows)[0].verdict == Verdict.PARTIAL
    data = _report(claim, quote)
    data["evidence"][0]["quote_context"] = context
    assert not evaluate_research_integrity(data)["deliverable_ready"]


@pytest.mark.parametrize("prefix, suffix, clipped", [
    ("仅限已登记用户。 ", "", True),
    ("", " 但仅限晚班。", True),
    ("", " However, this applies only on Tuesdays.", True),
    ("Public notice. ", " End of notice.", False),
])
def test_reader_detects_discarded_context(monkeypatch, prefix, suffix, clipped):
    sentence = "The local archive is available for individual visitors."
    page = ParsedPage(text=prefix + sentence + suffix)
    monkeypatch.setattr("research_workflow.evidence.fetch_page", lambda _url: page)
    rows = extract_evidence_from_sources([Source("local://notice", id="s")], fetch=True)
    assert rows[0].quote_or_paraphrase == sentence
    assert rows[0].context_truncated is clipped
    assert (verify_claims([Claim(sentence)], rows)[0].verdict == Verdict.SUPPORTED) is not clipped


def test_explicitly_clipped_passages_are_review_only():
    quote = "Members may enter the tower."
    long_quote = quote + " " + ("more text " * 130) + "But only on weekdays."
    sources = [
        Source("local://one", id="one", snippet=long_quote),
        Source("local://two", id="two", provider_metadata={"passages": [{"text": long_quote}]}),
        Source("local://three", id="three", provider_metadata={"passages": [
            {"text": quote, "context_truncated": True}]}),
    ]
    evidence = extract_evidence_from_sources(sources)
    assert len(evidence) == 3 and all(item.context_truncated for item in evidence)
    assert verify_claims([Claim(quote)], evidence)[0].verdict == Verdict.PARTIAL
    data = _report(quote, quote)
    data["evidence"][0]["context_left_truncated"] = True
    assert not evaluate_research_integrity(data)["deliverable_ready"]


def test_similar_but_opposite_evidence_cannot_vote_for_support():
    text = "Members are allowed to enter the archive."
    correct = Evidence("s1", text, id="e1")
    reversed_ = Evidence("s2", "Members are not allowed to enter the archive.", id="e2")
    assert verify_claims([Claim(text)], [correct])[0].verdict == Verdict.SUPPORTED
    for items in ([reversed_], [correct, reversed_], [reversed_, correct]):
        claim = verify_claims([Claim(text)], items)[0]
        assert claim.verdict == Verdict.PARTIAL and claim.confidence <= 0.54
        assert "e2" in claim.evidence_ids
        assert claim.citation_conflicts[0]["evidence_id"] == "e2"
        assert "polarity_reversal" in claim.citation_conflicts[0]["reasons"]
        assert not verify_claims([claim], [correct])[0].citation_conflicts
    data = _report(text, text)
    data["claim_table"][0]["evidence_ids"].append("e2")
    data["evidence"].append(dict(data["evidence"][0], id="e2", quote_or_paraphrase=reversed_.quote_or_paraphrase))
    assert _check_claim_evidence_links(data).status == "error"
    assert not evaluate_research_integrity(data)["deliverable_ready"]


def test_weak_overlap_cannot_supply_second_independent_source():
    text = "Members are allowed to enter the archive."
    rows = [Evidence("s1", text, id="e1"), Evidence("s2", "Members log in.", id="e2")]
    checked = verify_claims([Claim(text, risk_level="high")], rows)[0]
    assert checked.verdict == Verdict.PARTIAL and checked.evidence_ids == ["e1"]


def test_report_cannot_swap_claim_or_citation_after_matching():
    data = _report("假期关闭。", "假期关闭。")
    assert _check_claim_citations(data).status == "ok"
    data["claim_citations"][0]["claim"] = "假期开放。"
    assert _check_claim_citations(data).status == "error"
    assert not evaluate_research_integrity(data)["deliverable_ready"]


def test_answer_packet_withholds_an_inverted_claim_even_with_two_sources():
    case = {
        "answer_claims": [{"id": "c", "text": "Members can export files."}],
        "sources": [{"id": key, "publisher": key, "url": f"local://{key}"} for key in ("north", "south")],
        "evidence": [{"id": "e-" + key, "source_id": key, "claim_id": "c",
                      "direction": "supported", "citation": f"local://{key}",
                      "text": "Members can export files."} for key in ("north", "south")],
    }
    assert evaluate_answer_case(case)["readiness"] == "ready"
    case["evidence"][1]["text"] = "Members cannot export files."
    result = evaluate_answer_case(case)
    assert result["readiness"] != "ready" and not result["answer_packet"]["deliverable_claims"]
    assert "citation_review_required" in result["answer_packet"]["withheld_claims"][0]["issues"]


@pytest.mark.parametrize("reversed_order", [True, False])
def test_conflicting_records_cannot_hide_behind_one_id(reversed_order):
    data = _report("岛上允许露营。", "岛上允许露营。")
    data["evidence"].append(dict(data["evidence"][0], quote_or_paraphrase="岛上禁止露营。"))
    if reversed_order:
        data["evidence"].reverse()
    assert _check_claim_evidence_links(data).status == "error"
    checked = evaluate_research_integrity(data)
    assert not checked["deliverable_ready"]
    assert "ambiguous_evidence_id" in checked["claim_checks"][0]["reasons"]


def test_duplicate_records_must_agree():
    data = _report("东门上午开放。", "东门上午开放。")
    source = data["sources"][0]
    data["sources"].append(dict(source))
    data["evidence"].append(dict(data["evidence"][0]))
    assert evaluate_research_integrity(data)["deliverable_ready"]
    data["sources"][1]["url"] = "local://unrelated"
    assert _check_evidence_source_links(data).status == "error"
    assert not evaluate_research_integrity(data)["deliverable_ready"]


def test_source_substitution_and_shadow_citations():
    data = _report("仅在上午开放。", "仅在上午开放。")
    data["sources"].append(dict(data["sources"][0], id="other", url="local://other"))
    original = data["claim_citations"][0]
    data["claim_citations"] = [dict(original, source_ids=["other"])]
    assert _check_claim_citations(data).status == "error"
    assert not evaluate_research_integrity(data)["deliverable_ready"]
    data["claim_citations"].append(original)
    assert not evaluate_research_integrity(data)["deliverable_ready"]


@pytest.mark.parametrize("key", ["context_left_truncated", "context_right_truncated"])
def test_clipping_metadata_survives_ingestion(key):
    passage = {"text": "All readers may enter.", key: True}
    _, manual = manual_evidence_records([passage])
    provider = Source("local://fixture", id="s", provider_metadata={"passages": [passage]})
    assert manual[0].context_truncated
    assert extract_evidence_from_sources([provider])[0].context_truncated


def test_restrictions_after_numeric_sentences_and_unique_context():
    assert citation_risks("票价20元。", "票价20元，儿童不适用。")
    assert citation_risks("每人最多借4本。", "每人最多借4本。临时读者除外。")
    assert citation_risks("Each ticket costs $8.", "Each ticket costs $8. Children are exempt.")
    both = "甲组完成4份。乙组完成6份。"
    assert not citation_risks(both, both, context=both)
    assert citation_risks("人人", "人人", context="人人人") == ("context_binding",)


def test_paired_audit_thresholds():
    script = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_citations.py"
    result = runpy.run_path(str(script))["evaluate"]()
    assert result["groups"] == 100 and result["misquotes"] == 400
    assert result["false_positive_rate"] <= 0.05
    assert result["interception_rate"] >= 0.95
    assert all(result["blocked"][key] >= 95 for key in ("polarity", "condition", "quantity", "subject"))

@pytest.mark.parametrize(("claim", "tail"), [
    ("补贴每人100元", "补贴不涵盖一线城市"),
    ("The program pays $100", "the program does not cover exports"),
    ("The program pays $100", "Non-members are excluded"),
    ("The program pays $100", "Export markets, however, are exempt"),
    ("本期收入10万元", "数据未经审计"),
])
def test_qualification_stays_with_numeric_claim(claim, tail):
    assert citation_risks(claim, f"{claim}. {tail}.")
    assert citation_risks(claim, claim, context=f"{claim}. {tail}.")


def test_numeric_preface_stays_attached():
    assert citation_risks("补贴为100元", "本规定前提是收入低于200元；补贴为100元")


@pytest.mark.parametrize(("claim", "quote"), [
    ("North beats South", "South is beaten by North"),
    ("North beat South", "South has been beaten by North"),
    ("North beats South", "South been beaten by North"),
    ("Judges select winners", "Winners are selected by judges"),
    ("Sales increased by 5%", "Sales increased by 5%. This is not surprising."),
    ("Sales increased by 5%", "In 2025 sales increased by 5%."),
])
def test_positive_citation_with_voice_or_context(claim, quote):
    assert not citation_risks(claim, quote)


@pytest.mark.parametrize("auxiliary", ["is", "are", "has been", "been"])
def test_passive_voice_preserves_participant_roles(auxiliary):
    assert citation_risks("North beats South", f"North {auxiliary} beaten by South") == ("role_reversal",)
