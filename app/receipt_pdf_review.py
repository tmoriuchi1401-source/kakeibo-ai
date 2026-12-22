"""Existing PDF registry -> same-tab, read-only purpose validation.

Drive supplies the original checksum/version; a page kind or a grouping draft
never supplies AI/posting authority. No source bytes, native mutation, proof
client, financial writer or new persistence is opened by this adapter.
"""
from copy import deepcopy
import json
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .pdf_intake_registry import RegistryStore
from .pdf_intake_authority import validate_page


class PDFReviews:
    def __init__(self, store, read_metadata, config, *, shared_sources=None,read_categories=None,normal_source=None,item_capacity=40):
        if type(store) is not RegistryStore:
            raise StateError('review_purpose_native_connection_unavailable')
        self.store, self.read_metadata, self.config = store, read_metadata, deepcopy(config)
        from .receipt_shared_sources import SharedSourceBindings
        if shared_sources is not None and type(shared_sources) is not SharedSourceBindings:
            raise StateError('review_purpose_native_connection_unavailable')
        self.shared_sources=shared_sources
        self.read_categories=read_categories
        self.normal_source=normal_source
        from .receipt_review_layout import PRIOR_ITEMS,MAX_ITEMS
        if item_capacity not in (PRIOR_ITEMS,MAX_ITEMS):raise StateError('review_purpose_native_connection_unavailable')
        self.item_capacity=item_capacity

    def source(self, native_source, *, native_ref=None,native_snapshot=None):
        """Fresh Google checksum, exact version and existing owner/location.

        A missing provider checksum keeps the case held. Do not invent a Drive
        version from SourceRef, or download a privacy-unknown original merely
        to turn a held projection into an editable case.
        """
        sid = native_source['source_file_id']
        before = self.read_metadata(sid)
        if (before.get('id') != sid or before.get('mimeType') != 'application/pdf'
                or before.get('trashed') is not False
                or before.get('parents') not in ([self.config['inbox_id']], [self.config['processed_id']])
                or type(before.get('version')) is not str
                or not re.fullmatch('[1-9][0-9]*', before['version'])
                or not re.fullmatch('[1-9][0-9]*', str(before.get('size', '')))
                or int(before['size']) > 50 * 1024 * 1024
                or before.get('sha256Checksum') != native_source['source_content_hash']
                or len(before.get('owners', [])) != 1
                or type(before['owners'][0].get('emailAddress')) is not str):
            raise StateError('review_purpose_native_source_changed')
        if self.read_metadata(sid) != before:
            raise StateError('review_purpose_native_source_changed')
        if (self.normal_source is not None and not (self.shared_sources is not None and self.shared_sources.contains_source(sid))):
            original=self.normal_source(native_source,before)
            if original is not None:return original
        if digest(before['owners'][0]['emailAddress']) != self.config['owner_digest']:
            # Existing Script registration requires its exact original owner.
            # A historical shared original is not thereby a changed original,
            # and the read-only native opener is not a grant to bypass it.
            if self.shared_sources is None or native_ref is None:
                raise StateError('review_purpose_pdf_registration_owner_unbound')
            reference=native_ref
            if native_snapshot is not None:
                from .receipt_pdf_prepared_items import source_ref
                reference=source_ref(native_ref,native_snapshot)
            proof=self.shared_sources.verify(reference,native_source,first_observation=before)
            observed=proof['source']
            actual_version=proof['observation']['owner']['version'] if 'observation' in proof else observed['version']
            if actual_version!=before['version'] or observed['sha256']!=before['sha256Checksum']:
                raise StateError('review_purpose_native_source_changed')
            return observed
        return dict(source_id=sid, sha256=native_source['source_content_hash'],
                    version=before['version'], mime_type='application/pdf', classification='unknown')

    def observe(self, entry):
        from .receipt_purpose_owner import observe_pdf
        frozen=json.loads(entry['native_snapshot_json'])
        prepared=(frozen.get('items_view')or{}).get('schema')=='native-pdf-unit-items-view-v3'
        observed = observe_pdf(self.store, entry['kind'], entry['native_ref']['key'],
            item_capacity=frozen.get('items_capacity',40),prepared_categories=self.read_categories if prepared else None)
        if digest(observed) != entry['native_ref']['snapshot_digest']:
            raise StateError('review_purpose_native_snapshot_changed')
        native_source = observed['source'] if entry['kind'] == 'pdf_structure' else observed['page']['source']
        try: source = self.source(native_source,native_ref=entry['native_ref'],native_snapshot=observed)
        except StateError as error:
            if str(error) != 'review_purpose_pdf_registration_owner_unbound':raise
            raise StateError('review_purpose_native_source_changed') from None
        if source != entry['source']:
            raise StateError('review_purpose_native_source_changed')
        return observed

    def validate(self, snapshot, entry, *, confirmation=None):
        from .receipt_review_purposes import validate_snapshot
        observed = self.observe(entry)
        inputs = validate_snapshot(snapshot, entry)
        if confirmation is not None and entry['kind']!='pdf_accounting':
            raise StateError('pdf_native_registered_confirmation_wrong_purpose')
        if entry['kind'] == 'pdf_structure':
            pages = observed['pages']
            count = observed['source']['page_count']
            if [page['page_number'] for page in pages] != list(range(1, count + 1)):
                raise StateError('review_purpose_native_snapshot_changed')
            partition = checked_partition(inputs['partition'], count)
            proposal = dict(partition=partition, pages=deepcopy(pages))
        elif entry['kind'] == 'pdf_metadata':
            page = validate_page(observed['page'])
            kinds = {'一般（非医療）': 'general_receipt', '医療': 'medical',
                     '給与': 'payroll', '判断不可': 'unknown'}
            if inputs['action'] != '種類を確認' or inputs['kind'] not in kinds:
                raise ValueError('pdf_kind_input_required')
            chosen = kinds[inputs['kind']]
            if chosen == 'general_receipt' and (page['automatic_classification'] in {'medical', 'payroll'}
                    or page['human_page_kind'] in {'medical', 'payroll'} or page['clearly_sensitive']):
                raise ValueError('pdf_sensitive_kind_cannot_be_generalized')
            proposal = dict(page_key=observed['page_key'], human_page_kind=chosen,
                            page=page, action=inputs['action'])
        elif entry['kind']=='pdf_accounting':
            from .receipt_pdf_items import to_native_snapshot
            if self.read_categories is None or not observed['items_view'] or observed['items_hold']:
                raise StateError('review_purpose_native_connection_unavailable')
            before=self.store.load();record=before['pages'][observed['page_key']];unit=record['units'][observed['unit_id']]
            categories=self.read_categories()
            proposal=to_native_snapshot(observed['unit_id'],unit,observed['items_view']['digest'],inputs,categories,confirmation=confirmation,
                capacity=observed.get('items_capacity',40),
                prepared_page=record['page'] if observed['items_view']['schema']=='native-pdf-unit-items-view-v3' else None)
            if self.store.load()!=before or self.read_categories()!=categories:
                raise StateError('review_purpose_native_snapshot_changed')
            self.observe(entry)
            good=proposal['validation']['status']=='ready_to_confirm'
            return dict(state='検証済み・未記帳' if good else '保留',issues=[] if good else ['native_validation_required'],
                posting_authority=False,financial_write_count=0,native_proposal=proposal,native_apply=False,
                ai_authority=False,source_action_authority=False)
        else:raise StateError('review_purpose_native_connection_unavailable')
        self.observe(entry)  # Race after validation must not publish success.
        return dict(state='検証済み・未記帳', issues=[], posting_authority=False,
                    financial_write_count=0, native_proposal=proposal,
                    native_apply=False, ai_authority=False, source_action_authority=False)


