"""Compare the receipt-only shared delta with the reviewed main contract.

No authority, historical bank evidence or live settings are changed here.
The Draft candidate's exact hash still requires the normal main review gate.
"""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from app.aupay_card_bank_premises import CODE_PATHS, REVIEWED_BANK_CODE_SHA256, code_contract, digest

ROOT = Path(__file__).resolve().parents[1]
BASE_SHA = 'dbdf9b4c3ebcd566a022ced39ced3b97afc10405'
# Captured from public, reviewed main's exact Git objects, not the candidate.
BASE_CODE = {
    '.github/workflows/kakeibo-production.yml': '9ff60b838d1b990744812357c5c10b54381672065b0692e5729b5d7fbf202c89',
    'app/production_flow.py': '923c19c3d31ee7a011224bc353dbc84618b6ad9b653e887ae384d88ab8c111bf',
    'app/production_run.py': 'ea9755102e8339273d6148062c26ab40b17f3f1ac355485b6f1236371ce90822',
    'app/production_ledger.py': 'cd7cd8c6fd50e63e8c6f8db798e737387c427cd414da73559657a768561181b4',
    'app/drive_run_state.py': '3c22600cc7f2e09d2004a0ab197b9bdef7d8345240d0c8a83e9c7e9a0f45aeb3',
    'app/bank_pdf_recurring.py': '48f798a8590a13da2b72abdab3ede95e99e11aca54d5b657414067c94411c3ea',
    'app/bank_review_refresh.py': '3bd66d97626c4a2ed1730c7d17a0d9e5843b3278e63b9b8dc86204627ea58bc7',
}
BASE_WORKFLOW = 'a036bc4ce7d104176404ba6e8f23d557c048a85449f654ca0a7e916a83a26246'
BASE_FLOW_AST = '021996e6dcffcd5ec32c8d64a278e9794244221cfb2a03aadd217def2b70be0a'
RECEIPT_DELTA = (
    "if source != 'receipts' or not apply:\n    child_env.pop('GOOGLE_RECEIPT_OWNER_TOKEN_JSON', None)",
    "if source == 'receipts' and effective_apply and ledger is not None:\n"
    "    prepared = dict(env, RECEIPT_PARENT_ATTEMPT=ledger.value['sources']['receipts']['attempt'])\n"
    "    return invoke(source, apply=True, env=prepared)",
)


def sha(value): return hashlib.sha256(value.encode('utf-8')).hexdigest()


