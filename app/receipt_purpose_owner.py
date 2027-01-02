"""Native-purpose review using the SAME receipt owner and ScriptLock ledger.

Native validation and separately configured purpose completion use the existing
owner, validators and native writers. Default behavior is validation only;
normal financial completion requires both explicit native composition and the
existing financial authority. No source action, AI or new authority issuer is
provided by this adapter.
Draft intake/registration claims use the existing Google receipt-owner requests;
native financial/source ownership stays in each existing native subsystem.
"""
from copy import deepcopy
import json
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from . import receipt_review_purposes as p
from .receipt_timing import timed

SCHEMA = 'receipt-native-review-request-v1'
FIELDS = {'schema','state','phase','kind','purpose','case_id','native_ref','entry_digest','snapshot_digest'}


def check_review_only_plan(plan):
    """Explicit owner-approved metadata plan in the EXISTING Google store.

    Installing this plan is a separate production-state approval, never a flag
    minted from editing the visible Sheet. It grants no financial operation.
    Initial rollout is bounded to the two verified legacy manual cases.
    """
    try:
        if (set(plan)!={'schema','entries','digest'} or plan['schema']!='receipt-hosted-review-only-plan-v1'
                or type(plan['entries']) is not list or not 1<=len(plan['entries'])<=2
                or plan['digest']!=digest(plan['entries'])):raise ValueError()
        seen=[set(),set(),set(),set()]
        for entry in plan['entries']:
            p.check_case(entry)
            if entry['kind']!='legacy_manual' or entry['hold_reason']:raise ValueError()
            for used,key in zip(seen,(entry['case_id'],entry['source']['sha256'],entry['request_id'],entry['source']['source_id'])):
                if key in used:raise ValueError()
                used.add(key)
    except (ValueError,KeyError,TypeError,AttributeError,StateError):
        raise StateError('review_only_plan_invalid') from None
    return plan


def review_only_configuration(env):
    """Only the explicitly installed typed plan selects metadata execution."""
    raw=env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON')
    if not raw:return None
    try:info=json.loads(raw)
    except (TypeError,ValueError):raise StateError('review_only_plan_invalid') from None
    if type(info) is not dict:raise StateError('review_only_plan_invalid')
    if 'review_only_plan' not in info:return None
    return check_review_only_plan(info['review_only_plan'])


def review_source_folder(settings, store, env, source=None):
    """Resolve the approved legacy scope without changing ordinary inbox settings.

    The validated native manifest fixes the historical folder. The typed private
    plan bounds the sources; a caller-supplied folder never grants access. With
    no legacy plan, the ordinary intake binding remains the current inbox.
    """
    from .drive_receipts import normalize_folder_id
    inbox=normalize_folder_id(settings.receipt_drive_folder_id)
    configured=review_only_configuration(env)
    from .receipt_normal_scope import folder as normal_folder
    normal=normal_folder(settings,store,source)
    if normal is not None:
        if configured is not None:
            raise StateError('receipt_hosted_review_plan_changed')
        return normal
    installed=store.value.get('receipt_hosted_v1',{}).get('review_only_plan')
    if installed is not None:check_review_only_plan(installed)
    if configured is not None and installed is not None and configured!=installed:
        raise StateError('receipt_hosted_review_plan_changed')
    plan=installed if installed is not None else configured
    if plan is None:return inbox
    from .receipt_reimport_production import digest as manifest_digest
    folder=store.value['manifest'].get('folder_id')
    if (type(folder) is not str or not re.fullmatch('[A-Za-z0-9_-]{10,150}',folder)
            or manifest_digest(store.value['manifest'])!=store.expected_digest
            or store.value['manifest'].get('spreadsheet_id')!=settings.spreadsheet_id):
        raise StateError('receipt_review_historical_folder_unbound')
    if source is not None and not any(source==entry['source'] for entry in plan['entries']):
        raise StateError('receipt_review_historical_source_unbound')
    return folder


def stage_review_only_plan(runtime):
    """One source owner/ScriptLock path; a started intake is never retried."""
    state=runtime.owner.read();plan=check_review_only_plan(state['review_only_plan'])
    if runtime.legacy_migration is not True or runtime.native_apply or state['financial_write_enabled']:
        raise StateError('review_only_plan_requires_metadata_mode')
    staged=0
    for entry in plan['entries']:
        state=runtime.owner.read()
        previous=[r for r in state['requests'].values() if r.get('case_id')==entry['case_id']]
        if previous:
            if not any(r.get('schema')==SCHEMA and r.get('entry_digest')==digest(entry) for r in previous):
                raise StateError('review_only_plan_existing_case_changed')
            continue  # Same immutable case/history; never remint its old UUID.
        stage(runtime,entry);staged+=1
    return staged


