"""Run-local reuse of immutable proof documents under fresh execution reads.

Every guard epoch gets live histories, run identities, main and active runs.
Only a completed attempt-one job document bound to its freshly observed full
run payload, and file contents at an exact Git commit, may be reused. Nothing
here grants authority or caches native/parent/accounting/credentials/flags.
"""
from copy import deepcopy
import hashlib
import json
import re

_RUN = re.compile(r'actions/runs/([0-9]+)\Z')
_JOBS = re.compile(r'actions/runs/([0-9]+)/jobs\?per_page=100\Z')
_CONTENTS = re.compile(r'contents/[^?]+\?ref=[0-9a-f]{40}\Z')


class HistoryProofReads:
    def __init__(self, backing):
        self.backing = backing
        self._proofs = {}
        self.begin_history_epoch()

    def begin_history_epoch(self):
        self._runs = {}
        self._listed = {}

    def prime_history(self):
        # The unchanged guard reads the inventory AGAIN after its proof checks.
        # Priming lets those checks use a fresh listing instead of separate
        # duplicate run GETs; missing/new/rerun entries still fail in that final
        # inventory validation. No listing response is cached across requests.
        seen = set()
        total = None
        for page in range(1, 101):
            value = self.get('actions/workflows/aupay-card-incremental-apply.yml/runs?per_page=100&page=' + str(page))
            if type(value) is not dict or type(value.get('total_count')) is not int:
                raise RuntimeError('run_inventory_incomplete')
            if total is None:
                total = value['total_count']
            rows = value.get('workflow_runs')
            if (not 1 <= total <= 10000 or value['total_count'] != total or type(rows) is not list
                    or len(rows) != min(100, total-len(seen))):
                raise RuntimeError('run_inventory_incomplete')
            for row in rows:
                if type(row) is not dict or type(row.get('id')) is not int or row['id'] in seen:
                    raise RuntimeError('run_inventory_incomplete')
                seen.add(row['id'])
            if len(seen) == total:
                return
        raise RuntimeError('run_inventory_incomplete')

    @staticmethod
    def _completed(value):
        return (type(value) is dict and type(value.get('id')) is int
            and value.get('status') == 'completed' and type(value.get('run_attempt')) is int
            and value['run_attempt'] == 1 and value.get('conclusion') in {'success','failure','skipped'})

    def _remember_run(self, value):
        if type(value) is dict and type(value.get('id')) is int:
            self._runs.pop(value['id'], None)
        if self._completed(value):
            self._runs[value['id']] = deepcopy(value)

    @classmethod
    def _full_listing_run(cls, value):
        return (cls._completed(value) and all(k in value for k in
            ('head_sha','head_branch','event','path','created_at','actor','triggering_actor')))

    def _key(self, path):
        if _CONTENTS.fullmatch(path):
            return ('commit_file', path)
        match = _JOBS.fullmatch(path)
        if match:
            run = self._runs.get(int(match[1]))
            if self._completed(run):
                identity = hashlib.sha256(json.dumps(run,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()
                return ('completed_attempt_jobs', path, identity)
        return None

    def get(self, path):
        match = _RUN.fullmatch(path)
        if match and int(match[1]) in self._listed:
            # The current epoch's complete, fresh workflow listing is itself
            # an authenticated run observation. Never carry it into an epoch.
            value = deepcopy(self._listed[int(match[1])])
            self._remember_run(value)
            return value
        key = self._key(path)
        if key is not None and key in self._proofs:
            return deepcopy(self._proofs[key])
        value = self.backing.get(path)
        if match:
            self._remember_run(value)
        if (path.startswith('actions/workflows/aupay-card-incremental-apply.yml/runs?')
                and type(value) is dict and type(value.get('workflow_runs')) is list):
            if path.endswith('&page=1'):
                for run_id in self._listed:
                    self._runs.pop(run_id, None)
                self._listed.clear()
            for run in value['workflow_runs']:
                if self._full_listing_run(run):
                    self._listed[run['id']] = deepcopy(run)
                    self._remember_run(run)
        if key is not None and len(self._proofs) < 256:
            self._proofs[key] = deepcopy(value)
        return value
