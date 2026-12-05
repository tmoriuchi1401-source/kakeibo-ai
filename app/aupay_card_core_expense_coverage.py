"""Verify same-checkpoint CORE expense completions, never ignore no-op rows.

Retain the immutable old native business image and all old audit rows. Only
existing CARD-EXPENSE records with independently materialized owner/expense
readback may extend it. No writer, signature issuer, store or workflow.
"""
import base64
from datetime import datetime
import json
import re
import sqlite3
from contextlib import closing

from .aupay_card_window_preview import require
from .aupay_card_incremental_recovery import _hash,_rows
from .drive_run_state import CARD_FILES

BASE_GENERATION=151
BASE_ROWS=86
BASE_RECORDED_AT='2026-12-02T01:25:01.298440+09:00'
BASE_LOGICAL_ROOT='e74e99093ccc6c69b87066bad4934b14225bfc2103c116f56ae14b6a6c29f1cf'
SUMMARY_KEYS={'run_id','status','failure','source_window_start','source_window_end','card_aliases',
    'expense_contract_sha256','expense_rows','expense_yen','financial_before_sha256','financial_after_sha256'}


def logical_root(native,retained):
    require(set(native['files'])==set(CARD_FILES),'core_expense_history_changed')
    files={}
    for file,tables in CARD_FILES.items():
        with closing(sqlite3.connect(':memory:')) as con:
            con.deserialize(base64.b64decode(native['files'][file]['data'],validate=True))
            con.execute('PRAGMA trusted_schema=OFF');con.execute('PRAGMA query_only=ON')
            schema=con.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name').fetchall()
        files[file]=dict(schema=_hash(schema),tables={table:_hash(sorted(
            retained if file=='recurring.sqlite3' and table=='recurring_runs' else _rows(native,file,table),key=_hash))
            for table in sorted(tables)})
    return _hash(dict(envelope={k:v for k,v in native.items() if k not in {'generation','files'}},files=files))


def verify(native,checkpoint_value,*,db,rule_enabled):
    """GET-only and value-preserving. Caller keeps the existing checkpoint,
    pending/UNKNOWN, fixed parent-card, execution and common-lock guards.
    """
    from .aupay_card_aliases import merge_registry,resolve_aliases,validate_owner_expenses
    from .aupay_card_expense_stage import selected_plan
    rows=_rows(native,'recurring.sqlite3','recurring_runs');cutoff=datetime.fromisoformat(BASE_RECORDED_AT)
    retained=[r for r in rows if datetime.fromisoformat(r['recorded_at'])<=cutoff]
    later=sorted((r for r in rows if datetime.fromisoformat(r['recorded_at'])>cutoff),key=lambda r:r['recorded_at'])
    require(len(retained)==BASE_ROWS and logical_root(native,retained)==BASE_LOGICAL_ROOT,
        'core_expense_history_changed')
    require(later and type(native['generation']) is int and native['generation']==BASE_GENERATION+2*len(later),
        'core_expense_generation_changed')
    registry=merge_registry(e for row in retained for e in json.loads(row['summary_json']).get('card_aliases',[]))
    imports=db.get('取込データ!A2:L');expenses=db.get('支出明細!A2:M')
    for row in later:
        s=json.loads(row['summary_json']);ids=[e['owner'] for e in s.get('card_aliases',[])]
        require(set(s)==SUMMARY_KEYS and re.fullmatch(r'CARD-EXPENSE:[a-f0-9]{32}',row['run_id'])
            and row['run_id']==s['run_id'] and row['status']==s['status']=='noop' and type(s['failure']) is int and s['failure']==0
            and row['window_start']==row['window_end']==s['source_window_start']==s['source_window_end']==checkpoint_value
            and 0<len(ids)<=100 and len(set(ids))==len(ids) and type(s['expense_rows']) is int and s['expense_rows']==len(ids)
            and all(re.fullmatch('[a-f0-9]{64}',s[k]) for k in ('expense_contract_sha256','financial_before_sha256','financial_after_sha256'))
            and s['financial_before_sha256']!=s['financial_after_sha256'],'core_expense_record_changed')
        old={e['owner']:e for e in registry};categories={}
        for e in s['card_aliases']:
            prior=old.get(e['owner']);changes=e.get('owner_changes',[])
            require(prior and len(changes)==len(prior.get('owner_changes',[]))+1
                and changes[:-1]==prior.get('owner_changes',[])
                and {k:v for k,v in prior.items() if k not in {'owner_changes','owner_row_sha256'}}==
                    {k:v for k,v in e.items() if k not in {'owner_changes','owner_row_sha256'}}
                and changes[-1]['plan_sha256']==s['expense_contract_sha256'],'core_expense_owner_changed')
            categories[e['owner']]=changes[-1]['expense'][5:7]
        registry=merge_registry((*registry,*s['card_aliases']))
        plan=selected_plan(db,ids,categories,rule_enabled,expected=s['expense_contract_sha256'])
        require(not plan['rows'] and set(plan['already_posted'])==set(ids) and len(plan['completed_rows'])==len(ids)
            and type(s['expense_yen']) is int and s['expense_yen']==sum(r['expense'][4] for r in plan['completed_rows']),
            'core_expense_readback_changed')
    # Intermediate registries describe the earlier CORE completion, whereas
    # Sheets already contains ALL later completions. Validate physical owners
    # against the final append-only registry, never an intermediate image.
    resolve_aliases([],imports,registry);validate_owner_expenses(registry,expenses)
    require(db.get('取込データ!A2:L')==imports and db.get('支出明細!A2:M')==expenses,'core_expense_concurrent_edit')
    return True
