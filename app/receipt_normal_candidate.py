"""Revalidate an untouched UI-owned normal candidate without human approval.

This inspection grants no execution authority and changes no state. Automatic
claim/post/readback must use a separate durable native intent under the existing
owner and Script lock; a Sheet observation is never sufficient for posting.
"""
from copy import deepcopy
import json
from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_layout as layout,receipt_review_purposes as purposes

SNAPSHOT='receipt-review-automatic-v1'
INTENT='receipt-normal-candidate-intent-v1'
PHASES={'prepared','claim_started','claimed','writer_started','publishing','complete'}


def require(value):
    if not value:raise StateError('receipt_normal_candidate_changed')


def request_hint(root,uid):
    """Scheduling hint only; live default-input/source checks still follow."""
    from .receipt_purpose_owner import check_request
    matches=[(rid,r) for rid,r in root.get('receipt_hosted_v1',{}).get('requests',{}).items()
        if r.get('native_ref',{}).get('namespace')=='pdf_registry' and r['native_ref'].get('key')==uid]
    if len(matches)!=1:return None
    rid,request=matches[0]
    check_request(request,rid)
    return rid if request['kind']=='pdf_accounting' and request['purpose']=='ACCOUNTING_POST' and request['state']=='draft' and request['phase']=='intake' else None


def default_row(entry,width):
    if width==layout.WIDTH:return layout.expand(purposes.make_row(entry),entry)
    if width==getattr(layout,'PRIOR_WIDTH',None):
        return layout.expand(purposes.make_row(entry),entry,capacity=layout.PRIOR_ITEMS)
    raise StateError('receipt_normal_candidate_changed')


def automatic_snapshot(entry,observation):
    """Freeze unchanged defaults as system evidence, without approval fields."""
    purposes.check_case(entry)
    expected=default_row(entry,len(observation['row']))
    inputs=dict(cells=[v for i,v in enumerate(expected) if i not in {4,5,6}])
    require(entry['kind']=='pdf_accounting' and not entry['hold_reason']
        and observation['entry']==entry and observation['untouched'] is True
        and type(observation['formula_inputs']) is int and observation['formula_inputs']==0
        and observation['input_digest']==digest(inputs['cells'])
        and [v for i,v in enumerate(observation['row']) if i not in {4,5,6}]==inputs['cells'])
    result=dict(schema=SNAPSHOT,case_id=entry['case_id'],source=deepcopy(entry['source']),
        baseline_digest=entry['baseline_digest'],input_version=digest(inputs),inputs=inputs)
    limit=getattr(layout,'MAX_CELL_TEXT',40000) if len(expected)==layout.WIDTH else 40000
    if len(json.dumps(result,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False))>limit:
        raise StateError('receipt_normal_candidate_cell_capacity')
    return result


def check_automatic_snapshot(snapshot,entry):
    expected=default_row(entry,len(snapshot['inputs']['cells'])+3)
    proof=dict(entry=entry,row=expected,untouched=True,formula_inputs=0,
        input_digest=digest([v for i,v in enumerate(expected) if i not in {4,5,6}]))
    require(digest(snapshot)==digest(automatic_snapshot(entry,proof)))
    return snapshot


