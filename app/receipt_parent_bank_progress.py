"""GET-only proof of a completed bank no-op after a fixed receipt record.

The separately approved receipt business bytes and UUID never change. This
observer grants no retry, bank action, finance, UI, AI or original operation.
"""
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import base64,json,re,sqlite3

from .drive_run_state import StateError,StateBinding,validate
from .page_receipt_model import digest
from .production_ledger import validate_ledger,ProductionLedger
from .production_run import COUNT_KEYS
from .aupay_card_incremental_recovery import _rows
from . import aupay_card_bank_premises as bank

SCHEMA='receipt-parent-bank-noop-observation-v1'
KEY='receipt_parent_reconciliation_bank_observation'
LOG_ZEROS=('written','write_requests','bank_home_write_requests','bank_ui_updates',
    'bank_usage_metadata_writes','bank_rule_applications_new','bank_rule_counts_updated',
    'income_created','deposit_imports_created','deposit_reviews_saved','failure')


def require(value):
    if not value:raise StateError('receipt_pdf_intake_reconciliation_changed')


def stamp(value):
    try:
        result=datetime.fromisoformat(value.replace('Z','+00:00'))
        require(result.tzinfo is not None)
        return result
    except (ValueError,TypeError,AttributeError):
        raise StateError('receipt_pdf_intake_reconciliation_changed')from None


def hash_value(value):return type(value)is str and re.fullmatch('[a-f0-9]{64}',value)


def checked(context,record):
    from .receipt_pdf_intake_recovery import OBSERVED
    require(record['schema']==OBSERVED and type(context)is dict
        and set(context)=={'schema','record_sha256','descriptor','evidence_reference'}
        and context['schema']==SCHEMA and context['record_sha256']==digest(record)
        and context['evidence_reference']==digest({k:v for k,v in context.items()if k!='evidence_reference'})
        and len(json.dumps(context,ensure_ascii=False,separators=(',',':')).encode())<=2600)
    d=context['descriptor']
    require(type(d)is dict and set(d)=={'parent','bank','bank_file_id','run_id','job_id',
        'parent_metadata_sha256','bank_metadata_sha256'}
        and type(d['bank_file_id'])is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',d['bank_file_id'])
        and all(type(d[k])is int and d[k]>0 for k in ('run_id','job_id'))
        and all(hash_value(d[k])for k in ('parent_metadata_sha256','bank_metadata_sha256')))
    for label in ('parent','bank'):
        refs=d[label]
        require(type(refs)is list and len(refs)==3 and len({r.get('id')for r in refs if type(r)is dict})==3)
        for ref in refs:
            require(type(ref)is dict and set(ref)=={'id','modifiedTime','sha256'}
                and type(ref['id'])is str and re.fullmatch('[A-Za-z0-9_-]{1,200}',ref['id'])
                and hash_value(ref['sha256']))
            stamp(ref['modifiedTime'])
        require(all(stamp(a['modifiedTime'])<stamp(b['modifiedTime'])for a,b in zip(refs,refs[1:])))
    require(d['parent'][0]['sha256']==record['parent_sha256'])
    return context


def raw_node(node,ref):
    require(type(node)is dict and set(node)=={'ref','raw_b64'}and node['ref']==ref
        and type(node['raw_b64'])is str and len(node['raw_b64'])<=90*1024*1024)
    try:raw=base64.b64decode(node['raw_b64'],validate=True)
    except ValueError:raise StateError('receipt_pdf_intake_reconciliation_changed')from None
    require(len(raw)<=64*1024*1024 and sha256(raw).hexdigest()==ref['sha256'])
    return raw


