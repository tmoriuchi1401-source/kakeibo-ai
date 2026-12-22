"""Independent Page/Receipt Unit stages behind the existing receipt runner.

Intake has no AI credential. Analysis sends one fresh page through the reviewed
array parser. Posting uses the existing materializer ONLY after a durable intent
and complete plan/freshness gates. Ambiguous/partial writes are read-back only.
"""
from copy import deepcopy
from .receipt_timing import timed
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4
from time import time

from .drive_run_state import StateError
from .pdf_intake_authority import AuthorityAdapter, digest, page_key, review_identity, binding
from .pdf_intake_registry import TERMINAL
from .page_receipt_model import PageUnit, SourceRef, stable_page
from .receipt_pdf_units import observe_pdf
from .receipt_plan.planning import PlanningDB, check_duplicates, table_rows
from .receipt_plan.models import ReceiptResult
from .pdf_review_fields import original_uri
from .receipt_item_review import prepare, fields, evaluate, card, check_snapshot
from .receipt_item_review_ui import read_snapshot


@timed('preparation',level='source',key_arg=1)
def observe_source(raw, source_id, store, *, observer=observe_pdf, reuse_complete=False,
                   can_observe=None, source_page_count=None):
    """Observe ALL pages before any allowed page reaches an external parser."""
    if reuse_complete:
        # Reuse only fully observed, unchanged bytes. The exact fresh PNG
        # still passes local privacy and source checks before each AI send.
        from .pdf_intake_production import page_count
        source = SourceRef(source_file_id=source_id,source_content_hash=sha256(raw).hexdigest(),page_count=page_count(raw))
        same = [r for r in store.load()['pages'].values() if r['page']['source']['source_file_id']==source_id]
        if any(r['page']['source'] != source.model_dump() for r in same):
            raise StateError('pdf_intake_source_changed')
        if (len(same)==source.page_count and {r['page']['page_number'] for r in same}==set(range(1,source.page_count+1))
                and all(r['page']['observation_complete'] for r in same)):
            return [page_key(r['page']) for r in sorted(same,key=lambda r:r['page']['page_number'])]
    if can_observe is not None:
        from .pdf_intake_production import page_count
        if (type(source_page_count) is not int or not 2<=source_page_count<=50
                or source_page_count!=page_count(raw)):
            raise StateError('pdf_intake_source_structure_invalid')
        source = SourceRef(source_file_id=source_id,source_content_hash=sha256(raw).hexdigest(),page_count=source_page_count)
        same = [r for r in store.load()['pages'].values() if r['page']['source']['source_file_id']==source_id]
        if any(r['page']['source']!=source.model_dump() for r in same):
            raise StateError('pdf_intake_source_changed')
        done={r['page']['page_number'] for r in same if r['page']['observation_complete']}
        observed=observer(raw,source_id,page_numbers=set(range(1,source_page_count+1))-done,
                          can_observe=can_observe)
    else:
        observed = observer(raw, source_id)
        source = SourceRef(source_file_id=source_id,source_content_hash=sha256(raw).hexdigest(),page_count=len(observed.pages))
    if observed.source_content_hash != source.source_content_hash or not 2 <= source.page_count <= 50:
        raise StateError('pdf_intake_source_structure_invalid')
    existing = store.load()
    same = [r for r in existing['pages'].values() if r['page']['source']['source_file_id']==source_id]
    if any(r['page']['source'] != source.model_dump() for r in same):
        raise StateError('pdf_intake_source_changed')
    registered=[page_key(r['page']) for r in same] if can_observe is not None else []
    for observation in observed.pages:
        old = next((r['page'] for r in same if r['page']['page_number']==observation.page_number),None)
        if old is not None:
            # Renderer/OCR jitter is not a new review or a permission migration.
            # Changed classification can only restrict; never silently upgrade.
            if (observation.classification in {'medical','payroll','unknown'} and observation.classification!=old['automatic_classification']
                    or not observation.observation_complete and old['observation_complete']
                    or observation.clearly_sensitive and not old['clearly_sensitive']):
                latest=store.load()
                if latest['pages'][page_key(old)]['status']!='privacy_observation_changed':
                    latest['pages'][page_key(old)]['status']='privacy_observation_changed'
                    latest['generation']+=1;store.save(latest)
            registered.append(page_key(old));continue
        page = PageUnit(source=source,page_number=observation.page_number,stable_page_identity=stable_page(source,observation.page_number),
            automatic_classification=observation.classification,automatic_reason=observation.reason_code,
            observation_complete=observation.observation_complete,extraction_status=observation.extraction_status,
            observation_render_hash=observation.page_hash,review_identity='0'*64,authority_revision=1,
            clearly_sensitive=observation.clearly_sensitive).model_dump()
        page['review_identity']=review_identity(page)
        key=store.register(page)
        if key not in registered:registered.append(key)
    return registered


