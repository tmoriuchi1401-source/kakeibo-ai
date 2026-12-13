"""Same frozen request -> durable financial intent -> real writer/Script.

Synthetic memory Google only. No grant installation or real financial call.
"""
from copy import deepcopy
from hashlib import sha256
import json
import time
from types import SimpleNamespace

import pytest

from app import receipt_manual_posting as m
from app.drive_run_state import StateError
from app.receipt_hosted import KEY, ReceiptOwner
from app.receipt_reimport_production import digest as manifest_digest
from test_receipt_purpose_owner import manual_rig, manual_register, review_only_plan, register
from test_receipt_hosted_connection import script
from test_receipt_hosted import RAW


def rig(monkeypatch, *, linked=False, receipt_payment='PayPay'):
    runtime, transport, ai, port, db, _, parent, entry, _, _ = manual_rig(monkeypatch)
    native = runtime.owner.store
    manifest = deepcopy(native.value['manifest']);manifest.update(folder_id='synthetic-folder-b', owner_email='owner@synthetic.invalid')
    native.expected_digest = manifest_digest(manifest)
    value = deepcopy(native.value);value['manifest'] = manifest;native.save(value)
    transport.binding = SimpleNamespace(file_id='synthetic-native-state')
    if linked:
        from app.receipt_draft_reconciliation import replacement
        proof=json.loads(entry['native_snapshot_json']);old=proof['before']['import_rows'][0]
        expense=deepcopy(db.rows['支出明細'][1]);expense[:3]=['synthetic-reviewed-paypay',old[4],old[5]]
        expense[4]=old[6];expense[7:11]=['PayPay','PayPay','','paypay:synthetic-reviewed']
        payment=deepcopy(old);payment[:4]=[expense[10],old[1],'PayPay','synthetic-reviewed'];payment[7:10]=['PayPay','auto_expense',expense[0]]
        db.rows['支出明細'].append(expense);db.rows['取込データ'].append(payment)
        witness=dict(owner_same_payment=True,expense_row=deepcopy(expense),import_row=deepcopy(payment),decision_reference='Synthetic same-payment owner decision')
        entry=replacement(entry,dict(entry['source'],version=str(int(entry['source']['version'])+1)),proof['before'],existing_payment=witness)
    review_only_plan(runtime, entry);runtime.stage_native(entry)
    if linked:
        row=port.state['ui'][0];row[9:18]=['Product A',1,500,'食費','食品','商品','指定なし','採用',False]
        row[18:27]=['Product B',1,868,'食費','食品','商品','指定なし','採用',False]
        rid=register(port,entry,dict(kind='一般（非医療）',date=old[4],merchant=old[5],amount=old[6],payment=receipt_payment))
    else:rid = manual_register(port, entry)
    runtime.register(rid)
    row = port.read(rid)['row'];snapshot = json.loads(row[5])
    port.state['ui'][0][4:6] = [1368, 0]  # Fake Sheets calculation; formula syntax is checked separately.
    formulas = script([dict(action='manual_formulas', entry=entry)])['outputs'][0]
    port.state['formula_cells'] = {f'2:{n+5}': f for n, f in enumerate(formulas)}
    original_call = port.call
    def keep_formulas(command):
        saved = deepcopy(port.state['formula_cells'])
        try:return original_call(command)
        finally:port.state['formula_cells'] = saved
    port.call = keep_formulas;port.bootstrap_transport = transport
    financial = runtime.writer.prepare_manual(entry, snapshot)
    plan = dict(schema=m.SCHEMA, native_file_id=transport.binding.file_id, native_sha256=sha256(native.payload).hexdigest(),
                spreadsheet_id=native.spreadsheet_id, entries=[dict(entry=entry, row=row,
                request=deepcopy(native.value[KEY]['requests'][rid]), effect=m.effect(financial))],
                approval_reference='Synthetic explicit fixed manual posting approval', not_before=int(time.time())-10, expires_at=int(time.time())+3600)
    calls = [];fault = {}
    def post_validated(action, rid, file_id, payload_sha256):
        calls.append(action)
        if fault.get('before') == action:raise TimeoutError('synthetic before delivery')
        answer = port.call(dict(action='manual_post', command=dict(action=action, request_id=rid, file_id=file_id, payload_sha256=payload_sha256)))
        if fault.get('after') == action:raise TimeoutError('synthetic lost delivered response')
        return answer
    port.post_validated = post_validated
    def validate(e, s):
        result = runtime.purpose_services.validate(s, e)
        assert result['state'] == '検証済み・未記帳' and result['issues'] == []
    args = dict(writer=runtime.writer, port=port, guard=runtime.writer.authority.check, validate=validate, fresh=lambda e: None, apply=True)
    return runtime, native, plan, args, port, db, parent, ai, calls, fault