def without_all_inbox_delta(path, source):
    if path=='app/production_flow.py':
        native_admission=json.loads((ROOT/'tests/fixtures/receipt_parent_admission_shared_delta.json').read_text(encoding='utf8'))
        assert native_admission['base_git_sha']=='1e2ed6ce02e3c503f954d0c5c31efb001b724ba7'
        assert native_admission['base_sha256']=='f94d4a5e076420cab0c507fa05cb48a9c90de175f7343c1b5002d3e8747e420f'
        assert native_admission['after_sha256']=='0299e617ae96bba75d833d96a8f6c62ad65887c0177a16526f768dd4a89e3a05'
        assert len(native_admission['blocks'])==4
        if 'def verify_receipt_parent_admission'in source:
            assert sha(source)==native_admission['after_sha256'],'unreviewed native parent admission'
            for block in native_admission['blocks']:
                assert source.count(block['after'])==1
                source=source.replace(block['after'],block['before'],1)
            assert sha(source)==native_admission['base_sha256'],'native admission changed unrelated execution'
        capacity=json.loads((ROOT/'tests/fixtures/receipt_capacity_parent_shared_delta.json').read_text(encoding='utf8'))
        assert capacity['base_git_sha']=='3a010269383d2456a4d1d16f43e433b3fc4a2597'
        assert capacity['base_sha256']=='e181f4f400a252533319c1348233207cd80c3c602b3ffc93074f3e0a6f950fc1'
        assert capacity['after_sha256']=='f94d4a5e076420cab0c507fa05cb48a9c90de175f7343c1b5002d3e8747e420f'
        assert len(capacity['blocks'])==2
        if 'selected_capacity_configuration'in source:
            assert sha(source)==capacity['after_sha256'],'unreviewed capacity parent boundary'
            for block in capacity['blocks']:
                assert source.count(block['after'])==1
                source=source.replace(block['after'],block['before'],1)
            assert sha(source)==capacity['base_sha256'],'capacity changed nonreceipt execution'
        admission=json.loads((ROOT/'tests/fixtures/receipt_worker_admission_shared_delta.json').read_text(encoding='utf8'))
        assert admission['base_git_sha']=='4c2443584aeb633c19cc6b9b03de57981a69f2f0'
        assert admission['base_sha256']=='57d9254d520aed2a9ae96d16dd8970c95afc5b3f5eb06aee4593e797db39a478'
        assert admission['after_sha256']=='e181f4f400a252533319c1348233207cd80c3c602b3ffc93074f3e0a6f950fc1'
        assert len(admission['blocks'])==2
        if 'A fresh worker' in source:
            assert sha(source)==admission['after_sha256'],'unreviewed receipt worker admission'
            for block in admission['blocks']:
                assert source.count(block['after'])==1
                source=source.replace(block['after'],block['before'],1)
            assert sha(source)==admission['base_sha256'],'worker admission changed nonreceipt execution'
        completion=json.loads((ROOT/'tests/fixtures/receipt_completion_shared_delta.json').read_text(encoding='utf8'))
        assert completion['base_git_sha']=='c5b7ef3b7c2dbb9b75d23763986a8b84633e6424'
        assert completion['base_sha256']=='45463adb9a69568ced78619cd89d3bf85581ec750f559ea444994b0602957bb4'
        assert completion['after_sha256']=='57d9254d520aed2a9ae96d16dd8970c95afc5b3f5eb06aee4593e797db39a478'
        assert len(completion['blocks'])==1
        if 'COMPLETION_SECONDS' in source or 'partial=error.stderr' in source:
            assert sha(source)==completion['after_sha256'],'unreviewed receipt completion boundary'
            for block in completion['blocks']:
                assert source.count(block['after'])==1
                source=source.replace(block['after'],block['before'],1)
            assert sha(source)==completion['base_sha256'],'receipt completion changed nonreceipt execution'
        security=json.loads((ROOT/'tests/fixtures/security_log_shared_delta.json').read_text(encoding='utf8'))
        if source==security['flow_after']:source=security['flow_before']
        else:
            # Historical reversals call this again on older fixed sources.
            # An altered new telemetry block must never enter those reversals.
            assert 'from .gemini_diagnostics import records as api_records'not in source,'unreviewed diagnostic execution change'
    if path=='.github/workflows/kakeibo-production.yml':
        security=json.loads((ROOT/'tests/fixtures/security_log_shared_delta.json').read_text(encoding='utf8'))
        assert security['base_git_sha']=='6c216d141e531fba25fceaf6d52d0d9784be64b1'
        assert sha(security['before'])==security['base_sha256']
        if source!=security['before']:
            assert source==security['after'],'unreviewed security workflow change'
            source=security['before']
    fixed=json.loads((ROOT/'tests/fixtures/receipt_all_inbox_shared_delta.json').read_text(encoding='utf8'))
    assert fixed['base_git_sha']=='5484f645e8663db221c2ba64cfe6c564486b73f5'
    expected={
        '.github/workflows/kakeibo-production.yml':('cc738166c6b907fd632562ea62a1d038d966582743e712f7553bada44fe561c4',2),
        'app/production_flow.py':('f7148372999475ff4305fffde1078354f219d4bc413978a58977d6cd7f7423e2',3),
        'app/production_run.py':('f4f5deb982ed76dcb56edf1fc93497a60078a4fd62252663167afe4962087459',1),
    }
    delta=fixed['files'][path]
    assert (delta['base_sha256'],len(delta['blocks']))==expected[path]
    # Nested historical reversals may already have received exact main306.
    if sha(source)==delta['base_sha256']:return source
    for block in delta['blocks']:
        assert source.count(block['after'])==1,'fixed receipt work-window delta changed'
        source=source.replace(block['after'],block['before'],1)
    assert sha(source)==delta['base_sha256'],'unreviewed main306 execution change'
    return source