def ledger_source_id(unit_id):
    if not isinstance(unit_id,str) or not unit_id.startswith('page-receipt-v1:'):
        raise StateError('pdf_intake_unit_identity_invalid')
    return 'pdf-receipt-'+unit_id.split(':',1)[1]


def whole_source_ai(store,page,*,reservation=None):
    """A safe page never authorizes sending part of a mixed/UNKNOWN original."""
    from .pdf_saved_analysis_revision import unanswered
    source=page['source'];records=[(k,r)for k,r in store.load()['pages'].items()if r['page']['source']['source_file_id']==source['source_file_id']]
    if (len(records)!=source['page_count'] or {r['page']['page_number']for _,r in records}!=set(range(1,source['page_count']+1))
            or any(r['page']['source']!=source or r['page']['automatic_classification']!='normal'
                or not r['page']['observation_complete'] or r['page']['clearly_sensitive']
                or r['page'].get('human_page_kind')in {'medical','payroll','unknown'}
                or r['status']=='privacy_observation_changed'
                or (r['status']=='analysis_started' or unanswered(r))and (k,r)!=reservation for k,r in records)):
        raise StateError('pdf_intake_whole_source_privacy_held')


@timed('accounting_validation')
def plan(result, unit_id, page, categories, prepared_at):
    from .receipt_pipeline import ReceiptPipeline
    db=PlanningDB(categories)
    ReceiptPipeline(db,None,clock=lambda:prepared_at)._materialize_result(
        ReceiptResult.model_validate(result),ledger_source_id(unit_id),
        original_uri(page['source']['source_file_id'],page['page_number']),[])
    operations=[{'table':title,'rows':[deepcopy(row) for table,row in db.plan if table==title]}
                for title in ('レシート','支出明細','取込データ')]
    if ([o['table'] for o in operations]!=['レシート','支出明細','取込データ']
            or len(operations[0]['rows'])!=1 or len(operations[2]['rows'])!=1
            or sum(row[4] for row in operations[1]['rows'])!=result['total']):
        raise StateError('pdf_intake_plan_invalid')
    return {'operations':operations,'digest':digest(operations),'total':result['total'],
            'receipt_count':1,'item_count':len(operations[1]['rows']),'import_count':1}


def ledger_snapshot(db):
    from .sheets import HEADERS
    values={};formulas={}
    tables=[('レシート','I'),('支出明細','M'),('取込データ','L')]
    batched=callable(getattr(db,'get_raw_ranges',None)) and callable(getattr(db,'get_formula_ranges',None))
    if batched:
        ranges=[f"'{title}'!A1:{width}10000" for title,width in tables]
        literal=db.get_raw_ranges(ranges);formula=db.get_formula_ranges(ranges)
        if len(literal)!=len(tables) or len(formula)!=len(tables):raise StateError('pdf_intake_ledger_extent_or_schema_changed')
    for index,(title,width) in enumerate(tables):
        region=f"'{title}'!A1:{width}10000"
        if batched:
            values[title]=literal[index];formulas[title]=formula[index]
        else:
            values[title]=db.get_raw(region)
            if hasattr(db,'get_formula'):formulas[title]=db.get_formula(region)
            else:
                formulas[title]=db._execute_sheet_read(lambda:db.svc.spreadsheets().values().get(
                    spreadsheetId=db.sid,range=region,valueRenderOption='FORMULA',dateTimeRenderOption='SERIAL_NUMBER')).get('values',[])
        if (not values[title] or values[title][0]!=HEADERS[title]
                or not formulas[title] or formulas[title][0]!=HEADERS[title]
                or len(values[title])>=10000 or len(formulas[title])>=10000):
            raise StateError('pdf_intake_ledger_extent_or_schema_changed')
    return [values,formulas]


