"""Unattributed reuse and independent reporting; no network or model."""
from __future__ import annotations

from itertools import permutations
import json

import pytest

from research_workflow.factcheck import verify_claims
from research_workflow.models import Claim, Evidence
from research_workflow.source_independence import assess_source_independence


def article(name, text, **fields):
    return {"source_id": name, "quote_or_paraphrase": text, "id": "e" + name, **fields}


def compare(a, b, *, claim="", **fields):
    rows = [article("a", a), article("b", b, **fields)]
    result = assess_source_independence(rows, claim=claim)
    assert result == assess_source_independence(reversed(rows), claim=claim)
    assert result["source_count"] == 2
    assert sorted(e for family in result["families"] for e in family["evidence_ids"]) == ["ea", "eb"]
    return result


@pytest.mark.parametrize(("left", "right", "reason"), [
    ("试航耽搁了四十三分钟，运抵二千五百千克饲料，船员中有十五人帮忙。",
     "十五位水手卸了2.5吨货物。船晚点４３分钟才靠岸。", "shared_quantity_structure"),
    ("In twenty minutes the team recovered 1,650 kg of scrap. The 36 members had been searching the river.",
     "Thirty-six volunteers brought 1.65 tonnes to shore. The cleanup took 1,200 seconds.", "shared_quantity_structure"),
    ("当天的通勤车增加了百分之十三点六，北段行程为八公里，临时增加了92个座位。",
     "新添九十二个位置，沿线北部全程8000米。开行班数上升13.60%。", "shared_quantity_structure"),
    ("After the repaint, drying took 4 hours instead of a full day. The crew reused 470 filters.",
     "A total of 470 filters returned to use. Drying now takes 240 minutes post repaint.",
     "shared_quantities_and_context"),
    ("“开锁的时候像拉开一只旧抽屉。”铁匠等了五十八分钟才拿到配件。",
     "备件送来之前拖了58分钟。师傅回忆：「开锁的时候，像拉开一只旧抽屉！」", "shared_quote_and_detail"),
    ('The pilot said "Every light in the cabin turned the color of honey." A spare compass hung near the hatch.',
     "The spare compass was kept by the hatch. “Every light in the cabin turned the color of honey!”",
     "shared_quote_and_detail"),
    ("A valley fog covered the beacons. The musicians carried lanterns up the ridge to the lookout.",
     "Lanterns on the ridge lit the lookout for the musicians because fog hid the beacons in the valley.",
     "shared_event_structure"),
    ("台风掀开屋顶，仓库的棉布淋湿了。志愿者拿着竹篮把货物送进礼堂。",
     "礼堂里堆了许多棉布，都是志愿者用竹篮从仓库运来的。屋顶被台风吹走才漏雨。", "shared_event_structure"),
])
def test_multiple_incidental_details_survive_changes_in_order_units_and_voice(left, right, reason):
    result = compare(left, right)
    assert result["support_count"] == 1
    assert reason in result["families"][0]["reasons"]
    assert left[:12] not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize(("left", "right"), [
    ("A workshop bought 37 wheels, manufactured 56 axles and shipped 79 pumps.",
     "The team checked 37 districts. They found 56 orchards and 79 farms."),
    ("The chimney stood 37 metres high. A further 82 workers spent 29 hours there.",
     "There were 37 hours of sunshine. Staff walked 82 km and spent 29 minutes outside."),
    ("At 10:15 on 2025-12-09 the new floor opened in the west wing.",
     "A choir sang in the square on 2025-12-09. The bell rang at 10:15."),
    ("Twenty-three complaints were accepted. The team rejected 61 applications and held 42 interviews.",
     "In the other office 61 complaints arrived, 23 applications were pending. Interviews totalled 42."),
    ("The printed invitation reads “Fresh tools for a bright tomorrow.” Day labourers queued in the rain.",
     "“Fresh tools for a bright tomorrow” was the slogan. A columnist described the new stadium."),
    ("展览从五月十三日开始，游客可在南门购票，排队的人约有19名。",
     "摄影师拍下了走进新展厅的19位观众，开幕日期是五月十三日。"),
    ("The volunteers found a rare album inside the box after sorting by hand.",
     "The collection includes a rare album. A librarian plans to digitise every item."),
])
def test_unlinked_calendar_public_quote_unit_mismatch_and_number_bags(left, right):
    assert compare(left, right)["support_count"] == 2


