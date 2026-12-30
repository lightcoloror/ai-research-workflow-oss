"""Offline provenance regressions. Measurement agreement is separate from source independence."""
from decimal import Decimal

import pytest

from research_workflow.passage_fingerprint import fingerprint, proposition, separate_observations
from research_workflow.source_independence import assess_source_independence


@pytest.mark.parametrize("claim,left,right,expected", [
    pytest.param(
        "Solar array output fell",
        "Output dropped from 40 percent to 18 percent after dust coated 220 panels for 3 days.",
        "Dust covering 220 modules over 72 hours cut generation down from 40% to 18%.",
        1, id="en_para_single_clause",
    ),
    pytest.param(
        "Regional rail halted freight",
        "Train 884 stalled on Grade Four after losing traction. Nine coal cars uncoupled and rolled 400 meters before stopping near the creek. Our desk examined company records.",
        "After losing traction on Grade Four, Train 884 stopped. Nine coal wagons broke away and slid 400 meters to the creek. Reporters checked agency manifests.",
        1, id="en_para_both_generic_obs",
    ),
    pytest.param(
        "城区供水降压",
        "城区东片供水压力下降百分之三十五，停水持续三小时二十分钟，影响一千二百户。",
        "东区自来水水压跌去三成五，断水共两百分钟，波及1200家住户。",
        1, id="zh_para_han_pct_cheng",
    ),
    pytest.param(
        "新区图书馆延长晚间开放",
        "新区图书馆将闭馆时间往后延了九十分钟，阅览座位新增一百二十个，首周借阅量比上月提高两成五。",
        "该区公共图书中心每晚多开一个半小时。场内添了120张自习席位，开周图书外借人次较前月涨了25%。",
        1, id="zh_para_ratio_scale",
    ),
    pytest.param(
        "滨海冷链仓发生停电事故",
        "凌晨三点半，滨海冷链仓三条主线跳闸。库内温度升至14摄氏度，面积约1800平方米的冻品区受影响，备用机组耗油约450升，修复耗费六十五万元。",
        "清晨停电波及该海边冷冻库的三条供电干线。制冷室气温爬到14℃，涉及一千八百平米的存储区；应急发电烧掉450L柴油，抢修支出650000元。",
        1, id="zh_para_unlisted_units",
    ),
    pytest.param(
        "南环快速路早高峰拥堵",
        "据市政公告，南环快速路全长十二公里，设八个出入口，限速每小时八十公里。上午七点四十，记者在第三出口看到两辆货车追尾占用中间车道，排队车辆超过两百米。",
        "市政公告称，南环快速路总长12千米、共8处闸道、最高车速80公里。下午五点十分，我们调阅养护台账发现雨后井盖松动，封闭最外侧车道四十分钟。",
        2, id="zh_indep_bg_1",
    ),
    pytest.param(
        "Westbridge closed during storm",
        "Westbridge spans 2.4 kilometers with 4 lanes and a 60 km/h limit. Standing near the north toll booth, I counted 18 freight rigs parked along the shoulder awaiting clearance.",
        "Westbridge spans 2.4 km with 4 traffic lanes and a 60 km/h limit. A night dispatcher phoned us to explain that ice sensors tripped twice before salt trucks reached the ramp.",
        2, id="en_indep_bg_1",
    ),
    pytest.param(
        "南环快速路早高峰拥堵",
        "南环快速路全长十二公里，设八个出入口，限速每小时八十公里。早七点五十，本报同事站在立交桥旁数到连续十二分钟只有九辆公交通过。",
        "南环快速路总长12千米、共8处闸道、最高车速80公里。我们电话联系了一位开早班的出租车师傅，他说自己绕行辅路多花了二十五分钟。",
        2, id="zh_indep_bg_2",
    ),
    pytest.param(
        "Depot delayed morning departures",
        "The depot dispatches 14 routes across 30 stops with a 15-minute headway. We timed 6 consecutive departures leaving 9 minutes late between 7:10 and 8:05.",
        "The depot dispatches 14 routes across 30 stops with a 15-minute headway. A driver we spoke to on break showed a printed roster lacking two relief operators.",
        2, id="en_indep_bg_2",
    ),
    pytest.param(
        "Regional water main ruptured",
        "A burst pipe spilled 2.5 million liters across four city blocks, cutting pressure for twelve thousand households while crews spent thirty-six hours welding the cracked steel seam at 4 degrees Celsius.",
        "Flooding from the broken trunk line released 2,500,000 L through 4 downtown blocks. Over 12,000 homes lost tap pressure; repair teams worked 1.5 days fixing the steel joint in 4°C weather.",
        1, id="en_para_units_scale",
    ),
    pytest.param(
        "社区食堂改造完成",
        "社区食堂改造耗时四十五天，总预算六十五万元，面积三百平方米。",
        "该长者饭堂翻新共花1.5个月，投入650000元，覆盖300㎡。",
        1, id="zh_para_money_units",
    ),
    pytest.param(
        "Clinic vaccine fridge failed",
        "Inspectors examined maintenance sheets showing the cooling cabinet warmed to 11 degrees overnight, spoiling four hundred vials before dawn.",
        "Reporters audited service logs indicating the storage unit climbed to 11°C after midnight, ruining 400 doses prior to sunrise.",
        1, id="en_para_fake_obs_bypass",
    ),
    pytest.param(
        "老街排水泵站故障",
        "运维人员巡检时发现两号水泵轴承卡死，值班班长告诉同事抢修队直到上午九点才接到通知，低洼路段积水持续四小时。",
        "抢修工到场排查后得知二号抽水机转轴抱死，现场负责人向媒体透露维修组拖到早九点方才收到指令，街口滞水达二百四十分钟。",
        1, id="zh_para_copied_obs_bypass",
    ),
    pytest.param(
        "Harbor ferry suspended operations",
        "The municipal ferry halted crossings after smoke filled the engine room. Commuters waited on the concrete pier while harbor tugboats guided the vessel back to berth.",
        "City boat service paused following vapor inside the propulsion bay. Passengers lingered along the quay as local tow vessels steered the craft home to dock.",
        1, id="en_para_nonum_synonym",
    ),
    pytest.param(
        "Port delays",
        "The service paused for an outage. Commuters waited on the upper platform.",
        "Passengers lingered under umbrellas. The bus was halted outside the market.",
        2, id="common_transport_verbs_only",
    ),
    pytest.param(
        "A cargo inspection",
        "A radar sweep covered 11 degrees over the bay. The map included 400 grid squares.",
        "The warehouse stayed at 11°C overnight. Drivers unloaded 400 pallets of flour.",
        2, id="angle_is_not_temperature",
    ),
    pytest.param(
        "A delivery",
        "The room warmed to 11°F overnight, ruining 400 bottles.",
        "Water reached 11°C yesterday, spoiling 400 samples.",
        2, id="distinct_explicit_scales",
    ),
])
def test_rewrites_and_separate_reports_with_a_shared_background(claim, left, right, expected):
    rows = [{"source_id": sid, "id": "e" + sid, "quote_or_paraphrase": text}
            for sid, text in zip("ab", [left, right])]
    result = assess_source_independence(rows, claim=claim)
    assert result == assess_source_independence(reversed(rows), claim=claim)
    assert result["source_count"] == 2
    assert result["family_count"] == result["support_count"] == expected
    assert not result["excluded_evidence_ids"]
    assert sorted(e for f in result["families"] for e in f["evidence_ids"]) == ["ea", "eb"]


