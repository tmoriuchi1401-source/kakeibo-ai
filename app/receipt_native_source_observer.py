"""Current native observation of the SAME fixed historical originals.

The migration plan's snapshots remain immutable admission evidence. A subsequent
native decision changes a business snapshot, never the original's identity or
sharing authority. This observer supplies no admission, save, AI or posting
capability. Production activation must remain a separate explicit operation.
"""
from copy import deepcopy
import json
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_review_layout import PRIOR_ITEMS,MAX_ITEMS


def require(value):
    if not value:raise StateError('review_native_source_observation_changed')


class CurrentNativeSource:
    """A server-created reader of an existing native store, not a JSON claim."""
    def __init__(self, entry, services):
        from .receipt_review_purposes import check_case
        check_case(entry)
        capacity=json.loads(entry['native_snapshot_json']).get('items_capacity',PRIOR_ITEMS)if entry['kind']=='pdf_accounting'else None
        self._bind(entry['kind'],entry['native_ref'],services,item_capacity=capacity)

    def _bind(self,kind,ref,services,*,item_capacity=None):
        from .receipt_purpose_owner import NativePurposeServices
        from .receipt_review_purposes import KINDS
        require(type(services) is NativePurposeServices)
        require(kind in {'medical','intake','pdf_structure','pdf_metadata','pdf_accounting'})
        require(type(ref) is dict and set(ref)=={'namespace','key','snapshot_digest'}
            and ref['namespace']==KINDS[kind][2] and type(ref['key']) is str and 1<=len(ref['key'])<=500
            and type(ref['snapshot_digest']) is str and re.fullmatch('[a-f0-9]{64}',ref['snapshot_digest']))
        require(item_capacity is None or type(item_capacity)is int and item_capacity in {PRIOR_ITEMS,MAX_ITEMS})
        self._entry,self._services=dict(kind=kind,native_ref=deepcopy(ref)),services
        self._item_capacity=item_capacity
        self.read()

    @classmethod
    def from_native_ref(cls,kind,ref,services):
        """For the existing case factory, before a UI entry has been built."""
        result=cls.__new__(cls);result._bind(kind,ref,services);return result

    def read(self):
        """Use the actual native key and snapshot before metadata is consulted."""
        entry=deepcopy(self._entry);services=self._services
        kind,key=entry['kind'],entry['native_ref']['key']
        if kind in {'medical','intake'}:
            from .receipt_confirmation import ReceiptConfirmation,review_id
            from .receipt_reimport_production import ReimportStore
            from .receipt_intake_review import IntakeReviews
            service=services._get(kind if kind=='medical' else 'intake')
            if kind=='intake':
                require(type(service) is IntakeReviews);service=service.service
            require(type(service) is ReceiptConfirmation and type(service.store) is ReimportStore)
            old=service.store
            fresh=ReimportStore(old.transport,old.expected_digest,old.spreadsheet_id)
            observed=fresh.value.get('confirmation_items',{}).get(key)
            require(type(observed) is dict and observed.get('kind')==kind)
            source=observed['source'];require(review_id(kind,source)==key)
            owner_digest=digest(fresh.value['manifest']['owner_email'])
        else:
            from .receipt_pdf_review import PDFReviews
            from .pdf_intake_registry import RegistryStore
            from .receipt_purpose_owner import observe_pdf
            service=services._get('pdf')
            require(type(service) is PDFReviews and type(service.store) is RegistryStore)
            if kind=='pdf_accounting':
                capacities=[self._item_capacity]if self._item_capacity is not None else list(dict.fromkeys([service.item_capacity,PRIOR_ITEMS,MAX_ITEMS]))
                observed=None
                for capacity in capacities:
                    candidate=observe_pdf(service.store,kind,key,item_capacity=capacity)
                    if digest(candidate)==entry['native_ref']['snapshot_digest']:
                        observed=candidate;self._item_capacity=capacity;break
                require(observed is not None)
            else:observed=observe_pdf(service.store,kind,key)
            source=observed['source'] if kind=='pdf_structure' else observed['page']['source']
            owner_digest=service.config['owner_digest']
        require(digest(observed)==entry['native_ref']['snapshot_digest'])
        return dict(native_ref=deepcopy(entry['native_ref']),source=deepcopy(source),kind=kind,native_owner_digest=owner_digest)


def verify_current_native(bound, witness):
    """Read-only original evidence; the financial/native owner checks remain.

    Exact legacy snapshots are still mandatory for migration admission. Here an
    already admitted request must instead match the independently reread current
    native snapshot. Its source object must still have the exact source digest
    retained in the original fixed plan. No arbitrary shared file, changed
    version, source rebasing or caller-supplied metadata is accepted.
    """
    from .receipt_shared_sources import SharedSourceBindings,all_bindings
    require(type(bound) is SharedSourceBindings and bound.stage_enabled is False)
    require(type(witness) is CurrentNativeSource)
    before=witness.read();source=before['source'];plan=bound._plan()
    require(before['native_owner_digest']==digest(bound.actor_email))
    sid=source.get('source_id') or source.get('source_file_id')
    candidates=[b for b in all_bindings(plan) if b['metadata']['id']==sid
        and any(r['source_digest']==digest(source) for r in b['native_refs'])]
    require(len(candidates)==1)
    binding=candidates[0];expected=binding['metadata']
    require((source.get('sha256') or source.get('source_content_hash'))==expected['sha256Checksum'])
    require(expected['mimeType']==('application/pdf' if before['kind'].startswith('pdf_') else source.get('mime_type')))
    if before['kind']=='medical':
        require(any(b['metadata']['id']==sid for b in plan.get('owned_bindings',[])))
    origin=next(r for r in binding['native_refs'] if r['source_digest']==digest(source))
    origin_ref={k:origin[k] for k in ('namespace','key','snapshot_digest')}
    # Reuse the existing dual-identity/ACL/version/checksum verifier. This
    # retained origin ref proves SOURCE metadata only; it is never substituted
    # for the independently observed current business ref below.
    answer=bound.verify(origin_ref,source)
    require(witness.read()==before and bound._plan()==plan)
    if before['kind']=='medical':answer['source']['classification']='medical'
    answer.update(schema='receipt-current-native-source-observation-v1',native_ref=before['native_ref'],
        source_binding_native_ref=origin_ref,native_observation_digest=digest(before))
    return answer
