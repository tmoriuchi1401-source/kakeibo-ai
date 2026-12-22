from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import gzip,json
import pytest
from app import receipt_review_capacity_backup as backup
from app.receipt_review_column_migration import restorable_cells
from app.page_receipt_model import digest
from app.drive_run_state import StateError
from test_receipt_capacity_migration import fixture

def archive():
    before,_,catalog,requests=fixture()
    source=dict(properties=before['properties'],sheet_metadata={},row_metadata=[{}for _ in before['cells']],
        column_metadata=[{},{}],cells=restorable_cells(before))
    return dict(schema=backup.SCHEMA,source=source,catalog_rows=catalog,request_rows=requests,
        record=dict(captured_at='2026-01-01T00:00:00Z',source_digest=digest(source),catalog_digest=digest(catalog),
            requests_digest=digest(requests),financial_write_count=0,new_uuids=0))

def encoded(value):
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode();packed=gzip.compress(raw,mtime=0)
    ref=dict(file_id='synthetic-backup-file',folder_id='synthetic-private-folder',version='1',compressed_sha256=sha256(packed).hexdigest(),
        raw_sha256=sha256(raw).hexdigest(),compressed_bytes=len(packed),raw_bytes=len(raw),owner_email='owner@example.invalid',sa_email='sa@example.invalid')
    return packed,ref

def metadata(ref):
    return dict(id=ref['file_id'],mimeType='application/gzip',parents=[ref['folder_id']],trashed=False,
        size=str(ref['compressed_bytes']),version=ref['version'],sha256Checksum=ref['compressed_sha256'],
        owners=[dict(emailAddress=ref['owner_email'])],permissions=[dict(type='user',role=role,emailAddress=mail)
            for role,mail in (('owner',ref['owner_email']),('writer',ref['sa_email']))])

def test_complete_lossless_writable_snapshot_and_history_decode_without_authority():
    value=archive();packed,ref=encoded(value);before=deepcopy((value,ref))
    assert backup.decode(packed,ref)==value
    assert (value,ref)==before and value['record']['financial_write_count']==0
    from test_receipt_hosted_connection import script
    reply=script([dict(action='capacity_backup_decode',bytes=list(packed),reference=ref)])
    assert reply['errors']==[] and reply['outputs']==[value]and reply['writes']==0


def test_exact_raw_member_hashes_do_not_confuse_keys_braces_quotes_or_unicode_in_owner_notes():
    from test_receipt_hosted_connection import script
    value=archive();value['source']['cells'][0]['repeatCell']['cell']['note']='Memo: }, "source": {"cells": []}, "catalog_rows": ["偽"] \\ " 😀'
    value['record']['source_digest']=digest(value['source']);packed,ref=encoded(value)
    assert backup.decode(packed,ref)==value
    reply=script([dict(action='capacity_backup_decode',bytes=list(packed),reference=ref)])
    assert reply['errors']==[]and reply['outputs']==[value]and reply['writes']==0

@pytest.mark.parametrize('fault',['extra_member','trailing_bytes','raw_hash','wrong_schema','source_digest','financial_authority','uuid','gap','overlap','outside_column','wrong_sheet','foreign_cell_field','dimension'])
def test_unbound_corrupt_or_incomplete_backup_is_rejected(fault):
    value=archive()
    if fault=='wrong_schema':value['schema']='other'
    elif fault=='source_digest':value['record']['source_digest']='0'*64
    elif fault=='financial_authority':value['record']['financial_write_count']=1
    elif fault=='uuid':value['record']['new_uuids']=1
    elif fault in {'gap','overlap','outside_column','wrong_sheet','foreign_cell_field'}:
        body=value['source']['cells'][0]['repeatCell']
        if fault=='gap':body['range']['startRowIndex']+=1
        elif fault=='overlap':value['source']['cells'].insert(1,deepcopy(value['source']['cells'][0]))
        elif fault=='outside_column':body['range']['endColumnIndex']=3
        elif fault=='wrong_sheet':body['range']['sheetId']=999
        else:body['cell']['unknown_field']='untrusted'
        value['record']['source_digest']=digest(value['source'])
    elif fault=='dimension':
        value['source']['column_metadata'].pop();value['record']['source_digest']=digest(value['source'])
    packed,ref=encoded(value)
    if fault=='extra_member':packed+=gzip.compress(b'{}',mtime=0)
    elif fault=='trailing_bytes':packed+=b'extra'
    elif fault=='raw_hash':ref['raw_sha256']='0'*64
    if fault in {'extra_member','trailing_bytes'}:ref.update(compressed_bytes=len(packed),compressed_sha256=sha256(packed).hexdigest())
    with pytest.raises(StateError):backup.decode(packed,ref)
    from test_receipt_hosted_connection import script
    reply=script([dict(action='capacity_backup_decode',bytes=list(packed),reference=ref)])
    assert reply['errors']and reply['writes']==0


