from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from hashlib import sha256
import pytest
from PIL import Image
from app import receipt_settlement_ocr as module
from app.receipt_printed_discounts import positioned_facts
from app.receipt_privacy_gate import ReceiptPrivacyBlocked
from app.drive_run_state import StateError


def tokens():
    rows=[('★割引(10%)','-100'),('小計','￥１,０００'),('税込金额合計','¥1,080'),
          ('買物袋持参割','-10'),('合計','¥1,070'),('8%税抜対象额','¥991'),('8%税额','¥79')]
    return [dict(text=text,box=(10 if col==0 else 400,10+row*40+col,250 if col==0 else 550,30+row*40+col),
                 confidence=99) for row,pair in enumerate(rows) for col,text in enumerate(pair)]


def payload():
    stream=BytesIO();Image.new('RGB',(600,400),'white').save(stream,format='PNG');return stream.getvalue()


def test_same_line_printed_fields_keep_price_positions_and_exact_label_variants(monkeypatch):
    monkeypatch.setenv('KAKEIBO_LOCAL_OCR_ENABLED','true')
    original=tokens();before=deepcopy(original)
    monkeypatch.setattr(module,'read_tokens',lambda image:original)
    text=module.settlement_text(payload());facts,proof=positioned_facts(text)
    assert '税込金額合計¥1,080' in text and '8%税額¥79' in text
    assert facts.tax==80 and proof.before_net==(-100,) and proof.after_gross==(-10,)
    assert original==before


@pytest.mark.parametrize('change',['low_amount_confidence','overlap','ambiguous_height','outside','noninteger_box','bad_confidence'])
def test_ambiguous_or_invalid_financial_observations_never_supply_partial_evidence(monkeypatch,change):
    monkeypatch.setenv('KAKEIBO_LOCAL_OCR_ENABLED','true');values=tokens()
    if change=='low_amount_confidence':values[3]['confidence']=84
    elif change=='overlap':values[3]['box']=(200,51,550,71)
    elif change=='ambiguous_height':values[3]['box']=(400,31,550,91)
    elif change=='outside':values[3]['box']=(400,51,650,71)
    elif change=='noninteger_box':values[3]['box']=(400.,51,550,71)
    else:values[3]['confidence']=float('nan')
    monkeypatch.setattr(module,'read_tokens',lambda image:values)
    observed=module.settlement_text(payload())
    if observed is not None:
        with pytest.raises(StateError):positioned_facts(observed)


def test_unrelated_logo_overlap_does_not_authorize_or_prevent_financial_rows(monkeypatch):
    monkeypatch.setenv('KAKEIBO_LOCAL_OCR_ENABLED','true')
    values=tokens()+[dict(text='Logo',box=(10,320,150,350),confidence=90),
                     dict(text='Other logo',box=(130,320,300,350),confidence=90)]
    monkeypatch.setattr(module,'read_tokens',lambda image:values)
    text=module.settlement_text(payload())
    assert 'Logo Other logo' in text and positioned_facts(text)[0].tax==80


def test_local_secondary_ocr_keeps_sensitive_and_runtime_boundaries(monkeypatch):
    values=tokens()+[dict(text='診療費',box=(10,320,150,350),confidence=99)]
    calls=[]
    def read(image):calls.append(image.size);return values
    monkeypatch.setattr(module,'read_tokens',read)
    monkeypatch.delenv('KAKEIBO_LOCAL_OCR_ENABLED',raising=False)
    assert module.settlement_text(payload()) is None and calls==[]
    monkeypatch.setenv('KAKEIBO_LOCAL_OCR_ENABLED','true')
    with pytest.raises(ReceiptPrivacyBlocked):module.settlement_text(payload())
    assert calls==[(600,400)]


