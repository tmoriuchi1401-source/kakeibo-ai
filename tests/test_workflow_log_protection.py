"""Nested credentials are masked without changing any workflow capability."""
from pathlib import Path
import hashlib,json,os,subprocess,sys

import yaml

ROOT=Path(__file__).resolve().parents[1]
CORE=(ROOT/'.github/scripts/mask_sensitive_env.py').read_text(encoding='utf8')
COMMAND="python3 - <<'KAKEIBO_MASK_PY'\n"+CORE+"KAKEIBO_MASK_PY\n"
NAME='Mask structured credentials before workflow output'


def without_synthetic_runtime_delta(source):
    # CI-only changes, reversed byte-for-byte to deployed main324. No test
    # selection, permissions, credentials, masks or production workflow changes.
    command='python .github/scripts/run_synthetic_tests.py'
    assert source.count(command)==1
    source=source.replace(command,'python -m pytest -q -x --durations=25 --tb=short -k "$TEST_SELECTION"',1)
    assert hashlib.sha256(source.encode()).hexdigest()=='4142c44bd3dfb9b22e3cb84f50b0901b82f627bac39400bc4765a8b46f6aaacd'
    for after,before in [
        ('    timeout-minutes: 60\n','    timeout-minutes: 45\n'),
        ('python -m pytest -q -x --durations=25 --tb=short -k "$TEST_SELECTION"',
         'python -m pytest -q --tb=short -k "$TEST_SELECTION"'),
    ]:
        assert source.count(after)==1;source=source.replace(after,before,1)
    assert hashlib.sha256(source.encode()).hexdigest()=='ecd5185f5f694bec4de7c999d3b39777a64ba66929405a9179c7f11323cba13d'
    return source


def normalized(value):
    if type(value)is dict:
        return {k:(v.rstrip('\n')if k=='run'and type(v)is str else normalized(v))for k,v in value.items()}
    if type(value)is list:return [normalized(v)for v in value]
    return value


def test_all_workflows_keep_exact_execution_after_mask_only_delta():
    baseline=json.loads((ROOT/'tests/fixtures/workflow_log_safety_baseline.json').read_text())
    assert baseline['base_git_sha']=='6c216d141e531fba25fceaf6d52d0d9784be64b1'
    files={p.name:p for p in (ROOT/'.github/workflows').glob('*.yml')}
    assert set(files)==set(baseline['files'])
    jobs=scoped=first_masks=0
    for name,path in files.items():
        source=path.read_text(encoding='utf8')
        if name=='synthetic-tests.yml':source=without_synthetic_runtime_delta(source)
        if name=='gemini-availability.yml':
            probe=json.loads((ROOT/'tests/fixtures/format_probe_workflow_delta.json').read_text())
            assert source==probe['after']
            source=probe['before']
        current=yaml.load(source,Loader=yaml.BaseLoader)
        for job in current['jobs'].values():
            steps=job.get('steps')
            if not steps:continue
            jobs+=1
            if any('secrets.'in str(v)for v in job.get('env',{}).values()):
                assert steps.pop(0)==dict(name=NAME,shell='bash',run=COMMAND)
                first_masks+=1
            else:assert steps[0].get('name')!=NAME
            canary=[s for s in steps if s.get('name')=='Verify derived field redaction with synthetic values']
            if canary:
                assert name=='synthetic-tests.yml'and len(canary)==1
                assert canary[0]==json.loads((ROOT/'tests/fixtures/log_mask_canary_step.json').read_text())
                steps.remove(canary[0])
            for step in steps:
                run=step.get('run')
                if run is not None and any('secrets.'in str(v)for v in step.get('env',{}).values()):
                    assert run.startswith(COMMAND);step['run']=run[len(COMMAND):];scoped+=1
                for key,value in step.get('env',{}).items():
                    if 'fromJSON(secrets.'in str(value):raise AssertionError('unmasked derived credential in step preamble')
                    if key=='RECEIPT_HOSTED_REVIEW_BINDING':
                        assert value=="${{ inputs.receipt_e2e_phase != 'auth' && secrets.RECEIPT_HOSTED_E2E_REVIEW_BINDING || '' }}"
                        step['env'][key]=value.replace('secrets.RECEIPT_HOSTED_E2E_REVIEW_BINDING','vars.RECEIPT_HOSTED_E2E_REVIEW_BINDING')
            if 'RECEIPT_HOSTED_REVIEW_BINDING'in job.get('env',{}):
                assert job['env']['RECEIPT_HOSTED_REVIEW_BINDING']=='${{ secrets.RECEIPT_HOSTED_REVIEW_BINDING }}'
                job['env']['RECEIPT_HOSTED_REVIEW_BINDING']='${{ vars.RECEIPT_HOSTED_REVIEW_BINDING }}'
        actual=hashlib.sha256(json.dumps(normalized(current),sort_keys=True,separators=(',',':')).encode()).hexdigest()
        assert actual==baseline['files'][name],name
    assert jobs==37 and scoped==23 and first_masks==11


def test_nested_secret_masking_escapes_commands_and_preserves_safe_model_labels():
    # The subprocess receives fabricated values only, never the developer's env.
    malicious='part%value\r\n::error::forged-command'
    value=dict(owner_email='owner@example.invalid',nested=[dict(client_secret='synthetic-secret-value',private_key=malicious)],model='gemini-3.5-flash-lite',source='receipts',state='complete',workflow_ref='public-workflow-label',run_id='50202582876')
    env={k:v for k,v in os.environ.items()if k in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP')}
    env.update(RECEIPT_HOSTED_REVIEW_BINDING=json.dumps(value),OTHER_QUERY='from:contact@example.invalid',RECEIPT_INTAKE_EXCLUDED_SOURCE_IDS='["synthetic-source-identifier"]')
    result=subprocess.run([sys.executable,'-B',str(ROOT/'.github/scripts/mask_sensitive_env.py')],env=env,capture_output=True,text=True,check=True)
    lines=result.stdout.splitlines()
    assert lines and all(x.startswith('::add-mask::')for x in lines)
    assert '::add-mask::owner@example.invalid'in lines
    assert '::add-mask::contact@example.invalid'in lines
    assert '::add-mask::synthetic-secret-value'in lines
    assert '::add-mask::synthetic-source-identifier'in lines
    assert '::add-mask::part%25value%0D%0A::error::forged-command'in lines
    assert all('gemini-3.5-flash-lite'not in x for x in lines)
    assert all(label not in lines for label in ('::add-mask::receipts','::add-mask::complete','::add-mask::public-workflow-label','::add-mask::50202582876'))
    assert result.stderr==''


def test_malformed_json_still_masks_email_and_whole_credential():
    env={k:v for k,v in os.environ.items()if k in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP')}
    env['GOOGLE_TOKEN_JSON']='broken credential owner@example.invalid'
    result=subprocess.run([sys.executable,'-B',str(ROOT/'.github/scripts/mask_sensitive_env.py')],env=env,capture_output=True,text=True,check=True)
    assert '::add-mask::owner@example.invalid'in result.stdout.splitlines()
    assert '::add-mask::broken credential owner@example.invalid'in result.stdout.splitlines()