def without_existing_review_delta(path, source):
    source=without_all_inbox_delta(path,source)
    if path=='app/production_flow.py':
        # A finite declaration is forwarded only in the confirmation branch.
        # Removing this exact block must reconstruct the already-reviewed
        # shared file; all existing whole-file and bank mutation checks stay.
        inbox=("    if source=='receipt_confirmation':\n"
               "        # The scanner receives only the finite, validated source declaration;\n"
               "        # OAuth credentials and AI keys still never cross this boundary.\n"
               "        from .receipt_inbox_confirmation import configuration as inbox_configuration,SCAN_ENV\n"
               "        child_env.pop(SCAN_ENV,None)\n"
               "        inbox=inbox_configuration(env)\n"
               "        if inbox is not None:child_env[SCAN_ENV]=json.dumps(inbox,ensure_ascii=False,separators=(',',':'))\n")
        assert source.count(inbox)==1,'fixed inbox declaration boundary changed'
        source=source.replace(inbox,'',1)
        before="            if posting_plan is None and pdf_plan is None and review_only_configuration(env) is not None:\n"
        after=("            source_operation = source_configuration(env)\n"
               "            if posting_plan is None and pdf_plan is None and (review_only_configuration(env) is not None\n"
               "                    or source_operation is not None and source_operation['mode'] == 'restore'):\n")
        assert source.count(after)==1,'fixed restore parent delta changed'
        source=source.replace(after,before,1)
        assert sha(source)=='16c2f2c80cf9162ab08d0b4574b2d074dcac9c5b6415c0b15dcd8a549bddd014','unreviewed main268 execution change'
    if path=='.github/workflows/kakeibo-production.yml':
        line='          RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS: ${{ secrets.RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS }}\n'
        assert source.count(line)==1,'fixed receipt suppression Secret changed'
        source=source.replace(line,'',1)
        assert sha(source)=='228865856cea83f8e186513bb8c58a2097a71f9ec1c8b859645fc6ad3da069d4','unreviewed main263 execution change'
    fixed=json.loads((ROOT/'tests/fixtures/receipt_existing_review_shared_delta.json').read_text(encoding='utf-8'))
    assert fixed['base_git_sha']=='62d65a0c4159af578e62cbab4f031f2739fdb6bd'
    expected={
        'app/production_flow.py':('d54723601831ac5d4b26595d4e0bb198605f600b2ef44fe311214bcad205a62e',3),
        '.github/workflows/kakeibo-production.yml':('41c4d13ccc542a16645749b8032d5edd0d18bc8839df0d47e871c9c4b4c10ac4',4),
    }
    delta=fixed['files'][path]
    assert (delta['base_sha256'],len(delta['blocks']))==expected[path]
    for block in delta['blocks']:
        assert source.count(block['after'])==1,'fixed existing review delta changed'
        source=source.replace(block['after'],block['before'],1)
    assert sha(source)==delta['base_sha256'],'unreviewed main254 execution change'
    return source


def reviewed_workflow():
    path='.github/workflows/kakeibo-production.yml'
    source=without_existing_review_delta(path,(ROOT/path).read_text(encoding='utf-8'))
    return yaml.load(source,Loader=yaml.BaseLoader)


