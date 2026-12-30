"""Local, non-persistent features for comparing claim-bound news excerpts.

This is a conservative provenance heuristic. Nothing here scores the truth of a
claim. Keep text, quotes and measurements out of the returned audit records.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from .citation_guard import _CN_NUMBER, _DIGITS, _SMALL_NUMBERS, _han_number

# Reuse the citation reader's numeral parser, without relaxing its unit rules.
_HAN = re.compile(
    rf"百分之({_CN_NUMBER})|(?<![\d十百千万亿])({_CN_NUMBER})"
    r"(?=公里|千米|厘米|毫米|千克|公斤|分钟|小时|毫升|摄氏度|华氏度|平方?米|m2|°[cf]|km/h|l\b|"
    r"[米克升元次年天日月周秒分时度倍名箱班人场张个辆艘棵件册组把节票项台套份家页种条岁吨站只处笔位单盏道扇批趟间户座])"
)
_TENTHS = re.compile(
    r"(?<![\d零〇一二两三四五六七八九十百千万亿])(10|[一二两三四五六七八九十1-9])成"
    r"([零〇一二两三四五六七八九半0-9]?)(?![\d零〇一二两三四五六七八九十本品功员果为立套交不])"
)
_DURATION_PART = r"(\d{1,12}(?:\.\d{1,8})?)[ \t]*(天|小时|分钟|秒)"
_DURATION = re.compile(rf"(?<![\d.]){_DURATION_PART}(?:[ \t]*{_DURATION_PART}){{1,3}}")
_EN = dict(_SMALL_NUMBERS)
_EN.update({w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)})
_TENS = "|".join(k for k, v in _EN.items() if v >= 20)
_ONES = "|".join(k for k, v in _EN.items() if 0 < v < 10)
_SMALL = rf"(?:(?:{_TENS})(?:[- ](?:{_ONES}))?|{'|'.join(_SMALL_NUMBERS)})"
_WRITTEN = re.compile(rf"\b(?:(?:{_ONES}) hundred(?: (?:and )?{_SMALL})?|{_SMALL})\b(?!-(?:thousand|million)\b)")
_UNITS = {
    ("time", 1): "秒 s sec secs second seconds",
    ("time", 60): "分钟 min mins minute minutes",
    ("time", 3600): "小时 h hr hrs hour hours",
    ("time", 86400): "天 day days",
    ("length", 1): "米 m metre metres meter meters",
    ("length", Decimal("0.01")): "厘米 cm centimetre centimetres centimeter centimeters",
    ("length", Decimal("0.001")): "毫米 mm millimetre millimetres millimeter millimeters",
    ("length", 1000): "公里 千米 km kilometre kilometres kilometer kilometers",
    ("speed", 1): "km/h kph 公里/小时 公里每小时",
    ("area", 1): "平方米 平米 m2",
    ("volume", 1): "升 l liter liters litre litres",
    ("volume", Decimal("0.001")): "毫升 ml milliliter milliliters millilitre millilitres",
    ("temperature", 1): "摄氏度 °c",
    ("fahrenheit", 1): "华氏度 °f",
    ("unscaled_temperature", 1): "thermal_degree",
    ("mass", 1): "千克 公斤 kg kilo kilos kilogram kilograms",
    ("mass", 1000): "吨 t tonne tonnes",
    ("ratio", 1): "% percent",
    ("points", 1): "个百分点 percentage_point",
    ("money", 1): "元 yuan",
    ("money", 10000): "万元",
    ("mass", Decimal("0.001")): "克 g gram grams",
    ("count", 10000): "万",
    ("count", 100000000): "亿",
}
_UNIT = {token: key for key, names in _UNITS.items() for token in names.split()}
_AMOUNT = re.compile(r"(?<![\da-z])([+-]?\d{1,16}(?:\.\d{1,8})?)(?!\d)\s*("
                     + "|".join(sorted(_UNIT, key=len, reverse=True)) + r")?(?![a-z])")
_CALENDAR = re.compile(
    r"\b(?:19|20)\d\d[-/.]\d{1,2}(?:[-/.]\d{1,2})?\b|\d{1,2}:\d{2}|\d{1,4}[年月日号时]"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}\b"
)
_QUOTE = re.compile(r'["“「『‘]([^"”」』’\n]{8,400})["”」』’]')
_SENTENCE = re.compile(r"[。；;!！?？\n]+|\.(?!\d)")
_CLAUSE = re.compile(r"[,，:：]|\b(?:while|after|before|when|because|then|until|since|once|whereas|although)\b|\band\b(?=[^.;,!?]{0,40}\d)|随后|之后|导致|因此")
_WORD = re.compile(r"[a-z]{3,}|[\u3400-\u9fff]{2,}")
_NOISE = set((
    "the and for was are were this that these those than about have had has their from its into been "
    "with but through which they over more only still there then during after before when our his her "
    "report reported said say says reporter news according public told official local first last now "
    "also year month time day week new old where today once will each all another could would "
    "记者 本报 我们 本台 据悉 当地 表示 相关 目前 工作 人员 现场 之后 今年 由于 其中 通过 进行 发现 两个"
).split())
# Collapse close event terms once, including in the claim. A synonym must
# never add a second vote for the same word in the multi-clause test.
_EVENT_WORD = {
    "halted": "paused", "commuter": "passenger", "lingered": "waited",
    "steered": "guided", "quay": "pier", "berth": "dock",
    "抱死": "卡死", "滞水": "积水", "抢修": "维修",
}
# Coarse event classes describe relations and participants.
_EVENT_PATTERNS = {
    "+": r"增长|增加|上升|增至|提高|增派|加开|新增|\b(?:rose|grew|increased|raised|added|extra|warmed|climbed)\b",
    "-": r"下降|减少|下跌|降到|降至|缩短|降低|\b(?:fell|dropped|reduced|shrank|shortened|cut|down)\b",
    "people": r"工人|职工|员工|队员|人员|旅客|乘客|\b(?:people|staff|workers?|crew|employees?|visitors?|passengers?)\b",
    "cause": r"导致|由于|因此|原因|迫使|引发|\b(?:caused|forced|because|due to|led to|resulted)\b",
    "move": r"运到|送到|运回|移到|改到|转到|搬到|送回|运出|\b(?:moved|relocated|brought|transported|carried)\b",
    "cost": r"预算|投入|支出|造价|耗资|花费|\b(?:budget|spent|spending|expenditure|costs?)\b",
    "loss": r"损毁|损坏|变质|报废|\b(?:ruin|spoil|destroy)(?:ed|ing)\b",
}
_ACTIONS = {key: re.compile(pattern) for key, pattern in _EVENT_PATTERNS.items()}

# A first-person byline is insufficient. Look for acquisition of a record,
# a participant's account, or an observation, *and* compare the actual details.
_OBSERVED = re.compile(
    r"采访|专访|走访|受访|被访|访谈|告诉(?:我们|我|记者|本)|向本.{0,4}(?:讲述|出示|展示)|"
    r"实测|抽测|抽样|清点|蹲守|录下|拍到|拍下|跟拍|目击|实地|亲历|亲自|"
    r"(?:我[们]?|记者|本[报台刊社]|现场)[^。!?]{0,16}(?:记录|追踪|跟踪|观察|测量|询问|询价|体验|拍摄|见到|看到|数到|探访|电话联系)|"
    r"调取|查阅|查验|核查|核对|复核|翻查|抽查|比对|核算|取样|核验|测量|逐帧|"
    r"(?:取得|拿到|获得|收集|调阅|提供).{0,12}(?:数据|清单|凭证|单据|档案|记录|样本|日记|账册|票据|底稿)|"
    r"签收单|台账|原始记录|检测报告|流水|过磅单|登记簿|账本|预约单|底单|工时卡|日志|收据|发票|"
    r"\b(?:interview(?:ed|s)?|spoke (?:to|with)|told (?:me|us|our)|asked|by phone|phoned|showed our|"
    r"counted|surveyed|sampled|measured|timed|tally|weighed|filmed|recorded|photograph(?:ed|er|s)|"
    r"tracked|mapped|plotted|watched|captured|visited|observed|inspected|obtained|review(?:ed)?|examined|audited|"
    r"checked|our own|witnessed|ledger|manifest|invoices?|receipts?|stubs|duty log|raw data)\b"
)
_BYLINE = re.compile(r"本报记者|记者|本[报台刊社]|我们|现场|实地|独家|独立|专访|采访|报道|亲自|核实|"
                     r"\b(?:exclusive|exclusively|independent|independently|verified|reporting)\b")
_INTERVIEW = re.compile(
    r"采访|专访|走访|受访|被访|访谈|电话联系|告诉|讲述|\b(?:interview(?:ed|s)?|spoke|told|asked|by phone|phoned)\b"
)
_RECORD = re.compile(
    r"数据|清单|凭证|单据|档案|记录簿|账册|票据|底稿|台账|流水|日志|收据|发票|"
    r"\b(?:ledger|manifest|invoices?|receipts?|stubs|log|records?|raw data)\b"
)
# A bare statement about checking files or contacting people supplies no
# independent evidence. A qualitative account needs a finding, a described
# incident, or a specific interview subject in addition to the reporting verb.
_FINDING = re.compile(
    r"显示|发现|查出|找到|核实|时间是|取得|拿到|翻出|说|带我|讲述|告诉|"
    r"目击|见到|看到|听见|拍到|拍下|录下|跟拍|拍摄|记录了|"
    r"\b(?:found|revealed|shows?|showed|explain(?:ed|s)?|described|said|told|filmed|photographed|"
    r"captured|watched|plotted|witnessed|saw|recorded)\b"
)
_INTERVIEW_DETAIL = re.compile(r"\b(?:about|who|whose|as (?:he|she|they))\b")
_REPLY = re.compile(r"^\s*(?:(?:he|she|they) (?:said|explained|told us)\b|[他她]们?(?:说|表示|解释))")
_GENERIC = re.compile(
    r"情况|有关|相关|上述|说法|属实|人员|当地|工作|部门|居民|资料|原始|档案|记录|记者|我们|独家|独立|"
    r"\b(?:team|crew|office|staff|agency|desk|bureau|newsroom|reporters?|local|public|officials?|"
    r"company|available|documents?|files?|records?|manifests?|logs?|sources?|information|"
    r"spokesperson|situation|event|nothing|additional)\b"
)
# Local count roles survive translation or substitution of a noun. Never treat
# an untyped digit in a different clause as a role match.
_COUNT_ROLE = {
    "person": re.compile(r"名|位|人|乘客|旅客|(?:people|persons?|passengers?|visitors?|staff|workers?|"
                         r"employees?|travell?ers?|residents?|volunteers?|tourists?|hikers?|students?)\b"),
    "vehicle": re.compile(r"辆|台.{0,3}(?:车|巴士)|(?:vehicles?|cars?|vans?|trucks?|buses|bus|coaches|coach)\b"),
    "item": re.compile(r"件|份|张|册|(?:items?|copies|pieces|tickets?|entries|parcels?)\b"),
}
Quantity = tuple[str, Decimal]


def _english(match: re.Match[str]) -> str:
    value = 0
    for part in match[0].replace("-", " ").split():
        if part == "hundred":
            value *= 100
        else:
            value += _EN.get(part, 0)
    return str(value)


def _tenths(match: re.Match[str]) -> str:
    # 两成五 = 25%, not two separate counts. Keep words like 成本 lexical.
    whole, part = match[1], match[2] or "0"
    if whole in ("10", "十"):
        return "100%" if part in "0零〇" else match[0]
    if part == "半":
        part = "5"
    return f"{_DIGITS.get(whole, whole)}{_DIGITS.get(part, part)}%"


def _duration(match: re.Match[str]) -> str:
    # Fold adjacent, descending components only. Do not join an unrelated
    # duration across punctuation, a newline, or a second use of the same unit.
    total, previous = Decimal(0), None
    for value, unit in re.findall(_DURATION_PART, match[0]):
        scale = _UNIT[unit][1]
        if previous is not None and scale >= previous:
            return match[0]
        total += Decimal(value) * scale
        previous = scale
    return f"{total:f}秒"


def _normalize_numbers(text: str) -> str:
    # NFKC gives the same spelling to ㎡/m² and ℃/°C at both public entrypoints.
    text = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    # Separate unit prefixes from written numbers (千克 starts with a numeral).
    text = text.replace("千克", "公斤").replace("千米", "公里")
    text = re.sub(r"\bpercentage points?\b", "percentage_point", text)
    text = re.sub(r"\bdegrees? celsius\b", "°c", text)
    text = re.sub(r"\bdegrees? fahrenheit\b", "°f", text)
    text = re.sub(r"\bsquare (?:metres?|meters?)\b", "m2", text)
    text = _WRITTEN.sub(_english, _HAN.sub(_han_number, _TENTHS.sub(_tenths, text)))
    text = re.sub(r"(?:零下|负)\s*(?=\d+(?:\.\d+)?\s*(?:摄氏度|华氏度|°[cf]))", "-", text)
    # Unlabelled degrees in a thermal context carry weaker evidence than °C.
    # Never infer an actual scale, or turn a geometric angle into temperature.
    text = re.sub(r"\b((?:warmed|heated|cooled|temperature) (?:to |by |of )?[+-]?\d+(?:\.\d+)?) degrees?\b"
                  r"(?!\s*[cf]\b)", r"\1 thermal_degree", text)
    text = re.sub(r"(?<![\d.])(\d{1,12}(?:\.\d{1,8})?) (thousand|million)\b",
                  lambda m: format(Decimal(m[1]) * (1000 if m[2] == "thousand" else 1000000), "f"), text)
    text = re.sub(r"(?:每小时|时速)\s*(\d{1,12}(?:\.\d+)?)\s*公里", r"\1公里/小时", text)
    text = re.sub(r"(?<=\d)个半小时", ".5小时", text)
    text = re.sub(r"(?<=\d)个小时", "小时", text)
    text = _DURATION.sub(_duration, text.replace("半小时", "30分钟"))
    text = re.sub(r"\b(?:an?|(\d{1,12})) hours? and (\d{1,12}) minutes?\b",
                  lambda m: f"{60 * int(m[1] or 1) + int(m[2])} minutes", text)
    # An explicit comparison can elide a repeated unit. Do not propagate
    # units into an unrelated clause or an already typed second quantity.
    text = re.sub(r"\b(\d+) (minutes?|hours?|days?|percent)\b([^.;!?]{0,48}?\b(?:versus|vs|compared (?:with|to)) )"
                  r"(\d+)(?= previously\b| earlier\b|[.;,!?\n]|$)", r"\1 \2\3\4 \2", text)
    text = re.sub(r"\bfrom (\d+) to (\d+) (minutes?|hours?|days?|percent)\b", r"from \1 \3 to \2 \3", text)
    text = re.sub(r"\b(minutes?|hours?) (\d+)\b", r"\2 \1", text)
    return _CALENDAR.sub(" ", text)


def _quantities(text: str) -> frozenset[Quantity]:
    found = set()
    for match in _AMOUNT.finditer(text):
        number, raw = match.groups()
        kind, scale = _UNIT.get(raw, ("count", 1))
        value = Decimal(number)
        if kind == "count" and scale == 1 and (value in (0, 1) or 1900 <= value <= 2099):
            continue
        found.add((kind, value * scale))
    return frozenset(found)


def _roles(text: str, amounts: frozenset[Quantity]) -> frozenset[tuple[Quantity, str]]:
    roles = set()
    for match in _AMOUNT.finditer(text):
        key = ("count", Decimal(match[1]))
        if not match[2] and key in amounts:
            noun = text[match.end():match.end() + 24].lstrip()
            for name, pattern in _COUNT_ROLE.items():
                if pattern.match(noun):
                    roles.add((key, name))
    return frozenset(roles)


def _terms(text: str) -> frozenset[str]:
    words = set()
    for word in _WORD.findall(text):
        if word in _UNIT or word in _NOISE:
            continue
        if word.isascii():
            words.add(word.removesuffix("s") if len(word) > 4 else word)
        else:
            words.update(word[i:i + 2] for i in range(len(word) - 1))
    return frozenset(_EVENT_WORD.get(w, w) for w in words - _NOISE)


@dataclass(frozen=True)
class Detail:
    terms: frozenset[str]
    amounts: frozenset[Quantity]


@dataclass(frozen=True)
class Observation(Detail):
    channel: str
    quotes: frozenset[str]


@dataclass(frozen=True)
class Report(Detail):
    observations: tuple[Observation, ...]
    quotes: frozenset[str]


@dataclass(frozen=True)
class Fingerprint(Report):
    clauses: tuple[Detail, ...]
    roles: frozenset[tuple[Quantity, str]]
    actions: frozenset[str]


def report_details(cards: list[Fingerprint]) -> Report:
    """A report's own details may be split over multiple admitted cards."""
    if len(cards) == 1:
        return cards[0]
    return Report(
        frozenset().union(*(c.terms for c in cards)),
        frozenset().union(*(c.amounts for c in cards)),
        tuple(o for c in cards for o in c.observations),
        frozenset().union(*(c.quotes for c in cards)),
    )


