from types import SimpleNamespace
import pytest
from app import receipt_timing as t
from app.receipt_work_window import WorkWindow

def active(phase='execution',clock=lambda:0,emit=None):
    rows=[]
    observer=t.Observer(phase,clock=clock,emit=emit or rows.append)
    return observer,t._ACTIVE.set(observer),rows

def test_nested_exclusive_time_and_opaque_entity_relationships():
    now=[0];observer,token,rows=active(clock=lambda:now[0])
    @t.timed('local_ocr')
    def child():now[0]+=2
    @t.timed('privacy',level='source',key_arg=0)
    def parent(source):
        now[0]+=1;child();now[0]+=1
        return source
    try:
        secret='owner@example.invalid/PRIVATE-FILE-ID'
        assert parent(secret)==secret
        data=t.records('\n'.join(rows))
        assert [(r['stage'],r['elapsed_ms'],r['exclusive_ms'])for r in data]==[('local_ocr',2000,2000),('privacy',4000,2000)]
        assert all(r['source']==1 and r['level']=='source'for r in data)
        assert secret not in '\n'.join(rows) and observer.current=={'source':0,'page':0,'unit':0}
    finally:t._ACTIVE.reset(token)

def test_pages_and_units_from_different_sources_do_not_merge():
    observer,token,rows=active()
    try:
        for sid in ('source-one','source-two'):
            t.select('source',sid);t.select('page',2);t.select('unit','same-index')
            t.event('execution',outcome='deferred',reason='time_start')
        values=t.records('\n'.join(rows))
        assert [(r['source'],r['page'],r['unit'])for r in values]==[(1,1,1),(2,2,2)]
        assert all(r['event_type']=='deferral'for r in values)
    finally:t._ACTIVE.reset(token)

def test_keyword_calls_keep_the_same_entity_and_do_not_expose_identifier():
    observer,token,rows=active()
    @t.timed('drive_read',level='source',key_arg=0)
    def read(source_id):return source_id
    try:
        assert read('private-id')==read(source_id='private-id')
        assert [r['source']for r in t.records('\n'.join(rows))]==[1,1]
        assert 'private-id'not in '\n'.join(rows)
    finally:t._ACTIVE.reset(token)


def test_optional_diagnostic_metadata_never_becomes_business_precondition():
    class Broken:
        def __getitem__(self,key):raise AssertionError('private data must not escape')
        def get(self,*args):raise AssertionError('private data must not escape')
    for observed in (False,True):
        observer,token,rows=active()
        if not observed:t._ACTIVE.reset(token)
        try:
            t.select_from('source',Broken(),'id')
            t.select_page(Broken())
            t.select_page_at(Broken(),'missing')
        finally:
            if observed:t._ACTIVE.reset(token)


@pytest.mark.parametrize('observed',[False,True])
def test_existing_unknown_source_isolation_with_and_without_observation(monkeypatch,observed):
    from test_receipt_scan_pdf_reviews import test_unknown_original_does_not_consume_analysis_slots_or_stop_another_original
    observer,token,rows=active()
    if not observed:t._ACTIVE.reset(token)
    try:test_unknown_original_does_not_consume_analysis_slots_or_stop_another_original(monkeypatch)
    finally:
        if observed:t._ACTIVE.reset(token)

@pytest.mark.parametrize('kind,elapsed,attempts',[
    ('prepare',119,0),('prepare',120,0),('analysis',239,0),('analysis',240,0),
    ('work',299,0),('write',300,0),('projection',599,0),('projection',600,0),
    ('analysis',10,219),('analysis',10,220),('analysis',300,220)])