def without_incident_receipt_delta(path,source):
    """Reverse only the fixed receipt-only blocks, then compare the whole file.

    The fixture captures the public reviewed main before this incident change.
    Unknown changes, including inside a declared block, fail this comparison.
    """
    if path == 'app/production_flow.py' and 'target = target_configuration(env)' in source:
        pinned = json.loads((ROOT/'tests/fixtures/receipt_pinned_pdf_review_shared_delta.json').read_text(encoding='utf-8'))
        ordering = pinned['ledger_order']
        assert ordering['after_sha256'] == 'b17c2f5a5bcfc3b834d2a079bb1b72de4c63a1d4fdd120604614ddc2151bb5a4'
        assert len(ordering['blocks']) == 3 and sha(source) == ordering['after_sha256']
        for block in ordering['blocks']:
            assert source.count(block['after']) == 1
            source = source.replace(block['after'], block['before'], 1)
        assert pinned['base_sha256'] == '0299e617ae96bba75d833d96a8f6c62ad65887c0177a16526f768dd4a89e3a05'
        assert pinned['after_sha256'] == '61480531d1a47a47a1ee2386deccf0540c38eede7855f2cbb9d15f5fd45c76d6'
        assert len(pinned['inserted_blocks']) == 2 and sha(source) == pinned['after_sha256']
        for block in pinned['inserted_blocks']:
            assert source.count(block) == 1
            source = source.replace(block, '', 1)
        assert sha(source) == pinned['base_sha256']
    source=without_all_inbox_delta(path,source)
    if path=='app/production_run.py':
        before='COUNT_KEYS = frozenset({\n'
        after=('from .receipt_execution_diagnostics import PDF_HOLD_COUNTS\n\n'
               'COUNT_KEYS = PDF_HOLD_COUNTS | frozenset({\n')
        assert source.count(after)==1,'fixed PDF count-only delta changed'
        source=source.replace(after,before,1)
        assert sha(source)=='b7def2f601f0bfb6e998e4e1320783eb939c4c628e4f979f618517428deddcad','unreviewed main285 execution change'
    if path=='app/production_flow.py':
        source=without_existing_review_delta(path,source)
        normal=json.loads((ROOT/'tests/fixtures/receipt_normal_cutover_shared_delta.json').read_text(encoding='utf-8'))
        assert normal['base_git_sha']=='62fe781968be72ec2f54fc3618d7a691e2c452f1'
        assert normal['base_sha256']=='828b9e6ba5f4e73f91b3304c8b58ab434de783f9f5164c121375773398a75e76'
        assert len(normal['blocks'])==5
        for block in normal['blocks']:
            assert source.count(block['after'])==1,'fixed normal inbox delta changed'
            source=source.replace(block['after'],block['before'],1)
        assert sha(source)==normal['base_sha256'],'unreviewed main244 execution change'
        pdf=json.loads((ROOT/'tests/fixtures/receipt_registered_pdf_shared_delta.json').read_text(encoding='utf-8'))
        assert pdf['base_git_sha']=='591517a1b98c4562a73ff6dfe6b6d9f9ee064380'
        assert pdf['base_sha256']=='b30b5fc08c59bd9f442232c3af60ff73fdeb3cce73fda8a8a77f0a1be8599ad3'
        for block in pdf['blocks']:
            assert source.count(block['after'])==1,'fixed registered PDF delta changed'
            source=source.replace(block['after'],block['before'],1)
        assert sha(source)==pdf['base_sha256'],'unreviewed main243 execution change'
        native=json.loads((ROOT/'tests/fixtures/receipt_native_source_shared_delta.json').read_text())
        assert native['base_git_sha']=='1fba7e0639cdbde600acc5959dbeb2e411d8592e'
        assert native['base_sha256']=='9f968d163772069a6e5ecfa48cb56f9e12d12769aa9626eabfb94d8ce72a26d1'
        for block in native['blocks']:
            assert source.count(block['after'])==1,'fixed native-source preview delta changed'
            source=source.replace(block['after'],block['before'],1)
        assert sha(source)==native['base_sha256'],'unreviewed main241 execution change'
        preview=json.loads((ROOT/'tests/fixtures/receipt_column_preview_shared_delta.json').read_text())
        assert preview['base_git_sha']=='a78f06a4fe5c62a042a3fdf65b67277f51827b5f'
        assert preview['base_sha256']=='3de397b78a174e39a5627a44904160c6b614484020191eee07b1e00f07f556cf'
        for block in preview['blocks']:
            assert source.count(block['after'])==1,'fixed column preview delta changed'
            source=source.replace(block['after'],block['before'],1)
        assert sha(source)==preview['base_sha256'],'unreviewed main237 execution change'
        fixed=json.loads((ROOT/'tests/fixtures/receipt_manual_posting_shared_delta.json').read_text())
        assert fixed['base_git_sha']=='560a3870aea2153eeb013a0930055212f2f3638e'
        assert fixed['base_sha256']=='5e54fe4ffb1648163804fd93fda66a1dbd7e0208c581c16a97c954794f2462eb'
        for block in fixed['blocks']:
            assert source.count(block['after'])==1,'fixed manual receipt delta changed'
            source=source.replace(block['after'],block['before'],1)
        assert sha(source)==fixed['base_sha256'],'unreviewed main235 execution change'
    delta=json.loads((ROOT/'tests/fixtures/receipt_incident_shared_delta.json').read_text())[path]
    for block in delta['blocks']:
        assert source.count(block['after'])==1,'incident receipt-only delta changed'
        source=source.replace(block['after'],block['before'],1)
    assert sha(source)==delta['base_sha256'],'unreviewed shared execution change'
    return source


