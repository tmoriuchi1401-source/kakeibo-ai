"""Read an unsigned manual preparation without adopting its authority.

The saved snapshot is input history. A new authenticated registration must
still supply its own bound confirmation through the existing native writer.
No source reader, state save, proof issuer or financial client is opened here.
"""
from copy import deepcopy

from .drive_run_state import StateError
from .page_receipt_model import PageUnit,digest
from . import receipt_item_review as native


def require(value):
    if not value:
        raise StateError('review_purpose_native_existing_confirmation')


def fields(unit_id, unit, page, categories):
    from .pdf_intake_registry import TERMINAL
    from .general_receipt_completion import unit_identity
    from .pdf_intake_runner import plan

    try:
        p = PageUnit.model_validate(page)
        candidate = unit['candidate']
        prepared = candidate['posting']
        record = native.validate(candidate['record'])
        require(p.automatic_classification == 'normal' and p.observation_complete
            and not p.clearly_sensitive and p.human_page_kind not in {'medical', 'payroll', 'unknown'}
            and unit['status'] not in TERMINAL and unit['intent'] is None and unit['readback'] is None
            and unit['posting_authority'] is None and candidate.get('confirmation_journal') is None)
        require(type(prepared) is dict and set(prepared) == {'snapshot', 'parsed', 'plan_digest', 'unit_binding'})
        require(record['legacy']['identity'] == unit_identity(p, candidate['manifest'], unit_id))
        require(prepared['unit_binding'] == dict(receipt_unit_id=unit_id,
            segmentation_digest=candidate['manifest']['segmentation_digest'],
            item_identities=[i['item_id'] for i in record['items']]))
        current = native.check_snapshot(prepared['snapshot'], native.card(record, categories=categories))
        require(current['action'] == '記帳する')
        # Unconfirmed validation retains every hard issue. Its parsed values
        # can corroborate a saved input plan without clearing any such issue.
        validation = native.evaluate(record, current, categories)
        require(validation['parsed'] is not None and validation['parsed'] == prepared['parsed'])
        expected = plan(validation['parsed'], unit_id, page, categories, candidate['prepared_at'])
        require(prepared['plan_digest'] == expected['digest'])
        return deepcopy(current)
    except (KeyError, TypeError, ValueError, AttributeError, StateError):
        raise StateError('review_purpose_native_existing_confirmation') from None


def source_ref(native_ref,observed):
    """Translate only the presentation to its unchanged installed source pin.

    The whole predecessor Unit/page remains identical. Current native readers
    recompute both observations before publishing or validating this view;
    registered executions separately pin every claimed native postimage.
    This translation grants no source, AI, registration or financial authority.
    """
    require(type(observed)is dict)
    view=observed.get('items_view')
    require(view is None or type(view)is dict)
    if (view or{}).get('schema')!='native-pdf-unit-items-view-v3':
        return deepcopy(native_ref)
    try:
        before=observed['source_predecessor'];view=observed['items_view']
        core={'page_key','page','unit_id','unit_digest','items_view','items_hold'}
        require(set(before)==core and set(observed)in (core|{'source_predecessor'},core|{'source_predecessor','items_capacity'}))
        require(native_ref==dict(namespace='pdf_registry',key=observed['unit_id'],snapshot_digest=digest(observed))
            and before['items_view']is None and before['items_hold']=='native_pdf_existing_confirmation_hold'
            and all(before[k]==observed[k]for k in ('page_key','page','unit_id','unit_digest'))
            and observed['items_hold']=='' and observed.get('items_capacity',40)==view['capacity']
            and view['capacity']in {40,100} and view['unit_id']==observed['unit_id']and view['unit_digest']==observed['unit_digest'])
        return dict(native_ref,snapshot_digest=digest(before))
    except (KeyError,TypeError,ValueError,AttributeError):
        raise StateError('review_purpose_native_existing_confirmation')from None
