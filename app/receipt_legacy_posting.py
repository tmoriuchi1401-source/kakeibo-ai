"""Scope the existing confirmation planner/writer to one migrated receipt.

No credential, authority or dispatch is created here. The hosted caller still
needs its native production authority, durable intent and fresh registration.
The ordinary append-only duplicate guard remains unchanged. Legacy writes use
ReceiptConfirmation's existing update/append body, with exact prefix/global
readback around every mutation. Unknown outcomes never permit gap filling.
"""
from copy import deepcopy
from types import SimpleNamespace

from .drive_run_state import StateError
from .models import ReceiptResult
from .page_receipt_model import digest
from .receipt_confirmation import ReceiptConfirmation, same_row
from .receipt_reimport import _date, _money
from .receipt_reimport_production import target_snapshot
from .receipt_review_cases import check_case, source_identity
from .receipt_review_snapshot import candidate_rows, _same_row
from .receipt_plan.posting import read_ledger
from .sheets import HEADERS
from .review_pipeline import is_reviewable_status
from .utils import canonical_hash

SCHEMA = 'receipt-legacy-confirmation-v1'
TABLES = {'receipt_rows': 'レシート', 'import_rows': '取込データ',
          'expense_rows': '支出明細', 'review_rows': '要確認'}


def check_existing_payment(value, imported):
    """An explicit owner decision about an exact existing PayPay payment.

    This authorizes no financial write. Never infer the decision from amount,
    store similarity or the editable Sheet alone.
    """
    try:
        if (set(value)!={'owner_same_payment','expense_row','import_row','decision_reference'}
                or value['owner_same_payment'] is not True or type(value['decision_reference']) is not str
                or not 1<=len(value['decision_reference'])<=1000):raise ValueError()
        expense,payment=value['expense_row'],value['import_row']
        if (len(expense)!=13 or len(payment)!=12 or not expense[0] or not payment[0]
                or expense[12]!='active' or expense[9] or expense[10]!=payment[0] or payment[9]!=expense[0]
                or expense[8]!=payment[2] or payment[2]!='PayPay' or not payment[0].startswith('paypay:')
                or expense[7]!=payment[7] or _money(expense[4])!=_money(payment[6]) or _money(payment[6])!=_money(imported[6])
                or not _date(payment[4]) or _date(expense[1])!=_date(payment[4]) or _date(imported[4])!=_date(payment[4])):
            raise ValueError()
    except (KeyError,TypeError,IndexError,ValueError):
        raise StateError('manual_existing_payment_evidence_invalid') from None
    return value


def current_existing_payment(tables, proof):
    value=proof['evidence'].get('verified_existing_payment')
    if value is None:return ''
    check_existing_payment(value,proof['before']['import_rows'][0])
    expenses=[r for r in tables['expense_rows'] if r and r[0]==value['expense_row'][0]]
    imports=[r for r in tables['import_rows'] if r and r[0]==value['import_row'][0]]
    if expenses!=[value['expense_row']] or imports!=[value['import_row']]:
        raise StateError('review_purpose_native_snapshot_changed')
    return value['expense_row'][0]


