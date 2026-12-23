"""Single receipt owner using the existing private Google receipt store.

No credential issuer, scheduler, local fence, new infrastructure, or live
financial activation. All side effects are preceded by a read-back durable
intent. The existing Actions lock is REQUIRED; this store is not a CAS lock.
"""
from copy import deepcopy
from .receipt_timing import timed
from hashlib import sha256
import json

from .drive_run_state import StateError
from .models import ReceiptItem, ReceiptResult
from .page_receipt_model import digest
from .receipt_pipeline import ReceiptPipeline
from .receipt_privacy_gate import evaluate_receipt_privacy
from .receipt_review_cases import (make_case, make_row, preview, request_id,
                                   source_identity, validate_snapshot)
from .receipt_review_snapshot import candidate_rows
from .receipt_validation import validate_receipt_result
from .utils import canonical_hash

KEY = 'receipt_hosted_v1'
BUSY = {'ai_started', 'review_started', 'writer_started', 'publishing'}
STATES = BUSY | {'analyzed', 'review', 'held', 'validated_unposted', 'synthetic_complete', 'posted'}


class ReceiptOwner:
    def __init__(self, store, *, financial_apply=False):
        self.store = store
        self.financial_apply = financial_apply
        self.read()

    def read(self):
        from .receipt_normal_scope import completed
        completed(self.store.value)
        from .receipt_source_operation import guard_history
        guard_history(self.store.value)
        from .receipt_analyzed_recovery import guard_history as analyzed_history
        analyzed_history(self.store.value)
        from .receipt_source_restoration import guard_history as restoration_history
        restoration_history(self.store.value)
        from .receipt_source_identity import lookup,check_owner_policy
        check_owner_policy(self.store.value)
        lookup(self.store.value,{})  # Validate every installed baseline, even before intake.
        from .receipt_review_column_reconciliation import resolved,HISTORY as reconciliation_history
        from .receipt_review_capacity_recovery import guard_history as capacity_recovery_history
        from .receipt_capacity_no_effect import resolved as capacity_resolved,HISTORY as capacity_reconciliations
        capacity_recovery_history(self.store.value)
        from .receipt_capacity_completion import guard_history as capacity_completion_history
        capacity_completion_history(self.store.value)
        cutovers=self.store.value.get('receipt_review_column_cutover_history',{})
        if type(cutovers) is not dict or any(type(r) is not dict or r.get('phase')!='complete' and not(resolved(self.store.value,k,r)or capacity_resolved(self.store.value,k,r)) for k,r in cutovers.items()):
            raise StateError('receipt_hosted_unknown_no_retry')
        reconciliations=self.store.value.get(reconciliation_history,{})
        if type(reconciliations) is not dict or any(not resolved(self.store.value,k,cutovers.get(k)) for k in reconciliations):
            raise StateError('receipt_hosted_unknown_no_retry')
        capacity_proofs=self.store.value.get(capacity_reconciliations,{})
        if type(capacity_proofs)is not dict or any(not capacity_resolved(self.store.value,k,cutovers.get(k))for k in capacity_proofs):
            raise StateError('receipt_hosted_unknown_no_retry')
        value = self.store.value.get(KEY)
        fields={'schema', 'enabled', 'financial_write_enabled', 'records', 'requests', 'stopped'}
        if (type(value) is not dict or set(value) not in (fields,fields|{'review_only_plan'})
                or value['schema'] != KEY or value['enabled'] is not True
                or type(value['financial_write_enabled']) is not bool
                or value['financial_write_enabled'] and not self.financial_apply
                or type(value['records']) is not dict or type(value['requests']) is not dict
                or type(value['stopped']) is not bool):
            raise StateError('receipt_hosted_state_missing_or_invalid')
        if 'review_only_plan' in value:
            from .receipt_purpose_owner import check_review_only_plan
            check_review_only_plan(value['review_only_plan'])
            if value['financial_write_enabled'] or self.financial_apply:
                raise StateError('receipt_hosted_review_only_requires_financial_off')
        hashes = set()
        for sid, record in value['records'].items():
            if 'manual_posting_request' in record:
                from .receipt_manual_posting import check_source_record
                check_source_record(record, value['requests'])
            else:
                source_identity(record['source'])
            if (sid != record['source']['source_id'] or record['state'] not in STATES
                    or record['source']['sha256'] in hashes):
                raise StateError('receipt_hosted_state_invalid')
            if 'legacy' in record:
                from .receipt_legacy_posting import validate_context
                validate_context(record['legacy'], record['source'])
                if (record['state'] not in {'review_started', 'review', 'held', 'validated_unposted',
                                           'writer_started', 'publishing', 'posted'}
                        or record.get('entry', {}).get('baseline_digest') != record['legacy']['entry']['baseline_digest']
                        or canonical_hash(record['parsed']) != record['legacy']['before']['import_rows'][0][10]):
                    raise StateError('receipt_hosted_legacy_binding_invalid')
            hashes.add(record['source']['sha256'])
        for rid, record in value['requests'].items():
            request_id(rid)
            if record.get('schema') == 'receipt-native-review-request-v1':
                from .receipt_purpose_owner import check_request
                check_request(record,rid)
                if 'application' in record and record['application']['binding']['owner_email']!=self.store.value['manifest'].get('owner_email'):
                    raise StateError('receipt_intake_application_unknown_no_retry')
                continue
            if (record['state'] not in {'started', 'complete'}
                    or record['source_id'] not in value['records']
                    or len(record['snapshot_digest']) != 64):
                raise StateError('receipt_hosted_request_invalid')
        if (value['stopped'] or any(r['state'] in BUSY for r in value['records'].values())
                or any(r['state'] == 'started' or r.get('posting', {}).get('phase', 'complete') != 'complete'
                       for r in value['requests'].values())):
            raise StateError('receipt_hosted_unknown_no_retry')
        return deepcopy(value)

    def save(self, value):
        # ReimportStore.save already checks the old payload, writes once and
        # independently reads the same Drive file back. Preserve all old keys.
        whole = deepcopy(self.store.value)
        whole[KEY] = deepcopy(value)
        self.store.save(whole)


