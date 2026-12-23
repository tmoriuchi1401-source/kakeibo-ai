"""Bounded local settlement lines from the existing pinned OCR, no AI IO."""
from io import BytesIO
import math,re,unicodedata
from PIL import Image
from .receipt_local_ocr import enabled,read_tokens
from .receipt_pdf_units import MAX_PAGE_PIXELS
from .receipt_privacy_gate import ReceiptPrivacyBlocked
from .receipt_unruled_policy import text_compatible


def _aligned(a,b):
    x,y,r,s=a['box'];u,v,w,z=b['box']
    height=min(s-y,z-v)
    return (max(s-y,z-v)<=2*height and min(s,z)-max(y,v)>=height*.55
            and abs((y+s-v-z)/2)<=height*.35)


def _lines(tokens,width,height):
    if not 0<len(tokens)<=2000:return None
    for token in tokens:
        if (type(token)is not dict or type(token.get('text'))is not str
                or not 1<=len(token['text'])<=1000 or len(token.get('box',()))!=4
                or any(type(n)is not int for n in token['box'])
                or type(token.get('confidence'))not in (int,float)
                or not math.isfinite(token['confidence']) or not 0<=token['confidence']<=100):return None
        l,t,r,b=token['box']
        if not 0<=l<r<=width or not 0<=t<b<=height:return None
    groups=[];work=0
    for token in sorted(tokens,key=lambda t:((t['box'][1]+t['box'][3])/2,t['box'][0])):
        choices=[]
        for group in groups[-2:]:
            work+=len(group)
            if work>50000:return None
            aligned=[_aligned(token,old) for old in group]
            if any(aligned):
                if not all(aligned):return None
                choices.append(group)
        if len(choices)>1:return None
        if choices:choices[0].append(token)
        else:groups.append([token])
    result=[]
    for group in groups:
        ordered=sorted(group,key=lambda t:t['box'][0])
        overlap=any(a['box'][2]-b['box'][0]>.05*min(a['box'][2]-a['box'][0],b['box'][2]-b['box'][0])
                    for a,b in zip(ordered,ordered[1:]))
        line=' '.join(t['text'].strip() for t in ordered)
        compact=unicodedata.normalize('NFKC',re.sub(r'\s+','',line))
        # These are exact financial-label variants, never product-name folding.
        financial=re.fullmatch(r'(?:小計(?:[0-9]+点)?|本体合計(?:\([^\n]*\))?|総合計|税込金[額额]合計|合計|消費税|税[額额]|[0-9]+%(?:税抜対象[額额]|税[額额]))[:：]?¥?[-−▲△]?[0-9][0-9,]*円?',compact)
        negative=re.search(r'(?:^|\s|¥)[-−▲△][0-9][0-9,]*\s*円?\s*$',line)
        included=re.search('内税|税含|税込価格',line)
        price=re.match(r'^[★*]?(?:割引|値引|買物袋)',compact)
        voucher=re.search('商品券|お買物券|ポイント券|クーポン|ギフト券',line)
        fiscal_prefix=re.match(r'^(?:小計|本体合計|総合計|税込金[額额]合計|合計|消費税|税[額额]|[0-9]+%(?:税抜対象[額额]|税[額额]))',compact)
        relevant=financial or negative or included or price or voucher
        if overlap and (fiscal_prefix or relevant):return None
        if relevant and min(t['confidence'] for t in ordered)<85:return None
        if financial:
            line=re.sub(r'^税込金额合計','税込金額合計',compact)
            line=re.sub(r'^([0-9]+%)税抜対象额',r'\1税抜対象額',line)
            line=re.sub(r'^([0-9]+%)?税额',r'\1税額',line)
        result.append(line)
    text='\n'.join(result)
    return text if len(text)<=100000 else None


def settlement_text(payload,box=None):
    if not enabled():return None
    try:
        with Image.open(BytesIO(payload)) as image:
            if image.mode!='RGB' or image.width*image.height>MAX_PAGE_PIXELS:return None
            if box is not None:
                from .page_receipt_model import Box
                if type(box)is not Box:return None
                checked=Box.model_validate(box.model_dump())
                region=(math.floor(checked.left*image.width),math.floor(checked.top*image.height),
                        math.ceil(checked.right*image.width),math.ceil(checked.bottom*image.height))
            else:region=(0,0,image.width,image.height)
            with image.crop(region) as pixels:
                tokens=read_tokens(pixels)
                text=_lines(tokens,pixels.width,pixels.height)
    except Exception:return None
    if text and not text_compatible(text):raise ReceiptPrivacyBlocked()
    return text
