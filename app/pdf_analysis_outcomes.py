"""Completed analysis rejection is distinct from unknown request delivery.

Only a returned, typed failure can finish an AI reservation. Never infer a
failure from age, a timeout, missing data, job completion or a retry count.
Historical exact reservations remain reconstructable and unchanged. New
transient failures use a bounded latest-retry cursor, never financial authority.
"""
from copy import deepcopy
import re
from .drive_run_state import StateError
from .page_receipt_model import digest

KEY='analysis_outcomes'
RETRY_KEY='analysis_retry'
MAX_ATTEMPTS=4 # retain the bounded history, including one revised-policy evaluation
RETRY_DELAY=3600
SEGMENTATION_POLICY_VERSION=3
RESPONSE_SCHEMA_POLICY_VERSION=2
SPATIAL_REJECTIONS={'item_outside_receipt','receipt_positions_changed'}
CAUSES={'api_503','response_schema','segmentation_review'}
REASONS={'separation_incomplete','mixed_page_kind','cross_page_continuation','receipt_count_changed',
    'item_positions_missing','item_outside_receipt','receipt_bbox_overlap','item_shared_between_receipts',
    'receipt_positions_changed','duplicate_receipt_result','item_ownership_changed','saved_segmentation_changed','posted_result_changed'}
ERROR_TYPES={'missing','int_type','int_parsing','float_type','literal_error','string_type','list_type','bool_type',
    'value_error','less_than_equal','greater_than_equal','too_long','too_short','string_too_long','string_too_short','extra_forbidden','finite_number','json_invalid','validation_error'}
FIELDS={'receipts','receipt','bbox','item_boxes','left','top','right','bottom','date','total','merchant',
    'payment_method','items','name','quantity','amount','major_category','minor_category','note','confidence',
    'transaction_kind','separation_complete','mixed_page_kind_suspected','cross_page_continuation_suspected','field'}


def completed_failure(report):
    diagnostic=report.get('analysis_diagnostic')or{}
    if (report.get('status')=='analysis_failed' and diagnostic.get('failure_kind')=='gemini_api'
            and diagnostic.get('failure_stage')=='api' and diagnostic.get('http_status')==503):
        return 'api_503'
    if (report.get('status')=='analysis_failed' and diagnostic.get('failure_kind')in {'response_schema','response_processing','adapter_contract'}
            and diagnostic.get('failure_stage')=='response_schema' and report.get('gemini_responses',0)>=1):
        return 'response_schema'
    if report.get('status')=='receipt_segmentation_review' and report.get('gemini_responses',0)+report.get('gemini_cached_responses',0)==2:
        return 'segmentation_review'
    return None


def due(record,now):
    if record['status']=='analysis_started':return False
    if record['status']=='analysis_review':
        history=record.get(KEY,[])
        last=history[-1]if history else {}
        diagnostic=last.get('diagnostics',{})
        reasons=set(diagnostic.get('reason_codes',[]))
        version=diagnostic.get('response_schema_policy_version',1)
        # A returned rejection from the old adapter is different from an
        # unanswered reservation. Preserve its complete history and allow one
        # bounded evaluation by the current bounded, nullable-quantity adapter.
        # New returned failures are tagged below, so they cannot loop here.
        if last.get('cause')=='response_schema':
            calls,responses=last.get('calls'),last.get('responses');provenance=last.get('provenance')
            returned=(type(calls)is int and type(responses)is int and 1<=responses<=calls<=6)
            historical=(calls is responses is None and type(provenance)is dict
                and set(provenance)=={'run_id','sha','evidence_digest'}
                and type(provenance['run_id'])is int and provenance['run_id']>0
                and type(provenance['sha'])is str and re.fullmatch('[a-f0-9]{40}',provenance['sha'])
                and type(provenance['evidence_digest'])is str and re.fullmatch('[a-f0-9]{64}',provenance['evidence_digest']))
            return bool(not record['analysis']and not record['units']
                and not record.get('analysis_checkpoint',{}).get('pending')
                and 0<len(history)<MAX_ATTEMPTS and (returned or historical)
                and type(version)is int and 1<=version<RESPONSE_SCHEMA_POLICY_VERSION
                and now>=record.get(RETRY_KEY,{}).get('retry_after',0))
        # One new-policy evaluation of an explicitly returned spatial failure.
        # Missing evidence, completed Units and old unknown delivery stay held.
        return bool(not record['analysis']and not record['units']
            and 0<len(history)<MAX_ATTEMPTS and last.get('cause')=='segmentation_review'
            and reasons and reasons<=SPATIAL_REJECTIONS
            and diagnostic.get('segmentation_policy_version',1)<SEGMENTATION_POLICY_VERSION
            and now>=record.get(RETRY_KEY,{}).get('retry_after',0))
    if record['status']!='analysis_failed':return True
    retry=record.get(RETRY_KEY)
    if retry is not None:return now>=retry['retry_after']
    history=record.get(KEY,[])
    return bool(history and history[-1]['cause']=='api_503'
                and now>=history[-1]['retry_after'])


