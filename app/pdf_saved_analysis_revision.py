"""Bounded new analysis revision beside immutable previously saved Units.

Typed returned readings reuse the existing checkpoint codec. An unanswered
reservation is never retried, and no revision grants financial authority.
"""
from copy import deepcopy
import re
from .drive_run_state import StateError
from .page_receipt_model import PageUnit,PageReceiptExtraction,digest
from .pdf_intake_authority import canonical,MAX_BYTES
from .pdf_analysis_checkpoint import validate as validate_checkpoint,MAX_READING_BYTES
from . import pdf_saved_analysis_result as result

KEY='analysis_revision'
SCHEMA='pdf-saved-analysis-revision-v1'
INITIAL_POLICY='wire-quantity-null-spatial-v3'
MAX_SENDS=4
PHASES={'reading','returned','backoff','review','complete'}


def require(value):
    if not value:raise StateError('pdf_saved_analysis_revision_changed')


def base(record):
    from .receipt_item_review import validate as validate_record
    require(bool(record['analysis'])and bool(record['units']))
    records={uid:validate_record(u['candidate']['record'])['digest']for uid,u in record['units'].items()}
    return dict(page=deepcopy(record['page']),manifest_digest=digest(record['analysis']['manifest']),record_digests=records)


def validate(value):
    try:
        require(type(value)is dict and set(value)=={'schema','policy','base','binding','checkpoint','phase','calls','result','failure'}
            and value['schema']==SCHEMA and value['policy']==result.POLICY and value['phase']in PHASES
            and type(value['calls'])is int and 1<=value['calls']<2**53)
        prior=value['base'];require(type(prior)is dict and set(prior)=={'page','manifest_digest','record_digests'})
        p=PageUnit.model_validate(prior['page'])
        require(p.automatic_classification=='normal'and p.observation_complete and not p.clearly_sensitive
            and p.human_page_kind not in {'medical','payroll','unknown'}
            and type(prior['record_digests'])is dict and 1<=len(prior['record_digests'])<=20
            and all(type(uid)is str and re.fullmatch('page-receipt-v1:[a-f0-9]{64}',uid)for uid in prior['record_digests']))
        binding=value['binding'];require(type(binding)is dict and set(binding)=={'page_digest','payload_sha256','model','prompt_digest','schema_digest','parser'}
            and binding['page_digest']==digest(p.model_dump())and binding['parser']=='wire-quantity-null-v1'
            and type(binding['model'])is str and 1<=len(binding['model'])<=150
            and all(type(v)is str and re.fullmatch('[a-f0-9]{64}',v)for v in
                [prior['manifest_digest'],*prior['record_digests'].values(),binding['page_digest'],binding['payload_sha256'],binding['prompt_digest'],binding['schema_digest']]))
        if value['phase']=='complete':
            require(value['checkpoint']is None and value['failure']is None and value['calls']>=2)
            finished=result.validate(value['result'])
            require(finished['page']==prior['page']and finished['previous_records']==prior['record_digests']
                and finished['previous_manifest_digest']==prior['manifest_digest']and finished['render_sha256']==binding['payload_sha256']
                and finished['binding_digest']==digest([prior,binding]))
        else:
            require(value['result']is None);checkpoint=validate_checkpoint(value['checkpoint'])
            require(checkpoint['binding']==digest([prior,binding])and value['calls']>=len(checkpoint['readings'])
                and (checkpoint['pending']is not None)==(value['phase']=='reading'))
            if value['phase']in {'reading','returned'}:
                require(value['failure']is None and (value['phase']!='returned'or len(checkpoint['readings'])in {1,2}))
            else:
                failure=value['failure'];require(type(failure)is dict and set(failure)=={'kind','finished_at','retry_after','http_status'}
                    and failure['kind']in {'api_transient','response_schema','segmentation_review','privacy_blocked','local_validation','mapping_changed','budget_exhausted'}
                    and type(failure['finished_at'])is type(failure['retry_after'])is int
                    and 0<=failure['finished_at']<=failure['retry_after']
                    and (failure['http_status']is None or type(failure['http_status'])is int and failure['http_status']in {429,503}))
        return value
    except (KeyError,TypeError,ValueError,AttributeError):raise StateError('pdf_saved_analysis_revision_changed')from None