class IsolatedReceiptWriter:
    """Exercise the unchanged materializer against its existing PlanningDB.

    Only this explicit, in-memory sink is provided in this change. There is no
    flag that converts an unposted request into live financial authority.
    """
    def __init__(self, categories):
        from .receipt_plan.planning import PlanningDB
        self.db = PlanningDB(categories)

    def write(self, parsed, sid, link):
        categories = self.db.categories()
        valid, _ = validate_receipt_result(parsed, categories)
        if not valid or parsed.transaction_kind != 'purchase':
            raise StateError('receipt_hosted_invalid_post')
        from .receipt_plan.planning import PlanningDB
        expected = PlanningDB(categories)
        clock = lambda: '2026-01-01 00:00:00'
        ReceiptPipeline(expected, None, clock=clock)._materialize_result(parsed, sid, link, [])
        ReceiptPipeline(self.db, None, clock=clock)._materialize_result(parsed, sid, link, [])
        # Independent read of the memory ledger, including every field/ID.
        actual = [(t, r) for t, r in self.db.plan if r[0] in {r[0] for _, r in expected.plan}]
        if actual != expected.plan:
            raise StateError('receipt_hosted_readback_mismatch')
        return digest(expected.plan)


class HostedReceiptPipeline:
    def __init__(self, store, pipeline, *, sources, verify_source, review=None,
                 writer=None, duplicate_check=None, native_apply=False, pdf_owner_check=None,
                 legacy_migration=False, purpose_services=None, source_owner_check=None,intake_application=None,
                 history_selection=None,identity_observer=None,intake_restriction=None,inbox_confirmation=None):
        self.owner = ReceiptOwner(store, financial_apply=native_apply)
        self.pipeline, self.sources = pipeline, sources
        self.verify_source, self.review = verify_source, review
        from .receipt_hosted_writer import NativeReceiptWriter
        if writer is not None and type(writer) not in {IsolatedReceiptWriter, NativeReceiptWriter}:
            raise StateError('receipt_hosted_live_write_disabled')
        self.writer, self.duplicate_check = writer, duplicate_check
        self.native_apply = native_apply
        self.pdf_owner_check = pdf_owner_check
        # No environment-variable activation. The factory admits staging only
        # with the separately approved, typed plan in the existing Google store.
        self.legacy_migration = legacy_migration
        self.purpose_services = purpose_services
        self.source_owner_check = source_owner_check
        from .receipt_intake_application import checked_config
        self.intake_application=checked_config(intake_application) if intake_application is not None else None
        self.last_staged_count = 0
        self.history_selection = history_selection
        self.identity_observer=identity_observer
        from .drive_receipts import receipt_intake_exclusions,receipt_intake_source_matches
        receipt_intake_exclusions(intake_restriction)
        self.intake_restriction=intake_restriction
        from .receipt_inbox_confirmation import checked
        self.inbox_confirmation=checked(inbox_confirmation) if inbox_confirmation is not None else None
        self.restricted_intake=not receipt_intake_source_matches(intake_restriction,{})

    def stage_native(self, entry):
        from .receipt_purpose_owner import stage
        return stage(self,entry)

    def correction_target(self, expense_id):
        from .receipt_existing_review import correction_target
        return correction_target(self,expense_id)

    def start_correction(self, selected):
        from .receipt_existing_review import start_correction
        return start_correction(self,selected)

    def stage_history_correction(self, daily):
        """Optional approved history selector; registration stays in review."""
        from .daily_history_correction import HistoryCorrectionSelection
        return HistoryCorrectionSelection(daily).stage(self)

    def money_target(self, key, *, related_id='', expense_ids=()):
        from .receipt_existing_review import money_target
        return money_target(self,key,related_id=related_id,expense_ids=expense_ids)

    def start_money(self, selected):
        from .receipt_existing_review import start_money
        return start_money(self,selected)

    def stage_legacy(self, case):
        """Install one verified draft through the existing durable owner/lock.

        No accounting, original operation, AI, old judgment clearing or request
        registration. A failed intake retains busy intent and cannot be retried.
        """
        from .receipt_hosted_writer import NativeReceiptWriter
        from . import receipt_legacy_posting as legacy
        from .receipt_reimport_production import target_snapshot
        if (self.legacy_migration is not True or self.native_apply
                or type(self.writer) is not NativeReceiptWriter or self.review is None):
            raise StateError('receipt_legacy_migration_disabled')
        state = self.owner.read()
        if state['financial_write_enabled']:
            raise StateError('receipt_legacy_migration_requires_financial_off')
        entry = case.get('entry')
        if entry is None:
            raise StateError('receipt_legacy_prepared_evidence_required')
        source = source_identity(entry['source'])
        sid = source['source_id']
        if any(r['source']['source_id'] == sid or r['source']['sha256'] == source['sha256']
               for r in state['records'].values()):
            raise StateError('receipt_hosted_historical_owner_conflict')
        whole = self.owner.store.value
        historical = list(whole.get('confirmation_items', {}).values())
        historical += whole.get('manifest', {}).get('sources', [])
        if sid in whole.get('records', {}) or any(
                (r.get('source', r).get('source_id') == sid
                 or r.get('source', r).get('sha256') == source['sha256']) for r in historical):
            raise StateError('receipt_hosted_historical_owner_conflict')
        if self.pdf_owner_check is None or self.pdf_owner_check(source) is not True:
            raise StateError('receipt_hosted_native_owner_conflict_or_unknown')
        self.writer.authority.check()
        self._fresh(source)
        view = legacy.ConfirmationView(self.writer.db, self.writer.readers)
        before = target_snapshot(legacy.planner(view).tables(), sid)
        proof = legacy.context(case, before)
        parsed = ReceiptResult.model_validate(case['evidence']['analysis']['parsed'])
        if self.writer.legacy_requires_review(parsed, source, proof):
            raise StateError('receipt_legacy_native_review_required')
        record = dict(source=source, state='review_started', entry=deepcopy(entry),
                      parsed=deepcopy(case['evidence']['analysis']['parsed']), legacy=proof)
        state['records'][sid] = record
        self.owner.save(state)
        # Repeat native evidence/source checks after the durable reservation.
        self.writer.authority.check()
        self._fresh(source)
        legacy.checked_plan(self.writer.db, self.writer.readers, parsed, source, proof)
        self.review.intake(entry, deepcopy(case['row']))
        if self.review.lookup_source(sid, source['sha256']) != entry:
            raise StateError('receipt_hosted_review_readback_unknown')
        record['state'] = 'review'
        self.owner.save(state)
        return dict(status='needs_review', accounting_readback_complete=False,
                    financial_write_count=0, case_id=entry['case_id'])

    @timed('source_verification')
    def _fresh(self, source):
        if self.verify_source(deepcopy(source)) is not True:
            raise StateError('receipt_hosted_source_changed')

    from .receipt_inbox_confirmation import bound_pipeline
    @bound_pipeline
    def process_bytes(self, raw, mime, sid, image_url='', *, known_source_classification=None):
        state = self.owner.read()
        before = self.sources[sid]
        source = dict(source_id=sid, version=before['version'], sha256=sha256(raw).hexdigest(),
                      mime_type=mime, classification='normal', transaction_kind='purchase')
        source_identity(source)
        from .drive_receipts import receipt_intake_source_matches
        if not receipt_intake_source_matches(self.intake_restriction,source):
            raise StateError('receipt_intake_scope_changed')
        if before['sha256'] != source['sha256'] or before['mime_type'] != mime:
            raise StateError('receipt_hosted_source_changed')
        self._fresh(source)
        if mime == 'application/pdf':
            from .pdf_intake_production import page_count
            if page_count(raw) != 1:
                return dict(status='privacy_blocked', reason='whole_source_manual_structure_required')
            if self.pdf_owner_check is not None and self.pdf_owner_check(source) is not True:
                return dict(status='privacy_blocked', reason='native_pdf_owner_or_unconfirmed')
        gate = evaluate_receipt_privacy(raw, mime, known_source_classification=known_source_classification)
        if gate.classification != 'normal' or not gate.gemini_allowed or gate.buyback_evidence:
            return dict(status='privacy_blocked', classification=gate.classification)
        # Old native receipts/holds are never silently re-owned by a new UUID.
        from .receipt_confirmation import closed_intake_metadata
        from .receipt_inbox_confirmation import metadata_history
        for key,old in self.owner.store.value.get('confirmation_items', {}).items():
            historical = old.get('source', {})
            if ((historical.get('source_id') == sid or historical.get('sha256') == source['sha256'])
                    and not (closed_intake_metadata(key,old,source,exact_source=True)
                             or metadata_history(key,old,source,self.inbox_confirmation))):
                raise StateError('receipt_hosted_historical_owner_conflict')
        if sid in state['records']:
            record = state['records'][sid]
            if record['source'] != source:
                raise StateError('receipt_hosted_source_changed')
            if record['state'] != 'analyzed':
                return dict(status='needs_review' if record['state'] in {'review', 'held'} else 'skipped',
                            reason='durable_receipt_exists', accounting_readback_complete=False)
        else:
            if any(r['source']['sha256'] == source['sha256'] for r in state['records'].values()):
                raise StateError('receipt_hosted_duplicate_content')
            legacy = self.owner.store.value.get('records', {}).get(sid)
            legacy_source = next((s for s in self.owner.store.value.get('manifest', {}).get('sources', [])
                                  if s.get('source_id') == sid), None)
            if legacy is not None and legacy.get('phase') in {'requested', 'failed'}:
                raise StateError('receipt_hosted_historical_unknown')
            if legacy_source is None and any(s.get('sha256')==source['sha256'] and s.get('source_id')!=sid
                   for s in self.owner.store.value.get('manifest',{}).get('sources',[])):
                raise StateError('receipt_hosted_historical_owner_conflict')
            if self.source_owner_check is not None:
                owned=self.source_owner_check(deepcopy(source))
                if type(owned) is not bool:raise StateError('receipt_hosted_source_ownership_unavailable')
                if owned:
                    return dict(status='needs_review',reason='historical_source_requires_migration',
                                accounting_readback_complete=False)
            if legacy is not None and legacy.get('phase') in {'held','new'}:
                return dict(status='needs_review',reason='historical_source_requires_migration',
                            accounting_readback_complete=False)
            if legacy is not None and legacy.get('phase') == 'complete':
                if (legacy_source is None or any(legacy_source.get(k) != source[k]
                        for k in ('source_id', 'sha256', 'version', 'mime_type'))):
                    raise StateError('receipt_hosted_historical_source_changed')
                record = dict(source=source, state='analyzed',
                              parsed=ReceiptResult.model_validate(legacy['parsed']).model_dump())
                state['records'][sid] = record
                self.owner.save(state)
                return self.process_bytes(raw, mime, sid, image_url,
                    known_source_classification=known_source_classification)
            # Google reservation BEFORE AI. Death/transport failure leaves busy
            # on Google, so a fresh runner cannot resend or mint another case.
            record = dict(source=source, state='ai_started')
            state['records'][sid] = record
            initial_identity=self.identity_observer(source) if self.identity_observer is not None else None
            if initial_identity is not None:
                from .receipt_source_identity import check,require,lookup
                check(initial_identity);require(initial_identity['source']==source and lookup(self.owner.store.value,source) is None)
                record['source_identity']=deepcopy(initial_identity)
            self.owner.save(state)
            categories = self.pipeline.db.categories()
            parsed = self.pipeline._analyze(raw, mime, categories,
                dict(known_source_classification=known_source_classification))
            self._fresh(source)
            record.update(state='analyzed', parsed=parsed.model_dump())
            self.owner.save(state)
        parsed = ReceiptResult.model_validate(record['parsed'])
        categories = self.pipeline.db.categories()
        valid, issues = validate_receipt_result(parsed, categories)
        if parsed.transaction_kind != 'purchase':
            # Do not mint purchase identity/authority from an unknown/buyback
            # analysis. Its native income/manual handling is a separate unit.
            record.update(state='held', issues=['purchase_required'])
            self.owner.save(state)
            return dict(status='privacy_blocked', classification='transaction_kind_unresolved')
        if self.duplicate_check is not None and self.duplicate_check(source, parsed):
            valid = False
            issues.append('existing_receipt_duplicate')
        if valid:
            return self._post(state, record, parsed, image_url)
        return self._review(state,record,parsed,issues,categories)

    def _review(self,state,record,parsed,issues,categories):
        source=record['source'];sid=source['source_id']
        if self.review is None:
            # Preserve analyzed output on Google; connecting a review transport
            # later must reuse it, never call AI to create a case again.
            raise StateError('receipt_hosted_pat_free_review_connection_required')
        iid = 'receipt:' + sid
        imported = [iid, self.pipeline.clock(), 'receipt', sid, parsed.date, parsed.merchant,
                    parsed.total, parsed.payment_method, '要確認', '', canonical_hash(parsed.model_dump()), '; '.join(issues)]
        entry = record.get('entry')
        if entry is None:
            entry = make_case(source, imported, candidate_rows(iid, imported[10], parsed), categories)
        else:
            # A separately reconciled, undelivered draft keeps its UUID and
            # immutable analysis. Never mint a second case after that failure.
            from .receipt_review_cases import check_case
            check_case(entry)
            if entry['source'] != source or entry['import_row'][10] != imported[10]:
                raise StateError('receipt_hosted_review_binding_changed')
            entry = deepcopy(entry)
        record.update(state='review_started', entry=entry)
        self.owner.save(state)
        self.review.intake(entry, make_row(entry))
        if self.review.lookup_source(sid, source['sha256']) != entry:
            raise StateError('receipt_hosted_review_readback_unknown')
        record['state'] = 'review'
        self.owner.save(state)
        return dict(status='needs_review', accounting_readback_complete=False)

    def _post(self, state, record, parsed, link):
        self._fresh(record['source'])
        legacy = record.get('legacy')
        from .receipt_hosted_writer import NativeReceiptWriter
        if legacy is not None and (not record.get('active_request') or type(self.writer) is not NativeReceiptWriter):
            raise StateError('receipt_hosted_legacy_registration_required')
        if (not validate_receipt_result(parsed, self.pipeline.db.categories())[0]
                or legacy is None and self.duplicate_check is not None and self.duplicate_check(record['source'], parsed)):
            raise StateError('receipt_hosted_prewrite_revalidation_failed')
        if self.writer is None:
            record['state'] = 'validated_unposted'
            self.owner.save(state)
            return dict(status='skipped', reason='financial_write_off', accounting_readback_complete=False)
        if type(self.writer) is NativeReceiptWriter:
            plan = self.writer.prepare(parsed, record['source'], link,
                                       **({'legacy': legacy} if legacy is not None else {}))
            from .drive_receipts import receipt_intake_plan_matches
            if not receipt_intake_plan_matches(self.intake_restriction,record['source'],plan):
                if record.get('active_request'):raise StateError('receipt_intake_scope_plan_changed')
                return self._review(state,record,parsed,['native_validation_required'],self.pipeline.db.categories())
            record.update(native_plan=plan, state='validated_unposted')
            self.owner.save(state)
            if not self.native_apply or state['financial_write_enabled'] is not True:
                return dict(status='skipped', reason='financial_write_off', accounting_readback_complete=False)
            record['state'] = 'writer_started'
            self.owner.save(state)
            rid = record.get('active_request')
            if rid:
                frozen = self.review.read(rid)
                if (frozen['entry'] != record['entry'] or frozen['row'][7:9] != ['検証中', '']
                        or frozen['row'][6] != state['requests'][rid]['snapshot_digest']):
                    raise StateError('receipt_native_snapshot_changed')
                # Persist a non-zero-claiming display BEFORE any financial
                # mutation. A killed runner keeps the existing UI's unknown
                # fallback, never an assertion that nothing was posted.
                marker = dict(request_id=rid, snapshot_digest=frozen['row'][6], state='記帳照合中',
                              issues=[], posting_authority=False, financial_write_count=None,
                              plan_digest=plan['digest'])
                writing = self.review.writing(rid, frozen['row'], marker)
                if (writing[:7] != frozen['row'][:7] or writing[7] != marker['state']
                        or json.loads(writing[8]) != marker
                        or self.review.read(rid) != dict(entry=record['entry'], row=writing)):
                    raise StateError('receipt_hosted_writing_unknown')
                record['writing_row'] = writing
                self.owner.save(state)
            def verify_intent(expected):
                if (self.owner.store.transport.read() != self.owner.store.payload
                        or state['stopped'] or record['state'] != 'writer_started'
                        or record['native_plan'] != expected):
                    raise StateError('receipt_native_durable_intent_changed')
                self._fresh(record['source'])
                rid = record.get('active_request')
                if rid:
                    frozen = self.review.read(rid)
                    if (frozen['entry'] != record['entry'] or frozen['row'] != record['writing_row']
                            or frozen['row'][6] != state['requests'][rid]['snapshot_digest']):
                        raise StateError('receipt_native_snapshot_changed')
            record['native_readback'] = self.writer.apply(plan, verify_intent=verify_intent)
            self._fresh(record['source'])
            record['state'] = 'posted'
            self.owner.save(state)
            return dict(status='imported', accounting_readback_complete=True,
                        source_action_authority=False,
                        financial_write_count=record['native_readback'].get('write_count', len(plan['rows'])),
                        **record['native_readback'])
        record['state'] = 'writer_started'
        self.owner.save(state)
        record['synthetic_readback'] = self.writer.write(parsed, record['source']['source_id'], link)
        self._fresh(record['source'])
        record['state'] = 'synthetic_complete'
        self.owner.save(state)
        return dict(status='skipped', reason='synthetic_complete', accounting_readback_complete=False)

    def register(self, rid):
        """Consume one existing immutable registration; no current UI read/AI."""
        request_id(rid)
        state = self.owner.read()
        if state['requests'].get(rid,{}).get('schema') == 'receipt-native-review-request-v1':
            from .receipt_purpose_owner import register
            return register(self,rid,state,self.review.read(rid))
        if rid in state['requests']:
            raise StateError('receipt_hosted_registration_replay')
        record = next((r for r in state['records'].values()
                       if r.get('entry', {}).get('request_id') == rid), None)
        if record is None or record['state'] != 'review':
            raise StateError('receipt_hosted_registration_missing')
        entry = record['entry']
        frozen = self.review.read(rid)
        row = frozen['row']
        snapshot = json.loads(row[5])
        if (frozen['entry'] != entry or len(row) != 10 or row[0] != rid
                or row[1:5] != [entry['case_id'], entry['source']['source_id'],
                               entry['source']['version'], entry['source']['sha256']]
                or row[7:9] != ['受付済み', ''] or digest(snapshot) != row[6]):
            raise StateError('receipt_hosted_registration_binding')
        self._fresh(entry['source'])
        validation = validate_snapshot(snapshot, entry)
        parsed_before = ReceiptResult.model_validate(record['parsed'])
        if 'payment_method' in snapshot['inputs']:
            parsed_before = parsed_before.model_copy(update={'payment_method': snapshot['inputs']['payment_method']})
        if 'legacy' in record:
            from .receipt_hosted_writer import NativeReceiptWriter
            if type(self.writer) is not NativeReceiptWriter:
                raise StateError('receipt_hosted_legacy_registration_required')
            if self.writer.legacy_requires_review(parsed_before, entry['source'], record['legacy']):
                validation.update(state='保留', issues=['existing_receipt_duplicate'])
        elif self.duplicate_check is not None and self.duplicate_check(entry['source'], parsed_before):
            validation.update(state='保留', issues=['existing_receipt_duplicate'])
        state['requests'][rid] = dict(state='started', source_id=entry['source']['source_id'], snapshot_digest=row[6])
        self.owner.save(state)
        claimed = self.review.claim(rid, row)
        if claimed[:7] != row[:7] or claimed[7:9] != ['検証中', '']:
            raise StateError('receipt_hosted_claim_unknown')
        if self.review.read(rid) != dict(entry=entry, row=claimed):
            raise StateError('receipt_hosted_snapshot_changed')
        posted = None
        if validation['state'] == '検証済み・未記帳':
            corrected = preview(entry, snapshot['operations'], total_confirmed=True)
            original = parsed_before  # Frozen payment input; historical analysis stays unchanged.
            parsed = original.model_copy(update={'items': [ReceiptItem(name=i['name'], quantity=i['quantity'],
                amount=i['amount'], major_category=i['category'][0], minor_category=i['category'][1])
                for i in corrected['items']]})
            if not validate_receipt_result(parsed, self.pipeline.db.categories())[0]:
                validation.update(state='修正が必要', issues=['current_category_or_amount_invalid'])
            else:
                record['active_request'] = rid
                posted = self._post(state, record, parsed, make_row(entry)[2])
        result = dict(request_id=rid, snapshot_digest=row[6], state=validation['state'],
                      issues=validation['issues'], posting_authority=False, financial_write_count=0)
        for key in ('warnings', 'validator_revision', 'receipt_total', 'item_total', 'difference'):
            if key in validation:
                result[key] = validation[key]
        if posted and posted.get('accounting_readback_complete') is True:
            result.update(state='記帳済み', financial_write_count=posted['financial_write_count'],
                          exact_readback=True, plan_digest=posted['plan_digest'])
        record['state'] = 'publishing'
        self.owner.save(state)
        finished = self.review.finish(rid, record.get('writing_row', claimed), result)
        actual = self.review.read(rid)
        if (actual != dict(entry=entry, row=finished) or finished[:7] != row[:7]
                or finished[7] != result['state'] or json.loads(finished[8]) != result):
            raise StateError('receipt_hosted_result_unknown')
        record['state'] = ('posted' if 'native_readback' in record else 'synthetic_complete'
            if 'synthetic_readback' in record else 'held' if result['issues'] else 'validated_unposted')
        state['requests'][rid]['state'] = 'complete'
        state['requests'][rid]['result'] = deepcopy(result)
        self.owner.save(state)
        # Only a definite validation failure with zero writer attempts may be
        # rearmed. Keep the old UUID/snapshot/result immutable in both stores.
        if (result['issues'] and 'native_plan' not in record and 'synthetic_readback' not in record
                and 'existing_receipt_duplicate' not in result['issues']
                and hasattr(self.review, 'rearm')):
            from uuid import uuid4
            replacement = deepcopy(entry)
            replacement['request_id'] = str(uuid4())
            record.update(state='review_started', next_entry=replacement)
            self.owner.save(state)
            self.review.rearm(rid, finished, replacement)
            if self.review.lookup_source(entry['source']['source_id'], entry['source']['sha256']) != replacement:
                raise StateError('receipt_hosted_rearm_unknown')
            record.setdefault('entry_history', []).append(deepcopy(entry))
            record.update(state='review', entry=replacement)
            record.pop('next_entry')
            self.owner.save(state)
        return result

    def process_pending(self, *, stage_sources=True, progress=None):
        if type(stage_sources) is not bool or progress is not None and not callable(progress):
            raise StateError('receipt_hosted_pending_invalid')
        if self.restricted_intake:stage_sources=False
        state = self.owner.read()
        from .receipt_intake_application import stage_followups
        self.last_staged_count = stage_followups(self) if stage_sources else 0
        if self.history_selection is not None and not self.restricted_intake:
            selected=self.stage_history_correction(self.history_selection)
            self.last_staged_count+=int(selected.get('status')=='needs_review')
        state=self.owner.read()
        if stage_sources and 'review_only_plan' in state:
            from .receipt_purpose_owner import stage_review_only_plan
            self.last_staged_count = stage_review_only_plan(self)
        from .receipt_purpose_owner import NativePurposeServices
        from .receipt_shared_sources import SharedSourceBindings
        bound=self.purpose_services._get('sources') if stage_sources and type(self.purpose_services) is NativePurposeServices else None
        if type(bound) is SharedSourceBindings and bound.stage_enabled:
            from .receipt_native_migration import stage_bound
            self.last_staged_count+=stage_bound(self,bound)
        if self.review is None:
            if any(r['state'] == 'review' for r in state['records'].values()):
                raise StateError('receipt_hosted_pat_free_review_connection_required')
            return 0
        pending = self.review.pending()
        if type(pending) is not list or len(set(pending)) != len(pending):
            raise StateError('receipt_hosted_pending_invalid')
        if self.restricted_intake:
            from .drive_receipts import receipt_intake_source_matches
            from .receipt_review_cases import SCHEMA as general_schema
            for rid in pending:
                entry=self.review.read(rid)['entry']
                if entry.get('schema')!=general_schema or not receipt_intake_source_matches(self.intake_restriction,entry.get('source',{})):
                    raise StateError('receipt_intake_scope_pending')
        window=getattr(self,'work_window',None)
        processed=0
        for rid in pending if window is not None else pending[:1]:
            if window is not None and not window.can_start('write'):break
            result = self.register(rid)
            processed+=1
            written = result.get('financial_write_count', 0)
            if written:
                if (type(written) is not int or written < 0 or result.get('state') != '記帳済み'
                        or result.get('exact_readback') is not True):
                    raise StateError('receipt_hosted_pending_readback_required')
                if progress is not None:
                    progress('receipt_review', dict(status='imported', financial_write_count=written))
        return processed

    def process_multipage(self, settings, plans, env, *, work_kind='all'):
        """Keep the existing page/Unit engine and its purpose/privacy gates.

        Native PDF authority is not converted into whole-source permission.
        An unavailable native connection holds these PDFs only. During this
        composition financial apply also requires the current Root setting;
        original archival remains a separate, disabled capability here.
        """
        if (type(work_kind)is not str or work_kind not in {'all','saved','remaining'}
                or work_kind!='all' and getattr(self,'work_window',None) is None):
            raise StateError('pdf_intake_work_kind_invalid')
        if self.restricted_intake and plans:
            raise StateError('receipt_intake_scope_multipage')
        from .pdf_intake_production import Context, process
        from .pdf_intake_registry import DriveReadDeferred
        state = self.owner.read()
        safe, held = [], 0
        for source in plans:
            conflicts = [r['source'] for r in state['records'].values()]
            from .receipt_inbox_confirmation import metadata_history
            conflicts += [r.get('source', {}) for key,r in self.owner.store.value.get('confirmation_items',{}).items()
                          if not metadata_history(key,r,source,self.inbox_confirmation)]
            if any(s.get('source_id') == source['source_id'] or s.get('sha256') == source['sha256']
                   for s in conflicts):
                held += 1
            else:
                safe.append(source)
        counts = dict(needs_review=held if work_kind!='saved' else 0)
        if safe:
            try:
                context = Context(env, settings, self.pipeline.db, writable=True, remote_proof=False)
                if work_kind=='saved':
                    from .pdf_intake_production import _fair_work
                    ready={s['source_id'] for s,_ in _fair_work(safe,context.store.load(),self.owner.store.value,
                        categories=self.pipeline.db.categories(),work_kind='saved')}
                    safe=[s for s in safe if s['source_id'] in ready]
                    if not safe:return counts  # No identity reads/writes for non-actionable hints.
            except DriveReadDeferred:
                counts.update(deferred=len(safe),pdf_drive_read_deferred=1)
                return counts
            except Exception:
                counts['needs_review'] += len(safe)
                return counts
            if self.identity_observer is not None:
                from . import receipt_source_identity as identity
                for planned in safe:
                    original=identity.pdf_original(self.owner.store.value,planned)
                    store=self.owner.store
                    if getattr(context,'work_window',None) is not None and identity.lookup(store.value,original) is not None:
                        continue  # The actual AI/post/stage still rechecks the full source.
                    self._fresh(original)
                    if identity.lookup(store.value,original)is None:
                        baseline=self.identity_observer(original)
                        self.writer.authority.check();self._fresh(original)
                        store.save(identity.add_baseline(store.value,baseline))
                    self._fresh(original)
            selection={} if work_kind=='all' else dict(work_kind=work_kind)
            native = process(context, settings, safe, apply=True,
                             financial_write=self.native_apply and state['financial_write_enabled'],unified_runtime=self,**selection)
            for key, value in native.items(): counts[key] = counts.get(key, 0) + value
        return counts

    def flush_pdf_projections(self):
        counts=dict(unified_cases=0,unified_deferred=0,legacy_projection_held=0)
        for projection in getattr(self,'pending_pdf_projections',[]):
            if not self.work_window.can_start('projection'):
                counts['unified_deferred']+=len(projection.targets);continue
            counts['unified_cases']+=projection.flush()
            counts['unified_deferred']+=projection.deferred
            counts['legacy_projection_held']+=projection.legacy_held
            counts['pdf_budget_deferred']=counts.get('pdf_budget_deferred',0)+projection.budget_deferred
        self.pending_pdf_projections=[]
        return counts


