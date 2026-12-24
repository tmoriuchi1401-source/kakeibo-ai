"""Bounded normal-candidate plans under the existing zero-write hosted role.

No reservation, registration, AI, source operation, persistence or writer apply.
The selector is private configuration, never financial authority.
"""
from copy import deepcopy
from hashlib import sha256
import json,re
from .drive_run_state import StateError

SCHEMA='receipt-normal-candidate-plan-only-v1'
KEY='review_normal_candidate_plan'
UUID=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def require(value):
    if not value:raise StateError('receipt_normal_plan_only_changed')


def configuration(env):
    # A completed one-off selector must not intercept unrelated sources or
    # ordinary schedules. Restoring the private instruction is an operator task.
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON') or 'null')
    value=info.get(KEY) if type(info)is dict else None
    if value is None:return None
    if env.get('GITHUB_EVENT_NAME')=='schedule' or env.get('MANUAL_SCOPE') not in {None,'','drive_receipts','receipts','all'}:
        return None
    fields={'schema','native_file_id','before_native_sha256','parent_sha256',
        'financial_sha256','financial_metadata_sha256','requests'}
    require(type(value)is dict and set(value)==fields and value['schema']==SCHEMA
        and type(value['native_file_id'])is str and re.fullmatch(r'[A-Za-z0-9_-]{10,150}',value['native_file_id'])
        and all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k]) for k in fields-{'schema','native_file_id','requests'})
        and type(value['requests'])is list and 1<=len(value['requests'])<=3)
    for request in value['requests']:
        require(type(request)is dict and set(request)=={'request_id','plan_digest'}
            and type(request['request_id'])is str and UUID.fullmatch(request['request_id'])
            and type(request['plan_digest'])is str and re.fullmatch('[a-f0-9]{64}',request['plan_digest']))
    require(len({r['request_id'] for r in value['requests']})==len(value['requests'])
        and not any(k.startswith('review_') and k!=KEY and v is not None and v is not False
            for k,v in info.items()))
    return deepcopy(value)


def execution_request(env,scope):
    require(configuration(env)==scope and scope is not None
        and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GITHUB_RUN_ATTEMPT')=='1'
        and env.get('GITHUB_ACTOR')==env.get('GITHUB_TRIGGERING_ACTOR')==env.get('GITHUB_REPOSITORY','').split('/')[0]
        and env.get('RUNNER_DEBUG')!='1' and env.get('MANUAL_SCOPE')=='drive_receipts' and env.get('MANUAL_MODE')=='preview'
        and not env.get('RECEIPT_PARENT_ATTEMPT')
        and env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256',scope['parent_sha256'])==scope['parent_sha256'])


def execute(runtime,runner,scope):
    from .receipt_normal_candidate import complete
    from .receipt_normal_pdf_posting import normal_context,observe_financial
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority
    require(type(runtime.writer.authority)is ReviewOnlyReceiptAuthority)
    execution_request(runtime.writer.authority.env,scope)
    require(runtime.owner.store.transport.binding.file_id==scope['native_file_id'])
    def guard():
        normal_context(runtime,financial=False)
        require(sha256(runtime.owner.store.payload).hexdigest()==scope['before_native_sha256']
            and runtime.owner.store.transport.read()==runtime.owner.store.payload)
        money=observe_financial(runtime)
        require(all(money[k]==scope[k] for k in ('financial_sha256','financial_metadata_sha256')))
    guard();results=[]
    for index,selected in enumerate(scope['requests'],1):
        require(selected['request_id']in runtime.owner.read()['requests'])
        guard();first=complete(runtime,runner,selected['request_id'],apply=False)
        second=complete(runtime,runner,selected['request_id'],apply=False)
        require(first==second and first['posting_authority']is False and first['financial_write_count']==0
            and first['plan']['digest']==selected['plan_digest'])
        guard();plan=first['plan']
        # No request/source IDs, amounts, merchant names or raw rows in logs.
        results.append(dict(selection_index=index,plan_digest=plan['digest'],
            expense_rows=plan['item_count'],receipt_rows=plan['receipt_count'],import_rows=plan['import_count']))
    guard()
    return dict(mode=SCHEMA,status='read_only_plans_verified',found=len(results),written=0,
        financial_write_requests=0,Root_write_requests=0,registry_write_requests=0,AI_requests=0,
        source_operations=0,posting_authority=False,plans=results)


def run_from_environment(settings,env):
    from .receipt_hosted import production_authority,HostedReceiptPipeline
    from .receipt_hosted_writer import ReviewOnlyReceiptAuthority,NativeReceiptWriter
    from .receipt_confirmation_production import open_context
    from .receipt_purpose_owner import open_services,review_source_folder
    from .receipt_hosted_review import open_review
    from .receipt_pipeline import ReceiptPipeline
    from .receipt_pdf_posting import open_runner
    from .sheets import SheetsReadPacer
    from .utils import now_jst_string
    scope=configuration(env);execution_request(env,scope)
    current_authority=production_authority(settings,env)
    authority=ReviewOnlyReceiptAuthority(dict(env,RECEIPT_REVIEW_ONLY_PARENT_SHA256=scope['parent_sha256']),current_authority.ledger)
    authority.check();current,native,db,verify=open_context(env,False)
    require(current.spreadsheet_id==settings.spreadsheet_id)
    port=open_review(env,native.value['manifest'],settings.spreadsheet_id,review_source_folder(settings,native,env))
    pacer=getattr(db,'_read_pacer',None) or SheetsReadPacer();db._read_pacer=pacer
    services=open_services(settings,native,verify,env,read_pacer=pacer)
    service=services._get('pdf');runner=open_runner(service,db,apply=False)
    writer=NativeReceiptWriter(db,authority,clock=now_jst_string)
    runtime=HostedReceiptPipeline(native,ReceiptPipeline(db,None),sources={},verify_source=verify,
        review=port,writer=writer,native_apply=False,legacy_migration=False,purpose_services=services)
    return execute(runtime,runner,scope)


def preview_from_environment(env):
    from .settings import Settings
    return run_from_environment(Settings(),env)
