"""Generated dropdown patches retain presentation and owner-authored metadata."""
from copy import deepcopy
import pytest
from app import receipt_generated_validation as rules
from app import receipt_capacity_derived_steps as steps,receipt_review_capacity_cutover as capacity
from app.receipt_review_capacity_restore import source_digest
from app.drive_run_state import StateError
from test_receipt_capacity_completion import initial_image
from test_receipt_capacity_derived_steps import make_proposal


def rule(values):
    return dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in values]),strict=True,showCustomUi=True)


@pytest.mark.parametrize('mode',['ARROW','CHIP','future-preserved-mode'])
def test_patch_preserves_each_unowned_attribute_without_inferring_its_semantics(mode):
    before=dict(rule(['old']),customUiMode=mode,inputMessage='Owner retained guidance',futurePresentation={'keep':True})
    frozen=deepcopy(before);wanted=rule(['new','second'])
    result=rules.patch(before,wanted)
    assert result==dict(before,**wanted)and before==frozen and rules.owned(result)==wanted
    assert rules.patch(before,rules.owned(before))==before


def test_generated_patch_cannot_change_an_unowned_attribute():
    with pytest.raises(ValueError):rules.patch(rule(['a']),dict(rule(['b']),customUiMode='CHIP'))


def test_only_the_known_new_dropdown_default_is_added_to_the_expected_postimage():
    wanted=rule(['new'])
    observed=dict(wanted,customUiMode='ARROW')
    assert rules.postimage(None,wanted,observed)==observed
    assert rules.postimage(None,wanted,dict(wanted,customUiMode='CHIP'))==wanted
    existing=dict(wanted,customUiMode='CHIP',inputMessage='Owner retained guidance')
    assert rules.postimage(existing,wanted,observed)==existing


def test_capacity_failure_reports_the_failing_condition_without_private_messages():
    import json
    from app.receipt_execution_diagnostics import failure
    try:steps.check_proposal({}, {})
    except StateError as error:diagnostic=failure(error,phase='owner')
    assert diagnostic['site'].startswith('receipt_capacity_derived_steps.py:')
    assert 'receipt_capacity_cutover_changed'not in json.dumps(diagnostic)


def test_refresh_failure_keeps_its_static_condition_site_without_the_helper_message():
    import json
    from app import receipt_pdf_draft_refresh as refresh
    from app.receipt_execution_diagnostics import failure
    try:refresh.validate({})
    except StateError as error:diagnostic=failure(error,phase='owner')
    assert diagnostic['site'].startswith('receipt_pdf_draft_refresh.py:')
    assert 'receipt_pdf_draft_refresh_changed'not in json.dumps(diagnostic)


def test_script_accepts_only_the_scoped_modern_generated_color_and_rule_mask():
    from test_receipt_hosted_connection import script
    modern=dict(repeatCell=dict(range=dict(sheetId=1,startRowIndex=389,endRowIndex=390,startColumnIndex=1,endColumnIndex=2),
        cell=dict(userEnteredFormat=dict(backgroundColorStyle=dict(rgbColor=dict(red=1,green=.97,blue=.83))),dataValidation=rule(['new'])),
        fields='userEnteredFormat.backgroundColorStyle,'+rules.MASK))
    valid=script([dict(action='capacity_derived_batch',requests=[modern])])
    assert valid['errors']==[]and valid['writes']==0
    assert valid['outputs']==[[modern]]
    modern['repeatCell']['cell']['userEnteredFormat']['textFormat']=dict(bold=True)
    denied=script([dict(action='capacity_derived_batch',requests=[modern])])
    assert denied['errors']and denied['writes']==0


def test_script_separates_standard_target_choices_from_preserved_annotations():
    from test_receipt_hosted_connection import script
    old=rule(['unspecified',*[f'item{i}'for i in range(1,41)]])
    annotated=dict(old,customUiMode='ARROW',inputMessage='Owner retained guidance')
    new=rule(['unspecified',*[f'item{i}'for i in range(1,101)]])
    outputs=script([dict(action='capacity_validation_owned',rule=annotated),
                    dict(action='capacity_validation_patch',before=annotated,wanted=new),
                    dict(action='capacity_validation_patch',before=annotated,wanted=annotated)])
    assert outputs['errors']==[]and outputs['writes']==0
    assert outputs['outputs']==[old,dict(annotated,**new),annotated]
    changed=dict(annotated,customUiMode='CHIP')
    denied=script([dict(action='capacity_validation_patch',before=annotated,wanted=changed)])
    assert denied['errors']and denied['writes']==0
    custom=dict(annotated,condition=rule(['owner-custom'])['condition'])
    custom_output=script([dict(action='capacity_validation_owned',rule=custom)])
    assert custom_output['outputs']!=[old] # Custom choices cannot match the old generated rule.


@pytest.mark.parametrize('fault',[None,'mode','message','condition','strict','note','literal'])
def test_full_delta_readback_keeps_every_unowned_attribute_exact(initial_image,fault):
    plan,before,_,_=deepcopy(initial_image)
    existing=dict(rule(['old']),customUiMode='ARROW',inputMessage='Owner retained guidance')
    before['cells'][389][1]['dataValidation']=existing
    wanted=rule(['new'])
    request=dict(repeatCell=dict(range=dict(sheetId=before['properties']['sheetId'],startRowIndex=389,endRowIndex=390,startColumnIndex=1,endColumnIndex=2),cell=dict(dataValidation=wanted),fields=rules.MASK))
    proposal=make_proposal('decoration',[request],1)
    after=deepcopy(before);after['cells'][389][1]['dataValidation']=rules.patch(existing,wanted)
    if fault=='mode':after['cells'][389][1]['dataValidation']['customUiMode']='CHIP'
    elif fault=='message':after['cells'][389][1]['dataValidation']['inputMessage']='Changed'
    elif fault=='condition':after['cells'][389][1]['dataValidation']['condition']=rule(['unapproved'])['condition']
    elif fault=='strict':after['cells'][389][1]['dataValidation']['strict']=False
    elif fault=='note':after['cells'][389][1]['note']='Changed'
    elif fault=='literal':after['cells'][389][1]['userEnteredValue']=dict(stringValue='Changed')
    if fault:
        with pytest.raises(StateError):steps.verify_delta(plan,before,after,proposal)
    else:
        assert steps.verify_delta(plan,before,after,proposal)==source_digest(capacity.source_guard(after))
        preimage=steps.capture_preimage(plan,before,proposal)
        assert steps.restore_preimage(after,preimage)==before
