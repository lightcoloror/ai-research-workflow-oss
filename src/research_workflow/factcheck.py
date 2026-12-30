from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

from .citation_guard import citation_conflicts, citation_index
from .models import Claim, Evidence, Source, Verdict
from .source_independence import assess_source_independence
from .store import stable_id


SUPPORT_SCORE = 0.55

HIGH_RISK_PATTERNS = [
    r"\b\d{4}\b",
    r"\b\d+(\.\d+)?\s?%",
    r"\b(version|release|benchmark|cost|price|legal|medical|financial|safety)\b",
    r"(版本|发布|维护|停止|离线|价格|成本|法律|医学|金融|安全|审查)",
]

STOPWORDS = {
    "the",
    "and",
    "or",
    "to",
    "of",
    "in",
    "a",
    "is",
    "are",
    "for",
    "with",
    "that",
    "this",
    "can",
    "one",
    "一个",
    "可以",
    "以及",
    "但是",
    "因为",
    "如果",
    "这个",
    "相关",
}


def extract_atomic_claims(text: str) -> list[Claim]:
    cleaned = _strip_markdown_noise(text)
    candidates = re.split(r"(?<=[。！？.!?])\s+|\n+", cleaned)
    claims: list[Claim] = []
    for candidate in candidates:
        sentence = candidate.strip(" -\t\r\n")
        if not sentence or len(sentence) < 12:
            continue
        if _looks_like_heading(sentence):
            continue
        parts = _split_compound_claim(sentence)
        for part in parts:
            part = part.strip(" -;；,，")
            if _is_checkable_claim(part):
                risk = "high" if any(re.search(pattern, part, flags=re.I) for pattern in HIGH_RISK_PATTERNS) else "normal"
                claims.append(
                    Claim(
                        id=stable_id(part, prefix="cl_"),
                        text=part,
                        risk_level=risk,
                    )
                )
    return _dedupe_claims(claims)


def verify_claims(
    claims: list[Claim],
    evidence: list[Evidence],
    *,
    min_score: float = 0.18,
    high_risk_min_sources: int = 2,
    sources: Iterable[Source | dict] | None = None,
) -> list[Claim]:
    source_index = None
    if sources is not None:
        source_index, ambiguous = citation_index(
            source.to_dict() if isinstance(source, Source) else source for source in sources
        )
        for sid in ambiguous:
            source_index.pop(sid)
    verified: list[Claim] = []
    for claim in claims:
        claim.citation_conflicts = []
        scored = sorted(
            ((_similarity(claim.text, ev.quote_or_paraphrase), ev) for ev in evidence),
            key=lambda item: item[0],
            reverse=True,
        )
        relevant = [(score, ev) for score, ev in scored if score >= min_score]
        if not relevant:
            claim.verdict = Verdict.NOT_FOUND
            claim.confidence = 0.0
            claim.evidence_ids = []
        else:
            best_score = relevant[0][0]
            cited = relevant[:3]
            claim.confidence = min(0.95, round(best_score, 2))
            claim.verdict = _infer_verdict(claim.text, [ev.quote_or_paraphrase for _, ev in cited], best_score)
            if claim.verdict == Verdict.SUPPORTED:
                # A weak lexical hit cannot validate a stronger hit or count as
                # another independent source. Keep contested IDs for review.
                cited = [(score, ev) for score, ev in cited if score >= SUPPORT_SCORE]
                for score, ev in scored:
                    if ev.support_direction != Verdict.CONTRADICTED or (score, ev) in cited:
                        continue
                    if score >= SUPPORT_SCORE or _matches_counter_subject(claim, ev):
                        # A different reported number can depress the lexical
                        # score. Keep the refutation for review, never support.
                        cited = cited[:2] + [(score, ev)]
                        break
                claim.citation_conflicts = citation_conflicts(claim.text, (ev.to_dict() for _, ev in cited))
                too_few_sources = False
                if claim.risk_level == "high":
                    # A flood of mirrors must not crowd a fourth, original record
                    # out of the three available citation slots.
                    strong = [(score, ev) for score, ev in relevant if score >= SUPPORT_SCORE]
                    assessment = _lineage(claim.text, strong, source_index)
                    if strong != cited:
                        # A disputed record can score below SUPPORT_SCORE. Reserve
                        # its slot before distributing the remaining slots.
                        disputed = {row["evidence_id"] for row in claim.citation_conflicts}
                        pinned = [item for item in cited if item[1].id in disputed]
                        cited = _diverse_citations(strong, assessment["families"], pinned)
                        claim.citation_conflicts = citation_conflicts(claim.text, (ev.to_dict() for _, ev in cited))
                    # Never split a family merely because a linking article
                    # did not fit in the displayed citation slots.
                    too_few_sources = min(assessment["support_count"], len(cited)) < high_risk_min_sources
                if claim.citation_conflicts or too_few_sources:
                    claim.verdict = Verdict.PARTIAL
                    claim.confidence = min(claim.confidence, 0.54)
            claim.evidence_ids = [ev.id for _, ev in cited]
        verified.append(claim)
    return verified


