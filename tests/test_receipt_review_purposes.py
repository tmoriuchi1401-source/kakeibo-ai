"""Approved same-tab fields and real native manual validation, all synthetic."""
from copy import deepcopy

import pytest

from app.drive_run_state import StateError
from app.page_receipt_model import digest
from app import receipt_review_purposes as p
from test_receipt_confirmation import medical


def case(kind='correction', **kwargs):
    return p.make_case(kind,'synthetic-native-key',dict(state='waiting'),**kwargs)


def registered(entry):
    row = p.make_row(entry)
    row[8] = 'register:' + entry['request_id']
    return row


def medical_case():
    service, store, db, verify, source = medical()
    key = next(iter(service.items))
    entry = p.make_case('medical',key,service.items[key],source=dict(source,classification='medical'),
        categories=['医療・保険｜病院'],draft=dict(note='Retained owner note'))
    return entry, service, store, db, verify


def test_general_first_98_cells_and_frozen_snapshot_are_unchanged():
    from app.receipt_review_cases import make_row, snapshot_from_row
    from app.receipt_review_migration import prepare
    from test_receipt_review_migration import fixture
    entry = prepare(fixture())['cases'][0]['entry']
    row = make_row(entry)
    row[8] = 'register:' + entry['request_id']
    old = deepcopy(row)
    extended = p.extend_general_row(row)
    assert len(extended) == 112 and extended[:98] == row == old
    assert snapshot_from_row(extended,entry) == snapshot_from_row(row,entry)
    extended[99] = 'wrong purpose input'
    with pytest.raises(StateError,match='general_fields_changed'): snapshot_from_row(extended,entry)


def test_medical_has_no_candidates_and_native_parser_validates_only_manual_fields():
    entry, service, store, db, verify = medical_case()
    row = registered(entry)
    assert row[9:81] == ['']*72 and row[96:98] == ['',''] and row[7] == 'Retained owner note'
    assert row[98] == 'ACCOUNTING_POST' and len(row) == p.WIDTH
    for name, value in dict(date='2026-01-02',merchant='Synthetic clinic',amount=100,
                            category='医療・保険｜病院',payment='現金').items(): row[p.COLUMNS[name]] = value
    before = deepcopy((store.value,db.rows,db.writes))
    result = p.validate_medical(p.snapshot_from_row(row,entry),entry,service)
    assert result['state'] == '検証済み・未記帳' and result['financial_write_count'] == 0 and result['posting_authority'] is False
    assert result['parsed']['items'][0]['name'] == '医療費（本人確認）'
    assert result['parsed']['total'] == 100 and result['native_inputs'][-1] == row[7]
    assert (store.value,db.rows,db.writes) == before
    verify.assert_called_once_with(service.items[entry['native_ref']['key']]['source'],'synthetic-folder')


@pytest.mark.parametrize('field,value', [('amount',0),('date','bad'),('category','食費｜食品'),('merchant','')])
def test_incomplete_or_wrong_medical_input_cannot_become_native_plan(field,value):
    entry, service, store, db, _ = medical_case()
    row = registered(entry)
    for name, val in dict(date='2026-01-02',merchant='Synthetic clinic',amount=100,
                          category='医療・保険｜病院',payment='現金').items(): row[p.COLUMNS[name]] = val
    row[p.COLUMNS[field]] = value
    before = deepcopy((store.value,db.rows,db.writes))
    with pytest.raises((ValueError,StateError)): p.validate_medical(p.snapshot_from_row(row,entry),entry,service)
    assert (store.value,db.rows,db.writes) == before


@pytest.mark.parametrize('column,value', [(0,'other'),(1,'一般'),(9,'AI candidate'),(98,'STRUCTURE_REVIEW'),
                                         (104,'another-expense'),(81,'other'),(110,'normal'),(96,'税込')])
def test_other_purpose_or_machine_cells_cannot_be_submitted_as_correction(column,value):
    entry = case()
    row = registered(entry);row[column] = value
    with pytest.raises(StateError,match='row_binding_invalid'): p.snapshot_from_row(row,entry)


