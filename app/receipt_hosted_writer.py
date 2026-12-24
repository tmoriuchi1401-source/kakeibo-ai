"""Native receipt writer adapter using existing production and ledger contracts.

Normal composition also requires the current Root financial setting. No
environment flag or synthetic result supplies financial permission. The apply
method requires the existing private production attempt and source intent.
"""
from copy import deepcopy

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_pipeline import ReceiptPipeline
from .receipt_validation import validate_receipt_result
from .receipt_plan.planning import PlanningDB, check_duplicates
from .receipt_plan.posting import ScopedMaterializerDB, outcome, read_ledger


class LedgerReader:
    def __init__(self, db): self.db = db

    def sheet_rows(self, region, *, render='UNFORMATTED_VALUE'):
        return self.db._execute_sheet_read(lambda: self.db.svc.spreadsheets().values().get(
            spreadsheetId=self.db.sid, range=region, valueRenderOption=render,
            dateTimeRenderOption='SERIAL_NUMBER')).get('values', [])


class ReadOnlyFinancialDB:
    """Existing E2E read facade, also used by native validation composition."""
    def __init__(self, db): self.db, self.sid, self.svc = db, db.sid, db.svc
    def categories(self): return self.db.categories()
    def sheet_titles(self): return self.db.sheet_titles()
    def get(self, region): return self.db.get(region)
    def get_raw(self, region): return self.db.get_raw(region)
    def _execute_sheet_read(self, request): return self.db._execute_sheet_read(request)
    def denied(self, *args, **kwargs): raise StateError('receipt_e2e_financial_write_forbidden')
    append = append_raw = update_row_raw = update_expense_fields = clear = ensure_sheet = update = denied


def existing_source_owner(db, source):
    """Read native IDs BEFORE AI; an import analysis hash is not a bytes hash."""
    from .sheets import HEADERS
    sid=source['source_id']
    for title,identity in (('取込データ','receipt:'+sid),('レシート','R-'+sid)):
        rows=db.get_raw("'"+title+"'!A1:D")
        if not rows or rows[0][:4]!=HEADERS[title][:4]:
            raise StateError('receipt_hosted_source_ownership_unavailable')
        if any(r and (r[0]==identity or title=='取込データ' and len(r)>3 and r[3]==sid) for r in rows[1:]):
            return True
    return False


class ProductionReceiptAuthority:
    """Existing main/SHA boundary + private parent's current pending attempt.

Run numbers are deliberately absent. A public Actions run cannot authenticate
this operation. Drive ACL/bindings are verified by the existing context opener.
"""
    def __init__(self, env, ledger):
        self.env, self.ledger = dict(env), ledger
        self.attempt = ledger.value['sources']['receipts']['attempt']

    def check(self):
        self._execution_boundary()
        from .production_ledger import validate_ledger
        value = validate_ledger(self.ledger.transport.read(), self.ledger.binding)
        current = value['sources']['receipts']
        if (not self.attempt or self.env.get('RECEIPT_PARENT_ATTEMPT') != self.attempt
                or current['phase'] != 'pending' or current['attempt'] != self.attempt
                or current['error'] or self.ledger.transport.read() != self.ledger.payload):
            raise StateError('receipt_native_parent_attempt_required')

    def _execution_boundary(self):
        from .production_flow import verify_execution_boundary
        verify_execution_boundary(self.env, self.env.get('GITHUB_SHA', ''))
        if self.env.get('RUNNER_ENVIRONMENT') != 'github-hosted' or self.env.get('RUNNER_OS') != 'Linux':
            raise StateError('receipt_hosted_runner_required')
        if (self.env.get('WORKFLOW_REF') != 'tmoriuchi1401-source/kakeibo-ai/.github/workflows/kakeibo-production.yml@refs/heads/main'
                or self.env.get('WORKFLOW_SHA') != self.env.get('GITHUB_SHA')
                or self.env.get('KAKEIBO_LEGACY_DISABLED') != 'true' or self.env.get('RUNNER_DEBUG') == '1'):
            raise StateError('receipt_native_workflow_required')