def fingerprint(text: str, claim: Detail) -> Fingerprint:
    # A repeated quote is one signal. Do not count its words or quantities again.
    text = text.replace("\0", " ")
    quotes = ["".join(c for c in q if c.isalnum()) if len(_terms(q) - claim.terms) >= 3 else ""
              for q in _QUOTE.findall(text)]
    pending = iter(quotes)

    def mark_quote(match: re.Match[str]) -> str:
        # Keep a sentence boundary inside a closing quote. Otherwise a
        # public slogan could get attached to the next reporter's interview.
        return "\0。" if match[1].rstrip().endswith(tuple("。！？.!?")) else "\0"

    body = _normalize_numbers(_QUOTE.sub(mark_quote, text))
    clauses, observations = [], []
    interview = False
    for sentence in _SENTENCE.split(body):
        spoken = frozenset(next(pending) for _ in range(sentence.count("\0"))) - {""}
        # Count an explicitly attributed answer directly after the contact.
        # Do not attach arbitrary background paragraphs to an interview.
        reply = interview and _REPLY.match(sentence)
        reported = _OBSERVED.search(sentence)
        interview = bool(reported and _INTERVIEW.search(sentence))
        if reply or reported:
            channel = "interview" if interview or reply else "record" if _RECORD.search(sentence) else "field"
            observed = _BYLINE.sub(" ", sentence)
            measured = _quantities(observed) - claim.amounts
            if measured or spoken or _has_finding(sentence, channel, claim):
                observations.append(Observation(_terms(observed) - claim.terms, measured, channel, spoken))
        for part in _CLAUSE.split(sentence):
            words = _terms(part) - claim.terms
            numbers = _quantities(part) - claim.amounts
            if words or numbers:
                clauses.append(Detail(words, numbers))
    amounts = frozenset().union(*(c.amounts for c in clauses))
    return Fingerprint(
        frozenset().union(*(c.terms for c in clauses)), amounts,
        tuple(observations), frozenset(quotes) - {""}, tuple(clauses), _roles(body, amounts),
        frozenset(key for key, pattern in _ACTIONS.items() if pattern.search(body)),
    )


