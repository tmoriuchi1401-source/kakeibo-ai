"""Approved same-tab native-purpose fields; no clients, AI or financial grant.

Keep the first 98 ordinary receipt columns. Native cases use their existing
owner's stable key and exact snapshot, never a receipt-shaped substitute ID.
The catalog is trusted evidence; hidden UI cells alone are not authority.
"""
from copy import deepcopy
from hashlib import sha256
import json
import math
import re
from uuid import uuid4

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_review_cases import request_id
from .receipt_review_layout import MAX_ITEMS, PRIOR_ITEMS, LEGACY_ITEMS, MAX_CELL_TEXT

SCHEMA = 'receipt-review-purpose-v1'
WIDTH = 112
FIELDS = ('purpose', 'date', 'merchant', 'amount', 'category', 'payment', 'existing_id',
          'before', 'item', 'action', 'pages', 'partition', 'kind', 'reason')
HEADERS = ('処理目的', '日付', '店舗・施設', '実支払額・変更後金額', 'カテゴリ', '支払方法',
           '既存取引ID', '変更前・比較対象', '商品名・補足の修正', '対応の選択', 'PDF対象ページ',
           'PDF区切り・結合', '種類・privacy判断', '保留・対象外理由')
COLUMNS = {name: 98 + n for n, name in enumerate(FIELDS)}
KINDS = {
    'intake': ('種類確認', 'METADATA_REVIEW', 'receipt_confirmation', ('action','kind')),
    'legacy_manual': ('原本手入力', 'ACCOUNTING_POST', 'receipt_confirmation', ('date','merchant','amount','payment','kind')),
    'medical': ('医療', 'ACCOUNTING_POST', 'receipt_confirmation', ('date','merchant','amount','category','payment')),
    'pdf_structure': ('PDF構造', 'STRUCTURE_REVIEW', 'pdf_registry', ('partition',)),
    'pdf_metadata': ('PDF種類', 'METADATA_REVIEW', 'pdf_registry', ('action','kind')),
    'pdf_accounting': ('PDF明細', 'ACCOUNTING_POST', 'pdf_registry', ('date','merchant','amount','payment','action')),
    'money': ('金銭照合', 'RECONCILIATION_REVIEW', 'money', ('action',)),
    'correction': ('既存取引修正', 'TRANSACTION_CORRECTION', 'corrections', ('date','merchant','amount','category','item')),
    'hold': ('保留', 'DISPLAY_ONLY', 'legacy_hold', ()),
}
KEYS = {'schema','case_id','kind','purpose','native_ref','native_snapshot_json','source','original_url',
        'display','draft','categories','choices','hold_reason','request_id','baseline_digest'}
HOLD_LABELS = {
    'native_pending_unknown_no_retry':'旧処理の結果不明・再送禁止（登録不可）',
    'native_source_revision_hold':'原本版が変わったため保留（登録不可）',
    'native_pdf_connection_and_source_version_required':'PDFの原本版・既存認証接続を確認待ち（登録不可）',
    'native_pdf_complete_page_inventory_required':'PDFの全ページ対応を確認待ち（登録不可）',
    'native_pdf_registration_owner_binding_required':'PDFの原本所有者と既存受付の対応を確認待ち（登録不可）',
    'native_pdf_unit_item_connection_required':'PDFの商品別入力・既存記帳接続を確認待ち（登録不可）',
    'native_pdf_unit_item_capacity':f'PDFの商品数が上限{MAX_ITEMS}件を超過。欠落・集約・部分記帳せず保留（登録不可）',
    'native_pdf_sensitive_manual_connection_required':'医療・給与を含むPDFの既存手入力接続を確認待ち（登録不可）',
    'native_pdf_native_complete':'旧履歴では処理完了。再登録せず保持（登録不可）',
    'native_pdf_existing_confirmation_hold':'保存済み入力・確認準備との照合待ち。旧履歴を保持（登録不可）',
}


def hold_label(reason):
    if reason.startswith('LEGACY_UNMAPPED_HOLD'):
        return 'LEGACY_UNMAPPED_HOLD：原本版・候補の対応確認待ち（登録不可）'
    return HOLD_LABELS.get(reason,reason)