def checked_partition(raw, count):
    """Ordered, exhaustive page partition; no omitted/duplicated/fake pages."""
    try:
        groups = json.loads(raw)
        if (type(groups) is not list or not 1 <= len(groups) <= count
                or any(type(group) is not list or not group or
                       any(type(n) is not int for n in group) for group in groups)
                or [n for group in groups for n in group] != list(range(1, count + 1))):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('pdf_complete_ordered_partition_required') from None
    return groups


def open_reviews(env, settings):
    """Read all native ownership using its bound registry, not inbox admission.

    The normal receipt inbox can differ from the historical PDF inbox. Only
    the existing read-only ownership opener is used; the writable Context's
    strict current inbox/source/authority checks are unchanged.
    """
    from .pdf_intake_production import open_ownership_registry
    from .google_clients import read_only_drive_service
    store = open_ownership_registry(env, settings)
    from .receipt_shared_sources import open_existing
    shared=open_existing(env,settings)
    fields = 'id,mimeType,parents,version,trashed,size,sha256Checksum,owners(emailAddress)'
    def metadata(sid):
        return read_only_drive_service().files().get(fileId=sid, fields=fields).execute(num_retries=0)
    def categories():
        from .sheets import SheetsDB
        from .receipt_hosted_writer import ReadOnlyFinancialDB
        from .google_clients import read_only_sheets_service
        return ReadOnlyFinancialDB(SheetsDB(settings.spreadsheet_id,service=read_only_sheets_service())).categories()
    return PDFReviews(store, metadata, store.io.config,shared_sources=shared,read_categories=categories)