def test_existing_registered_uuid_posts_through_real_store_writer_and_script_once(monkeypatch):
    runtime, native, plan, args, port, db, parent, ai, calls, _ = rig(monkeypatch)
    rid = plan['entries'][0]['entry']['request_id'];before = deepcopy(native.value);ui = deepcopy(port.state['ui']);old = deepcopy(db.rows)
    assert m.post(native, plan, **args)['written'] == 1
    state = ReceiptOwner(native).read();request = state['requests'][rid];intent = request['posting']
    assert {k: v for k, v in request.items() if k != 'posting'} == before[KEY]['requests'][rid]
    assert intent['phase'] == 'complete' and intent['before_row'] == plan['entries'][0]['row']
    assert intent['finished_row'][:7] == intent['before_row'][:7] and intent['finished_row'][7] == '記帳済み'
    assert intent['result']['exact_readback'] and intent['result']['additional_expense_rows'] == 2
    assert intent['result']['financial_write_count'] == db.calls == 4
    assert port.state['ui'] == ui and db.rows['要確認'] == old['要確認'] and db.rows['支出明細'][1] == old['支出明細'][1]
    assert calls == ['inspect', 'begin', 'finish'] and ai.analyze_receipt.call_count == 0
    assert state['financial_write_enabled'] is False  # No general financial activation.
    owned = state['records'][plan['entries'][0]['entry']['source']['source_id']]
    assert owned['state'] == 'posted' and owned['source'] == plan['entries'][0]['entry']['source']
    assert owned['source']['classification'] == 'unknown'  # Preserve privacy evidence; never relabel it normal.
    from app.receipt_confirmation import ReceiptConfirmation
    from app.models import ReceiptResult
    with pytest.raises(ValueError, match='統合確認'):
        ReceiptConfirmation(native, db, lambda *_: None)._plan(dict(kind='normal', source=owned['source']),
            ReceiptResult.model_validate(owned['parsed']), '')
    with pytest.raises(StateError):m.post(native, plan, **args)
    assert db.calls == 4 and calls == ['inspect', 'begin', 'finish']


def test_preview_reads_real_script_display_and_native_plan_without_mutating_anything(monkeypatch):
    _, native, plan, args, port, db, parent, ai, calls, _ = rig(monkeypatch)
    before = deepcopy((native.value, port.state, db.rows, parent.value));args['apply'] = False
    assert m.post(native, plan, **args)['written'] == 0
    assert (native.value, port.state, db.rows, parent.value) == before
    assert calls == ['inspect'] and db.calls == ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('receipt_payment',['PayPay','Smart Code'])
def test_same_payment_posts_only_receipt_link_and_preserves_existing_expense_and_validation(monkeypatch,receipt_payment):
    _,native,plan,args,port,db,_,ai,calls,_=rig(monkeypatch,linked=True,receipt_payment=receipt_payment)
    old=deepcopy(db.rows);rid=plan['entries'][0]['entry']['request_id'];old_request=deepcopy(native.value[KEY]['requests'][rid])
    assert plan['entries'][0]['effect']['expense_rows']==0 and plan['entries'][0]['effect']['write_count']==2
    assert m.post(native,plan,**args)['written']==1
    request=ReceiptOwner(native).read()['requests'][rid]
    assert request['posting']['result']['additional_expense_rows']==0
    assert request['posting']['result']['linked_expense_id']==old['支出明細'][-1][0]
    assert {k:v for k,v in request.items() if k!='posting'}==old_request
    assert db.rows['支出明細']==old['支出明細'] and db.rows['取込データ'][-1]==old['取込データ'][-1]
    assert db.calls==2 and ai.analyze_receipt.call_count==0 and calls==['inspect','begin','finish']


