"""Accounting checks shared by extraction, correction and posting."""
from datetime import date
import re
import unicodedata
from .receipt_validation import payment_label

POLICY_VERSION = 'receipt-required-date-total-category-v2'


def validate_receipt_result(result, categories):
    notes=[]
    if any((x.major_category,x.minor_category) not in set(categories) for x in result.items):
        notes.append('カテゴリ不正')
    item_sum=sum(x.amount for x in result.items)
    # Yen are integers. A tolerance used to silently admit missing small
    # discounts/taxes. Never manufacture a balancing item to pass this check.
    if item_sum!=result.total:notes.append(f'明細合計{item_sum}≠レシート合計{result.total}')
    if not result.date:notes.append('日付不明')
    else:
        try:
            if date.fromisoformat(result.date).isoformat()!=result.date:raise ValueError
        except (ValueError,TypeError):notes.append('日付不正')
    if not result.items:notes.append('明細なし')
    if result.total<=0:notes.append('合計金額不正')
    if any(not x.name.strip() or (x.quantity is not None and x.quantity<=0) for x in result.items):notes.append('明細不正')
    return not notes,notes


def apply_receipt_policy(result, categories, *, text='', gate=None, readings=()):
    """Shared posting/read-only policy. Unsupported optional values stay blank.

    Text is local exact-image extraction, never filenames or prior history.
    Payment labels are optional. Explicit printed labels take precedence over
    extraction guesses; missing/unproven labels stay unknown without a reread.
    """
    _, issues = validate_receipt_result(result, categories)
    from .receipt_settlement import settlement_issues
    issues.extend(settlement_issues(text))
    if result.transaction_kind == 'unknown':
        issues.append('購入・買取の別が不明')
    elif gate is not None and gate.buyback_evidence != (result.transaction_kind == 'buyback'):
        issues.append('原本の買取表示と取引種別が不一致')
    stable = len({(r.date, r.total, r.transaction_kind) for r in readings}) <= 1
    if not stable: issues.append('再読取で日付・合計・取引種別が変化')
    adjustment = any(re.search('調整|差額補正|差額調整', x.name) and x.name not in text for x in result.items)
    if adjustment: issues.append('原本で確認できない調整明細')
    normalized = unicodedata.normalize('NFKC', text).casefold()
    observed = payment_label(result.payment_method)
    payment = unicodedata.normalize('NFKC', observed).casefold()
    patterns = {'現金': r'現金|お預[りか]|預り|釣銭|お釣',
                'クレジット': r'クレジット|カード|visa|master|jcb|amex',
                'クレジットカード': r'クレジット|カード|visa|master|jcb|amex',
                'カード': r'クレジット|カード|visa|master|jcb|amex',
                'smart code': r'smart\s*code', '電子マネー': r'電子マネー'}
    supported = (observed == '不明' or bool(re.search(patterns.get(payment, re.escape(payment)), normalized))
                 or re.sub(r'\s+', '', payment) in re.sub(r'\s+', '', normalized))
    # Only an actual payment-field statement can replace an extraction guess.
    # A logo/advertisement, purchase history or card funding source cannot.
    labels = re.findall(r'(?m)^[ \t]*(?:お?支払い?方法|決済方法)[ \t]*[:：]?[ \t]*'
                        r'(Smart[ \t]*Code|au[ \t]*PAYカード|au[ \t]*PAY|PayPay|現金|クレジットカード|クレジット|カード|電子マネー)'
                        r'[ \t]*(?:¥?[0-9][0-9,]*円?)?[ \t]*$',
                        unicodedata.normalize('NFKC', text), re.I)
    explicit = {payment_label(label) for label in labels}
    if len(explicit) == 1:
        result.payment_method = explicit.pop()
        supported = True
    else:
        result.payment_method = observed if supported and not explicit else '不明'
    return list(dict.fromkeys(issues)), {
        'policy_version': POLICY_VERSION, 'date_present': bool(result.date),
        'merchant_present': bool(result.merchant.strip()), 'total_present': result.total > 0,
        'item_sum': sum(x.amount for x in result.items),
        'total_matches': sum(x.amount for x in result.items) == result.total,
        'category_valid': all((x.major_category,x.minor_category) in categories for x in result.items),
        'reread_stable': stable, 'reread_count': len(readings),
        'unverified_adjustment': adjustment, 'payment_evidence_supported': supported,
        'payment_saved': bool(result.payment_method)}