def check_manual_evidence(proof):
    """Validate old ledger binding without claiming historical AI recovery."""
    import re
    try:
        if set(proof)!={'evidence','evidence_digest','before'} or proof['evidence_digest']!=digest(proof['evidence']):raise ValueError()
        e,b=proof['evidence'],proof['before']
        if (set(b)!=set(TABLES) or len(b['receipt_rows'])!=1 or len(b['import_rows'])!=1
                or len(b['review_rows'])!=1 or b['expense_rows'] or e.get('analysis') is not None or e['candidate_rows']
                or literal_rows(e['import_rows'],12)!=literal_rows(b['import_rows'],12)
                or literal_rows([e['review_row']],22)!=literal_rows(b['review_rows'],22)):raise ValueError()
        r,i,v=b['receipt_rows'][0],b['import_rows'][0],b['review_rows'][0]
        if 'verified_existing_payment' in e:check_existing_payment(e['verified_existing_payment'],i)
        current=e['current_source'];sid=i[3]
        classification=current['classification']
        if classification=='sensitive_unknown':classification='unknown'
        source={k:current[k] for k in ('source_id','version','sha256','mime_type')}
        source['classification']=classification
        if (set(current)!={'source_id','version','sha256','mime_type','classification','transaction_kind'}
                or current['transaction_kind']!='purchase' or source['source_id']!=sid
                or classification not in {'normal','medical','unknown'}
                or not re.fullmatch('[A-Za-z0-9_-]{10,150}',sid)
                or not re.fullmatch('[1-9][0-9]*',source['version'])
                or not re.fullmatch('[a-f0-9]{64}',source['sha256'])
                or source['mime_type'] not in {'image/png','image/jpeg','image/heic','image/heif'}
                or len(i)!=12 or i[0]!='receipt:'+sid or i[2]!='receipt' or i[9] not in ('',None)
                or not re.fullmatch('[a-f0-9]{64}',i[10]) or not is_reviewable_status(str(i[8]))
                or len(r)!=9 or r[0]!='R-'+sid or _date(r[1])!=_date(i[4]) or r[2]!=i[5]
                or _money(r[3])!=_money(i[6]) or r[4]!=i[7]
                or len(v)<17 or v[0]!=i[0] or v[3]!='receipt' or _date(v[2])!=_date(i[4])
                or v[4]!=i[5] or _money(v[5])!=_money(i[6]) or not is_reviewable_status(str(v[8]))
                or any(found!=sid for found in re.findall(r'https://drive\.google\.com/file/d/([A-Za-z0-9_-]+)',str(v[6])))):
            raise ValueError()
        return source
    except (KeyError,ValueError,TypeError,IndexError,AttributeError):
        raise StateError('manual_legacy_evidence_invalid') from None


def _manual_printed_tax(entry, inputs, cells):
    """Read an explicit operator statement from the already-frozen input memo.

    This is neither recovered analysis nor original/owner/posting authority.
    Only a full eight-product, single-category manual draft can use this
    overflow for one printed external-tax line. Never infer tax from a gap,
    distribute it over products, or reinterpret vouchers/discounts here.
    """
    import re
    note = inputs['note']
    if '原本の外税' not in note:
        return
    clauses = re.findall(r'原本の外税[^。\n]*', note)
    match = re.fullmatch(
        r'原本の外税：税抜([1-9][0-9]{0,7})円／税率(8|10)%／税額([1-9][0-9]{0,7})円／税込([1-9][0-9]{0,7})円',
        clauses[0]) if len(clauses) == 1 else None
    if (match is None or inputs['kind'] != '一般（非医療）' or inputs['tax_mode'] != '税別'
            or len(cells) != 8 or any(c['kind'] != 'product' or c['target'] not in {'', '指定なし'}
                or type(c['amount']) is not int or c['amount'] <= 0 for c in cells)
            or len({tuple(c['category']) for c in cells}) != 1):
        raise ValueError('manual_printed_tax_validation_required')
    net, rate, tax, gross = map(int, match.groups())
    if (sum(c['amount'] for c in cells) != net or net * rate // 100 != tax
            or net + tax != gross or type(inputs['amount']) is not int or gross != inputs['amount']):
        raise ValueError('manual_printed_tax_validation_required')
    cells.append(dict(_item_id='new:'+digest([entry['case_id'], 'printed-tax', note])[:24],
        _binding=digest([entry['case_id'], entry['source']]), name=f'原本の外税（{rate}%）',
        quantity=1, amount=tax, category=list(cells[0]['category']), kind='tax',
        target='', mode='採用', confirmed=True, slot=9))


