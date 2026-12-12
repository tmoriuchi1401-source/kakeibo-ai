"""Exact existing-purchase connection; reuse the confirmation planner/writer.

This selects no new spending and grants no write authority. Missing ownership,
ambiguous matches and previously linked receipts retain the duplicate hold.
"""
from copy import deepcopy
import re

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_plan.planning import check_duplicates, table_rows
from .receipt_plan.posting import read_ledger
from .receipt_reimport import _date, _money
from .utils import normalize_store

MODE = 'receipt-existing-purchase-link-v1'


def existing_purchase(db, parsed, *, receipt_import_id=''):
    from .auto_expense import PAYMENT_SOURCES, _combined_text, _explicit_transfer, _refund_or_cancellation
    from .reconciliation import merchants_match, parse_import_rows, parse_store_aliases
    # Generic card/QR labels, blank payment and cash never imply a provider.
    methods = {normalize_store(label): provider for provider in PAYMENT_SOURCES
               for label in (provider, provider + '支払')}
    provider = methods.get(normalize_store(parsed.payment_method))
    raw = table_rows(db, '取込データ')
    candidates = [tx for tx in parse_import_rows(raw) if tx.source in PAYMENT_SOURCES
                  and _date(tx.row[4]) == parsed.date and _money(tx.row[6]) == parsed.total]
    if not candidates:
        return None
    aliases = parse_store_aliases(db.get("'店舗'!A2:C"))
    candidates = [tx for tx in candidates if merchants_match(tx.merchant, parsed.merchant, aliases)
                  and not _explicit_transfer(_combined_text(tx))
                  and not _refund_or_cancellation(tx, _combined_text(tx))]
    if not candidates:
        return None
    if provider is None or any(tx.source != provider for tx in candidates):
        # A matching unposted import is also a hold: never fall through to a
        # new expense just because a generic payment label has no owner yet.
        raise StateError('receipt_purchase_link_payment_review_required')
    if len(candidates) != 1:
        raise StateError('receipt_purchase_link_ambiguous')
    tx = candidates[0]
    expenses = [r for r in table_rows(db, '支出明細') if r and r[0] == tx.target_id]
    if (tx.status != 'auto_expense' or not tx.target_id or len(expenses) != 1
            or len([r for r in raw if r and r[0] == tx.import_id]) != 1):
        raise StateError('receipt_purchase_link_owner_required')
    row = expenses[0]
    if len(row)!=13:raise StateError('receipt_purchase_link_owner_required')
    kinds={normalize_store(provider)}
    kind_matches=normalize_store(row[7])in kinds and normalize_store(tx.row[7])in kinds
    if provider=='au PAYカード':
        from .auto_expense import expense_id
        if not re.fullmatch(r'aupaycard-mail:[0-9a-f]{24}:\d{3}',tx.import_id) or row[0]!=expense_id(tx.import_id):
            raise StateError('receipt_purchase_link_owner_required')
        kinds.add(normalize_store('通常払い'))
        kind_matches=row[7]==tx.row[7]and normalize_store(row[7])in kinds
    if (len(row) != 13 or row[12] != 'active' or row[9] or row[10] != tx.import_id
            or row[8] != provider or not kind_matches
            or _date(row[1]) != parsed.date or _money(row[4]) != parsed.total
            or not merchants_match(row[2], parsed.merchant, aliases)):
        raise StateError('receipt_purchase_link_owner_required')
    # One native payment cannot acquire several receipt owners.
    if any(len(r) > 9 and r[2] == 'receipt' and r[9] == row[0] and r[0] != receipt_import_id for r in raw):
        raise StateError('receipt_purchase_link_already_owned')
    return dict(expense_row=deepcopy(row), import_row=deepcopy(tx.row))


def check(db, source, parsed):
    payment = existing_purchase(db, parsed)
    check_duplicates(db, source['source_id'], parsed,
                     linked_expense_id=payment['expense_row'][0] if payment else '')
    return payment


def prepare(db, readers, parsed, source, payment, *, stamp,receipt_uri=None):
    from .receipt_legacy_posting import ConfirmationView, planner
    from .receipt_reimport_production import target_snapshot
    service = planner(ConfirmationView(db, readers))
    before = target_snapshot(service.tables(), source['source_id'])
    if any(before.values()):
        raise StateError('receipt_purchase_link_source_owned')
    try:
        rows = service._plan(dict(kind='normal', source=source, before=before),
                             parsed, payment['expense_row'][0])
    except ValueError:
        raise StateError('receipt_purchase_link_review_required') from None
    # Reuse the row shape without claiming an automatic match was human input.
    rows[0][1][7], rows[1][1][1] = stamp, stamp
    rows[0][1][8] = rows[1][1][11] = '既存購入照合（' + MODE + '）'
    result = dict(mode=MODE, rows=rows,
                  steps=[dict(title=title, row=row, mode='append') for title, row in rows],
                  source=deepcopy(source), parsed=parsed.model_dump(), payment=payment,
                  categories=db.categories(), stamp=stamp, before_ledger_digest=digest(read_ledger(readers)))
    if receipt_uri is not None:
        import re
        if type(receipt_uri)is not str or not re.fullmatch(r'https://drive\.google\.com/file/d/[A-Za-z0-9_-]{10,150}/view#page=[1-9][0-9]*',receipt_uri):
            raise StateError('receipt_purchase_link_source_uri_invalid')
        rows[0][1][5]=receipt_uri;result['receipt_uri']=receipt_uri
    result['digest'] = digest(result)
    return result
