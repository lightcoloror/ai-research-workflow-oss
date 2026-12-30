"""Offline citation review for short factual claims.

Only vetoes support. A clear comparison is not a proof of entailment or of
quotation provenance. Keep the comparison local to one cited proposition.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from decimal import Decimal
import re
from typing import Any
import unicodedata


_DIGITS = {c: n for n, c in enumerate("零一二三四五六七八九")} | {"两": 2, "〇": 0}
_PLACES = {"十": 10, "百": 100, "千": 1000, "万": 10000, "亿": 100000000}
_CN_NUMBER = r"[零〇一二两三四五六七八九十百千万亿]{1,16}(?:点[零〇一二三四五六七八九]{1,16})?"
# Require a classifier so names, weekdays and phrases like 一旦 stay lexical.
_MEASURE = (
    r"个百分点|百分比|%|公里|千米|厘米|毫米|公顷|分钟|小时|千克|毫升|万元|亿元|万|亿|"
    r"[米克升元次年天日月周秒分时度倍成本名箱班人场张个辆艘棵件册组把节票项台套份家页种条点岁吨站只]|"
    r"°[cf]|(?:percentage points?|percent|km|cm|mm|kg|mg|ml|g|m|hours?|minutes?|seconds?|days?|weeks?|years?)\b"
)
_CN_QUANTITY = re.compile(rf"百分之({_CN_NUMBER})|(?<![\d十百千万亿])({_CN_NUMBER})(?={_MEASURE}|至|到)")
_AMOUNT = re.compile(rf"(?<!\d)([+-]?\d+(?:\.\d+)?)\s*({_MEASURE})?")
_TOKEN = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+(?:\.\d+)?|[\u3400-\u9fff]|[<>%≤≥]")
# Explicit equivalents, applied before counting negations. For example,
# 'no more than' expresses a bound rather than negating the predicate.
_EQUIVALENTS = {
    "至少为": "至少", "不少于": "至少", "不低于": "至少", "不小于": "至少",
    "不超过": "至多", "不高于": "至多", "不多于": "至多", "最多": "至多",
    "大于": "超过", "高于": "超过", "不到": "低于", "少于": "低于", "小于": "低于",
    "不仅": "", "不但": "",
    "没有": "未", "还未": "尚未", "严禁": "禁止", "准许": "允许", "许可": "允许",
    "不允许": "禁止", "不可以": "禁止", "不得": "禁止", "获准": "允许",
    "仅有": "仅", "只有": "仅", "只在": "仅在",
    "可以": "可", "每日": "每天", "增长": "增加", "提高": "增加", "上升": "增加",
    "升高": "增加", "上调": "增加", "减少": "下降", "下调": "下降", "降低": "下降",
    "下跌": "下降", "上涨": "增加", "并没有": "未", "并未": "未",
}
_ZH_EQ = re.compile("|".join(sorted(_EQUIVALENTS, key=len, reverse=True)))
_EN_EQ = {
    "no more than": "at most", "up to": "at most", "no less than": "at least",
    "not less than": "at least", "not more than": "at most",
    "a maximum of": "at most", "a minimum of": "at least",
    "rose": "increased", "grew": "increased", "fell": "decreased", "dropped": "decreased",
    "cannot": "can not", "but only": "only", "if no": "without",
    "supports": "support", "no fewer than": "at least", "not only": "",
}
_EN_WORDS = re.compile(r"\b(?:" + "|".join(_EN_EQ) + r")\b")
_SMALL_NUMBERS = {
    word: value for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_EN_NUMBER = re.compile(r"\b(?:" + "|".join(_SMALL_NUMBERS) + r")\b(?![- ](?:hundred|thousand|million)\b)")
_SYMBOLS = re.compile(r"<=|>=|≤|≥|<|>")
_ZH_BOUNDS = {"≤": "至多", "<=": "至多", "≥": "至少", ">=": "至少", "<": "低于", ">": "超过"}
_EN_BOUNDS = {"≤": "at most", "<=": "at most", "≥": "at least", ">=": "at least",
              "<": "less than", ">": "more than"}
_FAILURE = r"(?:fail(?:s|ed|ing|ure)?|unable)\s+to"
_NEGATIVE = re.compile(
    r"不(?!仅|但|论|管)|未(?!来)|禁止|并非|否认|拒绝|无法|无需|无权|无效|无证据|从没|缺乏|免收|暂停|停止|取消|关闭|撤回|撤销|"
    r"\b(?:not(?! only\b)|never|unlikely|hardly|no|without|neither|none|denied|denies|bans?|banned|forbid(?:s|den)?|"
    r"prohibit(?:s|ed)?|reject(?:s|ed)?|disabl(?:e[sd]?|ing)|clos(?:e[sd]?|ing)|"
    rf"{_FAILURE})\b"
)
_BOUND = re.compile(r"至少|至多|超过|低于|[<>]=?|[≤≥]|\b(?:at most|at least|less than|more than|under|over)\b")
_UP = re.compile(
    r"增加|升至|升到|上扬|升幅|延长|领先|多了|多伸|贵|"
    r"\b(?:increas(?:e[sd]?|ing)|ris(?:e[sn]?|ing)|higher|more|gained|led|longer|above)\b"
)
_DOWN = re.compile(
    r"下降|降至|降到|下滑|降幅|缩短|落后|少了|少伸|便宜|"
    r"\b(?:decreas(?:e[sd]?|ing)|fall(?:s|ing)?|lower|less|lost|trailed|shorter|below)\b"
)
_ZH_EXCLUSION = r"(?:不|未)(?:适用|涵盖|覆盖|包括|包含|含|计入|涉及)|未经审计"
_EN_EXCLUSION = (
    r"\b(?:exclud(?:e[sd]?|ing)|exempt(?:ed)?|not (?:applicable|eligible|valid|covered|included|apply|cover|include))\b"
)
_SCOPE = re.compile(
    rf"{_ZH_EXCLUSION}|{_EN_EXCLUSION}|"
    r"仅|限于|限(?!制)|除非|除外|例外|除.{1,12}外|如果|若|只要|前提[是为]|必须|可能|有望|或许|大约|(?<!预)约(?=\d)|"
    r"部分|某些|所有|全部|普遍|总是|从未|至少|至多|尚未|无需|须|初步|预计|期间|经.{0,8}(?:批准|通过)|更正|"
    r"\b(?:provided that|subject to|on (?:weekdays?|weekends?|[a-z]+days?)|correction)\b|"
    r"\b(?:only|unless|except|if|when|during|before|after|until|some|all|every|always|"
    r"might|may|must|approximately|about|estimated|possibly)\b"
)
# Shared by clause splitting and excerpt checks. A detached suffix may
# still start with its separator. Do not absorb an unrelated observation
# merely because its own subject is followed by a negative predicate.
_CAVEAT = re.compile(
    r"^[,;:\s(—-]*(?:但|不过|除非|然而|仅|只适用|前提|限于|此(?:结果|结论)|该(?:数据|结论|结果)|"
    r"(?:以上|上述|前述|本|该|此).{0,10}(?:仅|只限|限于|撤回|更正)|"
    r"更正|实际|事实上|后经|随后撤|并非|[^,。.!?]{0,18}(?:除外|不适用|例外)|"
    rf"[\u3400-\u9fff]{{0,18}}(?:{_ZH_EXCLUSION})|"
    rf"(?:[a-z]+(?:-[a-z]+)*[ ,]+){{0,8}}{_EN_EXCLUSION}|"
    rf"(?:and )?(?:(?:this|it|that) )?(?:{_FAILURE}|(?:(?:does|do|did|is|are|was|were|can) )?not)\b|"
    r"but\b|however\b|unless\b|except\b|only\b|this (?:applies|holds)\b|correction\b)"
)
_PREFACE = re.compile(
    r"^(?:(?:本|该).{0,10})?(?:仅限|仅适用|限定条件|适用范围|适用对象|前提[是为]|"
    r"for [a-z ]{1,32} only\b|this (?:offer|rule) only applies\b)"
)
_SENTENCE = re.compile(r"[。！？!?；;\n]+|\.(?!\d)")
_ROLE = re.compile(r"给|向|比|被|把|由|领先|落后|追逐|击败|资助|\b(?:gave|sent|led|trailed|outperform(?:s|ed|ing)?|than|by|to|from)\b")
_IRREGULAR_PARTICIPLES = {"beaten": {"beat", "beats"}, "given": {"give", "gives", "gave"},
                          "sent": {"send", "sends", "sent"}, "led": {"lead", "leads", "led"},
                          "written": {"write", "writes", "wrote"}, "made": {"make", "makes", "made"},
                          "taken": {"take", "takes", "took"}, "chosen": {"choose", "chooses", "chose"}}
_PASSIVE = re.compile(
    r"([a-z' -]+?) (?:(?:is|are|was|were|been)|(?:has|have|had) been) "
    r"([a-z]+ed|" + "|".join(_IRREGULAR_PARTICIPLES) + r") by ([a-z' -]+)"
)
_YEAR_PREFIX = re.compile(r"^(?:in (?:19|20)\d{2}(?:,\s*|\s+)|(?:19|20)\d{2}年[, ]*)")
_DISCOURSE_ASIDE = re.compile(r"(?:this|that|it) is not surprising\b")
_FILLER = {"了", "的", "在", "该", "the", "a", "an"}


def _han_number(match: re.Match[str]) -> str:
    whole, _, fraction = (match[1] or match[2]).partition("点")
    total = part = 0
    digit = None
    for char in whole:
        if char in _DIGITS:
            digit = (digit or 0) * 10 + _DIGITS[char]
            continue
        place = _PLACES[char]
        if place >= 10000:
            total += (part + (digit or 0)) * place
            part = 0
        else:
            part += (1 if digit is None else digit) * place
        digit = None
    result = str(total + part + (digit or 0))
    if fraction:
        result += "." + "".join(str(_DIGITS[c]) for c in fraction)
    return result + ("%" if match[1] else "")


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("−", "-").replace("’", "'")
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"(?<!\d)\d+\.\d+", lambda m: m[0].rstrip("0").rstrip("."), text)
    text = re.sub(r"\bwithout (?:needing |requiring )?(?:an? )?(?:online service|internet connection)\b",
                  "offline", text)
    text = re.sub(r"该(?:数据|结果|结论)(?=[仅只]适用)", "", text)
    text = re.sub(r"(?<=\d)-(?=\d)", "至", text)
    text = re.sub(r"\bcan['’]t\b", "can not", text)
    text = re.sub(r"n['’]t\b", " not", text)
    text = re.sub(r"百分之(\d+(?:\.\d+)?)", r"\1%", text)
    text = re.sub(r"星期(?=[一二三四五六日天])", "周", text)
    text = _CN_QUANTITY.sub(_han_number, text)
    text = _EN_NUMBER.sub(lambda m: str(_SMALL_NUMBERS[m[0]]), text)
    text = re.sub(r"共有(?=\s*\d)", "共", text)
    text = re.sub(r"是(?=\s*\d)", "为", text)
    if _SYMBOLS.search(text):
        bounds = _ZH_BOUNDS if re.search(r"[\u3400-\u9fff]", text) else _EN_BOUNDS
        text = _SYMBOLS.sub(lambda m: " " + bounds[m[0]] + " ", text)
    text = _ZH_EQ.sub(lambda m: _EQUIVALENTS[m[0]], text)
    text = re.sub(r"(?<!\d)只(?!要)", "仅", text)
    text = _EN_WORDS.sub(lambda m: _EN_EQ[m[0]], text)
    text = re.sub(r"\b(increased|decreased) (?=\d)", r"\1 by ", text)
    return text.strip(" \t\n\"'“”‘’。.!！")


def _terms(text: str) -> list[str]:
    return [word for word in _TOKEN.findall(text) if word not in _FILLER]


def _amounts(text: str) -> list[tuple[Decimal, str]]:
    amounts = []
    for value, unit in _AMOUNT.findall(text):
        unit = {"percent": "%", "percentage points": "个百分点", "percentage point": "个百分点"}.get(unit, unit)
        amounts.append((Decimal(value), unit))
    return amounts


def _passages(text: str) -> Iterable[str]:
    """Keep qualifications attached. Split parallel observations with shared scope."""
    sentences: list[str] = []
    preface = False
    for part in _SENTENCE.split(text):
        part = part.strip()
        if not part:
            continue
        if sentences and (preface or (_CAVEAT.match(part) and not _DISCOURSE_ASIDE.fullmatch(part))):
            sentences[-1] += ", " + part
        else:
            sentences.append(part)
        preface = bool(_PREFACE.match(part) or part.endswith((":", "：")))
    for sentence in sentences:
        parts = re.split(r",\s*|\s+and\s+", sentence)
        if len(parts) >= 2:
            first, last = parts[-2:]
            shared = ", ".join(parts[:-2])
            # A leading calendar date qualifies the count that follows it.
            # Splitting here would drop the date from the best matching clause.
            date_prefix = re.fullmatch(r"(?:\d{4}年)?(?:\d{1,2}月)?\d{1,2}[日号]", first.strip())
            if (not date_prefix and not _YEAR_PREFIX.match(first + ",") and not _PREFACE.match(sentence)
                    and not any(_CAVEAT.match(", ".join(parts[i:])) for i in range(1, len(parts)))
                    and _AMOUNT.search(first)
                    and (_AMOUNT.search(last) or _NEGATIVE.search(last))
                    and not (first.endswith(("时", "后", "前", "内")) or re.match(r"^(?:若|如果|if\b)", first))):
                for clause in (first, last):
                    yield f"{shared}, {clause}" if shared else clause
                continue
        yield sentence


def locate_quote_span(
    source: str, quote: str, *, span: Mapping[str, int] | None = None,
) -> dict[str, int] | None:
    """Locate a unique literal quote, or check a supplied [start, end) in code points.

    Coordinates refer to the unmodified source string. Never trim, normalize,
    clamp a slice, or search elsewhere to repair an invalid supplied position.
    """
    if not isinstance(source, str) or not isinstance(quote, str) or not quote.strip():
        return None
    if span is None:
        start = source.find(quote)
        if start < 0 or start != source.rfind(quote):
            return None
        end = start + len(quote)
    else:
        if not isinstance(span, Mapping) or set(span) != {"start", "end"}:
            return None
        start, end = span["start"], span["end"]
        if type(start) is not int or type(end) is not int:
            return None
        if not 0 <= start < end <= len(source) or end - start != len(quote) or source[start:end] != quote:
            return None
    return {"start": start, "end": end}


def detached_context(body: str, excerpt: str) -> bool:
    """An extracted sentence may have lost a restriction from its own paragraph."""
    if body == excerpt or not body:
        return False
    span = locate_quote_span(body, excerpt)
    if span is None:
        # A stitched or ambiguous excerpt needs the original location reviewed.
        return True
    start, end = span["start"], span["end"]
    prefix = _normalize(body[max(0, start - 240):start])
    suffix = _normalize(body[end:end + 240])
    previous = _SENTENCE.split(prefix)[-1].strip()
    following = _SENTENCE.split(suffix, maxsplit=1)[0].strip()
    return bool(_PREFACE.match(previous) or
                (_CAVEAT.match(suffix) and not _DISCOURSE_ASIDE.fullmatch(following)))


def _closest(claim: str, quote: str) -> str:
    # Bind a quantity to the best lexical subject, not to whichever sentence
    # contains the requested number. Avoid quadratic substring matching.
    terms = Counter(t for t in _terms(claim) if not t[0].isdigit())
    amounts = _amounts(claim)

    def rank(part: str) -> tuple[float, bool]:
        words = Counter(t for t in _terms(part) if not t[0].isdigit())
        return (sum((terms & words).values()) / max(1, terms.total() + words.total()),
                _amounts(part) == amounts)

    return max(_passages(quote), key=rank, default="")


def _negative_polarity(text: str) -> bool:
    # Independent negative predicates must not cancel each other out.
    clauses = re.split(r"\s+(?:and|but)\s+|[;；]", text)
    return any(len(_NEGATIVE.findall(clause)) % 2 for clause in clauses)


def _active_forms(participle: str) -> set[str]:
    if participle in _IRREGULAR_PARTICIPLES:
        return _IRREGULAR_PARTICIPLES[participle]
    stem = participle[:-2]
    forms = {participle, stem, stem + "s", stem + "e", stem + "es"}
    if stem.endswith("i"):
        forms.update({stem[:-1] + "y", stem[:-1] + "ies"})
    if len(stem) > 2 and stem[-1] == stem[-2]:
        forms.update({stem[:-1], stem[:-1] + "s"})
    return forms


def _context_change(claim: str, passage: str) -> str:
    """Detect a changed slot in an otherwise aligned proposition."""
    left, right = _terms(claim), _terms(passage)
    # Compare both participants before treating the passive auxiliary as extra words.
    for text, active in ((claim, right), (passage, left)):
        passive = _PASSIVE.fullmatch(text)
        if passive:
            patient, agent = _terms(passive[1]), _terms(passive[3])
            forms = _active_forms(passive[2])
            if any(active == agent + [verb] + patient for verb in forms):
                return ""
            if any(active == patient + [verb] + agent for verb in forms):
                return "role_reversal"
    a, b = Counter(left), Counter(right)
    common = (a & b).total()
    chinese = bool(re.search(r"[\u3400-\u9fff]", claim))
    if not common or (chinese and common == 1 and min(len(left), len(right)) >= 3):
        return "insufficient_alignment"
    if a == b:
        changed = [i for i, (x, y) in enumerate(zip(left, right)) if x != y]
        if changed and any(marker.search(claim) for marker in (_NEGATIVE, _UP, _DOWN)):
            # Opposing predicates can trade subjects without changing the bag of words.
            def clauses(text: str) -> Counter:
                return Counter(tuple(sorted(_terms(p))) for p in re.split(r"[,;；]|\band\b", text))

            first, second = clauses(claim), clauses(passage)
            if first.total() == second.total() > 1 and first != second:
                return "role_reversal"
        if changed and (_ROLE.search(claim) or (len(changed) == 2 and changed[1] > changed[0] + 1)):
            return "role_reversal"
        return ""
    added, omitted = (a - b).total(), (b - a).total()
    # Look for small slot edits in parallel phrasing, not arbitrary changes in vocabulary.
    near_match = max(added, omitted) <= (4 if chinese else 2)
    if common < min(len(left), len(right)) / 2:
        return ""
    changed_scope = set(_SCOPE.findall(claim)) ^ set(_SCOPE.findall(passage))
    if changed_scope and (near_match or changed_scope - {"when", "must"}):
        return "scope_changed"
    if near_match:
        if added and omitted:
            return "subject_or_context_changed"
        return "qualification_changed"
    return ""


def citation_risks(
    claim: str, quote: str, *, context: str | None = None, quote_span: Mapping[str, int] | None = None,
) -> tuple[str, ...]:
    """Return deterministic review codes. An optional enclosing excerpt must bind uniquely."""
    if not isinstance(claim, str) or not isinstance(quote, str) or not claim.strip() or not quote.strip():
        return ("missing_text",)
    if len(claim) > 4096 or len(quote) > 16384:
        return ("review_length",)
    if quote_span is not None and (
        context is None or locate_quote_span(context, quote, span=quote_span) is None
    ):
        return ("quote_span_mismatch",)
    if re.search(r"…|\.{3}|\[省略\]", quote):
        return ("truncated_context",)
    if context is not None:
        if not isinstance(context, str) or len(context) > 16384:
            return ("context_binding",)
        # Exact offsets do not waive the existing ambiguity and scope review.
        if locate_quote_span(context, quote) is None:
            return ("context_binding",)
        if context.strip() == quote.strip():
            context = None
    raw_quote = quote
    claim, quote = _normalize(claim), _normalize(quote)
    if not _terms(claim) or not _terms(quote):
        return ("missing_text",)
    if context is not None:
        # Never allow a different statement elsewhere in the context to
        # rescue a clipped citation or supply a missing number.
        surrounding = [p for p in _passages(_normalize(context)) if quote in p]
        if len(surrounding) == 1:
            quote = surrounding[0]
        elif not surrounding and _SENTENCE.search(quote):
            # The unique source match can cross passage boundaries. Keep
            # the original excerpt and check any adjacent qualification.
            if detached_context(context, raw_quote):
                return ("context_binding",)
        else:
            return ("context_binding",)
    if claim == quote:
        return ()
    passage = _closest(claim, quote)
    undated = _YEAR_PREFIX.sub("", passage)
    if undated == claim:
        passage = undated
    if not passage:
        return ("missing_text",)
    risks = []
    if _negative_polarity(claim) != _negative_polarity(passage):
        risks.append("polarity_reversal")
    if (_UP.search(claim) and _DOWN.search(passage)) or (_DOWN.search(claim) and _UP.search(passage)):
        risks.append("direction_reversal")
    if _BOUND.findall(claim) != _BOUND.findall(passage):
        risks.append("bound_changed")
    if _amounts(claim) != _amounts(passage):
        risks.append("quantity_or_unit_changed")
    change = _context_change(claim, passage)
    if change:
        risks.append(change)
    return tuple(risks)


def context_is_truncated(item: Mapping[str, Any]) -> bool:
    return any(item.get(key) for key in ("context_truncated", "context_left_truncated", "context_right_truncated"))


def citation_index(
    rows: Iterable[dict[str, Any]], keys: tuple[str, ...] = ("id",),
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Expose conflicting records rather than silently using the last matching ID."""
    index: dict[str, dict[str, Any]] = {}
    ambiguous: set[str] = set()
    for row in rows:
        for field in keys:
            key = str(row.get(field) or "")
            if key and index.setdefault(key, row) != row:
                ambiguous.add(key)
    return index, ambiguous