def entry_hold_label(entry):
    """A frozen capacity hold belongs to its snapshot's original slot count."""
    reason=entry['hold_reason']
    if reason!='native_pdf_unit_item_capacity':return hold_label(reason)
    snapshot=json.loads(entry['native_snapshot_json'])
    capacity=snapshot.get('items_capacity',PRIOR_ITEMS)
    if (entry['kind']!='pdf_accounting' or type(capacity)is not int
            or capacity not in {PRIOR_ITEMS,MAX_ITEMS}
            or snapshot.get('items_hold')!=reason or snapshot.get('items_view')is not None):
        raise StateError('review_purpose_native_snapshot_changed')
    return f'PDFの商品数が上限{capacity}件を超過。欠落・集約・部分記帳せず保留（登録不可）'


def literal(value):
    return (type(value) is str and len(value) <= 4000 and not value.startswith('=')
            or type(value) is int and abs(value) <= 99_999_999
            or type(value) is float and math.isfinite(value) and abs(value) <= 99_999_999)


def json_number(value):
    if value is None: return ''  # New projection only; native raw JSON stays intact.
    return int(value) if type(value) is float and math.isfinite(value) and value.is_integer() else value


def extend_general_row(row):
    if len(row) == 98:
        return deepcopy(row) + ['ACCOUNTING_POST'] + [''] * 13
    if len(row) != WIDTH or row[98:] != ['ACCOUNTING_POST'] + [''] * 13:
        raise StateError('review_purpose_general_fields_changed')
    return deepcopy(row)


def ordinary_row(row):
    return extend_general_row(row)[:98]


def check_case(entry):
    try:
        if set(entry) != KEYS or entry['schema'] != SCHEMA or entry['kind'] not in KINDS:
            raise ValueError()
        _, purpose, owner, editable = KINDS[entry['kind']]
        ref = entry['native_ref']
        if (entry['purpose'] != purpose or set(ref) != {'namespace','key','snapshot_digest'}
                or ref['namespace'] != owner or type(ref['key']) is not str or not 0 < len(ref['key']) <= 500
                or type(entry['native_snapshot_json']) is not str
                or type(json.loads(entry['native_snapshot_json'])) is not dict
                or ref['snapshot_digest'] != sha256(entry['native_snapshot_json'].encode()).hexdigest()
                or entry['case_id'] != 'native:' + digest([owner,ref['key'],purpose])[:40]
                or type(entry['display']) is not dict or set(entry['display']) != {'existing_id','before','pages'}
                or any(not literal(v) for v in entry['display'].values())
                or type(entry['draft']) is not dict or set(entry['draft']) != set(editable) | {'note'}
                or any(not literal(v) for v in entry['draft'].values())
                or any(type(entry[k]) is not list or len(set(entry[k])) != len(entry[k])
                       or any(type(v) is not str or not 0 < len(v) <= 500 for v in entry[k])
                       for k in ('categories','choices'))
                or type(entry['hold_reason']) is not str or len(entry['hold_reason']) > 2000
                or type(entry['original_url']) is not str
                or entry['kind'] == 'hold' and not entry['hold_reason']):
            raise ValueError()
        request_id(entry['request_id'])
        source = entry['source']
        if source is not None:
            if (set(source) != {'source_id','version','sha256','mime_type','classification'}
                    or not re.fullmatch(r'[A-Za-z0-9_-]{10,150}', source['source_id'])
                    or not re.fullmatch(r'[1-9][0-9]*', source['version'])
                    or not re.fullmatch(r'[a-f0-9]{64}', source['sha256'])
                    or source['mime_type'] not in {'image/png','image/jpeg','image/heic','image/heif','application/pdf'}
                    or source['classification'] not in {'normal','medical','unknown'}
                    or entry['kind'] == 'medical' and source['classification'] != 'medical'
                    or entry['original_url'] != 'https://drive.google.com/file/d/'+source['source_id']+'/view'):
                raise ValueError()
        elif entry['original_url']:
            notice_url = (entry['kind'] == 'money' and re.fullmatch(
                r'https://mail\.google\.com/mail/u/0/#all/[A-Za-z0-9_-]+',entry['original_url'])
                and json.loads(entry['native_snapshot_json']).get('record',{}).get('original_url') == entry['original_url'])
            held_url = entry['hold_reason'] and re.fullmatch(
                r'https://drive\.google\.com/file/d/[A-Za-z0-9_-]{10,150}/view',entry['original_url'])
            if not notice_url and not held_url: raise ValueError()
        if entry['kind'] in {'intake','medical','pdf_structure','pdf_metadata','pdf_accounting'} and source is None and not entry['hold_reason']:
            raise ValueError()
        if entry['kind']=='legacy_manual':
            from .receipt_legacy_posting import check_manual_evidence
            proof=json.loads(entry['native_snapshot_json'])
            if check_manual_evidence(proof)!=source or ref['key']!=proof['before']['import_rows'][0][0]:
                raise ValueError()
        if entry['baseline_digest'] != digest({k:v for k,v in entry.items() if k not in {'request_id','baseline_digest'}}):
            raise ValueError()
        if len(json.dumps(entry,ensure_ascii=True,separators=(',',':'))) > MAX_CELL_TEXT:
            raise ValueError()
    except (KeyError, ValueError, TypeError, AttributeError):
        raise StateError('review_purpose_case_invalid') from None
    return entry