def check_request(value, rid=None):
    if type(value) is dict and 'automatic' in value:
        from .receipt_normal_candidate import check_intent
        check_intent(value['automatic'],value,rid)
        return
    application=value.get('application') if type(value) is dict else None
    if application is not None:
        from .receipt_intake_application import check_intent as check_application
        check_application(application,value,rid)
        value={k:v for k,v in value.items() if k!='application'}
    posting = value.get('posting') if type(value) is dict else None
    if posting is not None:
        if value.get('state') != 'complete':raise StateError('review_purpose_owner_request_invalid')
        if posting.get('schema')=='receipt-correction-posting-intent-v1':
            from .receipt_correction_posting import check_intent
        elif posting.get('schema')=='receipt-medical-posting-intent-v1':
            from .receipt_medical_posting import check_intent
        elif posting.get('schema')=='receipt-normal-pdf-posting-intent-v1':
            from .receipt_normal_pdf_posting import check_intent
        elif posting.get('schema')=='receipt-pdf-posting-intent-v1':
            from .receipt_pdf_posting import check_intent
        else:
            from .receipt_manual_posting import check_intent
        check_intent(posting, value, rid)
        value = {k: v for k, v in value.items() if k != 'posting'}
    try:
        if (set(value) not in (FIELDS,FIELDS|{'result'}) or value['schema'] != SCHEMA
                or value['kind'] not in p.KINDS or value['state'] not in {'started','draft','complete'}
                or value['phase'] not in {'intake','registration'}
                or value['purpose'] != p.KINDS[value['kind']][1]
                or value['native_ref']['namespace'] != p.KINDS[value['kind']][2]
                or set(value['native_ref']) != {'namespace','key','snapshot_digest'}
                or type(value['native_ref']['key']) is not str or not value['native_ref']['key']
                or value['case_id'] != 'native:'+digest([value['native_ref']['namespace'],value['native_ref']['key'],value['purpose']])[:40]
                or any(not re.fullmatch('[a-f0-9]{64}',v) for v in (
                    value['native_ref']['snapshot_digest'],value['entry_digest'],value['snapshot_digest']))
                or value['state']=='draft' and value['phase']!='intake'
                or value['state']=='complete' and value['phase']!='registration'
                or ('result' in value) != (value['state']=='complete')
                or 'result' in value and (value['result']['posting_authority'] is not False
                    or type(value['result']['financial_write_count']) is not int or value['result']['financial_write_count'] != 0
                    or value['result']['purpose'] != value['purpose'] or value['result']['snapshot_digest'] != value['snapshot_digest']
                    or rid is not None and value['result']['request_id'] != rid)):
            raise ValueError()
    except (KeyError,TypeError,ValueError):
        raise StateError('review_purpose_owner_request_invalid') from None


