"""Printed settlement facts, never a balancing adjustment or payment guess.

Local exact-unit text is transient. Only the bounded amounts and evidence
digest survive. A voucher is ambiguous unless its discount/tender purpose is
explicit; earned points and prepaid-card payments are not negative expenses.
"""
from copy import deepcopy
from dataclasses import dataclass
import re
import unicodedata

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_plan.models import ReceiptItem, ReceiptResult


@dataclass(frozen=True)
class SettlementFacts:
    net: int
    gross: int
    tax: int
    payable: int
    method: str
    evidence_digest: str
    voucher_decision: str | None = None


def _text(text):
    return unicodedata.normalize('NFKC', text).replace('￥', '¥')


def _amount(text, label):
    """Require one unambiguous anchored line; numbers in counts/rates ignored."""
    amounts = []
    for line in _text(text).splitlines():
        if not re.match(r'^\s*(?:'+label+r')', line):
            continue
        match = re.search(r'([-−▲△]?[0-9][0-9,]*)\s*円?\s*$', line)
        if match:
            amounts.append(int(re.sub('[−▲△]', '-', match[1]).replace(',', '')))
    return amounts[0] if len(amounts) == 1 else None


def _price_discount(text):
    """One complete price-discount line, never a prefix of a voucher label."""
    label=r'(?:買物袋持参割|値引き?|割引)'
    lines=[line for line in _text(text).splitlines() if re.match(r'\s*'+label,line)]
    if len(lines)!=1:return None
    match=re.fullmatch(r'\s*'+label+r'\s*¥?\s*([-−▲△][0-9][0-9,]*)\s*円?\s*',lines[0])
    return int(re.sub('[−▲△]','-',match[1]).replace(',','')) if match else None


def _single_total_line(text):
    """One complete printed monetary total, excluding counts and partial labels."""
    lines=_text(text).splitlines()
    candidates=[(index,line)for index,line in enumerate(lines)
                if re.match(r'^\s*合計(?:\s|¥|[:：]|[0-9]|$)',line)]
    if len(candidates)!=1:return None
    index,line=candidates[0]
    match=re.fullmatch(r'\s*合計\s*¥?\s*([0-9][0-9,]*)\s*円?\s*',line)
    return (index,int(match[1].replace(',','')))if match else None


def voucher_kind(text):
    normalized = _text(text)
    # A future-action advertisement is not a redeemed monetary instrument.
    # Strip this complete line only; never erase a priced/use/tender line.
    normalized = re.sub(r'(?im)^\s*(?:検索して\s*)?クーポンをGETしよう[!。 \t]*$', '', normalized)
    if re.search(r'(ポイント利用|ポイントお買物券|ポイント券|お買物券|商品券|ギフト券|クーポン)', normalized):
        # Product wording alone cannot establish a monetary instrument's origin.
        return 'unresolved'
    return 'none'


COUPON_ADVERTISEMENT_NOTE = '原本の券利用：なし（広告のみ）'