def test_pdf_structure_only_captures_partition_and_never_accounting_fields():
    entry = p.make_case('pdf_structure','synthetic-page-group',dict(proposal_digest='b'*64),
        source=dict(source_id='synthetic-pdf-source',version='1',sha256='a'*64,mime_type='application/pdf',classification='unknown'))
    row = registered(entry);row[p.COLUMNS['partition']] = '[[1,2],[3]]'
    snapshot = p.snapshot_from_row(row,entry)
    assert snapshot['purpose'] == 'STRUCTURE_REVIEW' and set(p.validate_snapshot(snapshot,entry)) == {'partition','note'}
    row[p.COLUMNS['amount']] = 100
    with pytest.raises(StateError,match='row_binding_invalid'): p.snapshot_from_row(row,entry)


def test_unmapped_hold_displays_original_and_history_without_registration():
    entry = case('hold',hold_reason='LEGACY_UNMAPPED_HOLD',original_url='https://drive.google.com/file/d/synthetic-unmapped/view',
                 draft=dict(note='Retained legacy note'))
    row = p.make_row(entry)
    assert row[8] == '' and row[7] == 'Retained legacy note' and row[111].startswith('LEGACY_UNMAPPED_HOLD')
    row[8] = 'register:'+entry['request_id']
    with pytest.raises(StateError,match='display_only_hold'): p.snapshot_from_row(row,entry)


def test_native_medical_revision_change_is_not_adopted_by_rehashing_ui():
    entry, service, store, db, _ = medical_case()
    row = registered(entry)
    snapshot = p.snapshot_from_row(row,entry)
    service.items[entry['native_ref']['key']]['inputs'][-1] = 'Concurrent old form note'
    with pytest.raises(StateError,match='native_snapshot_changed'): p.validate_medical(snapshot,entry,service)
    assert db.writes == 0


@pytest.mark.parametrize('value', ['=IMPORTXML("private")',float('nan'),True])
def test_formula_nonfinite_and_boolean_inputs_are_rejected(value):
    entry = case();row = registered(entry);row[p.COLUMNS['amount']] = value
    with pytest.raises(StateError,match='row_binding_invalid'): p.snapshot_from_row(row,entry)


@pytest.mark.parametrize('kind', ['medical','pdf_structure','pdf_metadata','pdf_accounting','money','correction','hold'])
def test_real_script_codec_matches_python_purpose_snapshot(kind):
    from test_receipt_hosted_connection import script
    source = dict(source_id='synthetic-native-source',version='1',sha256='a'*64,
                  mime_type='application/pdf',classification='medical' if kind=='medical' else 'unknown')
    entry = p.make_case(kind,'synthetic-native-key',dict(saved_number=1.0),source=source,
                        hold_reason='LEGACY_UNMAPPED_HOLD' if kind=='hold' else '')
    row = registered(entry)
    if kind=='hold':
        assert script([dict(action='snapshot',row=row,entry=entry)])['errors'] == ['review_purpose_display_only_hold']
    else:
        for name in p.KINDS[kind][3]: row[p.COLUMNS[name]] = 100.0 if name=='amount' else 'Synthetic input'
        actual = script([dict(action='snapshot',row=row,entry=entry)])
        assert actual['errors'] == []
        assert actual['outputs'][0] == p.snapshot_from_row(row,entry)


def test_raw_native_number_representation_is_preserved_separately_from_new_ui_numbers():
    import json
    entry = p.make_case('correction','synthetic',dict(old_amount=1.0),draft=dict(amount=2.0))
    assert '1.0' in entry['native_snapshot_json'] and type(entry['draft']['amount']) is int
    assert entry['native_ref']['snapshot_digest'] == digest(dict(old_amount=1.0))
    assert entry['native_ref']['snapshot_digest'] != digest(dict(old_amount=1))
    assert type(json.loads(entry['native_snapshot_json'])['old_amount']) is float


