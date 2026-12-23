"""Fair preparation of the existing durable PDF queue; no execution authority.

Alternate completed-observation analysis and cold observation when both exist.
No source exclusion, new service, AI call, timer reset or reserve reduction.
"""
from .receipt_work_window import progress


def pending_analysis(plans,registry,now):
    from .receipt_inbox_confirmation import complete_pdf_privacy
    from .pdf_analysis_outcomes import due,circuit_open
    from .pdf_saved_analysis_revision import due as revision_due,unanswered
    if circuit_open(registry['pages'].values(),now):return False
    for source in plans:
        records=[r for r in registry['pages'].values()
                 if r['page']['source']['source_file_id']==source['source_id']]
        if (not complete_pdf_privacy(source,records)
                or any(r['status']=='analysis_started'or unanswered(r)for r in records)):
            continue
        if any(revision_due(r,now)or not r['analysis']and not r['units']
               and r['status']!='privacy_observation_changed'and due(r,now)for r in records):
            return True
    return False


def preparation_turn(root,plans,registry,now):
    """A scheduling hint only; ordinary fresh effect gates remain mandatory."""
    if not pending_analysis(plans,registry,now):return None
    return progress(root).get('preparation_turn','analysis')