@pytest.mark.parametrize("source,alias,kind,value", [
    ("三小时二十分钟", "两百分钟", "time", 12000),
    ("3 小时 20 分钟", "200 minutes", "time", 12000),
    ("一个半小时", "90分钟", "time", 5400),
    ("两个小时", "120分钟", "time", 7200),
    ("半小时", "30分钟", "time", 1800),
    ("两天三小时", "51小时", "time", 183600),
    ("三分钟二十秒", "200秒", "time", 200),
    ("一个半小时三十分钟", "2小时", "time", 7200),
    ("一天两小时三分钟四秒", "93784秒", "time", 93784),
    ("两成五", "25%", "ratio", 25),
    ("三成五", "百分之三十五", "ratio", 35),
    ("2成5", "25 percent", "ratio", 25),
    ("七成", "70%", "ratio", 70),
    ("三成半", "35%", "ratio", 35),
    ("十成", "100%", "ratio", 100),
    ("四百五十升", "450L", "volume", 450),
    ("2500毫升", "2.5 litres", "volume", "2.5"),
    ("十四摄氏度", "14℃", "temperature", 14),
    ("-4 °C", "-4 degrees Celsius", "temperature", -4),
    ("零下十四摄氏度", "−14℃", "temperature", -14),
    ("零下三点五摄氏度", "-3.5°C", "temperature", "-3.5"),
    ("一千八百平米", "1800㎡", "area", 1800),
    ("三百平方米", "300 m²", "area", 300),
    ("84 square metres", "84㎡", "area", 84),
    ("每小时八十公里", "80 km/h", "speed", 80),
    ("时速八十千米", "80公里/小时", "speed", 80),
    ("2.5 million liters", "2,500,000 L", "volume", 2500000),
])
def test_equivalent_units_preserve_one_typed_measurement(source, alias, kind, value):
    expected = frozenset({(kind, Decimal(value))})
    for text in (source, alias):
        assert proposition(text).amounts == expected
        assert fingerprint(text, proposition("")).amounts == expected
    assert not fingerprint(source, proposition(alias)).amounts