@pytest.mark.parametrize('broken', [False,True])
def test_display_updates_only_three_derived_cells_and_preserves_uuid_input_and_history(monkeypatch,broken):
    _,native,plan,_,port,db,_,ai,_,_=rig(monkeypatch)
    rid=plan['entries'][0]['entry']['request_id'];entry=plan['entries'][0]['entry'];before=deepcopy((native.value,port.state,db.rows))
    command=dict(action='manual_post',command=dict(action='display',request_id=rid,file_id=plan['native_file_id'],payload_sha256=sha256(native.payload).hexdigest()))
    answer=script([command],**port.state,bootstrap_file_id=plan['native_file_id'],bootstrap_state_text=native.payload.decode(),
        drive_bytes=list(RAW),http_ports=True,manual_formula_fault=broken)
    assert answer['cases']==port.state['cases'] and answer['requests']==port.state['requests'] and answer['ui']==port.state['ui']
    assert len(answer['formulas'])==3 and db.calls==ai.analyze_receipt.call_count==0
    assert (native.value,port.state,db.rows)==before
    if broken:
        assert answer['errors']==['manual_display_formula_changed'] and answer['properties']['RECEIPT_REVIEW_STOPPED'].startswith('manual_display:')
    else:
        assert answer['outputs'][0]==dict(request_id=rid,verified=True,financial_write_count=0)
        assert 'RECEIPT_REVIEW_STOPPED' not in answer['properties']


@pytest.mark.parametrize('where,when', [('begin','before'), ('begin','after'), ('finish','before'), ('finish','after')])
def test_lost_response_never_reclaims_registration_replays_finance_or_clears_fence(monkeypatch, where, when):
    _, native, plan, args, port, db, _, ai, calls, fault = rig(monkeypatch)
    fault[when] = where
    with pytest.raises(TimeoutError):m.post(native, plan, **args)
    rid = plan['entries'][0]['entry']['request_id'];request = native.value[KEY]['requests'][rid]
    assert request['posting']['phase'] == ('writer_started' if where == 'begin' else 'publishing')
    assert request['posting']['before_request'] == plan['entries'][0]['request']
    count = db.calls
    with pytest.raises(StateError):ReceiptOwner(native)
    with pytest.raises(StateError):m.post(native, plan, **args)
    assert db.calls == count == (0 if where == 'begin' else 4) and ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('fault', [('before',2), ('after',2)])
def test_partial_financial_writer_stays_fenced_with_exact_original_plan(monkeypatch, fault):
    _, native, plan, args, _, db, _, ai, calls, _ = rig(monkeypatch)
    db.fault = fault
    with pytest.raises(StateError):m.post(native, plan, **args)
    assert calls == ['inspect', 'begin'] and db.calls == 2
    with pytest.raises(StateError):ReceiptOwner(native)
    assert ai.analyze_receipt.call_count == 0


@pytest.mark.parametrize('field', ['native', 'effect', 'row', 'entry', 'source', 'stop', 'parent', 'ui', 'formula'])
def test_fixed_target_or_execution_mismatch_denies_before_any_effect(monkeypatch, field):
    _, native, plan, args, port, db, parent, _, calls, _ = rig(monkeypatch)
    if field == 'native':native.value['synthetic_new_history'] = True;native.save(native.value)
    elif field == 'effect':plan['entries'][0]['effect']['write_count'] += 1
    elif field == 'row':plan['entries'][0]['row'][6] = 'f'*64
    elif field == 'entry':plan['entries'][0]['entry']['request_id'] = '11111111-1111-4111-8111-111111111111'
    elif field == 'source':args['fresh'] = lambda _: m.require(False)
    elif field == 'stop':port.state['properties']['RECEIPT_REVIEW_STOPPED'] = 'synthetic-permanent-stop'
    elif field == 'parent':parent.fail('receipts')
    elif field == 'ui':port.state['ui'][0][7] += ' competing input'
    elif field == 'formula':port.state['formula_cells']['2:6'] = '=synthetic_wrong_formula'
    before = deepcopy((native.value, db.rows, port.state))
    with pytest.raises((StateError, KeyError)):m.post(native, plan, **args)
    assert (native.value, db.rows, port.state) == before and db.calls == 0
    assert all(action == 'inspect' for action in calls)


def test_compressed_configuration_bounds_and_credential_isolation(monkeypatch):
    _, _, plan, _, _, _, _, _, _, _ = rig(monkeypatch)
    env = dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_manual_posting=m.pack_plan(plan))),
               GEMINI_API_KEY='synthetic-ai', GOOGLE_GMAIL_TOKEN_JSON='synthetic-mail', BANK_AUDIT_KEY_JSON='synthetic-bank')
    assert m.configuration(env) == plan
    scoped = m.scoped_environment(env)
    assert scoped['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'] == env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
    assert not set(scoped) & {'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_AUDIT_KEY_JSON'}
    info = json.loads(env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']);info['review_manual_posting']['record_digest'] = 'f'*64
    with pytest.raises(StateError):m.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(info)))


