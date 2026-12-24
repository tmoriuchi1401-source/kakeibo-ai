"""Independent complete REST comparison of a quiescent PDF draft refresh."""
from copy import deepcopy
import json
from . import receipt_pdf_draft_refresh as p,receipt_review_layout as layout
from .receipt_review_column_migration import entered,literal,scalar
from . import receipt_review_capacity_cutover as capacity
from .receipt_review_capacity_restore import source_digest,source_shape,current
from .receipt_generated_validation import owned as owned_validation,postimage as validation_postimage
from .receipt_capacity_derived_steps import color_equal


def decoration(entry,key,original,*,observed=None):
    result=deepcopy(original);allowed=capacity.editable(entry,False)
    if type(key)is not int or key not in allowed:return result
    product=(key-9)//layout.ITEM_WIDTH if 9<=key<81 else layout.LEGACY_ITEMS+(key-layout.PREFIX_WIDTH)//layout.ITEM_WIDTH if key>=layout.PREFIX_WIDTH else -1
    offset=key-layout.item_offset(product)if product>=0 else -1
    color=dict(red=1,green=.94,blue=.83)if product>=0 and product%2 else dict(red=1,green=.97,blue=.83)
    grey=dict(red=.94,green=.95,blue=.96)
    def generated(v):
        return type(v)is dict and bool(v)and color_equal(v,grey)
    fmt=original.get('userEnteredFormat',{});style=fmt.get('backgroundColorStyle')
    if (not fmt.get('backgroundColor')or generated(fmt['backgroundColor']))and (not style or generated(style.get('rgbColor'))):
        actual_style=None
        if observed is not None:
            actual_format=observed.get('userEnteredFormat',{})
            p.require(color_equal(actual_format.get('backgroundColor'),color))
            color=deepcopy(actual_format['backgroundColor']);actual_style=actual_format.get('backgroundColorStyle')
            if actual_style is not None:p.require(set(actual_style)=={'rgbColor'}and actual_style['rgbColor']==color)
        result.setdefault('userEnteredFormat',{})['backgroundColor']=color
        if style or actual_style:result['userEnteredFormat']['backgroundColorStyle']=dict(rgbColor=color)
    rule=lambda values:dict(condition=dict(type='ONE_OF_LIST',values=[dict(userEnteredValue=v)for v in values]),strict=True,showCustomUi=True)
    categories=[c if type(c)is list else c.split('｜')for c in entry['categories']]
    validation=None
    if key==8:validation=dict(condition=dict(type='BOOLEAN',values=[dict(userEnteredValue='register:'+entry['request_id']),dict(userEnteredValue='ready:'+entry['request_id'])]),strict=True)
    elif key==102:validation=rule(entry['categories'])
    elif key==107 and entry['choices']:validation=rule(entry['choices'])
    elif offset==3:validation=rule(list(dict.fromkeys(c[0]for c in categories)))
    elif offset==4:validation=rule(list(dict.fromkeys(c[1]for c in categories)))
    elif offset==5:validation=rule(['商品','外税','値引き'])
    elif offset==6:validation=rule(['指定なし',*[f'商品{n}'for n in range(1,layout.MAX_ITEMS+1)]])
    elif offset==7:validation=rule(['採用','除外'])
    prior=original.get('dataValidation');old_target=rule(['指定なし',*[f'商品{n}'for n in range(1,layout.PRIOR_ITEMS+1)]])
    authored=True
    if key!=8 and prior and not(offset==6 and owned_validation(prior)==old_target):validation=prior;authored=False
    if validation is None:result.pop('dataValidation',None)
    else:
        if authored:validation=validation_postimage(prior,validation,(observed or{}).get('dataValidation'))
        result['dataValidation']=deepcopy(validation)
    return result


