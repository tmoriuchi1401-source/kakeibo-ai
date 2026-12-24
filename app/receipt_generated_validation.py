"""Patch owned dropdown fields while retaining all existing presentation data."""
from copy import deepcopy

OWNED=('condition','strict','showCustomUi')
MASK=','.join('dataValidation.'+key for key in OWNED)


def owned(rule):
    return {k:deepcopy(rule[k])for k in OWNED if k in rule}if type(rule)is dict else rule


def patch(before,wanted):
    if wanted is None:return None
    if type(wanted)is not dict or set(wanted)-set(OWNED):
        raise ValueError('generated_validation_patch_changed')
    result=deepcopy(before)if type(before)is dict else {}
    for key in OWNED:
        if key in wanted:result[key]=deepcopy(wanted[key])
        else:result.pop(key,None)
    return result


def postimage(before,wanted,observed):
    result=patch(before,wanted)
    # The provider supplies ARROW for a newly created ordinary dropdown. This
    # narrow generated-presentation default does not accept any other metadata.
    if (result is not None and before is None and type(observed)is dict
            and observed.get('customUiMode')=='ARROW'
            and wanted.get('condition',{}).get('type')=='ONE_OF_LIST'
            and wanted.get('showCustomUi')is True):result['customUiMode']='ARROW'
    return result