def make_case(kind, key, native_snapshot, *, source=None, original_url='', display=None,
              draft=None, categories=(), choices=(), hold_reason=''):
    _, purpose, namespace, editable = KINDS[kind]
    ref = dict(namespace=namespace,key=key,snapshot_digest=digest(native_snapshot))
    entry = dict(schema=SCHEMA,case_id='native:'+digest([namespace,key,purpose])[:40],kind=kind,purpose=purpose,
                 native_ref=ref,native_snapshot_json=json.dumps(native_snapshot,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False),
                 source=deepcopy(source),
                 original_url=original_url or ('https://drive.google.com/file/d/'+source['source_id']+'/view' if source else ''),
                 display={k:json_number(v) for k,v in (display or dict(existing_id='',before='',pages='')).items()},
                 draft={name: json_number((draft or {}).get(name,'')) for name in (*editable,'note')},
                 categories=list(categories),choices=list(choices),hold_reason=hold_reason,request_id=str(uuid4()))
    entry['baseline_digest'] = digest({k:v for k,v in entry.items() if k != 'request_id'})
    return check_case(entry)


def machine(entry):
    source = entry['source'] or dict(source_id='',version='',sha256='')
    return [entry['case_id'],source['source_id'],source['version'],source['sha256'],*(['']*8),
            entry['request_id'],'purpose-v1',entry['baseline_digest']]


def make_row(entry):
    check_case(entry)
    row = [''] * WIDTH
    row[:3] = [entry['case_id'],KINDS[entry['kind']][0],entry['original_url']]
    row[6:9] = [entry_hold_label(entry) or '編集中・未登録',entry['draft']['note'],
                '' if entry['hold_reason'] else 'ready:'+entry['request_id']]
    row[81:96] = machine(entry)
    row[98:] = [entry['purpose'],entry['draft'].get('date',''),entry['draft'].get('merchant',''),
                entry['draft'].get('amount',''),entry['draft'].get('category',''),entry['draft'].get('payment',''),
                entry['display']['existing_id'],entry['display']['before'],entry['draft'].get('item',''),
                entry['draft'].get('action',''),entry['display']['pages'],entry['draft'].get('partition',''),
                entry['draft'].get('kind',''),entry_hold_label(entry)]
    if entry['kind']=='legacy_manual':
        for i in range(8):row[9+i*9:18+i*9]=['','','','','','商品','指定なし','採用',False]
        row[3:6]=[entry['draft']['amount'],0,entry['draft']['amount']]
        row[96]='不明'
    if entry['kind']=='pdf_accounting':
        view=json.loads(entry['native_snapshot_json']).get('items_view')
        if view:
            for i in range(LEGACY_ITEMS):row[9+i*9:18+i*9]=deepcopy(view['cells'][i*9:(i+1)*9])
            row[3:6]=[entry['draft']['amount'],sum(view['cells'][i*9+2] for i in range(len(view['item_ids']))),0]
    return row


