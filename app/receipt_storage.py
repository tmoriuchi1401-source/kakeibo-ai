"""Lossless native record storage. No migration, IO, authority or activation.

The logical receipt-reimport-v1 document is unchanged. A separately approved
storage migration must install MARKER before this format can be written. Old
readers reject the physical schema rather than silently dropping record bodies.
"""
from copy import deepcopy
import json

from .drive_run_state import StateError

LOGICAL_SCHEMA='receipt-reimport-v1'
PHYSICAL_SCHEMA='receipt-reimport-storage-v2'
PHYSICAL_HOSTED='receipt_hosted_storage_v2'
MARKER='receipt_hosted_storage'
SCHEMA='receipt-hosted-record-store-v1'
MAX_TEXT_UNITS=1000000
MAX_RECORD_TEXT=8000000
MAX_CHUNKS=32
MAX_RECORDS=10000
FRAGMENT=300000


def require(value):
    if not value:raise StateError('receipt_storage_invalid')


def encoded(value):
    try:return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
    except (TypeError,ValueError,UnicodeError):raise StateError('receipt_storage_invalid') from None


def _ascii(value):
    try:return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
    except (TypeError,ValueError,UnicodeError):raise StateError('receipt_storage_invalid') from None


def _parse(text):
    def nonfinite(_):raise ValueError()
    try:return json.loads(text,parse_constant=nonfinite)
    except (TypeError,ValueError,RecursionError):raise StateError('receipt_storage_invalid') from None


def enabled(value):
    if MARKER not in value:return False
    marker=value[MARKER]
    require(type(marker) is dict and marker==dict(schema=SCHEMA))
    return True


def _index(records):
    require(type(records) is dict and len(records)<=MAX_RECORDS)
    result={}
    for sid,record in records.items():
        require(type(sid) is str and type(record) is dict and type(record.get('source')) is dict
            and record['source'].get('source_id')==sid and type(record.get('state')) is str)
        result[sid]=dict(source=deepcopy(record['source']),state=record['state'])
    return result


def encode_root(value):
    """Pure encoding; preserving a marker is not permission to install it."""
    require(type(value) is dict and value.get('schema')==LOGICAL_SCHEMA)
    if not enabled(value):return deepcopy(value)
    from .receipt_review_column_cutover import pack_archive
    require(type(value.get('receipt_hosted_v1')) is dict and value['receipt_hosted_v1'].get('schema')=='receipt_hosted_v1'
        and type(value['receipt_hosted_v1'].get('records')) is dict)
    result=deepcopy(value);records=result['receipt_hosted_v1']['records']
    index=_index(records)
    pairs=[[sid,_ascii(record)]
        for sid,record in sorted(records.items())]
    text=_ascii(pairs)
    require(len(text)<=MAX_RECORD_TEXT)
    archives=[]
    def pack(fragment):
        try:packed=pack_archive(dict(records_fragment=fragment))
        except StateError:
            require(len(fragment)>1);middle=len(fragment)//2
            pack(fragment[:middle]);pack(fragment[middle:]);return
        archives.append(packed);require(len(archives)<=MAX_CHUNKS)
    for start in range(0,len(text),FRAGMENT):pack(text[start:start+FRAGMENT])
    result['receipt_hosted_v1']['records']=index
    result['receipt_hosted_v1']['schema']=PHYSICAL_HOSTED
    result['schema']=PHYSICAL_SCHEMA
    result[MARKER]=dict(schema=SCHEMA,record_count=len(records),text_length=len(text),archives=archives)
    require(len(encoded(result).decode('utf-8').encode('utf-16-le'))//2<=MAX_TEXT_UNITS)
    return result


def decode_root(value):
    """Verify every chunk, record, index and state before exposing logical data."""
    require(type(value) is dict)
    if value.get('schema')==LOGICAL_SCHEMA:
        require(MARKER not in value)  # Active logical documents are not a wire format.
        return deepcopy(value)
    require(value.get('schema')==PHYSICAL_SCHEMA)
    require(len(encoded(value).decode('utf-8').encode('utf-16-le'))//2<=MAX_TEXT_UNITS)
    from .receipt_review_column_cutover import unpack_archive
    marker=value.get(MARKER)
    require(type(marker) is dict and set(marker)=={'schema','record_count','text_length','archives'}
        and marker['schema']==SCHEMA and type(marker['record_count']) is int and 0<=marker['record_count']<=MAX_RECORDS
        and type(marker['text_length']) is int and 0<marker['text_length']<=MAX_RECORD_TEXT
        and type(marker['archives']) is list and 0<len(marker['archives'])<=MAX_CHUNKS)
    fragments=[];length=0
    for packed in marker['archives']:
        fragment=unpack_archive(packed)
        require(type(fragment) is dict and set(fragment)=={'records_fragment'}
            and type(fragment['records_fragment']) is str and fragment['records_fragment'].isascii())
        length+=len(fragment['records_fragment']);require(length<=marker['text_length'])
        fragments.append(fragment['records_fragment'])
    require(length==marker['text_length'])
    pairs=_parse(''.join(fragments))
    require(type(pairs) is list and len(pairs)==marker['record_count'])
    require(type(value.get('receipt_hosted_v1')) is dict and value['receipt_hosted_v1'].get('schema')==PHYSICAL_HOSTED)
    records={}
    for pair in pairs:
        require(type(pair) is list and len(pair)==2 and type(pair[0]) is str and pair[0] not in records and type(pair[1]) is str)
        record=_parse(pair[1])
        require(type(record) is dict);records[pair[0]]=record
    try:require(encoded(value['receipt_hosted_v1']['records'])==encoded(_index(records)))
    except (KeyError,TypeError):raise StateError('receipt_storage_invalid') from None
    result=deepcopy(value);result['schema']=LOGICAL_SCHEMA;result[MARKER]=dict(schema=SCHEMA)
    result['receipt_hosted_v1']['schema']='receipt_hosted_v1'
    result['receipt_hosted_v1']['records']=records
    return result