def ast_shape(node):
    # ast.dump's omission of empty fields differs between Python 3.12 and
    # 3.14. Preserve ALL semantic fields explicitly instead of relaxing the
    # comparison or accepting the failing candidate's observed digest.
    if isinstance(node, ast.AST):
        return [type(node).__name__, {name: ast_shape(value) for name, value in ast.iter_fields(node)}]
    if isinstance(node, list): return [ast_shape(value) for value in node]
    return node


def flow_without_receipt_delta(source):
    expected = [ast.dump(ast.parse(s).body[0], include_attributes=False) for s in RECEIPT_DELTA]
    counts = [0, 0]
    class RemoveReceiptOnly(ast.NodeTransformer):
        def visit_If(self, node):
            text = ast.dump(node, include_attributes=False)
            if text in expected:
                counts[expected.index(text)] += 1
                return None
            return self.generic_visit(node)
    tree = RemoveReceiptOnly().visit(ast.parse(source))
    assert counts == [1, 1], 'receipt shared delta changed; review the whole bank contract again'
    return sha(json.dumps(ast_shape(tree), sort_keys=True, separators=(',', ':')))


def workflow_without_receipt_delta(workflow):
    value = deepcopy(workflow)
    env = value['jobs']['production']['env']
    assert env.pop('RECEIPT_HOSTED_REVIEW_BINDING') == '${{ vars.RECEIPT_HOSTED_REVIEW_BINDING }}'
    assert env.pop('GOOGLE_RECEIPT_OWNER_TOKEN_JSON') == '${{ secrets.GOOGLE_RECEIPT_OWNER_TOKEN_JSON }}'
    return sha(json.dumps(value, sort_keys=True, separators=(',', ':')))


def without_drive_read_timing(source):
    # Exact whole-file reversal: no state, writer, retry or error rule may hide
    # behind the receipt-session-only observer on existing GETs.
    for after,before in [
        ('from .receipt_timing import timed\n',''),
        ("    @staticmethod\n    @timed('drive_read')\n    def _read_request(request):",'    @staticmethod\n    def _read_request(request):'),
        ("                timed('retry_wait')(time.sleep)(.5*2**attempt)",'                time.sleep(.5*2**attempt)'),
    ]:
        assert source.count(after)==1,'unreviewed state transport timing delta'
        source=source.replace(after,before,1)
    assert sha(source)==BASE_CODE['app/drive_run_state.py'],'state transport behavior changed'
    return source


def test_shared_receipt_delta_keeps_reviewed_bank_and_card_execution_contract():
    assert digest(BASE_CODE) == 'c7a12abbfc7314e135d08e6b66330bc5ce2239f4ff22242f93322eafc8082a74'
    assert digest(BASE_CODE) in REVIEWED_BANK_CODE_SHA256 and set(BASE_CODE) == set(CODE_PATHS)
    current = code_contract()
    assert digest(current) in REVIEWED_BANK_CODE_SHA256
    for path in set(BASE_CODE) - {'app/production_flow.py', 'app/production_run.py', '.github/workflows/kakeibo-production.yml','app/drive_run_state.py'}:
        assert current[path] == BASE_CODE[path], path
    without_drive_read_timing((ROOT/'app/drive_run_state.py').read_text(encoding='utf8'))
    source = without_incident_receipt_delta('app/production_flow.py',(ROOT/'app/production_flow.py').read_text(encoding='utf-8'))
    assert sha(without_incident_receipt_delta('app/production_run.py',(ROOT/'app/production_run.py').read_text(encoding='utf-8')))==BASE_CODE['app/production_run.py']
    assert flow_without_receipt_delta(source) == BASE_FLOW_AST
    workflow = reviewed_workflow()
    assert workflow_without_receipt_delta(workflow) == BASE_WORKFLOW


