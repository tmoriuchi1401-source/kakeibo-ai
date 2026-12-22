"""Capacity-bound codec for existing PDF Unit validation, without authority.

Project only the fields needed by the unified tab, not the large historical
readings. Native Unit/record/item identities and all evidence remain upstream.
No client, state save, confirmation proof, AI or financial writer is opened.
"""
from copy import deepcopy

from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_review_layout import MAX_ITEMS,PRIOR_ITEMS,ITEM_WIDTH
from . import receipt_item_review as native

LABELS={'product':'商品','tax':'外税','discount':'値引き'}


def project(unit_id,unit,*,capacity=PRIOR_ITEMS,prepared_page=None,categories=None):
    from .pdf_intake_registry import TERMINAL
    from .receipt_review_purposes import json_number
    candidate=unit.get('candidate')
    if not candidate or not candidate.get('record'):raise ValueError('pdf_native_items_required')
    record=native.validate(candidate['record'])
    if record['legacy']['identity']['receipt_unit_id']!=unit_id:raise StateError('review_purpose_native_snapshot_changed')
    if unit.get('status') in TERMINAL:raise StateError('review_purpose_native_terminal')
    if unit.get('intent') is not None or unit.get('readback') is not None:
        raise StateError('review_purpose_native_unknown_no_retry')
    if unit.get('posting_authority') is not None:
        raise StateError('review_purpose_native_existing_confirmation')
    prepared=None
    if candidate.get('posting') is not None:
        if prepared_page is None or categories is None:
            raise StateError('review_purpose_native_existing_confirmation')
        from .receipt_pdf_prepared_items import fields as prepared_fields
        prepared=prepared_fields(unit_id,unit,prepared_page,categories)
    count=len(record['items'])
    if capacity not in (PRIOR_ITEMS,MAX_ITEMS) or not 1<=count<=capacity:raise ValueError('pdf_native_item_capacity')
    cells=[]
    incoming=prepared['items']if prepared is not None else record['items']
    for item,raw in zip(incoming,record['legacy']['parsed']['items']):
        category=item['category'].split('｜') if item['category'] else ['','']
        if len(category)!=2:raise StateError('review_purpose_native_snapshot_changed')
        cells.extend([item['name'],json_number(item.get('quantity',raw['quantity'])),item['amount'],*category,LABELS[item['kind']],
            '指定なし','採用',False])
    cells+=['']*((capacity-count)*ITEM_WIDTH)
    result=dict(schema='native-pdf-unit-items-view-v1',unit_id=unit_id,unit_digest=digest(unit),
        record_digest=record['digest'],item_ids=[i['item_id'] for i in record['items']],cells=cells,
        fields=deepcopy(record['legacy']['prefill']),structure_confirmation_required='review_evidence' in record)
    if capacity!=PRIOR_ITEMS:result.update(schema='native-pdf-unit-items-view-v2',capacity=capacity)
    if prepared is not None:
        from .receipt_review_capacity_restore import snapshot_digest
        result.update(schema='native-pdf-unit-items-view-v3',capacity=capacity,
            fields={k:deepcopy(prepared[k])for k in native.FIELDS},
            prepared_snapshot_digest=snapshot_digest(candidate['posting']['snapshot']),
            prepared_plan_digest=candidate['posting']['plan_digest'])
    result['digest']=digest(result)
    return result


def to_native_snapshot(unit_id,unit,projection_digest,inputs,categories,*,confirmation=None,capacity=PRIOR_ITEMS,prepared_page=None):
    """Translate every slot, then call the native snapshot/evaluator unchanged.

    Existing quantity edits are bound to the same native confirmation. Added
    or excluded items and allocation stay held; no original identity changes.
    """
    view=project(unit_id,unit,capacity=capacity,prepared_page=prepared_page,categories=categories)
    if view['digest']!=projection_digest:raise StateError('review_purpose_native_snapshot_changed')
    if (type(inputs) is not dict or set(inputs)!={'items','date','merchant','amount','payment','note','action'}
            or type(inputs['items']) is not list or len(inputs['items']) not in (PRIOR_ITEMS*ITEM_WIDTH,MAX_ITEMS*ITEM_WIDTH)
            or inputs['action'] not in {'原本と全商品を確認','保留する'}):
        raise ValueError('pdf_native_item_input_required')
    input_capacity=len(inputs['items'])//ITEM_WIDTH
    if input_capacity<capacity:raise ValueError('pdf_native_item_input_required')
    record=unit['candidate']['record'];current=native.fields(record)
    if view['schema']=='native-pdf-unit-items-view-v3':
        from .receipt_pdf_prepared_items import fields as prepared_fields
        current=prepared_fields(unit_id,unit,prepared_page,categories)
    for name in ('date','merchant','amount','payment'):current[name]=inputs[name]
    current['memo']=inputs['note'];current['action']='保留する' if inputs['action']=='保留する' else '記帳する'
    if 'review_evidence' in record:current['structure_confirmation']='未選択' if current['action']=='保留する' else '確認済み'
    count=len(record['items'])
    for i in range(input_capacity):
        actual=inputs['items'][i*ITEM_WIDTH:(i+1)*ITEM_WIDTH];expected=view['cells'][i*ITEM_WIDTH:(i+1)*ITEM_WIDTH] or ['']*ITEM_WIDTH
        if i>=count:
            if any(v!='' for v in actual):raise ValueError('pdf_native_added_item_connection_required')
            continue
        if any(type(actual[n]) is not type(expected[n]) or actual[n]!=expected[n] for n in (5,6,7,8)):
            raise ValueError('pdf_native_item_structure_connection_required')
        if any(type(actual[n]) is not str for n in (0,3,4)) or type(actual[2]) is not int:
            raise ValueError('pdf_native_item_input_required')
        # All item edits retain their native IDs and require the existing
        # bound confirmation below; candidate evidence is never rewritten.
        item=current['items'][i];item.update(name=actual[0],amount=actual[2],category='｜'.join(actual[3:5]) if any(actual[3:5]) else '')
        if actual[1] != expected[1] or type(actual[1]) is not type(expected[1]):
            from .receipt_sheet_cells import receipt_quantity
            item['quantity']=receipt_quantity(actual[1])
    card=native.card(record,categories=categories);snapshot=native.snapshot(card,current)
    observed=native.check_snapshot(snapshot,card)
    if confirmation is not None:
        from .receipt_item_confirmation import ConfirmedItems
        if (type(confirmation) is not ConfirmedItems or confirmation.candidate_digest!=record['digest']
                or confirmation.snapshot_digest!=digest(snapshot) or confirmation.input_digest!=digest(observed)
                or confirmation.identity_digest!=digest(record['legacy']['identity'])):
            raise StateError('pdf_native_registered_confirmation_changed')
    validation=native.evaluate(record,observed,categories,confirmation=confirmation)
    if validation.get('parsed') and len(validation['parsed']['items'])>input_capacity:
        raise ValueError('pdf_native_item_capacity')
    return dict(snapshot=snapshot,validation=validation,
        unit_binding=dict(receipt_unit_id=unit_id,segmentation_digest=unit['candidate']['manifest']['segmentation_digest'],
            item_identities=list(view['item_ids'])),posting_authority=False,ai_authority=False,
        financial_write_count=0,native_apply=False)