def snapshot_from_row(row, entry):
    check_case(entry)
    from .receipt_review_layout import WIDTH as COLUMN_WIDTH, PRIOR_WIDTH, expand, item_values, row_capacity
    expanded=type(row) is list and len(row) in (PRIOR_WIDTH,COLUMN_WIDTH)
    if entry['hold_reason']:
        raise StateError('review_purpose_display_only_hold')
    expected = expand(make_row(entry),entry,capacity=row_capacity(row)) if expanded else make_row(entry)
    editable = KINDS[entry['kind']][3]
    inputs_at = {COLUMNS[name] for name in editable} | {7}
    items_kind=entry['kind'] in {'legacy_manual','pdf_accounting'}
    if items_kind:inputs_at |= set(range(9,81))
    if entry['kind']=='legacy_manual':inputs_at.add(96)
    if expanded and items_kind:inputs_at |= set(range(WIDTH,len(row)))
    if (type(row) is not list or len(row) != len(expected) or row[8] != 'register:'+entry['request_id']
            or any(row[n] != expected[n] for n in range(len(expected)) if n not in inputs_at | ({4,5,6,8} if items_kind else {6,8}))
            or any(not (literal(row[n]) or items_kind and
                (n in range(17,81,9) or expanded and n>=WIDTH and (n-WIDTH)%9==8) and type(row[n]) is bool) for n in inputs_at)):
        raise StateError('review_purpose_row_binding_invalid')
    inputs = {name: json_number(row[COLUMNS[name]]) for name in editable}
    inputs['note'] = row[7]
    if items_kind:inputs.update(items=[json_number(v) for v in item_values(row)])
    if entry['kind']=='legacy_manual':inputs['tax_mode']=row[96]
    return dict(schema=SCHEMA,case_id=entry['case_id'],source=deepcopy(entry['source']),
                purpose=entry['purpose'],native_ref=deepcopy(entry['native_ref']),baseline_digest=entry['baseline_digest'],
                input_version=digest(inputs),inputs=inputs)


def validate_snapshot(snapshot, entry):
    """Scope validation only; a native validator must still read its own state."""
    check_case(entry)
    expected = {'schema','case_id','source','purpose','native_ref','baseline_digest','input_version','inputs'}
    names = set(KINDS[entry['kind']][3]) | {'note'}
    manual=entry['kind'] in {'legacy_manual','pdf_accounting'}
    if manual:names.add('items')
    if entry['kind']=='legacy_manual':names.add('tax_mode')
    if (set(snapshot) != expected or entry['hold_reason']
            or any(snapshot.get(k) != entry[k] for k in ('schema','case_id','source','purpose','native_ref','baseline_digest'))
            or type(snapshot.get('inputs')) is not dict or set(snapshot['inputs']) != names
            or any(not literal(v) for k,v in snapshot['inputs'].items() if not (manual and k=='items'))
            or manual and (type(snapshot['inputs']['items']) is not list or len(snapshot['inputs']['items']) not in (LEGACY_ITEMS*9, PRIOR_ITEMS*9, MAX_ITEMS*9)
                or any(not (literal(v) or n%9==8 and type(v) is bool) for n,v in enumerate(snapshot['inputs']['items'])))
            or snapshot['input_version'] != digest(snapshot['inputs'])):
        raise StateError('review_purpose_snapshot_invalid')
    return deepcopy(snapshot['inputs'])


