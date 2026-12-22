"""Read-only evaluation view of categories erased by the old annotator.

The old producer retained its positive independent category/threshold result
but blanked every tax/discount category. Reuse only that exact saved evidence;
do not infer confidence, amounts, quantities, targets or new categories.
"""
from copy import deepcopy
import math
from .page_receipt_model import digest
from .receipt_item_corroboration import shape

def evaluation_record(record,categories):
    from .receipt_item_review import validate
    from .receipt_plan.proof import RESOLVABLE
    validate(record)
    if set(record['legacy']['hard_issues'])-(RESOLVABLE|{'settlement_classification_required'}):return record
    result=deepcopy(record);changed=False;allowed=set(categories)
    proofs=result.get('review_evidence',{}).get('items',[])
    quantity=lambda q:q is None or type(q)in (int,float) and math.isfinite(q) and q>0
    for item,raw,proof in zip(result['items'],result['legacy']['parsed']['items'],proofs):
        if (item['kind']not in {'tax','discount'} or item['category']!=''
                or proof['mapped']is not True or proof['category_agrees']is not True):continue
        samples=proof['readings']
        if len(samples)!=2 or not all(type(s)is dict and set(s)=={'name','quantity','amount','category'}
                and type(s['name'])is str and type(s['amount'])is int and type(s['category'])is str
                and quantity(s['quantity'])for s in samples):continue
        if type(raw['name'])is not str or type(raw['amount'])is not int or not quantity(raw['quantity']):continue
        wanted=shape(raw['name'],raw['quantity'],raw['amount'])
        if any(shape(s['name'],s['quantity'],s['amount'])!=wanted for s in samples):continue
        choices={s['category']for s in samples}
        if len(choices)!=1:continue
        category=next(iter(choices))
        if tuple(category.split('｜'))not in allowed:continue
        item['category']=proof['category']=category;changed=True
    if not changed:return record
    result.pop('digest');result['digest']=digest(result)
    return validate(result)

def evaluate(record,categories):
    """Keep the existing arithmetic, allocation and human-input gates intact."""
    from .receipt_item_review import evaluate as validate_items,fields
    effective=evaluation_record(record,categories)
    return validate_items(effective,fields(effective),categories)
