"""Versioned saved-page evidence; never replaces a native Unit or UI input.

The established page parser/normalizer produces the new item records. These
records are evidence only. Their use still needs the ordinary current owner,
source/privacy, untouched-input, duplicate, intent and accounting checks.
"""
from copy import deepcopy
import re
from .drive_run_state import StateError
from .page_receipt_model import PageUnit,Box,iou,digest
from .general_receipt_completion import unit_identity
from .receipt_item_review import validate as validate_items

SCHEMA='pdf-saved-analysis-result-v1'
POLICY='legacy-reread-wire-null-v1'
MAX_RESULT_BYTES=512*1024


def require(value):
    if not value:raise StateError('pdf_saved_analysis_result_changed')


def record_map(page,manifest,records):
    """Validate every normalized result against its complete page inventory."""
    require(type(records)is dict and 1<=len(records)<=20
        and set(records)=={u['receipt_unit_id']for u in manifest['units']})
    for uid,record in records.items():
        validate_items(record)
        require(record['legacy']['identity']==unit_identity(page,manifest,uid))
    return records


def correspondence(page,old_manifest,old_records,manifest,records):
    """A whole-page singleton, or unique existing spatial/header ownership.

    The singleton rule reuses the parser's two-reading whole-page coverage,
    allowing an obsolete amount/name/quantity to be corrected by new evidence.
    Multiple transactions must each have one unique old owner; count changes
    are a structure decision, never permission to invent/remint native Units.
    """
    record_map(page,old_manifest,old_records);record_map(page,manifest,records)
    require(len(old_records)==len(records))
    if len(records)==1:
        fresh=manifest['units'][0]
        require(fresh['bbox']==dict(left=0.0,top=0.0,right=1.0,bottom=1.0))
        return {next(iter(old_records)):next(iter(records))}
    from .receipt_item_corroboration import display_name
    header=lambda r:(r['legacy']['parsed']['date'],display_name(r['legacy']['parsed']['merchant'].strip()),r['legacy']['parsed']['total'])
    old_boxes={u['receipt_unit_id']:Box.model_validate(u['bbox'])for u in old_manifest['units']}
    boxes={u['receipt_unit_id']:Box.model_validate(u['bbox'])for u in manifest['units']}
    mapping={}
    for old_uid,old in old_records.items():
        candidates=[uid for uid,record in records.items()if header(record)==header(old)and iou(old_boxes[old_uid],boxes[uid])>=.8]
        require(len(candidates)==1);mapping[old_uid]=candidates[0]
    require(len(set(mapping.values()))==len(records))
    return mapping


def build(page_record,report,*,binding_digest,reading_pair_digest):
    """Called only after two returned readings and fresh local page checks.

    No boolean in this result grants a model call, human confirmation, source
    action or posting. The old record/manifest/IDs remain byte-for-byte intact.
    """
    before=deepcopy(page_record);page=PageUnit.model_validate(page_record['page'])
    require(page.automatic_classification=='normal'and page.observation_complete and not page.clearly_sensitive
        and page.human_page_kind not in {'medical','payroll','unknown'}
        and report['status']in {'would_import','would_need_review'}
        and report['source_content_hash']==page.source.source_content_hash
        and report['stable_page_identity']==page.stable_page_identity and report['page_number']==page.page_number
        and report['privacy']['basis']=='automatic_normal'and report['privacy']['exact_classification']=='normal'
        and report['privacy']['payload_sha256']==report['payload_sha256']
        and all(type(v)is str and re.fullmatch('[a-f0-9]{64}',v)for v in (binding_digest,reading_pair_digest,report['payload_sha256'])))
    old_manifest=page_record['analysis']['manifest'];old={uid:u['candidate']['record']for uid,u in page_record['units'].items()}
    records={r['legacy']['identity']['receipt_unit_id']:deepcopy(r)for r in report['item_records']}
    require(len(records)==len(report['item_records']))
    mapping=correspondence(page,old_manifest,old,report['manifest'],records)
    result=dict(schema=SCHEMA,policy=POLICY,page=deepcopy(page_record['page']),previous_manifest_digest=digest(old_manifest),
        previous_records={uid:r['digest']for uid,r in old.items()},manifest=deepcopy(report['manifest']),records=records,mapping=mapping,
        binding_digest=binding_digest,reading_pair_digest=reading_pair_digest,render_sha256=report['payload_sha256'],
        posting_authority=False,financial_write_count=0)
    result['digest']=digest(result);validate(result)
    require(page_record==before)
    return result


def validate(result):
    from .pdf_intake_authority import canonical
    try:
        require(type(result)is dict and set(result)=={'schema','policy','page','previous_manifest_digest','previous_records','manifest','records','mapping',
            'binding_digest','reading_pair_digest','render_sha256','posting_authority','financial_write_count','digest'}
            and result['schema']==SCHEMA and result['policy']==POLICY
            and result['posting_authority']is False and type(result['financial_write_count'])is int and result['financial_write_count']==0
            and result['digest']==digest({k:v for k,v in result.items()if k!='digest'})and len(canonical(result))<=MAX_RESULT_BYTES)
        page=PageUnit.model_validate(result['page'])
        require(page.automatic_classification=='normal'and page.observation_complete and not page.clearly_sensitive
            and page.human_page_kind not in {'medical','payroll','unknown'})
        record_map(page,result['manifest'],result['records'])
        require(type(result['previous_records'])is dict and 1<=len(result['previous_records'])<=20
            and type(result['mapping'])is dict and set(result['mapping'])==set(result['previous_records'])
            and set(result['mapping'].values())==set(result['records'])and len(result['mapping'])==len(result['records'])
            and all(type(uid)is str and re.fullmatch('page-receipt-v1:[a-f0-9]{64}',uid)for uid in result['previous_records'])
            and all(type(v)is str and re.fullmatch('[a-f0-9]{64}',v)for v in
                [result['previous_manifest_digest'],result['binding_digest'],result['reading_pair_digest'],result['render_sha256'],*result['previous_records'].values()]))
    except (KeyError,TypeError,ValueError,AttributeError):raise StateError('pdf_saved_analysis_result_changed')from None
    return result


def evaluate(result,page_record,uid,categories):
    """Current immutable predecessor must still match before evidence reuse."""
    validate(result)
    previous={key:unit['candidate']['record']for key,unit in page_record['units'].items()}
    require(page_record['page']==result['page']and digest(page_record['analysis']['manifest'])==result['previous_manifest_digest']
        and uid in result['mapping']and {key:r['digest']for key,r in previous.items()}==result['previous_records']
        and correspondence(PageUnit.model_validate(page_record['page']),page_record['analysis']['manifest'],previous,result['manifest'],result['records'])==result['mapping'])
    from .receipt_saved_item_evidence import evaluate as validate_saved
    validation=validate_saved(result['records'][result['mapping'][uid]],categories)
    return dict(validation,analysis_revision_digest=result['digest'],analysis_origin='saved_page_revalidation_v1')
