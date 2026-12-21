"""Closed kind-only history is not a live financial or AI claim."""
from copy import deepcopy
import pytest
from app.receipt_confirmation import review_id,INTAKE_CLOSED_NO_EFFECT_REASON
from app.receipt_inbox_confirmation import metadata_history,content_bound
from app.page_receipt_model import digest


def fixture():
    old=dict(source_id='SyntheticSource0001',version='3',sha256='a'*64,mime_type='application/pdf')
    item=dict(kind='intake',source=old,folder_id='SyntheticFolder0001',status='closed_machine',
        reason=INTAKE_CLOSED_NO_EFFECT_REASON,gate=dict(classification='sensitive_unknown',reason='empty_text',extraction='unknown'),inputs=['']*8)
    return review_id('intake',old),item,dict(old,version='4')


def test_exact_closed_history_needs_no_declaration_but_revision_requires_bound_evidence():
    key,item,current=fixture();before=deepcopy(item)
    assert metadata_history(key,item,item['source'],None)
    assert not metadata_history(key,item,current,None)
    config=dict(sources={current['source_id']:dict(current,intake=dict(key=key,closed_digest=digest(item)))})
    assert metadata_history(key,item,current,config)
    changed=deepcopy(config);changed['sources'][current['source_id']]['intake']['closed_digest']='f'*64
    assert not metadata_history(key,item,current,changed)
    assert item==before and item['source']['version']=='3' and current['version']=='4'
    assert not content_bound(b'unobserved new payload','image/png')


@pytest.mark.parametrize('change',['source_id','sha256','mime_type','key','pending','waiting','closed_user','medical',
    'payroll','input','reason','intent','error'])
def test_different_original_active_input_sensitive_or_unknown_effect_is_not_history(change):
    key,item,current=fixture()
    if change in {'source_id','sha256','mime_type'}:
        current[change]={'source_id':'DifferentSource0001','sha256':'b'*64,'mime_type':'image/png'}[change]
    elif change=='key':key='different-native-key'
    elif change in {'pending','waiting','closed_user'}:item['status']=change
    elif change in {'medical','payroll'}:item['gate']['classification']=change
    elif change=='input':item['inputs'][7]='一般の買物'
    elif change=='reason':item['reason']='unproved closed claim'
    else:item[change]={'status':'unknown'} if change=='intent' else 'unknown'
    before=deepcopy(item)
    assert not metadata_history(key,item,current,None)
    assert item==before
