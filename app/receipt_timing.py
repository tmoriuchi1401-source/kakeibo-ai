"""Bounded, value-free timing for receipt diagnostics; no execution authority.

Only an explicit receipt/synthetic session enables observers. Entity numbers
are local to that process: document IDs, hashes, page contents and errors never
leave the observer. Nested durations expose exclusive time without double count.
"""
from contextvars import ContextVar
from functools import wraps
from inspect import signature
import re, sys, time

PREFIX='KAKEIBO_RECEIPT_TIMING '
CAPACITY_STAGES={'capacity_plan','capacity_recheck','capacity_apply','capacity_readback'}
STAGES={'preparation','execution','drive_read','pdf_decode','pdf_render','local_ocr',
        'privacy','sheets_read','gemini','retry_wait','accounting_validation','readback','source_verification'}|CAPACITY_STAGES
PHASES={'preparation','execution','synthetic'}
LEVELS={'run','source','page','unit'}
REASONS={'none','time_start','finish_reserve','sheet_attempts','gemini_attempts',
         'circuit_open','page_limit','unit_limit','preparation_incomplete','admission_blocked','cached_analysis_priority'}
FIELDS=('phase','stage','level','entity','source','page','unit','event_type','outcome','reason','elapsed_ms','exclusive_ms',
        'budget_kind','since_start_ms','start_limit_ms','reserve_ms','sheet_attempts','gemini_attempts',
        'time_start_blocked','finish_reserve_blocked','sheet_attempts_blocked')
_ACTIVE=ContextVar('receipt_timing',default=None)

def safe(row):
    if type(row)is not dict or set(row)!=set(FIELDS):return None
    enums={'phase':PHASES,'stage':STAGES,'level':LEVELS,'reason':REASONS,
           'event_type':{'duration','admission','deferral','start'},
           'outcome':{'returned','raised','allowed','deferred','started'},
           'budget_kind':{'none','prepare','work','analysis','write','projection'}}
    if any(type(row[k])is not str or row[k]not in choices for k,choices in enums.items()):return None
    if any(type(row[k])is not int or not 0<=row[k]<=10000000 for k in set(FIELDS)-set(enums)):return None
    if any(row[k]not in (0,1)for k in ('time_start_blocked','finish_reserve_blocked','sheet_attempts_blocked')):return None
    if (row['event_type']=='start' or row['outcome']=='started') and (
            row['stage'] not in CAPACITY_STAGES|{'gemini'} or (row['event_type'],row['outcome'])!=('start','started')):return None
    return {k:row[k]for k in FIELDS}

def line(row):
    row=safe(row)
    return PREFIX+' '.join(k+'='+str(row[k])for k in FIELDS)if row else None

def records(text):
    rows=[]
    if type(text)is not str:return rows
    for raw in text.splitlines():
        if len(raw)>1500 or not raw.startswith(PREFIX):continue
        parts=raw[len(PREFIX):].split(' ')
        if len(parts)!=len(FIELDS)or any(p.count('=')!=1 for p in parts):continue
        row=dict(p.split('=',1)for p in parts)
        if len(row)!=len(parts):continue
        for k,v in row.items():
            if re.fullmatch('[0-9]{1,8}',v):row[k]=int(v)
        row=safe(row)
        if row:rows.append(row)
        if len(rows)>=2000:break
    return rows