def proposition(text: str) -> Detail:
    normalized = _normalize_numbers(text)
    return Detail(_terms(normalized), _quantities(normalized))


def _has_finding(sentence: str, channel: str, claim: Detail) -> bool:
    if not (_FINDING.search(sentence) or (channel == "interview" and _INTERVIEW_DETAIL.search(sentence))):
        return False
    details = _GENERIC.sub(" ", _BYLINE.sub(" ", _FINDING.sub(" ", sentence)))
    details = _INTERVIEW_DETAIL.sub(" ", _INTERVIEW.sub(" ", _OBSERVED.sub(" ", details)))
    return len(_terms(details) - claim.terms) >= 2


def _uncertain_scale(left: frozenset[Quantity], right: frozenset[Quantity]) -> frozenset[Quantity]:
    # The same reading with an omitted scale can neither prove a new
    # observation nor independently establish reuse. °F and °C stay distinct.
    return frozenset((kind, x) for kind, x in left
                     if (kind in {"temperature", "fahrenheit"} and ("unscaled_temperature", x) in right)
                     or (kind == "unscaled_temperature" and (("temperature", x) in right or ("fahrenheit", x) in right)))


def _new_observation(a: Report, b: Report) -> bool:
    for detail in a.observations:
        novel = detail.terms - b.terms
        if detail.quotes & b.quotes:
            continue  # The same interview cannot supply a new witness.
        if novel and detail.channel == "interview" and detail.quotes - b.quotes:
            return True
        # A distinct measurement needs a subject. Without a new value require
        # a material part of the interview/record to be particular to this side.
        extra = detail.amounts - b.amounts
        if novel and len(detail.terms) >= 2 and extra - _uncertain_scale(extra, b.amounts):
            return True
        different_method = all(o.channel != detail.channel for o in b.observations)
        if not extra and (not detail.amounts or different_method) and len(novel) >= 2 and len(novel) * 2 >= len(detail.terms):
            return True
    return False


