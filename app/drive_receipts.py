from __future__ import annotations
import re
import json
from datetime import datetime, timezone
from .google_clients import drive_service, download_drive_file
from .receipt_pipeline import ReceiptPipeline
from .medical_receipt_privacy import Classification


def normalize_folder_id(value:str)->str:
    value=(value or "").strip()
    match=re.search(r"/folders/([A-Za-z0-9_-]+)",value)
    if match:value=match.group(1)
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,}",value):
        raise ValueError("DriveフォルダIDが不正です。フォルダURLまたはfolders/以降のIDを設定してください")
    return value


def should_archive_result(result: dict) -> bool:
    """Return whether an inbox image was safely recorded and can be archived."""
    status = result.get("status")
    # Import IDs and needs_review are NOT proof of final accounting. Legacy
    # originals stay safely in place until independently reconciled.
    return (status == 'imported' and result.get('accounting_readback_complete') is True
            and result.get('source_action_authority', True) is True)


def is_supported_receipt_mime(mime_type: str) -> bool:
    return mime_type.startswith("image/") or mime_type == "application/pdf"


def receipt_batch(files, limit="1", *, excluded=()):
    """Normal all-inbox work uses a time window; retain pinned operator limits."""
    if limit not in {"1", "2", "3", "all"}:
        raise RuntimeError("receipt_intake_limit_invalid")
    eligible = [f for f in files if is_supported_receipt_mime(f["mimeType"])
                and f["id"] not in excluded]
    return eligible if limit == 'all' else eligible[:int(limit)]


def receipt_files(reader, folder, *, fields='id,mimeType,version,sha256Checksum,size'):
    """Complete metadata inventory before admitting any original or effect."""
    files, tokens, seen = [], set(), set()
    token = None
    while True:
        args = dict(q=f"'{folder}' in parents and trashed=false", pageSize=100,
                    orderBy='createdTime', fields='nextPageToken,files('+fields+')',
                    supportsAllDrives=True, includeItemsFromAllDrives=True)
        if token:
            args['pageToken'] = token
        result = reader.files().list(**args).execute(num_retries=0)
        for item in result.get('files', []):
            if item['id'] in seen:
                raise RuntimeError('receipt_inbox_collection_incomplete')
            seen.add(item['id'])
            files.append(item)
        token = result.get('nextPageToken')
        if not token:
            return files
        if token in tokens:
            raise RuntimeError('receipt_inbox_collection_incomplete')
        tokens.add(token)


