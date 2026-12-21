"""Ordinary native PDF exceptions -> existing unified review, financial OFF.

The existing page/Unit engine collects projection targets. Only after its native
work finishes do fresh native readers build cases; no old Sheet input is read.
"""
from .drive_run_state import StateError
from time import monotonic


def require(value):
    if not value:raise StateError('receipt_scan_pdf_review_changed')


class UnifiedPDFProjection:
    def __init__(self,runtime,context,plans,*,case_pacer=None,deadline=float('inf'),clock=monotonic,before_stage=None,admit=None):
        from .receipt_hosted import HostedReceiptPipeline
        from .receipt_hosted_writer import NativeReceiptWriter,ProductionReceiptAuthority
        from .receipt_purpose_owner import NativePurposeServices
        from .receipt_pdf_review import PDFReviews
        from .pdf_intake_registry import RegistryStore
        from .page_receipt_model import digest
        require(type(runtime) is HostedReceiptPipeline and type(runtime.native_apply) is bool
            and runtime.owner.financial_apply is runtime.native_apply
            and runtime.legacy_migration is False and type(runtime.writer) is NativeReceiptWriter
            and type(runtime.writer.authority) is ProductionReceiptAuthority
            and type(runtime.purpose_services) is NativePurposeServices and runtime.review is not None)
        state=runtime.owner.read()
        require((state['financial_write_enabled'] is False or runtime.native_apply is True) and 'review_only_plan' not in state)
        runtime.writer.authority.check()
        service=runtime.purpose_services._get('pdf')
        require(type(service) is PDFReviews and type(context.store) is RegistryStore
            and service.store.anchor==context.store.anchor
            and service.config==context.config['registry'] and service.store.load()==context.store.load()
            and service.config['owner_digest']==digest(runtime.owner.store.value['manifest']['owner_email']))
        require(type(plans) is list and len(plans)>=1 and (getattr(context,'work_window',None) is not None or len(plans)<=3)
            and len({s['source_id'] for s in plans})==len(plans))
        require(admit is None or callable(admit))
        self.runtime,self.context,self.service,self.plans=runtime,context,service,plans
        self.targets=set();self.case_pacer=case_pacer;self.deferred=0;self.legacy_held=0
        self.deadline=deadline
        self.clock=clock
        self.budget_deferred=0
        self.before_stage=before_stage
        self.admit=admit

    def _can_start(self):
        # Admission only defers new work. A started native intake must retain
        # its existing claim/finish/readback even if time or quota runs out.
        return (self.clock()+120<self.deadline
                and (self.admit is None or self.admit() is True))

    def pending(self,key):
        from .pdf_intake_registry import TERMINAL
        record=self.service.store.load()['pages'][key]
        if record['status'] in TERMINAL:return
        page=record['page']
        kind='pdf_structure' if page['automatic_classification']=='normal' and not page['clearly_sensitive'] else 'pdf_metadata'
        self.targets.add((kind,page['source']['source_file_id'] if kind=='pdf_structure' else key))
    def unit(self,key,uid):self.targets.add(('pdf_accounting',uid))

    # Accounting completion and UI retirement have separate outcomes. This
    # adapter neither removes columns nor touches an old projection's cells.
    def hide_pending(self,key):pass
    def hide(self,key,uid):pass

    def flush(self):
        from .receipt_purpose_owner import make_pdf_case,stage
        from .pdf_intake_registry import TERMINAL
        runtime=self.runtime;state=runtime.owner.read();entries=[]
        native=self.service.store.load()
        require(native==self.context.store.load())
        seen=set();targets=sorted(self.targets);self.budget_deferred=0
        capacity_observed=False
        for index,(kind,key) in enumerate(targets):
            if not self._can_start():
                self.budget_deferred+=len(targets)-index;break
            if getattr(self,'skip_owned',False) and any(r.get('kind')==kind
                    and r.get('native_ref',{}).get('namespace')=='pdf_registry'
                    and r['native_ref'].get('key')==key for r in state['requests'].values()):
                continue  # Read-only no-op; never replay old input or authority.
            if not capacity_observed:
                from .receipt_review_layout import status_capacity
                self.service.item_capacity=status_capacity(runtime.review.status());capacity_observed=True
                if not self._can_start():
                    self.budget_deferred+=len(targets)-index;break
            entry=make_pdf_case(self.service,kind,key);source=entry['source']
            require(type(source) is dict and runtime.purpose_services._source_bindings(entry) is None)
            planned=[s for s in self.plans if s['source_id']==source['source_id']]
            from .receipt_source_identity import pdf_original
            require(len(planned)==1 and source==pdf_original(runtime.owner.store.value,planned[0]))
            pages=[r for r in native['pages'].values() if r['page']['source']['source_file_id']==source['source_id']]
            if any(r['status']=='analysis_started' for r in pages):
                kind,key='pdf_structure',source['source_id']
                entry=make_pdf_case(self.service,kind,key)
                require(entry['hold_reason']=='native_pending_unknown_no_retry')
            if entry['case_id']in seen:continue
            seen.add(entry['case_id'])
            require(len(pages)==planned[0]['page_count'] and all(r['status']!='privacy_observation_changed' for r in pages))
            previous=[r for r in state['requests'].values() if r.get('case_id')==entry['case_id']]
            if kind=='pdf_accounting':
                units=[r['units'][key] for r in pages if key in r['units']]
                require(len(units)==1 and units[0]['intent'] is None
                    and units[0]['status'] not in TERMINAL)
                unit=units[0]
                if not previous and (unit['candidate'].get('ui_projected') or unit['posting_authority'] is not None
                        or unit['candidate'].get('posting') is not None):
                    self.legacy_held+=1;continue  # No implicit adoption of old drafts/registrations.
            historical=[s.get('source',s) for s in runtime.owner.store.value['manifest'].get('sources',[])]
            historical += [r.get('source',{}) for r in state['records'].values()]
            require(source['source_id'] not in runtime.owner.store.value.get('records',{})
                and not any(s.get('source_id')==source['source_id'] or s.get('sha256')==source['sha256'] for s in historical)
                and runtime.source_owner_check is not None and runtime.source_owner_check(source) is False)
            runtime._fresh(source);runtime.purpose_services.observe(entry)
            if previous:
                if not all(r.get('native_ref')==entry['native_ref'] and r.get('kind')==kind for r in previous):
                    # The old case still owns its UUID, input and snapshot.
                    # Hold this projection; never rearm or replace it, and do
                    # not abort independent native work already validated.
                    self.legacy_held+=1
                continue
            entries.append(entry)
        require(self.service.store.load()==native and self.context.store.load()==native)
        from .receipt_native_migration import STAGE_LIMIT
        self.deferred=len(entries)+self.budget_deferred;written=0
        for index,entry in enumerate(entries[:STAGE_LIMIT]):
            # Leave room for the current intake and exact readback. Do not
            # begin a new request merely to meet this run's projection count.
            if not self._can_start():
                self.budget_deferred+=len(entries[:STAGE_LIMIT])-written;break
            if index and self.case_pacer is not None:self.case_pacer()
            if not self._can_start():
                self.budget_deferred+=len(entries[:STAGE_LIMIT])-written;break
            if self.before_stage is not None:self.before_stage()
            if stage(runtime,entry,ordinary_question=True,admit=self._can_start) is None:
                self.budget_deferred+=len(entries[:STAGE_LIMIT])-written;break
            written+=1;self.deferred-=1
        return written