def test_admission_observation_preserves_exact_existing_predicate(kind,elapsed,attempts):
    reads=[]
    db=SimpleNamespace(sheet_read_metrics=lambda:reads.append(1)or{'attempts':attempts})
    observer,token,rows=active()
    calls=[]
    clock=lambda:calls.append(1)or elapsed
    window=WorkWindow({'RECEIPT_WORK_WINDOW_START':'0'},clock=clock,db=db)
    try:
        limit={'prepare':120,'analysis':300,'work':300,'write':300,'projection':600}[kind]
        reserve=600 if kind=='analysis'else 120 if kind in ('write','projection')else 0
        expected=elapsed<limit and 840-elapsed>=reserve and attempts<220
        assert window.can_start(kind)is expected
        assert len(calls)==2 and len(reads)==1
        row=t.records('\n'.join(rows))[0]
        assert row['event_type']=='admission' and row['outcome']==('allowed'if expected else'deferred')
        assert row['finish_reserve_blocked']==int(840-elapsed<reserve)
        assert row['sheet_attempts_blocked']==int(attempts>=220)
        assert row['gemini_attempts']==0
    finally:t._ACTIVE.reset(token)

def test_failures_in_clock_or_output_cannot_repeat_or_replace_business_error():
    original=RuntimeError('secret prompt and response')
    calls=[]
    @t.timed('gemini')
    def operation():calls.append(1);raise original
    for failing in ('clock','emit'):
        def fail(*a):raise OSError('private transport error')
        observer,token,rows=active(clock=fail if failing=='clock'else lambda:0,emit=fail)
        try:
            with pytest.raises(RuntimeError)as result:operation()
            assert result.value is original
        finally:t._ACTIVE.reset(token)
    assert len(calls)==2

def test_session_is_receipt_only_and_resets_after_exception(capsys):
    @t.timed('drive_read')
    def read():return object()
    assert read()is not None
    assert capsys.readouterr().err==''
    @t.session('synthetic')
    def run():read();raise ValueError('private data')
    with pytest.raises(ValueError):run()
    rows=t.records(capsys.readouterr().err)
    assert [r['stage']for r in rows]==['drive_read','execution']
    assert rows[-1]['outcome']=='raised' and t._ACTIVE.get()is None

def test_parser_and_output_are_closed_bounded_and_value_free():
    observer,token,rows=active()
    try:
        for _ in range(2100):t.event('execution')
        assert len(rows)==2000 and len(t.records('\n'.join(rows)))==2000
        assert not t.records(rows[0]+' email=owner@example.invalid')
        assert not t.records(rows[0].replace('stage=execution','stage=private_file_name'))
        assert not t.records(rows[0].replace('entity=0','entity=True'))
    finally:t._ACTIVE.reset(token)

def test_retry_wait_has_separate_duration_and_finite_attempt_count():
    from app.gemini_read_retry import read
    from google.genai.errors import ServerError
    now=[0];observer,token,rows=active(clock=lambda:now[0]);calls=[]
    @t.timed('gemini')
    def operation():
        calls.append(1)
        if len(calls)<3:raise ServerError(503,{'error':{'message':'secret body'}})
        return 'exact result'
    def sleeper(seconds):now[0]+=seconds
    try:
        assert read(operation,sleep=sleeper,jitter=lambda *args:0)=='exact result'
        data=t.records('\n'.join(rows))
        assert len(calls)==3
        assert [r['elapsed_ms']for r in data if r['stage']=='retry_wait']==[2000,4000]
        assert observer.gemini_attempts==3
        assert 'secret'not in '\n'.join(rows)
    finally:t._ACTIVE.reset(token)


def test_shared_drive_get_retry_and_wait_are_timed_without_touching_writes(monkeypatch):
    from app.drive_run_state import DriveStateTransport
    from googleapiclient.errors import HttpError
    from httplib2 import Response
    import time
    now=[0];observer,token,rows=active(clock=lambda:now[0]);calls=[]
    response=object();error=HttpError(Response({'status':'503'}),b'{"error":{"message":"private body"}}')
    def execute(*,num_retries):
        calls.append(num_retries)
        if len(calls)<3:raise error
        return response
    monkeypatch.setattr(time,'sleep',lambda seconds:now.__setitem__(0,now[0]+seconds))
    try:
        assert DriveStateTransport._read_request(SimpleNamespace(execute=execute))is response
        assert calls==[0,0,0]
        data=t.records('\n'.join(rows))
        assert [r['elapsed_ms']for r in data if r['stage']=='retry_wait']==[500,1000]
        assert [r['elapsed_ms']for r in data if r['stage']=='drive_read']==[1500]
        assert 'private'not in '\n'.join(rows)
    finally:t._ACTIVE.reset(token)