def inspect_inputs(entry,request,observation,unit,page,categories,*,page_record=None):
    from .receipt_purpose_owner import check_request
    from .receipt_item_review import evaluate,fields
    from .pdf_intake_registry import TERMINAL
    purposes.check_case(entry);check_request(request,entry['request_id'])
    require(entry['kind']=='pdf_accounting' and entry['purpose']=='ACCOUNTING_POST' and not entry['hold_reason']
        and request['state']=='draft' and request['phase']=='intake' and 'posting' not in request and 'application' not in request
        and request['native_ref']==entry['native_ref'] and request['case_id']==entry['case_id']
        and request['entry_digest']==digest(entry) and request['snapshot_digest']==entry['baseline_digest'])
    require(set(observation)=={'entry','row','entry_digest','input_digest','untouched','formula_inputs','financial_write_count'}
        and observation['entry']==entry and observation['entry_digest']==digest(entry)
        and observation['untouched'] is True and type(observation['formula_inputs']) is int and observation['formula_inputs']==0
        and type(observation['financial_write_count']) is int and observation['financial_write_count']==0)
    row=observation['row'];require(type(row) is list)
    expected=default_row(entry,len(row))
    inputs=lambda r:[v for i,v in enumerate(r) if i not in {4,5,6}]
    require(digest(inputs(row))==digest(inputs(expected))==observation['input_digest'])
    native=json.loads(entry['native_snapshot_json'])
    require(page==native['page'] and digest(unit)==native['unit_digest']
        and page['automatic_classification']=='normal' and page['observation_complete'] is True
        and page['clearly_sensitive'] is False and page.get('human_page_kind') not in {'medical','payroll','unknown'}
        and page['source']['source_file_id']==entry['source']['source_id']
        and page['source']['source_content_hash']==entry['source']['sha256']
        and unit['status'] not in TERMINAL and unit['intent'] is None and unit['readback'] is None and unit['posting_authority'] is None
        and not unit['candidate'].get('posting') and not unit['candidate'].get('confirmation_journal'))
    require(not unit['candidate'].get('ui_projected'))
    from .receipt_saved_item_evidence import evaluate as evaluate_saved
    record=unit['candidate']['record']
    if page_record is None:validation=evaluate_saved(record,categories)
    else:
        uid=entry['native_ref']['key']
        require(page_record['page']==page and page_record['units'][uid]==unit)
        from .pdf_saved_analysis_revision import evaluate_unit
        validation=evaluate_unit(page_record,uid,categories)
    require(validation['status']=='ready_to_confirm')
    return dict(request_id=entry['request_id'],case_id=entry['case_id'],candidate_digest=record['digest'],
        input_digest=observation['input_digest'],parsed=deepcopy(validation['parsed']),
        posting_authority=False,financial_write_count=0)


def prepare_intent(entry,request,observation,unit,page,categories,*,page_key,page_record=None):
    """Pure plan; caller must freshly check owner, source and duplicates."""
    from .pdf_intake_runner import plan
    inspection=inspect_inputs(entry,request,observation,unit,page,categories,page_record=page_record)
    uid=entry['native_ref']['key'];snapshot=automatic_snapshot(entry,observation)
    planned=plan(inspection['parsed'],uid,page,categories,unit['candidate']['prepared_at'])
    return dict(schema=INTENT,phase='prepared',before_request=deepcopy(request),entry=deepcopy(entry),
        snapshot=snapshot,page_key=page_key,unit_id=uid,candidate_digest=inspection['candidate_digest'],
        unit_before_digest=digest(unit),parsed=inspection['parsed'],native_plan=planned,
        operations_json=json.dumps(planned['operations'],sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False))


def automatic_request(intent):
    request=deepcopy(intent['before_request']);request.update(state='started',phase='automatic',
        snapshot_digest=digest(intent['snapshot']),automatic=deepcopy(intent))
    if intent['phase']=='complete':request.update(state='complete',result=deepcopy(intent['result']))
    check_intent(intent,request,intent['entry']['request_id'])
    return request


