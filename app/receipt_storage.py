"""Lossless native record storage. No migration, IO, authority or activation.

The logical receipt-reimport-v1 document is unchanged. A separately approved
storage migration must install MARKER before this format can be written. Old
readers reject the physical schema rather than silently dropping record bodies.
"""
from copy import deepcopy
import json

from .drive_run_state import StateError

LOGICAL_SCHEMA='receipt-reimport-v1'
PHYSICAL_SCHEMA='receipt-reimport-storage-v3'
PHYSICAL_HOSTED='receipt_hosted_storage_v3'
MARKER='receipt_hosted_storage'
SCHEMA='receipt-hosted-store-v2'
MAX_TEXT_UNITS=2000000
MAX_RECORD_TEXT=8000000
MAX_CHUNKS=32
MAX_RECORDS=10000
MAX_REQUESTS=10000
FRAGMENT=300000
REQUEST_INDEX=('schema','state','phase','kind','purpose','case_id','source_id','snapshot_digest')


class StorageCapacityError(StateError):
    """Valid data exceeds a physical storage limit."""


def require(value):
    if not value:raise StateError('receipt_storage_invalid')


def require_capacity(value):
    if not value:
        raise StorageCapacityError('receipt_storage_invalid_capacity')


def encoded(value):
    try:return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
    except (TypeError,ValueError,UnicodeError,RecursionError):raise StateError('receipt_storage_invalid') from None


def text_units(payload):
    return len(payload.decode('utf-8').encode('utf-16-le'))//2


def _ascii(value):
    try:return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
    except (TypeError,ValueError,UnicodeError,RecursionError):raise StateError('receipt_storage_invalid') from None


def _parse(text):
    def nonfinite(_):raise ValueError()
    try:
        value=json.loads(text,parse_constant=nonfinite)
        encoded(value)  # Also reject finite JSON exponents that overflow binary64.
        return value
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


def _request_index(requests):
    require(type(requests) is dict and len(requests)<=MAX_REQUESTS)
    result={}
    for rid,request in requests.items():
        require(type(rid) is str and type(request) is dict and type(request.get('state')) is str)
        result[rid]={key:deepcopy(request[key]) for key in REQUEST_INDEX if key in request}
    return result


def encode_root(value, *, sized_request=None):
    """Pure encoding; preserving a marker is not permission to install it."""
    require(type(value) is dict and value.get('schema')==LOGICAL_SCHEMA)
    if not enabled(value):return deepcopy(value)
    from .receipt_review_column_cutover import pack_archive
    require(type(value.get('receipt_hosted_v1')) is dict and value['receipt_hosted_v1'].get('schema')=='receipt_hosted_v1'
        and type(value['receipt_hosted_v1'].get('records')) is dict)
    result=deepcopy(value);hosted=result['receipt_hosted_v1'];records=hosted['records'];requests=hosted.get('requests')
    index=_index(records);request_index=_request_index(requests)
    pairs=[[kind,key,_ascii(record)] for kind,collection in [('records',records),('requests',requests)]
        for key,record in sorted(collection.items())]
    archives=[]
    def pack(fragment, compresslevel=9):
        try:packed=pack_archive(dict(hosted_fragment=fragment),compresslevel=compresslevel)
        except StateError:
            require(len(fragment)>1);middle=len(fragment)//2
            pack(fragment[:middle],compresslevel);pack(fragment[middle:],compresslevel);return
        archives.append(packed);require_capacity(len(archives)<=MAX_CHUNKS)

    if sized_request is None:
        parts=[(_ascii(pairs),9)]
    else:
        require(sized_request in requests)
        position=next(i for i,pair in enumerate(pairs) if pair[:2]==['requests',sized_request])
        # A single target's future ISO timestamps and SHA-256 hex strings have
        # known widths only. Isolate its pair in stored (level 0) gzip blocks so
        # their contents cannot change the encoded size or the other fragments.
        prefix=_ascii(pairs[:position])[:-1]+(',' if position else '')
        suffix=(',' if position+1<len(pairs) else '')+_ascii(pairs[position+1:])[1:]
        parts=[(prefix,9),(_ascii(pairs[position]),0),(suffix,9)]
    text_length=sum(len(text) for text,_ in parts)
    require_capacity(text_length<=MAX_RECORD_TEXT)
    for text,compresslevel in parts:
        width=FRAGMENT if compresslevel else 95000  # Escaped archive JSON must fit its 200 KB gzip bound.
        for start in range(0,len(text),width):
            pack(text[start:start+width],compresslevel)
    result['receipt_hosted_v1']['records']=index
    result['receipt_hosted_v1']['requests']=request_index
    result['receipt_hosted_v1']['schema']=PHYSICAL_HOSTED
    result['schema']=PHYSICAL_SCHEMA
    result[MARKER]=dict(schema=SCHEMA,record_count=len(records),request_count=len(requests),text_length=text_length,archives=archives)
    require_capacity(text_units(encoded(result))<=MAX_TEXT_UNITS)
    return result



