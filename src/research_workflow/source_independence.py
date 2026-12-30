"""Claim-local provenance clustering. Distinct families are a ceiling on support.

Only use evidence already bound to the claim. The result never certifies truth,
original reporting, a reviewer, or an absence of undisclosed dependencies.
"""
from __future__ import annotations

import html
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import combinations
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from .citation_guard import citation_index, context_is_truncated
from .passage_fingerprint import (
    Detail, Fingerprint, Report, fingerprint, proposition, reassigned, report_details, separate_observations, shared_facts,
)

Row = Mapping[str, Any]
# Keep this allowlist narrow. In particular, a provider or publisher is not a document.
ORIGIN_FIELDS = (
    "original_url", "origin_url", "upstream_url", "canonical_url", "syndicated_from",
    "original_source_id", "origin_source_id", "parent_source_id", "upstream_source_id",
    "origin_id", "press_release_id", "dataset_id", "artifact_id", "artifact_sha256",
    "content_hash", "doi",
)
_CREDIT = re.compile(
    r"(?:转载自?|转引自?|转述|援引|引自|原文|来源|据|摘自|根据|出自|编译自|"
    r"\b(?:source|via|according to|quoting|citing|cites|adapted from|reprinted from|based on)\b)"
    r"[\s:：]*" r'(?:[《「“"]([^》」”"\n]{4,160})[》」”"]|(https?://[^\s<>\]）》」”"，。]+))',
    re.I,
)
# A dated/named notice can also be cited without quotation marks. Do not
# associate a bare publisher name or a common methods guide with a release.
_NAMED_RELEASE = re.compile(
    r"(?:据|来源|转述|引自|转载自?|援引|根据)[\s:：]*"
    r"([\u3400-\u9fffa-z0-9年月日 -]{3,60}?(?:快报|简报|通报|公报|通稿|新闻稿|周报|月报|年报|公告))"
    r"(?=[，,。:：、\s]|显示|指出|$)"
    r"|\b(?:source|via|according to|quoting|citing|cites|reprinted from|based on)\b[\s:]+(?:the\s+)?"
    r"([a-z0-9][a-z0-9 '&-]{2,80} (?:bulletin|press release|news release|circular|dispatch))\b", re.I,
)
_DOCUMENT_NUMBER = re.compile(
    r"(?<![\u3400-\u9fff])(?:据|转述|根据|援引|引自|文号)?([\u3400-\u9fff]{2,10})"
    r"[〔【\[(](\d{4})[〕】\])]第?(\d{1,8})号"
)
_METHOD = re.compile(
    r"(?:^|(?<=[。.!?；;\n]))\s*(?:per |under |according to |following |as required by |按|根据|依照|按照)"
    r"[^。；;\n.]{0,100}(?:standard|protocol|guideline|规范|规程|标准|指南)"
    r"[^。；;\n.]{0,160}[。；;\n.]", re.I,
)
_FILE = re.compile(
    r"(?:编号|文号|档案|案号|原始记录|通报|文件|底稿|报告|\b(?:file|docket|report|release|bulletin|record)\b)"
    r"[\s#：:]*([a-z]{2,12}[-_/]\d{3,12}(?:[-_/][a-z0-9]+)*)", re.I,
)
_NO_VALUE = {"unknown", "n/a", "none", "null", "not_checked", "undefined", "-"}


