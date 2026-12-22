"""The real Script must emit the fixed phases its derived-step path uses."""
from test_receipt_hosted_connection import script


def test_fixed_derived_phases_are_visible_without_any_writes_or_owner_values():
    phases=['derived_grid_start','derived_grid_read','derived_source_verified','derived_plan_start',
        'derived_plan_returned','derived_step_send','derived_step_returned']
    commands=[dict(action='hosted_trace',trace_action='column_cutover',phase=p)for p in phases]
    commands += [dict(action='hosted_trace',trace_action='column_cutover',phase='PRIVATE_OWNER_INPUT'),
        dict(action='hosted_trace',trace_action='PRIVATE_OWNER_INPUT',phase='derived_grid_start')]
    reply=script(commands)
    assert not reply['errors'] and reply['writes']==0
    assert reply['traces']==[dict(event='hosted_command_phase',action='column_cutover',phase=p)for p in phases]
