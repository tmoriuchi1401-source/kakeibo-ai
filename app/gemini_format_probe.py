"""Independent synthetic format controls; no production store or writer exists."""
from contextlib import closing,redirect_stderr
from .receipt_timing import session, timed, unmeasured
from copy import deepcopy
from hashlib import sha256
from io import BytesIO,StringIO
from pathlib import Path
from types import SimpleNamespace
import base64,json,time
import pypdfium2 as pdfium
from PIL import Image
from . import gemini_pdf_probe as native
from .gemini_diagnostics import observe
from .gemini_errors import gemini_api_status

MODEL='gemini-3.5-flash-lite'
PNG_SHA256='145a1a498ed2063124e1e1fa32ac1d7884c2a5a4da825c72de58e74465c65fd3'
CASES=('A_text','B_png','B_jpeg','D_pdf_image','E_pdf')
MAX_WIRE_CALLS=10
START_BUDGET_SECONDS=720
# Exact printed first-page recipe used to create the pinned image-only PDF.
# It is fabricated test data, not OCR, a model response or a real receipt.
FIRST_PAGE_TEXT='\n'.join([
    'SYNTHETIC TEST - NOT A REAL PURCHASE','架空レシート：検証専用・記帳禁止',
    '店舗 TEST STORE 1','2000-01-02','商品 TEST APPLE    100円','商品 TEST MILK    200円',
    '小計 300円','合計 TOTAL 300円','税込 / 現金','ALL VALUES ARE FABRICATED',
])

class ProbeBudgetExceeded(Exception):pass

@timed('pdf_decode')
def local_control(*,clock=time.monotonic):
    """C: decode/render only, with the existing fixed public synthetic PDF."""
    from .receipt_pdf_units import _render_png
    raw=(Path(__file__).resolve().parents[1]/'tests/fixtures/synthetic-recovery-validation.pdf').read_bytes()
    if sha256(raw).hexdigest()!=native.FIXTURE_SHA256:raise ValueError('synthetic_fixture_changed')
    started=clock();images=[]
    with pdfium.PdfDocument(raw)as document:
        if len(document)!=2:raise ValueError('synthetic_page_count_changed')
        for index in range(len(document)):
            with closing(document[index])as page:images.append(_render_png(page))
    return dict(raw=raw,images=images,text=FIRST_PAGE_TEXT,elapsed_ms=max(0,int((clock()-started)*1000)))

@unmeasured
def template():
    """Capture the existing prompt/schema using local mock responses, no API."""
    from .gemini_probe import run_normal_page_probe
    wire=dict(receipts=[dict(bbox=[0,0,1000,1000],item_boxes=[],receipt=dict(date='2026-01-02',total=300,
        items=[dict(name='Apple',amount=100,major_category='食費',minor_category='食料品'),
               dict(name='Milk',amount=200,major_category='食費',minor_category='食料品')]))],
        separation_complete=True,mixed_page_kind_suspected=False,cross_page_continuation_suspected=False)
    requests=[]
    def capture(**kwargs):
        requests.append(deepcopy(kwargs));return SimpleNamespace(output_text=json.dumps(wire))
    client=SimpleNamespace(interactions=SimpleNamespace(create=capture))
    # Suppress mock-only telemetry; only actual wire calls may enter diagnostics.
    with redirect_stderr(StringIO()):result=run_normal_page_probe(client,emit=lambda _:None,model=MODEL)
    if result!=0 or len(requests)!=2 or requests[0]!=requests[1]:raise ValueError('synthetic_template_changed')
    return requests[0]

def summary(case,*,outcome,status='none',stage='api',calls=0,responses=0,input_bytes=0,elapsed_ms=0):
    # All strings are fixed internal labels. No model output/header/body is used.
    formats={'A_text':'text/plain','B_png':'image/png','B_jpeg':'image/jpeg','C_local':'application/pdf','D_pdf_image':'image/png','E_pdf':'application/pdf'}
    return dict(case=case,model='none'if case=='C_local'else MODEL,outcome=outcome,http_status=status,stage=stage,
        source_format=formats[case],api_format='none'if case=='C_local'else'image/png'if case=='E_pdf'else formats[case],
        calls=calls,responses=responses,input_bytes=input_bytes,elapsed_ms=elapsed_ms,
        financial_writes=0,original_operations=0)

def emit_summary(value,emit):
    emit('KAKEIBO_FORMAT_CASE '+' '.join(k+'='+str(v)for k,v in value.items()))