def manual_plan(entry, inputs, db, readers):
    """Reuse item allocation/receipt validation and native confirmation planner."""
    import json
    from dataclasses import replace
    from .receipt_item_correction_plan import preview_item_corrections
    from .receipt_sheet_cells import operations_from_cells
    from .reconciliation import parse_import_rows
    from .receipt_confirmation import medical_categories
    from .receipt_validation import validate_receipt_result
    proof=json.loads(entry['native_snapshot_json'])
    if check_manual_evidence(proof)!=entry['source']:raise StateError('manual_legacy_evidence_invalid')
    kind=inputs['kind']
    if kind not in {'一般（非医療）','医療'} or entry['source']['classification']=='medical' and kind!='医療':
        raise ValueError('manual_privacy_judgment_required')
    if inputs['tax_mode'] not in {'税込','税別','不明'}:raise ValueError('manual_tax_mode_invalid')
    old=proof['before']['import_rows'][0]
    modified=deepcopy(old);modified[4:8]=[inputs['date'],inputs['merchant'],inputs['amount'],inputs['payment']]
    tx=replace(parse_import_rows([modified])[0],status='要確認')
    categories=db.categories()
    allowed=set(map(tuple,categories)) & {tuple(c.split('｜')) for c in entry['categories']}
    if kind=='医療':allowed &= set(map(tuple,medical_categories(categories)))
    cells=[]
    from .receipt_review_layout import MAX_ITEMS, LEGACY_ITEMS
    capacity=len(inputs['items'])//9
    if len(inputs['items']) not in (LEGACY_ITEMS*9,MAX_ITEMS*9):raise ValueError('manual_item_capacity_exceeded')
    for n in range(capacity):
        name,qty,amount,major,minor,item_kind,target,mode,_=inputs['items'][n*9:n*9+9]
        if item_kind not in {'商品','外税','値引き'} or mode not in {'採用','除外'} or target not in {'','指定なし',*[f'商品{k}' for k in range(1,capacity+1)]}:
            raise ValueError('manual_item_controls_invalid')
        if mode=='除外':continue  # Retained in frozen input; no invented original/remove operation.
        if name==qty==amount=='':
            if major or minor or item_kind!='商品' or target not in {'','指定なし'}:raise ValueError('manual_empty_item_invalid')
            continue
        cells.append(dict(_item_id='new:'+digest([entry['case_id'],n])[:24],_binding=digest([entry['case_id'],entry['source']]),
            name=name,quantity=qty,amount=amount,category=[major,minor],kind={'商品':'product','外税':'tax','値引き':'discount'}[item_kind],
            target=target,mode=mode,confirmed=True,slot=n+1))
    _manual_printed_tax(entry, inputs, cells)
    # Resolve the existing 商品N dropdown by original UI slot, including gaps/exclusions.
    slot_positions={c['slot']:n+1 for n,c in enumerate(cells)}
    for cell in cells:
        target=cell['target']
        if target not in {'','指定なし'}:
            wanted=int(target[2:]);match=slot_positions.get(wanted)
            if match is None:raise ValueError('manual_adjustment_target_invalid')
            cell['target']=match
        else:cell['target']=''
        cell.pop('slot')
    operations=operations_from_cells(dict(case_id=entry['case_id'],source=entry['source'],items=cells),[],allowed)
    plan=preview_item_corrections(tx,[],operations,allowed,total_confirmed=True,general_review=True,manual_entry=True)
    if plan['issues'] or inputs['tax_mode']=='税込' and any(i['kind']=='tax' for i in plan['items']):
        raise ValueError('manual_item_validation_required')
    from .models import ReceiptItem
    parsed=ReceiptResult(date=inputs['date'],merchant=inputs['merchant'],total=inputs['amount'],payment_method=inputs['payment'],
        items=[ReceiptItem(name=i['name'],quantity=i['quantity'],amount=i['amount'],major_category=i['category'][0],minor_category=i['category'][1]) for i in plan['items']])
    if not validate_receipt_result(parsed,allowed)[0]:raise ValueError('manual_receipt_validation_required')
    service=planner(ConfirmationView(db,readers));tables=service.tables();current=target_snapshot(tables,entry['source']['source_id'])
    if current!=proof['before']:raise StateError('review_purpose_native_snapshot_changed')
    from .receipt_confirmation import ReceiptDuplicateReview
    duplicates=[];native=None;linked=current_existing_payment(tables,proof)
    payment=proof['evidence'].get('verified_existing_payment')
    if payment:
        import unicodedata
        name=lambda text:''.join(unicodedata.normalize('NFKC',str(text)).split())
        if (_date(inputs['date'])!=_date(payment['import_row'][4]) or inputs['amount']!=_money(payment['import_row'][6])
                or inputs['payment'] not in {'PayPay',payment['import_row'][7]}
                or len(name(inputs['merchant']))<3 or not name(payment['import_row'][5]).endswith(name(inputs['merchant']))):
            raise ValueError('manual_existing_payment_input_changed')
    try:
        native=service._plan(dict(kind='medical' if kind=='医療' else 'normal',source=entry['source'],before=current),parsed,linked,
            protected_review_rows=current['review_rows'],manual_legacy_evidence=proof if kind=='医療' else None)
    except ReceiptDuplicateReview as error:
        duplicates=list(error.expense_ids)
    return dict(state='保留' if duplicates else '検証済み・未記帳',issues=['existing_receipt_duplicate'] if duplicates else [],
        posting_authority=False,financial_write_count=0,duplicate_expense_ids=duplicates,
        parsed=parsed.model_dump(),native_plan=native,manual_kind=kind,manual_snapshot_digest=digest(inputs),
        historical_analysis_hash=old[10],evidence_digest=proof['evidence_digest'])


