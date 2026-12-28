"""Household risk assessment, without posting authority or side effects.

Transaction safety and uncertain household allocation are separate results.
An unallocated amount is a diagnostic, never an invented product or writer row.
Existing native source/duplicate checks must supply Context; UI values cannot.
"""
from dataclasses import dataclass
from datetime import date
import math
import re

from .receipt_item_corroboration import display_name

POLICY_VERSION = 'household-risk-v1'


@dataclass(frozen=True)
class Context:
    privacy_normal: bool = False
    source_fresh: bool = False
    transaction_identified: bool = False
    duplicate_clear: bool = False
    reservation_clear: bool = False
    segmentation_clear: bool = False
    total_independently_verified: bool = False
    settlement_clear: bool = False
    stopped: bool = True
    financial_enabled: bool = False


def name_key(name):
    """Width, case and spacing only; retain sizes, counts and product symbols."""
    text=display_name(name).casefold()
    def spacing(match):
        return ' ' if (match.start()>0 and match.end()<len(text)
            and text[match.start()-1].isdigit() and text[match.end()].isdigit()) else ''
    return re.sub(r'\s+',spacing,text)


def retained_category_proposals(record, categories):
    """Propose blank prefills from retained positive votes, without mutation.

    Missing per-reading confidence cannot be reconstructed. Require the
    retained positive category vote as well as recomputing label/amount/category
    agreement from its actual samples. Existing nonblank input wins. Applying a
    new view still needs the normal predecessor/input-preservation checks.
    """
    from .receipt_item_review import validate
    from .receipt_plan.proof import RESOLVABLE
    validate(record)
    if set(record['legacy']['hard_issues'])-(RESOLVABLE|{'settlement_classification_required'}):
        return []
    proofs=record.get('review_evidence',{}).get('items',[])
    if len(proofs)!=len(record['items']):return []
    out=[]
    for item,proof in zip(record['items'],proofs):
        if item['category'] or proof['category_agrees'] is not True:continue
        samples=proof['readings']
        if len(samples)<2 or any(not {'name','amount','category'}<=s.keys() for s in samples):continue
        if any(type(s['name']) is not str or type(s['amount']) is not int
               or type(s['category']) is not str for s in samples):continue
        pairs={tuple(s['category'].split('｜')) for s in samples}
        if len(pairs)!=1 or next(iter(pairs)) not in set(categories):continue
        if any(name_key(s['name'])!=name_key(item['name']) or s['amount']!=item['amount'] for s in samples):continue
        out.append(dict(item_id=item['item_id'],item_index=item['item_index'],
                        category='｜'.join(next(iter(pairs))),candidate_digest=record['digest']))
    return out


def assess(result, readings, categories, context):
    """Assess retained ReceiptResults. Never clear old flags or mutate inputs.

    ``total_independently_verified`` is an upstream observation requirement,
    not a score or an instruction to infer totals from line sums. This function
    cannot establish original identity, independence, privacy or duplication.
    Amount disagreement in a printed TOTAL is high risk; disagreement only in
    its allocation is medium risk and must remain visible.
    """
    if type(context) is not Context or any(type(v) is not bool for v in vars(context).values()):
        raise ValueError('household_risk_context_invalid')
    blockers=[];uncertain=[];confirmed=[]
    required=('privacy_normal','source_fresh','transaction_identified','duplicate_clear',
              'reservation_clear','segmentation_clear','settlement_clear')
    blockers.extend(k+'_unverified' for k in required if not getattr(context,k))
    if not context.total_independently_verified:blockers.append('printed_total_unverified')
    if type(result.total) is not int or not 1<=result.total<=99999999:
        blockers.append('printed_total_invalid')
    try:
        if date.fromisoformat(result.date).isoformat()!=result.date:raise ValueError
    except (TypeError,ValueError):blockers.append('transaction_date_invalid')
    if result.transaction_kind!='purchase':blockers.append('purchase_kind_unverified')
    for other in readings:
        if (other.total,other.date,other.transaction_kind)!=(result.total,result.date,result.transaction_kind):
            blockers.append('transaction_fields_disagree')
    if not readings:uncertain.append(dict(field='items',reason='independent_line_evidence_missing'))
    if any(len(r.items)!=len(result.items) for r in readings):
        uncertain.append(dict(field='items',reason='line_structure_disagrees'))
    aligned=bool(readings) and all(len(r.items)==len(result.items) for r in readings)
    category_set=set(categories)
    for index,item in enumerate(result.items,1):
        peers=[r.items[index-1] for r in readings] if aligned else []
        if type(item.amount) is not int or abs(item.amount)>99999999:
            blockers.append('line_amount_invalid');continue
        amount_agrees=bool(peers) and all(p.amount==item.amount for p in peers)
        category=(item.major_category,item.minor_category)
        category_agrees=category in category_set and bool(peers) and all(
            (p.major_category,p.minor_category)==category for p in peers)
        # Monetary alignment is positional. Do not rematch duplicate-price
        # products or move uncertain allocations between categories.
        names_agree=bool(peers) and all(name_key(p.name)==name_key(item.name) for p in peers)
        if not item.name.strip() or not names_agree:
            uncertain.append(dict(item_index=index,field='name',reason='name_not_corroborated'))
        if not amount_agrees:
            uncertain.append(dict(item_index=index,field='amount',reason='line_amount_not_corroborated'))
        if not category_agrees:
            uncertain.append(dict(item_index=index,field='category',reason='category_not_corroborated'))
        quantities=[item.quantity,*[p.quantity for p in peers]]
        invalid_quantity=any(q is not None and (type(q) not in (int,float)
            or not math.isfinite(q) or q<=0) for q in quantities)
        if invalid_quantity:blockers.append('quantity_invalid')
        elif any(q!=item.quantity for q in quantities):
            uncertain.append(dict(item_index=index,field='quantity',reason='quantity_disagrees'))
        # Null stays null. Agreement never reconstructs an absent quantity.
        if amount_agrees and category_agrees and names_agree and not invalid_quantity:
            confirmed.append(dict(item_index=index,amount=item.amount,
                                  category=list(category)))
    confirmed_sum=sum(i['amount'] for i in confirmed)
    if not result.items:uncertain.append(dict(field='items',reason='item_allocation_missing'))
    if sum(i.amount for i in result.items)!=result.total:
        uncertain.append(dict(field='allocation',reason='line_sum_differs_from_printed_total'))
    residual=result.total-confirmed_sum
    if residual<0:
        # A missing discount may explain this, but a balancing negative product
        # is not evidence. Escalate the specific allocation conflict.
        blockers.append('confirmed_allocation_exceeds_total')
    elif residual:
        uncertain.append(dict(field='allocation',reason='unallocated_amount',amount=residual))
    blockers=list(dict.fromkeys(blockers))
    risk='high' if blockers else 'medium' if uncertain else 'low'
    return dict(policy_version=POLICY_VERSION,risk=risk,
        route={'high':'hold','medium':'provisional_candidate','low':'final_candidate'}[risk],
        printed_total=result.total,confirmed_allocations=confirmed,
        unallocated_amount=residual if residual>=0 else None,uncertainties=uncertain,
        transaction_blockers=blockers,
        execution_blockers=([ 'editing_STOP' ] if context.stopped else [])+
                           ([ 'financial_OFF' ] if not context.financial_enabled else []),
        posting_authority=False,provisional_writer_available=False,
        original_completion_authority=False)
