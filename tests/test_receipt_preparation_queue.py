"""Actual scanner ordering with synthetic IO; all admission bounds unchanged."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest
from app import receipt_preparation_queue as queue,receipt_work_window as windows
from app.drive_run_state import StateError
from test_pdf_intake_runtime_bounds import registered
from test_pdf_intake_authority import RAW,page
from test_receipt_normal_scan import scanner


def plans():
 p=page(classification='normal')
 return [dict(source_id=p['source']['source_file_id'],sha256=p['source']['source_content_hash'],
              version='1',mime_type='application/pdf',page_count=3)]


@pytest.mark.parametrize('fault',['none','unknown_delivery','medical','privacy_changed','incomplete','source_changed','no_work','future_retry'])
def test_only_a_complete_due_general_queue_can_influence_priority(fault):
 store,keys=registered();state=store.load();batch=plans()
 if fault=='unknown_delivery':state['pages'][keys[0]]['status']='analysis_started'
 elif fault=='medical':state['pages'][keys[0]]['page']['automatic_classification']='medical'
 elif fault=='privacy_changed':state['pages'][keys[0]]['status']='privacy_observation_changed'
 elif fault=='incomplete':state['pages'].pop(keys[0])
 elif fault=='source_changed':batch[0]['sha256']='b'*64
 elif fault=='no_work':
  for record in state['pages'].values():record['analysis']={'unchanged':'existing'};record['units']={}
 elif fault=='future_retry':
  from app.pdf_analysis_outcomes import finish_transient
  report=dict(status='analysis_failed',gemini_calls=1,gemini_responses=0,
              analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=503))
  for key,record in state['pages'].items():
   record['status']='analysis_started';state['pages'][key]=finish_transient(record,report,90)
 before=deepcopy(state)
 assert queue.pending_analysis(batch,state,100)==(fault=='none')
 assert queue.preparation_turn({},batch,state,100)==('analysis'if fault=='none'else None)
 assert state==before and store.io.writes==3 # Only synthetic registration setup.


def test_turn_metadata_preserves_all_existing_cursors_and_hosted_bytes():
 old=dict(keep={'inputs':['retain'],'UUID':'unchanged'},**{windows.PROGRESS:dict(schema=1,scan='source-a',pdf='source-b',pages={'source-a':'a'*64})})
 store=SimpleNamespace(value=deepcopy(old),payload=b'old',transport=SimpleNamespace(read=lambda:b'old'))
 writes=[]
 def save(value,**kwargs):
  assert kwargs==dict(preserve_hosted=True)
  writes.append(deepcopy(value));store.value=deepcopy(value)
 store.save=save;guard=Mock()
 windows.advance(store,'prepare','observe',guard)
 assert store.value==dict(old,**{windows.PREPARATION_QUEUE:dict(schema=1,turn='observe')})
 assert store.value[windows.PROGRESS]==old[windows.PROGRESS]
 windows.advance(store,'scan','source-c',guard,preparation_turn='analysis')
 assert store.value['keep']==old['keep']and store.value[windows.PROGRESS]['pages']==old[windows.PROGRESS]['pages']
 assert store.value[windows.PROGRESS]['pdf']=='source-b'and store.value[windows.PROGRESS]['scan']=='source-c'
 assert len(writes)==2 and guard.call_count==2
 store.transport.read=lambda:b'changed'
 with pytest.raises(StateError,match='progress_changed'):windows.advance(store,'prepare','observe',guard)
 assert len(writes)==2


def test_open_transient_circuit_does_not_take_a_cached_analysis_turn():
 from app.pdf_analysis_outcomes import finish_transient,circuit_open
 store,keys=registered();state=store.load()
 report=dict(status='analysis_failed',gemini_calls=1,gemini_responses=0,
             analysis_diagnostic=dict(failure_kind='gemini_api',failure_stage='api',http_status=503))
 for key in keys[:2]:
  state['pages'][key]['status']='analysis_started'
  state['pages'][key]=finish_transient(state['pages'][key],report,90)
 before=deepcopy(state);assert circuit_open(state['pages'].values(),100)
 assert not queue.pending_analysis(plans(),state,100)and state==before


@pytest.mark.parametrize('bad',[True,{},[],None,'reset_timer'])
def test_invalid_turn_never_resets_progress(bad):
 with pytest.raises(StateError,match='progress_invalid'):
  windows.read_preparation_turn({windows.PREPARATION_QUEUE:dict(schema=1,turn=bad)})


def test_actual_scanner_alternates_cached_analysis_and_new_observation_without_shortening_bounds(monkeypatch,tmp_path):
 from app import receipt_confirmation_production as runtime,pdf_intake_production as pdf
 registry,_=registered();warm=plans()[0]
 files=[dict(id=warm['source_id'],version='1',mimeType='application/pdf',sha256Checksum=warm['sha256']),
        dict(id='synthetic-new-cold-original',version='1',mimeType='image/png')]
 store,db,api,downloads,path,env,_=scanner(monkeypatch,tmp_path,files)
 store.value['receipt_hosted_v1']['financial_write_enabled']=True
 initial=deepcopy(store.value);finance=deepcopy(db.rows);original_registry=registry.io.raw
 store.payload=b'initial';store.transport=SimpleNamespace(read=lambda:store.payload);writes=[]
 def save(value,**kwargs):
  assert kwargs==dict(preserve_hosted=True)
  writes.append(deepcopy(value));store.value=deepcopy(value)
 store.save=save
 env.update(RECEIPT_INTAKE_LIMIT='all',PDF_INTAKE_AUTOMATION_ENABLED='true',PDF_INTAKE_CONFIG_FILE_ID='synthetic-config',
            RECEIPT_PARENT_ATTEMPT='a'*32,RECEIPT_WORK_WINDOW_START='0')
 authority=SimpleNamespace(check=Mock())
 monkeypatch.setattr('app.receipt_hosted.production_authority',lambda *a:authority)
 monkeypatch.setattr(pdf,'open_ownership_registry',lambda *a:registry)
 now=[0.0];monkeypatch.setattr(windows,'monotonic',lambda:now[0])
 def cold_download(sid,*args):
  assert sid=='synthetic-new-cold-original'
  now[0]+=206 # Retained real preparation duration, synthetic clock only.
  return sid.encode()
 downloads.side_effect=cold_download
 monkeypatch.setattr(runtime,'evaluate_receipt_privacy',lambda *a,**k:SimpleNamespace(classification='normal',gemini_allowed=True))
 # First turn: cached, fully observed queue reaches the existing worker early.
 result=runtime.execute(env,True);first=json.loads(path.read_text())
 assert result['deferred']==1 and first['sources']==[]and len(first['multipage_sources'])==1
 assert not downloads.called and now[0]==0 and windows.read_preparation_turn(store.value)=='observe'
 assert windows.PROGRESS not in store.value # No invented/reset old cursor.
 now[0]+=71 # Existing worker setup; the ordinary 600-second reserve stays.
 assert windows.WorkWindow(env,clock=lambda:now[0]).can_start('analysis')
 # Next turn: genuinely new sources get the ordinary cold scan, not exclusion.
 now[0]=0;runtime.execute(env,True);second=json.loads(path.read_text())
 assert len(second['sources'])==1 and second['sources'][0]['source_id']=='synthetic-new-cold-original'
 assert windows.read_preparation_turn(store.value)=='analysis'
 assert store.value[windows.PROGRESS]['scan']=='synthetic-new-cold-original'
 assert set(store.value[windows.PROGRESS])=={'schema','scan','pdf','pages'}
 assert downloads.call_count==1 and now[0]==206
 now[0]+=71
 assert not windows.WorkWindow(env,clock=lambda:now[0]).can_start('analysis')
 # A third turn again gives saved observations an early independent chance.
 now[0]=0;runtime.execute(env,True)
 assert downloads.call_count==1 and now[0]==0
 assert len(writes)==3 and db.rows==finance and registry.io.raw==original_registry
 final=deepcopy(store.value);final.pop(windows.PROGRESS);final.pop(windows.PREPARATION_QUEUE);assert final==initial
 assert windows.STAGE_RESERVE_SECONDS['analysis']==600 and windows.FINISH_SECONDS==840
 assert windows.COMPLETION_SECONDS==1800 and windows.PREPARE_SECONDS==120
 assert authority.check.called


def test_guard_refresh_cannot_overwrite_a_newer_root_even_with_matching_transport():
 store=SimpleNamespace(value={},payload=b'old')
 store.transport=SimpleNamespace(read=lambda:store.payload);store.save=Mock()
 def changed_guard():store.payload=b'new'
 with pytest.raises(StateError,match='progress_changed'):
  windows.advance(store,'prepare','observe',changed_guard)
 store.save.assert_not_called();assert store.value=={}
