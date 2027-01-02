"""Verify ordered bank-only completions for the stopped receipt parent operator."""
import base64
from datetime import datetime
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from .drive_run_state import StateError
from .production_ledger import _encode, validate_ledger
from .production_run import COUNT_KEYS


WORKFLOW = '.github/workflows/kakeibo-production.yml'
ZERO_COUNTS = {'written', 'write_requests', 'failure', 'income_created',
               'deposit_imports_created', 'deposit_reviews_saved'}


def require(value):
    if not value:
        raise StateError('receipt_parent_bank_chain_unverified')


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise StateError('receipt_parent_bank_chain_unverified') from None
    require(parsed.utcoffset() is not None)
    return parsed


def anchor(chain):
    require(type(chain) is dict and set(chain) == {'anchor_exact_b64', 'anchor_at', 'edges'})
    encoded = chain['anchor_exact_b64']
    require(type(encoded) is str and 0 < len(encoded) <= 88000)
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise StateError('receipt_parent_bank_chain_unverified') from None
    timestamp(chain['anchor_at'])
    require(type(chain['edges']) is list and bool(chain['edges']))
    return raw


def verify_chain(chain, raw, binding):
    previous = anchor(chain)
    observed = timestamp(chain['anchor_at'])
    runs = set()
    jobs = set()
    for edge in chain['edges']:
        require(type(edge) is dict and set(edge) == {
            'run', 'job', 'head', 'started_at', 'completed_at', 'observed_at',
            'before_sha256', 'after_sha256', 'log_sha256', 'bank',
        })
        for key in ('before_sha256', 'after_sha256', 'log_sha256', 'head'):
            require(type(edge[key]) is str and re.fullmatch('[a-f0-9]{%d}' % (40 if key == 'head' else 64), edge[key]))
        require(type(edge['run']) is int and edge['run'] > 0 and edge['run'] not in runs)
        require(type(edge['job']) is int and edge['job'] > 0 and edge['job'] not in jobs)
        runs.add(edge['run'])
        jobs.add(edge['job'])
        require(sha256(previous).hexdigest() == edge['before_sha256'])
        state = validate_ledger(previous, binding)
        old = state['sources']['bank']
        bank = edge['bank']
        require(type(bank) is dict and set(bank) == set(old))
        require(old['phase'] == bank['phase'] == 'ready' and old['attempt'] == bank['attempt'] == ''
                and old['error'] == bank['error'] == '')
        next_observation = timestamp(edge['observed_at'])
        stamp = timestamp(bank['last_success'])
        require(timestamp(old['last_success']) <= observed < timestamp(edge['started_at'])
                <= stamp <= timestamp(edge['completed_at']) <= next_observation)
        require(type(bank['counts']) is dict and all(type(bank['counts'].get(k)) is int
                and bank['counts'][k] == 0 for k in ZERO_COUNTS))
        # Reproduce the two writes of this individual completed bank run.
        # Every other source and the ledger binding come from the earlier bytes.
        state['sources']['bank'] = bank
        state['generation'] += 2
        previous = _encode(state)
        validate_ledger(previous, binding)
        require(sha256(previous).hexdigest() == edge['after_sha256'])
        observed = next_observation
    require(previous == raw)


def _report(line):
    if len(line) > 16000 or '"last_success"' not in line:
        return None
    first = line.find('{')
    if first >= 0:
        try:
            value = json.loads(line[first:])
        except ValueError:
            value = None
        if type(value) is dict:
            sources = value.get('sources')
            if (value.get('scope'), value.get('mode'), value.get('bank_mode'),
                value.get('success')) == ('drive_bank', 'apply', 'apply', True):
                if type(sources) is dict and set(sources) == {'bank'}:
                    bank = sources['bank']
                    if type(bank) is dict and bank.get('confirmation_pending') is False and bank.get('error','') == '':
                        return bank
            return None
    # Actions masks some JSON opening braces and one count name. Accept only
    # the observed bank-only terminal shape, with explicit completion markers.
    markers = ('"bank_mode": "apply"', '"mode": "apply"', '"scope": "drive_bank"',
               '"confirmation_pending": false', '"success": true')
    if any(line.count(item) != 1 for item in markers) or line.count('"last_success":') != 1:
        return None
    counts = re.search(
        r'"sources": \*\*\*"bank": \*\*\*"confirmation_pending": false, "counts": \*\*\*'
        r'((?:"[a-z_0-9*]+": \d+,? ?){1,90})\*\*\*, "duration_seconds": (\d+(?:\.\d+)?),',line)
    end = re.search(r'"last_success": "([0-9T:+.\-]{20,35})", "status": "success"\*\*\*, "success": true',line)
    if (counts is None or end is None or counts.end() >= end.start()
            or not line[counts.end():end.start()].startswith(' "error": "", "file_statuses": ')):
        return None
    pairs=json.loads('{'+counts[1]+'}',object_pairs_hook=list)
    require(len(dict(pairs)) == len(pairs))
    return dict(counts=dict(pairs), duration_seconds=float(counts[2]),
                last_success=end[1], status='success')