def confirmed_advertisement(record, current, *, confirmed):
    """A registered full-item confirmation, never a bare memo or AI decision.

    Positive-only rows retain the unchanged-input rule. An explicit unchanged
    price discount may accompany a bound product-name/amount correction;
    vouchers, tenders, changed discount/tax names and unbalanced totals stay held.
    """
    original = record['legacy']['parsed']
    if (not confirmed or current['action'] != '記帳する'
            or 'review_evidence' in record and current.get('structure_confirmation') != '確認済み'
            or current['memo'].splitlines().count(COUPON_ADVERTISEMENT_NOTE) != 1
            or voucher_kind('\n'.join(v for v in current['memo'].splitlines() if v != COUPON_ADVERTISEMENT_NOTE)) != 'none'
            or any(voucher_kind(i['name'])!='none' for i in current['items'])
            or original['transaction_kind'] != 'purchase'
            or any(voucher_kind(v) != 'none' for v in [original['payment_method'], original['note'],
                *(i['name'] for i in original['items'])])):
        return False
    unchanged = (len(current['items']) == len(record['items'])
        and 'review_evidence' in record
        and all(i['kind'] in {'product', 'tax'} and i['amount'] >= 0
            and (i['name'], i['amount']) == (old['name'], old['amount'])
            for i, old in zip(current['items'], record['items']))
        and sum(i['amount'] for i in current['items']) == current['amount'] == original['total'])
    discounts=[i for i in current['items'] if i['kind']=='discount']
    price_discount=(len(current['items'])==len(record['items']) and bool(discounts)
        and any(i['kind']=='product' and i['amount']>0 for i in current['items'])
        and all(i['kind']==old['kind'] and (i['kind']=='product' or i['name']==old['name'])
            and (i['amount']==old['amount']<0 if i['kind']=='discount'
                 else i['kind'] in {'product','tax'} and i['amount']>=0)
            for i,old in zip(current['items'],record['items']))
        and all((re.search('割引|値引',_text(i['name'])) or _text(i['name']).strip()=='買物袋持参割')
            and not re.search('(?i)ポイント|券|ギフト|クーポン|チャージ|カード|支払|利用|残高|引換|point|gift|coupon|voucher|tender|balance|charge',_text(i['name'])) for i in discounts)
        and sum(i['amount']for i in current['items'])==current['amount']==original['total'])
    return unchanged or price_discount



def settlement_issues(text):
    return ['ポイント券の値引き・支払手段の確認が必要'] if voucher_kind(text) == 'unresolved' else []


def printed_facts(text, *, voucher_decision=None):
    """No receipt-total-minus-items shortcut. Missing evidence fails closed.

    The optional decision must come from the trusted original-review adapter,
    never Gemini or a bare cell. Tender needs a separate settlement model;
    this expense writer deliberately refuses to turn it into a discount.
    """
    if voucher_decision not in (None, 'discount', 'tender'):
        raise StateError('settlement_voucher_decision_invalid')
    if voucher_kind(text) == 'unresolved':
        if voucher_decision is None:
            raise StateError('settlement_voucher_confirmation_required')
        if voucher_decision == 'tender':
            raise StateError('settlement_tender_model_required')
    normalized = _text(text)
    if re.search(r'(内税|税含|税込価格)', normalized):
        raise StateError('settlement_included_tax_no_addition')
    net = _amount(text, r'本体合計(?:\s*\([^\n]*\))?\s*|小計(?:\s*\d+点)?\s*')
    gross = _amount(text, r'税込金額合計\s*|総合計\s*')
    payable = _amount(text, r'合計\s*')
    if gross is None and voucher_decision is None and not any(re.match(r'^\s*(?:税込金額合計|総合計)',line)for line in normalized.splitlines()):
        plain=_single_total_line(text)
        if plain is not None and payable==plain[1]:gross=plain[1]
    if payable is None:
        payable = gross
    if not all(type(x) is int and x > 0 for x in (net, gross, payable)):
        raise StateError('settlement_printed_subtotals_required')
    tax = _amount(text, r'(?:[0-9]+%\s*)?(?:消費税|税額)\s*')
    method = 'printed_external_tax'
    if tax is None or net + tax != gross:
        # A pre-discount tax bridge needs BOTH printed subtotals, one explicit
        # rate and its separately printed final tax base/tax. Never combine
        # the pre-discount bridge with the final tax a second time.
        rates = set(re.findall(r'(\d+)%', normalized))
        rate = int(next(iter(rates))) if len(rates) == 1 else 0
        final_net = _amount(text, r'[0-9]+%\s*税抜対象額\s*')
        # An ordinary printed price discount needs no voucher decision. A
        # monetary instrument still passes the explicit decision gate above.
        ordinary_discount = (voucher_kind(text) == 'none' and payable < gross
            and _price_discount(text) == payable - gross)
        if (not ordinary_discount and voucher_decision != 'discount'
                or rate not in (8, 10) or tax is None
                or final_net is None or final_net * rate // 100 != tax
                or net * rate // 100 != gross - net
                or final_net + tax != payable):
            raise StateError('settlement_external_tax_evidence_conflict')
        tax = gross - net
        method = 'printed_subtotal_tax_bridge'
    if tax <= 0 or tax > net:
        raise StateError('settlement_external_tax_invalid')
    evidence = [net, gross, tax, payable, method, voucher_decision]
    return SettlementFacts(net, gross, tax, payable, method, digest(evidence), voucher_decision)