def literal_rows(rows, width):
    # Google range reads and connector snapshots encode blank cells differently.
    # Preserve the raw evidence separately; normalize only blank comparison.
    return [[('' if x is None else x) for x in list(row[:width])]
            + [''] * max(0, width - len(row)) for row in rows]


def context(case, before):
    """Bind a prepared, unregistered case to exact existing native target rows."""
    if (case.get('state') != 'prepared' or case.get('reasons') or case.get('entry') is None
            or case.get('evidence_digest') != digest(case['evidence'])):
        raise StateError('receipt_legacy_prepared_evidence_required')
    from .receipt_review_migration import draft_row
    if (case.get('legacy_id') != case['entry']['case_id']
            or case.get('row') != draft_row(case['entry'], case['evidence'])):
        raise StateError('receipt_legacy_draft_changed')
    value = dict(schema=SCHEMA, source=deepcopy(case['entry']['source']), before=deepcopy(before),
                 evidence=deepcopy(case['evidence']), entry=deepcopy(case['entry']))
    validate_context(value, value['source'])
    return value


def validate_context(value, source):
    try:
        source_identity(source)
        if (set(value) != {'schema', 'source', 'before', 'evidence', 'entry'}
                or value['schema'] != SCHEMA or value['source'] != source
                or set(value['before']) != set(TABLES)):
            raise ValueError()
        before, evidence = value['before'], value['evidence']
        sid, iid = source['source_id'], 'receipt:' + source['source_id']
        if (len(before['receipt_rows']) != 1 or len(before['import_rows']) != 1
                or len(before['review_rows']) != 1 or before['expense_rows']
                or before['receipt_rows'][0][0] != 'R-' + sid
                or literal_rows(evidence['import_rows'], 12) != literal_rows(before['import_rows'], 12)
                or literal_rows(before['review_rows'], 22) != literal_rows([evidence['review_row']], 22)
                or evidence['analysis']['source'] != source or evidence['current_source'] != source):
            raise ValueError()
        imported = before['import_rows'][0]
        parsed = ReceiptResult.model_validate(evidence['analysis']['parsed'])
        if (imported[0] != iid or imported[2:4] != ['receipt', sid]
                or not is_reviewable_status(str(imported[8])) or imported[9] not in ('', None)
                or canonical_hash(evidence['analysis']['parsed']) != imported[10]
                or parsed.transaction_kind != 'purchase' or parsed.date != _date(imported[4])
                or parsed.total != _money(imported[6]) or parsed.merchant != imported[5]
                or parsed.payment_method != imported[7]):
            raise ValueError()
        expected = candidate_rows(iid, imported[10], parsed)
        candidates = evidence['candidate_rows']
        if len(expected) != len(candidates) or any(not _same_row(a, b) for a, b in zip(candidates, expected)):
            raise ValueError()
        original = value['entry']
        check_case(original)
        if (original['source'] != source or original['import_row'] != evidence['import_rows'][0]
                or len(original['candidate_rows']) != len(candidates)
                or any(not _same_row(a, b) for a, b in zip(original['candidate_rows'], candidates))):
            raise ValueError()
        receipt = before['receipt_rows'][0]
        if (len(receipt) != 9 or _date(receipt[1]) != parsed.date or receipt[2] != parsed.merchant
                or _money(receipt[3]) != parsed.total or receipt[4] != parsed.payment_method):
            raise ValueError()
        review = before['review_rows'][0]
        if (review[0] != iid or review[3] != 'receipt' or _date(review[2]) != parsed.date
                or review[4] != parsed.merchant or _money(review[5]) != parsed.total
                or not is_reviewable_status(str(review[8]))):
            raise ValueError()
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise StateError('receipt_legacy_evidence_invalid') from None
    return value