class ReviewOnlyReceiptAuthority(ProductionReceiptAuthority):
    """Same hosted owner/lock, but zero financial/parent write authority.

    The exact READY parent is an upstream dependency, never a claimable pending
    attempt. Metadata intents stay in the existing receipt store/ScriptLock.
    """
    def check(self):
        from hashlib import sha256
        from .production_ledger import validate_ledger
        from .receipt_purpose_owner import review_only_configuration
        self._execution_boundary()
        metadata=review_only_configuration(self.env)
        if metadata is None:
            # An explicit whole-UI capacity plan is a separate metadata target.
            # It must not reinstall the retired two-source legacy plan. The
            # native/Script preflights still require financial-OFF, a pinned
            # backup, exact owner/bindings and quiescence; this authority cannot
            # apply any financial plan or claim the READY parent.
            from .receipt_review_column_cutover import selected_capacity_configuration,execution_request as column_execution
            capacity=selected_capacity_configuration(self.env)
            # A typed financial target may be observed without resurrecting
            # the retired legacy plan. This remains PREVIEW/GET only; the
            # native writer still rejects this exact read-only authority.
            from .receipt_source_operation import selected_configuration,execution_request as source_execution
            source=selected_configuration(self.env)
            if capacity is not None:column_execution(self.env,capacity)
            elif source is not None and source['mode']=='restore':source_execution(self.env)
            else:
                from .receipt_pdf_posting import configuration,execution_request
                from .receipt_normal_plan_only import configuration as normal_plan,execution_request as normal_execution
                normal=normal_plan(self.env)
                if normal is not None:normal_execution(self.env,normal)
                else:
                    preview=configuration(self.env)
                    if preview is None:raise StateError('receipt_review_metadata_authority_required')
                    execution_request(self.env,preview,apply=False)
        if self.env.get('RECEIPT_PARENT_ATTEMPT'):
            raise StateError('receipt_review_metadata_authority_required')
        expected=self.env.get('RECEIPT_REVIEW_ONLY_PARENT_SHA256','')
        if expected!=sha256(self.ledger.payload).hexdigest():
            raise StateError('receipt_review_parent_snapshot_changed')
        value=validate_ledger(self.ledger.transport.read(),self.ledger.binding)
        if (any(r['phase']!='ready' or r['attempt'] or r['error'] for r in value['sources'].values())
                or self.ledger.transport.read()!=self.ledger.payload):
            raise StateError('receipt_review_parent_not_ready')


def native_pdf_purchase(parsed, source, receipt_uri, categories):
    """Existing native validation only for a PDF link that adds no expense."""
    import re,math
    from .receipt_plan.models import ReceiptResult
    from .receipt_plan.validation import validate_receipt_result as validate_native
    if (type(parsed) is not ReceiptResult or parsed.transaction_kind!='purchase' or not parsed.merchant.strip()
            or not validate_native(parsed,categories)[0]
            or any(i.quantity is not None and not math.isfinite(i.quantity) for i in parsed.items)
            or not re.fullmatch(r'pdf-receipt-[a-f0-9]{64}',source.get('source_id',''))
            or source.get('mime_type')!='application/pdf' or source.get('classification')!='normal'
            or source.get('transaction_kind')!='purchase' or type(receipt_uri)is not str
            or not re.fullmatch(r'https://drive\.google\.com/file/d/[A-Za-z0-9_-]{10,150}/view#page=[1-9][0-9]*',receipt_uri)):
        raise StateError('receipt_native_validation_failed')


def mark_native_pdf_purchase(plan):
    plan['native_pdf_purchase']=True;plan.pop('digest');plan['digest']=digest(plan);return plan