@pytest.mark.parametrize('fault',[None,'owner','sa','parent','version','public','content'])
def test_actual_script_reads_only_pinned_private_backup_and_rejects_changed_acl_or_body(fault):
    from test_receipt_hosted_connection import script
    value=archive();packed,ref=encoded(value);meta=metadata(ref)
    if fault=='owner':meta['owners']=[dict(emailAddress='other@example.invalid')]
    elif fault=='sa':meta['permissions'][1]['emailAddress']='other@example.invalid'
    elif fault=='parent':meta['parents']=['other-private-folder']
    elif fault=='version':meta['version']='2'
    elif fault=='public':meta['permissions'].append(dict(type='anyone',role='reader'))
    elif fault=='content':packed+=b'extra'
    reply=script([dict(action='capacity_backup_load',reference=ref)],config=dict(owner_email=ref['owner_email']),
        drive_metadata_by_id={ref['file_id']:meta},drive_bytes_by_id={ref['file_id']:list(packed)})
    assert reply['writes']==0
    if fault:assert reply['errors']and reply['outputs']==[None]
    else:assert reply['errors']==[] and reply['outputs']==[value]

@pytest.mark.parametrize('fault',['owner','sa','parent','version','public','after_change','content'])
def test_existing_readonly_transport_rejects_acl_version_and_delivery_changes(fault):
    value=archive();packed,ref=encoded(value);meta=metadata(ref);gets=[];downloads=[]
    if fault=='owner':meta['owners']=[dict(emailAddress='other@example.invalid')]
    elif fault=='sa':meta['permissions'][1]['emailAddress']='other@example.invalid'
    elif fault=='parent':meta['parents']=['other-private-folder']
    elif fault=='version':meta['version']='2'
    elif fault=='public':meta['permissions'].append(dict(type='anyone',role='reader'))
    def get(**kwargs):
        gets.append(kwargs);current=deepcopy(meta)
        if fault=='after_change'and len(gets)>1:current['version']='2'
        return SimpleNamespace(execute=lambda **_:current)
    reader=SimpleNamespace(files=lambda:SimpleNamespace(get=get))
    def download(fid,service):
        downloads.append(fid);assert service is reader
        return packed+b'changed'if fault=='content'else packed
    with pytest.raises(StateError):backup.load(ref,owner=ref['owner_email'],account=ref['sa_email'],folder=ref['folder_id'],reader=reader,download=download)
    assert len(gets)<=2 and len(downloads)<=1

def test_same_reference_two_independent_metadata_reads_and_exact_body():
    value=archive();packed,ref=encoded(value);meta=metadata(ref);gets=[]
    def get(**kwargs):gets.append(kwargs);return SimpleNamespace(execute=lambda **_:deepcopy(meta))
    reader=SimpleNamespace(files=lambda:SimpleNamespace(get=get))
    result=backup.load(ref,owner=ref['owner_email'],account=ref['sa_email'],folder=ref['folder_id'],reader=reader,download=lambda *_:packed)
    assert result==value and len(gets)==2 and all(v['fileId']==ref['file_id']for v in gets)

def test_output_limit_rejects_a_decompression_bomb_before_json_parsing(monkeypatch):
    raw=b'x'*10000;packed=gzip.compress(raw,mtime=0);_,ref=encoded(archive())
    ref.update(compressed_bytes=len(packed),compressed_sha256=sha256(packed).hexdigest(),raw_bytes=100,raw_sha256=sha256(raw).hexdigest())
    monkeypatch.setattr(backup,'MAX_RAW',100)
    with pytest.raises(StateError):backup.decode(packed,ref)


def test_large_complete_backup_decodes_under_bounded_heap_without_expanded_byte_array():
    """A wide real tab can exceed thirty MiB while its gzip is quite small."""
    from pathlib import Path
    import subprocess
    value=archive();source=value['source'];rows,columns=512,2
    source['properties']['gridProperties'].update(rowCount=rows,columnCount=columns)
    source['row_metadata']=[{}for _ in range(rows)]
    source['column_metadata']=[{}for _ in range(columns)]
    source['cells']=[dict(repeatCell=dict(range=dict(sheetId=source['properties']['sheetId'],
        startRowIndex=row,endRowIndex=row+1,startColumnIndex=column,endColumnIndex=column+1),
        cell=dict(note='Synthetic preserved note '+str(row)+'x'*32768),
        fields='userEnteredValue,userEnteredFormat,dataValidation,note,textFormatRuns,chipRuns'))
        for column in range(columns)for row in range(rows)]
    value['record']['source_digest']=digest(source)
    packed,ref=encoded(value)
    assert 32*1024*1024<ref['raw_bytes']<backup.MAX_RAW
    payload=dict(commands=[dict(action='capacity_backup_summary',bytes=list(packed),reference=ref)])
    result=subprocess.run(['node','--max-old-space-size=256','apps-script/receipt-validation/Review.test.cjs'],
        cwd=Path(__file__).resolve().parents[1],input=json.dumps(payload).encode(),
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    assert result.returncode==0
    reply=json.loads(result.stdout)
    assert reply['errors']==[]and reply['writes']==0
    assert reply['outputs']==[dict(record=value['record'],rows=rows,columns=columns,
        catalog_rows=len(value['catalog_rows']),request_rows=len(value['request_rows']))]


def test_non_ascii_archive_cannot_substitute_character_count_for_raw_byte_count():
    from test_receipt_hosted_connection import script
    value=archive();value['source']['cells'][0]['repeatCell']['cell']['note']='保全するメモ'
    value['record']['source_digest']=digest(value['source'])
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
    packed=gzip.compress(raw,mtime=0);_,ref=encoded(value)
    ref.update(raw_bytes=len(raw),raw_sha256=sha256(raw).hexdigest(),
        compressed_bytes=len(packed),compressed_sha256=sha256(packed).hexdigest())
    reply=script([dict(action='capacity_backup_decode',bytes=list(packed),reference=ref)])
    assert reply['errors']and reply['writes']==0
