from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from app import receipt_inbox_confirmation as c,receipt_privacy_gate as g
from app.drive_run_state import StateError
from app.receipt_text_extraction import _ReceiptTextExtraction

RAW=b'original';PNG=b'exact rendered page';SID='synthetic-original-id'
SOURCE=dict(source_id=SID,version='3',sha256=sha256(RAW).hexdigest(),mime_type='application/pdf')

def config():
    return c.checked(dict(schema=c.SCHEMA,reference='owner-chat/frozen-cohort',folder_id='synthetic-inbox-id',sources={SID:dict(
        version='3',sha256=SOURCE['sha256'],size=len(RAW),mime_type='application/pdf',
        page_hashes=[sha256(PNG).hexdigest()],intake=None)}))

def extracted(monkeypatch,text,*,complete=True):
    monkeypatch.setattr(g,'_extract_receipt_text',lambda *a:_ReceiptTextExtraction('extracted','image_ocr',text,observation_complete=complete))
    monkeypatch.setattr('app.receipt_classification_ocr.reread_classification',lambda *a,**k:None)

def test_declaration_is_exact_source_and_payload_scoped(monkeypatch):
    extracted(monkeypatch,'店舗名 100')
    assert not g.evaluate_receipt_privacy(PNG,'image/png').gemini_allowed
    with c.scope(config(),SOURCE,RAW):
        result=g.evaluate_receipt_privacy(PNG,'image/png')
        assert result.gemini_allowed and result.reason_code==c.REASON
        g.require_receipt_ai_permission(PNG,'image/png')
        assert not g.evaluate_receipt_privacy(b'new page','image/png').gemini_allowed
    assert not g.evaluate_receipt_privacy(PNG,'image/png').gemini_allowed
    for key,value in [('source_id','new-arrival-id'),('version','4'),('sha256','f'*64),('mime_type','image/png')]:
        source=dict(SOURCE,**{key:value})
        with c.scope(config(),source,RAW):assert not g.evaluate_receipt_privacy(PNG,'image/png').gemini_allowed
    with pytest.raises(StateError):
        with c.scope(config(),SOURCE,b'changed bytes'):pass

@pytest.mark.parametrize('text',['病院 診療 患者負担額 3250円','給与支給明細 基本給 200000円',
    '店舗名 生年月日 2000/01/01 合計100円','個人番号 123456789012','口座番号 1234567',
    '処方 調剤 合計100円','健康保険 控除 100円',''])
def test_actual_sensitive_content_and_failed_observation_win(monkeypatch,text):
    extracted(monkeypatch,text)
    with c.scope(config(),SOURCE,RAW):
        assert not g.evaluate_receipt_privacy(PNG,'image/png').gemini_allowed
        with pytest.raises(g.ReceiptPrivacyBlocked):g.require_receipt_ai_permission(PNG,'image/png')

def test_known_sensitive_and_incomplete_observation_never_relaxed(monkeypatch):
    extracted(monkeypatch,'店舗名 合計100円',complete=False)
    with c.scope(config(),SOURCE,RAW):assert not g.evaluate_receipt_privacy(PNG,'image/png').gemini_allowed
    extracted(monkeypatch,'店舗名 合計100円')
    with c.scope(config(),SOURCE,RAW):
        for kind in ['medical','payroll','sensitive_unknown']:
            assert not g.evaluate_receipt_privacy(PNG,'image/png',known_source_classification=kind).gemini_allowed

@pytest.mark.parametrize('old_version',['3','1'])
@pytest.mark.parametrize('old_choice',['','一般の買物'])
def test_existing_kind_answer_preserves_old_snapshot_and_requests(old_version,old_choice):
    from app.receipt_confirmation import review_id,INTAKE_CLOSED_NO_EFFECT_REASON
    from app.page_receipt_model import digest
    old_source=dict(SOURCE,version=old_version)
    key=review_id('intake',old_source)
    item=dict(kind='intake',source=old_source,folder_id='synthetic-inbox-id',status='waiting',inputs=['']*7+[old_choice],
              reason='original question',gate=dict(classification='sensitive_unknown'))
    expected=deepcopy(item);expected.update(status='closed_machine',reason=INTAKE_CLOSED_NO_EFFECT_REASON)
    cfg=config();cfg['sources'][SID]['intake']=dict(key=key,digest=digest(item),closed_digest=digest(expected));cfg=c.checked(cfg)
    request=dict(native_ref=dict(key=key),state='draft');store=SimpleNamespace(value=dict(receipt_hosted_v1=dict(requests={'old-UUID':request})))
    items={key:deepcopy(item)};verified=[]
    def verify(*a):verified.append(a);return dict(version='3')
    review=SimpleNamespace(items=items,store=store,verify_source=verify,save_item=lambda k,x:items.update({k:x}))
    files=[dict(id=SID,version='3',sha256Checksum=SOURCE['sha256'],size=str(len(RAW)),mimeType='application/pdf')]
    assert c.answer_existing(review,cfg,files)==1 and verified
    assert items[key]==expected and request==dict(native_ref=dict(key=key),state='draft')
    assert c.metadata_history(key,items[key],SOURCE,cfg)
    assert not c.metadata_history(key,items[key],dict(SOURCE,source_id='new-arrival-id'),cfg)
    assert c.answer_existing(review,cfg,files)==0
    for state in ['started','held','complete']:
        items[key]=deepcopy(item);request['state']=state
        assert c.answer_existing(review,cfg,files)==0 and items[key]==item

