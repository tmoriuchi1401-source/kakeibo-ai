"""Typed returned readings in the existing CAS registry; no raw API payload.

An unanswered reservation is never reusable. A completed reading is evidence,
not financial authority. Binding includes the exact render, prompt, schema,
model, categories and immutable page/authority observation.
"""
from copy import deepcopy
from .drive_run_state import StateError
from .page_receipt_model import PageReceiptExtraction,digest
from .pdf_intake_authority import MAX_BYTES,canonical

KEY='analysis_checkpoint'
SCHEMA='pdf-analysis-checkpoint-v1'
MAX_READING_BYTES=512*1024

def require(value):
    if not value:raise StateError('pdf_analysis_checkpoint_changed')

def validate(checkpoint):
    require(type(checkpoint)is dict and set(checkpoint)=={'schema','binding','readings','pending'}
        and checkpoint['schema']==SCHEMA and type(checkpoint['binding'])is str
        and len(checkpoint['binding'])==64 and all(c in '0123456789abcdef' for c in checkpoint['binding'])
        and type(checkpoint['readings'])is list and len(checkpoint['readings'])<=2)
    pending=checkpoint['pending'];count=len(checkpoint['readings'])
    require(pending is None or type(pending)is int and pending==count and count<2)
    for value in checkpoint['readings']:
        require(type(value)is dict and len(canonical(value))<=MAX_READING_BYTES)
        require(PageReceiptExtraction.model_validate(value).model_dump()==value)
    return checkpoint

class Checkpoint:
    def __init__(self,store,key,record):
        self.store,self.key,self.record=store,key,record
        self.binding=None

    def save(self,replacement):
        latest=self.store.load();require(latest['pages'][self.key]==self.record)
        latest['pages'][self.key]=deepcopy(replacement);latest['generation']+=1
        self.store.save(latest)
        self.record.clear();self.record.update(deepcopy(replacement))

    def bind(self,binding):
        require(self.record['status']!='analysis_started')
        self.binding=digest(binding)
        existing=self.record.get(KEY)
        if existing is None:return []
        validate(existing);require(existing['binding']==self.binding and existing['pending']is None)
        return [PageReceiptExtraction.model_validate(v) for v in existing['readings']]

    def reserve(self,index):
        require(self.binding is not None)
        replacement=deepcopy(self.record)
        saved=replacement.setdefault(KEY,dict(schema=SCHEMA,binding=self.binding,readings=[],pending=None))
        validate(saved);require(saved['binding']==self.binding and saved['pending']is None
            and index==len(saved['readings']) and index<2)
        # Leave room for both bounded typed readings BEFORE making a wire call.
        remaining=(2-len(saved['readings']))*MAX_READING_BYTES
        require(len(canonical(self.store.load()))+remaining+8192<=MAX_BYTES)
        saved['pending']=index;replacement['status']='analysis_started';self.save(replacement)

    def received(self,index,reading):
        replacement=deepcopy(self.record);saved=replacement[KEY]
        validate(saved);require(saved['pending']==index==len(saved['readings'])
            and type(reading)is PageReceiptExtraction)
        value=reading.model_dump();require(len(canonical(value))<=MAX_READING_BYTES)
        saved['readings'].append(value);saved['pending']=None
        replacement['status']='analysis_checkpointed';validate(saved);self.save(replacement)

def close_known_failure(completed):
    """Only the existing typed failure classifier may reach this boundary."""
    result=deepcopy(completed)
    if KEY in result:
        validate(result[KEY]);result[KEY]['pending']=None
    return result