def check_intent(intent,request,rid):
    """Separate automatic provenance; never fabricate a registered request."""
    from .receipt_purpose_owner import check_request
    from .receipt_plan.models import ReceiptResult
    from .pdf_intake_authority import page_key
    try:
        if rid is None:rid=intent['entry']['request_id']
        base={'schema','phase','before_request','entry','snapshot','page_key','unit_id','candidate_digest',
            'unit_before_digest','parsed','native_plan','operations_json'}
        phase=intent['phase'];extra=set()
        if phase in {'claimed','writer_started','publishing','complete'}:extra.add('claimed_row')
        if phase in {'publishing','complete'}:extra.update({'readback','result'})
        if phase=='complete':extra.add('finished_row')
        if 'context' in intent:extra.add('context')
        require(intent['schema']==INTENT and phase in PHASES and set(intent)==base|extra)
        before=intent['before_request'];require('automatic' not in before)
        check_request(before,rid);entry=intent['entry'];purposes.check_case(entry)
        require(before['state']=='draft' and before['phase']=='intake' and before['entry_digest']==digest(entry)
            and before['native_ref']==entry['native_ref'] and entry['request_id']==rid
            and entry['kind']=='pdf_accounting' and not entry['hold_reason'])
        check_automatic_snapshot(intent['snapshot'],entry)
        observed=json.loads(entry['native_snapshot_json']);planned=intent['native_plan']
        parsed=ReceiptResult.model_validate(intent['parsed'])
        from hashlib import sha256
        require(type(intent['operations_json']) is str and len(intent['operations_json'])<=180000
            and sha256(intent['operations_json'].encode()).hexdigest()==planned['digest']
            and json.loads(intent['operations_json'])==planned['operations'])
        linked=planned.get('purchase_link')
        if linked is not None:
            from .receipt_purchase_link import MODE
            from .pdf_intake_runner import ledger_source_id
            require(linked['mode']==MODE and linked['parsed']==intent['parsed']
                and linked['source']==dict(entry['source'],source_id=ledger_source_id(intent['unit_id']),classification='normal',transaction_kind='purchase')
                and [pair[0] for pair in linked['rows']]==['レシート','取込データ'])
        require(parsed.transaction_kind=='purchase' and intent['unit_id']==entry['native_ref']['key']==observed['unit_id']
            and intent['page_key']==page_key(observed['page']) and intent['unit_before_digest']==observed['unit_digest']
            and intent['candidate_digest']==observed['items_view']['record_digest']
            and planned['digest']==digest(planned['operations']) and planned['total']==parsed.total
            and planned['receipt_count']==planned['import_count']==1 and planned['item_count']==(0 if linked is not None else len(parsed.items))
            and 1<=len(parsed.items)<=layout.MAX_ITEMS
            and [o['table'] for o in planned['operations']]==['レシート','支出明細','取込データ']
            and [len(o['rows']) for o in planned['operations']]==[1,planned['item_count'],1]
            and (linked is not None or sum(r[4] for r in planned['operations'][1]['rows'])==parsed.total))
        expected=deepcopy(before);expected.update(state='complete' if phase=='complete' else 'started',
            phase='automatic',snapshot_digest=digest(intent['snapshot']))
        if phase=='complete':expected['result']=intent['result']
        require({k:v for k,v in request.items() if k!='automatic'}==expected)
        if 'claimed_row' in intent:
            row=intent['claimed_row']
            require(type(row) is list and len(row)==10 and row[:5]==[rid,entry['case_id'],entry['source']['source_id'],
                entry['source']['version'],entry['source']['sha256']] and json.loads(row[5])==intent['snapshot']
                and row[6]==expected['snapshot_digest'] and row[7]=='記帳照合中')
        if phase in {'publishing','complete'}:
            proof=intent['readback'];result=intent['result']
            require(proof['exact_readback'] is True and proof['plan_digest']==planned['digest']
                and proof['write_count']==planned['item_count']+2
                and result['state']=='記帳済み' and result['request_id']==rid and result['snapshot_digest']==expected['snapshot_digest']
                and result['purpose']=='ACCOUNTING_POST' and result['posting_authority'] is False
                and result['exact_readback'] is True and result['financial_write_count']==proof['write_count']
                and result['plan_digest']==planned['digest'] and result['issues']==[])
        if phase=='complete':
            row=intent['finished_row'];require(row[:7]==intent['claimed_row'][:7] and row[7]=='記帳済み' and json.loads(row[8])==intent['result'])
        if 'context' in intent:
            import re
            context=intent['context']
            require(type(context) is dict and set(context)=={'source_fingerprint','review_binding','categories',
                'registry_binding_digest','before_registry_digest','before_ledger_digest',
                'before_financial_digest','before_financial_metadata_digest'}
                and all(type(context[k]) is str and re.fullmatch('[a-f0-9]{64}',context[k]) for k in context
                    if k not in {'review_binding','categories'})
                and type(context['categories']) is list and 1<=len(context['categories'])<=1000
                and type(context['review_binding']) is dict and set(context['review_binding'])=={
                    'script_id','deployment_id','owner_email','spreadsheet_id','folder_id'})
        if phase in {'writer_started','publishing','complete'}:require('context' in intent)
        return intent
    except (KeyError,TypeError,ValueError,AttributeError):raise StateError('receipt_normal_candidate_changed') from None