def test_secondary_numbers_come_only_from_the_same_receipt_region(monkeypatch):
    from app.page_receipt_model import Box
    monkeypatch.setenv('KAKEIBO_LOCAL_OCR_ENABLED','true');seen=[]
    def read(image):seen.append(image.size);return tokens()
    monkeypatch.setattr(module,'read_tokens',read)
    stream=BytesIO();Image.new('RGB',(600,800),'white').save(stream,format='PNG')
    text=module.settlement_text(stream.getvalue(),Box(left=0,top=0,right=1,bottom=.5))
    assert seen==[(600,400)] and positioned_facts(text)[0].tax==80


@pytest.mark.parametrize('voucher',[False,True])
def test_actual_readonly_pipeline_uses_local_evidence_without_ai_retry_or_posting(monkeypatch,voucher):
    from app import page_receipt_readonly as runtime
    from app.page_receipt_model import PageUnit,PageReceiptExtraction
    from test_pdf_intake_authority import page,RAW
    from test_receipt_printed_discounts import raw
    from test_receipt_settlement import CAT
    monkeypatch.setenv('KAKEIBO_LOCAL_OCR_ENABLED','true')
    observations=tokens()+([dict(text='商品券利用500',box=(10,320,250,350),confidence=99)] if voucher else [])
    monkeypatch.setattr(module,'read_tokens',lambda image:observations)
    monkeypatch.setattr(runtime,'unit_observations',lambda *_:({1:'Unreadable footer'},
        {1:SimpleNamespace(classification='normal',buyback_evidence=False)}))
    reading=PageReceiptExtraction.model_validate(dict(receipts=[dict(bbox=dict(left=0,top=0,right=1,bottom=1),
        receipt=raw().model_dump(),item_boxes=[])],separation_complete=True,
        mixed_page_kind_suspected=False,cross_page_continuation_suspected=False))
    analyzer=SimpleNamespace(calls=0,responses=0,cached_responses=2,last_diagnostic={})
    analyzer.analyze=lambda *args,**kwargs:([deepcopy(reading),deepcopy(reading)],dict(basis='automatic_normal'))
    p=PageUnit.model_validate(page(classification='normal'))
    runner=runtime.ReadonlyPageReceipts(lambda *_:p,lambda *_:RAW,lambda *_:None,analyzer,CAT,completion_drafts=True)
    report=runner._analyze(p,payload(),dict(accounting_allowed=False),None,None)
    assert report['status']==('would_need_review' if voucher else 'would_import') and report['accounting_allowed'] is False
    assert [i['amount'] for i in report['units'][0]['parsed']['items']]==[500,600,-100,-10,80]
    assert report['completion_drafts'][0]['hard_issues']==(['settlement_classification_required'] if voucher else [])
    assert report['gemini_calls']==0 and report['gemini_cached_responses']==2

    if voucher:
        from app.receipt_item_review import evaluate,fields
        from app.receipt_item_confirmation import ConfirmedItems
        from app.receipt_settlement import COUPON_ADVERTISEMENT_NOTE
        from app.page_receipt_model import digest
        from uuid import uuid4
        record=report['item_records'][0];current=fields(record)
        current.update(action='記帳する',structure_confirmation='確認済み',memo=COUPON_ADVERTISEMENT_NOTE)
        current['items'][0]['name']='原本で訂正した商品名'
        assert 'settlement_classification_required' in evaluate(record,current,CAT)['issues']
        proof=ConfirmedItems(str(uuid4()),record['digest'],'a'*64,digest(current),
            digest(record['legacy']['identity']),'b'*64,100,'c'*64)
        verified=evaluate(record,current,CAT,confirmation=proof)
        assert verified['status']=='ready_to_confirm' and verified['item_sum']==1070
        for change in ('discount','voucher_product'):
            invalid=deepcopy(current)
            invalid['items'][2 if change=='discount' else 0]['name']='別の値引' if change=='discount' else '商品券'
            bound=ConfirmedItems(proof.request_id,record['digest'],'a'*64,digest(invalid),
                digest(record['legacy']['identity']),'b'*64,100,'c'*64)
            assert 'settlement_classification_required' in evaluate(record,invalid,CAT,confirmation=bound)['issues']