@pytest.mark.parametrize("left,right", [
    ("一成不变", "10%"),
    ("产品成本下降，第二成本中心", "20%"),
    ("三小时，二十分钟", "200分钟"),
    ("三小时\n二十分钟", "200分钟"),
    ("20分钟3小时", "200分钟"),
    ("3小时2小时", "5小时"),
    ("十成本", "100%"),
    ("八十公里", "80km/h"),
    ("14℃", "14件"),
    ("14℃", "14°F"),
    ("14℃", "The water warmed to 14 degrees."),
    ("45天", "1.5个月"),
    ("30米", "30㎡"),
    ("19升", "19千克"),
    ("37个百分点", "三成七"),
    ("2小时30秒", "150分钟"),
    ("十五分钟", "15公里/小时"),
])
def test_nearby_spellings_do_not_conflate_unrelated_dimensions(left, right):
    assert not proposition(left).amounts & proposition(right).amounts


@pytest.mark.parametrize("left,right", [
    ("Our desk examined company records.", "Reporters checked agency manifests."),
    ("Our team inspected the municipal office records.", "Our bureau reviewed the agency's logs."),
    ("We interviewed local officials.", "Our reporter spoke with company staff."),
    ("We interviewed staff who were available.", "Our reporter spoke with local officials about the news."),
    ("Our desk examined some records.", "Our newsroom checked the available documents."),
    ("Our desk phoned a spokesperson about the situation.", "We spoke to local officials about this event."),
    ("The team checked records and found nothing new.", "We reviewed files and found no additional information."),
    ("记者查阅了相关档案。", "本报核对了原始记录。"),
    ("记者走访相关部门。", "我们采访了当地居民。"),
    ("本报记者在现场看到情况。", "工作人员向本台讲述了情况。"),
    ("记者查阅资料，发现上述情况属实。", "我们核对记录，核实了有关说法。"),
])
def test_reporting_boilerplate_is_not_a_second_source(left, right):
    public = "At noon the boat carried 74 crates. The crossing lasted 26 minutes with 38 passengers. "
    claim = proposition("A ferry resumed.")
    a, b = [fingerprint(public + suffix, claim) for suffix in (left, right)]
    assert not separate_observations(a, b)
    rows = [{"source_id": k, "id": k, "quote_or_paraphrase": public + phrase}
            for k, phrase in zip("ab", (left, right))]
    assert assess_source_independence(rows)["support_count"] == 1


@pytest.mark.parametrize("a,b", [
    ("We examined company records.", "We filmed a damaged van loaded with 33 parcels."),
    ("We counted 74 crates.", "We counted 74 crates."),
    ("Our reporter saw 74 crates.", "Our desk checked shipping records."),
])
def test_evidence_on_one_side_or_shared_counts_do_not_separate(a, b):
    claim = proposition("")
    assert not separate_observations(fingerprint(a, claim), fingerprint(b, claim))


def test_a_bag_of_four_untyped_numbers_is_not_enough():
    rows = [{"source_id": k, "id": k, "quote_or_paraphrase": t} for k, t in [
        ("a", "A workshop bought 37 wheels plus 56 axles plus 79 pumps plus 42 bolts."),
        ("b", "The guide listed 42 districts near 79 riverside farms from 56 counties over 37 seasons."),
    ]]
    assert assess_source_independence(rows)["family_count"] == 2


def test_omission_of_a_temperature_scale_is_not_a_new_observation():
    a = fingerprint("Our desk examined a log. The audited store warmed to 17 degrees.", proposition(""))
    b = fingerprint("We checked the service log with a high of 17°C.", proposition(""))
    assert a.amounts != b.amounts
    assert a.observations and b.observations and not separate_observations(a, b)