def test_medical_adapter_preserves_old_manual_draft_and_ignores_saved_ai_candidates():
    service,store,db,_,_ = medical()
    key = next(iter(service.items))
    service.items[key]['inputs'] = ['2026-01-02','Owner entered clinic',100,'医療・保険｜病院','現金','','','Old note']
    service.items[key]['medical_candidates'] = dict(amount=999,issuer='Candidate must never appear')
    before = deepcopy((store.value,db.rows,db.writes))
    entry = p.make_medical_case(service,key);row = p.make_row(entry)
    assert row[99:104] == ['2026-01-02','Owner entered clinic',100,'医療・保険｜病院','現金']
    assert row[7] == 'Old note' and 'Candidate must never appear' not in row and row[9:81] == ['']*72
    assert (store.value,db.rows,db.writes) == before


def test_actual_correction_preview_uses_native_ids_master_and_before_after_without_writes():
    from test_daily_corrections import setup
    store,reader,_,db,service = setup()
    entry = p.make_correction_case(service,'a')
    before = deepcopy((store.data,reader.rows,db.calls))
    row = registered(entry);row[p.COLUMNS['amount']] = 120;row[p.COLUMNS['item']] = 'Changed item'
    row[7] = 'Draft note is not a financial note edit'
    result = p.validate_correction(p.snapshot_from_row(row,entry),entry,service)
    assert result['financial_write_count'] == 0
    assert result['native_proposal']['expense_id'] == 'a'
    assert result['native_proposal']['cells'] == [[3,'Changed item'],[4,120]]
    assert (store.data,reader.rows,db.calls) == before


@pytest.mark.parametrize('change',['target','category','identity'])
def test_correction_refuses_native_changes_after_case_issuance(change):
    from test_daily_corrections import setup
    store,reader,_,db,service = setup()
    entry = p.make_correction_case(service,'a')
    row = registered(entry);row[p.COLUMNS['amount']] = 120
    if change=='target': reader.rows[0][4] += 1
    elif change=='identity': reader.rows[0][0] = 'other'
    else: store.data['catalog']['categories'][0]['active'] = False
    from app.monthly_projection import ProjectionError
    with pytest.raises((StateError,ProjectionError)): p.validate_correction(p.snapshot_from_row(row,entry),entry,service)
    assert db.calls == []


def test_money_link_preview_uses_existing_capacity_validator_and_never_posts_or_saves():
    from test_amazon_money_review import exception
    store,ledger,_,record,service = exception()
    ledger.rows['支出明細']['legacy'] = ['legacy','2026-01-01','Synthetic shop','Existing item',1000,
        '食費','食品','現金','Amazon','','','Owner note','active']
    choices = {'既存明細へ紐付け':dict(action='link',related_id='',expense_ids=['legacy'])}
    entry = p.make_money_case(service,record.money_id,choices)
    before = deepcopy((store.data,ledger.rows,ledger.calls))
    row = registered(entry);row[p.COLUMNS['action']] = next(iter(choices))
    result = p.validate_money(p.snapshot_from_row(row,entry),entry,service)
    assert result['financial_write_count'] == 0 and result['native_proposal']['state'] == 'preview_only'
    assert result['native_proposal']['alias']['expense_ids'] == ['legacy']
    assert (store.data,ledger.rows,ledger.calls) == before
    ledger.rows['支出明細']['legacy'][11] = 'Concurrent owner note'
    with pytest.raises(StateError,match='native_snapshot_changed'): p.validate_money(p.snapshot_from_row(row,entry),entry,service)


def test_native_notice_cannot_be_converted_to_accounting_by_the_common_ui():
    from app.amazon_money_notices import notice, save_notices
    from app.amazon_money_review import MoneyError, MoneyReviews
    from test_amazon_money import setup
    store,ledger,writer = setup()
    value = notice('synthetic','synthetic-mail-id',b'synthetic notice','money_card_partial')
    save_notices(store,[value],dry_run=False)
    service = MoneyReviews(writer)
    choices = {'確認済み':dict(action='acknowledge',related_id='',expense_ids=[]),
               '計上への不正変更':dict(action='separate',related_id='',expense_ids=[])}
    entry = p.make_money_case(service,value['notice_id'],choices)
    row = registered(entry);row[p.COLUMNS['action']] = '確認済み'
    before = deepcopy((store.data,ledger.rows,ledger.calls))
    result = p.validate_money(p.snapshot_from_row(row,entry),entry,service)
    assert result['native_proposal']['state'] == 'preview_only' and result['financial_write_count'] == 0
    from test_receipt_hosted_connection import script
    assert script([dict(action='snapshot',row=row,entry=entry)])['errors'] == []
    row[p.COLUMNS['action']] = '計上への不正変更'
    with pytest.raises(MoneyError,match='money_notice_no_posting'): p.validate_money(p.snapshot_from_row(row,entry),entry,service)
    assert (store.data,ledger.rows,ledger.calls) == before