def test_legitimate_card_append_after_approval_uses_fresh_baseline_inside_same_owner(monkeypatch):
    _, native, plan, args, _, db, parent, _, calls, _ = rig(monkeypatch)
    # The approved target/native snapshot is unchanged. Only unrelated card
    # imports and their completed parent history progress before receipt apply.
    parent.complete('receipts', dict(written=0), 0)
    parent.begin('aupay_card', 'b'*32)
    added = [[f'aupaycard-mail:synthetic:{i:03}', 'synthetic card row'] for i in range(5)]
    db.rows['取込データ'].extend(deepcopy(added))
    parent.complete('aupay_card', dict(written=5), 0)
    parent.begin('receipts', 'c'*32);args['writer'].authority.attempt = 'c'*32
    args['writer'].authority.env['RECEIPT_PARENT_ATTEMPT'] = 'c'*32
    assert m.post(native, plan, **args)['written'] == 1
    assert db.rows['取込データ'][-5:] == added and calls == ['inspect','begin','finish']


@pytest.mark.parametrize('changed', ['event', 'attempt', 'actor', 'scope', 'mode', 'expired', 'not_started', 'native'])
def test_bad_financial_launch_is_rejected_before_parent_pending(monkeypatch, tmp_path, changed):
    from app import production_flow as flow, receipt_confirmation_production as context
    _, native, plan, _, _, db, parent, _, calls, _ = rig(monkeypatch)
    parent.complete('receipts', dict(written=0), 0)
    env = dict(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source', GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        GITHUB_REPOSITORY='tmoriuchi1401-source/kakeibo-ai', MANUAL_SCOPE='drive_receipts', MANUAL_MODE='apply')
    if changed == 'event':env['GITHUB_EVENT_NAME'] = 'schedule'
    elif changed == 'attempt':env['GITHUB_RUN_ATTEMPT'] = '2'
    elif changed == 'actor':env['GITHUB_TRIGGERING_ACTOR'] = 'another-owner'
    elif changed == 'scope':env['MANUAL_SCOPE'] = 'core'
    elif changed == 'mode':env['MANUAL_MODE'] = 'preview'
    elif changed == 'expired':plan['not_before'] = int(time.time())-7200;plan['expires_at'] = int(time.time())-3600
    elif changed == 'not_started':plan['not_before'] = int(time.time())+3600;plan['expires_at'] = int(time.time())+7200
    elif changed == 'native':plan['native_sha256'] = 'f'*64
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'] = json.dumps(dict(review_manual_posting=m.pack_plan(plan)))
    monkeypatch.setattr(context, 'open_context', lambda *_: (None,native,None,None))
    before = (parent.payload, native.payload)
    with pytest.raises(StateError):flow.assemble(env,tmp_path,apply=True,bank_apply=False,ledger=parent)['receipts']()
    assert (parent.payload,native.payload) == before and db.calls == 0 and calls == []
    assert all(v['phase'] == 'ready' for v in parent.value['sources'].values())


def test_parent_preview_keeps_owner_locally_and_does_not_launch_a_child(monkeypatch):
    from app import production_flow as flow
    env = dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_manual_posting={'typed':'synthetic'})),
        GEMINI_API_KEY='synthetic-ai', GOOGLE_GMAIL_TOKEN_JSON='synthetic-mail')
    monkeypatch.setattr(m, 'configuration', lambda e: {'typed':'synthetic'})
    seen = []
    def preview(current):
        seen.append(current);return dict(written=0)
    monkeypatch.setattr(m, 'preview_from_environment', preview)
    monkeypatch.setattr(flow.subprocess, 'run', lambda *_a,**_kw: pytest.fail('preview must stay in parent'))
    assert flow.invoke('receipts',apply=False,env=env) == dict(written=0)
    assert len(seen) == 1 and seen[0]['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'] == env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
    assert not {'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON'} & seen[0].keys()


