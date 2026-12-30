import pytest

from research_workflow.citation_guard import citation_risks


@pytest.mark.parametrize("separator", [" ", "\n"])
def test_unique_cross_sentence_span_binds(separator):
    quote = "The first sample was valid." + separator + "The second sample was retained."
    context = "Study record. " + quote + " The report ended."
    start = context.index(quote)
    assert citation_risks(
        quote, quote, context=context, quote_span={"start": start, "end": start + len(quote)},
    ) == ()


@pytest.mark.parametrize(("claim", "source"), [
    ("The model is unlikely to fail", "The model is not unlikely to fail"),
    ("The sample changed", "The sample hardly changed"),
    ("The endpoint is likely to move", "The endpoint is unlikely to move"),
])
def test_negation_parity(claim, source):
    assert "polarity_reversal" in citation_risks(claim, source)


def test_semicolon_separates_propositions():
    assert "polarity_reversal" in citation_risks(
        "The first sample changed", "The first sample did not change; the second sample was not retained",
    )


def test_outperformed_keeps_subject_and_object():
    assert "role_reversal" in citation_risks("Alpha outperformed Beta", "Beta outperformed Alpha")


def test_unrelated_negative_predicates_do_not_cancel():
    risks = citation_risks(
        "A not_found claim should not be presented as a confirmed conclusion.",
        "A not_found claim has no matching evidence and must not be written as a confirmed conclusion.",
    )
    assert "polarity_reversal" not in risks
