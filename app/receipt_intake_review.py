"""Legacy kind questions in the existing review owner; validation only.

A human general answer never substitutes for the existing privacy gate. Native
inputs/history are observed and proposed, never closed, rerouted or sent to AI.
"""
from copy import deepcopy

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_confirmation import ReceiptConfirmation, intake_answer, MULTIPAGE_DISABLED_REASON, PRIVACY_UNKNOWN_REASON
from .receipt_reimport_production import ReimportStore

KINDS={'一般（非医療）':'一般の買物','医療':'医療','給与':'対象外','対象外':'対象外','判断不可':''}


class IntakeReviews:
    def __init__(self,service,*,shared_sources=None):
        if type(service) is not ReceiptConfirmation or type(service.store) is not ReimportStore:
            raise StateError('review_purpose_native_connection_unavailable')
        from .receipt_shared_sources import SharedSourceBindings
        if shared_sources is not None and type(shared_sources) is not SharedSourceBindings:
            raise StateError('review_purpose_native_connection_unavailable')
        self.service,self.shared_sources=service,shared_sources

    def observe(self,key):
        old=self.service.store
        fresh=ReimportStore(old.transport,old.expected_digest,old.spreadsheet_id)
        current=ReceiptConfirmation(fresh,self.service.db,self.service.verify_source)
        item=current.items.get(key)
        if (type(item) is not dict or item.get('kind')!='intake'
                or item.get('status') not in {'waiting','pending','superseded'}
                or type(item.get('inputs')) is not list or len(item['inputs'])!=8):
            raise StateError('review_purpose_native_snapshot_changed')
        return deepcopy(item)

    def source(self,key,item):
        ref=dict(namespace='receipt_confirmation',key=key,snapshot_digest=digest(item))
        if self.shared_sources and self.shared_sources.contains_source(item['source']['source_id']):
            return self.shared_sources.verify(ref,item['source'])['source']
        metadata=self.service.verify_source(item['source'],item['folder_id'])
        if type(metadata) is not dict or metadata.get('version')!=item['source']['version']:
            raise StateError('review_purpose_native_source_changed')
        return {**{k:item['source'][k] for k in ('source_id','version','sha256','mime_type')},'classification':'unknown'}

    def make_case(self,key):
        from .receipt_review_purposes import make_case
        item=self.observe(key);held=('native_pending_unknown_no_retry' if item['status']=='pending' else
            'native_source_revision_hold' if item['status']=='superseded' else '')
        source=None
        if not held:
            try:source=self.source(key,item)
            except StateError as error:
                if str(error) not in {'review_purpose_native_source_changed','confirmation_source_changed'}:raise
                held='native_source_revision_hold'
        answer=intake_answer(item['inputs'])
        selected={'一般の買物':'一般（非医療）','医療':'医療','対象外':'対象外'}.get(answer,'')
        return make_case('intake',key,item,source=source,hold_reason=held,
            original_url='https://drive.google.com/file/d/'+item['source']['source_id']+'/view',
            draft=dict(action='',kind=selected,note=item['reason'] if item.get('reason') in {MULTIPAGE_DISABLED_REASON,PRIVACY_UNKNOWN_REASON} else PRIVACY_UNKNOWN_REASON if not held else ''),choices=['種類を確認','保留する'])

    def validate(self,snapshot,entry):
        from .receipt_review_purposes import validate_snapshot
        inputs=validate_snapshot(snapshot,entry);key=entry['native_ref']['key'];item=self.observe(key)
        if digest(item)!=entry['native_ref']['snapshot_digest'] or self.source(key,item)!=entry['source']:
            raise StateError('review_purpose_native_snapshot_changed')
        if item['status']!='waiting':raise StateError('review_purpose_native_unknown_no_retry')
        if inputs['action'] not in {'種類を確認','保留する'} or inputs['kind'] not in KINDS:
            raise ValueError('intake_kind_input_required')
        sensitive=item.get('gate',{}).get('classification') in {'medical','payroll'}
        if sensitive and inputs['kind']=='一般（非医療）':raise ValueError('intake_sensitive_kind_cannot_be_generalized')
        proposed=deepcopy(item['inputs'])
        # Existing non-kind input (including an explicit hold) is never silently
        # discarded by converting this question to a different UI shape.
        if any(proposed[:7]):raise ValueError('intake_existing_inputs_require_reconciliation')
        if inputs['action']=='種類を確認':proposed[7]=KINDS[inputs['kind']]
        if self.observe(key)!=item or self.source(key,item)!=entry['source']:
            raise StateError('review_purpose_native_snapshot_changed')
        return dict(state='保留' if inputs['action']=='保留する' or inputs['kind']=='判断不可' else '検証済み・未記帳',
            issues=[],posting_authority=False,financial_write_count=0,native_proposal=dict(inputs=proposed,
                human_kind=inputs['kind'],action=inputs['action']),native_apply=False,ai_authority=False,source_action_authority=False)