def unanswered(record):
    value=record.get(KEY)
    return value is not None and validate(value)['phase']=='reading'


def needs_revalidation(record):
    # Intake selection also sees compact historical/incomplete descriptors.
    # Missing evidence never authorizes the new policy or breaks other work.
    try:return _needs_revalidation(record)
    except (KeyError,TypeError,ValueError,AttributeError,StateError):return False


def _needs_revalidation(record):
    from .pdf_intake_registry import TERMINAL
    if KEY in record:return False
    p=record['page']
    if (record['status']in {'analysis_started','privacy_observation_changed'}or p['automatic_classification']!='normal'
            or not p['observation_complete']or p['clearly_sensitive']or p.get('human_page_kind')in {'medical','payroll','unknown'}):return False
    if not record['analysis']or not record['units']or record['analysis'].get('parser_policy')==INITIAL_POLICY:return False
    if any(u['intent']is not None for u in record['units'].values()):return False
    return any(u['status']not in TERMINAL and u['intent']is None and not u['candidate'].get('ui_projected')
        and not u['candidate'].get('posting')and not u['candidate'].get('confirmation_journal')
        and ('reread_item_structure_changed'in u['candidate']['record']['legacy']['hard_issues']
            or _legacy_total_prefill_failed(u['candidate']['record']['legacy']))for u in record['units'].values())


def _legacy_total_prefill_failed(legacy):
    # The old draft producer blanked a corroborated gross total whenever its
    # item amounts did not already include tax. The saved last total alone is
    # insufficient evidence: request a bounded fresh pair, never fill/approve
    # the old amount from a zero difference or an inferred tax rate.
    return (not legacy['hard_issues']and legacy['prefill']['amount']in ('',None)
        and legacy['blank_reasons'].get('amount')==['field_validation_failed']
        and sum(item['amount']for item in legacy['parsed']['items'])!=legacy['parsed']['total'])


def due(record,now):
    value=record.get(KEY)
    if value is None:return needs_revalidation(record)
    validate(value)
    if value['phase']in {'reading','complete'}:return False
    if value['phase']=='review':
        # Earlier bounded revisions exhausted their lifetime budget even for
        # returned 429/503s. Only that proved failure can become due again.
        return value['failure']['kind']=='api_transient'and now>=max(value['failure']['retry_after'],value['failure']['finished_at']+6*3600)
    return value['phase']=='returned'or now>=value['failure']['retry_after']