def _value(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    return "" if text.casefold() in _NO_VALUE else text


def origin_metadata(row: Row) -> dict[str, str]:
    """Retain only explicit lineage fields from an adapter or stored source."""
    nested = row.get("provider_metadata")
    metadata = nested if isinstance(nested, Mapping) else {}
    return {
        key: value for key in ORIGIN_FIELDS
        if (value := _value(row.get(key)) or _value(metadata.get(key)))
    }


def _url(value: str) -> str:
    try:
        parts = urlsplit(html.unescape(value.strip().rstrip(".,;")))
        host = parts.hostname
        if not host or parts.scheme.lower() not in {"http", "https"}:
            return ""
        port = parts.port
        suffix = f":{port}" if port and (parts.scheme, port) not in {("http", 80), ("https", 443)} else ""
        params = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=256)
    except ValueError:
        return ""
    query = urlencode(sorted((k, v) for k, v in params
                             if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid"}))
    return host + suffix + parts.path.rstrip("/") + ("?" + query if query else "")


def _normalized(text: str) -> str:
    return unicodedata.normalize("NFKC", html.unescape(text)).casefold()


def _compact(text: str) -> str:
    return "".join(c for c in _normalized(text) if c.isalnum())


def _origins(source: Row, row: Row, text: str) -> set[tuple[str, str]]:
    refs = {("source_id", _value(row.get("source_id")))}
    for item in (source, row):
        for key, value in origin_metadata(item).items():
            if key.endswith("_url") or key == "syndicated_from":
                refs.add(("url", _url(value)))
            elif key.endswith("_source_id"):
                refs.add(("source_id", value))
            elif key in {"content_hash", "artifact_sha256"}:
                digest = value.lower().removeprefix("sha256:")
                if re.fullmatch(r"[0-9a-f]{32,128}", digest):
                    refs.add(("content_hash", digest))
            else:
                refs.add((key, value.casefold() if key == "doi" else value))
        for key in ("url", "evidence_url", "canonical_ref"):
            refs.add(("url", _url(_value(item.get(key)))))
    # Preserve case-sensitive URL paths; only the hostname is case-insensitive.
    text = unicodedata.normalize("NFKC", html.unescape(text))
    for zh, en in _NAMED_RELEASE.findall(text):
        refs.add(("credited_document", _compact(zh or en)))
    for authority, year, number in _DOCUMENT_NUMBER.findall(text):
        refs.add(("document_number", f"{authority}/{year}/{number}"))
    for match in _CREDIT.finditer(text):
        title, link = match.groups()
        if link:
            refs.add(("url", _url(link)))
        elif len(label := _compact(title)) >= 6:
            refs.add(("credited_document", label))
            if match[0].casefold().startswith(("转载", "摘自", "编译自", "reprinted from")):
                refs.add(("reprinted_document", label))
    return {(kind, value) for kind, value in refs if value}


@dataclass(frozen=True)
class _Passage:
    source_id: str
    body: str
    grams: frozenset[str]
    files: frozenset[str]
    facts: Fingerprint


def _passage(sid: str, text: str, claim: str, context: Detail) -> _Passage:
    # Shared protocol language says how two teams tested, not which inputs
    # they used. Compare the observations when both fields are available.
    content = _normalized(_METHOD.sub("", text).strip() or text)
    body = _compact(content)
    # Repeating a short proposition verbatim is common even in separate records.
    if claim and (body != claim or len(claim) < 48):
        body = body.replace(claim, "")
    grams = frozenset(body[i:i + 5] for i in range(len(body) - 4))
    files = frozenset(f for f in _FILE.findall(_normalized(text)) if _compact(f) not in claim)
    # One institution or issue label is not a collection of matching facts.
    for marker in (_NAMED_RELEASE, _DOCUMENT_NUMBER, _CREDIT, _FILE):
        content = marker.sub(" ", content)
    return _Passage(sid, body, grams, files, fingerprint(content, context))


def _common_text(a: _Passage, b: _Passage) -> str:
    if a.body in b.body or b.body in a.body:
        return "contained_passage"
    if reassigned(a.facts, b.facts):
        return ""
    overlap = len(a.grams & b.grams)
    size = min(len(a.grams), len(b.grams))
    if overlap >= 12 and overlap >= 0.78 * size:
        return "overlapping_passage"
    # Reordered or lightly edited accounts often retain multiple incidental
    # quantities AND substantial wording beyond the proposition under review.
    if overlap >= 4 and len(a.facts.amounts & b.facts.amounts) >= 2:
        # Two quantities alone can simply be the facts being checked. Require
        # recurring detail fragments too, after removing the claim and year.
        left = {a.body[i:i + 3] for i in range(len(a.body) - 2)}
        right = {b.body[i:i + 3] for i in range(len(b.body) - 2)}
        if len(left & right) >= max(12, 0.4 * min(len(left), len(right))):
            return "shared_details_and_wording"
    return shared_facts(a.facts, b.facts)


def assess_source_independence(
    evidence: Iterable[Row], sources: Mapping[str, Row] | None = None, *, claim: str = "",
) -> dict[str, Any]:
    """Cluster by provenance, text reuse and corroborating incidental facts.

    With a source index, unresolved IDs never count. Without one, callers can
    check legacy evidence-only records. Pass supported/partial and contradicting
    rows together to preserve counterevidence without counting it as support.
    """
    parent: dict[str, str] = {}
    reasons: dict[str, set[str]] = defaultdict(set)
    evidence_ids: dict[str, set[str]] = defaultdict(set)
    owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    url_index: dict[str, set[str]] = defaultdict(set)
    titles: dict[str, set[str]] = defaultdict(set)
    support: set[str] = set()
    counter: set[str] = set()
    excluded: set[str] = set()
    passages: dict[str, _Passage] = {}
    claim_body = _compact(claim)
    claim_facts = proposition(_normalized(claim))
    cards: dict[str, list[Fingerprint]] = defaultdict(list)
    observations: dict[str, set[Report]] = defaultdict(set)
    copies: dict[str, set[str]] = defaultdict(set)

    def root(sid: str) -> str:
        while sid != parent[sid]:
            parent[sid] = parent[parent[sid]]
            sid = parent[sid]
        return sid

    def join(left: str, right: str, reason: str, *, inferred: bool = False) -> None:
        if left == right:
            return
        a, b = sorted((root(left), root(right)))
        if inferred and a != b and any(
            separate_observations(x, y) for x in observations.get(a, ()) for y in observations.get(b, ())
        ):
            # Check the entire component: a third background-only excerpt
            # must not transitively merge two independently sourced stories.
            return
        parent[b] = a
        reasons[a].add(reason)
        if a != b:
            reasons[a].update(reasons.pop(b, set()))
            if b in observations:
                observations[a].update(observations.pop(b))

    def link_inferred(linked: set[str], reason: str) -> None:
        # A set may include multiple independently reported originals. Match
        # each subsequent copy to a compatible component, not just the first.
        representatives = []
        for sid in sorted(linked):
            for prior in representatives:
                join(prior, sid, reason, inferred=True)
                if root(prior) == root(sid):
                    break
            else:
                representatives.append(sid)

    def register(sid: str, refs: set[tuple[str, str]]) -> None:
        # Follow explicit parent records even when only the endpoints are
        # cited. Such intermediaries can connect families, never add votes.
        pending = list(refs)
        visited = {sid}
        while pending:
            kind, value = pending.pop()
            owners[kind, value].add(sid)
            if not sources:
                continue
            if kind == "source_id":
                targets = {value}
            elif kind == "url":
                if not url_index:
                    for key, record in sources.items():
                        url_index[_url(_value(record.get("url")))].add(key)
                targets = url_index.get(value, set())
                # Equal URLs already connect their owners. Only follow an
                # unambiguous URL to a further, possibly uncited, parent.
                if len(targets) != 1:
                    continue
            else:
                continue
            for target in targets:
                if target not in visited and target in sources:
                    visited.add(target)
                    pending.extend(_origins(sources[target], {"source_id": target}, ""))

    rows = list(evidence)
    _, ambiguous_evidence = citation_index(rows)
    for row in rows:
        sid, eid = _value(row.get("source_id")), _value(row.get("id"))
        text = next((value for key in ("quote_or_paraphrase", "quote_or_note", "quote", "text")
                     if (value := _value(row.get(key)))), "")
        direction = str(row.get("support_direction") or row.get("direction") or row.get("relation") or "").strip().lower()
        if (not sid or not text or eid in ambiguous_evidence or (sources is not None and sid not in sources)
                or str(row.get("status") or "").strip().lower() in {"rejected", "candidate"}
                or direction not in {"", "supported", "supports", "partial", "contradicted", "contradicts"}):
            if eid:
                excluded.add(eid)
            continue
        source = (sources or {}).get(sid, {})
        parent.setdefault(sid, sid)
        if eid:
            evidence_ids[sid].add(eid)
        (counter if direction in {"contradicts", "contradicted"} else support).add(sid)
        title = _compact(_value(source.get("title")))
        if title:
            titles[title].add(sid)
        context = _value(row.get("quote_context"))
        if context and len(context) <= 16384 and context.count(text) == 1 and not context_is_truncated(row):
            text = context
        snippet = _value(source.get("snippet"))
        if snippet and snippet.count(text) == 1:
            text = snippet
        register(sid, _origins(source, row, text))
        passage = _passage(sid, text, claim_body, claim_facts)
        cards[sid].append(passage.facts)
        for record in passage.files:
            owners["record_reference", record].add(sid)
        if len(passage.body) >= 16 or (passage.body and len(passage.facts.amounts) >= 2):
            prior = passages.setdefault(passage.body, passage)
            if sid != prior.source_id:
                copies[passage.body].update((prior.source_id, sid))
            if sid < prior.source_id:
                passages[passage.body] = passage

    # Identical headlines alone are not evidence of copying. Linking back to
    # a named record is different; avoid guessing between homonymous targets.
    # Resolve hard IDs first. A named public background document is weaker
    # than an explicit common upstream URL, record ID or reprint.
    named = {"credited_document", "document_number"}
    for (kind, value), linked in owners.items():
        if kind not in named:
            if kind == "reprinted_document" and len(titles.get(value, ())) == 1:
                linked.update(titles[value])
            first = min(linked)
            for sid in linked:
                join(first, sid, "shared_" + kind)

    distinct = sorted(passages.values(), key=lambda p: (p.source_id, p.body))
    for sid, details in cards.items():
        if any(card.observations for card in details):
            observations[root(sid)].add(report_details(details))

    for body in sorted(copies):
        link_inferred(copies[body], "identical_passage")
    for kind, value in sorted(key for key in owners if key[0] in named):
        linked = owners[kind, value]
        if kind == "credited_document" and len(titles.get(value, ())) == 1:
            linked.update(titles[value])
        link_inferred(linked, "shared_" + kind)

    for left, right in combinations(distinct, 2):
        if left.source_id != right.source_id and (reason := _common_text(left, right)):
            join(left.source_id, right.source_id, reason, inferred=True)

    groups: dict[str, list[str]] = defaultdict(list)
    for sid in sorted(parent):
        groups[root(sid)].append(sid)
    families = []
    for origin, members in groups.items():
        families.append({
            "source_ids": members,
            "evidence_ids": sorted({eid for sid in members for eid in evidence_ids[sid]}),
            "supporting_source_ids": sorted(support.intersection(members)),
            "contradicting_source_ids": sorted(counter.intersection(members)),
            "reasons": sorted(reasons[origin]),
        })
    positives = [f["supporting_source_ids"][0] for f in families if f["supporting_source_ids"]]
    negatives = [f for f in families if f["contradicting_source_ids"]]
    return {
        "schema": "research.source-independence.v1",
        "source_count": len(parent),
        "family_count": len(families),
        "support_count": len(positives),
        "support_representatives": positives,
        "counter_count": len(negatives),
        "independent_counter_count": sum(not f["supporting_source_ids"] for f in negatives),
        "excluded_evidence_ids": sorted(excluded),
        "families": families,
    }
