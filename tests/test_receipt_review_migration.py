"""Legacy migration preparation uses real snapshot and item validators, no IO."""
from copy import deepcopy
import json
import sys

import pytest

from app.models import ReceiptItem, ReceiptResult
from app.receipt_review_cases import snapshot_from_row, validate_snapshot
from app.receipt_review_migration import prepare, main, SCHEMA
from app.receipt_review_snapshot import candidate_rows
from app.utils import canonical_hash


def fixture():
    sid = 'synthetic-legacy-source'
    source = dict(source_id=sid, version='7', sha256='a' * 64,
                  mime_type='image/png', classification='normal', transaction_kind='purchase')
    parsed = ReceiptResult(merchant='Synthetic shop', date='2026-01-02', total=1368,
                           payment_method='現金', items=[
        ReceiptItem(name='Product A', amount=500, major_category='食費', minor_category='食品'),
        ReceiptItem(name='Product B', amount=730, major_category='食費', minor_category='食品')])
    iid = 'receipt:' + sid
    imported = [iid, 'old-import-time', 'receipt', sid, parsed.date, parsed.merchant,
                parsed.total, parsed.payment_method, '要確認', '',
                canonical_hash(parsed.model_dump()), '明細合計1230≠レシート合計1368']
    review = [iid, '高', parsed.date, 'receipt', parsed.merchant, parsed.total,
              'original-formula', 'comparison-formula', '要確認', '明細不一致', imported[-1],
              '支出として計上', '', '', '', 'Owner note', '']
    return dict(schema=SCHEMA, expected_review_ids=[iid], review_rows=[review],
                import_rows=[imported], candidate_rows=candidate_rows(iid, imported[10], parsed),
                analyses={sid: dict(source=source, parsed=parsed.model_dump())},
                current_sources={sid: source}, categories=[['食費', '食品']], rules=[],
                history={iid: [dict(event='historical_total_confirmation', amount=1368)]},
                ownership=[], total_confirmations={iid: dict(
                    source=source, amount=1368, provenance='synthetic owner confirmation')})


def test_existing_case_and_registration_contract_are_reused_without_old_decision_submission():
    value = fixture()
    before = deepcopy(value)
    result = prepare(value)
    assert value == before
    assert result['selected'] == result['preserved'] == result['prepared'] == 1
    assert result['held'] == result['financial_write_count'] == 0
    assert result['migration_apply_allowed'] is False
    case = result['cases'][0]
    assert case['evidence']['review_row'] == value['review_rows'][0]
    assert case['evidence']['history'] == next(iter(value['history'].values()))
    assert case['evidence']['candidate_rows'] == value['candidate_rows']
    row, entry = case['row'], case['entry']
    assert row[8] == 'ready:' + entry['request_id']
    assert row[7] == 'Owner note' and row[-1] is True
    assert row[3:6] == [1368, 1230, 138]
    # A new, explicit registration after a real item correction is required.
    row[20] = 868
    row[4:6] = [1368, 0]
    row[8] = 'register:' + entry['request_id']
    snapshot = snapshot_from_row(row, entry)
    verified = validate_snapshot(snapshot, entry)
    assert verified['state'] == '検証済み・未記帳'
    assert verified['financial_write_count'] == 0


def test_missing_two_legacy_candidates_are_preserved_as_two_explicit_holds():
    value = fixture()
    second = deepcopy(value['review_rows'][0])
    second[0] = 'receipt:synthetic-second-source'
    imported = deepcopy(value['import_rows'][0])
    imported[0], imported[3] = second[0], 'synthetic-second-source'
    value['review_rows'].append(second)
    value['import_rows'].append(imported)
    value['expected_review_ids'].append(second[0])
    value.update(analyses={}, current_sources={}, candidate_rows=[])
    before = deepcopy(value)
    result = prepare(value)
    assert result['selected'] == result['preserved'] == result['held'] == 2
    assert result['prepared'] == result['financial_write_count'] == 0
    assert value == before
    for case in result['cases']:
        assert case['entry'] is None and case['row'] is None
        assert 'saved_item_candidates_missing' in case['reasons']
        assert 'saved_analysis_and_source_binding_missing' in case['reasons']
        assert 'current_original_identity_unverified' in case['reasons']


