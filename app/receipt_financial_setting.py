"""Explicit one-bit Root maintenance through the existing zero-accounting lane."""
from copy import deepcopy
from hashlib import sha256
import re
from types import SimpleNamespace

from .drive_run_state import StateError
from .page_receipt_model import digest

SCHEMA='receipt-normal-financial-setting-v1'
OBS={'financial_sha256','financial_metadata_sha256','ui_sha256','registry_sha256','binding_sha256','peer_sha256'}


def require(value):
    if not value:raise StateError('receipt_financial_setting_changed')


def checked(record):
    from . import receipt_capacity_financial_pause as pause
    if type(record)is dict and record.get('schema')==pause.SCHEMA:return pause.checked(record)
    require(type(record) is dict and set(record)=={'schema','native_file_id','before_native_sha256',
        'financial_write_enabled','registration_probe','intake_config_sha256','observations','approval_reference'}
        and record['schema']==SCHEMA and type(record['financial_write_enabled']) is bool
        and type(record['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',record['native_file_id'])
        and type(record['registration_probe']) is str and re.fullmatch('[a-f0-9-]{36}',record['registration_probe'])
        and type(record['approval_reference']) is str and 1<=len(record['approval_reference'])<=1000
        and type(record['observations']) is dict and set(record['observations'])==OBS
        and all(type(v) is str and re.fullmatch('[a-f0-9]{64}',v) for v in
            [record['before_native_sha256'],record['intake_config_sha256'],*record['observations'].values()]))
    return record


def preflight(native,record):
    from . import receipt_capacity_financial_pause as pause
    if type(record)is dict and record.get('schema')==pause.SCHEMA:return pause.preflight(native,record)
    from .receipt_hosted import ReceiptOwner,BUSY
    from .receipt_normal_scope import completed
    checked(record);state=ReceiptOwner(native,financial_apply=True).read()
    require(native.transport.binding.file_id==record['native_file_id'] and completed(native.value) is not None
        and sha256(native.payload).hexdigest()==record['before_native_sha256']
        and state['financial_write_enabled'] is not record['financial_write_enabled']
        and 'review_only_plan' not in state and state['enabled'] and not state['stopped']
        and record['registration_probe'] in state['requests']
        and all(r['state'] not in BUSY for r in state['records'].values())
        and all(r['state']!='started' and r.get('posting',{}).get('phase','complete')=='complete' for r in state['requests'].values()))
    proposed=deepcopy(native.value);proposed['receipt_hosted_v1']['financial_write_enabled']=record['financial_write_enabled']
    ReceiptOwner(SimpleNamespace(value=proposed),financial_apply=True).read()
    return proposed


def operate(native,record,*,intake_raw,guard,observe,port,apply):
    from . import receipt_capacity_financial_pause as pause
    if type(record)is dict and record.get('schema')==pause.SCHEMA:
        return pause.operate(native,record,intake_raw=intake_raw,guard=guard,observe=observe,port=port,apply=apply)
    from .drive_receipts import _receipt_suppression
    proposed=preflight(native,record);require(type(apply) is bool)
    require(sha256((intake_raw or '').encode()).hexdigest()==record['intake_config_sha256'])
    _,only=_receipt_suppression(intake_raw)
    if record['financial_write_enabled']:require(only is not None and all('expected_purchase' in item for item in only))
    before=native.payload
    def inspect():
        status=port.status();registration=port.registration_status(record['registration_probe'])
        require(status.get('enabled') is True and status.get('stopped') is False and status.get('processing_count')==0
            and port.pending()==[] and registration['registration_enabled'] is False
            and registration['backend_enabled'] is True and registration['stopped'] is False)
    for _ in range(2):
        guard();inspect();require(native.transport.read()==before and observe()==record['observations'])
    if apply:
        native.save(proposed)
        guard();inspect();require(native.value==proposed and native.transport.read()==native.payload and observe()==record['observations'])
    return dict(found=1,written=0,needs_review=0,financial_write_count=0)


def run_context(settings,native,record,*,env,authority,port,binding,observer,apply):
    from .receipt_parent_recovery import financial_observation
    from .google_clients import read_only_sheets_service
    from .receipt_review_column_cutover import read_grid
    from .receipt_pdf_review import open_reviews
    sheets=read_only_sheets_service();registry=open_reviews(env,settings).store
    def observe():
        grid=read_grid(observer)
        value=dict(financial_observation(settings,sheets),registry_sha256=digest(registry.load()),
            ui_sha256=digest(dict(book=observer.book_metadata(),grid=grid,catalog=observer.catalog())),
            binding_sha256=digest(binding),peer_sha256=port.status()['source_binding_operator']['peer_properties_sha256'])
        from . import receipt_capacity_financial_pause as pause
        if record['schema']==pause.SCHEMA:
            from .receipt_review_capacity_restore import source_digest
            from .receipt_review_capacity_cutover import source_guard
            from .receipt_review_capacity_migration import normalize
            source=source_guard(normalize(grid[1],after=port.capacity_financial_status()['capacity']==100))
            value['capacity_ui_sha256']=source_digest(source);value['capacity_preimage_sha256']=digest(source)
        return value
    return operate(native,record,intake_raw=env.get('RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),
        guard=authority.check,observe=observe,port=port,apply=apply)