class Checkpoint:
    def __init__(self,store,key,record):
        self.store,self.key,self.record=store,key,record
        self.before=base(record);self.binding=None
        self.sends=0  # Finite per execution; total durable calls never reset.

    def save(self,replacement):
        latest=self.store.load();require(latest['pages'][self.key]==self.record)
        latest['pages'][self.key]=deepcopy(replacement);latest['generation']+=1;self.store.save(latest)
        self.record.clear();self.record.update(deepcopy(replacement))

    def bind(self,binding):
        from .page_receipt_ai import response_wire_schema
        require(type(binding)is dict and set(binding)=={'page','payload_sha256','model','prompt_digest','schema','parser'}
            and binding['page']==PageUnit.model_validate(self.before['page']).model_dump()
            and binding['schema']==response_wire_schema())
        self.binding={k:binding[k]for k in ('payload_sha256','model','prompt_digest','parser')}
        self.binding.update(page_digest=digest(binding['page']),schema_digest=digest(binding['schema']))
        existing=self.record.get(KEY)
        if existing is None:return []
        validate(existing)
        require(existing['base']==self.before and existing['binding']==self.binding and existing['checkpoint']is not None
            and existing['checkpoint']['pending']is None)
        if existing['phase']=='review'and existing['failure']['kind']=='api_transient':
            replacement=deepcopy(self.record);replacement[KEY]['phase']='backoff'
            failure=replacement[KEY]['failure'];failure['retry_after']=max(failure['retry_after'],failure['finished_at']+6*3600)
            self.save(replacement);existing=self.record[KEY]
        require(existing['phase']in {'returned','backoff'})
        return [PageReceiptExtraction.model_validate(v)for v in existing['checkpoint']['readings']]

    def reserve(self,index):
        require(self.binding is not None)
        replacement=deepcopy(self.record);value=replacement.setdefault(KEY,dict(schema=SCHEMA,policy=result.POLICY,base=deepcopy(self.before),
            binding=deepcopy(self.binding),checkpoint=dict(schema='pdf-analysis-checkpoint-v1',binding=digest([self.before,self.binding]),readings=[],pending=None),
            phase='returned',calls=0,result=None,failure=None))
        checkpoint=validate_checkpoint(value['checkpoint'])
        require(value['base']==self.before and value['binding']==self.binding and value['phase']in {'returned','backoff'}
            and checkpoint['pending']is None and index==len(checkpoint['readings'])and index<2 and self.sends<MAX_SENDS)
        checkpoint['pending']=index;value.update(phase='reading',calls=value['calls']+1,failure=None);validate(value)
        latest=self.store.load();require(latest['pages'][self.key]==self.record);latest['pages'][self.key]=replacement
        # The two typed readings are atomically REPLACED by the final result.
        # Bound both possible stored postimages, rather than adding mutually
        # exclusive payloads and stopping ordinary pages prematurely.
        require(len(canonical(latest))+(2-len(checkpoint['readings']))*MAX_READING_BYTES+8192<=MAX_BYTES)
        compacted=deepcopy(latest);compacted['pages'][self.key][KEY].update(phase='complete',checkpoint=None,result=None,failure=None)
        require(len(canonical(compacted))+result.MAX_RESULT_BYTES+8192<=MAX_BYTES)
        self.save(replacement)
        self.sends+=1

    def received(self,index,reading):
        replacement=deepcopy(self.record);value=validate(replacement[KEY]);checkpoint=value['checkpoint']
        require(checkpoint['pending']==index==len(checkpoint['readings'])and type(reading)is PageReceiptExtraction)
        serialized=reading.model_dump();require(len(canonical(serialized))<=MAX_READING_BYTES)
        checkpoint['readings'].append(serialized);checkpoint['pending']=None;value['phase']='returned';validate(value);self.save(replacement)

    def complete(self,report):
        value=validate(self.record[KEY]);checkpoint=value['checkpoint']
        require(value['phase']=='returned'and checkpoint['pending']is None and len(checkpoint['readings'])==2 and base(self.record)==self.before)
        evidence=result.build(self.record,report,binding_digest=checkpoint['binding'],reading_pair_digest=digest(checkpoint['readings']))
        return self.complete_evidence(evidence)

    def complete_evidence(self,evidence):
        value=validate(self.record[KEY]);checkpoint=value['checkpoint']
        require(value['phase']=='returned'and checkpoint['pending']is None and len(checkpoint['readings'])==2 and base(self.record)==self.before)
        result.validate(evidence)
        require(evidence['reading_pair_digest']==digest(checkpoint['readings'])and evidence['binding_digest']==checkpoint['binding'])
        replacement=deepcopy(self.record);replacement[KEY].update(phase='complete',result=evidence,checkpoint=None,failure=None)
        validate(replacement[KEY]);self.save(replacement)
        return evidence

    def close_known(self,report,now,*,local_kind=None):
        """Only the existing returned-failure classifier can clear a pending.

        A local postprocessing failure is closeable only after both returned
        typed readings are already durable. Age/job/API-call counts are never
        proof about an unanswered reservation.
        """
        from .pdf_analysis_outcomes import completed_failure
        value=validate(self.record[KEY]);checkpoint=value['checkpoint'];diagnostic=report.get('analysis_diagnostic')or{}
        cause=completed_failure(report);http=diagnostic.get('http_status')
        transient=(report.get('status')=='analysis_failed'and diagnostic.get('failure_kind')=='gemini_api'
            and diagnostic.get('failure_stage')=='api'and http in {429,503})
        if transient:kind='api_transient'
        elif cause=='response_schema':kind=cause
        elif cause=='segmentation_review':kind=cause
        elif checkpoint['pending']is None and len(checkpoint['readings'])==2 and local_kind in {'mapping_changed','privacy_blocked','local_validation'}:kind=local_kind
        else:return False
        require(type(now)is int and now>=0)
        replacement=deepcopy(self.record);value=replacement[KEY];value['checkpoint']['pending']=None
        retry=kind=='api_transient'or kind=='response_schema'and value['calls']<MAX_SENDS
        delay=min(6*3600,3600*2**min(3,max(0,value['calls']-1)))if retry else 0
        server_delay=diagnostic.get('retry_after_seconds',0)
        if retry and type(server_delay)is int and server_delay>0:delay=max(delay,server_delay)
        value.update(phase='backoff'if retry else'review',failure=dict(kind=kind,finished_at=now,retry_after=now+delay,http_status=http if transient else None))
        if kind=='privacy_blocked':replacement['status']='privacy_observation_changed'
        validate(value);self.save(replacement);return True


