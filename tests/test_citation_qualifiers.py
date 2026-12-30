"""A matching substring must retain the qualification and direction of the claim."""
from __future__ import annotations

import pytest

from research_workflow.citation_guard import citation_conflicts, citation_risks, detached_context


# Both numeric and nonnumeric forms of the exclusion were observed.
CLIPPED = [
    pytest.param("Revenue increased by 10%", ", excluding export markets", "scope_changed", id="excluding"),
    pytest.param("Discount applies to all orders", ", excluding sale items", "scope_changed", id="excluding-text"),
    pytest.param("Revenue increased by 10%", ", does not apply to Europe", "polarity_reversal", id="not-applicable"),
    pytest.param("Users get a 20% discount", ", not valid in EU", "polarity_reversal", id="not-valid"),
    pytest.param("补贴提高10%", "，不涵盖一线城市", "polarity_reversal", id="comma"),
    pytest.param("补贴提高10%", "；不涵盖一线城市", "polarity_reversal", id="semicolon"),
]


@pytest.mark.parametrize("claim,suffix,reason", CLIPPED)
def test_exclusion_is_part_of_the_claim(claim, suffix, reason):
    source = claim + suffix
    assert citation_risks(source, source) == ()
    assert reason in citation_risks(claim, source)
    assert detached_context(source, claim)
    span = {"start": 0, "end": len(claim)}
    assert reason in citation_risks(claim, claim, context=source, quote_span=span)


@pytest.mark.parametrize("claim,source,reason", [
    pytest.param("The trial showed the drug works", "The trial failed to show the drug works",
                 "polarity_reversal", id="failed-to"),
    pytest.param("Alice was funded by Bob", "Alice funded Bob", "role_reversal", id="passive"),
])
def test_inverted_proposition(claim, source, reason):
    assert citation_risks(source, source) == ()
    for left, right in [(claim, source), (source, claim)]:
        assert reason in citation_risks(left, right)
        row = {"id": "ev", "quote_or_paraphrase": right}
        assert reason in citation_conflicts(left, [row])[0]["reasons"]


@pytest.mark.parametrize("verb", ["fail to", "fails to", "failed to", "failing to", "failed   to"])
def test_failed_predicate(verb):
    quote = f"The tests {verb} detect changes."
    assert "polarity_reversal" in citation_risks("The tests detect changes.", quote)


@pytest.mark.parametrize("claim,source", [
    ("The bridge is open.", "The bridge is temporarily open."),
    ("Local members may enter.", "Members may enter."),
    ("The pilot funded the team.", "The pilot was funded by the team."),
    ("Iris thanked Sam.", "Iris was thanked by Sam."),
    ("The pass covers 6 zones.", "The pass covers 6 zones. This does not apply to visitors."),
    ("The pass covers 6 zones.", "The pass covers 6 zones and does not cover buses."),
    ("The pass covers 6 zones.", "The pass covers 6 zones, excluding 2 airport stops."),
    ("Members get a discount.", "Members get a discount; excluding purchases in the store."),
    ("每人可领5张。", "每人可领5张。该政策不涵盖外地游客。"),
    ("每人可领5张。", "每人可领5张，不含赠票。"),
])
def test_omitted_or_added_qualification(claim, source):
    assert citation_risks(claim, source)


@pytest.mark.parametrize("claim,source", [
    ("Bob funded Alice.", "Alice was funded by Bob."),
    ("The pilot funded the team.", "The team was funded by the pilot."),
    ("Iris was thanked by Sam.", "Sam thanked Iris."),
    ("The trial failed to show an effect.", "The trial failed to show the effect."),
    ("The team reported a failure.", "The team reported a failure. An audit followed."),
    ("Sales rose 10%, excluding exports.", "Sales increased by 10%, excluding exports."),
    ("补贴增加10%，不涵盖一线城市。", "补贴提高10%，不涵盖一线城市。"),
    ("甲组完成4份。", "甲组完成4份，乙组未完成任务。"),
    ("The ferry carries 8 cars.", "The ferry carries 8 cars and the bus carries 4 bikes."),
    ("The ferry carries 8 cars.", "The ferry carries 8 cars. The train does not run."),
])
def test_qualified_or_independent_observations(claim, source):
    assert citation_risks(claim, source) == ()