@pytest.mark.parametrize('http_ports',[False,True])
def test_actual_native_intake_registration_claim_result_shares_existing_tables(http_ports):
    from test_receipt_hosted_connection import script, hosted
    entry = case()
    result = script([hosted('intake',entry=entry,row=p.make_row(entry))],ui_width=112,http_ports=http_ports)
    assert result['errors'] == [] and len(result['cases']) == 2 and len(result['requests']) == 1
    row = result['ui'][0];row[8] = 'register:'+entry['request_id'];row[p.COLUMNS['amount']] = 100
    keys=('cases','requests','ui','ui_width','properties')
    state={k:result[k] for k in keys}
    result = script([dict(action='register',request_id=entry['request_id'])],http_ports=http_ports,**state)
    assert result['errors'] == [] and result['driveGets'] == result['gateGets'] == 0
    request = result['requests'][1]
    import json
    assert json.loads(request[5]) == p.snapshot_from_row(row,entry)
    state={k:result[k] for k in keys}
    claimed = script([hosted('claim',request_id=entry['request_id'],before=request)],http_ports=http_ports,**state)
    assert claimed['errors'] == []
    final = dict(request_id=entry['request_id'],snapshot_digest=request[6],state='検証済み・未記帳',
                 issues=[],posting_authority=False,financial_write_count=0,purpose=entry['purpose'])
    state={k:claimed[k] for k in keys}
    done = script([hosted('finish',request_id=entry['request_id'],before=claimed['requests'][1],result=final)],
                  http_ports=http_ports,**state)
    assert done['errors'] == [] and done['requests'][1][7] == final['state']
    assert done['ui'][0][p.COLUMNS['amount']] == 100 and done['ui'][0][:6] == row[:6]


def test_multiple_native_no_source_cases_do_not_share_empty_source_ownership():
    from test_receipt_hosted_connection import script, hosted
    entries = [case(),p.make_case('correction','another-native-key',dict(state='waiting'))]
    result = script([hosted('intake',entry=e,row=p.make_row(e)) for e in entries],ui_width=112,http_ports=True)
    assert result['errors'] == [] and len(result['ui']) == 2
    for row,e in zip(result['ui'],entries): row[8]='register:'+e['request_id']
    state={k:result[k] for k in ('cases','requests','ui','ui_width','properties')}
    registered_both = script([dict(action='register',request_id=e['request_id']) for e in entries],http_ports=True,**state)
    assert registered_both['errors'] == [] and len(registered_both['requests']) == 3


def test_native_metadata_result_cannot_claim_financial_success_or_another_purpose():
    from test_receipt_hosted_connection import script, hosted
    entry = case('money')
    result = script([hosted('intake',entry=entry,row=p.make_row(entry))],ui_width=112)
    row=result['ui'][0];row[8]='register:'+entry['request_id']
    state={k:result[k] for k in ('cases','requests','ui','ui_width','properties')}
    result=script([dict(action='register',request_id=entry['request_id'])],**state)
    state={k:result[k] for k in ('cases','requests','ui','ui_width','properties')}
    claimed=script([hosted('claim',request_id=entry['request_id'],before=result['requests'][1])],**state)
    before=claimed['requests'][1]
    result=dict(request_id=entry['request_id'],snapshot_digest=before[6],state='検証済み・未記帳',issues=[],
                posting_authority=False,financial_write_count=0,purpose='ACCOUNTING_POST')
    state={k:claimed[k] for k in ('cases','requests','ui','ui_width','properties')}
    denied=script([hosted('finish',request_id=entry['request_id'],before=before,result=result)],**state)
    assert denied['errors'] == ['review_purpose_result_invalid']
    marker=dict(result,state='記帳照合中',financial_write_count=None,purpose=entry['purpose'],plan_digest='a'*64)
    denied=script([hosted('writing',request_id=entry['request_id'],before=before,result=marker)],**state)
    assert denied['errors'] == ['review_purpose_result_invalid'] and denied['writes'] == 0