class ConfirmationView:
    """Read facade over existing accounting columns plus preserved review rows."""
    def __init__(self, db, readers): self.db, self.readers = db, readers
    def categories(self): return self.db.categories()
    def get(self, region):
        title = region.split('!')[0].strip("'")
        width = len(HEADERS[title]) if title in {'レシート', '支出明細', '取込データ'} else 22
        if title == '要確認':
            rows = self.readers.sheet_rows("'要確認'!A2:V10000", render='FORMULA')
        else:
            right = {'レシート': 'I', '支出明細': 'M', '取込データ': 'L'}[title]
            rows = self.db.get_raw("'" + title + "'!A2:" + right)
        return [list(row[:width]) + [''] * max(0, width - len(row)) for row in rows]


def planner(db):
    # Only the outer hosted receipt store owns durable intent/completion. The
    # unchanged confirmation writer's final save is a local projection of it.
    store = SimpleNamespace(value={'confirmation_items': {}})
    store.save = lambda value: setattr(store, 'value', deepcopy(value))
    return ReceiptConfirmation(store, db, lambda *_: None)


def checked_plan(db, readers, parsed, source, legacy):
    validate_context(legacy, source)
    original = legacy['before']['import_rows'][0]
    if (parsed.date != _date(original[4]) or parsed.merchant != original[5]
            or parsed.total != _money(original[6]) or parsed.payment_method != original[7]):
        raise StateError('receipt_legacy_header_changed')
    service = planner(ConfirmationView(db, readers))
    current = target_snapshot(service.tables(), source['source_id'])
    if current != legacy['before']:
        raise StateError('receipt_legacy_target_changed')
    item = dict(kind='normal', source=source, before=deepcopy(current))
    return service._plan(item, parsed, '', protected_review_rows=current['review_rows'])


def requires_review(db, readers, parsed, source, legacy):
    # Native duplicate checks are kept: only this one existing receipt/import
    # pair is handled by the existing update contract rather than new append.
    try:
        checked_plan(db, readers, parsed, source, legacy)
        return False
    except ValueError:
        return True


def verify_review(db, readers, legacy):
    rows = ConfirmationView(db, readers).get("'要確認'!A2:V")
    own = [r for r in rows if r and r[0] == legacy['before']['import_rows'][0][0]]
    if own != legacy['before']['review_rows']:
        raise StateError('receipt_legacy_review_changed')


def prepare(db, readers, parsed, source, legacy, *, stamp):
    # Exact historical judgments are retained as provenance. They are not the
    # new registration, and are never cleared to trick the old planner.
    try:
        rows = checked_plan(db, readers, parsed, source, legacy)
    except ValueError:
        raise StateError('receipt_legacy_native_review_required') from None
    return _prepare_rows(db, readers, parsed, source, legacy, rows, stamp=stamp)


def prepare_manual(db, readers, entry, snapshot, *, stamp):
    """Prepare the same native writer from a verified frozen manual request.

    This grants no posting permission and consumes no registration. The outer
    owner must retain the request and reserve its exact financial intent before
    NativeReceiptWriter.apply. Historical analysis is kept as evidence, never
    substituted for this separately validated owner input.
    """
    from . import receipt_review_purposes as purposes
    from .models import ReceiptResult
    import json
    purposes.check_case(entry)
    if entry['kind'] != 'legacy_manual' or entry['hold_reason']:
        raise StateError('receipt_manual_native_case_required')
    inputs = purposes.validate_snapshot(snapshot, entry)
    try:
        validated = manual_plan(entry, inputs, db, readers)
    except ValueError:
        raise StateError('receipt_legacy_native_review_required') from None
    if validated['state'] != '検証済み・未記帳' or validated['issues'] or validated['native_plan'] is None:
        raise StateError('receipt_legacy_native_review_required')
    proof = json.loads(entry['native_snapshot_json'])
    result = _prepare_rows(db, readers, ReceiptResult.model_validate(validated['parsed']),
                           entry['source'], proof, validated['native_plan'], stamp=stamp)
    result.update(manual_entry=deepcopy(entry), manual_snapshot=deepcopy(snapshot))
    result['digest'] = digest({k: v for k, v in result.items() if k != 'digest'})
    return result