def test_configuration_has_no_global_or_future_source_allow_flag():
    assert c.configuration({}) is None
    cfg=config()
    assert c.configuration(dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({c.KEY:cfg})))==cfg
    for mutation in [dict(cfg,all_sources=True),dict(cfg,sources={}),dict(cfg,schema='always-general')]:
        with pytest.raises(StateError):c.checked(mutation)


def test_actual_confirmation_child_boundary_receives_only_finite_manifest(monkeypatch):
    from app import production_flow as flow
    cfg=config();seen=[]
    def child(command,**kwargs):
        env=kwargs['env'];seen.append(env)
        assert command[-2:]==['app.receipt_confirmation_production','apply']
        assert 'GOOGLE_RECEIPT_OWNER_TOKEN_JSON'not in env and 'GEMINI_API_KEY'not in env
        assert 'GOOGLE_GMAIL_TOKEN_JSON'not in env and 'GITHUB_STEP_SUMMARY'not in env
        assert c.configuration(env)==cfg
        assert json.loads(env[c.SCAN_ENV])==cfg
        assert 'synthetic-private-token'not in env[c.SCAN_ENV]
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(found=0,written=0)),stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps(dict(refresh_token='synthetic-private-token',**{c.KEY:cfg})),
        GEMINI_API_KEY='synthetic-ai-key',GOOGLE_GMAIL_TOKEN_JSON='synthetic-mail-token',GITHUB_STEP_SUMMARY='forbidden')
    assert flow.invoke('receipt_confirmation',apply=True,env=env)==dict(found=0,written=0)
    assert len(seen)==1


def test_sanitized_scan_configuration_remains_strict_and_non_global():
    cfg=config()
    assert c.configuration({c.SCAN_ENV:json.dumps(cfg)})==cfg
    for raw in ['invalid',json.dumps(dict(cfg,all_sources=True)),json.dumps(dict(cfg,sources={}))]:
        with pytest.raises(StateError):c.configuration({c.SCAN_ENV:raw})
    changed=deepcopy(cfg);changed['reference']='different'
    with pytest.raises(StateError):c.configuration({c.SCAN_ENV:json.dumps(changed),'GOOGLE_RECEIPT_OWNER_TOKEN_JSON':json.dumps({c.KEY:cfg})})


@pytest.mark.parametrize('source',['bank','amazon','aupay_card','paypay','receipt_reimport'])
def test_manifest_forwarding_never_extends_to_other_children(monkeypatch,source):
    from app import production_flow as flow
    seen=[]
    def child(command,**kwargs):
        seen.append(kwargs['env'])
        assert c.SCAN_ENV not in kwargs['env'] and 'GOOGLE_RECEIPT_OWNER_TOKEN_JSON'not in kwargs['env']
        return SimpleNamespace(returncode=0,stdout='{"written":0}',stderr='')
    monkeypatch.setattr(flow.subprocess,'run',child)
    env=dict(GOOGLE_RECEIPT_OWNER_TOKEN_JSON=json.dumps({c.KEY:config()}))
    flow.invoke(source,apply=True,env=env)
    assert len(seen)==1

def test_fresh_pdf_render_permission_does_not_outlive_exact_source_scope(monkeypatch):
    from contextlib import contextmanager
    from PIL import Image
    from app.receipt_pdf_units import _render_png
    class Bitmap:
        width=height=2
        def to_pil(self):return Image.new('RGB',(2,2),'white')
        def close(self):pass
    page=SimpleNamespace(render=lambda **k:Bitmap())
    extracted(monkeypatch,'店舗名 100')
    payload=_render_png(page)
    assert not c.content_bound(payload,'image/png')
    with c.scope(config(),SOURCE,RAW):
        assert not c.content_bound(payload,'image/png')
        fresh=_render_png(page)
        assert c.content_bound(fresh,'image/png')
        assert g.evaluate_receipt_privacy(fresh,'image/png').gemini_allowed
    assert not c.content_bound(fresh,'image/png')
    with c.scope(config(),dict(SOURCE,source_id='future-original-id'),RAW):
        fresh=_render_png(page)
        assert not c.content_bound(fresh,'image/png')

