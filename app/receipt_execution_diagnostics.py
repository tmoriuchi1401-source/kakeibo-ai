"""Bounded receipt child failures. Never publish stderr, credentials or inputs."""
import json
import re
from pathlib import Path

PHASES = frozenset({'context', 'parent', 'owner', 'catalog', 'native', 'pdf_owner',
                    'state_install', 'intake', 'registration', 'readback'})
CLASSES = frozenset({'StateError', 'RuntimeError', 'ValueError', 'TypeError', 'KeyError',
    'AttributeError', 'ImportError', 'ModuleNotFoundError', 'RefreshError', 'HttpError',
    'TimeoutError', 'ConnectionError', 'ReadTimeout', 'ConnectTimeout', 'SSLError', 'OSError', 'OtherError'})
FILES = frozenset({'production_source.py', 'receipt_confirmation_production.py',
    'receipt_hosted.py', 'receipt_hosted_review.py', 'receipt_purpose_owner.py',
    'receipt_hosted_writer.py', 'receipt_legacy_posting.py', 'pdf_intake_production.py',
    'pdf_intake_registry.py', 'google_clients.py', 'sheets.py', 'drive_run_state.py', 'receipt_parent_recovery.py',
    'receipt_draft_reconciliation.py','receipt_validation_reconciliation.py','receipt_manual_posting.py',
    'receipt_review_column_cutover.py','receipt_review_column_migration.py'})
PREFIX = 'KAKEIBO_RECEIPT_PHASE:'
RPC_ERRORS=frozenset({'transport_timeout','remote_timeout','remote_cancelled','remote_busy','remote_exception','http_rejected','invalid_response'})
_current_phase = 'context'


def safe(value):
    if type(value) is not dict:return {}
    out={}
    if type(value.get('phase')) is str and value['phase'] in PHASES:out['phase']=value['phase']
    if type(value.get('exception_class')) is str and value['exception_class'] in CLASSES:out['exception_class']=value['exception_class']
    if type(value.get('rpc_error')) is str and value['rpc_error'] in RPC_ERRORS:out['rpc_error']=value['rpc_error']
    site=value.get('site','')
    if isinstance(site,str):
        match=re.fullmatch(r'([a-z_]+\.py):([1-9][0-9]{0,4})',site)
        if match and match[1] in FILES:out['site']=site
    return out


def mark(phase):
    global _current_phase
    if phase not in PHASES:raise ValueError('receipt_diagnostic_phase_invalid')
    _current_phase=phase
    import sys
    # Child stderr is captured in memory by the existing parent. Only the
    # allowlisted phase survives; no HTTP response, path or business value.
    print(PREFIX+phase,file=sys.stderr,flush=True)


def failure(error, phase=None):
    import traceback
    frames=[f for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).name in FILES]
    if len(frames)>1 and Path(frames[-1].filename).name=='receipt_review_column_cutover.py' and frames[-1].name=='require':
        frames.pop()  # Report the failing condition, not the shared helper line.
    return safe(dict(phase=phase or _current_phase,exception_class=type(error).__name__ if type(error).__name__ in CLASSES else 'OtherError',
        rpc_error=getattr(error,'receipt_rpc_error',None),
        site=f'{Path(frames[-1].filename).name}:{frames[-1].lineno}' if frames else ''))


def child_failure(stdout, stderr, *, default_phase):
    """Failure diagnostics only. Never accept a noisy success or retry a child."""
    out=dict(phase=default_phase,exception_class='OtherError')
    for line in stderr.splitlines():
        if line.startswith(PREFIX) and line[len(PREFIX):] in PHASES:out['phase']=line[len(PREFIX):]
    for line in reversed(stdout.splitlines()):
        try:value=json.loads(line)
        except (TypeError,ValueError):continue
        if type(value) is dict and type(value.get('failure')) is int and value['failure']==1:
            diagnostic=safe(value.get('receipt_diagnostic'))
            if diagnostic:return diagnostic
    # An import/crash before JSON must still identify a class and an app site.
    # Never forward the exception message or any non-app traceback location.
    for line in stderr.splitlines():
        match=re.match(r'^([A-Za-z]+Error):',line)
        if match and match[1] in CLASSES:out['exception_class']=match[1]
        match=re.fullmatch(r'\s*File "[^"]*[/\\]app[/\\]([a-z_]+\.py)", line ([1-9][0-9]{0,4}), in [A-Za-z0-9_<>]+',line)
        if match and match[1] in FILES:out['site']=match[1]+':'+match[2]
    return safe(out)