def production_authority(settings,env):
    """Same fixed workflow, durable parent receipt attempt and current main."""
    from .drive_run_state import StateBinding,DriveStateTransport
    from .google_clients import read_only_drive_service
    from .production_ledger import ProductionLedger
    from .receipt_hosted_writer import ProductionReceiptAuthority,ReviewOnlyReceiptAuthority
    binding=StateBinding('production_run',settings.spreadsheet_id,
        env['KAKEIBO_STATE_FOLDER_ID'],env['KAKEIBO_RUN_LEDGER_FILE_ID'])
    ledger=ProductionLedger(DriveStateTransport(read_only_drive_service(),binding),binding)
    authority=ReviewOnlyReceiptAuthority if 'RECEIPT_REVIEW_ONLY_PARENT_SHA256' in env else ProductionReceiptAuthority
    from .receipt_stopped_capacity_parent import configuration as stopped_capacity_parent,StoppedCapacityReceiptAuthority
    if stopped_capacity_parent(env)is not None:
        if authority is not ReviewOnlyReceiptAuthority:raise StateError('receipt_stopped_capacity_parent_changed')
        authority=StoppedCapacityReceiptAuthority
    return authority(env,ledger)


def pdf_source_unowned(settings,env,source):
    from .pdf_intake_production import open_ownership_registry
    try:
        pages=open_ownership_registry(env,settings).load()['pages'].values()
        return not any(r['page']['source']['source_file_id']==source['source_id']
            or r['page']['source']['source_content_hash']==source['sha256'] for r in pages)
    except Exception:
        return False  # Missing/corrupt native ownership is never absence proof.


