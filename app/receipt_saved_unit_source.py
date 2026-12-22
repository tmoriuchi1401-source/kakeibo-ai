"""A completed Unit is not an unanswered analysis call on another page.

This boundary never authorizes AI or source finalization. Every unanswered
reservation is retained. Pending/uncertain financial intents remain blocking.
"""
from .drive_run_state import StateError

def eligible(registry,uid,*,allowed_intent=None):
    try:
        from .pdf_saved_analysis_revision import unanswered
        from .receipt_item_review import validate
        matched=[(key,r)for key,r in registry['pages'].items()if uid in r['units']]
        if len(matched)!=1:return False
        key,own=matched[0];page=own['page'];source=page['source'];unit=own['units'][uid]
        records=[(k,r)for k,r in registry['pages'].items()if r['page']['source']['source_file_id']==source['source_file_id']]
        if (len(records)!=source['page_count'] or {r['page']['page_number']for _,r in records}!=set(range(1,source['page_count']+1))
                or any(r['page']['source']!=source or r['page']['automatic_classification']!='normal'
                    or r['page']['observation_complete']is not True or r['page']['clearly_sensitive']is not False
                    or r['page'].get('human_page_kind')in {'medical','payroll','unknown'}
                    or r['status']=='privacy_observation_changed'for _,r in records)):
            return False
        if own['status']!='units_observed' or not own['analysis'] or not own['units'] or unanswered(own):return False
        unknown=[r for _,r in records if r['status']=='analysis_started']
        if any(r['analysis'] or r['units']for r in unknown):return False
        if not unknown and not any(unanswered(r)for _,r in records):return False
        for _,record in records:
            for current_uid,current in record['units'].items():
                intent=current.get('intent')
                if intent is not None and intent.get('status')!='complete':
                    if current_uid!=uid or allowed_intent is None or intent!=allowed_intent:return False
        candidate=unit['candidate'];manifest=candidate['manifest'];saved=own['analysis']
        if (candidate.get('ui_projected') or candidate.get('posting') or candidate.get('confirmation_journal')
                or unit['posting_authority']is not None):return False
        if (saved.get('manifest')!=manifest or type(saved.get('payload_hash'))is not str
                or len(saved['payload_hash'])!=64 or any(c not in '0123456789abcdef'for c in saved['payload_hash'])
                or manifest.get('source')!=source or manifest.get('page_number')!=page['page_number']
                or manifest.get('stable_page_identity')!=page['stable_page_identity'] or manifest.get('page_key')!=key
                or sum(v.get('receipt_unit_id')==uid for v in manifest.get('units',[]))!=1):return False
        record=validate(candidate['record']);identity=record['legacy']['identity']
        return bool(identity['receipt_unit_id']==uid and identity['source_file_id']==source['source_file_id']
            and identity['source_content_hash']==source['source_content_hash'] and identity['page_number']==page['page_number']
            and identity['stable_page_identity']==page['stable_page_identity']
            and identity['segmentation_digest']==manifest['segmentation_digest'])
    except (KeyError,TypeError,ValueError,AttributeError,StateError):return False

def authorize(store,page,uid,*,allowed_intent=None):
    """Fresh source stage check; financial/owner authority still comes later."""
    from .pdf_intake_runner import whole_source_ai
    from .pdf_saved_analysis_revision import unanswered
    registry=store.load();source=page['source']
    if not any(r['page']['source']==source and (r['status']=='analysis_started'or unanswered(r))for r in registry['pages'].values()):
        whole_source_ai(store,page)
        return
    from .drive_run_state import StateError
    if not eligible(registry,uid,allowed_intent=allowed_intent):raise StateError('pdf_intake_saved_unit_source_held')
    matched=[r for r in registry['pages'].values()if uid in r['units']]
    if len(matched)!=1 or matched[0]['page']!=page:raise StateError('pdf_intake_saved_unit_source_held')