def test_actual_parent_reservation_sanitizer_child_factory_and_real_script_protocol(monkeypatch, tmp_path):
    from app import production_flow as flow, production_source as source, receipt_hosted as hosted
    from app import receipt_confirmation_production as context, receipt_purpose_owner as purposes, receipt_hosted_review as review, google_clients as clients
    from app.receipt_hosted_writer import ProductionReceiptAuthority
    import os
    runtime, native, plan, args, port, db, parent, ai, calls, _ = rig(monkeypatch)
    parent.complete('receipts', dict(written=0), 0)
    env = dict(runtime.writer.authority.env, GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_RUN_ATTEMPT='1',
        GITHUB_ACTOR='tmoriuchi1401-source', GITHUB_TRIGGERING_ACTOR='tmoriuchi1401-source',
        MANUAL_SCOPE='drive_receipts', MANUAL_MODE='apply',
        RECEIPT_CONFIRMATION_BINDING='synthetic-binding', RECEIPT_HOSTED_REVIEW_BINDING='synthetic-owner-binding',
        GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(review_manual_posting=m.pack_plan(plan), review_only_plan=native.value[KEY]['review_only_plan'])),
        GEMINI_API_KEY='synthetic-never-ai', GOOGLE_GMAIL_TOKEN_JSON='synthetic-never-mail',
        BANK_AUDIT_KEY_JSON='synthetic-never-bank', AUPAY_CARD_RECURRING_AUTHORITY_JSON='synthetic-never-card')
    env.pop('RECEIPT_PARENT_ATTEMPT')
    settings = SimpleNamespace(spreadsheet_id=native.spreadsheet_id, receipt_drive_folder_id='distinct-normal-inbox', validate=lambda **_: None)
    verify_calls = []
    def verify(s, folder):
        assert folder == native.value['manifest']['folder_id'] and folder != settings.receipt_drive_folder_id
        verify_calls.append(s['source_id']);return dict(version=s['version'])
    monkeypatch.setattr(context, 'open_context', lambda *_: (settings, native, db, verify))
    monkeypatch.setattr(hosted, 'production_authority', lambda _, e: ProductionReceiptAuthority(e, parent))
    monkeypatch.setattr(hosted, 'pdf_source_unowned', lambda *_: True)
    monkeypatch.setattr(purposes, 'open_services', lambda *_a, **_kw: runtime.purpose_services)
    monkeypatch.setattr(review, 'open_review', lambda *_: port)
    class Reader:
        def files(self):return self
        def get(self, **kw):
            s = plan['entries'][0]['entry']['source']
            return SimpleNamespace(execute=lambda **_: dict(id=s['source_id'], version=s['version'], mimeType=s['mime_type'],
                parents=[native.value['manifest']['folder_id']], owners=[dict(emailAddress=native.value['manifest']['owner_email'])], trashed=False))
    monkeypatch.setattr(clients, 'read_only_drive_service', lambda: Reader())
    class FinancialSheets:
        def spreadsheets(self):return self
        def values(self):return self
        def get(self, **kw):
            return SimpleNamespace(execute=lambda **_: dict(values=db.sheet_rows(kw['range'], render=kw['valueRenderOption'])))
    db.sid = native.spreadsheet_id;db.svc = FinancialSheets();db._execute_sheet_read = lambda fn: fn().execute(num_retries=0)
    monkeypatch.setattr(source, 'SheetsDB', lambda *_a, **_kw: db)
    monkeypatch.setattr(source, 'make_receipt_pipeline', lambda *_: pytest.fail('AI/ordinary intake must not be constructed'))
    real_process_run = flow.subprocess.run;seen = []
    def child(command, **kw):
        # Node exercises the actual candidate Script in this same test; do not
        # intercept it as though it were the financial Python subprocess.
        if command[0] == 'node':return real_process_run(command, **kw)
        assert command[-2:] == ['receipts', 'apply'];e = kw['env'];seen.append(deepcopy(e))
        assert not set(e) & {'GEMINI_API_KEY','GOOGLE_GMAIL_TOKEN_JSON','BANK_AUDIT_KEY_JSON','AUPAY_CARD_RECURRING_AUTHORITY_JSON'}
        assert e['GOOGLE_RECEIPT_OWNER_TOKEN_JSON'] == env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']
        with monkeypatch.context() as child_env:
            for key, value in e.items():child_env.setenv(key, str(value))
            try:result = source.receipts(settings, apply=True)
            except Exception as error:raise AssertionError(getattr(error, 'receipt_diagnostics', {})) from error
        return SimpleNamespace(returncode=0, stdout=json.dumps(result), stderr='')
    monkeypatch.setattr(flow.subprocess, 'run', child)
    result = flow.assemble(env, tmp_path, apply=True, bank_apply=False, ledger=parent)['receipts']()
    assert result['written'] == 1 and len(seen) == 1 and calls == ['inspect','begin','finish']
    assert parent.value['sources']['receipts']['phase'] == 'ready'
    assert all(v['phase'] == 'ready' for v in parent.value['sources'].values())
    assert ReceiptOwner(native).read()['requests'][plan['entries'][0]['entry']['request_id']]['posting']['phase'] == 'complete'
    assert verify_calls and db.calls == 4 and ai.analyze_receipt.call_count == 0
