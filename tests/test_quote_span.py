"""Exact offsets are in the original string. No whitespace or Unicode folding."""
from __future__ import annotations

import json

import pytest

from research_workflow import citation_guard as guard
from research_workflow.audit import _check_claim_evidence_links
from research_workflow.evidence import extract_evidence_from_sources
from research_workflow.external_adapters import normalize_external_payload
from research_workflow.factcheck import verify_claims
from research_workflow.models import Claim, Evidence, Report, Source, Verdict
from research_workflow.pipeline import manual_evidence_records
from research_workflow.research_integrity import evaluate_research_integrity


# Boundaries are given independently, not discovered by the function under test.
# Each of these 50 sources is used for both acceptance and rejection.
CASES = [
    ("", "第一场上午九点开始。", "第二场另行通知。"),
    ("请留意。", "东门今天开放。", ""),
    ("", "只有这一条记录。", ""),
    ("旧稿写的是12份。", "修订后共21份。", "附表见后。"),
    ("A组下降3%。", "B组上升3%。", "C组不变。"),
    ("试行期：", "每周三、五可借阅", "，节假日除外。"),
    ("作者说“", "冬天还会来", "”，随后离开。"),
    ("测量点甲\n", "长度为2.50米", "\n测量点乙"),
    ("编号０１。", "共有１，２００名学员。", "登记结束。"),
    ("📚 前记。", "图书馆新增24册。", "见清单。"),
    ("北侧入口关闭。", "北侧入口暂时开放。", "南侧入口关闭。"),
    ("清单\t", "红色\t蓝色", "\t绿色"),
    ("甲：\r\n", "小船靠岸。\r\n客人下船。", "\r\n乙："),
    ("标题\n\n", "  缩进保持不变。", "\n"),
    ("章节一。", "保留尾空格。  ", "章节二。"),
    ("线索［1］", "见图  3", "，另见图 4。"),
    ("序。", "甲\u00a0乙", "。丙。"),
    ("结果。", "甲\u3000乙", "。结束。"),
    ("修订号。\u200b", "允许使用 A+B。", "下一条。"),
    ("𠮷野署名。", "清晨记录温度为−3℃。", "傍晚另记。"),
    ("👩🏽‍🔬观测。", "记录🛰️轨道。", "完。"),
    ("一二一二", "一二三", "一二"),
    ("《目录》\n", "第十节（补充）", "\n正文"),
    ("初版。", "路径 /甲/乙?页=二&行=三", "。尾声。"),
    ("数据 [a]. ", "误差 < 0.01%，置信区间 [1, 2]。", " End."),
    ("", "Two trains arrived.", " A third train waited."),
    ("Notes. ", "A single gate remains.", ""),
    ("Day 1. ", "Day 10 saw 27 visitors.", " Day 11 was quiet."),
    ("Prior value: 0.5. ", "Revised value: 0.05.", " See appendix."),
    ("One sample. ", "No samples were excluded.", " End."),
    ("Group A completed work. ", "Group B completed work.", " Group C is pending."),
    ("Index\t", "p = 0.05\t(n = 41)", "\tfinal"),
    ("\ufeffHeader\r\n", "Line one\r\nLine two", "\r\nFooter"),
    ("By the pier. ", "The  last  ferry departed.", " End."),
    ("Before. ", "A\u00a0B and C.", " After."),
    ("Section 1. ", "Café reopened.", " Appendix."),
    ("Section 2. ", "Cafe\u0301 reopened.", " Appendix."),
    ("Résumé. ", "The price is €12.40.", " No tax."),
    ("A quote. ", "“Keep the original.”", " End of quote."),
    ("Draft. ", "The team’s clock stopped.", " Final."),
    ("Example. ", "x[0] + y.*(2) != z?", " Next."),
    ("Print. ", r"examples\study\batch[3]", " was archived."),
    ("Before <b>. ", "&amp; is literal text.", " After </b>."),
    ("Plain text. ", "Read [note](#n-2).", " Return."),
    ("🏳️‍🌈 Notes. ", "Two flags 🇫🇷🇨🇳.", " Results."),
    ("North. ", "東京で3件を確認。", " South."),
    ("Entry 2. ", "측정값은 12입니다.", " Done."),
    ("مقدمة. ", "سجل الفريق ٣ نقاط.", " نهاية."),
    ("Earlier: Straße. ", "STRASSE", " is uppercase."),
    ("a" * 2048, "Boundary after a long prefix.", "b" * 1024),
]