def validate_medical(snapshot, entry, service,*,source_binding=None,plan_timestamps=None):
    """Read-only reuse of the existing fully manual Medical parser/planner."""
    from .receipt_confirmation import ReceiptConfirmation
    from .receipt_validation import validate_receipt_result
    inputs = validate_snapshot(snapshot,entry)
    if entry['kind'] != 'medical' or type(service) is not ReceiptConfirmation:
        raise StateError('review_purpose_native_validator_required')
    old = service.items.get(entry['native_ref']['key'])
    if digest(old) != entry['native_ref']['snapshot_digest'] or old.get('kind') != 'medical' or old.get('status') != 'waiting':
        raise StateError('review_purpose_native_snapshot_changed')
    expected={k:old['source'][k] for k in ('source_id','version','sha256','mime_type')};expected['classification']='medical'
    if source_binding is not None:
        from .receipt_shared_sources import SharedSourceBindings
        if type(source_binding) is not SharedSourceBindings:raise StateError('review_purpose_native_source_changed')
        expected=source_binding.verify_medical(entry['native_ref'],old['source'])['source']
    if expected!=entry['source']:
        raise StateError('review_purpose_native_source_changed')
    service.verify_source(old['source'],old['folder_id'])
    item = deepcopy(old)
    item['inputs'] = [inputs['date'],inputs['merchant'],inputs['amount'],inputs['category'],
                      inputs['payment'],'医療費を確定','',inputs['note']]
    parsed = service._parsed(item)
    if not validate_receipt_result(parsed,service.db.categories())[0]:
        raise StateError('review_purpose_medical_validation_failed')
    plan = service._plan(item,parsed,'',**({'plan_timestamps':plan_timestamps}if plan_timestamps is not None else{}))
    return dict(state='検証済み・未記帳',issues=[],posting_authority=False,financial_write_count=0,
                parsed=parsed.model_dump(),native_plan=plan,native_inputs=item['inputs'])


def make_medical_case(service, key,*,source_binding=None):
    from .receipt_confirmation import ReceiptConfirmation, medical_categories
    if type(service) is not ReceiptConfirmation:
        raise StateError('review_purpose_native_validator_required')
    old = service.items[key]
    if old['kind'] != 'medical' or old['status'] not in {'waiting','pending','superseded'}:
        raise StateError('review_purpose_native_snapshot_changed')
    source = {k:old['source'][k] for k in ('source_id','version','sha256','mime_type')}
    source['classification'] = 'medical'  # Existing manual owner, never AI permission.
    values = old['inputs']
    held='' if old['status']=='waiting' else 'native_pending_unknown_no_retry' if old['status']=='pending' else 'native_source_revision_hold'
    if not held and source_binding is not None:
        from .receipt_shared_sources import SharedSourceBindings
        if type(source_binding) is not SharedSourceBindings:raise StateError('review_purpose_native_source_changed')
        source=source_binding.verify_medical(dict(namespace='receipt_confirmation',key=key,snapshot_digest=digest(old)),old['source'])['source']
    return make_case('medical',key,old,source=None if held else source,hold_reason=held,
        original_url='https://drive.google.com/file/d/'+source['source_id']+'/view',
        draft=dict(zip(('date','merchant','amount','category','payment'),values[:5]),note=values[7]),
        categories=['｜'.join(c) for c in medical_categories(service.db.categories())])


def observe_correction(service, key, *, allow_hold=False):
    from .daily_corrections import DailyCorrections
    from .monthly_projection import ProjectionError
    if type(service) is not DailyCorrections:
        raise StateError('review_purpose_native_validator_required')
    active={rid:r for rid,r in service._requests()['requests'].items()
            if r.get('expense_id')==key and r.get('state') in {'queued','pending'}}
    if active and not allow_hold:raise StateError('review_purpose_native_unknown_no_retry')
    try:_, row = service._read_target(key)
    except ProjectionError as error:
        if str(error) in {'correction_expense_not_found','correction_identity_changed','correction_expense_inactive'}:
            raise StateError('review_purpose_native_snapshot_changed') from None
        raise
    return dict(row=row,catalog_digest=digest(service.store.read('catalog')),active_requests=active)


def make_correction_case(service, expense_id):
    from .projection_refresh import load_catalog
    observed = observe_correction(service,expense_id,allow_hold=True)
    row = observed['row']
    categories = [c.category_id for c in load_catalog(service.store.read('catalog')).categories if c.active]
    return make_case('correction',expense_id,observed,categories=categories,
        hold_reason='native_pending_unknown_no_retry' if observed['active_requests'] else '',
        display=dict(existing_id=expense_id,before=json.dumps(row,ensure_ascii=False,separators=(',',':')),pages=''))