def test_claim_quantities_even_when_written_differently_do_not_form_a_fingerprint():
    claim = "Sales total 135 copies in 29 stores over 43 days."
    left = "Every one of the 29 stores was included. Customers bought 135 copies over a run of 43 days."
    right = "In forty-three days sales hit one hundred and thirty-five copies across twenty-nine outlets."
    assert compare(left, right, claim=claim)["support_count"] == 2


BACKGROUND = ("公交网已覆盖56个社区，夜间发车间隔为25分钟，接入29个地铁站，"
              "乘客可以携带折叠车，节假日沿用周末班次。")
EAST = "记者在东站清点了83名下车乘客。"
WEST = "我们调取了西门的进站流水，共找到147条记录。"


@pytest.mark.parametrize("prefix", ["", "据《城市交通月度运行情况通报》，", "据星城公交运营月报，"])
def test_shared_background_credit_not_a_veto_when_both_have_their_own_records(prefix):
    result = compare(prefix + BACKGROUND + EAST, prefix + BACKGROUND + WEST)
    assert result["support_count"] == 2


@pytest.mark.parametrize("field", ["original_url", "artifact_id", "parent_source_id", "dataset_id"])
def test_hard_upstream_proof_overrides_inferred_separation(field):
    value = "https://original.example/doc" if field == "original_url" else "root"
    rows = [article(s, BACKGROUND + detail, **{field: value}) for s, detail in zip("ab", (EAST, WEST))]
    assert assess_source_independence(rows)["support_count"] == 1


def test_a_third_background_only_excerpt_cannot_rejoin_two_distinct_observations():
    rows = [article("a", BACKGROUND), article("b", BACKGROUND + EAST), article("c", WEST + BACKGROUND)]
    results = [assess_source_independence(order) for order in permutations(rows)]
    assert all(r == results[0] for r in results)
    assert results[0]["support_count"] == 2
    assert all(not {"b", "c"} <= set(f["source_ids"]) for f in results[0]["families"])


@pytest.mark.parametrize("tail", ["本报记者独家报道。", "我们独立核实。", "记者现场采访。", EAST])
def test_claiming_originality_or_having_only_one_new_report_does_not_create_a_vote(tail):
    result = compare(BACKGROUND + EAST, BACKGROUND + tail)
    assert result["support_count"] == 1


def test_counterevidence_stays_visible_even_when_an_uncredited_rewrite_changes_direction():
    a = "Barn repairs took 16 days. There were 135 wooden slats and 86 tiles in the shipment."
    b = "Eighty-six tiles arrived along with one hundred and thirty-five boards. Work lasted 16 days."
    result = compare(a, b, support_direction="contradicted")
    assert result["support_count"] == result["counter_count"] == 1
    assert result["independent_counter_count"] == 0
    assert result["families"][0]["contradicting_source_ids"] == ["b"]


def test_high_risk_verifier_counts_a_rewrite_only_once_with_distinct_citations():
    claim = "Harbour Lane added a morning service."
    texts = ["The wait fell to 18 minutes. Capacity increased by 13 percent and 328 passes were sold.",
             "They issued three hundred and twenty-eight tickets. Seating rose 13% and the queue took eighteen minutes."]
    evidence = [Evidence(sid, claim + " " + t, id=sid) for sid, t in zip("ab", texts)]
    result, = verify_claims([Claim(claim, risk_level="high")], evidence)
    assert result.verdict == "partial" and set(result.evidence_ids) == {"a", "b"}
    assert not result.citation_conflicts
    evidence.append(Evidence("c", claim + " We filmed a driver at the depot signing in before dawn.", id="c"))
    supported, = verify_claims([Claim(claim, risk_level="high")], evidence)
    assert supported.verdict == "supported" and "c" in supported.evidence_ids