def test_existing_scanner_answers_kind_and_routes_only_fixed_multipage(monkeypatch,tmp_path):
    from test_receipt_normal_scan import scanner
    from app import receipt_confirmation_production as scan
    from app.receipt_confirmation import review_id
    from app.page_receipt_model import digest
    raw=SID.encode();source=dict(SOURCE,sha256=sha256(raw).hexdigest())
    file=dict(id=SID,version='3',sha256Checksum=source['sha256'],size=str(len(raw)),mimeType='application/pdf')
    store,db,api,downloads,path,env,_=scanner(monkeypatch,tmp_path,[file])
    key=review_id('intake',source)
    item=dict(kind='intake',source=source,folder_id='synthetic-inbox',status='waiting',reason='kind required',
        gate=dict(classification='sensitive_unknown'),inputs=['']*8)
    store.value['confirmation_items'][key]=deepcopy(item)
    cfg=config();cfg['folder_id']='synthetic-inbox';s=cfg['sources'][SID]
    s.update(sha256=source['sha256'],size=len(raw),intake=dict(key=key,digest=digest(item)))
    env['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps({c.KEY:cfg})
    env.update(PDF_INTAKE_CONFIG_FILE_ID='existing-config-id',PDF_INTAKE_AUTOMATION_ENABLED='false')
    settings=SimpleNamespace(receipt_drive_folder_id='synthetic-inbox',processed_drive_folder_id='processed')
    monkeypatch.setattr(scan,'open_context',lambda *a:(settings,store,db,lambda *a:dict(version='3')))
    monkeypatch.setattr('app.pdf_intake_production.page_count',lambda raw:2)
    monkeypatch.setattr('app.pdf_intake_production.open_ownership_registry',lambda *a:SimpleNamespace(load=lambda:dict(pages={})))
    monkeypatch.setattr('app.pdf_intake_production.Context',lambda *a,**k:SimpleNamespace(store=object()))
    calls=[]
    def observe(raw,sid,store,**kwargs):
        assert c.content_bound(raw,'application/pdf');calls.append(sid);return ['page1','page2']
    monkeypatch.setattr('app.pdf_intake_runner.observe_source',observe)
    result=scan.execute(env,True)
    assert result['owner_kind_answers']==1 and calls==[SID]
    assert result['written']==result['archived']==0
    assert json.loads(path.read_text())['multipage_sources'][0]['source_id']==SID
    assert store.value['confirmation_items'][key]['source']==item['source']
    assert store.value['confirmation_items'][key]['gate']==item['gate']
    # No cross-process or future-source permission is left behind.
    assert not c.content_bound(raw,'application/pdf') and env['PDF_INTAKE_AUTOMATION_ENABLED']=='false'

def test_normal_slot_resumes_only_unanalyzed_safe_pdf_pages():
    page=dict(source=dict(source_file_id=SID,source_content_hash=SOURCE['sha256'],page_count=2),
        automatic_classification='normal',observation_complete=True,clearly_sensitive=False,human_page_kind=None)
    records=dict(p1=dict(page=deepcopy(page),status='units_observed',analysis={'saved':True},units={'done':dict(status='imported')}),
                 p2=dict(page=deepcopy(page),status='observed',analysis=None,units={}))
    assert c.resumable_pdf(config(),SOURCE,dict(pages=records))
    assert not c.resumable_pdf(None,SOURCE,dict(pages=records))
    for status in ['analysis_started','privacy_observation_changed']:
        bad=deepcopy(records);bad['p1']['status']=status
        assert not c.resumable_pdf(config(),SOURCE,dict(pages=bad))
    for kind in ['medical','payroll','unknown']:
        bad=deepcopy(records);bad['p1']['page']['automatic_classification']=kind
        assert not c.resumable_pdf(config(),SOURCE,dict(pages=bad))
    completed=deepcopy(records);completed['p2'].update(analysis={'saved':True},units={'review':dict(status='needs_review')})
    assert not c.resumable_pdf(config(),SOURCE,dict(pages=completed))
    deferred=deepcopy(completed);deferred['p2']['units']['review']['candidate']=dict(record={'saved':True})
    assert c.resumable_pdf(config(),SOURCE,dict(pages=deferred))
    root=dict(receipt_hosted_v1=dict(requests={'UUID':dict(native_ref=dict(key='review'))}))
    assert not c.resumable_pdf(config(),SOURCE,dict(pages=deferred),root)
    deferred['p2']['units']['review']['intent']=dict(status='writing')
    assert not c.resumable_pdf(config(),SOURCE,dict(pages=deferred))
    saved=deepcopy(completed);saved['p1'].update(status='analysis_started',analysis=None,units={})
    saved['p2']['units']['review']['candidate']=dict(record={'saved':True})
    assert c.resumable_pdf(config(),SOURCE,dict(pages=saved))
    assert not c.resumable_pdf(config(),SOURCE,dict(pages=saved),root)


def test_unknown_review_only_units_do_not_monopolize_normal_slot_but_ready_results_continue(monkeypatch):
    page=dict(source=dict(source_file_id=SID,source_content_hash=SOURCE['sha256'],page_count=2),
              automatic_classification='normal',observation_complete=True,clearly_sensitive=False)
    records=dict(p1=dict(page=deepcopy(page),status='analysis_started',analysis=None,units={}),
        p2=dict(page=deepcopy(page),status='units_observed',analysis={'saved':True},
                units={'unit-id':dict(status='needs_review',intent=None,candidate=dict(record={'saved':True}))}))
    root=dict(receipt_hosted_v1=dict(requests={'structure-UUID':dict(kind='pdf_structure',native_ref=dict(namespace='pdf_registry',key=SID))}))
    before=deepcopy((records,root))
    monkeypatch.setattr('app.receipt_item_review.fields',lambda _: {})
    monkeypatch.setattr('app.receipt_item_review.evaluate',lambda *a:{'status':'needs_review'})
    assert not c.resumable_pdf(config(),SOURCE,dict(pages=records),root,normal_automation=True,categories=[('食費','食料品')])
    monkeypatch.setattr('app.receipt_item_review.evaluate',lambda *a:{'status':'ready_to_confirm'})
    assert c.resumable_pdf(config(),SOURCE,dict(pages=records),root,normal_automation=True,categories=[('食費','食料品')])
    assert (records,root)==before
    records['p1'].update(status='units_observed',analysis={'saved':True})
    monkeypatch.setattr('app.receipt_item_review.evaluate',lambda *a:{'status':'needs_human_completion'})
    assert c.resumable_pdf(config(),SOURCE,dict(pages=records),root,normal_automation=True,categories=[('食費','食料品')])


def test_owned_structure_hold_uses_native_ref_and_does_not_block_unprocessed_pages():
    page=dict(source=dict(source_file_id=SID,source_content_hash=SOURCE['sha256'],page_count=2),
              automatic_classification='normal',observation_complete=True,clearly_sensitive=False)
    records=dict(p1=dict(page=deepcopy(page),status='units_observed',analysis={'saved':True},units={'done':dict(status='imported')}),
                 p2=dict(page=deepcopy(page),status='analysis_review',analysis=None,units={}))
    request=dict(kind='pdf_structure',native_ref=dict(namespace='pdf_registry',key=SID))
    root=dict(receipt_hosted_v1=dict(requests={'existing-UUID':request}))
    before=deepcopy((records,root))
    assert not c.resumable_pdf(None,SOURCE,dict(pages=records),root,normal_automation=True)
    assert (records,root)==before
    for field,value in [('key','different-source'),('namespace','receipt_confirmation')]:
        other=deepcopy(root);other['receipt_hosted_v1']['requests']['existing-UUID']['native_ref'][field]=value
        assert c.resumable_pdf(None,SOURCE,dict(pages=records),other,normal_automation=True)
    other=deepcopy(root);other['receipt_hosted_v1']['requests']['existing-UUID']['kind']='pdf_accounting'
    assert c.resumable_pdf(None,SOURCE,dict(pages=records),other,normal_automation=True)


def test_returned_geometry_hold_can_resume_once_without_replacing_existing_structure_request():
    page=dict(source=dict(source_file_id=SID,source_content_hash=SOURCE['sha256'],page_count=2),
              automatic_classification='normal',observation_complete=True,clearly_sensitive=False)
    records=dict(p1=dict(page=deepcopy(page),status='units_observed',analysis={'saved':True},units={'done':dict(status='imported')}),
        p2=dict(page=deepcopy(page),status='analysis_review',analysis=None,units={},analysis_outcomes=[
            dict(cause='segmentation_review',diagnostics=dict(reason_codes=['item_outside_receipt']))]))
    root=dict(receipt_hosted_v1=dict(requests={'existing-UUID':dict(kind='pdf_structure',native_ref=dict(namespace='pdf_registry',key=SID))}))
    before=deepcopy((records,root))
    assert c.resumable_pdf(None,SOURCE,dict(pages=records),root,normal_automation=True)
    assert (records,root)==before
    from app.pdf_analysis_outcomes import SEGMENTATION_POLICY_VERSION
    records['p2']['analysis_outcomes'][-1]['diagnostics']['segmentation_policy_version']=SEGMENTATION_POLICY_VERSION
    assert not c.resumable_pdf(None,SOURCE,dict(pages=records),root,normal_automation=True)
    records['p2']['status']='observed'
    assert c.resumable_pdf(None,SOURCE,dict(pages=records),root,normal_automation=True)