def validate_correction(snapshot, entry, service):
    inputs = validate_snapshot(snapshot,entry)
    if entry['kind'] != 'correction' or digest(observe_correction(service,entry['native_ref']['key'])) != entry['native_ref']['snapshot_digest']:
        raise StateError('review_purpose_native_snapshot_changed')
    changes = {('category_id' if k == 'category' else k):v for k,v in inputs.items() if k != 'note' and v != ''}
    proposed = service.preview(entry['native_ref']['key'],changes)
    return dict(state='検証済み・未記帳',issues=[],posting_authority=False,financial_write_count=0,native_proposal=proposed)


def observe_money(service, key, choices, *, allow_hold=False):
    from .amazon_money_review import MoneyReviews, ACTIONS
    if type(service) is not MoneyReviews or type(choices) is not dict or not choices:
        raise StateError('review_purpose_native_validator_required')
    for label, option in choices.items():
        if (type(label) is not str or not label or len(label) > 500 or type(option) is not dict
                or set(option) != {'action','related_id','expense_ids'} or option['action'] not in ACTIONS.values()
                or type(option['related_id']) is not str or type(option['expense_ids']) is not list
                or any(type(i) is not str for i in option['expense_ids'])):
            raise StateError('review_purpose_money_choice_invalid')
    if key.startswith('MN-'):
        from .amazon_money_notices import read_notices
        document = read_notices(service.store)
        old = document['notices'].get(key)
    elif key.startswith('RQ-'):
        from .daily_request_review import parts, requests
        kind, token = parts(key)
        document = service.store.read(kind)
        old = requests(service.store,kind).get(token)
    else:
        document = service.writer._book()
        old = document['records'].get(key)
    if old is None:
        raise StateError('review_purpose_native_snapshot_changed')
    active={rid:r for rid,r in service.read()['requests'].items()
            if r.get('money_id')==key and r.get('state') in {'queued','pending'}}
    if (active or old.get('state') in {'pending','claimed','partial_unknown','executing'}) and not allow_hold:
        raise StateError('review_purpose_native_unknown_no_retry')
    targets = {i for o in choices.values() for i in o['expense_ids']}
    rows = service.writer.ledger.find('支出明細',13,targets) if targets else {}
    return dict(record=deepcopy(old),document_digest=digest(document),choice_map=deepcopy(choices),target_rows=rows,active_requests=active)


def make_money_case(service, key, choices):
    observed = observe_money(service,key,choices,allow_hold=True)
    native = observed['record']
    return make_case('money',key,observed,choices=list(choices),original_url=native.get('original_url',''),
        hold_reason='native_pending_unknown_no_retry' if observed['active_requests'] or native.get('state') in {'pending','claimed','partial_unknown','executing'} else '',
        display=dict(existing_id=key,before=json.dumps(native,ensure_ascii=False,separators=(',',':')),pages=''))


def validate_money(snapshot, entry, service):
    inputs = validate_snapshot(snapshot,entry)
    if entry['kind'] != 'money' or inputs['action'] not in entry['choices']:
        raise StateError('review_purpose_money_choice_invalid')
    choices = json.loads(entry['native_snapshot_json'])['choice_map']
    key = entry['native_ref']['key']
    if digest(observe_money(service,key,choices)) != entry['native_ref']['snapshot_digest']:
        raise StateError('review_purpose_native_snapshot_changed')
    option = choices[inputs['action']]
    proposed = service.prepare('REQ-'+entry['request_id'].replace('-',''),key,option['action'],
        related_id=option['related_id'],expense_ids=option['expense_ids'],form_digest=snapshot['input_version'],preview=True)
    if digest(observe_money(service,key,choices)) != entry['native_ref']['snapshot_digest']:
        raise StateError('review_purpose_native_snapshot_changed')
    return dict(state='検証済み・未記帳',issues=[],posting_authority=False,financial_write_count=0,native_proposal=proposed)