@pytest.mark.parametrize("prefix, quote, suffix", CASES, ids=[f"span-{i:02}" for i in range(1, 51)])
def test_original_span_and_mutations(prefix, quote, suffix):
    source = prefix + quote + suffix
    start, end = len(prefix), len(prefix) + len(quote)
    expected = {"start": start, "end": end}
    wrong = {"start": start + 1, "end": end + 1}
    row = {"id": "position", "quote_context": source, "quote_or_paraphrase": quote, "quote_span": wrong}
    assert guard.citation_conflicts(quote, [row]) == [
        {"evidence_id": "position", "reasons": ["quote_span_mismatch"]},
    ]
    assert guard.locate_quote_span(source, quote) == expected
    assert guard.locate_quote_span(source, quote, span=expected) == expected
    assert source[start:end] == quote
    assert guard.locate_quote_span(source, quote, span=wrong) is None
    assert guard.locate_quote_span(source, quote, span=dict(expected, end=end - 1)) is None
    assert guard.locate_quote_span("!" + source, quote, span=expected) is None
    altered = quote[:len(quote) // 2] + "◇" + quote[len(quote) // 2 + 1:]
    assert guard.locate_quote_span(source, altered, span=expected) is None
    assert guard.locate_quote_span(prefix + altered + suffix, quote, span=expected) is None
    assert guard.locate_quote_span(source, altered) is None


@pytest.mark.parametrize("pin", [
    {}, {"start": 0}, [0, 3], {"start": False, "end": 3}, {"start": 0, "end": 3.0},
    {"start": "0", "end": 3}, {"start": -3, "end": 3}, {"start": 0, "end": 30},
    {"start": 3, "end": 0}, {"start": 0, "end": 0},
])
def test_invalid_offsets_are_not_coerced_or_clamped(pin):
    assert guard.locate_quote_span("abc", "abc", span=pin) is None
    assert guard.citation_risks("abc", "abc", context="abc", quote_span=pin) == ("quote_span_mismatch",)


def test_ambiguity_and_normalization_do_not_fabricate_a_location():
    for source, quote in [("aaaa", "aa"), ("é", "e\u0301"), ("a  b", "a b"), ("a\r\nb", "a\nb"),
                          ("Ａ", "A"), ("B", "b"), ("body", ""), (" ", " "), (None, "abc")]:
        assert guard.locate_quote_span(source, quote) is None
    assert guard.locate_quote_span("aaaa", "aa", span={"start": 1, "end": 3}) == {"start": 1, "end": 3}
    assert guard.citation_risks("abc", "abc", quote_span={"start": 0, "end": 3}) == ("quote_span_mismatch",)


def test_correct_location_still_requires_claim_review():
    context = "不允许入馆。"
    pin = {"start": 1, "end": 5}
    assert guard.locate_quote_span(context, "允许入馆") == pin
    # The clipped fragment disappears when the guard normalizes 不允许 to 禁止.
    assert guard.citation_risks("允许入馆", "允许入馆", context=context, quote_span=pin) == ("context_binding",)
    assert "polarity_reversal" in guard.citation_risks(
        "允许入馆", context, context=context, quote_span={"start": 0, "end": len(context)},
    )
    repeated = "允许入馆。允许入馆。"
    assert guard.citation_risks("允许入馆", "允许入馆", context=repeated) == ("context_binding",)


@pytest.mark.parametrize("adapter", ["manual", "external", "provider"])
def test_import_preserves_literal_text_and_never_repairs_a_bad_pin(adapter):
    quote = "The  east gate is open."
    context = "Intro. " + quote + " End."
    good = {"start": 7, "end": 7 + len(quote)}
    bad = dict(good, start=6)

    def read(**extra):
        item = dict(text=quote, quote_context=context, **extra)
        if adapter == "manual":
            return manual_evidence_records([item])[1][0]
        if adapter == "provider":
            source = Source("local://notice", id="s", provider_metadata={"passages": [item]})
            return extract_evidence_from_sources([source])[0]
        return normalize_external_payload({
            "sources": [{"url": "https://example.invalid/notice", "id": "s"}],
            "evidence": [dict(item, source_id="s")],
        }).evidence[0]

    row = read()
    assert row.quote_or_paraphrase == quote and row.quote_span == good
    assert Evidence(**json.loads(json.dumps(row.to_dict()))).quote_span == good
    assert verify_claims([Claim(quote)], [row])[0].verdict == Verdict.SUPPORTED
    damaged = read(quote_span=bad)
    assert damaged.quote_span == bad
    assert verify_claims([Claim(quote)], [damaged])[0].verdict == Verdict.PARTIAL
    assert guard.citation_conflicts(quote, [damaged.to_dict()])[0]["reasons"] == ["quote_span_mismatch"]
    clipped = read(quote_span=good, context_left_truncated=True)
    assert guard.citation_conflicts(quote, [clipped.to_dict()])[0]["reasons"] == ["truncated_context"]
    bad.update(good)
    assert damaged.quote_span["start"] == 6


def test_report_rechecks_location_after_serialization():
    text = "The town library opens on weekdays."
    row = Evidence("s", text, id="e", quote_context="Notice. " + text, support_direction=Verdict.SUPPORTED)
    report = Report("Library", "", [text], [
        Claim(text, id="c", verdict=Verdict.SUPPORTED, evidence_ids=["e"]),
    ], [], [Source("local://notice", id="s")], [row])
    data = json.loads(json.dumps(report.to_dict()))
    data["sources"][0]["verification_status"] = data["evidence"][0]["verification_status"] = "verified"
    data["claim_citations"] = [{"claim_id": "c", "claim": text, "evidence_ids": ["e"],
                                "source_ids": ["s"], "citations": ["local://notice"]}]
    assert evaluate_research_integrity(data)["deliverable_ready"]
    assert data["evidence"][0]["quote_span"]["start"] == 8
    data["evidence"][0]["quote_context"] = "New " + row.quote_context
    assert not evaluate_research_integrity(data)["deliverable_ready"]
    audit = _check_claim_evidence_links(data)
    assert audit.status == "error"
    assert "quote_span_mismatch" in str(audit.details) and text not in str(audit.details)