def verify_log(log, old, bank):
    matches = 0
    for line in log.decode('utf8').splitlines():
        report = _report(line)
        if not (type(report) is dict and report.get('status') == 'success'
                and report.get('last_success') == bank['last_success']):
            continue
        duration = report.get('duration_seconds')
        require(type(duration) in (int,float) and 0 < bank['duration_seconds'] <= duration)
        counts = report.get('counts')
        require(type(counts) is dict)
        known = {k:v for k,v in counts.items() if k in COUNT_KEYS}
        for key, value in counts.items():
            if '***' in key:
                pattern = '[a-z_0-9]+'.join(re.escape(part) for part in key.split('***'))
                possible = [k for k in bank['counts'] if k not in known and re.fullmatch(pattern,k)]
                require(len(possible) == 1)
                known[possible[0]] = value
        require(all(type(known.get(k)) is int and known[k] == 0 for k in ZERO_COUNTS))
        known['preview_cursor_epoch'] = max(old['counts'].get('preview_cursor_epoch',0),
                                           known.get('preview_cursor_epoch',0))
        require(known == bank['counts'])
        matches += 1
    require(matches == 1)


def read_log(github, job):
    from .aupay_card_window_preview import REPO
    import requests

    try:
        with requests.Session() as reader:
            reader.trust_env = False
            response = reader.get(f'https://api.github.com/repos/{REPO}/actions/jobs/{job}/logs',
                                  headers={'Authorization':'Bearer '+github.token},
                                  timeout=30, allow_redirects=False)
            require(response.status_code == 302)
            target = urlsplit(response.headers.get('Location',''))
            require(target.scheme == 'https' and target.netloc == target.hostname
                    and re.fullmatch(r'productionresultssa[0-9]+\.blob\.core\.windows\.net',target.netloc))
            with reader.get(target.geturl(), timeout=30, allow_redirects=False, stream=True) as result:
                require(result.status_code == 200)
                data = bytearray()
                for chunk in result.iter_content(65536):
                    data.extend(chunk)
                    require(len(data) <= 2_000_000)
                return bytes(data)
    except (requests.RequestException, ValueError):
        raise StateError('receipt_parent_bank_chain_unverified') from None


def verify_runs(chain, binding, github, *, log_reader=read_log):
    old = validate_ledger(anchor(chain), binding)['sources']['bank']
    for edge in chain['edges']:
        run = github.get(f'actions/runs/{edge["run"]}')
        require((run.get('id'), run.get('head_sha'), run.get('head_branch'), run.get('event'),
                 run.get('path'), run.get('run_attempt'), run.get('status'), run.get('conclusion')) == (
                    edge['run'],edge['head'],'main','schedule',WORKFLOW,1,'completed','success'))
        response = github.get(f'actions/runs/{edge["run"]}/jobs?per_page=100')
        require(response.get('total_count') == len(response.get('jobs',[])) == 1)
        job = response['jobs'][0]
        require((job.get('id'),job.get('name'),job.get('run_id'),job.get('head_sha'),job.get('status'),
                 job.get('conclusion'),job.get('started_at'),job.get('completed_at')) == (
                    edge['job'],'production',edge['run'],edge['head'],'completed','success',
                    edge['started_at'],edge['completed_at']))
        require(timestamp(run['run_started_at']) <= timestamp(edge['started_at'])
                <= timestamp(edge['completed_at']) <= timestamp(run['updated_at']))
        log = log_reader(github,edge['job'])
        require(sha256(log).hexdigest() == edge['log_sha256'])
        verify_log(log,old,edge['bank'])
        old = edge['bank']