def _strip_markdown_noise(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    lines: list[str] = []
    skip_section = False
    structural_sections = {
        "evidence table",
        "evidence notes",
        "source notes",
        "disputed or weak evidence",
        "not verified",
        "next search steps",
    }
    for line in text.splitlines():
        stripped = line.strip()
        heading = re.match(r"^#{1,6}\s+(.+)$", stripped)
        if heading:
            title = heading.group(1).strip().lower()
            skip_section = title in structural_sections
            if skip_section:
                continue
        if skip_section:
            continue
        if stripped.startswith("|"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _looks_like_heading(sentence: str) -> bool:
    return sentence.startswith("#") or (len(sentence) < 80 and sentence.endswith(":"))


def _split_compound_claim(sentence: str) -> list[str]:
    if len(sentence) < 140:
        return [sentence]
    return [p for p in re.split(r"[；;]|\s+and\s+|\s+but\s+", sentence) if p.strip()]


def _is_checkable_claim(text: str) -> bool:
    if "?" in text or "？" in text:
        return False
    factual_markers = [
        r"\b(is|are|was|were|has|have|supports|uses|used|released|published|offline)\b",
        r"\b(host|hosts|break|breaks|retrieve|retrieves|revise|revises|detect|detects|evaluate|evaluates)\b",
        r"\b(provide|provides|offer|offers|expose|exposes|return|returns|store|stores|allow|allows|help|helps)\b",
        r"\b(collect|collects|need|needs|start|starts|useful|can)\b",
        r"\b(mark|marks|rank|ranks|preserve|preserves|continue|continues|require|requires|collapse|collapses)\b",
        r"\b(should|must)\b",
        r"(是|为|有|支持|使用|发布|停止|离线|维护|聚合|来自|属于)",
        r"\b\d{4}\b",
        r"https?://",
    ]
    return any(re.search(pattern, text, flags=re.I) for pattern in factual_markers)


def _dedupe_claims(claims: Iterable[Claim]) -> list[Claim]:
    seen: set[str] = set()
    deduped: list[Claim] = []
    for claim in claims:
        key = claim.text.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(claim)
    return deduped


def _tokens(text: str) -> list[str]:
    lowered = text.lower()
    latin = re.findall(r"[a-z0-9][a-z0-9._-]+", lowered)
    cjk = re.findall(r"[\u4e00-\u9fff]{2,}", lowered)
    tokens = latin + cjk
    return [token for token in tokens if token not in STOPWORDS and len(token) > 1]


def _similarity(a: str, b: str) -> float:
    a_tokens = Counter(_tokens(a))
    b_tokens = Counter(_tokens(b))
    if not a_tokens or not b_tokens:
        return 0.0
    overlap = sum((a_tokens & b_tokens).values())
    return overlap / max(1, sum(a_tokens.values()))


def _infer_verdict(claim: str, evidence_texts: list[str], score: float) -> Verdict:
    joined = " ".join(evidence_texts).lower()
    claim_lower = claim.lower()
    contradiction_markers = ["no longer", "offline", "stopped", "停止", "离线", "不再", "并非"]
    stale_status_markers = ["still", "currently", "active", "best", "仍然", "目前", "活跃"]
    if any(marker in joined for marker in contradiction_markers) and any(marker in claim_lower for marker in stale_status_markers):
        if score >= 0.18:
            return Verdict.CONTRADICTED
    if any(marker in joined for marker in contradiction_markers) and not any(marker in claim_lower for marker in contradiction_markers):
        if score >= 0.35:
            return Verdict.CONTRADICTED
    if score >= SUPPORT_SCORE:
        return Verdict.SUPPORTED
    return Verdict.PARTIAL


def _matches_counter_subject(claim: Claim, ev: Evidence) -> bool:
    if ev.claim_relevance and ev.claim_relevance in {claim.text, claim.id}:
        return True
    # The lexical tokenizer treats a whole Han clause as one term. Recover
    # matching subjects across edits, excluding bare dates and short phrases.
    def pairs(text: str) -> set[str]:
        return {word[i:i + 2] for word in re.findall(r"[\u3400-\u9fff]{3,}", text)
                for i in range(len(word) - 1)}

    subject = pairs(claim.text)
    overlap = len(subject & pairs(ev.quote_or_paraphrase))
    return overlap >= 4 and overlap >= len(subject) / 2


def _lineage(text: str, cited: list[tuple[float, Evidence]], sources: dict | None) -> dict:
    rows = []
    for _, ev in cited:
        row = ev.to_dict()
        # Legacy Evidence defaults to NOT_FOUND until lexical verification.
        if ev.support_direction == Verdict.NOT_FOUND:
            row["support_direction"] = "supported"
        rows.append(row)
    return assess_source_independence(rows, sources, claim=text)


def _diverse_citations(
    strong: list[tuple[float, Evidence]], families: list[dict], pinned: list[tuple[float, Evidence]],
) -> list[tuple[float, Evidence]]:
    group = {sid: i for i, family in enumerate(families) for sid in family["source_ids"]}
    seen = {group.get(ev.source_id) for _, ev in pinned}
    chosen, rest = [], []
    for item in strong:
        if item in pinned:
            continue
        family = group.get(item[1].source_id)
        if family is None or family in seen:
            rest.append(item)
        else:
            chosen.append(item)
            seen.add(family)
    return (chosen + rest)[:3 - len(pinned)] + pinned