class NativePurposeServices:
    def __init__(self, *, medical=None, corrections=None, money=None, pdf=None, legacy=None, legacy_reader=None, intake=None,sources=None, factories=None):
        self.medical,self.corrections,self.money,self.pdf,self.legacy_reader=medical,corrections,money,pdf,legacy_reader
        self.legacy=legacy
        self.intake=intake
        self.sources=sources
        self._factories,self._loaded=factories or {},set()

    def _get(self,name):
        if getattr(self,name) is None and name not in self._loaded:
            self._loaded.add(name)
            if name in self._factories:setattr(self,name,self._factories[name]())
        return getattr(self,name)

    def _medical_current(self,entry=None):
        from .receipt_confirmation import ReceiptConfirmation
        from .receipt_reimport_production import ReimportStore
        service=self._get('medical')
        if type(service) is not ReceiptConfirmation or type(service.store) is not ReimportStore:
            raise StateError('review_purpose_native_connection_unavailable')
        old=service.store
        fresh=ReimportStore(old.transport,old.expected_digest,old.spreadsheet_id)
        def denied(*_,**__):raise StateError('review_purpose_native_write_forbidden')
        fresh.save=denied
        def verify_exact(source,folder):
            bound=self._source_bindings(entry) if entry is not None else None
            if bound is not None:
                observed=bound.verify_medical(entry['native_ref'],source)['source']
                if observed!=entry['source']:raise StateError('review_purpose_native_source_changed')
                return dict(version=observed['version'])
            metadata=service.verify_source(source,folder)
            if type(metadata) is not dict or type(metadata.get('version')) is not str:
                raise StateError('review_purpose_native_connection_unavailable')
            if metadata['version']!=source['version']:
                raise StateError('review_purpose_native_source_changed')
            return metadata
        return ReceiptConfirmation(fresh,service.db,verify_exact)

    def _source_bindings(self,entry):
        if not (entry['kind'].startswith('pdf_') or entry['kind'] in {'intake','medical'}) or not entry['source']:return None
        from .receipt_pdf_review import PDFReviews
        from .receipt_intake_review import IntakeReviews
        from .receipt_shared_sources import SharedSourceBindings
        if entry['kind']=='medical':bound=self._get('sources')
        else:
            service=self._get('intake' if entry['kind']=='intake' else 'pdf')
            bound=service.shared_sources if type(service) in {PDFReviews,IntakeReviews} else None
        return bound if type(bound) is SharedSourceBindings and bound.contains_source(entry['source']['source_id']) else None

    def requires_shared_source_receiver(self,entry):return self._source_bindings(entry) is not None

    def observe(self, entry):
        p.check_case(entry)
        kind,key=entry['kind'],entry['native_ref']['key']
        if kind=='legacy_manual':
            from .receipt_legacy_posting import check_manual_evidence,planner,ConfirmationView,current_existing_payment
            from .receipt_reimport_production import target_snapshot
            proof=json.loads(entry['native_snapshot_json'])
            if check_manual_evidence(proof)!=entry['source'] or key!=proof['before']['import_rows'][0][0]:
                raise StateError('manual_legacy_evidence_invalid')
            service=self._get('legacy')
            if service is None:raise StateError('review_purpose_native_connection_unavailable')
            if service['owner_check'](entry['source']) is not True:
                raise StateError('review_purpose_native_unknown_no_retry')
            metadata=service['verify'](entry['source'])
            if metadata.get('version')!=entry['source']['version']:
                raise StateError('review_purpose_native_source_changed')
            tables=planner(ConfirmationView(service['db'],service['readers'])).tables()
            if target_snapshot(tables,entry['source']['source_id'])!=proof['before']:
                raise StateError('review_purpose_native_snapshot_changed')
            current_existing_payment(tables,proof)
        elif kind=='intake':
            from .receipt_intake_review import IntakeReviews
            service=self._get('intake')
            if type(service) is not IntakeReviews:raise StateError('review_purpose_native_connection_unavailable')
            old=service.observe(key)
            if digest(old)!=entry['native_ref']['snapshot_digest']:raise StateError('review_purpose_native_snapshot_changed')
            if not entry['hold_reason'] and service.source(key,old)!=entry['source']:raise StateError('review_purpose_native_source_changed')
        elif kind=='medical':
            service=self._medical_current(entry)
            old=service.items.get(key)
            if old and old.get('status')=='pending' and not entry['hold_reason']:
                raise StateError('review_purpose_native_unknown_no_retry')
            if old is None or digest(old)!=entry['native_ref']['snapshot_digest']:
                raise StateError('review_purpose_native_snapshot_changed')
            if not entry['hold_reason']:service.verify_source(old['source'],old['folder_id'])
        elif kind=='correction':
            if digest(p.observe_correction(self._get('corrections'),key,allow_hold=bool(entry['hold_reason'])))!=entry['native_ref']['snapshot_digest']:
                raise StateError('review_purpose_native_snapshot_changed')
        elif kind=='money':
            choices=json.loads(entry['native_snapshot_json'])['choice_map']
            if digest(p.observe_money(self._get('money'),key,choices,allow_hold=bool(entry['hold_reason'])))!=entry['native_ref']['snapshot_digest']:
                raise StateError('review_purpose_native_snapshot_changed')
        elif kind.startswith('pdf_'):
            from .receipt_pdf_review import PDFReviews
            service=self._get('pdf')
            observed=service.observe(entry) if type(service) is PDFReviews and not entry['hold_reason'] else observe_pdf(
                service.store if type(service) is PDFReviews else service,kind,key,
                item_capacity=json.loads(entry['native_snapshot_json']).get('items_capacity',40))
            if digest(observed)!=entry['native_ref']['snapshot_digest']:
                raise StateError('review_purpose_native_snapshot_changed')
        elif kind=='hold':
            if self.legacy_reader is None or digest(self.legacy_reader(key))!=entry['native_ref']['snapshot_digest']:
                raise StateError('review_purpose_native_connection_unavailable')

    def validate(self, snapshot, entry,*,medical_plan_timestamps=None):
        if medical_plan_timestamps is not None and entry['kind']!='medical':raise StateError('review_purpose_native_validator_required')
        self.observe(entry)
        if entry['kind']=='legacy_manual':
            from .receipt_legacy_posting import manual_plan
            inputs=p.validate_snapshot(snapshot,entry);service=self._get('legacy')
            return manual_plan(entry,inputs,service['db'],service['readers'])
        if entry['kind']=='intake':return self._get('intake').validate(snapshot,entry)
        if entry['kind']=='medical': return p.validate_medical(snapshot,entry,self._medical_current(entry),source_binding=self._source_bindings(entry),plan_timestamps=medical_plan_timestamps)
        if entry['kind']=='correction': return p.validate_correction(snapshot,entry,self._get('corrections'))
        if entry['kind']=='money': return p.validate_money(snapshot,entry,self._get('money'))
        if entry['kind'].startswith('pdf_'):
            from .receipt_pdf_review import PDFReviews
            service=self._get('pdf')
            if type(service) is not PDFReviews:raise StateError('review_purpose_native_connection_unavailable')
            return service.validate(snapshot,entry)
        raise StateError('review_purpose_native_connection_unavailable')