def check(before,plans,after,before_catalog,before_requests,catalog,requests):
    for plan in plans:p.validate(plan)
    fields=layout.fields()
    p.require(after['spreadsheet_id']==before['spreadsheet_id']and after['properties']==before['properties']
        and after['row_metadata']==before['row_metadata']and after['column_metadata']==before['column_metadata']
        and requests==before_requests and len(after['cells'])==len(before['cells']))
    expected_catalog=deepcopy(before_catalog);by_column={};logical={}
    for plan in plans:
        old,new=plan['before_entry'],plan['entry'];indices=[i for i,row in enumerate(expected_catalog[1:],1)if row[6]==old['request_id']]
        p.require(len(indices)==1 and expected_catalog[indices[0]]==p.case_row(old));expected_catalog[indices[0]]=p.case_row(new)
        columns=[i for i,cell in enumerate(before['cells'][0])if scalar(cell)==new['case_id']]
        p.require(len(columns)==1);col=columns[0];by_column[col]=plan
        values=[]
        for row,(_,key)in enumerate(fields):
            cell=after['cells'][row][col]
            values.append(''if key in {4,5,6}and 'formulaValue'in cell.get('userEnteredValue',{})and not cell.get('effectiveValue')else scalar(cell))
        actual=layout.from_column(values,new)
        p.require([v for i,v in enumerate(actual)if i not in {4,5,6}]==[v for i,v in enumerate(plan['row'])if i not in {4,5,6}])
        logical[new['case_id']]=[v for i,v in enumerate(actual)if i not in {4,5,6}]
    p.require(catalog==expected_catalog)
    columns_values={col:layout.to_column(plan['row'],plan['entry'])for col,plan in by_column.items()}
    for row,cells in enumerate(before['cells']):
        p.require(len(after['cells'][row])==len(cells))
        for col,old in enumerate(cells):
            expected=entered(old);actual=entered(after['cells'][row][col]);plan=by_column.get(col)
            if plan is not None and row<len(fields):
                key=fields[row][1];entry=plan['entry']
                if key in {4,5,6,'item_count'}:
                    value=actual.get('userEnteredValue',{})
                    if not(set(value)=={'formulaValue'}and type(value['formulaValue'])is str and value['formulaValue'].startswith('=')and len(value['formulaValue'])<=layout.MAX_CELL_TEXT):
                        from .drive_run_state import StateError
                        raise StateError('receipt_pdf_draft_refresh_formula_changed_'+str(key))
                    # The receiver additionally checks the exact generated
                    # status formula through receiptColumnVerifyControls_.
                    expected['userEnteredValue']=value
                else:
                    value=columns_values[col][row]
                    if value!=''or expected.get('userEnteredValue'):expected['userEnteredValue']=literal(value)
                    logical_key={'purpose':98,'date':99,'merchant':100,'amount':101}.get(key,key)
                    expected=decoration(entry,logical_key,expected,observed=actual)
            p.require(actual==expected)
    metadata=deepcopy(before['sheet_metadata']);cases=[]
    latest={entry['case_id']:entry for row in catalog[1:]for entry in [json.loads(row[4])]}
    for entry in latest.values():
        columns=[i for i,cell in enumerate(before['cells'][0])if scalar(cell)==entry['case_id']]
        if columns:cases.append(dict(column=columns[0],entry=entry))
    masks=capacity.warning_mask(dict(before=before,cases=cases,request_rows=requests))
    for rule in metadata.get('protectedRanges',[]):
        if rule.get('description')=='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告':rule['unprotectedRanges']=masks
    p.require(source_shape(dict(sheet_metadata=metadata))==source_shape(dict(sheet_metadata=after['sheet_metadata'])))
    return dict(verified=True,cases=len(plans),logical_inputs_digest=p.signature(logical),catalog_digest=p.signature(catalog),
        requests_digest=p.signature(requests),postimage_digest=source_digest(capacity.source_guard(after)),new_uuids=0,financial_write_count=0)


def independent(observer,batch,before,before_catalog,before_requests,enabled,stopped):
    from .receipt_pdf_draft_refresh_operator import plans
    targets=plans(batch);after,catalog,requests=current(observer,after=True)
    proof=check(before,targets,after,before_catalog,before_requests,catalog,requests)
    status=observer.registration_status(targets[0]['entry']['request_id'])
    p.require(status['registration_enabled']is enabled and status['backend_enabled']is enabled and status['stopped']is stopped)
    return proof
