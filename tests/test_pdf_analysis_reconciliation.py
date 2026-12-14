from copy import deepcopy
from unittest.mock import Mock
import pytest
from app import pdf_analysis_reconciliation as recovery
from app.pdf_intake_registry import RegistryStore
from app.pdf_analysis_outcomes import KEY
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_pdf_intake_registry import Memory
from test_pdf_intake_authority import page


def fixture():
    store=RegistryStore(Memory(),'anchor')
    keys=[store.register(page(n,classification='normal'))for n in (1,2,3)]
    state=store.load();state['pages'][keys[0]]['status']=state['pages'][keys[2]]['status']='analysis_started'
    state['generation']+=1;store.save(state)
    root=dict(receipt_hosted_v1=dict(financial_write_enabled=True,stopped=False),old_inputs=['unchanged'])
    packet=dict(schema=recovery.SCHEMA,approval_reference='synthetic completed rejection evidence',
        root_digest=digest(root),registry_digest=digest(state),financial_digest='a'*64,
        entries=[dict(page_key=keys[0],reservation_digest=digest(state['pages'][keys[0]]),
            run_id=123,sha='b'*40,finished_at=10000,cause='api_503',evidence_digest='c'*64)])
    return dict(store=store,root=root,packet=packet,financial_digest=lambda:'a'*64,
                verify_source=Mock(),guard=Mock(),apply=True),keys,state


def test_known_rejection_archive_preserves_unproven_unknown_and_all_old_records():
    k,keys,before=fixture();root=deepcopy(k['root']);answer=recovery.reconcile(**{**k,'apply':False})
    assert answer['registry_write']==0 and k['store'].load()==before
    answer=recovery.reconcile(**k);after=k['store'].load()
    assert answer['financial_write']==answer['original_operations']==0 and answer['registry_write']==1
    assert after['pages'][keys[0]]['status']=='analysis_failed'
    assert after['pages'][keys[0]][KEY][0]['reservation']==before['pages'][keys[0]]
    assert after['pages'][keys[0]][KEY][0]['calls']is None  # Never invent historical SDK counters.
    assert all(after['pages'][key]==before['pages'][key]for key in keys[1:])
    assert k['root']==root
    with pytest.raises(StateError):recovery.reconcile(**k)  # A delivered packet is never resent.
    assert k['store'].load()==after


@pytest.mark.parametrize('change',['root','financial','record','sensitive','source','guard','unknown_cause'])
def test_no_unproven_or_changed_reconciliation_can_write(change):
    k,keys,before=fixture()
    if change=='root':k['root']['old_inputs'].append('concurrent edit')
    elif change=='financial':k['financial_digest']=lambda:'d'*64
    elif change=='source':k['verify_source'].side_effect=StateError('synthetic changed source')
    elif change=='guard':k['guard'].side_effect=StateError('synthetic stop')
    elif change=='unknown_cause':k['packet']['entries'][0]['cause']='unknown_transport'
    else:
        state=k['store'].load()
        if change=='sensitive':
            from app.pdf_intake_authority import page_key
            other=state['pages'].pop(keys[1]);other['page']=page(2,classification='medical')
            keys[1]=page_key(other['page']);state['pages'][keys[1]]=other
        else:state['pages'][keys[0]]['status']='observed'
        state['generation']+=1;k['store'].save(state);before=k['store'].load()
        k['packet']['registry_digest']=digest(before)
        k['packet']['entries'][0]['reservation_digest']=digest(before['pages'][keys[0]])
    with pytest.raises(StateError):recovery.reconcile(**k)
    assert k['store'].load()==before


def test_existing_receipt_only_entry_never_opens_ordinary_pipeline(monkeypatch):
    import json
    from types import SimpleNamespace
    from app import receipt_pending_only as only,receipt_hosted,receipt_confirmation_production
    from test_receipt_pending_only import env,scan
    k,_,_=fixture();environment=env()
    environment['GOOGLE_RECEIPT_OWNER_TOKEN_JSON']=json.dumps({recovery.KEY:k['packet']})
    authority=object();native=object();verify=object();settings=object()
    monkeypatch.setattr(receipt_confirmation_production,'open_context',lambda e,apply:(settings,native,None,verify))
    monkeypatch.setattr(receipt_hosted,'production_authority',lambda *a:authority)
    monkeypatch.setattr(receipt_hosted,'open_pipeline',Mock(side_effect=AssertionError('ordinary writer forbidden')))
    def execute(e,s,n,m,a,p):
        assert (s,n,m,a,p)==(settings,native,verify,authority,k['packet'])
        return dict(reconciled=1)
    monkeypatch.setattr(recovery,'execute',execute)
    result=only.run(settings,environment,scan(),apply=True)
    assert result['pdf_outcomes_reconciled']==1 and result['financial_write_count']==result['written']==0