def observe_pdf(store, kind, key, *, item_capacity=40,prepared_categories=None):
    """Existing PDF registry only; never invent a Drive version or a Unit."""
    from .pdf_intake_registry import RegistryStore
    if type(store) is not RegistryStore: raise StateError('review_purpose_native_connection_unavailable')
    records=store.load()['pages']
    if kind=='pdf_structure':
        matched={k:r for k,r in records.items() if r['page']['source']['source_file_id']==key}
        if not matched: raise StateError('review_purpose_native_snapshot_changed')
        sources={digest(r['page']['source']) for r in matched.values()}
        if len(sources)!=1: raise StateError('review_purpose_native_snapshot_changed')
        pages=sorted((r['page'] for r in matched.values()),key=lambda p:p['page_number'])
        return dict(source=pages[0]['source'],pages=pages,records_digest=digest(matched))
    if kind=='pdf_metadata':
        record=records.get(key)
        if record is None: raise StateError('review_purpose_native_snapshot_changed')
        return dict(page_key=key,page=record['page'],record_digest=digest(record))
    if kind=='pdf_accounting':
        matched=[(k,r) for k,r in records.items() if key in r['units']]
        if len(matched)!=1: raise StateError('review_purpose_native_snapshot_changed')
        page_key,record=matched[0]
        from .receipt_pdf_items import project
        unit=record['units'][key];view=None;held=''
        try:
            options={}
            if unit['candidate'].get('posting') is not None and prepared_categories is not None:
                options=dict(prepared_page=record['page'],categories=prepared_categories())
            view=project(key,unit,capacity=item_capacity,**options)
        except ValueError as error:
            if str(error) not in {'pdf_native_items_required','pdf_native_item_capacity'}:raise
            held='native_pdf_unit_item_capacity' if str(error)=='pdf_native_item_capacity' else 'native_pdf_unit_item_connection_required'
        except StateError as error:
            reasons={'review_purpose_native_unknown_no_retry':'native_pending_unknown_no_retry',
                'review_purpose_native_terminal':'native_pdf_native_complete',
                'review_purpose_native_existing_confirmation':'native_pdf_existing_confirmation_hold'}
            if str(error) not in reasons:raise
            held=reasons[str(error)]
        if (record['page']['automatic_classification'] in {'medical','payroll'}
                or record['page']['human_page_kind'] in {'medical','payroll'} or record['page']['clearly_sensitive']):
            held='native_pdf_sensitive_manual_connection_required'
            view=None  # Medical remains fully manual; do not prefill parser items.
        result=dict(page_key=page_key,page=record['page'],unit_id=key,unit_digest=digest(unit),items_view=view,items_hold=held)
        if item_capacity!=40:result['items_capacity']=item_capacity
        if view is not None and view['schema']=='native-pdf-unit-items-view-v3':
            result['source_predecessor']=observe_pdf(store,kind,key,item_capacity=40)
            from .receipt_pdf_prepared_items import source_ref
            source_ref(dict(namespace='pdf_registry',key=key,snapshot_digest=digest(result)),result)
        return result
    raise StateError('review_purpose_native_connection_unavailable')


def make_pdf_case(store,kind,key):
    from .receipt_pdf_review import PDFReviews
    service=store if type(store) is PDFReviews else None
    if service is not None:store=service.store
    observed=observe_pdf(store,kind,key,item_capacity=getattr(service,'item_capacity',40),
        prepared_categories=service.read_categories if service is not None and kind=='pdf_accounting' else None)
    pages=observed.get('pages',[observed.get('page')])
    source=pages[0]['source']
    # Current native SourceRef intentionally has no Drive version. Preserve it
    # exactly and display a hold instead of synthesizing a version/authority.
    reason='native_pdf_connection_and_source_version_required'
    verified_source=None
    if service is not None:
        try:verified_source=service.source(source,native_ref=dict(namespace='pdf_registry',key=key,snapshot_digest=digest(observed)),native_snapshot=observed)
        except StateError as error:
            if str(error)!='review_purpose_pdf_registration_owner_unbound':raise
            reason='native_pdf_registration_owner_binding_required'
        else:
            # Source verification does not connect Unit-item editing/posting.
            reason=(observed['items_hold'] or ('native_pdf_unit_item_connection_required' if service.read_categories is None else '')) if kind=='pdf_accounting' else ''
    if kind=='pdf_structure' and [p['page_number'] for p in pages]!=list(range(1,source['page_count']+1)):
        reason='native_pdf_complete_page_inventory_required'
    if not reason and any(r['page']['source']==source and r['status']=='analysis_started' for r in store.load()['pages'].values()):
        from .receipt_saved_unit_source import eligible as saved_unit_eligible
        if kind!='pdf_accounting' or not saved_unit_eligible(store.load(),key):reason='native_pending_unknown_no_retry'
    draft={};categories=[]
    if kind=='pdf_accounting' and observed['items_view'] and not reason:
        fields=observed['items_view']['fields'];draft={k:fields[k] for k in ('date','merchant','amount','payment')};draft['note']=fields['memo']
        categories=['｜'.join(pair) for pair in service.read_categories()]
    return p.make_case(kind,key,observed,source=verified_source,hold_reason=reason,draft=draft,categories=categories,
        choices=['種類を確認'] if kind=='pdf_metadata' else ['原本と全商品を確認','保留する'] if kind=='pdf_accounting' else [],
        original_url='https://drive.google.com/file/d/'+source['source_file_id']+'/view',
        display=dict(existing_id=observed.get('unit_id',''),before='PDF native確認の接続待ち',
                     pages=json.dumps([[r['page_number'],r['stable_page_identity']] for r in pages],separators=(',',':'))))