def separate_observations(a: Report, b: Report) -> bool:
    return bool(a.observations and b.observations and _new_observation(a, b) and _new_observation(b, a))


def _distributed(profile: Fingerprint, terms: frozenset[str], amounts: frozenset[Quantity]) -> bool:
    """Require different details in two clauses, independent of sentence order."""
    previous = None
    for clause in profile.clauses:
        common = (clause.terms & terms, clause.amounts & amounts)
        if any(common):
            if previous is not None and previous != common:
                return True
            previous = common
    return False


def reassigned(a: Fingerprint, b: Fingerprint) -> bool:
    # A bag of numbers cannot distinguish "34 accepted, 72 lost" from its
    # inverse. Veto if two distinct single-value contexts clearly trade values.
    values = a.amounts & b.amounts
    if len(values) < 2:
        return False

    def objects(p: Fingerprint) -> dict[str, set[Quantity]]:
        index: dict[str, set[Quantity]] = {}
        for c in p.clauses:
            if len(c.amounts) == 1 and c.amounts <= values:
                for word in c.terms:
                    index.setdefault(word, set()).update(c.amounts)
        return index

    left, right = objects(a), objects(b)
    displaced = set()
    for word in left.keys() & right.keys():
        if len(left[word]) == len(right[word]) == 1 and left[word] != right[word]:
            displaced.update(left[word])
    return len(displaced) >= 2