def log_observation(text,run_id,job_id):
    """Read fixed value-free fields, never unmask strings or store raw logs."""
    require(type(text)is str and len(text.encode())<=512*1024
        and 'EVENT_SCHEDULE: 47 21 * * *'in text)
    rows=[v for v in text.splitlines()if '"scope": "drive_bank"'in v and '"mode": "apply"'in v and '"bank_mode"'in v]
    require(len(rows)==1);row=rows[0]
    require('"bank_mode": "apply"'in row and '"success": true'in row and '"status": "success"'in row
        and row.count('"sources":')==row.count('"bank":')==1
        and not any('"'+k+'":'in row for k in ('amazon','receipts','aupay_card','aupay_balance','paypay',
            'review_apply','reconcile','auto_expense','review_refresh','expenses_refresh')))
    for key in LOG_ZEROS:
        values=re.findall('"'+key+r'":\s*([0-9]+)(?=\s*[,}*])',row)
        require(values and all(int(v)==0 for v in values))
    times=re.findall(r'"last_success":\s*"([0-9T:.+Z-]+)"',row)
    durations=re.findall(r'"duration_seconds":\s*([0-9]+(?:\.[0-9]+)?)',row)
    require(len(times)==len(durations)==1);stamp(times[0])
    return dict(schema=SCHEMA,run_id=run_id,job_id=job_id,scope='drive_bank',event='schedule',
        last_success=times[0],duration_seconds=float(durations[0]),zero_fields=list(LOG_ZEROS),
        raw_log_sha256=sha256(text.encode()).hexdigest())


def sqlite_schema(native):
    raw=base64.b64decode(native['files']['bank-recurring.sqlite3']['data'],validate=True)
    db=sqlite3.connect(':memory:')
    try:
        db.deserialize(raw);db.execute('PRAGMA trusted_schema=OFF');db.execute('PRAGMA query_only=ON')
        return db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name').fetchall()
    finally:db.close()