def make_legacy_hold(case):
    """Preserve an unmapped preflight case without creating source ownership."""
    evidence=case.get('evidence',{})
    if (case.get('state')!='hold' or not case.get('reasons') or case.get('entry') is not None
            or case.get('evidence_digest')!=digest(evidence)):
        raise StateError('review_purpose_legacy_hold_required')
    row=evidence.get('review_row',[]);imports=evidence.get('import_rows',[])
    if (len(row)<17 or row[0]!=case['legacy_id'] or len(imports)!=1 or len(imports[0])!=12
            or imports[0][0]!=row[0] or imports[0][2]!='receipt'
            or row[0]!='receipt:'+str(imports[0][3])):
        raise StateError('review_purpose_legacy_hold_binding_invalid')
    sid=imports[0][3]
    if not re.fullmatch('[A-Za-z0-9_-]{10,150}',sid):raise StateError('review_purpose_legacy_hold_binding_invalid')
    mentioned=re.findall(r'https://drive\.google\.com/file/d/([A-Za-z0-9_-]+)',str(row[6]))
    if any(found!=sid for found in mentioned):raise StateError('review_purpose_legacy_original_reference_mismatch')
    return p.make_case('hold',row[0],evidence,original_url='https://drive.google.com/file/d/'+sid+'/view',
        display=dict(existing_id=row[0],before=str(row[9])+' / '+str(row[10]),pages=''),draft=dict(note=row[15]),
        hold_reason='LEGACY_UNMAPPED_HOLD: '+','.join(case['reasons']))


def open_services(settings, store, verify, env, *, read_pacer=None,financial_db=None):
    """Existing bindings; readers stay read-only unless composed for normal apply.

    The explicit financial DB is used by the existing correction and manual
    Medical services. Their registered owner intents guard every native write.
    Callers still need the Root setting and private parent before any effect.
    """
    from .google_clients import read_only_sheets_service
    from .sheets import SheetsDB
    from .receipt_hosted_writer import ReadOnlyFinancialDB
    from .receipt_confirmation import ReceiptConfirmation
    from .projection_store import store_from_environment
    from .daily_corrections import DailyCorrections
    from .amazon_money_runtime import money_enabled, money_writer
    from .amazon_money_review import MoneyReviews
    if financial_db is not None:
        state=store.value.get('receipt_hosted_v1',{})
        if (state.get('financial_write_enabled') is not True or state.get('stopped') is not False
                or state.get('enabled') is not True or 'review_only_plan' in state
                or financial_db.sid!=settings.spreadsheet_id):
            raise StateError('review_purpose_native_connection_unavailable')
    cached={}
    def db():
        if 'db' not in cached:
            options = dict(read_pacer=read_pacer, read_retry_base=20) if read_pacer is not None else {}
            cached['db']=ReadOnlyFinancialDB(SheetsDB(settings.spreadsheet_id,service=read_only_sheets_service(), **options))
        return cached['db']
    def projection():
        if 'projection' not in cached:
            cached['projection']=store_from_environment(settings.spreadsheet_id,env,read_only=financial_db is None)
        if cached['projection'] is None:raise StateError('review_purpose_native_connection_unavailable')
        return cached['projection']
    def legacy():
        from .receipt_hosted_writer import LedgerReader
        from .receipt_reimport_production import ReimportStore
        def owner_check(source):
            fresh=ReimportStore(store.transport,store.expected_digest,store.spreadsheet_id).value
            sid=source['source_id']
            others=list(fresh.get('confirmation_items',{}).values())+fresh.get('manifest',{}).get('sources',[])
            others+=list(fresh.get('receipt_hosted_v1',{}).get('records',{}).values())
            return sid not in fresh.get('records',{}) and not any(
                r.get('source',r).get('source_id')==sid or r.get('source',r).get('sha256')==source['sha256'] for r in others)
        return dict(db=db(),readers=LedgerReader(db()),owner_check=owner_check,
            verify=lambda source:verify(source,review_source_folder(settings,store,env,source)))
    def sources():
        if 'sources' not in cached:
            from .receipt_shared_sources import open_existing
            cached['sources']=open_existing(env,settings)
        return cached['sources']
    factories={'medical':lambda:ReceiptConfirmation(store,financial_db if financial_db is not None else db(),verify),'legacy':legacy,'sources':sources}
    def intake():
        from .receipt_intake_review import IntakeReviews
        return IntakeReviews(ReceiptConfirmation(store,db(),verify),shared_sources=sources())
    factories['intake']=intake
    if money_enabled(env):factories['money']=lambda:MoneyReviews(money_writer(db(),env,preview_only=True))
    mode=env.get('KAKEIBO_DAILY_CORRECTIONS_MODE','')
    if mode not in {'','fixed-id-v1'}:raise StateError('review_purpose_correction_mode_invalid')
    if mode:factories['corrections']=lambda:DailyCorrections(projection(),financial_db if financial_db is not None else db())
    if env.get('PDF_INTAKE_CONFIG_FILE_ID'):
        from .receipt_pdf_review import open_reviews
        def pdf():
            from . import receipt_source_identity as identity
            from .google_clients import read_only_drive_service
            service=open_reviews(env,settings);pins={}
            def original(native,basic):
                observations=[read_only_drive_service().files().get(fileId=basic['id'],fields=identity.FIELDS).execute(num_retries=0)for _ in range(2)]
                return identity.normal_pdf_source(store.value,native,basic,observations,pins)
            service.normal_source=original
            return service
        factories['pdf']=pdf
    return NativePurposeServices(factories=factories)