def test_upgrade_plan_appends_only_approved_fields_and_preserves_first98_and_history():
    from test_receipt_hosted_connection import script, hosted
    from test_receipt_review_migration import fixture
    from app.receipt_review_migration import prepare
    old = prepare(fixture())['cases'][0]
    intake = script([hosted('intake',entry=old['entry'],row=old['row'])])
    before=deepcopy(intake)
    plan=script([dict(action='purpose_upgrade_plan')],cases=intake['cases'],ui=intake['ui'],requests=intake['requests'])
    assert plan['errors'] == [] and plan['writes'] == 0 and plan['cases'] == before['cases'] and plan['requests'] == before['requests']
    change=plan['outputs'][0]['changes'][0]
    assert change['column'] == 98 and change['values'] == ['ACCOUNTING_POST']+['']*13
    assert plan['ui'] == before['ui'] and plan['outputs'][0]['header_append'] == list(p.HEADERS)
    assert plan['outputs'][0]['preserved_prefix_digest'] == digest(before['ui'])
    requests=script([dict(action='purpose_upgrade_requests',plan=plan['outputs'][0],sheet_id=123)])
    assert requests['errors']==[] and requests['writes']==0
    for request in requests['outputs'][0]:
        if 'updateCells' in request:assert request['updateCells']['range']['startColumnIndex']==98
    after=[p.extend_general_row(r) for r in before['ui']]
    verified=script([dict(action='purpose_upgrade_verify',before=before['ui'],after=after)])
    assert verified['errors']==[] and verified['outputs'][0]['financial_write_count']==0
    after[0][7]='Unintended draft change'
    assert script([dict(action='purpose_upgrade_verify',before=before['ui'],after=after)])['errors']==['review_purpose_upgrade_readback_changed']


def upgrade_fixture():
    from test_receipt_hosted_connection import script,hosted
    from test_receipt_review_migration import fixture
    from app.receipt_review_migration import prepare
    old=prepare(fixture())['cases'][0]
    intake=script([hosted('intake',entry=old['entry'],row=old['row'])])
    return dict(cases=intake['cases'],requests=intake['requests'],ui=intake['ui'],ui_width=98,
        config=dict(enabled=False),properties=dict(RECEIPT_REVIEW_REGISTER_ENABLED='false'))


def test_locked_upgrade_preserves_inputs_raw_formula_format_protection_catalog_and_history():
    from test_receipt_hosted_connection import script
    state=upgrade_fixture();before=deepcopy(state)
    result=script([dict(action='purpose_upgrade_apply')],**state,
        prefix_cell_metadata=dict(userEnteredValue=dict(formulaValue='="Retained formula"'),userEnteredFormat=dict(wrapStrategy='WRAP'),note='Retained note',dataValidation=dict(strict=True)),
        protections=[dict(protectedRangeId=7,range=dict(sheetId=1,startColumnIndex=81,endColumnIndex=96))])
    assert result['errors']==[] and result['writes']==1 and result['ui_width']==112
    assert result['ui'][0][:98]==before['ui'][0] and result['ui'][0][98:]==['ACCOUNTING_POST']+['']*13
    assert result['cases']==before['cases'] and result['requests']==before['requests']
    assert result['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']=='false'
    assert 'RECEIPT_REVIEW_STOPPED' not in result['properties']
    assert result['outputs'][0]['preserved_prefix_digest']==digest(before['ui'])
    assert result['outputs'][0]['financial_write_count']==0 and not result['outputs'][0]['creates_sheets']
    assert result['driveGets']==result['gateGets']==0