def verify(raw,binding,record,observation):
    """Pure exact chain proof. Returns no write capability or effective business record."""
    from .receipt_pdf_intake_recovery import parent_proposal
    require(type(observation)is dict and set(observation)=={'context','proof'})
    context=checked(observation['context'],record);d=context['descriptor'];p=observation['proof']
    require(type(p)is dict and set(p)=={'nodes','metadata','run','job','log','code_sha256'}
        and type(p['nodes'])is dict and set(p['nodes'])=={'parent','bank'}
        and type(p['metadata'])is dict and set(p['metadata'])=={'parent','bank'})
    payloads={}
    for label in ('parent','bank'):
        require(type(p['nodes'][label])is list and len(p['nodes'][label])==3
            and digest(p['metadata'][label])==d[label+'_metadata_sha256'])
        payloads[label]=[raw_node(n,ref)for n,ref in zip(p['nodes'][label],d[label])]
    require(raw==payloads['parent'][-1])
    # Validate the ORIGINAL approved pending parent without rebasing/fabricating
    # its initial history. The observed bank transition starts at those bytes.
    parent_proposal(payloads['parent'][0],binding,record)
    parents=[validate_ledger(v,binding)for v in payloads['parent']]
    bb=StateBinding('bank_pdf_drive',binding.spreadsheet_id,binding.folder_id,d['bank_file_id'])
    natives=[validate(v,bb)for v in payloads['bank']]
    a,b,c=parents;n0,n1,n2=natives
    require(a['sources']['bank']['phase']=='ready'and not a['sources']['bank']['attempt']and not a['sources']['bank']['error'])
    expected=deepcopy(a);expected['generation']+=1
    expected['sources']['bank'].update(phase='pending',attempt=b['sources']['bank']['attempt'],error='')
    require(b==expected and len(b['sources']['bank']['attempt'])==32)
    expected=deepcopy(n0);expected.update(generation=n0['generation']+1,phase='pending',attempt=n1['attempt'])
    require(n0['phase']=='ready'and not n0['attempt']and n1==expected and len(n1['attempt'])==32)
    expected=deepcopy(n0);expected.update(generation=n0['generation']+2,phase='ready',attempt='')
    require(set(n0['files'])==set(n2['files'])and 'bank-recurring.sqlite3'in n0['files'])
    expected['files']['bank-recurring.sqlite3']=deepcopy(n2['files']['bank-recurring.sqlite3'])
    require(n2==expected and sqlite_schema(n0)==sqlite_schema(n2))
    old=_rows(n0,'bank-recurring.sqlite3','recurring_runs');new=_rows(n2,'bank-recurring.sqlite3','recurring_runs')
    added=[v for v in new if v not in old]
    require(len(new)==len(old)+1 and len(added)==1 and all(v in new for v in old))
    row=added[0]
    try:result=json.loads(row['summary_json'])
    except (ValueError,TypeError):raise StateError('receipt_pdf_intake_reconciliation_changed')from None
    require(result['status']==row['status']=='noop'and result['safe_noop']is True
        and result['source']=='bank_pdf_drive'and result['run_id']==row['run_id']
        and all(type(result.get(k))is int and result[k]==0 for k in bank.ZERO_COUNTS))
    require(row['window_start']==result['source_window_start']and row['window_end']==result['source_window_end']
        and stamp(row['window_start'])<=stamp(row['window_end']))
    cp0=_rows(n0,'bank-recurring.sqlite3','recurring_checkpoint');cp2=_rows(n2,'bank-recurring.sqlite3','recurring_checkpoint')
    require(cp2==cp0 or cp2==[dict(singleton=1,successful_window_end=result['source_window_end'],run_id=result['run_id'])])
    if cp0 and cp2:require(stamp(cp2[0]['successful_window_end'])>=stamp(cp0[0]['successful_window_end']))
    counts={k:v for k,v in result.items()if k in COUNT_KEYS and type(v)is int and v>=0}
    counts['preview_cursor_epoch']=max(a['sources']['bank']['counts'].get('preview_cursor_epoch',0),counts.get('preview_cursor_epoch',0))
    terminal=c['sources']['bank']
    expected=deepcopy(a);expected['generation']+=2
    expected['sources']['bank'].update(phase='ready',attempt='',error='',counts=counts,
        last_success=terminal['last_success'],duration_seconds=terminal['duration_seconds'])
    require(c==expected)
    run=p['run'];job=p['job'];log=p['log']
    require(set(run)==set(bank.RUN_KEYS)and set(job)==set(bank.JOB_KEYS)
        and run['id']==d['run_id']and job['id']==d['job_id']and run['head_sha']==record['failed_sha']
        and run['head_branch']=='main'and run['run_attempt']==1 and run['event']=='schedule'
        and run['path']==bank.BANK_WORKFLOW and run['status']=='completed'and run['conclusion']=='success'
        and job['name']=='production'and job['status']=='completed'and job['conclusion']=='success')
    require(type(log)is dict and set(log)=={'schema','run_id','job_id','scope','event','last_success',
        'duration_seconds','zero_fields','raw_log_sha256'}and log['schema']==SCHEMA
        and log['run_id']==run['id']and log['job_id']==job['id']and log['scope']=='drive_bank'
        and log['event']=='schedule'and log['last_success']==terminal['last_success']
        and type(log['duration_seconds'])in {int,float}and log['zero_fields']==list(LOG_ZEROS)
        and hash_value(log['raw_log_sha256']))
    require(set(p['code_sha256'])==set(bank.CODE_PATHS)and all(hash_value(v)for v in p['code_sha256'].values())
        and bank.digest(p['code_sha256'])in bank.REVIEWED_BANK_CODE_SHA256)
    start=stamp(job['started_at']);end=stamp(job['completed_at'])
    # The source report includes parent begin/finish persistence; the saved
    # ledger duration measures the child. Preserve both measured quantities.
    require(terminal['duration_seconds']<=log['duration_seconds']<=(end-start).total_seconds())
    times=[stamp(d['parent'][1]['modifiedTime']),stamp(d['bank'][1]['modifiedTime']),stamp(row['recorded_at']),
        stamp(d['bank'][2]['modifiedTime']),stamp(terminal['last_success']),stamp(d['parent'][2]['modifiedTime'])]
    require(stamp(d['parent'][0]['modifiedTime'])<start and stamp(d['bank'][0]['modifiedTime'])<start
        and stamp(run['created_at'])<=start<end<=stamp(run['updated_at'])
        and all(start<t<end for t in times)and all(x<y for x,y in zip(times,times[1:])))
    return digest(p)