def complete(runtime,runner,rid,*,apply=False,admit=None):
    try:return _complete(runtime,runner,rid,apply=apply,admit=admit)
    except Exception:
        request=runtime.owner.store.value.get('receipt_hosted_v1',{}).get('requests',{}).get(rid,{})
        if request.get('automatic',{}).get('phase','complete')!='complete':
            raise StateError('pdf_registered_reconciliation_required') from None
        raise


def _complete(runtime,runner,rid,*,apply=False,admit=None):
    """Untouched normal candidate -> same durable native writer and readback.

    Exceptions and lost deliveries retain the original owner fence. This entry
    never calls registration, edits owner input, clears a STOP or resends AI.
    """
    from hashlib import sha256
    from .receipt_normal_pdf_posting import normal_context,source_fingerprint,observe_financial,prepare_registered_link,apply_purchase_link
    from .receipt_pdf_posting import verify_financial
    from .pdf_intake_runner import ledger_snapshot,check_duplicates,ledger_source_id,exact_readback,whole_source_ai
    from .receipt_plan.models import ReceiptResult
    from .receipt_confirmation import closed_intake_metadata
    from .receipt_inbox_confirmation import metadata_history
    require(type(apply)is bool and (admit is None or callable(admit)))
    normal_context(runtime,financial=apply);state=runtime.owner.read();request=state['requests'][rid]
    require(request['state']=='draft' and request['kind']=='pdf_accounting')
    entry=runtime.review.lookup_case(request['case_id'],rid);purposes.check_case(entry)
    require(request['entry_digest']==digest(entry))
    service=runtime.purpose_services._get('pdf');observed=service.observe(entry)
    registry=runner.store.load();key,uid=observed['page_key'],observed['unit_id'];record=registry['pages'][key]
    require(registry==service.store.load() and digest(record['units'][uid])==observed['unit_digest'])
    source=entry['source'];native=runtime.owner.store
    require(not any(s['source_id']==source['source_id'] or s['sha256']==source['sha256'] for s in native.value['manifest']['sources'])
        and not any(r['source']['source_id']==source['source_id'] or r['source']['sha256']==source['sha256'] for r in state['records'].values()))
    for name,item in native.value.get('confirmation_items',{}).items():
        if item['source']['source_id']==source['source_id'] or item['source']['sha256']==source['sha256']:
            require(closed_intake_metadata(name,item,source,exact_source=True) or metadata_history(name,item,source,runtime.inbox_confirmation))
    from .receipt_saved_unit_source import authorize as authorize_saved_source
    authorize_saved_source(runner.store,record['page'],uid);categories=runner.db.categories()
    observation=runtime.review.observe_candidate(rid)
    intent=prepare_intent(entry,request,observation,record['units'][uid],record['page'],categories,page_key=key,page_record=record)
    from .receipt_purchase_link import existing_purchase
    if existing_purchase(runner.db,ReceiptResult.model_validate(intent['parsed'])) is not None:
        linked=prepare_registered_link(runtime,intent['parsed'],uid,record['page'],record['units'][uid]['candidate']['prepared_at'],source)
        require(linked is not None);intent['native_plan']=linked
        intent['operations_json']=json.dumps(linked['operations'],sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
    else:check_duplicates(runner.db,ledger_source_id(uid),ReceiptResult.model_validate(intent['parsed']))
    financial=observe_financial(runtime);ledger=ledger_snapshot(runner.db)
    context=dict(source_fingerprint=source_fingerprint(runtime,entry),review_binding=deepcopy(runtime.review.binding),
        categories=[list(c) for c in categories],registry_binding_digest=digest(runner.store.io.config),
        before_registry_digest=digest(registry),before_ledger_digest=digest(ledger),
        before_financial_digest=financial['financial_sha256'],before_financial_metadata_digest=financial['financial_metadata_sha256'])
    intent['context']=context
    normal_context(runtime,financial=apply);service.observe(entry)
    require(runner.store.load()==registry and ledger_snapshot(runner.db)==ledger and runner.db.categories()==categories
        and observe_financial(runtime)==financial and runtime.owner.read()==state)
    if not apply:return dict(status='ready_to_write',request_id=rid,plan=deepcopy(intent['native_plan']),
        mode='read_only_plan',posting_authority=False,financial_write_count=0)
    if admit is not None and admit() is not True:return dict(status='deferred',request_id=rid,financial_write_count=0)
    require(runner.unit_limit is None or runner.written<runner.unit_limit)
    def save():
        state['requests'][rid]=automatic_request(intent);runtime.owner.save(state)
    intent['phase']='claim_started';save()
    row=runtime.review.claim_candidate(rid,native.transport.binding.file_id,sha256(native.payload).hexdigest())
    intent.update(phase='claimed',claimed_row=deepcopy(row));save()
    require(runtime.review.read(rid)==dict(entry=entry,row=row) and runner.store.load()==registry
        and ledger_snapshot(runner.db)==ledger and runner.db.categories()==categories and observe_financial(runtime)==financial)
    intent['phase']='writer_started';save()
    execution=AutomaticPDFExecution(runtime,runner,intent)
    planned=intent['native_plan']
    if 'purchase_link' in planned:
        execution.authorize(runner,key,uid,record,planned)
        linked=apply_purchase_link(runtime,runner,key,uid,source,record,planned['purchase_link'],rid,execution=execution)
        require(linked['linked_existing'] is True and linked['spending_delta']==0)
        answer=dict(status='imported',write=1,items=0,total=planned['total'])
    else:answer=runner.post_automatic_candidate(execution,apply=True)
    if answer.get('write_outcome')=='unknown' and answer.get('status')=='complete':
        # Complete independent readback resolves delivery uncertainty. No
        # append is repeated and no not-written/partial outcome is filled in.
        answer=runner.reconcile_automatic_candidate(execution)
    require(answer==dict(status='imported',write=1,items=planned['item_count'],total=planned['total']))
    execution.guard();require(exact_readback(runner.db,planned,context['before_ledger_digest'])=='complete')
    verify_financial(dict(context,native_plan=planned),observe_financial(runtime))
    proof=dict(exact_readback=True,plan_digest=planned['digest'],write_count=planned['item_count']+2,
        registry_digest=digest(runner.store.load()),ledger_digest=digest(ledger_snapshot(runner.db)))
    result=dict(request_id=rid,snapshot_digest=digest(intent['snapshot']),purpose='ACCOUNTING_POST',state='記帳済み',
        issues=[],posting_authority=False,financial_write_count=proof['write_count'],exact_readback=True,plan_digest=planned['digest'])
    if 'purchase_link' in planned:result.update(linked_existing=True,spending_delta=0)
    intent.update(phase='publishing',readback=proof,result=result);save()
    finished=runtime.review.finish(rid,row,result)
    normal_context(runtime)
    require(runtime.review.read(rid)==dict(entry=entry,row=finished)
        and digest(runner.store.load())==proof['registry_digest']
        and exact_readback(runner.db,planned,context['before_ledger_digest'])=='complete'
        and source_fingerprint(runtime,entry)==context['source_fingerprint'])
    verify_financial(dict(context,native_plan=planned),observe_financial(runtime))
    intent.update(phase='complete',finished_row=finished);save();runtime.owner.read()
    return deepcopy(result)


class AutomaticPDFExecution:
    """Existing production authority plus a typed automatic intent, no issuer."""
    def __init__(self,runtime,runner,intent):
        from .receipt_normal_pdf_posting import normal_context
        normal_context(runtime)
        require(intent['phase']=='writer_started' and type(intent.get('context')) is dict)
        self.runtime,self.runner,self.intent=runtime,runner,deepcopy(intent)
        self.request_id=intent['entry']['request_id'];self.current_digest=None;self.expected_claim=None
        self.guard()

    def guard(self):
        from .receipt_normal_pdf_posting import normal_context,source_fingerprint
        from .receipt_review_layout import supported_status
        runtime=self.runtime;intent=self.intent;entry=intent['entry'];context=intent['context']
        normal_context(runtime);request=runtime.owner.store.value['receipt_hosted_v1']['requests'][self.request_id]
        check_intent(request['automatic'],request,self.request_id)
        require(request['automatic']==intent and request['state']=='started' and request['phase']=='automatic'
            and source_fingerprint(runtime,entry)==context['source_fingerprint'])
        status=runtime.review.status()
        require(status.get('enabled') is True and status.get('stopped') is False and supported_status(status)
            and runtime.review.binding==context['review_binding']
            and status.get('binding')=={k:v for k,v in context['review_binding'].items() if k!='deployment_id'}
            and runtime.review.read(self.request_id)==dict(entry=entry,row=intent['claimed_row']))
        runtime._fresh(entry['source'])

    def authorize(self,runner,key,uid,record,expected):
        from .pdf_intake_runner import whole_source_ai
        self.guard();intent=self.intent;context=intent['context']
        observed=json.loads(intent['entry']['native_snapshot_json'])
        require(runner is self.runner and key==intent['page_key'] and uid==intent['unit_id']
            and record['page']==observed['page'] and expected==intent['native_plan']
            and digest(runner.store.io.config)==context['registry_binding_digest']
            and list(map(tuple,runner.db.categories()))==list(map(tuple,context['categories'])))
        current=runner.store.load()
        require(digest(current)==(self.current_digest or context['before_registry_digest']))
        from .receipt_saved_unit_source import authorize as authorize_saved_source
        allowed=self.expected_claim['pages'][key]['units'][uid]['intent'] if self.expected_claim is not None else None
        authorize_saved_source(runner.store,record['page'],uid,allowed_intent=allowed)

    def claim_fields(self):
        return dict(posting_origin='automatic_owner_pdf_v1',owner_plan_digest=digest(self.intent['native_plan']))

    def verify_complete_financial(self):
        from .receipt_normal_pdf_posting import observe_financial
        from .receipt_pdf_posting import verify_financial
        self.guard()
        verify_financial(dict(self.intent['context'],native_plan=self.intent['native_plan']),observe_financial(self.runtime))

    def before_claim(self,runner,current,before_ledger_digest,intent):
        context=self.intent['context'];key,uid=self.intent['page_key'],self.intent['unit_id']
        require(self.current_digest is None and self.expected_claim is None
            and digest(current)==context['before_registry_digest']
            and before_ledger_digest==context['before_ledger_digest']
            and digest(current['pages'][key]['units'][uid])==self.intent['unit_before_digest']
            and intent['request_id']==self.request_id and intent['plan']==self.intent['native_plan'])
        self.expected_claim=deepcopy(current);self.expected_claim['pages'][key]['units'][uid]['intent']=deepcopy(intent)
        self.expected_claim['generation']+=1

    def after_claim(self,runner,current):
        require(self.expected_claim is not None and current==self.expected_claim and runner.store.load()==current)
        self.current_digest=digest(current)

    def after_native_complete(self,runner,current):
        from .pdf_intake_runner import ledger_source_id
        key,uid=self.intent['page_key'],self.intent['unit_id'];expected=deepcopy(self.expected_claim)
        actual=current['pages'][key]['units'][uid];proof=actual['readback']
        require(type(proof) is dict and set(proof)=={'plan_digest','receipt_id','import_id','verified_at'}
            and proof['plan_digest']==self.intent['native_plan']['digest']
            and proof['receipt_id']=='R-'+ledger_source_id(uid) and proof['import_id']=='receipt:'+ledger_source_id(uid)
            and type(proof['verified_at']) is str)
        saved=expected['pages'][key]['units'][uid];saved['status']='imported';saved['intent']['status']='complete'
        saved['readback']=deepcopy(proof);expected['generation']+=1
        require(current==expected and runner.store.load()==current);self.current_digest=digest(current)