def shared_facts(a: Fingerprint, b: Fingerprint) -> str:
    """Return only the strongest matching reason, never a raw fingerprint."""
    values = a.amounts & b.amounts
    words = a.terms & b.terms
    if a.quotes & b.quotes and (values or len(words) >= 2):
        return "shared_quote_and_detail"
    if values and len(a.actions & b.actions) >= 2:
        weak = _uncertain_scale(a.amounts, b.amounts)
        if (weak and _distributed(a, words, values | weak)
                and _distributed(b, words, values | _uncertain_scale(b.amounts, a.amounts))):
            return "shared_quantities_and_context"
    if len(values) < 2 and len(words) < 4:
        return ""
    roles = a.roles & b.roles
    if len({name for _, name in roles}) >= 2 and len({amount for amount, _ in roles}) >= 2:
        return "shared_quantity_roles"
    if len(values) >= 3 and roles and any(kind != "count" for kind, _ in values):
        return "shared_quantity_structure"
    # Four distinct, compatible details including measurements can be packed
    # into one clause. Unlabelled number bags still need contextual agreement.
    if len(values) >= 4 and sum(kind != "count" for kind, _ in values) >= 2:
        return "shared_quantity_structure"
    if not (_distributed(a, words, values) and _distributed(b, words, values)):
        return ""
    if len(values) >= 2:
        # Three non-calendar details with compatible units across clauses,
        # or a smaller tuple corroborated by shared context and a typed value.
        measured = any(kind != "count" for kind, _ in values)
        if len(values) >= 3 and (measured or words or a.actions & b.actions):
            return "shared_quantity_structure"
        if (measured and (words or a.actions & b.actions)) or len(words) >= 4:
            return "shared_quantities_and_context"
    # For prose without quantities, align local relations: the same pair of
    # non-claim details must occur together as well as recurring elsewhere.
    if len(words) >= 4:
        # Identical boilerplate already has a separate text-reuse test.
        # Do not count its subphrases again as multiple paraphrased events.
        repeated = set(a.clauses).intersection(b.clauses)
        words = words.difference(*(c.terms for c in repeated))
        if len(words) < 4:
            return ""
        linked = [c.terms & words for c in a.clauses if len(c.terms & words) >= 2]
        for clause in b.clauses:
            shared = clause.terms & words
            if len(shared) >= 2 and any(len(shared & relation) >= 2 for relation in linked):
                return "shared_event_structure"
    return ""