def citation_binding_errors(
    claim: Mapping[str, Any], row: Mapping[str, Any], evidence: Iterable[Mapping[str, Any]],
) -> list[str]:
    """A citation row must describe the claim and evidence it accompanies."""
    errors = []
    if row.get("claim_id") and claim.get("id") and row["claim_id"] != claim["id"]:
        errors.append("citation_claim_id_changed")
    label = row.get("claim") or row.get("text")
    if label and label != claim.get("text"):
        errors.append("citation_claim_text_changed")
    if row.get("evidence_ids") and claim.get("evidence_ids") and set(row["evidence_ids"]) != set(claim["evidence_ids"]):
        errors.append("citation_evidence_changed")
    expected = {item.get("source_id") for item in evidence if item.get("source_id")}
    if row.get("source_ids") and set(row["source_ids"]) != expected:
        errors.append("citation_source_changed")
    return errors


def citation_conflicts(
    claim: str, evidence: Iterable[Mapping[str, Any]], *, ambiguous_ids: Collection[str] = (),
) -> list[dict[str, Any]]:
    """Review every cited pair independently, retaining IDs without copying source text."""
    conflicts = []
    for item in evidence:
        quote = item.get("quote_or_paraphrase", item.get("quote", item.get("text", "")))
        if str(item.get("id")) in ambiguous_ids:
            reasons = ("ambiguous_evidence_id",)
        elif context_is_truncated(item):
            reasons = ("truncated_context",)
        elif (item.get("support_direction") or item.get("direction")) == "contradicted":
            reasons = ("contradicting_evidence",)
        else:
            reasons = citation_risks(claim, quote, context=item.get("quote_context"), quote_span=item.get("quote_span"))
        if reasons:
            conflicts.append({"evidence_id": item.get("id"), "reasons": list(reasons)})
    return conflicts