def metadata_wire(value,previous_payload):
    """Keep unchanged hosted chunks verbatim across Python/Script encoders.

    This is an encoding option for the existing store, not a write capability.
    A hosted-record/setting change cannot use it. Every old chunk is decoded
    and verified and the entire proposed logical document must match exactly.
    """
    previous=json.loads(previous_payload);old=decode_root(previous)
    require(enabled(value)==enabled(old) and encoded(value.get('receipt_hosted_v1'))==encoded(old.get('receipt_hosted_v1')))
    wire=encode_root(value)
    if enabled(old):
        wire['receipt_hosted_v1']=deepcopy(previous['receipt_hosted_v1']);wire[MARKER]=deepcopy(previous[MARKER])
    require(encoded(decode_root(wire))==encoded(value))
    return encoded(wire)

def decode_root(value):
    """Verify every chunk, record, index and state before exposing logical data."""
    require(type(value) is dict)
    if value.get('schema')==LOGICAL_SCHEMA:
        require(MARKER not in value)  # Active logical documents are not a wire format.
        return deepcopy(value)
    require(value.get('schema')==PHYSICAL_SCHEMA and type(value.get('receipt_hosted_v1')) is dict
        and value['receipt_hosted_v1'].get('schema')==PHYSICAL_HOSTED)
    require(text_units(encoded(value))<=MAX_TEXT_UNITS)
    from .receipt_review_column_cutover import unpack_archive
    marker=value.get(MARKER)
    require(type(marker) is dict and set(marker)=={'schema','record_count','request_count','text_length','archives'}
        and marker['schema']==SCHEMA and type(marker['record_count']) is int and 0<=marker['record_count']<=MAX_RECORDS
        and type(marker['request_count']) is int and 0<=marker['request_count']<=MAX_REQUESTS
        and type(marker['text_length']) is int and 0<marker['text_length']<=MAX_RECORD_TEXT
        and type(marker['archives']) is list and 0<len(marker['archives'])<=MAX_CHUNKS)
    fragments=[];length=0
    for packed in marker['archives']:
        fragment=unpack_archive(packed)
        require(type(fragment) is dict and set(fragment)=={'hosted_fragment'}
            and type(fragment['hosted_fragment']) is str and fragment['hosted_fragment'].isascii())
        length+=len(fragment['hosted_fragment']);require(length<=marker['text_length'])
        fragments.append(fragment['hosted_fragment'])
    require(length==marker['text_length'])
    pairs=_parse(''.join(fragments))
    require(type(pairs) is list and len(pairs)==marker['record_count']+marker['request_count'])
    collections=dict(records={},requests={})
    for pair in pairs:
        require(type(pair) is list and len(pair)==3 and type(pair[0]) is str and pair[0] in collections
            and type(pair[1]) is str and pair[1] not in collections[pair[0]] and type(pair[2]) is str)
        record=_parse(pair[2])
        require(type(record) is dict);collections[pair[0]][pair[1]]=record
    records,requests=collections['records'],collections['requests']
    require(len(records)==marker['record_count'] and len(requests)==marker['request_count'])
    try:require(encoded(value['receipt_hosted_v1']['records'])==encoded(_index(records))
        and encoded(value['receipt_hosted_v1']['requests'])==encoded(_request_index(requests)))
    except (KeyError,TypeError):raise StateError('receipt_storage_invalid') from None
    result=deepcopy(value);result['schema']=LOGICAL_SCHEMA;result[MARKER]=dict(schema=SCHEMA)
    result['receipt_hosted_v1']['schema']='receipt_hosted_v1'
    result['receipt_hosted_v1']['records']=records
    result['receipt_hosted_v1']['requests']=requests
    return result
