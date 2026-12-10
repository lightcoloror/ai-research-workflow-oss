"""Synthetic annotation binding; matching labels never imply medical validity."""
import copy
import json
from pathlib import Path

import pytest
from research_workflow.evidence_bundle_reference import _assess_target_binding

FIXTURE = Path(__file__).parent / 'fixtures/evidence-bundle/research-output.v1.json'


def binding_fixture():
    payload = json.loads(FIXTURE.read_text(encoding='utf-8'))
    evidence = next(row for row in payload['evidence'] if row['relation'] == 'supports')
    source = next(row for row in payload['sources'] if row['source_id'] == evidence['source_id'])
    fields = {'evaluation_id': 'eval', 'target_id': 'target', 'subject': 'group-a',
              'population': 'adult', 'polarity': 'present', 'time_type': 'event_time',
              'time_value': '2020', 'annotation_source': 'synthetic-fixture'}
    binding = {'target': {**fields, 'claim_id': evidence['claim_id'],
                   'evidence_id': evidence['evidence_id'], 'source_id': evidence['source_id'],
                   'source_sha256': source['hash']['value'], 'excerpt': evidence['excerpt']},
               'evidence_annotation': {**fields, 'claim_id': evidence['claim_id'],
                   'evidence_id': evidence['evidence_id'], 'source_id': evidence['source_id'],
                   'source_sha256': source['hash']['value'], 'excerpt': evidence['excerpt']}}
    return payload, binding


def test_matching_annotations_are_not_a_clinical_verdict():
    payload, binding = binding_fixture()
    result = _assess_target_binding(payload, binding, True, [])
    assert result['status'] == 'matched_annotations'
    assert 'not_semantic_support_or_clinical_validation' in result['meaning']


@pytest.mark.parametrize('field', ['evaluation_id', 'target_id', 'subject', 'population', 'polarity', 'time_type', 'time_value', 'claim_id', 'evidence_id', 'source_id', 'source_sha256', 'excerpt'])
def test_explicit_annotation_or_citation_mismatch(field):
    payload, binding = binding_fixture()
    binding['evidence_annotation'][field] = 'different'
    result = _assess_target_binding(payload, binding, True, [])
    assert result['status'] == 'mismatch'
    assert field in result['mismatches']


def test_unknown_and_missing_provenance_remain_unassessed():
    payload, binding = binding_fixture()
    binding['evidence_annotation']['polarity'] = 'unknown'
    del binding['target']['annotation_source']
    result = _assess_target_binding(payload, binding, True, [])
    assert result['status'] == 'unassessed'
    assert {'polarity', 'target_annotation_source'} <= set(result['missing'])


def test_structurally_blocked_cannot_be_matched():
    payload, binding = binding_fixture()
    result = _assess_target_binding(payload, binding, False, [])
    assert result['status'] == 'unassessed'
    assert 'reference_structure_not_accepted' in result['missing']


@pytest.mark.parametrize('corrupt_field', ['guarded_final_answer', 'source_hash'])
def test_structurally_invalid_metadata_is_not_dereferenced(corrupt_field):
    payload, binding = binding_fixture()
    if corrupt_field == 'guarded_final_answer':
        payload['guarded_final_answer'] = 'invalid object'
    else:
        source_id = binding['evidence_annotation']['source_id']
        next(row for row in payload['sources'] if row['source_id'] == source_id)['hash'] = 'invalid object'
    result = _assess_target_binding(payload, binding, False, [])
    assert result['status'] == 'unassessed'
    assert 'reference_structure_not_accepted' in result['missing']