@timed('execution')
def stage(runtime, entry, *, ordinary_question=False,selected_correction=False,selected_money=False,admit=None):
    from .receipt_hosted_writer import NativeReceiptWriter
    if (any(type(flag) is not bool for flag in (ordinary_question,selected_correction,selected_money))
            or sum((ordinary_question,selected_correction,selected_money))>1
            or type(runtime.native_apply) is not bool
            or runtime.owner.financial_apply is not runtime.native_apply
            or runtime.native_apply and not (ordinary_question or selected_correction or selected_money)
            or type(runtime.writer) is not NativeReceiptWriter or type(runtime.purpose_services) is not NativePurposeServices
            or runtime.review is None):
        raise StateError('review_purpose_migration_disabled')
    p.check_case(entry)
    if admit is not None and (not ordinary_question or not callable(admit)):
        raise StateError('review_purpose_migration_disabled')
    state=runtime.owner.read()
    if selected_correction or selected_money:
        from .receipt_hosted_writer import ProductionReceiptAuthority
        if (runtime.legacy_migration is not False or 'review_only_plan' in state
                or entry['kind']!=('money' if selected_money else 'correction') or entry['hold_reason'] or entry['source'] is not None
                or type(runtime.writer.authority) is not ProductionReceiptAuthority):
            raise StateError('review_purpose_migration_disabled')
    elif ordinary_question:
        from .receipt_hosted_writer import ProductionReceiptAuthority
        if (runtime.legacy_migration is not False or 'review_only_plan' in state
                or entry['kind'] not in {'medical','intake','pdf_structure','pdf_metadata','pdf_accounting'}
                or (entry['hold_reason'] and not entry['kind'].startswith('pdf_'))
                or type(runtime.writer.authority) is not ProductionReceiptAuthority
                or runtime.purpose_services._source_bindings(entry) is not None):
            raise StateError('review_purpose_migration_disabled')
        native=json.loads(entry['native_snapshot_json'])
        if (entry['kind'] in {'medical','intake'}
                and (native.get('status')!='waiting' or native.get('inputs')!=['']*8)):
            raise StateError('review_purpose_migration_disabled')
        runtime._fresh(entry['source'])
    elif runtime.legacy_migration is not True:
        raise StateError('review_purpose_migration_disabled')
    if state['financial_write_enabled'] and not runtime.native_apply:
        raise StateError('review_purpose_migration_requires_financial_off')
    rid=entry['request_id']
    if rid in state['requests'] or any(r.get('case_id')==entry['case_id'] for r in state['requests'].values()):
        raise StateError('review_purpose_registration_replay')
    if entry['purpose']=='ACCOUNTING_POST' and entry['source'] and any(
            r['source']['source_id']==entry['source']['source_id'] or r['source']['sha256']==entry['source']['sha256']
            for r in state['records'].values()):
        raise StateError('review_purpose_native_owner_conflict')
    runtime.writer.authority.check()
    if entry['kind']=='legacy_manual' and (runtime.pdf_owner_check is None or runtime.pdf_owner_check(entry['source']) is not True):
        raise StateError('review_purpose_native_unknown_no_retry')
    runtime.purpose_services.observe(entry)
    from .receipt_review_layout import supported_status
    status=runtime.review.status()
    if not supported_status(status): raise StateError('review_purpose_upgrade_required')
    if status.get('native_intake_ack')!='entry-digest-v1':raise StateError('review_purpose_upgrade_required')
    bound=runtime.purpose_services._source_bindings(entry)
    if bound is not None and any(status.get(k)!=v for k,v in bound.receiver_binding().items()):
        raise StateError('review_shared_source_receiver_upgrade_required')
    # Status/provenance reads can consume the window after an outer check.
    # Deferral is legal only before any durable intake has started.
    if admit is not None and admit() is not True:return None
    if ordinary_question and entry['source'] and runtime.identity_observer is not None:
        from . import receipt_source_identity as identity
        store=runtime.owner.store
        if identity.lookup(store.value,entry['source']) is None:
            baseline=runtime.identity_observer(entry['source'])
            runtime.writer.authority.check();runtime.purpose_services.observe(entry)
            store.save(identity.add_baseline(store.value,baseline))
    if admit is not None and admit() is not True:return None
    request=dict(schema=SCHEMA,state='started',phase='intake',kind=entry['kind'],purpose=entry['purpose'],
        case_id=entry['case_id'],native_ref=deepcopy(entry['native_ref']),entry_digest=digest(entry),snapshot_digest=entry['baseline_digest'])
    state['requests'][rid]=request
    runtime.owner.save(state)
    runtime.writer.authority.check();runtime.purpose_services.observe(entry)
    if ordinary_question:runtime._fresh(entry['source'])
    answer=runtime.review.intake(entry,p.make_row(entry))
    if (type(answer) is not dict or answer.get('verified') is not True
            or answer!=dict(case_id=entry['case_id'],request_id=rid,entry_digest=digest(entry),verified=True)):
        raise StateError('review_purpose_intake_unknown')
    request['state']='draft';runtime.owner.save(state)
    return dict(case_id=entry['case_id'],financial_write_count=0,status='held' if entry['hold_reason'] else 'needs_review')