class Observer:
    def __init__(self,phase,*,clock=time.monotonic,emit=None):
        if phase not in PHASES:raise ValueError('receipt_timing_phase_invalid')
        self.phase=phase;self.clock=clock;self.emit=emit
        self.ids={k:{}for k in LEVELS};self.current={'source':0,'page':0,'unit':0}
        self.stack=[];self.rows=0;self.gemini_attempts=0

    def select(self,level,key):
        if level not in LEVELS or level=='run':return
        try:
            if level=='page':key=(self.current['source'],key)
            elif level=='unit':key=(self.current['source'],self.current['page'],key)
            ids=self.ids[level]
            if key not in ids and len(ids)<2000:ids[key]=len(ids)+1
            self.current[level]=ids.get(key,0)
            if level=='source':self.current.update(page=0,unit=0)
            elif level=='page':self.current['unit']=0
        except Exception:pass

    def record(self,stage,*,outcome='returned',reason='none',elapsed_ms=0,exclusive_ms=0,**extra):
        if self.rows>=2000:return
        row=dict(phase=self.phase,stage=stage,level='unit'if self.current['unit']else'page'if self.current['page']else'source'if self.current['source']else'run',
            entity=0,**self.current,event_type='deferral'if outcome=='deferred'else'duration',outcome=outcome,reason=reason,elapsed_ms=elapsed_ms,exclusive_ms=exclusive_ms,
            budget_kind='none',since_start_ms=0,start_limit_ms=0,reserve_ms=0,sheet_attempts=0,
            gemini_attempts=self.gemini_attempts,time_start_blocked=0,finish_reserve_blocked=0,sheet_attempts_blocked=0)
        row.update(extra);row['entity']=self.current.get(row['level'],0)
        rendered=line(row)
        if rendered:
            self.rows+=1
            if self.emit is None:print(rendered,file=sys.stderr,flush=True)
            else:self.emit(rendered)

def select(level,key):
    try:
        observer=_ACTIVE.get()
        if observer:observer.select(level,key)
    except Exception:pass


def select_from(level,record,field):
    """Optional metadata must not become a new execution precondition."""
    try:
        if _ACTIVE.get()is not None:select(level,record[field])
    except Exception:pass


def select_page(record,*,fallback=None):
    try:
        if _ACTIVE.get()is not None:select('page',record.get('page',{}).get('page_number',fallback))
    except Exception:pass


def select_page_at(state,key):
    try:
        if _ACTIVE.get()is not None:select_page(state['pages'][key],fallback=key)
    except Exception:pass

def event(stage,**fields):
    try:
        observer=_ACTIVE.get()
        if observer:observer.record(stage,**fields)
    except Exception:pass

def timed(stage,*,level=None,key_arg=None,report_start=False):
    if stage not in STAGES:raise ValueError('receipt_timing_stage_invalid')
    def decorate(function):
        key_name=tuple(signature(function).parameters)[key_arg]if type(key_arg)is int else key_arg
        @wraps(function)
        def measured(*args,**kwargs):
            observer=_ACTIVE.get()
            if observer is None:return function(*args,**kwargs)
            prior=observer.current.copy();frame=None
            try:
                if level:
                    key=args[key_arg]if type(key_arg)is int and len(args)>key_arg else kwargs.get(key_name)
                    observer.select(level,key)
                if report_start:event(stage,event_type='start',outcome='started')
                frame=[observer.clock(),0.0];observer.stack.append(frame)
                if stage=='gemini':observer.gemini_attempts+=1
            except Exception:frame=None
            outcome='raised'
            try:
                value=function(*args,**kwargs);outcome='returned';return value
            finally:
                try:
                    if frame is not None:
                        seconds=max(0,observer.clock()-frame[0]);observer.stack.pop()
                        if observer.stack:observer.stack[-1][1]+=seconds
                        observer.record(stage,outcome=outcome,elapsed_ms=min(10000000,int(seconds*1000)),
                            exclusive_ms=min(10000000,int(max(0,seconds-frame[1])*1000)))
                except Exception:pass
                observer.current=prior
        return measured
    return decorate

def session(phase):
    def decorate(function):
        @wraps(function)
        def run(*args,**kwargs):
            if _ACTIVE.get()is not None:return function(*args,**kwargs)
            try:token=_ACTIVE.set(Observer(phase))
            except Exception:return function(*args,**kwargs)
            try:return timed('preparation'if phase=='preparation'else'execution')(function)(*args,**kwargs)
            finally:_ACTIVE.reset(token)
        return run
    return decorate


def unmeasured(function):
    """Exclude local mock setup from real diagnostic attempt/time counters."""
    @wraps(function)
    def run(*args,**kwargs):
        token=_ACTIVE.set(None)
        try:return function(*args,**kwargs)
        finally:_ACTIVE.reset(token)
    return run
