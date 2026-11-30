from app.reconciliation import parse_import_rows
from app.review_pipeline import (
    ReviewApprovalPipeline,
    is_reviewable_status,
    review_items,
    selected_category_pair,
    receipt_amount_mismatch,
)
from app.sheets import combined_category_options
import pytest


def row(import_id,source,date,status):
    return [import_id,"",source,import_id,date,"店舗",100,"",status,"","","備考"]


def test_review_extracts_only_actionable_states():
    items=review_items(parse_import_rows([
        row("r1","receipt","2026-08-10","要確認"),
        row("a1","au PAY","2026-08-16","unclassified_aupay"),
        row("c1","au PAYカード","2026-08-15","unclassified_card"),
        row("c3","au PAYカード","2026-08-13","amazon_needs_review"),
        row("p0","PayPay","2026-08-14","unclassified_paypay"),
        row("ae1","au PAY","2026-08-16","auto_expense"),
        row("ce1","au PAYカード","2026-08-15","auto_expense"),
        row("p1","PayPay","2026-08-13","auto_expense"),
        row("amz","au PAYカード","2026-08-12","needs_review_amazon_installment"),
        row("a2","au PAY","2026-08-14","matched_receipt"),
        row("c2","au PAYカード","2026-08-14","transfer_aupay_charge"),
        row("m1","Amazon","2026-08-14","canonical_amazon"),
    ]))
    assert [x.transaction.import_id for x in items] == ["c3","amz","r1"]
    assert [x.priority for x in items] == ["高","高","高"]
    assert "Amazon" in items[0].recommendation


def test_ambiguous_duplicate_is_high_priority():
    items=review_items(parse_import_rows([
        row("a1","au PAY","2026-08-16","needs_review_duplicate"),
    ]))
    assert items[0].priority == "高"
    assert "統合先" in items[0].recommendation


def test_all_extracted_status_patterns_can_be_manually_applied():
    assert is_reviewable_status("needs_review_aupay_csv")
    assert is_reviewable_status("amazon_needs_review")
    assert not is_reviewable_status("unclassified_aupay")
    assert not is_reviewable_status("unclassified_card")
    assert not is_reviewable_status("unclassified_paypay")
    assert is_reviewable_status("amazon_unmatched")
    assert not is_reviewable_status("matched_receipt")


def test_combined_mobile_category_options_are_unique():
    options=combined_category_options([
        ("食費","食料品"),("食費","外食"),("食費","食料品"),
    ])
    assert options == ["食費｜食料品","食費｜外食"]


def test_combined_mobile_category_selection_takes_precedence():
    assert selected_category_pair("食費｜外食", "従来の値") == ("食費", "外食")
    assert selected_category_pair("食費", "食料品") == ("食費", "食料品")


class FakeDB:
    def __init__(self,category=("食費","食料品"),source="au PAY",
                 status="unclassified_aupay",import_id="a1"):
        self.category=category
        self.source=source; self.status=status; self.import_id=import_id
        self.appended=[]; self.updated={}

    def get(self,rng):
        if rng=="取込データ!A2:L":
            return [row(self.import_id,self.source,"2026-08-16",self.status)]
        if rng == "要確認!A2:V":
            return [[self.import_id,"中","2026-08-16",self.source,"店舗",100,"対象外","",self.status,
                     "","","支出として計上","",self.category[0],self.category[1],"メモ",""]]
        raise AssertionError(rng)

    def categories(self): return [("食費","食料品")]
    def expense_index(self): return {}
    def expense_rows_for_import(self,import_id): return []
    def ensure_expense_status_column(self): pass
    def append(self,sheet,rows): self.appended.extend(rows)
    def update_rows(self,sheet,rows): self.updated.setdefault(sheet,[]).extend(rows)


def test_manual_expense_requires_master_category_and_creates_expense():
    db=FakeDB()
    result=ReviewApprovalPipeline(db).apply()
    assert result["applied"]==1
    assert result["errors"]==0
    assert len(db.appended)==1
    assert db.appended[0][5:7]==["食費","食料品"]
    assert db.appended[0][12]=="active"
    assert db.updated["取込データ"][0][1][8]=="manual_expense"


def test_manual_expense_rejects_category_pair_outside_master():
    db=FakeDB(category=("AI新設","勝手なカテゴリ"))
    result=ReviewApprovalPipeline(db).apply()
    assert result["applied"]==0
    assert result["errors"]==1
    assert db.appended==[]
    assert "カテゴリマスタ" in db.updated["要確認"][0][1][16]


def test_manual_expense_accepts_combined_mobile_category():
    db=FakeDB(category=("食費｜食料品",""))
    result=ReviewApprovalPipeline(db).apply()
    assert result["applied"]==1
    assert db.appended[0][5:7]==["食費","食料品"]


def test_paypay_unclassified_can_be_manually_recorded_as_expense():
    db=FakeDB(source="PayPay",status="unclassified_paypay",import_id="paypay:test-1")
    result=ReviewApprovalPipeline(db).apply()

    assert result["applied"]==1
    assert db.appended[0][8]=="PayPay"
    assert db.appended[0][10]=="paypay:test-1"
    assert db.updated["取込データ"][0][1][8]=="manual_expense"


def test_receipt_mismatch_amounts_explain_sources_and_direction():
    tx = parse_import_rows([[
        "receipt:f", "", "receipt", "f", "2026-11-06", "店舗", 1368,
        "", "要確認", "", "hash", "明細合計1230≠レシート合計1368",
    ]])[0]
    assert receipt_amount_mismatch(tx) == (1230, 1368, 138)
    item = review_items([tx])[0]
    assert "レシート支払総額1,368円" in item.recommendation
    assert "読取明細合計1,230円" in item.recommendation
    assert "差額138円不足" in item.recommendation


def test_legacy_review_blocks_receipt_aggregate_even_with_valid_category():
    db = FakeDB(source="receipt", status="要確認", import_id="receipt:synthetic")
    outcome = ReviewApprovalPipeline(db).apply()
    assert outcome["applied"] == 0 and outcome["held"] == 1
    assert not db.appended
    assert not db.updated.get("取込データ")
    assert "商品別明細" in db.updated["要確認"][0][1][16]
    # Approved payment imports still keep the previous behavior.
    payment = FakeDB(source="PayPay", status="unclassified_paypay", import_id="paypay:test")
    assert ReviewApprovalPipeline(payment).apply()["applied"] == 1


@pytest.mark.parametrize("source,import_id", [
    ("receipt", "legacy-without-prefix"),
    ("PayPay", "receipt:synthetic-wrong-source"),
])
def test_receipt_identity_cannot_bypass_aggregate_hold(source, import_id):
    db = FakeDB(source=source, status="要確認", import_id=import_id)
    result = ReviewApprovalPipeline(db).apply()
    assert result["held"] == 1 and result["expenses_created"] == 0
    assert not db.appended and not db.updated.get("支出明細")
    assert not db.updated.get("取込データ")
    # Keep the original request and user notes available for migration.
    held = db.updated["要確認"][0][1]
    assert held[11] == "支出として計上" and held[15] == "メモ"
