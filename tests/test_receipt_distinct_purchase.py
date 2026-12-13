"""Do not confuse an unrelated item amount with another receipt total."""
from copy import deepcopy
from types import SimpleNamespace as N
import pytest
from app.receipt_plan.planning import check_duplicates
from app.manual_entry import expense_id
from app.drive_run_state import StateError

UUID='12345678-1234-4234-8234-123456789abc'
def fixture(kind='receipt'):
    tables={'レシート':[],'支出明細':[],'取込データ':[],'店舗':[]}
    if kind=='manual':
        row=[expense_id(UUID),'2026-01-08','独立店舗サンプル','手入力',600,'その他','その他','不明','manual','','manual:'+UUID,'','active']
    else:
        tables['レシート']=[['R-other','2026-01-03','独立店舗サンプル',1595,'不明']]
        row=['E-other','2026-01-03','独立店舗サンプル','商品',600,'その他','その他','不明','receipt','R-other','receipt:other','','active']
        tables['支出明細']=[['E-rest','2026-01-03','独立店舗サンプル','商品',995,'その他','その他','不明','receipt','R-other','receipt:other','','active']]
    tables['支出明細'].append(row)
    class DB:
        def get_raw(self,region):return tables[region.split("'")[1]]
        get=get_raw
    return DB(),tables,row,N(date='2026-01-01',merchant='本来の駐車場サンプル',total=600)

@pytest.mark.parametrize('kind',['receipt','manual'])
def test_canonical_other_day_other_merchant_is_not_an_amount_only_duplicate(kind):
    db,tables,row,result=fixture(kind);before=deepcopy(tables)
    check_duplicates(db,'new-fixed-source',result)
    assert tables==before

@pytest.mark.parametrize('change',['same_day','same_merchant','alias','unknown_merchant','unknown_source','bad_parent_total','bad_parent_identity','same_receipt_total','same_source'])
def test_missing_or_conflicting_distinct_evidence_keeps_duplicate_hold(change):
    db,tables,row,result=fixture()
    if change=='same_day':result.date=row[1]
    elif change=='same_merchant':result.merchant=row[2]
    elif change=='alias':tables['店舗']=[['S-other','本来の駐車場サンプル','独立店舗サンプル']]
    elif change=='unknown_merchant':result.merchant='不明'
    elif change=='unknown_source':row[8]='unknown'
    elif change=='bad_parent_total':tables['レシート'][0][3]+=1
    elif change=='bad_parent_identity':row[10]='receipt:changed'
    elif change=='same_receipt_total':tables['レシート'][0][3]=600
    else:tables['取込データ']=[['receipt:new-fixed-source']]
    before=deepcopy(tables)
    with pytest.raises(StateError):check_duplicates(db,'new-fixed-source',result)
    assert tables==before

def test_manual_identity_mismatch_keeps_hold():
    db,tables,row,result=fixture('manual');row[0]='MAN-'+('0'*24)
    with pytest.raises(StateError):check_duplicates(db,'new-fixed-source',result)


@pytest.mark.parametrize('change',['non_uuid','duplicate_id','inactive','same_day','same_merchant'])
def test_manual_incomplete_or_non_distinct_evidence_stays_held(change):
    db,tables,row,result=fixture('manual')
    if change=='non_uuid':row[10]='manual:'+('-'*36);row[0]=expense_id('-'*36)
    elif change=='duplicate_id':tables['支出明細'].append(deepcopy(row))
    elif change=='inactive':row[12]='unknown'
    elif change=='same_day':result.date=row[1]
    else:result.merchant=row[2]
    with pytest.raises(StateError):check_duplicates(db,'new-fixed-source',result)
