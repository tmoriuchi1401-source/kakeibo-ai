"""Optional receipt labels never create purchase identity or another AI read."""
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app.receipt_validation import payment_label
from app.pdf_receipt_policy import apply_receipt_policy
from app.receipt_plan.models import ReceiptResult

@pytest.mark.parametrize('raw,expected',[(None,'不明'),('','不明'),('unknown','不明'),('SmartCode','Smart Code'),
    ('smart code','Smart Code'),('クレジット','クレジットカード'),('電子マネー','電子マネー'),('au PAY','au PAY')])
def test_only_optional_generic_labels_are_canonicalized(raw,expected):
    assert payment_label(raw)==expected


@pytest.mark.parametrize('label,text,expected',[
    ('au PAY','支払方法：Smart Code','Smart Code'),
    ('PayPay','支払方法：現金','現金'),
    ('','支払方法：電子マネー','電子マネー'),
    ('クレジット','VISA','クレジットカード'),
    ('SmartCode','Smart Code','Smart Code'),
    ('au PAY','Smart Code利用可能','不明'),
    ('au PAY','ご利用可能な支払方法：Smart Code','不明'),
    ('au PAY','支払方法：Smart Code／PayPay','不明'),
    ('auPAY','au PAY','auPAY'),
    ('','お支払い方法：Smart Code 1,000円','Smart Code'),
    ('','','不明')])
def test_printed_optional_label_is_preserved_without_a_financial_hold(label,text,expected):
    parsed=ReceiptResult(date='2026-10-01',merchant='Synthetic shop',total=100,payment_method=label,
        items=[dict(name='Product',quantity=1,amount=100,major_category='食費',minor_category='食品')])
    issues,checks=apply_receipt_policy(parsed,[('食費','食品')],text=text)
    assert issues==[] and parsed.payment_method==expected and checks['total_matches']
    assert parsed.total==100 and len(parsed.items)==1


@pytest.mark.parametrize('payment',[None,'',{'unreadable':True},'SmartCode'])
def test_unknown_payment_does_not_trigger_another_ai_request(monkeypatch,payment):
    from app.gemini_ai import GeminiAI
    from app import receipt_privacy_gate
    from app.receipt_text_extraction import _ReceiptTextExtraction
    monkeypatch.setattr(receipt_privacy_gate,'_extract_receipt_text',lambda *_:_ReceiptTextExtraction(
        'extracted','image_ocr','レシート 商品 合計 100円'))
    value=dict(date='2026-10-01',merchant='Synthetic shop',total=100,payment_method=payment,
        items=[dict(name='Product',quantity=1,amount=100,major_category='食費',minor_category='食品')])
    create=Mock(return_value=SimpleNamespace(output_text=json.dumps(value)))
    ai=object.__new__(GeminiAI);ai.model='synthetic';ai.client=SimpleNamespace(interactions=SimpleNamespace(create=create))
    parsed=ai.analyze_receipt(b'synthetic','image/png',[('食費','食品')],known_source_classification='normal')
    assert parsed.payment_method==('Smart Code' if payment=='SmartCode' else '不明')
    assert create.call_count==1