def test_bank_branch_or_shared_source_change_cannot_hide_in_receipt_delta():
    source = without_incident_receipt_delta('app/production_flow.py',(ROOT/'app/production_flow.py').read_text(encoding='utf-8'))
    changed = source.replace('source != "bank" or bank_apply', 'source != "bank" or True')
    assert changed != source and flow_without_receipt_delta(changed) != BASE_FLOW_AST
    changed = source.replace("source != 'receipts' or not apply", "source == 'bank' or not apply")
    with pytest.raises(AssertionError): flow_without_receipt_delta(changed)


@pytest.mark.parametrize('before,after', [
    ('return pdf_posting(env or {}) is None', 'return False'),
    ('bank_apply=args.bank_apply, env=env):', 'bank_apply=args.bank_apply):'),
])
def test_fixed_posting_order_delta_cannot_disable_ordinary_ordering(before, after):
    path = 'app/production_flow.py'
    source = (ROOT/path).read_text(encoding='utf-8')
    assert source.count(before) == 1
    with pytest.raises(AssertionError):
        without_incident_receipt_delta(path, source.replace(before, after))


@pytest.mark.parametrize('old,new',[
    ("if source in {'receipts','receipt_confirmation'}:\n            from .receipt_work_window", "if source in {'bank','receipts','receipt_confirmation'}:\n            from .receipt_work_window"),
    ('        timeout = 900\n','        timeout = 1800\n'),
    ("for diagnostic in timing_records(partial):print(timing_line(diagnostic),file=sys.stderr,flush=True)",
     "print(partial,file=sys.stderr,flush=True)"),
])
def test_completion_delta_cannot_change_other_source_timeout_or_expose_raw_output(old,new):
    source=(ROOT/'app/production_flow.py').read_text(encoding='utf8')
    changed=source.replace(old,new,1)
    assert changed!=source
    with pytest.raises(AssertionError):without_all_inbox_delta('app/production_flow.py',changed)


@pytest.mark.parametrize('old,new',[
    ('or selected_capacity_configuration(env) is not None','or True'),
    ('posting_plan is None and pdf_plan is None','posting_plan is None or pdf_plan is None'),
    ("if source=='receipts' and (apply or column_preview", "if source in {'receipts','bank'} and (apply or column_preview"),
    ("prepared.pop(name,None)","prepared.get(name)"),
])
def test_capacity_parent_delta_cannot_expand_scope_or_financial_or_credential_authority(old,new):
    source=(ROOT/'app/production_flow.py').read_text(encoding='utf8')
    changed=source.replace(old,new,1);assert changed!=source
    with pytest.raises(AssertionError):without_all_inbox_delta('app/production_flow.py',changed)


@pytest.mark.parametrize('old,new',[
    ('for attempt in range(3):','for attempt in range(4):'),
    ('request.execute(num_retries=0)','request.execute(num_retries=1)'),
    ('self.service.files().update(','self.service.files().create('),
    ('state_drive_write_unknown','state_drive_read_failed'),
])
def test_drive_writer_and_finite_retry_mutation_cannot_hide_in_timing(old,new):
    source=(ROOT/'app/drive_run_state.py').read_text(encoding='utf8')
    changed=source.replace(old,new)
    assert changed!=source
    with pytest.raises(AssertionError):without_drive_read_timing(changed)


def test_bank_schedule_or_new_credentials_cannot_hide_in_receipt_workflow_delta():
    value = reviewed_workflow()
    value['jobs']['production']['env']['OTHER_FINANCIAL_PERMISSION'] = 'true'
    assert workflow_without_receipt_delta(value) != BASE_WORKFLOW


