"""Value-free receipt API telemetry. No retry, authority, state or writer."""
from hashlib import sha256
from .receipt_timing import timed
import re,sys,time
from .gemini_errors import gemini_api_status,is_gemini_api_error

PREFIX='KAKEIBO_GEMINI_DIAG '
MODELS={'gemini-3.6-flash','gemini-3.5-flash-lite','gemini-2.5-flash','gemini-2.5-pro','gemini-2.0-flash','unlisted_model'}
MIMES={'text/plain','image/png','image/jpeg','application/pdf','unknown'}
CLASSES={'none','APIError','APIStatusError','ServerError','ClientError','InternalServerError','ServiceUnavailableError','ReadTimeout','TimeoutError','ConnectionError','ValidationError','OtherError'}
FIELDS=('model','stage','mime_type','input_bytes','elapsed_ms','retry_count','reading','http_status','status_source','error_type','exception_class','request_id_sha256')

def safe(value):
    if type(value)is not dict or set(value)!=set(FIELDS):return None
    if any(type(value[k])is not str for k in ('model','stage','mime_type','status_source','error_type','exception_class','request_id_sha256')):return None
    if (value['model']not in MODELS or value['stage']not in {'api','response_schema','pdf_decode','pdf_render','privacy_observation'}
            or value['mime_type']not in MIMES or value['exception_class']not in CLASSES
            or value['status_source']not in {'http_response','sdk_error','sdk_returned','unavailable'}
            or value['error_type']not in {'none','gemini_api','transport','validation','local','other'}):return None
    for key,upper in (('input_bytes',100*1024*1024),('elapsed_ms',3600000),('retry_count',6),('reading',3)):
        if type(value[key])is not int or not 0<=value[key]<=upper:return None
    status=value['http_status']
    if status!='none'and(type(status)is not int or not 100<=status<=599):return None
    request=value['request_id_sha256']
    if type(request)is not str or request!='none'and not re.fullmatch('[a-f0-9]{64}',request):return None
    return {k:value[k]for k in FIELDS}

def line(value):
    checked=safe(value)
    return PREFIX+' '.join(k+'='+str(checked[k])for k in FIELDS)if checked else None

def records(text):
    """Only exact, bounded telemetry crosses the captured child boundary."""
    if type(text)is not str:return []
    out=[]
    for source in text.splitlines():
        if len(source)>1200 or not source.startswith(PREFIX):continue
        pairs=source[len(PREFIX):].split(' ')
        if len(pairs)!=len(FIELDS)or any(p.count('=')!=1 for p in pairs):continue
        values=dict(p.split('=',1)for p in pairs)
        if len(values)!=len(pairs):continue
        for key in ('input_bytes','elapsed_ms','retry_count','reading','http_status'):
            if re.fullmatch('[0-9]{1,10}',values.get(key,'')):values[key]=int(values[key])
        checked=safe(values)
        if checked is not None:out.append(checked)
        if len(out)==1000:break
    return out

def request_digest(value):
    """Correlate a known request-ID field without logging any header value."""
    try:
        candidates=[getattr(value,'request_id',None)]
        response=getattr(value,'response',None)
        if response is None:response=getattr(value,'sdk_http_response',None)
        headers=getattr(response,'headers',None)
        if headers is not None:
            candidates += [headers.get(k)for k in ('x-goog-request-id','x-request-id','request-id')]
        for candidate in candidates:
            if (type(candidate)is str and re.fullmatch('[A-Za-z0-9_-]{8,128}',candidate)
                    and not candidate.startswith(('AIza','ghp_','gho_','ghu_','ghs_','ghr_','github_pat_'))):
                return sha256(candidate.encode('utf8')).hexdigest()
    except Exception:pass
    return 'none'

def status(value,*,error=False):
    try:
        response=getattr(value,'response',None)
        if response is None:response=getattr(value,'sdk_http_response',None)
        code=getattr(response,'status_code',None)
        if type(code)is int and 100<=code<=599:return code,'http_response'
    except Exception:pass
    if not error:return 200,'sdk_returned'
    code=gemini_api_status(value)
    return (code,'sdk_error')if code is not None else('none','unavailable')

@timed('gemini')
def observe(operation,*,model,mime_type,input_bytes,reading=1,emit=None,clock=time.monotonic):
    """Return the exact SDK result or rethrow the original exception once.

    Telemetry failure cannot turn a returned response into an unknown request,
    change typed error handling, or authorize another send.
    """
    def report(result=None,error=None):
        try:
            from .gemini_read_retry import retry_index
            code,source=status(error if error is not None else result,error=error is not None)
            name=type(error).__name__ if error is not None else 'none'
            value=dict(model=model if model in MODELS else'unlisted_model',stage='api',mime_type=mime_type if mime_type in MIMES else'unknown',
                input_bytes=input_bytes,elapsed_ms=max(0,min(3600000,int((clock()-started)*1000))),retry_count=retry_index(),reading=reading,
                http_status=code,status_source=source,error_type='none'if error is None else'gemini_api'if is_gemini_api_error(error)else'transport',
                exception_class=name if name in CLASSES else'OtherError',request_id_sha256=request_digest(error if error is not None else result))
            rendered=line(value)
            if rendered is not None:
                if emit is None:print(rendered,file=sys.stderr,flush=True)
                else:emit(rendered)
        except Exception:pass
    try:started=clock()
    except Exception:started=0
    try:result=operation()
    except Exception as error:
        report(error=error)
        raise
    report(result=result)
    return result
