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


def payment_fixture(provider='au PAYカード'):
    from app.auto_expense import expense_id as payment_id
    db,tables,_,result=fixture('manual');tables['支出明細']=[]
    import_id='aupaycard-mail:'+('a'*24)+':001'if provider=='au PAYカード'else ('paypay:'if provider=='PayPay'else'aupay:')+'synthetic-payment-message'
    kind='通常払い'if provider=='au PAYカード'else provider
    row=[payment_id(import_id),'2026-01-03','別の正本店舗サンプル','既存購入',600,'その他','その他',kind,provider,'',import_id,'Preserved memo','active']
    native=[import_id,'Old timestamp',provider,'synthetic-message',row[1],row[2],600,kind,'auto_expense',row[0],'old hash','Purchase']
    tables['支出明細'].append(row);tables['取込データ'].append(native)
    return db,tables,row,native,result


@pytest.mark.parametrize('provider',['PayPay','au PAY','au PAYカード'])
def test_other_day_other_merchant_native_payment_has_positive_owner_proof(provider):
    db,tables,_,_,result=payment_fixture(provider);before=deepcopy(tables)
    check_duplicates(db,'new-fixed-source',result)
    assert tables==before


@pytest.mark.parametrize('provider',['PayPay','au PAY','au PAYカード'])
@pytest.mark.parametrize('change',['same_day','same_merchant','alias','bad_expense_id','import_missing','duplicate_import','duplicate_expense',
    'wrong_import_date','wrong_import_amount','wrong_import_merchant','wrong_source','wrong_target','not_posted','unknown_expense_status','receipt_claimed','refund','transfer','already_linked','receipt_total_collision'])
def test_native_payment_without_complete_distinct_purchase_ownership_stays_held(provider,change):
    db,tables,row,native,result=payment_fixture(provider)
    if change=='same_day':result.date=row[1]
    elif change=='same_merchant':result.merchant=row[2]
    elif change=='alias':tables['店舗']=[['S-alias',result.merchant,row[2]]]
    elif change=='bad_expense_id':row[0]='M-'+('0'*24);native[9]=row[0]
    elif change=='import_missing':tables['取込データ'].clear()
    elif change=='duplicate_import':tables['取込データ'].append(deepcopy(native))
    elif change=='duplicate_expense':tables['支出明細'].append(deepcopy(row))
    elif change=='wrong_import_date':native[4]='2026-01-04'
    elif change=='wrong_import_amount':native[6]+=1
    elif change=='wrong_import_merchant':native[5]='もう一つの異なる店舗サンプル'
    elif change=='wrong_source':native[2]='unrecognized-provider'
    elif change=='wrong_target':native[9]='M-'+('1'*24)
    elif change=='not_posted':native[8]='unclassified_card'
    elif change=='unknown_expense_status':row[12]='pending'
    elif change=='receipt_claimed':row[9]='R-other-receipt'
    elif change=='refund':native[11]='REFUND'
    elif change=='transfer':native[11]='送金'
    elif change=='already_linked':tables['取込データ'].append(['receipt:other','timestamp','receipt','other-original',row[1],row[2],600,'不明','matched_receipt',row[0],'hash','Preserved'])
    else:tables['レシート'].append(['R-other','2026-01-03','別の正本店舗サンプル',600,'不明'])
    before=deepcopy(tables)
    with pytest.raises(StateError):check_duplicates(db,'new-fixed-source',result)
    assert tables==before


def test_card_import_identity_cannot_be_replaced_by_a_stable_hash_alone():
    from app.auto_expense import expense_id as payment_id
    db,tables,row,native,result=payment_fixture()
    row[10]=native[0]='unverified-card-source';row[0]=native[9]=payment_id(native[0])
    with pytest.raises(StateError):check_duplicates(db,'new-fixed-source',result)