@pytest.mark.parametrize('fault',['before','after','readback'])
def test_upgrade_response_unknown_keeps_stop_and_never_replays_column_append(fault):
    from test_receipt_hosted_connection import script
    state=upgrade_fixture()
    result=script([dict(action='purpose_upgrade_apply')],**state,fault=fault)
    assert result['errors'] and result['writes']==1
    assert result['properties']['RECEIPT_REVIEW_STOPPED'].startswith('unified_upgrade_started:')
    again=script([dict(action='purpose_upgrade_apply')],**{k:result[k] for k in ('cases','requests','ui','ui_width','properties')},config=dict(enabled=False))
    assert again['errors']==['review_purpose_upgrade_requires_stopped_intake'] and again['writes']==0
    assert again['ui_width']==result['ui_width'] and again['ui']==result['ui']


@pytest.mark.parametrize('change',['owner_input','property','formula','format','protection','enabled','registration','stop','wrong_machine','book_owner'])
def test_upgrade_stops_on_concurrent_edit_or_missing_preconditions(change):
    from test_receipt_hosted_connection import script
    state=upgrade_fixture();extra={}
    if change=='owner_input':extra['upgrade_owner_race']=True
    if change=='property':extra['upgrade_property_race']=True
    if change in {'formula','format'}:extra['upgrade_prefix_race']=change
    if change=='protection':extra['upgrade_protection_race']=True
    if change=='enabled':state['config']['enabled']=True
    if change=='registration':state['properties']['RECEIPT_REVIEW_REGISTER_ENABLED']='true'
    if change=='stop':state['properties']['RECEIPT_REVIEW_STOPPED']='existing permanent stop'
    if change=='book_owner':extra['sheet_owner']='another@synthetic.invalid'
    if change=='wrong_machine':state['ui'][0][81]='another case'
    result=script([dict(action='purpose_upgrade_apply')],**state,**extra)
    assert result['errors']
    assert result['writes']==int(change in {'owner_input','property','formula','format','protection'})
    if change in {'owner_input','property','formula','format','protection','stop'}:assert result['properties']['RECEIPT_REVIEW_STOPPED']


def test_upgrade_does_not_displace_an_existing_pending_registration():
    import json
    from test_receipt_hosted_connection import script
    from app.receipt_review_cases import snapshot_from_row
    state=upgrade_fixture();entry=json.loads(state['cases'][1][4]);row=deepcopy(state['ui'][0])
    row[8]='register:'+entry['request_id'];snapshot=snapshot_from_row(row,entry)
    text=json.dumps(snapshot,ensure_ascii=True,sort_keys=True,separators=(',',':'))
    state['requests'].append([entry['request_id'],entry['case_id'],entry['source']['source_id'],entry['source']['version'],entry['source']['sha256'],text,digest(snapshot),'受付済み','','2026-01-01T00:00:00.000Z'])
    result=script([dict(action='purpose_upgrade_apply')],**state)
    assert result['errors']==['review_purpose_upgrade_pending_no_retry'] and result['writes']==0
    assert result['requests']==state['requests'] and result['ui_width']==98


@pytest.mark.parametrize('kind',list(p.KINDS))
def test_native_result_formula_keeps_same_case_source_purpose_and_balanced_syntax(kind,monkeypatch):
    from test_receipt_hosted_connection import script
    if kind=='legacy_manual':
        from test_receipt_purpose_owner import manual_rig
        entry=manual_rig(monkeypatch)[7]
    else:
        entry = case(kind,hold_reason='LEGACY_UNMAPPED_HOLD') if kind in {'hold','intake','medical','pdf_structure','pdf_metadata','pdf_accounting'} else case(kind)
    result=script([dict(action='purpose_formula',entry=entry)])
    assert result['errors'] == []
    formula=result['outputs'][0]
    quoted=False;depth=0
    for char in formula:
        if char=='"':quoted=not quoted
        if not quoted:
            depth+=int(char=='(')-int(char==')')
            assert depth>=0
    assert not quoted and depth==0
    if not entry['hold_reason']:
        assert 'baseline_digest' in formula and 'purpose' in formula and 'snapshot_digest' in formula
