"""Quiescent metadata state machine; no AI, financial writer or new storage.

The hosted adapter supplies independently read source/UI/ledger evidence and
the existing ScriptLock port. Selection requires explicit completed capacity
maintenance, fresh owner quiescence and financial-OFF.
"""
from copy import deepcopy
from hashlib import sha256
from . import receipt_pdf_draft_refresh as p
from .receipt_review_capacity_cutover import HISTORY,save
from .receipt_review_column_cutover import unpack_archive


def plans(batch):
    p.require(type(batch)is dict and set(batch)=={'schema','config','selection','plans_packed','before_catalog_digest','catalog_digest',
        'requests_digest','before_source_digest','new_uuids','posting_authority','financial_write_count','digest'}
        and batch['schema']==p.BATCH_SCHEMA and batch['digest']==p.signature({k:v for k,v in batch.items()if k!='digest'})
        and batch['posting_authority']is False and type(batch['financial_write_count'])is int and batch['financial_write_count']==0
        and type(batch['new_uuids'])is int and batch['new_uuids']==0
        and type(batch['plans_packed'])is list and 1<=len(batch['plans_packed'])<=32)
    result=[p.validate(unpack_archive(value))for value in batch['plans_packed']]
    p.require(len({v['entry']['request_id']for v in result})==len(result)
        and len({v['entry']['case_id']for v in result})==len(result))
    return result


def unrelated(root,key,targets):
    copied=deepcopy(root);copied.get(HISTORY,{}).pop(key,None)
    for plan in targets:copied['receipt_hosted_v1']['requests'].pop(plan['entry']['request_id'],None)
    return p.signature(copied)


def run(native,batch,*,capture,observe,guard,port,verify,status,apply):
    """One metadata apply, with exact readback recovery of a lost response.

    No resend is possible after an unanswered apply. Only complete expected
    postimage + this operation's STOP + unchanged protected observations may
    establish that the first delivery completed. Otherwise retain the journal
    fence, which the existing ReceiptOwner rejects for every ordinary run.
    """
    p.require(type(apply)is bool);targets=plans(batch);config,selected=batch['config'],batch['selection']
    p.preflight(native,config,selected);guard()
    key=batch['digest'];p.require(key not in native.value.get(HISTORY,{}))
    for plan in targets:p.require(native.value['receipt_hosted_v1']['requests'].get(plan['entry']['request_id'])==plan['before_request'])
    managed=selected['receiver_lifecycle']=='pause_and_resume'
    p.require(status(managed,False)and capture()==batch['before_source_digest'])
    before=observe();guard();p.require(capture()==batch['before_source_digest'])
    counts=dict(found=len(targets),written=0,needs_review=len(targets),review_rows=0,unchanged=0,failure=0)
    if not apply:return counts
    other=unrelated(native.value,key,targets);whole=deepcopy(native.value)
    whole.setdefault(HISTORY,{})[key]=dict(schema=p.BATCH_SCHEMA,phase='started',config=deepcopy(config),batch=deepcopy(batch),
        native_before_sha256=sha256(native.payload).hexdigest(),unrelated_before_digest=other)
    save(native,whole);guard()
    def check_unrelated():p.require(unrelated(native.value,key,targets)==other)
    def invoke(action,**expected):
        check_unrelated();guard()
        answer=port.cutover_columns('capacity_refresh_'+action,key,native.transport.binding.file_id,sha256(native.payload).hexdigest())
        p.require(answer==dict(record_digest=key,financial_write_count=0,**expected));check_unrelated();guard()
    def readback():
        proof=verify(batch,False,True)
        p.require(proof.get('verified')is True and proof.get('catalog_digest')==batch['catalog_digest']
            and proof.get('requests_digest')==batch['requests_digest']
            and type(proof.get('postimage_digest'))is str and len(proof['postimage_digest'])==64)
        return proof
    if managed:invoke('pause',receiver_paused=True)
    p.require(status(False,False));guard()
    recovered=None
    try:invoke('apply',cases=len(targets))
    except Exception as error:
        # Read-only proof may resolve THIS delivery; never replay its write.
        proof=readback();p.require(observe()==before);check_unrelated();guard()
        recovered=type(error).__name__
    else:proof=readback()
    p.require(status(False,True)and observe()==before);check_unrelated();guard()
    whole=deepcopy(native.value)
    for plan in targets:
        rid=plan['entry']['request_id'];p.require(whole['receipt_hosted_v1']['requests'][rid]==plan['before_request'])
        whole['receipt_hosted_v1']['requests'][rid]=deepcopy(plan['request'])
    record=whole[HISTORY][key];record.update(phase='verified',readback=deepcopy(proof))
    if recovered:record.update(apply_delivery='reconciled_exact_readback',apply_error_type=recovered)
    save(native,whole);guard();check_unrelated()
    invoke('finish',verified=True);p.require(status(False,False)and verify(batch,False,False)==proof)
    if managed:
        whole=deepcopy(native.value);whole[HISTORY][key]['phase']='restart_started';save(native,whole);guard()
        invoke('resume',receiver_resumed=True);p.require(status(True,False)and verify(batch,True,False)==proof)
    p.require(observe()==before);check_unrelated();guard()
    whole=deepcopy(native.value);whole[HISTORY][key]['phase']='complete';save(native,whole);guard();check_unrelated()
    counts['review_rows']=len(targets)
    return counts