@timed('readback')
def exact_readback(db, expected, before_digest=None):
    """Not-written/complete/partial; no retries or automatic gap filling."""
    from .sheets import HEADERS
    snapshot=ledger_snapshot(db);clean=deepcopy(snapshot)
    matched=present=0
    for operation in expected['operations']:
        title=operation['table'];rows=snapshot[0][title][1:];by_id={}
        for row in rows:
            if row and row[0]:by_id.setdefault(str(row[0]),[]).append(row)
        for wanted in operation['rows']:
            actual=by_id.get(str(wanted[0]),[])
            if actual:present+=1
            width=len(HEADERS[title]);pad=lambda row:list(row)+['']*max(0,width-len(row))
            fmatches=[r for r in snapshot[1][title][1:] if r and str(r[0])==str(wanted[0])]
            if len(actual)==len(fmatches)==1 and pad(actual[0])==pad(wanted)==pad(fmatches[0]):matched+=1
            elif actual or fmatches:return 'partial_or_unknown'
            for part in clean:
                part[title]=[r for r in part[title] if not r or str(r[0])!=str(wanted[0])]
    total=sum(len(o['rows']) for o in expected['operations'])
    if before_digest is not None and digest(clean)!=before_digest:return 'partial_or_unknown'
    return 'complete' if matched==total else 'not_written' if present==0 else 'partial_or_unknown'


class ScopedWriter(PlanningDB):
    """Existing materializer, exact append plan, no update/delete/schema API."""
    def __init__(self,db,categories,expected,before_digest,*,guard=None):
        super().__init__(categories)
        self.real,self.expected,self.before_digest=db,expected,before_digest
        self.offset=0;self.guard=guard
    def append(self,title,rows):
        operation={'table':title,'rows':rows}
        if self.offset>=len(self.expected['operations']) or operation!=self.expected['operations'][self.offset]:
            raise StateError('pdf_intake_writer_scope_violation')
        prefix={'operations':self.expected['operations'][:self.offset]}
        if self.offset:
            if exact_readback(self.real,prefix,self.before_digest)!='complete':raise StateError('pdf_intake_prefix_readback_required')
        elif digest(ledger_snapshot(self.real))!=self.before_digest:
            raise StateError('pdf_intake_existing_ledger_changed')
        if self.guard is not None:self.guard()
        self.real.append_raw(title,rows)
        self.offset+=1
        self.plan.extend((title,deepcopy(row)) for row in rows)