def ensure_review_namespace(settings,env):
    """Cloud-only initialization from an explicit private owner configuration.

    The existing owner-token JSON may contain the separately approved fixed
    review_only_plan. It is configuration, never OAuth or financial authority.
    No new Secret/file is required; the original grant fields stay unchanged.
    The existing owner Script reserves its STOP before the state installation.
    """
    from .receipt_execution_diagnostics import mark
    mark('context')
    info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
    plan=info.get('review_only_plan') if isinstance(info,dict) else None
    if plan is None:return False  # open_pipeline must still verify existing state.
    from .receipt_purpose_owner import check_review_only_plan,open_services,review_source_folder
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import open_review
    from .drive_receipts import normalize_folder_id
    check_review_only_plan(plan)
    mark('parent');authority=production_authority(settings,env);authority.check()
    current,store,_,verify=open_context(env,apply=True)
    if (current.spreadsheet_id!=settings.spreadsheet_id or
            normalize_folder_id(current.receipt_drive_folder_id)!=normalize_folder_id(settings.receipt_drive_folder_id)):
        raise StateError('receipt_review_binding_required')
    if KEY in store.value:
        state=ReceiptOwner(store).read()
        if state.get('review_only_plan')!=plan:
            raise StateError('receipt_hosted_review_plan_changed')
        return False  # Never replace/reset an existing namespace or its history.
    if any(r.get('phase') in {'requested','failed'} for r in store.value.get('records',{}).values()):
        raise StateError('receipt_hosted_historical_unknown')
    mark('owner')
    review=open_review(env,store.value['manifest'],settings.spreadsheet_id,
        review_source_folder(settings,store,env))
    mark('catalog')
    from .receipt_review_layout import supported_status
    if not supported_status(review.status()) or review.pending():
        raise StateError('receipt_hosted_review_not_ready')
    services=open_services(settings,store,verify,env)
    for entry in plan['entries']:
        mark('native')
        services.observe(entry)
        mark('pdf_owner')
        if pdf_source_unowned(settings,env,entry['source']) is not True:
            raise StateError('receipt_hosted_native_owner_conflict_or_unknown')
    authority.check()
    value=deepcopy(store.value)
    value[KEY]=dict(schema=KEY,enabled=True,financial_write_enabled=False,records={},requests={},
        stopped=False,review_only_plan=deepcopy(plan))
    from uuid import uuid4
    from .receipt_reimport_production import encoded
    rid=str(uuid4());file_id=store.transport.binding.file_id
    # The existing Script STOP reserves the first state write. A missing
    # namespace can never erase this intent or make a lost write retryable.
    reserved=review.begin_bootstrap(rid,plan['digest'])
    if reserved!=dict(request_id=rid,plan_digest=plan['digest'],financial_write_count=0):
        raise StateError('receipt_review_bootstrap_reservation_unknown')
    authority.check()
    mark('state_install')
    store.save(value)  # Existing write-once/readback store; no reset/retry.
    mark('readback')
    authority.check();ReceiptOwner(store).read()
    verified=review.finish_bootstrap(rid,plan['digest'],file_id,sha256(encoded(value)).hexdigest())
    if verified!=dict(state_install_verified=True,financial_write_count=0):
        raise StateError('receipt_review_bootstrap_readback_unknown')
    if not supported_status(review.status()):
        raise StateError('receipt_hosted_review_not_ready')
    return True