def add_external_tax(result, facts, categories, *, printed_discounts=None):
    """Idempotent explicit tax row, assigned only to one proven category.

    Multi-category/tax-rate allocation remains held until its taxable bases
    are known. Existing printed discounts retain their amounts and categories.
    """
    result = ReceiptResult.model_validate(result.model_dump())
    if (facts.evidence_digest != digest([facts.net, facts.gross, facts.tax, facts.payable,
                                        facts.method, facts.voucher_decision])
            or facts.method not in {'printed_external_tax','printed_subtotal_tax_bridge','confirmed_net_external_tax'}
            or facts.net + facts.tax != facts.gross):
        raise StateError('settlement_evidence_changed')
    positives = [i for i in result.items if i.amount >= 0 and not re.search(r'外税|消費税|税額', i.name)]
    taxes = [i for i in result.items if re.search(r'外税|消費税|税額', i.name)]
    negatives = sum(i.amount for i in result.items if i.amount < 0)
    net = sum(i.amount for i in positives)
    payable = facts.gross + negatives
    if printed_discounts is not None:
        from .receipt_printed_discounts import validate as validate_discounts
        proof=validate_discounts(printed_discounts,facts,[i for i in result.items if i.amount<0])
        net+=sum(proof.before_net)
        payable=facts.gross+sum(proof.after_gross)
    if facts.method == 'confirmed_net_external_tax':
        net += negatives  # The explicit input names the already-discounted tax base.
        payable = facts.gross
    if (net != facts.net or payable != facts.payable
            or result.total != facts.payable):
        raise StateError('settlement_goods_discount_total_conflict')
    pairs = {(i.major_category, i.minor_category) for i in positives}
    if len(pairs) != 1 or not pairs <= set(categories):
        raise StateError('settlement_tax_category_allocation_required')
    if taxes:
        if len(taxes) == 1 and taxes[0].amount == facts.tax and sum(i.amount for i in result.items) == result.total:
            return result
        raise StateError('settlement_existing_tax_conflict')
    major, minor = next(iter(pairs))
    note='原本税根拠:'+facts.method+':'+facts.evidence_digest
    if printed_discounts is not None:note+='; 原本値引位置根拠:'+printed_discounts.evidence_digest
    result.items.append(ReceiptItem(name='外税', quantity=1, amount=facts.tax,
        major_category=major, minor_category=minor, confidence=min(i.confidence for i in positives),
        note=note))
    return result


def checked_printed_tax(note, net, gross):
    """PR233's explicit frozen-input clause, shared by existing review paths.

    It is an input statement, never original/owner/posting authority. Missing
    evidence adds nothing; a malformed or conflicting clause is rejected.
    """
    if not isinstance(note, str):raise ValueError('manual_printed_tax_validation_required')
    if '原本の外税' not in note:return None
    clauses = re.findall(r'原本の外税[^。\n]*', note)
    match = re.fullmatch(
        r'原本の外税：税抜([1-9][0-9]{0,7})円／税率(8|10)%／税額([1-9][0-9]{0,7})円／税込([1-9][0-9]{0,7})円',
        clauses[0]) if len(clauses) == 1 else None
    if match is None:raise ValueError('manual_printed_tax_validation_required')
    base, rate, tax, total = map(int, match.groups())
    if type(net) is not int or type(gross) is not int or base != net or base * rate // 100 != tax or base + tax != total or total != gross:
        raise ValueError('manual_printed_tax_validation_required')
    return dict(net=base, rate=rate, tax=tax, gross=total)