def circuit_open(records,now):
    """Existing page metadata pauses ONLY new AI after two returned failures."""
    records=list(records)
    recent=[r[RETRY_KEY] for r in records if r['status']=='analysis_failed' and RETRY_KEY in r
            and r[RETRY_KEY]['finished_at']>=now-3600 and r[RETRY_KEY]['retry_after']>now]
    from .pdf_saved_analysis_revision import KEY as REVISION,validate as validate_revision
    recent.extend(v['failure'] for r in records if REVISION in r
        and (v:=validate_revision(r[REVISION]))['phase']=='backoff'
        and v['failure']['kind']=='api_transient'and v['failure']['finished_at']>=now-3600
        and v['failure']['retry_after']>now)
    return len(recent)>=2


def finish_transient(record,report,now):
    import random
    diagnostic=report.get('analysis_diagnostic')or{}
    status=diagnostic.get('http_status')
    if not (report.get('status')=='analysis_failed' and diagnostic.get('failure_kind')=='gemini_api'
            and diagnostic.get('failure_stage')=='api' and status in (429,503)):
        return None
    if record['status']!='analysis_started' or record['analysis'] or record['units']:
        raise StateError('pdf_analysis_outcome_changed')
    previous=record.get(RETRY_KEY,{})
    attempts=previous.get('attempts',sum(e['cause']=='api_503'for e in record.get(KEY,[])))+1
    server_delay=diagnostic.get('retry_after_seconds',0)
    if type(server_delay)is not int or server_delay<0:server_delay=0
    delay=max(min(6*3600,RETRY_DELAY*2**min(attempts-1,3))+random.randint(0,300),server_delay)
    result=deepcopy(record)
    # A bounded current cursor, not another journal or authority. Preserve every
    # old outcome/reservation verbatim; don't grow daily history indefinitely.
    result[RETRY_KEY]=dict(attempts=attempts,finished_at=now,retry_after=now+delay,
        http_status=status,calls=report.get('gemini_calls',0),responses=report.get('gemini_responses',0),
        reservation_digest=digest(record))
    result['status']='analysis_failed'
    return result


def finish(record,report,now,*,provenance=None):
    transient=finish_transient(record,report,now)
    if transient is not None:return transient
    cause=completed_failure(report)
    if cause is None:return None
    result=finish_known(record,cause,now,calls=report.get('gemini_calls',0),
        responses=report.get('gemini_responses',0),provenance=provenance)
    reasons=report.get('reason_codes',[])
    details={}
    if cause=='response_schema':details['response_schema_policy_version']=RESPONSE_SCHEMA_POLICY_VERSION
    if cause=='segmentation_review' and report.get('segmentation_policy_version')==SEGMENTATION_POLICY_VERSION:
        details['segmentation_policy_version']=SEGMENTATION_POLICY_VERSION
    if type(reasons)is list:details['reason_codes']=[r for r in reasons[:16]if type(r)is str and r in REASONS]
    schemas=(report.get('analysis_diagnostic')or{}).get('schema_issues',[])
    if type(schemas)is list:
        details['schema_issues']=[dict(type=e.get('type')if e.get('type')in ERROR_TYPES else'validation_error',
            path=[p if type(p)is int and 0<=p<=300 or type(p)is str and p in FIELDS else'field'for p in e.get('path',[])[:16]])
            for e in schemas[:8]if type(e)is dict and type(e.get('path',[]))is list]
    if any(details.values()):result[KEY][-1]['diagnostics']=details
    return result


def finish_known(record,cause,now,*,calls=None,responses=None,provenance=None):
    if cause not in CAUSES:raise StateError('pdf_analysis_outcome_changed')
    cached=record.get('analysis_checkpoint',{})
    checkpointed=(record['status']=='analysis_checkpointed' and cached.get('pending')is None and len(cached.get('readings',[]))==2)
    if checkpointed and cause!='segmentation_review':raise StateError('pdf_analysis_outcome_changed')
    if (record['status']!='analysis_started' and not checkpointed or record['analysis'] or record['units']
            or type(now)is not int or now<=0):raise StateError('pdf_analysis_outcome_changed')
    previous=deepcopy(record.get(KEY,[]))
    reserved={k:deepcopy(v)for k,v in record.items()if k!=KEY}
    evidence=dict(cause=cause,finished_at=now,retry_after=now+RETRY_DELAY if cause=='api_503'else 0,
        reservation=reserved,reservation_digest=digest(record),previous_history_digest=digest(previous),
        calls=calls,responses=responses)
    if provenance is not None:evidence['provenance']=deepcopy(provenance)
    result=deepcopy(record);result[KEY]=previous+[evidence]
    result['status']='analysis_failed' if cause=='api_503'else'analysis_review'
    return result