def register(runtime, rid, state, frozen, *, rearm_on_validation_failure=True):
    entry=frozen['entry'];row=frozen['row']
    p.check_case(entry)
    request=state['requests'].get(rid)
    source=entry['source'] or dict(source_id='',version='',sha256='')
    if (request is None or request.get('schema')!=SCHEMA or request['state']!='draft'
            or request['entry_digest']!=digest(entry) or entry['request_id']!=rid or len(row)!=10
            or row[:5]!=[rid,entry['case_id'],source['source_id'],source['version'],source['sha256']]
            or row[7:9]!=['受付済み','']):
        raise StateError('review_purpose_registration_binding')
    snapshot=json.loads(row[5]);p.validate_snapshot(snapshot,entry)
    if digest(snapshot)!=row[6]: raise StateError('review_purpose_registration_binding')
    if type(runtime.purpose_services) is not NativePurposeServices: raise StateError('review_purpose_native_connection_unavailable')
    request.update(state='started',phase='registration',snapshot_digest=row[6]);runtime.owner.save(state)
    claimed=runtime.review.claim(rid,row)
    if (claimed[:7]!=row[:7] or claimed[7:9]!=['検証中','']
            or runtime.review.read(rid)!=dict(entry=entry,row=claimed)):
        raise StateError('review_purpose_claim_unknown')
    from .amazon_money import MoneyError
    application=None
    try:
        if entry['kind']=='legacy_manual' and (runtime.pdf_owner_check is None or runtime.pdf_owner_check(entry['source']) is not True):
            raise StateError('review_purpose_native_unknown_no_retry')
        from .receipt_hosted_review import OwnerReviewPort
        if entry['kind']=='pdf_accounting' and type(runtime.review) is OwnerReviewPort:
            from .receipt_registered_pdf import validate as validate_registered_pdf
            validation=validate_registered_pdf(runtime,rid,entry,claimed)
        else:
            validation=runtime.purpose_services.validate(snapshot,entry)
        runtime.purpose_services.observe(entry)
        from .receipt_intake_application import prepare as prepare_intake_application
        application=prepare_intake_application(runtime,rid,entry,claimed,validation)
        result=dict(state=validation['state'],issues=validation['issues'])
    except StateError as error:
        if str(error) not in {'review_purpose_native_snapshot_changed','review_purpose_native_source_changed',
                             'review_purpose_native_connection_unavailable','review_purpose_native_validator_required',
                             'review_purpose_medical_validation_failed','review_purpose_money_choice_invalid'}:
            publish_unknown(runtime,rid,entry,row,claimed)
            raise  # Unknown native state/transport never becomes a definite zero-write result.
        # Static codes only. No native private error text or patient inputs.
        code=('native_snapshot_changed' if str(error) in {'review_purpose_native_snapshot_changed','review_purpose_native_source_changed'} else
              'native_connection_unavailable' if str(error) in {'review_purpose_native_connection_unavailable','review_purpose_native_validator_required'}
              else 'native_validation_required')
        result=dict(state='保留',issues=[code])
    except (ValueError,MoneyError) as error:
        from .amazon_money_review import ERRORS as MONEY_ERRORS
        from .monthly_projection import ProjectionError
        from .daily_corrections import INPUT_ERRORS
        if (isinstance(error,MoneyError) and str(error) not in MONEY_ERRORS
                or isinstance(error,ProjectionError) and str(error) not in INPUT_ERRORS):
            publish_unknown(runtime,rid,entry,row,claimed)
            raise
        result=dict(state='保留',issues=['native_validation_required'])
    except (TimeoutError,ConnectionError):
        publish_unknown(runtime,rid,entry,row,claimed)
        raise
    except Exception:
        publish_unknown(runtime,rid,entry,row,claimed)
        raise
    if not result['issues'] and application is not None:
        from .receipt_intake_application import apply as apply_intake_application,context as intake_application_context
        try:
            apply_intake_application(runtime,rid,state,application)
            intake_application_context(runtime,entry,claimed)
        except Exception:
            publish_unknown(runtime,rid,entry,row,claimed)
            raise
    result.update(request_id=rid,snapshot_digest=row[6],purpose=entry['purpose'],posting_authority=False,financial_write_count=0)
    if (entry['kind']=='correction' and not result['issues'] and runtime.native_apply
            and state['financial_write_enabled'] is True):
        from .receipt_correction_posting import post_claimed
        return post_claimed(runtime,rid,state,entry,claimed,result,validation)
    if (entry['kind']=='medical' and not result['issues'] and runtime.native_apply
            and state['financial_write_enabled'] is True):
        from .receipt_medical_posting import post_claimed
        return post_claimed(runtime,rid,state,entry,claimed,result,validation)
    if (entry['kind']=='pdf_accounting' and not result['issues'] and runtime.native_apply
            and state['financial_write_enabled'] is True):
        from .receipt_normal_pdf_posting import post_claimed
        return post_claimed(runtime,rid,state,entry,claimed,result,validation)
    finished=runtime.review.finish(rid,claimed,result)
    if (finished[:7]!=row[:7] or finished[7]!=result['state'] or json.loads(finished[8])!=result
            or runtime.review.read(rid)!=dict(entry=entry,row=finished)):
        raise StateError('review_purpose_result_unknown')
    if 'application' in request:
        runtime.writer.authority.check()
        if request['application']['phase']!='verified':raise StateError('receipt_intake_application_unknown_no_retry')
        request['application']['phase']='complete'
    request.update(state='complete',result=deepcopy(result));runtime.owner.save(state)
    if 'application' in request:
        from .receipt_intake_application import stage_followups
        stage_followups(runtime)
    if rearm_on_validation_failure and result['issues']==['native_validation_required']:
        # Definite, validation-only rejection. No native intent was installed.
        # Preserve the old result/UUID and all live drafts; issue only the next
        # nonce for the SAME immutable native snapshot, as ordinary review does.
        from uuid import uuid4
        runtime.purpose_services.observe(entry)
        if runtime.review.status().get('native_intake_ack')!='entry-digest-v1':raise StateError('review_purpose_upgrade_required')
        replacement=deepcopy(entry);replacement['request_id']=str(uuid4())
        next_rid=replacement['request_id']
        next_request={k:deepcopy(v) for k,v in request.items() if k!='result'}
        next_request.update(state='started',phase='intake',entry_digest=digest(replacement),snapshot_digest=entry['baseline_digest'])
        state['requests'][next_rid]=next_request;runtime.owner.save(state)
        answer=runtime.review.rearm(rid,finished,replacement)
        if (type(answer) is not dict or answer.get('verified') is not True or
                answer!=dict(case_id=entry['case_id'],request_id=next_rid,previous_request_id=rid,entry_digest=digest(replacement),verified=True)):
            raise StateError('review_purpose_rearm_unknown')
        next_request['state']='draft';runtime.owner.save(state)
    return result


def publish_unknown(runtime,rid,entry,row,claimed):
    """One result-display attempt; keep the existing Google started fence."""
    result=dict(request_id=rid,snapshot_digest=row[6],purpose=entry['purpose'],state='結果不明・照合待ち',
                issues=['native_unknown_no_retry'],posting_authority=False,financial_write_count=None)
    # Failure/lost reply stays unknown. There is no resend or completion save.
    finished=runtime.review.finish(rid,claimed,result)
    if (finished[:7]!=row[:7] or finished[7]!=result['state'] or json.loads(finished[8])!=result
            or runtime.review.read(rid)!=dict(entry=entry,row=finished)):
        raise StateError('review_purpose_result_unknown')