def run(runner,key,*,source_guard=None):
    """Existing renderer/parser/owner; exactly one new bounded policy revision."""
    from .pdf_intake_runner import whole_source_ai
    from .page_receipt_ai import GeminiPageReceipts,authorize_payload
    from .page_receipt_readonly import ReadonlyPageReceipts
    record=runner.store.load()['pages'][key];page=record['page'];now=runner.analysis_clock()
    if not due(record,now):return dict(status='analysis_revalidation_held',units=len(record['units']))
    require(record['status']!='analysis_started'and not any(u['intent']is not None for u in record['units'].values()))
    whole_source_ai(runner.store,page)
    if source_guard is not None:source_guard(page)
    runner.gate().authorize(page)
    checkpoint=Checkpoint(runner.store,key,record)
    def permission(p,png):
        whole_source_ai(runner.store,p.model_dump(),reservation=(key,record))
        if source_guard is not None:source_guard(p.model_dump())
        runner.gate().authorize(p.model_dump())
        return authorize_payload(p,png,current_page=lambda sid,n:PageUnit.model_validate(runner.current_page(sid,n)),load_source=runner.source,load_grant=runner.grant)
    analyzer=runner.analyzer_factory(permission);require(type(analyzer)is GeminiPageReceipts);analyzer.checkpoint=checkpoint
    report=ReadonlyPageReceipts(lambda sid,n:PageUnit.model_validate(runner.current_page(sid,n)),runner.source,runner.grant,analyzer,runner.db.categories(),completion_drafts=True).run(page['source']['source_file_id'],page['page_number'])
    answer=dict(status=report['status'],units=len(record['units']),gemini_calls=report.get('gemini_calls',0),
        gemini_responses=report.get('gemini_responses',0),gemini_cached_responses=report.get('gemini_cached_responses',0))
    if KEY not in record:return answer  # No reservation before local render/permission failure.
    value=validate(record[KEY])
    if report['status']in {'would_import','would_need_review'}:
        require(value['phase']=='returned'and len(value['checkpoint']['readings'])==2)
        whole_source_ai(runner.store,page)
        if source_guard is not None:source_guard(page)
        try:evidence=result.build(record,report,binding_digest=value['checkpoint']['binding'],reading_pair_digest=digest(value['checkpoint']['readings']))
        except StateError:
            checkpoint.close_known(report,runner.analysis_clock(),local_kind='mapping_changed')
            return dict(answer,status='analysis_revalidation_mapping_review')
        checkpoint.complete_evidence(evidence)
        return dict(answer,status='analysis_revalidation_complete')
    local='privacy_blocked'if report['status']=='privacy_blocked'else'local_validation'
    checkpoint.close_known(report,runner.analysis_clock(),local_kind=local)
    return answer


def evaluate_unit(record,uid,categories):
    """One current-page evaluator shared by ranking and both automatic lanes."""
    from .receipt_saved_item_evidence import evaluate as evaluate_saved
    legacy=record['units'][uid]['candidate']['record'];value=record.get(KEY)
    if value is None:return evaluate_saved(legacy,categories)
    validate(value)
    if value['phase']=='complete':return result.evaluate(value['result'],record,uid,categories)
    evaluated=evaluate_saved(legacy,categories)
    return dict(evaluated,status='needs_review',issues=list(dict.fromkeys([*evaluated['issues'],'analysis_revalidation_pending'if value['phase']in {'reading','returned','backoff'}else'analysis_revalidation_unresolved'])))