class PageIntake:
    def __init__(self,store,source,db,proof_client,analyzer_factory,*,clock=None,unit_limit=3,analysis_clock=None):
        self.store,self.source,self.db,self.proof_client,self.analyzer_factory=store,source,db,proof_client,analyzer_factory
        self.clock=clock or (lambda:datetime.now(timezone.utc).isoformat(timespec='seconds'))
        self.analysis_clock=analysis_clock or (lambda:int(time()))
        if unit_limit is not None and (type(unit_limit) is not int or not 1<=unit_limit<=10):raise StateError('pdf_intake_unit_limit_invalid')
        self.unit_limit,self.written=unit_limit,0

    def current_page(self,sid,number):
        records=list(self.store.load()['pages'].values())
        if any(r['page']['source']['source_file_id']==sid and r['page']['page_number']==number and r['status']=='privacy_observation_changed' for r in records):
            raise StateError('pdf_intake_privacy_observation_changed')
        matches=[r['page'] for r in records
                 if r['page']['source']['source_file_id']==sid and r['page']['page_number']==number]
        if len(matches)!=1:raise StateError('pdf_intake_page_missing_or_ambiguous')
        return matches[0]

    def load_proof(self,key,operation,unit):
        record=self.store.load()['pages'].get(key)
        if record is None:return None
        if operation=='single_page_ai':
            saved=record['authority'].get(operation)
            return None if saved is None else saved['proof']
        saved=record['units'].get(unit['receipt_unit_id'])
        return None if saved is None else saved['posting_authority']

    def gate(self):
        return AuthorityAdapter(self.current_page,self.source,self.load_proof,self.proof_client.verify)

    def grant(self,page):
        self.gate().authorize(page.model_dump())
        return self.store.load()['pages'][page_key(page.model_dump())]['authority']['single_page_ai']['state']['grants'][page_key(page.model_dump())]

    @timed('execution')
    def analyze(self,key,*,source_guard=None):
        from .page_receipt_readonly import ReadonlyPageReceipts
        from .page_receipt_ai import authorize_payload
        record=self.store.load()['pages'][key];page=record['page']
        if record['status']=='analysis_started':
            raise StateError('pdf_intake_analysis_unknown_no_retry')
        if record['status'] in TERMINAL:return {'status':'terminal','units':len(record['units'])}
        if (record['status']=='privacy_observation_changed' or page['automatic_classification'] in {'medical','payroll'} or page['clearly_sensitive']
                or not page['observation_complete']):
            return {'status':'medical_manual_pending' if page['automatic_classification']=='medical' else 'privacy_held','units':0}
        if not record['analysis']:
            whole_source_ai(self.store,page)
            if source_guard is not None:source_guard(page)
        self.gate().authorize(page)
        if record['analysis']:
            from .pdf_saved_analysis_revision import due,run
            if due(record,self.analysis_clock()):return run(self,key,source_guard=source_guard)
            # Original values and identities remain immutable. A separately
            # checkpointed policy revision never changes their historical proof.
            return {'status':record['status'],'units':len(record['units'])}
        from .pdf_analysis_outcomes import due,finish
        if not due(record,self.analysis_clock()):return {'status':record['status'],'units':0}
        # Reserve only after rendering and exact-payload local gates succeed.
        # Local OCR/render failures before the first send cannot create an
        # unknown external request. The CAS fence still precedes every wire call.
        reserved=False;checkpoint=None
        def permission(p,png):
            nonlocal reserved
            # Our own durable AI reservation is expected now. Every OTHER
            # page and every original privacy observation must remain safe.
            current=self.store.load();own=current['pages'][key]
            if own!=record:raise StateError('pdf_intake_page_changed_during_analysis')
            whole_source_ai(self.store,p.model_dump(),reservation=(key,record))
            if source_guard is not None:source_guard(p.model_dump())
            self.gate().authorize(p.model_dump())
            proof=authorize_payload(p,png,current_page=lambda sid,n:PageUnit.model_validate(self.current_page(sid,n)),
                                    load_source=self.source,load_grant=self.grant)
            if not reserved and checkpoint is None:
                latest=self.store.load()
                if latest['pages'][key]!=record:raise StateError('pdf_intake_page_changed_before_analysis')
                record['status']='analysis_started'
                latest['pages'][key]=deepcopy(record);latest['generation']+=1;self.store.save(latest)
                reserved=True
            return proof
        analyzer=self.analyzer_factory(permission)
        from .page_receipt_ai import GeminiPageReceipts
        if type(analyzer)is GeminiPageReceipts:
            from .pdf_analysis_checkpoint import Checkpoint
            checkpoint=Checkpoint(self.store,key,record);analyzer.checkpoint=checkpoint
        runner=ReadonlyPageReceipts(lambda sid,n:PageUnit.model_validate(self.current_page(sid,n)),self.source,
                                   self.grant,analyzer,self.db.categories(),completion_drafts=True)
        report=runner.run(page['source']['source_file_id'],page['page_number'])
        if report['status'] not in {'would_import','would_need_review'}:
            from .receipt_execution_diagnostics import pdf_hold_counts
            completed=finish(record,report,self.analysis_clock())
            if completed is not None:
                from .pdf_analysis_checkpoint import close_known_failure
                completed=close_known_failure(completed)
                latest=self.store.load()
                if latest['pages'][key]!=record:raise StateError('pdf_intake_page_changed_during_analysis')
                latest['pages'][key]=completed;latest['generation']+=1;self.store.save(latest)
            return {'status':report['status'],'units':0,'hold_counts':pdf_hold_counts(report)}
        latest=self.store.load()
        if not reserved and (checkpoint is None or len(record.get('analysis_checkpoint',{}).get('readings',[]))!=2
                or record['analysis_checkpoint']['pending']is not None):
            raise StateError('pdf_intake_missing_analysis_reservation')
        if latest['pages'][key]!=record:raise StateError('pdf_intake_page_changed_during_analysis')
        candidates={}
        for draft,item_record in zip(report['completion_drafts'],report['item_records']):
            uid=draft['identity']['receipt_unit_id']
            candidates[uid]={'status':'needs_review' if draft['hard_issues'] else 'needs_human_completion',
                'candidate':{'record':item_record,'view':card(item_record,categories=self.db.categories()),
                             'manifest':report['manifest'],'prepared_at':self.clock()},
                'posting_authority':None,'intent':None,'readback':None}
        latest['pages'][key]['units']=candidates
        latest['pages'][key]['analysis']={'manifest':report['manifest'],'payload_hash':report['payload_sha256'],
                                        'analyzed_at':self.clock()}
        if checkpoint is not None:
            from .pdf_saved_analysis_revision import INITIAL_POLICY
            latest['pages'][key]['analysis']['parser_policy']=INITIAL_POLICY
        latest['pages'][key]['status']='units_observed';latest['generation']+=1
        # Final Units retain the validated evidence. Do not duplicate large
        # transient readings forever once the existing reusable result is safe.
        latest['pages'][key].pop('analysis_checkpoint',None)
        self.store.save(latest)
        return {'status':'units_observed','units':len(candidates)}

    @timed('execution',level='unit',key_arg=2)
    def post_normal(self,key,uid,*,apply=False,execution_guard=None):
        """Human-unknown posting requires a separately sealed posting decision.

        This path only auto-posts automatically normal, fully corroborated
        untouched candidates. Partial UI input cannot expand auto authority.
        """
        record=self.store.load()['pages'][key];page=record['page'];unit=record['units'][uid]
        if execution_guard is not None:
            execution_guard()
            if unit['intent'] is not None and unit['intent'].get('status')!='complete':
                raise StateError('pdf_registered_reconciliation_required')
        if unit['intent'] is not None:
            return self.recover(key,uid,record,apply=apply)
        if unit['status'] in TERMINAL:return {'status':'terminal','write':0}
        if page['automatic_classification']!='normal':return {'status':'posting_authority_required','write':0}
        if record['status']=='privacy_observation_changed':return {'status':'privacy_held','write':0}
        self.gate().authorize(page)
        if (unit['candidate'].get('ui_projected') or unit['candidate'].get('posting') is not None
                or unit['candidate'].get('confirmation_journal') is not None or unit['posting_authority'] is not None):
            return {'status':'posting_authority_required','write':0}
        from .pdf_saved_analysis_revision import evaluate_unit
        candidate=unit['candidate'];categories=self.db.categories()
        validation=evaluate_unit(record,uid,categories)
        if validation['status']!='ready_to_confirm':return {'status':validation['status'],'write':0}
        expected=plan(validation['parsed'],uid,page,self.db.categories(),candidate['prepared_at'])
        if plan(validation['parsed'],uid,page,self.db.categories(),candidate['prepared_at'])!=expected:
            raise StateError('pdf_intake_plan_replay_changed')
        return self._post(key,uid,record,validation,categories,expected,apply=apply,execution_guard=execution_guard)

    def _post(self,key,uid,record,validation,categories,expected,*,apply,authorized=None,registered=None,automatic=None,execution_guard=None):
        page=record['page'];unit=record['units'][uid];candidate=unit['candidate']
        if registered is not None and automatic is not None:raise StateError('pdf_registered_execution_required')
        executor=registered if registered is not None else automatic
        check_duplicates(self.db,ledger_source_id(uid),ReceiptResult.model_validate(validation['parsed']))
        if not apply:return {'status':'ready_to_write','write':0,'plan':expected}
        if execution_guard is not None:execution_guard()
        if self.unit_limit is not None and self.written>=self.unit_limit:return {'status':'unit_limit','write':0}
        # Fresh page, source, master and ledger after plan; claim exact plan once.
        if executor is None:
            self.gate().authorize(page)
            if authorized is not None:self.gate().authorize(page,'receipt_posting',**authorized)
        else:
            from .receipt_pdf_posting import RegisteredPDFExecution
            from .receipt_normal_candidate import AutomaticPDFExecution
            expected_type=RegisteredPDFExecution if registered is not None else AutomaticPDFExecution
            if type(executor) is not expected_type or authorized is not None:
                raise StateError('pdf_registered_execution_required')
            executor.authorize(self,key,uid,record,expected)
        latest=self.store.load()
        if latest['pages'][key]!=record:raise StateError('pdf_intake_candidate_stale')
        if self.db.categories()!=categories:raise StateError('pdf_intake_category_master_changed')
        check_duplicates(self.db,ledger_source_id(uid),ReceiptResult.model_validate(validation['parsed']))
        before_digest=digest(ledger_snapshot(self.db))
        intent={'request_id':executor.request_id if executor is not None else str(uuid4()),'plan':expected,'candidate_digest':candidate['record']['digest'],
                'source_hash':page['source']['source_content_hash'],'status':'claimed','claimed_at':self.clock(),
                'posting_binding':authorized}
        intent['before_ledger_digest']=before_digest
        if executor is not None:
            intent.update(executor.claim_fields());executor.before_claim(self,latest,before_digest,intent)
        latest['pages'][key]['units'][uid]['intent']=intent;latest['generation']+=1
        self.store.save(latest);self.written+=1
        if executor is not None:executor.after_claim(self,latest)
        from .receipt_pipeline import ReceiptPipeline
        try:
            guard=execution_guard if executor is None else lambda:executor.authorize(self,key,uid,record,expected)
            scoped=ScopedWriter(self.db,categories,expected,before_digest,guard=guard)
            ReceiptPipeline(scoped,None,clock=lambda:candidate['prepared_at'])._materialize_result(
                ReceiptResult.model_validate(validation['parsed']),ledger_source_id(uid),
                original_uri(page['source']['source_file_id'],page['page_number']),[])
        except Exception:
            # A lost response is not proof that nothing was written.
            return {'status':exact_readback(self.db,expected,before_digest),'write_outcome':'unknown','retry_allowed':False}
        actual=exact_readback(self.db,expected,before_digest)
        if actual!='complete':return {'status':actual,'write_outcome':'unknown','retry_allowed':False}
        if execution_guard is not None:execution_guard()
        if executor is not None:executor.authorize(self,key,uid,record,expected)
        latest=self.store.load();saved=latest['pages'][key]['units'][uid]
        if saved['intent']!=intent:raise StateError('pdf_intake_posting_intent_changed')
        saved['status']='imported';saved['intent']['status']='complete'
        saved['readback']={'plan_digest':expected['digest'],'receipt_id':'R-'+ledger_source_id(uid),
                           'import_id':'receipt:'+ledger_source_id(uid),'verified_at':self.clock()}
        latest['generation']+=1;self.store.save(latest)
        if executor is not None:executor.after_native_complete(self,latest)
        return {'status':'imported','write':1,'items':expected['item_count'],'total':expected['total']}

    def post_automatic_candidate(self,execution,*,apply=False):
        """Same native writer; an exact automatic owner intent owns this Unit."""
        from .receipt_normal_candidate import AutomaticPDFExecution
        if type(execution) is not AutomaticPDFExecution:raise StateError('pdf_registered_execution_required')
        intent=execution.intent;key,uid=intent['page_key'],intent['unit_id']
        record=self.store.load()['pages'][key];unit=record['units'][uid]
        if unit['intent'] is not None or unit['status'] in TERMINAL:raise StateError('pdf_registered_reconciliation_required')
        from .pdf_saved_analysis_revision import evaluate_unit
        categories=self.db.categories();validation=evaluate_unit(record,uid,categories)
        if validation['status']!='ready_to_confirm' or validation['parsed']!=intent['parsed']:
            raise StateError('pdf_intake_candidate_stale')
        expected=plan(validation['parsed'],uid,record['page'],categories,unit['candidate']['prepared_at'])
        if expected!=intent['native_plan']:raise StateError('pdf_intake_plan_replay_changed')
        execution.authorize(self,key,uid,record,expected)
        return self._post(key,uid,record,validation,categories,expected,apply=apply,automatic=execution)

    def reconcile_automatic_candidate(self,execution):
        """Close only an exactly completed write; never resend an append."""
        from .receipt_normal_candidate import AutomaticPDFExecution
        if type(execution) is not AutomaticPDFExecution:raise StateError('pdf_registered_execution_required')
        intent=execution.intent;key,uid=intent['page_key'],intent['unit_id'];expected=intent['native_plan']
        record=self.store.load()['pages'][key];saved=record['units'][uid];claim=saved['intent']
        if (type(claim) is not dict or claim.get('posting_origin')!='automatic_owner_pdf_v1'
                or claim['request_id']!=execution.request_id or claim['plan']!=expected or claim['status']!='claimed'):
            raise StateError('pdf_registered_reconciliation_required')
        execution.authorize(self,key,uid,record,expected);execution.verify_complete_financial()
        if exact_readback(self.db,expected,intent['context']['before_ledger_digest'])!='complete':
            raise StateError('pdf_registered_reconciliation_required')
        latest=self.store.load()
        if latest['pages'][key]!=record:raise StateError('pdf_intake_recovery_state_changed')
        unit=latest['pages'][key]['units'][uid];unit['status']='imported';unit['intent']['status']='complete'
        unit['readback']=dict(plan_digest=expected['digest'],receipt_id='R-'+ledger_source_id(uid),
            import_id='receipt:'+ledger_source_id(uid),verified_at=self.clock())
        latest['generation']+=1;self.store.save(latest);execution.after_native_complete(self,latest)
        return dict(status='imported',write=1,items=expected['item_count'],total=expected['total'])

    def prepare_manual(self,key,uid,snapshot):
        """Request input only. A simulated shape proof never enables posting."""
        from .receipt_item_confirmation import ConfirmedItems
        record=self.store.load()['pages'][key];unit=record['units'][uid];candidate=unit['candidate']
        if unit['status']=='settlement_projection_pending':return {'status':'settlement_projection_pending'}
        if unit['intent'] is not None or unit['status'] in TERMINAL:return {'status':'terminal_or_claimed'}
        self.gate().authorize(record['page'])
        categories=self.db.categories();current=check_snapshot(snapshot,card(candidate['record'],categories=categories))
        if 'review_evidence' in candidate['record'] and current.get('structure_confirmation')!='確認済み':return {'status':'explicit_structure_confirmation_required'}
        if current['action']!='記帳する':return {'status':'held' if current['action']=='保留する' else 'awaiting_selection'}
        pseudo=ConfirmedItems(str(uuid4()),candidate['record']['digest'],digest(snapshot),digest(current),
                              digest(candidate['record']['legacy']['identity']),'0'*64,0,'0'*64)
        validation=evaluate(candidate['record'],current,categories,confirmation=pseudo)
        if validation['status']!='ready_to_confirm':return {'status':validation['status']}
        expected=plan(validation['parsed'],uid,record['page'],categories,candidate['prepared_at'])
        check_duplicates(self.db,ledger_source_id(uid),ReceiptResult.model_validate(validation['parsed']))
        prepared={'snapshot':deepcopy(snapshot),'parsed':validation['parsed'],'plan_digest':expected['digest'],
            'unit_binding':{'receipt_unit_id':uid,'segmentation_digest':candidate['manifest']['segmentation_digest'],
                            'item_identities':[i['item_id'] for i in candidate['record']['items']]}}
        if candidate.get('posting')==prepared:return {'status':'awaiting_authenticated_confirmation'}
        if unit['posting_authority'] is not None:raise StateError('pdf_intake_confirmed_snapshot_changed')
        latest=self.store.load()
        if latest['pages'][key]!=record:raise StateError('pdf_intake_candidate_stale')
        candidate['posting']=prepared
        latest['pages'][key]['units'][uid]['candidate']=candidate;latest['generation']+=1
        self.store.save(latest)
        return {'status':'awaiting_authenticated_confirmation'}

    def post_manual(self,key,uid,snapshot,*,apply=False):
        from .receipt_item_confirmation import ConfirmedItems
        record=self.store.load()['pages'][key];unit=record['units'][uid];candidate=unit['candidate']
        if unit['intent'] is not None:
            return self.recover(key,uid,record,apply=apply)
        prepared=candidate.get('posting');sealed=unit['posting_authority']
        if not prepared or not sealed:return {'status':'posting_authority_required','write':0}
        if prepared['snapshot']!=snapshot:raise StateError('pdf_intake_confirmed_snapshot_changed')
        page=record['page'];self.gate().authorize(page)
        bound={'unit':prepared['unit_binding'],'snapshot_digest':digest(snapshot),'plan_digest':prepared['plan_digest']}
        verified=self.gate().authorize(page,'receipt_posting',**bound)
        journal=candidate['confirmation_journal'];rid=verified['request_id']
        confirmation=journal['requests'].get(rid)
        if not confirmation:raise StateError('pdf_intake_confirmation_request_missing')
        proof=ConfirmedItems(**confirmation['proof'])
        if proof.actor_id!=verified['actor_id'] or proof.snapshot_digest!=digest(snapshot):
            raise StateError('pdf_intake_confirmation_actor_mismatch')
        current=check_snapshot(snapshot,card(candidate['record'],categories=self.db.categories()))
        if current['action']!='記帳する':raise StateError('pdf_intake_operation_not_posting')
        validation=evaluate(candidate['record'],current,self.db.categories(),confirmation=proof)
        if validation['status']!='ready_to_confirm' or validation['parsed']!=prepared['parsed']:
            raise StateError('pdf_intake_confirmation_plan_changed')
        expected=plan(validation['parsed'],uid,page,self.db.categories(),candidate['prepared_at'])
        if expected['digest']!=prepared['plan_digest']:raise StateError('pdf_intake_plan_digest_changed')
        return self._post(key,uid,record,validation,self.db.categories(),expected,apply=apply,authorized=bound)

    def post_registered(self,execution,*,apply=False):
        """Existing owner registration and private parent, one exact native Unit.

        No normal-analysis gate or fabricated manual proof is used. The typed
        execution checks the real receiver, fixed source, private financial
        attempt and durable owner intent before every existing writer append.
        """
        from .receipt_pdf_posting import RegisteredPDFExecution
        from .receipt_item_confirmation import ConfirmedItems
        if type(execution) is not RegisteredPDFExecution:
            raise StateError('pdf_registered_execution_required')
        bundle=execution.plan;key,uid=bundle['page_key'],bundle['unit_id']
        record=self.store.load()['pages'][key];unit=record['units'][uid]
        if unit['intent'] is not None or unit['status'] in TERMINAL:
            raise StateError('pdf_registered_reconciliation_required')
        if digest(unit)!=bundle['unit_digest'] or unit['posting_authority'] is not None:
            raise StateError('pdf_intake_confirmed_snapshot_changed')
        categories=self.db.categories();candidate=unit['candidate'];snapshot=bundle['native_snapshot']
        current=check_snapshot(snapshot,card(candidate['record'],categories=categories))
        proof=ConfirmedItems(**bundle['confirmation'])
        if (proof.request_id!=execution.request_id or proof.candidate_digest!=candidate['record']['digest']
                or proof.snapshot_digest!=digest(snapshot) or proof.input_digest!=digest(current)
                or proof.identity_digest!=digest(candidate['record']['legacy']['identity'])
                or current['action']!='記帳する'):
            raise StateError('pdf_intake_confirmation_actor_mismatch')
        validation=evaluate(candidate['record'],current,categories,confirmation=proof)
        if validation['status']!='ready_to_confirm':
            raise StateError('pdf_intake_confirmation_plan_changed')
        if 'purchase_link' in bundle['native_plan']:
            from .receipt_normal_pdf_posting import post_registered_link
            return post_registered_link(execution,self,key,uid,record,validation)
        expected=plan(validation['parsed'],uid,record['page'],categories,candidate['prepared_at'])
        execution.authorize(self,key,uid,record,expected)
        return self._post(key,uid,record,validation,categories,expected,apply=apply,registered=execution)

    def recover(self,key,uid,record,*,apply):
        """Resolve a lost response by exact read-back; never repeat an append."""
        unit=record['units'][uid];intent=unit['intent'];page=record['page']
        if intent.get('schema')=='receipt-native-pdf-purchase-link-v1':
            # This typed plan belongs to the native writer. The old page-only
            # readback cannot close or replay its financial attempt.
            raise StateError('pdf_registered_reconciliation_required')
        if apply and intent.get('posting_origin') in {'registered_owner_pdf_v1','automatic_owner_pdf_v1'} and intent['status']!='complete':
            # Its owner result and financial parent may also be UNKNOWN. Old
            # automatic/manual recovery cannot independently close that fence.
            raise StateError('pdf_registered_reconciliation_required')
        old=None if intent['status']=='complete' else intent['before_ledger_digest']
        actual=exact_readback(self.db,intent['plan'],old)
        if actual=='complete' and intent['status']=='claimed' and apply:
            self.gate().authorize(page)
            if intent['posting_binding'] is not None:
                self.gate().authorize(page,'receipt_posting',**intent['posting_binding'])
            latest=self.store.load()
            if latest['pages'][key]!=record:raise StateError('pdf_intake_recovery_state_changed')
            saved=latest['pages'][key]['units'][uid]
            saved['status']='imported';saved['intent']['status']='complete'
            saved['readback']={'plan_digest':intent['plan']['digest'],'receipt_id':'R-'+ledger_source_id(uid),
                'import_id':'receipt:'+ledger_source_id(uid),'verified_at':self.clock()}
            latest['generation']+=1;self.store.save(latest)
        return {'status':actual,'write':0,'replay':True,'retry_allowed':False}
