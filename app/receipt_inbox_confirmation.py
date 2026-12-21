"""Owner evidence limited to a frozen inbox; never a general privacy switch.

The existing owner secret carries the explicit chat declaration and exact
source/page hashes. No Google actor, registration or financial grant is minted.
Local extraction and sensitive-content checks still precede every AI send.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from hashlib import sha256
import json,re

from .drive_run_state import StateError

KEY='review_current_inbox_confirmation'
SCAN_ENV='RECEIPT_CURRENT_INBOX_CONFIRMATION_JSON'
SCHEMA='current-inbox-nonmedical-v1'
REASON='owner_current_inbox_confirmation'
_bound=ContextVar('receipt_current_inbox_confirmation',default=None)
_PERSONAL=re.compile(r'マイナンバー|個人番号|患者氏名|生年月日|被保険者番号|保険証番号|口座番号')

def require(value):
    if not value:raise ValueError()

def checked(value):
    try:
        require(type(value) is dict and set(value)=={'schema','reference','folder_id','sources'})
        require(value['schema']==SCHEMA and type(value['reference']) is str and 1<=len(value['reference'])<=150)
        require(re.fullmatch(r'[A-Za-z0-9_-]{10,150}',value['folder_id']))
        require(type(value['sources']) is dict and 1<=len(value['sources'])<=100)
        for sid,s in value['sources'].items():
            require(re.fullmatch(r'[A-Za-z0-9_-]{10,150}',sid))
            require(type(s) is dict and set(s)=={'version','sha256','size','mime_type','page_hashes','intake'})
            require(type(s['version']) is str and re.fullmatch(r'[1-9][0-9]*',s['version']))
            require(re.fullmatch(r'[0-9a-f]{64}',s['sha256']) and type(s['size']) is int and 0<s['size']<=50*1024*1024)
            require(s['mime_type'] in {'application/pdf','image/png','image/jpeg','image/jpg'})
            require(type(s['page_hashes']) is list and len(s['page_hashes'])<=50)
            require(all(type(h) is str and re.fullmatch(r'[0-9a-f]{64}',h) for h in s['page_hashes']))
            require(s['intake'] is None or (type(s['intake']) is dict and {'key','digest'}<=set(s['intake'])<={'key','digest','closed_digest'}
                and re.fullmatch(r'review-[0-9a-f]{24}',s['intake']['key']) and re.fullmatch(r'[0-9a-f]{64}',s['intake']['digest'])
                and ('closed_digest'not in s['intake']or re.fullmatch(r'[0-9a-f]{64}',s['intake']['closed_digest']))))
    except (KeyError,TypeError,ValueError):
        raise StateError('receipt_inbox_confirmation_invalid') from None
    return deepcopy(value)

def configuration(env):
    try:
        info=json.loads(env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON','null'))
        scan=json.loads(env.get(SCAN_ENV,'null'))
    except (TypeError,ValueError):raise StateError('receipt_inbox_confirmation_invalid') from None
    owner=checked(info[KEY]) if type(info) is dict and KEY in info else None
    if scan is None:return owner
    scan=checked(scan)
    if owner is not None and owner!=scan:raise StateError('receipt_inbox_confirmation_invalid')
    return scan

def match(config,source):
    if config is None:return None
    s=config['sources'].get(source.get('source_id'))
    if s is None or any(source.get(k)!=s[k] for k in ('version','sha256','mime_type')):return None
    return s

def metadata_history(key,item,source,config):
    """Same-byte kind history is not original ownership or execution authority."""
    from .receipt_confirmation import closed_intake_metadata,INTAKE_CLOSED_NO_EFFECT_REASON
    from .page_receipt_model import digest
    # Exact-source empty history needs no new declaration. A changed version
    # must retain the existing evidence-bound history reconciliation instead
    # of treating an equal bytes hash as a current ownership grant.
    if closed_intake_metadata(key,item,source,exact_source=True):return True
    s=match(config,source)
    if s is None:return False
    signature=s['intake']
    return bool(signature is not None and signature['key']==key and signature.get('closed_digest')==digest(item)
        and (closed_intake_metadata(key,item,source,exact_source=False)
            or item.get('kind')=='intake'and item.get('status')=='closed_machine'and item.get('reason')==INTAKE_CLOSED_NO_EFFECT_REASON
            and item.get('inputs')==['']*7+['一般の買物']and all(item.get('source',{}).get(k)==source.get(k)for k in ('source_id','sha256','mime_type'))))

def complete_pdf_privacy(source,records):
    if not records:return False
    if (len(records)!=records[0]['page']['source']['page_count'] or any(
        r['page']['source']['source_content_hash']!=source['sha256']
        or r['page']['source']!=records[0]['page']['source']
        or r['status']=='privacy_observation_changed'
        or r['page']['automatic_classification']!='normal' or not r['page']['observation_complete']
        or r['page']['clearly_sensitive'] or r['page'].get('human_page_kind') in {'medical','payroll','unknown'} for r in records)):
        return False
    return True

def resumable_pdf(config,source,registry,root=None,*,normal_automation=False,categories=None):
    """Keep completed/UI-owned PDFs out; UNKNOWN permits saved results only."""
    if match(config,source) is None and not normal_automation:return False
    records=[r for r in registry['pages'].values() if r['page']['source']['source_file_id']==source['source_id']]
    if normal_automation and (source.get('mime_type')!='application/pdf' or
            not records or records[0]['page']['source']['page_count']<2):return False
    if not complete_pdf_privacy(source,records):
        # A bounded local observation can resume missing pages. It cannot send
        # AI until the unchanged whole-source privacy gate is complete.
        return bool(normal_automation and records and len(records)<records[0]['page']['source']['page_count']
            and all(r['page']['source']==records[0]['page']['source']
                and r['page']['source']['source_content_hash']==source['sha256']
                and r['page']['automatic_classification']=='normal' and r['page']['observation_complete']
                and not r['page']['clearly_sensitive'] and r['page'].get('human_page_kind') not in {'medical','payroll','unknown'}
                and r['status']=='observed' and not r['analysis'] and not r['units'] for r in records))
    from .pdf_intake_registry import TERMINAL
    reviewed={r.get('native_ref',{}).get('key') for r in (root or {}).get('receipt_hosted_v1',{}).get('requests',{}).values() if r}
    if any(u.get('intent') is not None and u['intent'].get('status')!='complete'
           for r in records for u in r['units'].values()):return False
    from .pdf_saved_analysis_revision import unanswered,due as revision_due,evaluate_unit
    unknown=any(r['status']=='analysis_started'or unanswered(r)for r in records)
    from .pdf_analysis_outcomes import due
    from time import time
    def ready(r,uid):
        if categories is None:return not normal_automation
        from .receipt_item_review import evaluate,fields
        # A deferred exception projection also needs its next ordinary pass.
        # This is intake eligibility, never an accounting permission.
        status=evaluate_unit(r,uid,categories)['status']
        return status=='ready_to_confirm' or not unknown and status in {'needs_review','needs_human_completion'}
    structure_reviewed=any(r.get('kind')=='pdf_structure'and r.get('native_ref',{}).get('namespace')=='pdf_registry'
                           and r['native_ref'].get('key')==source['source_id']
                           for r in (root or {}).get('receipt_hosted_v1',{}).get('requests',{}).values()if r)
    from .receipt_normal_candidate import request_hint
    from .receipt_saved_unit_source import eligible as saved_unit_eligible
    return (not unknown and any(r['status'] not in TERMINAL and not r['analysis'] and not r['units'] and due(r,int(time())) for r in records)
        or not unknown and any(revision_due(r,int(time()))for r in records)
        or not unknown and not structure_reviewed and any(r['status']=='analysis_review'for r in records)
        or any(u['status'] not in TERMINAL and u.get('intent') is None and (uid not in reviewed
                   or normal_automation and request_hint(root or {},uid) is not None and (not unknown or saved_unit_eligible(registry,uid)))
               and u.get('candidate',{}).get('record') and not u['candidate'].get('ui_projected')and ready(r,uid)
               for r in records for uid,u in r['units'].items()))

@contextmanager
def scope(config,source,raw):
    s=match(config,source)
    if s is not None and (type(raw) is not bytes or len(raw)!=s['size'] or sha256(raw).hexdigest()!=s['sha256']):
        raise StateError('receipt_inbox_confirmation_source_changed')
    token=_bound.set(dict(s,_fresh_render_hashes=set()) if s is not None else None)
    try:yield
    finally:_bound.reset(token)

def content_bound(content,mime):
    s=_bound.get()
    return bool(s is not None and type(content) is bytes and
        ((mime==s['mime_type'] and len(content)==s['size'] and sha256(content).hexdigest()==s['sha256'])
         or mime=='image/png' and sha256(content).hexdigest() in set(s['page_hashes'])|s['_fresh_render_hashes']))

def _fresh_pdf_render(payload):
    """Called only by the existing trusted RGB PDF renderer, never by the UI.

    The enclosing source scope verified exact original bytes. Keeping the
    fingerprint local to that scope avoids treating PNG encoder differences
    as a new original, and never authorizes a caller-supplied image.
    """
    s=_bound.get()
    if s is not None and s['mime_type']=='application/pdf':
        if len(s['_fresh_render_hashes'])>=100:raise StateError('receipt_inbox_confirmation_render_limit')
        s['_fresh_render_hashes'].add(sha256(payload).hexdigest())

def text_safe(text):
    from .receipt_unruled_policy import text_compatible
    import unicodedata
    compact=re.sub(r'\s+','',unicodedata.normalize('NFKC',text or ''))
    return bool(compact and text_compatible(text) and not _PERSONAL.search(compact))

def insufficient_only(content,mime,text):
    return content_bound(content,mime) and text_safe(text)

def embedded_kind(decision,text):
    # Missing receipt vocabulary in PDF text is not positive sensitive evidence.
    # Embedded text is only a restriction. Fresh, complete rendered-page OCR
    # must still independently establish normal privacy before any AI send.
    if decision.classification=='sensitive_unknown' and decision.reason_code in {'insufficient_evidence','empty_text'}:
        return None
    if (_bound.get() is not None and decision.classification=='sensitive_unknown'
            and decision.reason_code in {'insufficient_evidence','empty_text','sensitive_signal_insufficient'}
            and (not text.strip() or text_safe(text))):return None
    return decision.classification if text.strip() else None

def bound_pipeline(method):
    @wraps(method)
    def call(self,raw,mime,sid,*args,**kwargs):
        source=dict(source_id=sid,version=self.sources[sid]['version'],sha256=sha256(raw).hexdigest(),mime_type=mime)
        with scope(self.inbox_confirmation,source,raw):return method(self,raw,mime,sid,*args,**kwargs)
    return call

def answer_existing(review,config,files):
    """Close only frozen, empty kind questions. Keep all old inputs/UUIDs.

    Runs inside the existing production owner before scan selection. No UI
    registration, financial authority, AI, original operation or retry occurs.
    """
    if config is None:return 0
    from .page_receipt_model import digest
    from .receipt_confirmation import INTAKE_CLOSED_NO_EFFECT_REASON,review_id
    result=0
    for f in files:
        source=dict(source_id=f['id'],version=f.get('version'),sha256=f.get('sha256Checksum'),mime_type=f['mimeType'])
        s=match(config,source)
        if s is None or int(f.get('size',0))!=s['size'] or s['intake'] is None:continue
        key=s['intake']['key'];item=review.items.get(key)
        if (item is None or item.get('kind')!='intake' or item.get('status')!='waiting'
                or item.get('inputs')not in (['']*8,['']*7+['一般の買物']) or digest(item)!=s['intake']['digest']
                or any(item.get('source',{}).get(k)!=source[k] for k in ('source_id','sha256','mime_type'))
                or item.get('folder_id')!=config['folder_id'] or review_id('intake',item['source'])!=key
                or item.get('gate',{}).get('classification') not in {'unknown','sensitive_unknown'}):continue
        requests=review.store.value.get('receipt_hosted_v1',{}).get('requests',{}).values()
        if any(r and r.get('native_ref',{}).get('key')==key and
               (r.get('state')!='draft' or r.get('posting') or r.get('application')) for r in requests):continue
        observed=review.verify_source(source,config['folder_id'])
        if type(observed) is not dict or observed.get('version')!=source['version']:
            raise StateError('receipt_inbox_confirmation_source_changed')
        current=review.items.get(key)
        if current!=item:raise StateError('receipt_inbox_confirmation_source_changed')
        closed=deepcopy(item);closed.update(status='closed_machine',reason=INTAKE_CLOSED_NO_EFFECT_REASON)
        review.save_item(key,closed);result+=1
    return result
