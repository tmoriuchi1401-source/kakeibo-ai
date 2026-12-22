"""Bounded read-only backup consumption, never UI or financial authority."""
from copy import deepcopy
from hashlib import sha256
import json,re,zlib
from .drive_run_state import StateError
from .page_receipt_model import digest
from .receipt_review_column_migration import INPUT_FIELDS
from .receipt_review_capacity_migration import MAX_COLUMNS,MAX_CELLS

SCHEMA='receipt-review-capacity-backup-v1'
MAX_COMPRESSED=4*1024*1024
MAX_RAW=64*1024*1024
FIELDS='id,mimeType,size,sha256Checksum,parents,version,owners(emailAddress),permissions(type,role,emailAddress,deleted),trashed'

def require(value):
    if not value:raise StateError('receipt_capacity_backup_changed')

def reference(value,owner,account):
    require(type(value)is dict and set(value)=={'file_id','folder_id','version','compressed_sha256','raw_sha256',
        'compressed_bytes','raw_bytes','owner_email','sa_email'} and value['owner_email']==owner and value['sa_email']==account
        and type(owner)is str and owner and type(account)is str and account and owner!=account
        and all(type(value[k])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',value[k])for k in ('file_id','folder_id'))
        and value['file_id']!=value['folder_id'] and type(value['version'])is str and re.fullmatch('[1-9][0-9]{0,19}',value['version'])
        and all(type(value[k])is str and re.fullmatch('[a-f0-9]{64}',value[k])for k in ('compressed_sha256','raw_sha256'))
        and type(value['compressed_bytes'])is int and 0<value['compressed_bytes']<=MAX_COMPRESSED
        and type(value['raw_bytes'])is int and 0<value['raw_bytes']<=MAX_RAW)
    return value

def metadata(value,ref):
    require(value.get('id')==ref['file_id'] and value.get('mimeType')=='application/gzip'
        and value.get('parents')==[ref['folder_id']] and value.get('trashed')is False
        and value.get('owners')==[dict(emailAddress=ref['owner_email'])]
        and value.get('version')==ref['version'] and value.get('size')==str(ref['compressed_bytes'])
        and value.get('sha256Checksum')==ref['compressed_sha256'])
    require({(p.get('type'),p.get('role'),p.get('emailAddress'))for p in value.get('permissions',[])if not p.get('deleted')}=={
        ('user','owner',ref['owner_email']),('user','writer',ref['sa_email'])})

def decode(packed,ref):
    require(type(ref)is dict)
    reference(ref,ref.get('owner_email'),ref.get('sa_email'))
    require(type(packed)is bytes and len(packed)==ref['compressed_bytes']
        and sha256(packed).hexdigest()==ref['compressed_sha256'])
    try:
        inflater=zlib.decompressobj(16+zlib.MAX_WBITS);raw=inflater.decompress(packed,MAX_RAW+1)
        require(len(raw)==ref['raw_bytes'] and inflater.eof and not inflater.unused_data and not inflater.unconsumed_tail
            and sha256(raw).hexdigest()==ref['raw_sha256'])
        def unique(pairs):
            result={}
            for key,value in pairs:
                if key in result:raise ValueError()
                result[key]=value
            return result
        result=json.loads(raw,object_pairs_hook=unique)
        require(type(result)is dict and set(result)=={'schema','source','catalog_rows','request_rows','record'} and result['schema']==SCHEMA)
        record=result['record'];source=result['source'];require(type(record)is dict and set(record)=={'captured_at','source_digest',
            'catalog_digest','requests_digest','financial_write_count','new_uuids'}
            and type(record['financial_write_count'])is type(record['new_uuids'])is int and record['financial_write_count']==record['new_uuids']==0
            and type(record['captured_at'])is str and 1<=len(record['captured_at'])<=100
            and record['source_digest']==digest(source) and record['catalog_digest']==digest(result['catalog_rows'])
            and record['requests_digest']==digest(result['request_rows']))
        require(type(source)is dict and set(source)=={'properties','sheet_metadata','row_metadata','column_metadata','cells'})
        props=source['properties'];grid=props['gridProperties'];rows=grid['rowCount'];cols=grid['columnCount'];sid=props['sheetId']
        require(props['title']=='確認' and type(sid)is int and sid>=0 and type(rows)is int and 444<=rows<=1400
            and type(cols)is int and 2<=cols<=MAX_COLUMNS and rows*cols<=MAX_CELLS
            and type(source['sheet_metadata'])is dict and type(source['row_metadata'])is list and type(source['column_metadata'])is list
            and len(source['row_metadata'])==rows and len(source['column_metadata'])==cols
            and all(type(v)is dict for v in source['row_metadata']+source['column_metadata'])
            and type(source['cells'])is list and len(source['cells'])<=MAX_CELLS
            and all(type(result[k])is list and result[k] and all(type(row)is list for row in result[k])for k in ('catalog_rows','request_rows')))
        cursor=[0]*cols
        for request in source['cells']:
            require(type(request)is dict and set(request)=={'repeatCell'});body=request['repeatCell'];region=body['range']
            require(set(body)=={'range','cell','fields'} and body['fields']==','.join(INPUT_FIELDS)
                and type(body['cell'])is dict and not set(body['cell'])-set(INPUT_FIELDS)
                and set(region)=={'sheetId','startRowIndex','endRowIndex','startColumnIndex','endColumnIndex'}
                and all(type(v)is int for v in region.values()) and region['sheetId']==sid)
            col=region['startColumnIndex'];require(0<=col<cols and region['endColumnIndex']==col+1
                and region['startRowIndex']==cursor[col] and cursor[col]<region['endRowIndex']<=rows)
            cursor[col]=region['endRowIndex']
        require(cursor==[rows]*cols)
        return result
    except (ValueError,KeyError,TypeError,zlib.error,AttributeError):raise StateError('receipt_capacity_backup_changed') from None

def load(ref,*,owner,account,folder,reader=None,download=None):
    """Existing owner/SA ACL, exact version and independent readback pin.

    The caller must separately bind this reference to its typed native intent.
    Reading a valid backup does not authorize a mutation or a fence release.
    """
    ref=deepcopy(reference(ref,owner,account));require(ref['folder_id']==folder)
    from .google_clients import read_only_drive_service,download_drive_file
    reader=reader or read_only_drive_service();download=download or download_drive_file
    def observe():return reader.files().get(fileId=ref['file_id'],fields=FIELDS).execute(num_retries=0)
    before=observe();metadata(before,ref)
    result=decode(download(ref['file_id'],reader),ref)
    after=observe();metadata(after,ref);require(after==before)
    return deepcopy(result)