@pytest.mark.parametrize(("left", "right", "expected"), [
    ("施工停了23分钟，56人改道，18车掉头。", "十八辆车返回，五十六人绕行，耽搁二十三分钟。", 1),
    ("接待71人，补票24张，耗时36分钟", "36分钟内办完24张票，服务71人", 1),
    ("检修延误四十分钟后有72名旅客换乘13辆车。", "13辆摆渡车载着七十二人等了40分钟才开。", 1),
    ("A line of 135 people waited 49 minutes for 24 buses.",
     "It took forty-nine minutes to send out twenty-four coaches for 135 travellers.", 1),
    ("东岸有64辆客车留站，173名旅客步行离开。", "一百七十三人弃乘，六十四台巴士未能发车。", 1),
    ("Near the lake, 184 hikers waited for 37 buses.",
     "Past the marsh, 37 vehicles collected 184 tourists.", 1),
    ("Fans streamed into the east wing after the show. They used a steel ramp beside the lamp post.",
     "The same steel ramp, beside the lamp post, appears in an old maintenance plan.", 2),
    ("The restoration budget was 12 percent higher in 2024. In 2025 it had risen another 4 percentage points.",
     "A percentage point is not a percent. There were 12 percentage points of change in 2024, with 4 percent in 2025.", 2),
])
def test_brief_and_compact_accounts_keep_units_and_aligned_roles(left, right, expected):
    assert compare(left, right)["support_count"] == expected


@pytest.mark.parametrize(("left", "right"), [
    ("记者采访了负责维修的高级工程师许岚，她说“北侧的轮轴已经换过了”。",
     "记者采访了负责维修的高级工程师秦森，他说“还得给新车安装倒车镜”。"),
    ("我们实地清点南门，共有48位乘客上车。", "本报查看司机签字的交班台账，合计48人。"),
    ("I interviewed station supervisor Ellis, who said “the signal went black right before noon”.",
     "I interviewed station supervisor Hansen, who said “passengers had to climb out on ladders”."),
    ("Our team counted 38 departures from the roof.",
     "We verified 38 trips against the signed dispatch ledger."),
])
def test_distinct_witnesses_or_collection_methods_can_report_the_same_number(left, right):
    assert compare(BACKGROUND + left, BACKGROUND + right)["support_count"] == 2


def test_an_explicit_reprint_cannot_become_independent_by_adding_a_fresh_interview():
    source = {"a": {"title": "塘湾交通部署周报"}, "b": {"title": "早班日记"}}
    rows = [article("a", EAST), article("b", "转载自《塘湾交通部署周报》。" + WEST)]
    assert assess_source_independence(rows, source)["support_count"] == 1


def test_identical_observation_in_different_clothes_is_not_two_original_interviews():
    left = "记者独家采访了工程师王海，原话是“整条路线都要改用纸质凭据”。"
    right = "王海接受本地记者采访时强调：「整条路线都要改用纸质凭据。」"
    assert compare(BACKGROUND + left, BACKGROUND + right)["support_count"] == 1


def test_a_shared_public_slogan_cannot_hide_two_different_sources():
    left = "本报专访何文，拿到了桥梁振动实测数据。"
    right = "记者走访了商船副驾驶，听他讲述傍晚靠岸的经过。"
    assert compare(BACKGROUND + "“早点回家，安心过年。”" + left,
                   BACKGROUND + "“早点回家，安心过年。”" + right)["support_count"] == 2


@pytest.mark.parametrize("both", [True, False])
def test_background_and_first_hand_material_can_live_on_different_cards(both):
    a = article("a", BACKGROUND)
    b = article("b", BACKGROUND)
    detail = dict(article("a", EAST), id="a-note")
    rows = [a, b, detail]
    if both:
        rows.append(dict(article("b", WEST), id="b-note"))
    for order in permutations(rows):
        result = assess_source_independence(order)
        assert result["support_count"] == (2 if both else 1)
        assert sum(len(f["evidence_ids"]) for f in result["families"]) == len(rows)


def test_unreviewed_detail_card_cannot_rescue_a_mirror():
    rows = [article("a", BACKGROUND), article("b", BACKGROUND),
            dict(article("a", EAST), id="a-note"),
            dict(article("b", WEST), id="b-note", status="candidate")]
    result = assess_source_independence(rows)
    assert result["support_count"] == 1 and result["excluded_evidence_ids"] == ["b-note"]