def open_pipeline(settings, pipeline, sources, env, *, native_apply=False):
    """Existing hosted entry; production callers retain prepare-only by default.

    The explicit composition option is exercised with isolated native ledgers.
    It is not read from an environment flag or inferred from a historical
    archive. Live activation still needs the separately approved entry wiring,
    Root setting, execution boundary and pending production parent authority.
    """
    if type(native_apply) is not bool:
        raise StateError('receipt_hosted_live_write_disabled')
    from .production_flow import verify_execution_boundary
    verify_execution_boundary(env, env.get('GITHUB_SHA', ''))
    if env.get('RUNNER_ENVIRONMENT') != 'github-hosted' or env.get('RUNNER_OS') != 'Linux':
        raise StateError('receipt_hosted_runner_required')
    from .receipt_confirmation_production import open_context
    _, store, _, verify = open_context(env, apply=True)
    from .receipt_hosted_review import open_review
    from .receipt_purpose_owner import review_source_folder
    review = open_review(env, store.value['manifest'], settings.spreadsheet_id,
                         review_source_folder(settings,store,env))
    from .receipt_hosted_writer import NativeReceiptWriter
    writer=NativeReceiptWriter(pipeline.db,production_authority(settings,env),clock=pipeline.clock)
    by_id = {s['source_id']: s for s in sources}
    owner_identity_pins={}
    def fresh(source):
        observed=verify(source,review_source_folder(settings,store,env,source))
        from .receipt_source_identity import lookup,verify_reader,FIELDS,require
        baseline=lookup(store.value,source)
        if baseline is not None:
            owners=[]
            for _ in range(2):
                response=review.session.get('https://www.googleapis.com/drive/v3/files/'+source['source_id'],params=dict(fields=FIELDS),timeout=30,allow_redirects=False)
                require(response.status_code==200);owners.append(response.json())
            key=digest(source);proof=verify_reader(baseline,owners,'owner',pin=owner_identity_pins.get(key))
            require(type(observed) is dict and observed.get('version')==proof['metadata']['version'])
            owner_identity_pins[key]=proof
        return True
    from .receipt_purchase_link import check as check_purchase
    def duplicate(source, parsed):
        try:
            check_purchase(pipeline.db, source, parsed)
            return False
        except StateError:
            return True
    from .receipt_purpose_owner import open_services
    if native_apply and store.value.get(KEY,{}).get('financial_write_enabled') is True:
        purposes=open_services(settings,store,verify,env,financial_db=pipeline.db)
    else:
        purposes=open_services(settings,store,verify,env)
    from .receipt_hosted_writer import existing_source_owner
    from .receipt_intake_application import configuration as intake_application_configuration
    from .daily_history_correction import open_selection
    def capture_identity(source):
        from .receipt_source_identity import FIELDS,initial_observation,admitted_owner,require
        from .google_clients import read_only_drive_service
        status=review.status();require(status.get('source_identity')=='receipt-source-identity-v1')
        reader=read_only_drive_service();owners=[];accounts=[];sid=source['source_id']
        for _ in range(2):
            response=review.session.get('https://www.googleapis.com/drive/v3/files/'+sid,params=dict(fields=FIELDS),timeout=30,allow_redirects=False)
            require(response.status_code==200);owners.append(response.json())
            accounts.append(reader.files().get(fileId=sid,fields=FIELDS).execute(num_retries=0))
        admitted_owner(store.value,owners[0],review_source_folder(settings,store,env,source))
        if owners[0]['owners']!=[dict(emailAddress=store.value['manifest']['owner_email'])]:
            require(status.get('source_owner_policy')=='existing-native-owners-v1')
        return initial_observation(source,owners,accounts)
    from .receipt_inbox_confirmation import configuration as inbox_confirmation_configuration
    return HostedReceiptPipeline(store, pipeline, sources=by_id, verify_source=fresh,
                                 duplicate_check=duplicate, review=review, writer=writer,
                                 native_apply=native_apply, pdf_owner_check=lambda source:pdf_source_unowned(settings,env,source),
                                 legacy_migration='review_only_plan' in store.value.get(KEY,{}),purpose_services=purposes,
                                 source_owner_check=lambda source:existing_source_owner(pipeline.db,source),
                                 intake_application=intake_application_configuration(env),
                                 history_selection=open_selection(pipeline.db,purposes,env),identity_observer=capture_identity,
                                 intake_restriction=env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),
                                 inbox_confirmation=inbox_confirmation_configuration(env))