class NativeReceiptWriter:
    def __init__(self, db, authority, *, clock, readers=None):
        self.db, self.authority, self.clock = db, authority, clock
        self.readers = readers or LedgerReader(db)

    def prepare_manual(self, entry, snapshot):
        """Prepare only; the existing parent and durable intent gate apply."""
        self.authority.check()
        from .receipt_legacy_posting import prepare_manual
        return prepare_manual(self.db, self.readers, entry, snapshot, stamp=self.clock())

    def prepare(self, parsed, source, link, *, legacy=None,receipt_uri=None,pdf_purchase_only=False):
        self.authority.check()
        categories = self.db.categories()
        if type(pdf_purchase_only)is not bool:raise StateError('receipt_native_validation_failed')
        if pdf_purchase_only:
            if legacy is not None:raise StateError('receipt_native_validation_failed')
            native_pdf_purchase(parsed,source,receipt_uri,categories)
        elif parsed.transaction_kind != 'purchase' or not validate_receipt_result(parsed, categories)[0]:
            raise StateError('receipt_native_validation_failed')
        if legacy is not None:
            from .receipt_legacy_posting import prepare
            return prepare(self.db, self.readers, parsed, source, legacy, stamp=self.clock())
        from . import receipt_purchase_link as purchase_link
        payment = purchase_link.check(self.db, source, parsed)
        if payment is not None:
            planned=purchase_link.prepare(self.db, self.readers, parsed, source, payment, stamp=self.clock(),receipt_uri=receipt_uri)
            return mark_native_pdf_purchase(planned) if pdf_purchase_only else planned
        if pdf_purchase_only:raise StateError('receipt_purchase_link_owner_required')
        before = read_ledger(self.readers)
        stamp = self.clock()
        planning = PlanningDB(categories)
        ReceiptPipeline(planning, None, clock=lambda: stamp)._materialize_result(parsed, source['source_id'], link, [])
        plan = dict(rows=planning.plan, categories=categories, stamp=stamp, source=deepcopy(source),
                    parsed=parsed.model_dump(), link=link, before_ledger_digest=digest(before))
        plan['digest'] = digest(plan)
        return plan

    def reconcile(self, plan):
        self._binding(plan)
        if plan.get('mode') in {'receipt-legacy-confirmation-v1', 'receipt-existing-purchase-link-v1'}:
            from .receipt_legacy_posting import outcome as legacy_outcome
            return legacy_outcome(self.readers, plan)
        return outcome(self.readers, plan, plan)

    def legacy_requires_review(self, parsed, source, legacy):
        from .receipt_legacy_posting import requires_review
        return requires_review(self.db, self.readers, parsed, source, legacy)

    @staticmethod
    def _binding(plan):
        if plan.get('digest') != digest({k: v for k, v in plan.items() if k != 'digest'}):
            raise StateError('receipt_native_plan_changed')

    def apply(self, plan, *, verify_intent):
        """No retries, gap filling or permission derived from a flag.

        The caller must have persisted this exact plan before reaching here.
        Ordinary plans remain append-only. Explicit migrated legacy plans use
        the existing confirmation updater through their scoped adapter.
        On any write error, stop the materializer and reconcile the entire
        ledger, including old values/formulas, instead of sending another row.
        """
        if isinstance(self.authority,ReviewOnlyReceiptAuthority):
            raise StateError('receipt_review_financial_write_forbidden')
        self._binding(plan)
        self.authority.check()
        verify_intent(plan)
        if plan.get('mode') in {'receipt-legacy-confirmation-v1', 'receipt-existing-purchase-link-v1'}:
            return self._apply_legacy(plan, verify_intent)
        if self.reconcile(plan)[0] != 'not_written':
            raise StateError('receipt_native_reconciliation_required')
        from .models import ReceiptResult
        parsed = ReceiptResult.model_validate(plan['parsed'])
        if (self.db.categories() != [tuple(c) for c in plan['categories']]
                or not validate_receipt_result(parsed, self.db.categories())[0]):
            raise StateError('receipt_native_categories_changed')
        check_duplicates(self.db, plan['source']['source_id'], parsed)
        scoped = ScopedMaterializerDB(self.db, self.readers, plan, plan)
        # Recheck native permissions, durable intent and source immediately
        # before EVERY append, retaining the existing exact-prefix fence.
        original_append = scoped.append
        guard_failed = False
        def guard():
            nonlocal guard_failed
            try:
                self.authority.check()
                verify_intent(plan)
            except Exception:
                guard_failed = True
                raise
        def append(title, rows):
            guard()
            original_append(title, rows)
        scoped.append = append
        try:
            ReceiptPipeline(scoped, None, clock=lambda: plan['stamp'])._materialize_result(
                parsed, plan['source']['source_id'], plan['link'], [])
        except Exception:
            if guard_failed or self.reconcile(plan)[0] != 'written':
                raise StateError('receipt_native_write_unknown') from None
        # A lost final response may reconcile, but cannot skip the final
        # authority/source/snapshot check or turn a revoked grant into success.
        try:
            guard()
        except Exception:
            raise StateError('receipt_native_write_unknown') from None
        state, fingerprint = self.reconcile(plan)
        if state != 'written':
            raise StateError('receipt_native_exact_readback_required')
        return dict(ledger_digest=fingerprint, plan_digest=plan['digest'], exact_readback=True)

    def _apply_legacy(self, plan, verify_intent):
        from . import receipt_legacy_posting as legacy
        from .models import ReceiptResult
        if self.reconcile(plan)[0] != 'not_written':
            raise StateError('receipt_native_reconciliation_required')
        categories = list(map(tuple, self.db.categories()))
        native_link='native_pdf_purchase' in plan
        if native_link:
            from .receipt_plan.models import ReceiptResult as NativeResult
            from .receipt_purchase_link import MODE
            if plan['native_pdf_purchase'] is not True or plan.get('mode')!=MODE:
                raise StateError('receipt_native_validation_failed')
            parsed=NativeResult.model_validate(plan['parsed'])
            native_pdf_purchase(parsed,plan['source'],plan.get('receipt_uri'),categories)
        else:parsed=ReceiptResult.model_validate(plan['parsed'])
        if (categories != [tuple(c) for c in plan['categories']]
                or not native_link and not validate_receipt_result(parsed, categories)[0]):
            raise StateError('receipt_native_categories_changed')
        from . import receipt_purchase_link as purchase_link
        linked = plan.get('mode') == purchase_link.MODE
        if linked:
            payment = purchase_link.check(self.db, plan['source'], parsed)
            if payment is None:
                raise StateError('receipt_purchase_link_owner_required')
            fresh = purchase_link.prepare(self.db, self.readers, parsed, plan['source'], payment, stamp=plan['stamp'],receipt_uri=plan.get('receipt_uri'))
            if native_link:fresh=mark_native_pdf_purchase(fresh)
        elif 'manual_entry' in plan or 'manual_snapshot' in plan:
            if not {'manual_entry', 'manual_snapshot'} <= plan.keys():
                raise StateError('receipt_legacy_plan_changed')
            fresh = legacy.prepare_manual(self.db, self.readers, plan['manual_entry'], plan['manual_snapshot'], stamp=plan['stamp'])
        else:
            fresh = legacy.prepare(self.db, self.readers, parsed, plan['source'], plan['legacy'], stamp=plan['stamp'])
        if digest(fresh) != digest(plan):
            raise StateError('receipt_legacy_plan_changed')
        guard_failed = False
        guard_cause = None
        def guard():
            nonlocal guard_failed, guard_cause
            try:
                self.authority.check()
                verify_intent(plan)
                if linked:
                    if purchase_link.existing_purchase(self.db, parsed,
                            receipt_import_id='receipt:' + plan['source']['source_id']) != plan['payment']:
                        raise StateError('receipt_purchase_link_owner_changed')
                else:
                    legacy.verify_review(self.db, self.readers, plan['legacy'])
            except Exception as error:
                guard_failed = True
                guard_cause = error
                raise
        try:
            legacy.apply(self.db, self.readers, plan, before_change=guard)
        except Exception:
            if guard_failed:
                raise StateError('receipt_legacy_guard_failed') from guard_cause
            if self.reconcile(plan)[0] != 'written':
                raise StateError('receipt_native_write_unknown') from None
        try:
            guard()
        except Exception as error:
            raise StateError('receipt_legacy_guard_failed') from error
        state, fingerprint = self.reconcile(plan)
        if state != 'written':
            raise StateError('receipt_native_exact_readback_required')
        result = dict(ledger_digest=fingerprint, plan_digest=plan['digest'], exact_readback=True,
                      write_count=len(plan['steps']))
        if linked:
            result.update(linked_expense_id=plan['payment']['expense_row'][0], additional_expense_rows=0,
                          spending_delta=0)
        return result