@session('synthetic')
def run(factory,*,emit=print,sleep=time.sleep,clock=time.monotonic):
    """Fresh identically configured client per case, <=10 wire calls total.

    A/B/D use one controlled request each. E retains the normal PDF engine's
    two readings and finite retry; first-page pixel equivalence to D is reported.
    A 12-minute admission budget leaves room inside the existing 15-minute job.
    """
    started=clock();results=[];total=[0]
    try:sample=local_control(clock=clock)
    except Exception:
        emit_summary(summary('C_local',outcome='local_prepare_failed',stage='pdf_render'),emit)
        return 1
    emit_summary(summary('C_local',outcome='valid',stage='pdf_render',input_bytes=len(sample['raw']),elapsed_ms=sample['elapsed_ms']),emit)
    base=template();rendered_png=sample['images'][0]
    png=(Path(__file__).resolve().parents[1]/'tests/fixtures/synthetic-format-baseline.png').read_bytes()
    if sha256(png).hexdigest()!=PNG_SHA256:raise ValueError('synthetic_image_fixture_changed')
    with Image.open(BytesIO(png))as image:
        with image.convert('RGB')as rgb:
            output=BytesIO();rgb.save(output,format='JPEG',quality=95);jpeg=output.getvalue()
    variants={
        'A_text':('text/plain',sample['text'].encode()),'B_png':('image/png',png),
        'B_jpeg':('image/jpeg',jpeg),'D_pdf_image':('image/png',rendered_png),
    }
    stop=False
    for index,case in enumerate(CASES):
        if stop:break
        if index:sleep(15)
        if clock()-started>=START_BUDGET_SECONDS:
            emit_summary(summary(case,outcome='not_started_budget'),emit);break
        try:client=factory()
        except Exception:
            emit_summary(summary(case,outcome='setup_failed',stage='client_setup'),emit);return 1
        calls=[0];responses=[0];statuses=[];case_start=clock();first_native_equal=[None];budget_hit=[False]
        source_size=len(sample['raw'])if case=='E_pdf'else len(variants[case][1])
        create=client.interactions.create
        def wire(**kwargs):
            if total[0]>=MAX_WIRE_CALLS or clock()-started>=START_BUDGET_SECONDS:
                budget_hit[0]=True
                raise ProbeBudgetExceeded()
            if kwargs['model']!=MODEL or kwargs['response_format']!=base['response_format']or kwargs['input'][0]!=base['input'][0]:
                raise ValueError('synthetic_API_settings_changed')
            if case=='E_pdf':
                image=base64.b64decode(kwargs['input'][1]['data'],validate=True)
                if first_native_equal[0]is None:first_native_equal[0]=image==rendered_png
            total[0]+=1;calls[0]+=1
            try:value=create(**kwargs)
            except Exception as error:
                statuses.append(gemini_api_status(error));raise
            responses[0]+=1;statuses.append(200);return value
        try:
            if case=='E_pdf':
                proxy=SimpleNamespace(interactions=SimpleNamespace(create=wire));native_result=[]
                code=native.run(proxy,emit=lambda value:native_result.append(json.loads(value)))
                row=summary(case,outcome='valid'if code==0 else'analysis_deferred',calls=calls[0],responses=responses[0],
                    status=next((s for s in reversed(statuses)if s is not None),'none'),input_bytes=len(sample['raw']))
                row['same_first_page_pixels']=int(first_native_equal[0]is True)
                if any(v.get('outcome')=='local_privacy_held'for v in native_result):
                    row.update(outcome='local_privacy_held',stage='privacy_observation')
                if any(v.get('financial_writes')!=0 or v.get('original_operations')!=0 for v in native_result):raise AssertionError('synthetic_write_forbidden')
            else:
                mime,data=variants[case];kwargs=deepcopy(base)
                kwargs['input']=[kwargs['input'][0],dict(type='text',text=data.decode())]if case=='A_text'else[
                    kwargs['input'][0],dict(type='image',mime_type=mime,data=base64.b64encode(data).decode())]
                response=observe(lambda:wire(**kwargs),model=MODEL,mime_type=mime,input_bytes=len(data))
                from .page_receipt_ai import parse_wire_response
                try:parse_wire_response(response.output_text);outcome='valid';stage='api'
                except Exception:outcome='response_schema';stage='response_schema'
                row=summary(case,outcome=outcome,status=200,stage=stage,calls=calls[0],responses=responses[0],input_bytes=len(data))
        except Exception as error:
            status=gemini_api_status(error)
            row=summary(case,outcome='budget_deferred'if isinstance(error,ProbeBudgetExceeded)else'api_error'if status else'local_or_transport_error',
                status=status if status is not None else'none',calls=calls[0],responses=responses[0])
            row['input_bytes']=source_size
        finally:
            try:client.close()
            except Exception:pass
        if budget_hit[0]:row.update(outcome='budget_deferred',stage='admission_budget')
        row['elapsed_ms']=max(0,int((clock()-case_start)*1000));results.append(row);emit_summary(row,emit)
        if any(s in(401,402,403,429)for s in statuses):stop=True
    emit('KAKEIBO_FORMAT_TOTAL wire_calls='+str(total[0])+' financial_writes=0 original_operations=0')
    return 0 if len(results)==5 and all(r['outcome']=='valid'for r in results)else 1