@pytest.mark.parametrize('path,old,new',[
    ('app/production_flow.py','source != "bank" or bank_apply','source != "bank" or True'),
    ('app/production_flow.py',"if source=='receipts':","if source in {'receipts','bank'}:"),
    ('app/production_flow.py','scan=prepare_scan(prepared)','scan=prepare_scan(env)'),
    ('app/production_flow.py','not (apply or column_preview or source_preview or normal_preview)','not apply'),
    ('app/production_flow.py',"source=='receipts' and not apply and source_configuration(env)","source in {'receipts','bank'} and not apply and source_configuration(env)"),
    ('app/production_flow.py',"source=='receipts' and not apply and column_configuration(env)","source in {'receipts','bank'} and not apply and column_configuration(env)"),
    ('app/production_flow.py',"source=='receipts' and not apply and normal_configuration(env)","source in {'receipts','bank'} and not apply and normal_configuration(env)"),
    ('app/production_flow.py','scan=prepare_normal_scan(prepared)','scan=prepare_normal_scan(env)'),
    ('app/production_flow.py',"if source=='receipt_confirmation':","if source in {'receipt_confirmation','bank'}:"),
    ('app/production_flow.py','inbox=inbox_configuration(env)','inbox=inbox_configuration(child_env)'),
    ('app/production_run.py',"if source=='receipts' and error.receipt_diagnostics:","if error.receipt_diagnostics:"),
    ('app/production_run.py','return str(error) if','return str(error) or'),
])
def test_shared_mutation_cannot_hide_inside_or_outside_fixed_receipt_blocks(path,old,new):
    source=(ROOT/path).read_text(encoding='utf-8');changed=source.replace(old,new)
    assert changed!=source
    with pytest.raises(AssertionError):without_incident_receipt_delta(path,changed)


@pytest.mark.parametrize('path,old,new',[
    ('app/production_flow.py',"source_operation['mode'] == 'restore'","source_operation['mode'] in {'restore','install'}"),
    ('app/production_flow.py','posting_plan is None and pdf_plan is None','posting_plan is None or pdf_plan is None'),
    ('app/production_flow.py',"args.scope != 'drive_receipts'","args.scope != 'drive_bank'"),
    ('app/production_flow.py','prepare_existing_review(prepared,apply=apply)','prepare_existing_review(env,apply=apply)'),
    ('.github/workflows/kakeibo-production.yml','inputs.review_existing_only != true','inputs.review_existing_only == true'),
    ('.github/workflows/kakeibo-production.yml','REVIEW_EXISTING_ONLY: ${{ inputs.review_existing_only || false }}','REVIEW_EXISTING_ONLY: true'),
    ('.github/workflows/kakeibo-production.yml',"'31 22 * * *'","'31 21 * * *'"),
    ('.github/workflows/kakeibo-production.yml','secrets.RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS','vars.RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS'),
])
def test_existing_review_delta_rejects_scope_owner_and_schedule_mutations(path,old,new):
    source=(ROOT/path).read_text(encoding='utf-8');changed=source.replace(old,new)
    assert changed!=source
    with pytest.raises(AssertionError):without_existing_review_delta(path,changed)


@pytest.mark.parametrize('old,new',[
    ('PDF_HOLD_COUNTS | frozenset({','PDF_HOLD_COUNTS or frozenset({'),
    ('COUNT_KEYS = PDF_HOLD_COUNTS','COUNT_KEYS = {"PRIVATE"} | PDF_HOLD_COUNTS'),
])
def test_pdf_diagnostic_delta_cannot_hide_shared_count_changes(old,new):
    path='app/production_run.py';source=(ROOT/path).read_text(encoding='utf-8')
    changed=source.replace(old,new);assert changed!=source
    with pytest.raises(AssertionError):without_incident_receipt_delta(path,changed)


@pytest.mark.parametrize('path,old,new',[
    ('app/production_flow.py',"source in {'receipts','receipt_confirmation'}","source in {'receipts','receipt_confirmation','bank'}"),
    ('app/production_flow.py','timeout = 900','timeout = 1800'),
    ('app/production_flow.py',"env.get('RECEIPT_INTAKE_LIMIT') == 'all'","True"),
    ('app/production_flow.py',"result.get(name,0) if name=='receipt_budget_deferred' else 0","1"),
    ('app/production_run.py','"inbox_evaluated", "intake_candidates"','"written", "intake_candidates"'),
    ('.github/workflows/kakeibo-production.yml',"'47 21 * * *'","'47 22 * * *'"),
    ('.github/workflows/kakeibo-production.yml','cancel-in-progress: false','cancel-in-progress: true'),
    ('.github/workflows/kakeibo-production.yml',"inputs.receipt_limit || '1'","inputs.receipt_limit || 'all'"),
])
def test_all_inbox_delta_cannot_hide_bank_scope_deadline_counts_or_lock_changes(path,old,new):
    source=(ROOT/path).read_text(encoding='utf8');changed=source.replace(old,new)
    assert changed!=source
    with pytest.raises(AssertionError):without_all_inbox_delta(path,changed)