def add_printed_tax_input(result, note, categories):
    """Reuse the existing single-category tax normalizer; retain adjustments."""
    net = sum(i.amount for i in result.items if not re.search(r'外税|消費税|税額', i.name))
    value = checked_printed_tax(note, net, result.total)
    if value is None:return result, None
    evidence = [value['net'], value['gross'], value['tax'], value['gross'], 'confirmed_net_external_tax', None]
    facts = SettlementFacts(*evidence[:5], digest(evidence))
    return add_external_tax(result, facts, categories), value


def _printed_tax_category_pair(receipts,facts,categories):
    """Derive external tax's category only from a complete corroborated pair.

    Printed amounts were independently checked by add_external_tax. Never
    propagate a guessed category, change an amount, or replace raw input.
    """
    from .receipt_item_corroboration import shape
    if len(receipts)!=2 or any(r.transaction_kind!='purchase'for r in receipts):return receipts
    first,second=receipts
    shapes=lambda r:[shape(i.name,i.quantity,i.amount)for i in r.items]
    if shapes(first)!=shapes(second):return receipts
    positives=[];taxes=[]
    label=r'(?:(?:8|10)%\s*)?(?:外税|消費税|税額)(?:\s*(?:(?:8|10)%|\((?:8|10)%\)))?'
    for receipt in receipts:
        tax=[i for i in receipt.items if re.search(r'外税|消費税|税額',i.name)]
        goods=[i for i in receipt.items if i.amount>=0 and i not in tax]
        if (len(tax)!=1 or not goods or tax[0].amount!=facts.tax
                or not re.fullmatch(label,_text(tax[0].name).strip())
                or any(i.confidence<.8 for i in [*goods,*tax])):return receipts
        positives.extend(goods);taxes.append(tax[0])
    pairs={(i.major_category,i.minor_category)for i in positives}
    if len(pairs)!=1 or not pairs<=set(categories):return receipts
    major,minor=next(iter(pairs));marker='原本税カテゴリ根拠:'+facts.evidence_digest
    if any(len('; '.join(filter(None,[i.note,marker])))>300 for i in taxes
           if (i.major_category,i.minor_category)!=(major,minor)):return receipts
    result=deepcopy(receipts)
    for receipt in result:
        tax=next(i for i in receipt.items if re.search(r'外税|消費税|税額',i.name))
        if (tax.major_category,tax.minor_category)!=(major,minor):
            tax.major_category,tax.minor_category=major,minor
            tax.note='; '.join(filter(None,[tax.note,marker]))
    return result


def normalize_readings(readings, texts, categories):
    """Validate printed tax independently in both single-unit readings.

    For multiple units, adding an unlocated item would weaken segmentation's
    item-box requirement, so leave those receipts held without changing them.
    Product disagreements remain intact for the independent item corroboration
    gate; a proven tax row must not hide or resolve them.
    """
    from .page_receipt_model import ordered
    a, b = [ordered(r) for r in readings]
    if len(a) != 1 or len(b) != 1:
        return readings
    try:
        text=texts.get(1,'')
        from .receipt_printed_discounts import positioned_facts
        # A conflicting/missing negative row must not be hidden by the older
        # subtotal-only path. No-discount receipts also have positioned facts.
        facts,discounts=positioned_facts(text)
        normalized = [add_external_tax(r[0].receipt, facts, categories,printed_discounts=discounts) for r in (a, b)]
        normalized = _printed_tax_category_pair(normalized,facts,categories)
    except StateError:
        return readings
    result = deepcopy(readings)
    for reading, receipt in zip(result, normalized):
        ordered(reading)[0].receipt = receipt
    return result