@pytest.mark.parametrize('change', [
    'candidate_amount', 'candidate_hash', 'analysis_hash', 'source_version', 'source_hash',
    'missing_import', 'duplicate_import', 'review_amount', 'review_source', 'owned_source',
    'owned_content', 'medical_source',
])
def test_inconsistent_or_owned_legacy_evidence_cannot_become_a_new_case(change):
    value = fixture()
    sid = value['import_rows'][0][3]
    if change == 'candidate_amount': value['candidate_rows'][0][6] += 1
    elif change == 'candidate_hash': value['candidate_rows'][0][2] = 'b' * 64
    elif change == 'analysis_hash': value['import_rows'][0][10] = 'b' * 64
    elif change == 'source_version': value['current_sources'][sid] = dict(value['current_sources'][sid], version='8')
    elif change == 'source_hash': value['current_sources'][sid] = dict(value['current_sources'][sid], sha256='b' * 64)
    elif change == 'missing_import': value['import_rows'] = []
    elif change == 'duplicate_import': value['import_rows'] *= 2
    elif change == 'review_amount': value['review_rows'][0][5] += 1
    elif change == 'review_source': value['review_rows'][0][3] = 'PayPay'
    elif change == 'medical_source': value['analyses'][sid]['source']['classification'] = 'medical'
    else:
        source = deepcopy(value['current_sources'][sid])
        if change == 'owned_content': source['source_id'] = 'synthetic-other-source'
        value['ownership'] = [dict(source=source, state='unknown')]
    result = prepare(value)
    case = result['cases'][0]
    assert result['held'] == 1 and result['prepared'] == 0
    assert case['reasons'] and case['entry'] is None and case['row'] is None
    assert result['financial_write_count'] == 0 and result['migration_apply_allowed'] is False


@pytest.mark.parametrize('change', ['omitted', 'unexpected', 'duplicate_review'])
def test_batch_coverage_is_exact_and_never_silently_omits_a_legacy_case(change):
    value = fixture()
    if change == 'omitted': value['review_rows'] = []
    elif change == 'unexpected': value['expected_review_ids'] = []
    else: value['review_rows'] *= 2
    with pytest.raises(ValueError, match='migration_'):
        prepare(value)


def test_unbound_historical_total_confirmation_is_kept_without_confirming_another_original():
    value = fixture()
    iid = value['expected_review_ids'][0]
    value['total_confirmations'][iid] = dict(amount=1368, provenance='old owner judgment')
    result = prepare(value)
    case = result['cases'][0]
    assert case['evidence']['total_confirmation'] == value['total_confirmations'][iid]
    assert case['row'][-1] is False


def test_cli_keeps_private_values_in_new_output_and_never_overwrites_evidence(tmp_path, monkeypatch, capsys):
    value = fixture()
    source, target = tmp_path / 'input.json', tmp_path / 'plan.json'
    original = json.dumps(value, ensure_ascii=False)
    source.write_text(original, encoding='utf-8')
    monkeypatch.setattr(sys, 'argv', ['migration', '--input', str(source), '--output', str(target)])
    main()
    stdout = json.loads(capsys.readouterr().out)
    assert stdout == dict(selected=1, preserved=1, prepared=1, held=0,
                          migration_apply_allowed=False, financial_write_count=0)
    assert json.loads(target.read_text(encoding='utf-8'))['cases'][0]['evidence']['review_row'][15] == 'Owner note'
    before = target.read_bytes()
    with pytest.raises(FileExistsError):
        main()
    assert target.read_bytes() == before and source.read_text(encoding='utf-8') == original


def test_cli_rejects_using_input_as_output_before_modifying_it(tmp_path, monkeypatch):
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(fixture()), encoding='utf-8')
    before = source.read_bytes()
    monkeypatch.setattr(sys, 'argv', ['migration', '--input', str(source), '--output', str(source)])
    with pytest.raises(SystemExit):
        main()
    assert source.read_bytes() == before