def _receipt_suppression(raw):
    try:
        values=json.loads(raw or '[]')
        only=None
        if type(values) is dict:
            if set(values)!={'schema','excluded','only'} or values['schema']!='receipt-intake-suppression-v1':
                raise ValueError()
            only=values['only'];values=values['excluded']
            if type(only) is not list or not 1<=len(only)<=3:
                raise ValueError()
            for item in only:
                keys={'id','version','sha256Checksum','size','mimeType'}
                if (type(item) is not dict or set(item) not in (keys,keys|{'expected_purchase'},keys|{'processing_hold'}) or
                    any(type(item[k]) is not str for k in keys) or
                    not re.fullmatch(r'[A-Za-z0-9_-]{10,150}',item['id']) or
                    not re.fullmatch(r'[1-9][0-9]*',item['version']) or
                    not re.fullmatch(r'[a-f0-9]{64}',item['sha256Checksum']) or
                    not re.fullmatch(r'[1-9][0-9]*',item['size']) or not is_supported_receipt_mime(item['mimeType'])):
                    raise ValueError()
                if 'processing_hold' in item and item['processing_hold']!='privacy_unknown':raise ValueError()
                if 'expected_purchase' in item:
                    purchase=item['expected_purchase']
                    if (type(purchase) is not dict or set(purchase)!={'expense_id','amount'} or
                        type(purchase['expense_id']) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,150}',purchase['expense_id']) or
                        type(purchase['amount']) is not int or purchase['amount']<=0):raise ValueError()
            if len({item['id'] for item in only})!=len(only):
                raise ValueError()
        if (type(values) is not list or len(values)>100 or
                any(type(v) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{10,150}',v) for v in values) or
                len(set(values))!=len(values) or only is not None and any(item['id'] in values for item in only)):
            raise ValueError()
    except (ValueError,TypeError):
        raise ValueError('receipt_intake_exclusions_invalid') from None
    return set(values),only


def receipt_intake_exclusions(raw, *, files=None):
    """Suppression only: this never admits a source or grants money authority."""
    excluded,only=_receipt_suppression(raw)
    if only is not None and files is not None:
        for item in only:
            matches=[f for f in files if f['id']==item['id']]
            if len(matches)!=1 or any(matches[0].get(key)!=item[key] for key in ('id','version','sha256Checksum','size','mimeType')):
                raise ValueError('receipt_intake_scope_changed')
        selected={item['id'] for item in only}
        return excluded|{f['id'] for f in files if f['id'] not in selected}
    return excluded


def receipt_intake_metadata_hold(raw, source_id):
    """Further restrict a pinned original to metadata-only UNKNOWN intake."""
    _,only=_receipt_suppression(raw)
    return next((item for item in only or [] if item['id']==source_id and item.get('processing_hold')=='privacy_unknown'),None)


def receipt_intake_source_matches(raw, source):
    _,only=_receipt_suppression(raw)
    return only is None or any('processing_hold' not in item and all(source.get(a)==item[b] for a,b in
        (('source_id','id'),('version','version'),('sha256','sha256Checksum'),('mime_type','mimeType'))) for item in only)


def receipt_intake_check_bytes(raw,source,payload):
    """Pinned bytes must match before even the local privacy/OCR inspection."""
    _,only=_receipt_suppression(raw)
    if only is not None and (not receipt_intake_source_matches(raw,source) or
            str(len(payload))!=next(item['size'] for item in only if item['id']==source['source_id'])):
        raise ValueError('receipt_intake_scope_changed')


def receipt_intake_plan_matches(raw, source, plan):
    """Further restrict a normal plan; Root/parent/native checks still grant it."""
    _,only=_receipt_suppression(raw)
    if only is None:return True
    if not receipt_intake_source_matches(raw,source):return False
    expected=next(item for item in only if item['id']==source['source_id']).get('expected_purchase')
    return expected is None or (plan.get('mode')=='receipt-existing-purchase-link-v1' and
        plan['payment']['expense_row'][0]==expected['expense_id'] and plan['parsed']['total']==expected['amount'] and
        [title for title,_ in plan['rows']]==['レシート','取込データ'])


def process_inbox(folder_id:str,pipeline:ReceiptPipeline,processed_folder_id:str="", *,
                  known_source_classification: Classification | None = None, approved_sources=None,
                  progress=None):
    # Optional in-memory diagnostics; never includes source identities or values.
    progress = progress or (lambda stage, result=None: None)
    folder_id=normalize_folder_id(folder_id)
    processed_folder_id=normalize_folder_id(processed_folder_id) if processed_folder_id else ""
    svc=drive_service()
    q=f"'{folder_id}' in parents and trashed=false"
    files=receipt_files(svc,folder_id,fields='id,name,mimeType,version,webViewLink,parents,appProperties')
    results=[]
    approved=None if approved_sources is None else {x['source_id']:x for x in approved_sources}
    for f in files:
        window=getattr(pipeline,'work_window',None)
        if window is not None and not window.can_start('analysis'):
            if approved is None or f['id'] in approved:
                deferred=dict(status='deferred',reason='receipt_work_budget')
                results.append((f.get('name',''),deferred));progress('receipt_processing',deferred)
            continue
        if not is_supported_receipt_mime(f["mimeType"]): continue
        progress('receipt_preflight')
        if approved is not None:
            if f['id'] not in approved:continue
            entry=approved[f['id']]
            if f.get('version')!=entry['version'] or f['mimeType']!=entry['mime_type']:
                raise RuntimeError('receipt_preflight_source_changed')
            from pathlib import Path
            from hashlib import sha256
            data=Path(entry['path']).read_bytes()
            if sha256(data).hexdigest()!=entry['sha256']:raise RuntimeError('receipt_preflight_content_changed')
        else:
            data=download_drive_file(f["id"])
        source_policy = ({"known_source_classification": known_source_classification}
                         if known_source_classification is not None else {})
        try:
            progress('receipt_processing')
            res=pipeline.process_bytes(data,f["mimeType"],f["id"],f.get("webViewLink",""),**source_policy)
        except Exception as error:
            from .gemini_errors import gemini_api_status
            # These errors originate from extraction, before accounting starts.
            # Preserve the inbox for the next scheduled run. Never catch a
            # Sheets/Drive write error or reset an uncertain accounting write.
            api_status = gemini_api_status(error)
            if api_status in {429,503}:
                remaining=[x for x in files[files.index(f):] if is_supported_receipt_mime(x['mimeType'])
                           and (approved is None or x['id'] in approved)]
                for x in remaining:
                    deferred={'status':'deferred','reason':'ai_temporarily_unavailable',
                              'gemini_api_status':api_status}
                    results.append((x['name'],deferred))
                    progress('receipt_processing', deferred)
                break
            raise
        results.append((f["name"],res))
        progress('receipt_processing', {key: res[key] for key in
            ('status', 'reason', 'medical_shadow_status') if key in res})
        if processed_folder_id and should_archive_result(res):
            progress('receipt_archive')
            prev=",".join(f.get("parents",[]))
            properties = dict(f.get("appProperties", {}))
            # Only a fresh result passed through the normal privacy gate proves
            # provenance. A legacy already-imported marker alone cannot do so.
            if res.get("status") in {"imported", "needs_review"}:
                properties["kakeiboReceiptClass"] = "normal"
            svc.files().update(
                fileId=f["id"],
                addParents=processed_folder_id,
                removeParents=prev,
                body={"appProperties":{
                    **properties,
                    "kakeiboProcessedAt":datetime.now(timezone.utc).isoformat(),
                }},
                fields="id,parents",
                supportsAllDrives=True,
            ).execute()
    return results
