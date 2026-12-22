"""Unsigned saved input can be displayed, never converted into approval."""
from copy import deepcopy
import json

import pytest

from app import receipt_item_review as native, receipt_pdf_items as codec
from app.drive_run_state import StateError
from app.page_receipt_model import digest
from test_pdf_intake_runner import rig


def prepared(count=1):
    runner, key, uid, db = rig(item_count=count)
    unit = runner.store.load()['pages'][key]['units'][uid]
    record = unit['candidate']['record']
    current = native.fields(record)
    current.update(action='記帳する', amount=count*100+50, date='2026-10-08', memo='Retained owner note')
    current['items'][0].update(name='Corrected original product', amount=150, quantity=2)
    snapshot = native.snapshot(native.card(record, categories=db.categories()), current)
    assert runner.prepare_manual(key, uid, snapshot) == {'status': 'awaiting_authenticated_confirmation'}
    page = runner.store.load()['pages'][key]
    return runner, key, uid, db, page, page['units'][uid], snapshot


@pytest.mark.parametrize('count', [1, 42, 100])
def test_unsigned_preparation_preserves_corrected_values_ids_and_requires_new_confirmation(count):
    runner, key, uid, db, page, unit, snapshot = prepared(count)
    before = deepcopy(runner.store.load())
    with pytest.raises(StateError, match='existing_confirmation'):
        codec.project(uid, unit, capacity=100)
    view = codec.project(uid, unit, capacity=100, prepared_page=page['page'], categories=db.categories())
    assert view['schema'] == 'native-pdf-unit-items-view-v3'
    assert view['fields']['amount'] == count*100+50 and view['fields']['date'] == '2026-10-08'
    assert view['fields']['memo'] == 'Retained owner note'
    assert view['cells'][:3] == ['Corrected original product', 2, 150]
    assert view['item_ids'] == [i['item_id'] for i in unit['candidate']['record']['items']]
    from app.receipt_review_capacity_restore import snapshot_digest
    assert view['prepared_snapshot_digest'] == snapshot_digest(snapshot)
    inputs = dict(items=deepcopy(view['cells']), date=view['fields']['date'], merchant=view['fields']['merchant'],
        amount=view['fields']['amount'], payment=view['fields']['payment'], note=view['fields']['memo'],
        action='原本と全商品を確認')
    result = codec.to_native_snapshot(uid, unit, view['digest'], inputs, db.categories(),
        capacity=100, prepared_page=page['page'])
    assert result['snapshot']['items'] == snapshot['items']
    assert result['validation']['parsed'] == unit['candidate']['posting']['parsed']
    assert 'human_structure_confirmation_required' in result['validation']['issues']
    assert result['financial_write_count'] == 0 and result['posting_authority'] is False
    assert runner.post_normal(key, uid, apply=True) == {'status': 'posting_authority_required', 'write': 0}
    assert runner.store.load() == before and not db.writes


@pytest.mark.parametrize('fault', ['intent', 'readback', 'authority', 'journal', 'terminal', 'snapshot',
    'parsed', 'plan', 'binding', 'unit', 'source', 'sensitive', 'unknown', 'categories'])
def test_changed_or_authorized_preparation_cannot_be_opened(fault):
    runner, key, uid, db, page, unit, _ = prepared()
    original = deepcopy(runner.store.load())
    unit, page = deepcopy(unit), deepcopy(page['page'])
    categories = db.categories()
    if fault == 'intent': unit['intent'] = {'status': 'claimed'}
    elif fault == 'readback': unit['readback'] = {'status': 'complete'}
    elif fault == 'authority': unit['posting_authority'] = {'authority': 'existing'}
    elif fault == 'journal': unit['candidate']['confirmation_journal'] = {}
    elif fault == 'terminal': unit['status'] = 'imported'
    elif fault == 'snapshot': unit['candidate']['posting']['snapshot']['original_link'] = 'changed'
    elif fault == 'parsed': unit['candidate']['posting']['parsed']['total'] += 1
    elif fault == 'plan': unit['candidate']['posting']['plan_digest'] = '0'*64
    elif fault == 'binding': unit['candidate']['posting']['unit_binding']['item_identities'].reverse(); unit['candidate']['posting']['unit_binding']['item_identities'].append('extra')
    elif fault == 'unit': uid = 'different-native-unit'
    elif fault == 'source': page['source']['source_content_hash'] = '0'*64
    elif fault == 'sensitive': page['clearly_sensitive'] = True
    elif fault == 'unknown': page['automatic_classification'] = 'sensitive_unknown'
    elif fault == 'categories': categories = []
    with pytest.raises(StateError):
        codec.project(uid, unit, capacity=100, prepared_page=page, categories=categories)
    assert runner.store.load() == original and not db.writes


def test_old_held_snapshot_stays_readable_and_new_view_does_not_reuse_old_registration():
    from app.receipt_pdf_review import PDFReviews
    from app.receipt_purpose_owner import observe_pdf, make_pdf_case
    from app import receipt_review_purposes as purposes
    runner, key, uid, db, page, unit, snapshot = prepared()
    native_source=page['page']['source']
    metadata=dict(id=native_source['source_file_id'],mimeType='application/pdf',parents=['synthetic-inbox'],
        version='17',size='123',trashed=False,sha256Checksum=native_source['source_content_hash'],
        owners=[dict(emailAddress='synthetic-owner@example.invalid')])
    config=dict(inbox_id='synthetic-inbox',processed_id='synthetic-processed',
        owner_digest=digest('synthetic-owner@example.invalid'))
    service=PDFReviews(runner.store,lambda _:deepcopy(metadata),config,item_capacity=100)
    old=make_pdf_case(service,'pdf_accounting',uid)
    assert old['hold_reason']=='native_pdf_existing_confirmation_hold'
    old_observation=observe_pdf(runner.store,'pdf_accounting',uid,item_capacity=100)
    service.read_categories=db.categories
    assert service.observe(old)==old_observation
    new=make_pdf_case(service,'pdf_accounting',uid)
    assert new['case_id']==old['case_id'] and new['request_id']!=old['request_id']
    assert new['hold_reason']=='' and new['draft']['note']=='Retained owner note'
    assert service.observe(new)['items_view']['schema']=='native-pdf-unit-items-view-v3'
    from app import receipt_review_layout as layout
    row=layout.expand(purposes.make_row(new),new)
    row[8]='register:'+new['request_id']
    row[purposes.COLUMNS['action']]='原本と全商品を確認'
    frozen=purposes.snapshot_from_row(row,new)
    before=deepcopy(runner.store.load())
    result=service.validate(frozen,new)
    assert result['state']=='保留'and result['financial_write_count']==0
    assert result['native_proposal']['validation']['parsed']==unit['candidate']['posting']['parsed']
    assert result['native_proposal']['snapshot']['items']==snapshot['items']
    assert result['posting_authority']is False and runner.store.load()==before
    assert json.loads(old['native_snapshot_json'])==old_observation
    assert service.observe(old)==old_observation
    assert not runner.store.load()['pages'][key]['units'][uid]['posting_authority'] and not db.writes
