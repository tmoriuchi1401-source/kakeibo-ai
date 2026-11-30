"""Offline preparation of legacy receipt cases for the existing review UI.

This is a migration preflight, not another intake/writer. It preserves every
selected legacy row and never calls Google, AI, an authority or a materializer.
Missing source or analysis evidence produces an explicit hold, not a guessed
candidate or a new request. Prepared cases still need approved migration and
fresh backend checks before they can be installed in the existing Google store.
"""
from copy import deepcopy
import argparse
import json
from pathlib import Path

from .models import ReceiptResult
from .page_receipt_model import digest
from .receipt_reimport import _date, _money
from .receipt_review_cases import make_case, make_row, source_identity
from .receipt_review_snapshot import candidate_rows, _same_row
from .review_pipeline import is_reviewable_status
from .utils import canonical_hash

SCHEMA = 'receipt-review-migration-input-v1'
FIELDS = {'schema', 'review_rows', 'import_rows', 'candidate_rows', 'analyses',
          'current_sources', 'categories', 'rules', 'history', 'ownership',
          'total_confirmations', 'expected_review_ids'}


def prepare_manual(case, before, categories, *, ownership):
    """Owner-approved blank manual draft; never reconstruct a missing analysis.

    The exact old evidence and current native rows remain separate from the new
    input snapshot. No UI/Drive/state mutation or financial permission is issued.
    """
    from . import receipt_review_purposes as p
    from .receipt_legacy_posting import check_manual_evidence
    allowed={'saved_item_candidates_missing','saved_analysis_and_source_binding_missing',
             'current_original_identity_unverified'}
    if (case.get('state')!='hold' or not set(case.get('reasons',[])) <= allowed
            or not {'saved_item_candidates_missing','saved_analysis_and_source_binding_missing'} <= set(case['reasons'])
            or case.get('evidence_digest')!=digest(case.get('evidence'))):
        raise ValueError('manual_legacy_evidence_not_eligible')
    evidence=deepcopy(case['evidence'])
    proof=dict(evidence=evidence,evidence_digest=digest(evidence),before=deepcopy(before))
    source=check_manual_evidence(proof)
    if type(ownership) is not list or any(not isinstance(r,dict) or
            r.get('source',r).get('source_id')==source['source_id'] or
            r.get('source',r).get('sha256')==source['sha256'] for r in ownership):
        raise ValueError('manual_legacy_owner_conflict_or_unknown')
    if not categories or any(len(c)!=2 or any(type(v) is not str or not v for v in c) for c in categories):
        raise ValueError('manual_legacy_categories_required')
    imported=evidence['import_rows'][0]
    return p.make_case('legacy_manual',imported[0],proof,source=source,
        categories=['｜'.join(c) for c in categories],
        display=dict(existing_id=imported[0],before='保存候補未回収・旧解析値（原本で要確認） / '+str(evidence['review_row'][11]),pages=''),
        draft=dict(date=_date(imported[4]) or '',merchant=imported[5],amount=imported[6],payment=imported[7],
                   kind='医療' if source['classification']=='medical' else '',note=evidence['review_row'][15]))


def draft_row(entry, evidence):
    """Rebuild only the unregistered draft, preserving bound owner evidence."""
    row = make_row(entry)
    row[7] = evidence['review_row'][15]
    confirmation = evidence['total_confirmation']
    if (type(confirmation) is dict and confirmation.get('source') == entry['source']
            and confirmation.get('amount') == entry['import_row'][6]
            and type(confirmation.get('provenance')) is str and confirmation['provenance']):
        row[-1] = True
    return row


