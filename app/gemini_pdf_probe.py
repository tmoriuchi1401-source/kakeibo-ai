"""Fixed fabricated PDF through ordinary page intake, with NO real writers.

Only the existing AI key is needed. No Drive/Sheets credentials, target IDs,
owner answers, registration, archive or external writable store is accepted.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

FIXTURE_SHA256='23ef95903918b0fc77044972455d93574fbdd2e2a23e0b7c3ebe0b74d277ae18'


class MemoryRegistry:
    def __init__(self):
        from .pdf_intake_registry import empty_registry
        from .pdf_intake_authority import canonical
        self.raw=canonical(empty_registry('synthetic-pdf-probe'));self.version=0
    def read_versioned(self):return self.raw,'"'+str(self.version)+'"'
    def replace_versioned(self,before,tag,after):
        if (before,tag)!=self.read_versioned():raise ValueError('synthetic_registry_changed')
        self.raw=after;self.version+=1


def _bounded_passes(context,plan,processor):
    """Exercise existing per-pass admission, continuing only saved progress.

    At most two passes for this fixed two-page fixture. No completed page may
    be changed/replayed; no-progress, retry deferral and unknown state stop.
    """
    totals={}
    for _ in range(2):
        before=context.store.load()
        saved={k:v for k,v in before['pages'].items()if v['analysis']}
        counts=processor(context,None,[plan],apply=False,financial_write=False)
        for k,v in counts.items():totals[k]=totals.get(k,0)+v
        after=context.store.load()
        if any(after['pages'].get(k)!=v for k,v in saved.items()):
            raise AssertionError('synthetic_saved_analysis_changed')
        old=sum(bool(v['analysis'])for v in before['pages'].values())
        new=sum(bool(v['analysis'])for v in after['pages'].values())
        if new==2 or new<=old:break
    return totals


def run(client,*,emit=print):
    from .pdf_intake_registry import RegistryStore
    from .pdf_intake_runner import PageIntake,observe_source
    from .pdf_intake_production import process,UnavailableProof
    from .page_receipt_ai import GeminiPageReceipts
    from .receipt_plan.planning import PlanningDB
    class NoFinancialWriter(PlanningDB):
        def get_raw(self,region):
            from .sheets import HEADERS
            title=region.split("'")[1]
            if title not in ('レシート','支出明細','取込データ'):raise AssertionError('synthetic_read_scope')
            return [HEADERS[title]] if '!A1:' in region else []
        get=get_raw
        def append(self,*a,**k):raise AssertionError('synthetic_financial_write_forbidden')
        def append_raw(self,*a,**k):raise AssertionError('synthetic_financial_write_forbidden')
    raw=(Path(__file__).resolve().parents[1]/'tests/fixtures/synthetic-recovery-validation.pdf').read_bytes()
    if sha256(raw).hexdigest()!=FIXTURE_SHA256:raise ValueError('synthetic_fixture_changed')
    sid='synthetic-pdf-probe';store=RegistryStore(MemoryRegistry(),'synthetic-pdf-probe')
    keys=observe_source(raw,sid,store)
    before=store.load()
    if len(keys)!=2 or any(r['page']['automatic_classification']!='normal'
            or not r['page']['observation_complete'] or r['page']['clearly_sensitive']for r in before['pages'].values()):
        emit(json.dumps(dict(input='normal_pdf',outcome='local_privacy_held',pages=len(keys),financial_writes=0)))
        return 1
    analyzers=[]
    def analyzer(permission):
        value=GeminiPageReceipts(client,'gemini-3.5-flash-lite',permission,retry_reads=True)
        analyzers.append(value);return value
    db=NoFinancialWriter([('食費','食料品')])
    def source(value):
        if value!=sid:raise ValueError('synthetic_source_changed')
        return raw
    runner=PageIntake(store,source,db,UnavailableProof(),analyzer)
    context=SimpleNamespace(store=store,source=source,runner=lambda _:runner,db=db)
    plan=dict(source_id=sid,sha256=FIXTURE_SHA256,page_count=2)
    counts=_bounded_passes(context,plan,process)
    after=store.load();analysed=sum(bool(r['analysis'])for r in after['pages'].values())
    if db.plan or any(u['intent']is not None for r in after['pages'].values()for u in r['units'].values()):
        raise AssertionError('synthetic_posting_intent_forbidden')
    calls=sum(a.calls for a in analyzers);responses=sum(a.responses for a in analyzers)
    if analysed==2:
        saved=deepcopy(after)
        process(context,None,[plan],apply=False,financial_write=False)
        if store.load()!=saved or sum(a.calls for a in analyzers)!=calls:
            raise AssertionError('synthetic_saved_analysis_replayed')
    valid=analysed==2 and not counts['failure']
    result=dict(input='normal_pdf',outcome='valid'if valid else'analysis_deferred',
        pages=2,normal_privacy_pages=2,analysed_pages=analysed,calls=calls,responses=responses,
        financial_writes=0,original_operations=0,production_credentials=False,counts=counts)
    emit(json.dumps(result,sort_keys=True))
    return 0 if valid else 1