def proposed_parent(raw,binding,record,observation):
    verify(raw,binding,record,observation)
    class Memory:
        def __init__(self):self.raw=raw
        def read(self):return self.raw
        def write(self,value):self.raw=value
    memory=Memory();ProductionLedger(memory,binding).release_after_reconciliation('receipts',
        observed_digest=sha256(raw).hexdigest(),evidence_reference=record['evidence_reference'])
    return memory.raw


def collect(context,record,drive,github,binding,bank_file_id,*,log_read=None):
    """Independent authenticated GETs; config contains references, never evidence grants."""
    checked(context,record);d=context['descriptor'];require(d['bank_file_id']==bank_file_id)
    def get(request):
        require(request.method=='GET');return request.execute(num_retries=0)
    proof=dict(nodes={},metadata={})
    for label,fid in (('parent',binding.file_id),('bank',bank_file_id)):
        fields='id,parents,trashed,mimeType,version,modifiedTime,size,md5Checksum'
        meta=get(drive.files().get(fileId=fid,supportsAllDrives=True,fields=fields))
        require(digest(meta)==d[label+'_metadata_sha256'])
        refs=[];token=None
        for _ in range(32):
            value=get(drive.revisions().list(fileId=fid,pageSize=1000,pageToken=token,fields='nextPageToken,revisions(id,modifiedTime)'))
            refs+=value.get('revisions',[]);token=value.get('nextPageToken')
            if not token:break
        require(not token and len(refs)==len({v['id']for v in refs}))
        first=next((i for i,v in enumerate(refs)if v['id']==d[label][0]['id']),-1)
        require(first>=0 and refs[first:]==[{k:v for k,v in ref.items()if k!='sha256'}for ref in d[label]])
        nodes=[]
        for ref in d[label]:
            raw=get(drive.revisions().get_media(fileId=fid,revisionId=ref['id']))
            raw=raw.encode()if type(raw)is str else raw
            require(type(raw)is bytes and len(raw)<=64*1024*1024)
            nodes.append(dict(ref=deepcopy(ref),raw_b64=base64.b64encode(raw).decode()))
            raw_node(nodes[-1],ref)
        current=get(drive.files().get_media(fileId=fid,supportsAllDrives=True))
        current=current.encode()if type(current)is str else current
        require(type(current)is bytes and current==base64.b64decode(nodes[-1]['raw_b64']))
        require(get(drive.files().get(fileId=fid,supportsAllDrives=True,fields=fields))==meta)
        proof['nodes'][label]=nodes;proof['metadata'][label]=meta
    run=github.get('actions/runs/'+str(d['run_id']))
    jobs=github.get('actions/runs/'+str(d['run_id'])+'/jobs?per_page=100')
    require(jobs['total_count']==len(jobs['jobs'])==1 and jobs['jobs'][0]['id']==d['job_id'])
    proof['run']={k:run[k]for k in bank.RUN_KEYS};proof['job']={k:jobs['jobs'][0][k]for k in bank.JOB_KEYS}
    text=(log_read or (lambda jid:bank._job_log(github,jid)))(d['job_id']).replace('\r\n','\n')
    proof['log']=log_observation(text,d['run_id'],d['job_id']);proof['code_sha256']={}
    for path in bank.CODE_PATHS:
        value=github.get('contents/'+path+'?ref='+run['head_sha'])
        data=base64.b64decode(value['content']).decode('utf8').replace('\r\n','\n')
        proof['code_sha256'][path]=sha256(data.encode()).hexdigest()
    observation=dict(context=deepcopy(context),proof=proof)
    raw=raw_node(proof['nodes']['parent'][-1],d['parent'][-1]);verify(raw,binding,record,observation)
    return observation