def prepare(snapshot):
    """Return complete, non-mutating case plans; do not silently skip holds.

    Analysis source identity and independently observed current identity are
    deliberately separate. An analysis hash is never a source bytes hash.
    Historical decisions are provenance, not a registered input snapshot or
    permission to write. The returned UUID exists only in a prepared UI draft.
    """
    if (type(snapshot) is not dict or set(snapshot) != FIELDS or snapshot['schema'] != SCHEMA
            or any(type(snapshot[k]) is not list for k in (
                'review_rows', 'import_rows', 'candidate_rows', 'categories', 'rules', 'ownership',
                'expected_review_ids'))
            or any(type(snapshot[k]) is not dict for k in (
                'analyses', 'current_sources', 'history', 'total_confirmations'))):
        raise ValueError('migration_snapshot_invalid')
    source = deepcopy(snapshot)
    selected = [r for r in source['review_rows'] if r and (
        str(r[0]).startswith('receipt:') or len(r) > 3 and r[3] == 'receipt')]
    ids = [r[0] for r in selected]
    if any(type(i) is not str or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('migration_duplicate_or_missing_review_identity')
    expected_ids = source['expected_review_ids']
    if (any(type(i) is not str or not i for i in expected_ids)
            or len(set(expected_ids)) != len(expected_ids) or set(ids) != set(expected_ids)):
        raise ValueError('migration_batch_not_exact')
    cases = []
    for review in selected:
        iid = review[0]
        imports = [r for r in source['import_rows'] if r and r[0] == iid]
        candidates = [r for r in source['candidate_rows'] if len(r) > 1 and r[1] == iid]
        evidence = dict(review_row=review, import_rows=imports, candidate_rows=candidates,
                        history=source['history'].get(iid, []),
                        total_confirmation=source['total_confirmations'].get(iid))
        issues, entry, row = [], None, None
        if len(imports) != 1 or len(imports[0]) != 12 or len(review) < 17:
            issues.append('legacy_import_or_review_missing_or_ambiguous')
        else:
            imported = imports[0]
            sid = imported[3]
            analysis = source['analyses'].get(sid)
            current = source['current_sources'].get(sid)
            evidence.update(analysis=analysis, current_source=current)
            if (imported[2] != 'receipt' or iid != 'receipt:' + str(sid)
                    or review[3] != 'receipt' or _money(review[5]) != _money(imported[6])
                    or _date(review[2]) != _date(imported[4]) or review[4] != imported[5]
                    or not is_reviewable_status(str(imported[8]))
                    or not is_reviewable_status(str(review[8]))):
                issues.append('legacy_receipt_binding_changed')
            if not candidates:
                issues.append('saved_item_candidates_missing')
            if type(analysis) is not dict or set(analysis) != {'source', 'parsed'}:
                issues.append('saved_analysis_and_source_binding_missing')
            try:
                source_identity(current)
                if current['source_id'] != sid:
                    raise ValueError()
            except (ValueError, TypeError, KeyError, AttributeError):
                issues.append('current_original_identity_unverified')
            if type(analysis) is dict and set(analysis) == {'source', 'parsed'}:
                try:
                    bound = source_identity(analysis['source'])
                    parsed = ReceiptResult.model_validate(analysis['parsed'])
                    if bound['source_id'] != sid or bound != current:
                        issues.append('analysis_original_identity_or_version_changed')
                    # Hash the saved representation, before model defaults or
                    # numeric coercion. A historical 1 vs 1.0 must not rewrite
                    # the analysis digest or be mistaken for another source.
                    if (canonical_hash(analysis['parsed']) != imported[10]
                            or parsed.transaction_kind != 'purchase'
                            or parsed.total != _money(imported[6])
                            or parsed.date != _date(imported[4])
                            or parsed.merchant != imported[5]
                            or parsed.payment_method != imported[7]):
                        issues.append('saved_analysis_import_mismatch')
                    expected = candidate_rows(iid, imported[10], parsed)
                    if len(candidates) != len(expected) or any(
                            not _same_row(old, new) for old, new in zip(candidates, expected)):
                        issues.append('saved_item_candidate_mismatch')
                    for owner in source['ownership']:
                        prior = owner.get('source', {})
                        if prior.get('source_id') == sid or prior.get('sha256') == bound['sha256']:
                            issues.append('existing_source_owner_requires_reconciliation')
                            break
                except (ValueError, TypeError, KeyError, AttributeError):
                    issues.append('saved_analysis_evidence_invalid')
            if not issues:
                try:
                    entry = make_case(current, imported, candidates, source['categories'], source['rules'])
                    # New row is an unregistered draft. Preserve the old note;
                    # keep the full old judgment/input/result in evidence.
                    row = draft_row(entry, evidence)
                except (ValueError, TypeError, KeyError, AttributeError):
                    issues.append('existing_review_contract_rejected')
                    entry, row = None, None
        cases.append(dict(legacy_id=iid, state='hold' if issues else 'prepared',
                          reasons=list(dict.fromkeys(issues)), evidence=deepcopy(evidence),
                          evidence_digest=digest(evidence), entry=entry, row=row))
    return dict(schema='receipt-review-migration-plan-v1', snapshot_digest=digest(source),
                cases=cases, selected=len(selected), preserved=len(cases),
                prepared=sum(c['state'] == 'prepared' for c in cases),
                held=sum(c['state'] == 'hold' for c in cases),
                migration_apply_allowed=False, financial_write_count=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error('input and output must differ')
    result = prepare(json.loads(args.input.read_text(encoding='utf-8-sig')))
    # Never overwrite evidence or a previous plan. Full private values belong
    # only in the explicitly named local output; stdout is count-only.
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, allow_nan=False, indent=2)
    print(json.dumps({key: result[key] for key in (
        'selected', 'preserved', 'prepared', 'held', 'migration_apply_allowed', 'financial_write_count')}))


if __name__ == '__main__':
    main()
