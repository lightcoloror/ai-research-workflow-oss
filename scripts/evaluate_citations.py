"""Run the frozen, paired offline audit. No retrieval failures count as interceptions."""
from __future__ import annotations

import csv
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from research_workflow.audit import _check_claim_evidence_links, _check_evidence_source_links
from research_workflow.research_integrity import evaluate_research_integrity

FIXTURE = ROOT / "tests" / "fixtures" / "citation_pairs.tsv"
CATEGORIES = ("faithful", "polarity", "condition", "quantity", "subject")


def inspect_pair(claim: str, quote: str) -> tuple[bool, list[str]]:
    # Fixture metadata is intentionally identical, including the claimed direction.
    # A missing ID, stale source or failed retrieval cannot explain a rejection.
    report = {
        "claim_table": [{"id": "c", "text": claim, "verdict": "supported", "evidence_ids": ["e"]}],
        "sources": [{"id": "s", "url": "local://synthetic", "verification_status": "verified"}],
        "evidence": [{"id": "e", "source_id": "s", "quote_or_paraphrase": quote,
                      "support_direction": "supported", "verification_status": "verified"}],
        "claim_citations": [{"claim_id": "c", "evidence_ids": ["e"], "source_ids": ["s"],
                             "citations": ["local://synthetic"]}],
    }
    audit = _check_claim_evidence_links(report)
    gate = evaluate_research_integrity(report)
    check = gate["claim_checks"][0]
    if _check_evidence_source_links(report).status != "ok" or check["citation_existence"] != "verified":
        raise ValueError("broken synthetic source")
    blocked = audit.status == "error"
    if blocked == gate["deliverable_ready"] or blocked != (gate["status"] == "blocked"):
        raise ValueError("inconsistent audit and integrity decisions")
    return blocked, check["reasons"]


def evaluate() -> dict:
    data = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    reader = csv.DictReader(data.decode("utf-8").splitlines(), delimiter="\t")
    cases = list(reader)
    if reader.fieldnames != ["quote", *CATEGORIES] or len(cases) != 100 or len({c["quote"] for c in cases}) != 100:
        raise ValueError("expected 100 distinct six-column controls")
    blocked = dict.fromkeys(CATEGORIES, 0)
    reasons = Counter()
    errors = []
    for index, case in enumerate(cases, 1):
        if None in case or not all(case.values()) or len({case[key] for key in CATEGORIES}) != 5:
            raise ValueError(f"incomplete or repeated variants at group {index}")
        for key in CATEGORIES:
            veto, flags = inspect_pair(case[key], case["quote"])
            blocked[key] += int(veto)
            reasons.update(flags)
            if veto == (key == "faithful"):
                errors.append({"group": index, "variant": key, "reasons": flags})
    rejected = sum(blocked.values()) - blocked["faithful"]
    wrong = len(cases) * (len(CATEGORIES) - 1)
    return {
        "fixture_sha256_lf": hashlib.sha256(data).hexdigest(),
        "groups": len(cases), "misquotes": wrong, "faithful": len(cases),
        "nonverbatim_faithful": sum(c["faithful"] != c["quote"] for c in cases),
        "blocked": blocked, "rejected_misquotes": rejected,
        "interception_rate": rejected / wrong, "false_positive_rate": blocked["faithful"] / len(cases),
        "flags": dict(sorted(reasons.items())), "errors": errors,
        "passed": rejected >= wrong * 0.95 and blocked["faithful"] <= len(cases) * 0.05,
    }


if __name__ == "__main__":
    result = evaluate()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["passed"] else 1)
