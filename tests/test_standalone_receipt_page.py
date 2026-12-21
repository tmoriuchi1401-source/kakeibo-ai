from copy import deepcopy
import pytest

from app.page_receipt_model import PageUnit,PageReceiptExtraction,Box,build_receipt_units,segmentation_issues
from app.page_receipt_readonly import standalone_page_readings
from app.general_receipt_completion import drafts_for_page
from app.receipt_item_review import prepare,fields,evaluate
from test_pdf_intake_authority import page
from test_pdf_intake_runner import CATEGORIES


def readings():
    receipt=dict(date='2026-10-07',merchant='Synthetic store',total=730,transaction_kind='purchase',
        items=[dict(name='Synthetic product',quantity=1,amount=730,major_category='食費',minor_category='食料品',confidence=.99)])
    first=PageReceiptExtraction.model_validate(dict(receipts=[dict(receipt=receipt,
        bbox=dict(left=.1,top=.1,right=.5,bottom=.5),item_boxes=[dict(left=.2,top=.6,right=.4,bottom=.8)])],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    second=deepcopy(first);second.receipts[0].bbox=Box(left=.2,top=.2,right=.9,bottom=.9)
    return [first,second]


def candidate(pair):
    p=PageUnit.model_validate(page(classification='normal'))
    result=build_receipt_units(p,*pair,CATEGORIES)
    assert result['status']=='receipts_observed'
    manifest={k:result[k]for k in ('page_key','segmentation_digest')}
    manifest.update(source=p.source.model_dump(),page_number=p.page_number,stable_page_identity=p.stable_page_identity,
        units=[{k:u[k]for k in ('receipt_unit_id','receipt_index','parent_page_identity','bbox','accounting_status')}for u in result['units']])
    draft=drafts_for_page(p,manifest,*pair,categories=CATEGORIES)[0]
    return manifest,prepare(draft,CATEGORIES)


def test_single_receipt_in_multipage_pdf_uses_whole_page_and_existing_accounting_validator():
    pair=readings();before=deepcopy(pair)
    assert set(segmentation_issues(*pair))=={'item_outside_receipt','receipt_positions_changed'}
    normalized=standalone_page_readings(pair,CATEGORIES)
    assert pair==before and normalized is not pair
    assert segmentation_issues(*normalized)==[]
    manifest,record=candidate(normalized)
    assert manifest['units'][0]['bbox']==dict(left=0,top=0,right=1,bottom=1)
    assert evaluate(record,fields(record),CATEGORIES)['status']=='ready_to_confirm'
    again,_=candidate(standalone_page_readings(pair,CATEGORIES))
    assert again==manifest


@pytest.mark.parametrize('flag',['separation_complete','mixed_page_kind_suspected','cross_page_continuation_suspected'])
def test_ambiguity_still_requires_segmentation_review(flag):
    pair=readings();setattr(pair[1],flag,flag!='separation_complete')
    assert standalone_page_readings(pair,CATEGORIES) is pair
    assert segmentation_issues(*pair)


@pytest.mark.parametrize('change',['date','merchant','total','invalid_date','kind','empty_merchant'])
def test_incomplete_or_uncorroborated_transaction_keeps_original_geometry(change):
    pair=readings();r=pair[1].receipts[0].receipt
    if change=='date':r.date='2026-10-08'
    elif change=='invalid_date':
        for reading in pair:reading.receipts[0].receipt.date='not-a-date'
    elif change=='merchant':r.merchant='Another synthetic store'
    elif change=='total':r.total=731
    elif change=='kind':r.transaction_kind='unknown'
    elif change=='empty_merchant':r.merchant=''
    assert standalone_page_readings(pair,CATEGORIES) is pair


def test_single_receipt_arithmetic_disagreement_is_still_held_after_spatial_normalization():
    pair=readings();pair[1].receipts[0].receipt.items[0].amount=729
    normalized=standalone_page_readings(pair,CATEGORIES)
    assert normalized is not pair and segmentation_issues(*normalized)==[]
    _,record=candidate(normalized)
    result=evaluate(record,fields(record),CATEGORIES)
    assert result['status']!='ready_to_confirm' and 'amount' in result['missing_required']
    assert 'reread_item_structure_changed' in result['issues']


def test_multiple_receipts_and_existing_manifest_never_reassign_identity():
    pair=readings()
    assert standalone_page_readings(pair,CATEGORIES,previous={'saved':'identity'}) is pair
    for reading in pair:reading.receipts.append(deepcopy(reading.receipts[0]))
    assert standalone_page_readings(pair,CATEGORIES) is pair
    assert 'receipt_bbox_overlap'in segmentation_issues(*pair)


def test_item_name_or_category_disagreement_remains_an_accounting_hold():
    pair=readings();pair[0].receipts[0].receipt.items[0].name='Another synthetic product'
    pair[0].receipts[0].receipt.items[0].major_category=''
    normalized=standalone_page_readings(pair,CATEGORIES)
    assert normalized is not pair and segmentation_issues(*normalized)==[]
    _,record=candidate(normalized)
    check=evaluate(record,fields(record),CATEGORIES)
    assert check['status']!='ready_to_confirm' and check['missing_required']


@pytest.mark.parametrize('sensitive',[False,True])
def test_actual_readonly_path_uses_full_page_evidence_and_retains_privacy_gate(monkeypatch,sensitive):
    from types import SimpleNamespace
    from io import BytesIO
    from hashlib import sha256
    from PIL import Image
    from app import page_receipt_readonly as module
    from app.page_receipt_model import SourceRef,stable_page
    from app.receipt_privacy_gate import ReceiptPrivacyBlocked
    from test_pdf_intake_authority import RAW
    original=page(classification='normal');original['source']['page_count']=5
    original['stable_page_identity']=stable_page(SourceRef.model_validate(original['source']),original['page_number'])
    p=PageUnit.model_validate(original);stream=BytesIO()
    Image.new('RGB',(100,200),'white').save(stream,format='PNG');payload=stream.getvalue()
    analyzer=SimpleNamespace(calls=0,responses=0,last_diagnostic={})
    def analyze(*args,**kwargs):
        analyzer.calls+=2;analyzer.responses+=2
        return readings(),dict(basis='automatic_normal',payload_sha256=sha256(payload).hexdigest())
    analyzer.analyze=analyze
    sizes=[]
    def extract(png,mime):
        with Image.open(BytesIO(png))as image:sizes.append(image.size)
        return SimpleNamespace(status='extracted',observation_complete=True,text='Synthetic full page')
    monkeypatch.setattr(module,'_extract_receipt_text',extract)
    monkeypatch.setattr(module,'evaluate_receipt_privacy',lambda *_:SimpleNamespace(
        classification='medical'if sensitive else'normal',buyback_evidence=False))
    runtime=module.ReadonlyPageReceipts(lambda *_:p,lambda *_:RAW,lambda *_:None,analyzer,CATEGORIES,completion_drafts=True)
    if sensitive:
        with pytest.raises(ReceiptPrivacyBlocked):runtime._analyze(p,payload,{},None,object())
    else:
        report=runtime._analyze(p,payload,{},None,object())
        assert report['status']=='would_import' and report['gemini_calls']==2
        assert report['manifest']['source']['page_count']==5
        record=report['item_records'][0]
        assert evaluate(record,fields(record),CATEGORIES)['status']=='ready_to_confirm'
        assert report['reading_diagnostic'][0][0]['bbox']['right']==.5
        assert report['manifest']['units'][0]['bbox']['right']==1
    assert sizes==[(100,200)]