def _prepare_rows(db, readers, parsed, source, legacy, rows, *, stamp):
    """Share the exact update/append scope and full-ledger reconciliation."""
    categories = db.categories()
    before = read_ledger(readers)
    steps = []
    for title, expected in rows:
        found = [(n, old) for n, old in enumerate(before[0][title][1:], 1) if old and old[0] == expected[0]]
        if len(found) > 1:
            raise StateError('receipt_legacy_duplicate_identity')
        if found:
            n, old = found[0]
            old_formula = before[1][title][n]
            if title == '支出明細' or any(isinstance(x, str) and x.startswith('=') for x in old_formula):
                raise StateError('receipt_legacy_existing_row_protected')
            if not same_row(title, old, expected):
                steps.append(dict(title=title, row=expected, index=n, old=old, old_formula=old_formula, mode='update'))
        else:
            if title != '支出明細':
                raise StateError('receipt_legacy_existing_header_required')
            steps.append(dict(title=title, row=expected, mode='append'))
    result = dict(mode=SCHEMA, rows=rows, steps=steps, source=deepcopy(source), parsed=parsed.model_dump(),
                  legacy=deepcopy(legacy), categories=categories, stamp=stamp,
                  before_ledger_digest=digest(before))
    result['digest'] = digest(result)
    return result


def outcome(readers, plan, *, completed=None):
    """Restore only exact planned changes, then compare every old value/formula."""
    data, formulas = read_ledger(readers)
    clean, clean_f = deepcopy(data), deepcopy(formulas)
    done = []
    for step in plan['steps']:
        title, expected = step['title'], step['row']
        matches = [(n, r) for n, r in enumerate(data[title][1:], 1) if r and r[0] == expected[0]]
        fmatches = [(n, r) for n, r in enumerate(formulas[title][1:], 1) if r and r[0] == expected[0]]
        pad = lambda row: list(row) + [''] * max(0, len(HEADERS[title]) - len(row))
        is_new = (len(matches) == len(fmatches) == 1 and matches[0][0] == fmatches[0][0]
                  and pad(matches[0][1]) == pad(expected) == pad(fmatches[0][1]))
        if step['mode'] == 'update':
            if (len(matches) != 1 or len(fmatches) != 1 or matches[0][0] != step['index']
                    or fmatches[0][0] != step['index']):
                raise StateError('receipt_legacy_readback_conflict')
            is_old = matches[0][1] == step['old'] and fmatches[0][1] == step['old_formula']
            if not is_new and not is_old:
                raise StateError('receipt_legacy_readback_conflict')
            if is_new:
                clean[title][step['index']] = deepcopy(step['old'])
                clean_f[title][step['index']] = deepcopy(step['old_formula'])
        else:
            if not is_new and (matches or fmatches):
                raise StateError('receipt_legacy_readback_conflict')
            if is_new:
                clean[title] = [r for r in clean[title] if not r or r[0] != expected[0]]
                clean_f[title] = [r for r in clean_f[title] if not r or r[0] != expected[0]]
        done.append(is_new)
    if digest([clean, clean_f]) != plan['before_ledger_digest']:
        raise StateError('receipt_legacy_unrelated_ledger_changed')
    if completed is not None and done != [True] * completed + [False] * (len(done) - completed):
        raise StateError('receipt_legacy_prefix_changed')
    state = 'written' if done and all(done) else 'not_written' if not any(done) else 'partial'
    return state, digest([data, formulas])


def apply(db, readers, plan, *, before_change):
    class ScopedConfirmation(ConfirmationView):
        offset = 0
        def mutate(self, title, row, mode, number=None):
            if self.offset >= len(plan['steps']):
                raise StateError('receipt_legacy_writer_scope')
            step = plan['steps'][self.offset]
            if (title != step['title'] or mode != step['mode'] or row != step['row']
                    or mode == 'update' and number != step['index'] + 1):
                raise StateError('receipt_legacy_writer_scope')
            before_change()
            outcome(readers, plan, completed=self.offset)
            if mode == 'update': self.db.update_row_raw(title, number, row)
            else: self.db.append_raw(title, [row])
            self.offset += 1
        def update_row_raw(self, title, number, row): self.mutate(title, row, 'update', number)
        def append_raw(self, title, rows):
            if len(rows) != 1: raise StateError('receipt_legacy_writer_scope')
            self.mutate(title, rows[0], 'append')
    scoped = ScopedConfirmation(db, readers)
    item = dict(kind='normal', status='pending', source=plan['source'], plan=deepcopy(plan['rows']))
    planner(scoped)._write_accounting_plan('legacy-native', item)
    return outcome(readers, plan)
