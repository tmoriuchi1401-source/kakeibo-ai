"""Presentation-equivalent names, without changing saved item identity.

No fuzzy matching, reordering, amount tolerance or inferred quantity. Repeated
products remain separate positional items. Amounts and quantities must agree.
"""
import unicodedata
import math


def display_name(name):
    # Width presentation only. General compatibility folding would also
    # conflate product symbols such as circled digits and unit abbreviations.
    normalized=[]
    for char in name:
        parts=unicodedata.decomposition(char).split()
        normalized.append(''.join(chr(int(p,16)) for p in parts[1:])
            if parts and parts[0] in {'<wide>','<narrow>'} else char)
    return unicodedata.normalize('NFC',''.join(normalized))


def shape(name, quantity, amount):
    return display_name(name), quantity, amount


def corroborated_saved_shape(record):
    """Recompute complete stored evidence, without trusting cached flags."""
    evidence=record.get('review_evidence',{}).get('items',[])
    raw=record['legacy']['parsed']['items']
    if not evidence or len(evidence)!=len(raw):return False
    for item,original,proof in zip(record['items'],raw,evidence):
        samples=proof['readings']
        if proof['item_id']!=item['item_id'] or len(samples)<2:return False
        # Historical comparison samples did not always retain quantity. Their
        # absence cannot prove agreement and must keep the existing hold.
        if any(type(s) is not dict or not {'name','quantity','amount'}<=s.keys()
                for s in samples):return False
        if any(type(s['name']) is not str or type(s['amount']) is not int
                or s['quantity'] is not None and (type(s['quantity']) not in (int,float)
                    or not math.isfinite(s['quantity']) or s['quantity']<=0)
                for s in samples):return False
        expected=shape(original['name'],original['quantity'],original['amount'])
        if any(shape(s['name'],s['quantity'],s['amount'])!=expected for s in samples):return False
    return True


def presentation_only_reread(record):
    if ('reread_item_structure_changed' not in record['legacy']['hard_issues']
            or not corroborated_saved_shape(record)):return False
    # Explain the historical mismatch positively. Identical samples cannot
    # prove why an independently retained structural issue was installed.
    return any(s['name']!=original['name']
        for original,proof in zip(record['legacy']['parsed']['items'],record['review_evidence']['items'])
        for s in proof['readings'])


def requires_structure_confirmation(record):
    evidence=record.get('review_evidence',{})
    if not evidence.get('full_structure_confirmation_required'):return False
    return (not presentation_only_reread(record)
        or 'replay_item_structure_changed' in record['legacy']['hard_issues'])