def validate(record):
    import re
    retry=record.get(RETRY_KEY)
    if retry is not None:
        if (type(retry)is not dict or set(retry)!={'attempts','finished_at','retry_after','http_status','calls','responses','reservation_digest'}
                or type(retry['attempts'])is not int or not 1<=retry['attempts']<=10**9
                or type(retry['finished_at'])is not int or retry['finished_at']<=0
                or type(retry['retry_after'])is not int or retry['retry_after']<retry['finished_at']+RETRY_DELAY
                or retry['http_status']not in (429,503)
                or type(retry['calls'])is not int or not 1<=retry['calls']<=6
                or type(retry['responses'])is not int or not 0<=retry['responses']<=2
                or retry['responses']>retry['calls']
                or type(retry['reservation_digest'])is not str or not re.fullmatch('[a-f0-9]{64}',retry['reservation_digest'])):raise ValueError()
    history=record.get(KEY,[])
    if type(history)is not list or len(history)>MAX_ATTEMPTS:raise ValueError()
    previous=[]
    for e in history:
        if (type(e)is not dict or set(e)-{'provenance','diagnostics'}!={'cause','finished_at','retry_after','reservation','reservation_digest',
                'previous_history_digest','calls','responses'} or e['cause']not in CAUSES
                or type(e['finished_at'])is not int or e['finished_at']<=0
                or type(e['retry_after'])is not int or e['retry_after']!=(e['finished_at']+RETRY_DELAY if e['cause']=='api_503'else 0)
                or not (e['calls']is None and e['responses']is None and 'provenance'in e
                    or type(e['calls'])is int and 1<=e['calls']<=6
                    and type(e['responses'])is int and 0<=e['responses']<=e['calls']
                    or e['cause']=='segmentation_review' and type(e['calls'])is int and type(e['responses'])is int
                    and e['calls']==e['responses']==0
                    and e['reservation'].get('status')=='analysis_checkpointed'
                    and len(e['reservation'].get('analysis_checkpoint',{}).get('readings',[]))==2)):raise ValueError()
        if 'provenance'in e:
            import re
            p=e['provenance']
            if (type(p)is not dict or set(p)!={'run_id','sha','evidence_digest'}or type(p['run_id'])is not int or p['run_id']<=0
                    or not re.fullmatch('[a-f0-9]{40}',p['sha'])or not re.fullmatch('[a-f0-9]{64}',p['evidence_digest'])):raise ValueError()
        if 'diagnostics'in e:
            d=e['diagnostics']
            if type(d)is not dict or set(d)-{'reason_codes','schema_issues','segmentation_policy_version','response_schema_policy_version'}:raise ValueError()
            if 'response_schema_policy_version'in d and (e['cause']!='response_schema'
                    or type(d['response_schema_policy_version'])is not int
                    or not 1<=d['response_schema_policy_version']<=RESPONSE_SCHEMA_POLICY_VERSION):raise ValueError()
            if 'segmentation_policy_version'in d and (e['cause']!='segmentation_review'
                    or type(d['segmentation_policy_version'])is not int
                    or not 1<=d['segmentation_policy_version']<=SEGMENTATION_POLICY_VERSION):raise ValueError()
            reasons=d.get('reason_codes',[]);schemas=d.get('schema_issues',[])
            if type(reasons)is not list or len(reasons)>16 or any(r not in REASONS for r in reasons):raise ValueError()
            if type(schemas)is not list or len(schemas)>8:raise ValueError()
            for issue in schemas:
                if (type(issue)is not dict or set(issue)!={'type','path'}or issue['type']not in ERROR_TYPES
                    or type(issue['path'])is not list or len(issue['path'])>16
                    or any(not(type(p)is int and 0<=p<=300 or type(p)is str and p in FIELDS)for p in issue['path'])):raise ValueError()
        reserved=e['reservation']
        if (type(reserved)is not dict or set(reserved)-{RETRY_KEY,'analysis_checkpoint'}!={'page','status','authority','units','analysis'}
                or any(reserved['page'][k]!=record['page'][k]for k in ('source','page_number','stable_page_identity'))
                or reserved['status']not in {'analysis_started','analysis_checkpointed'} or reserved['units']or reserved['analysis']):raise ValueError()
        if reserved['status']=='analysis_checkpointed':
            from .pdf_analysis_checkpoint import validate as validate_checkpoint
            validate_checkpoint(reserved.get('analysis_checkpoint'))
            if reserved['analysis_checkpoint']['pending']is not None or len(reserved['analysis_checkpoint']['readings'])!=2:raise ValueError()
        reconstruct=deepcopy(reserved)
        if previous:reconstruct[KEY]=deepcopy(previous)
        if digest(reconstruct)!=e['reservation_digest']or digest(previous)!=e['previous_history_digest']:raise ValueError()
        previous.append(e)
    if record['status']=='analysis_failed'and not history and retry is None:raise ValueError()
    if record['status']=='analysis_review'and not history:raise ValueError()
