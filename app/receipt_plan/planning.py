"""Plan-only subset of PR #91 (1ac98bd); no live authority/writer transport."""
from copy import deepcopy
from datetime import date
from ..drive_run_state import StateError
from ..receipt_reimport import _date,_money
TABLES=('レシート','支出明細','取込データ')
def table_rows(db,title):
    width={'レシート':'I','支出明細':'M','取込データ':'L'}[title]
    return db.get_raw(f"'{title}'!A2:{width}")

def distinct_recorded_expense(db,row,result):
    """A canonical recorded purchase on another day AND at another merchant.

    Same-day, merchant aliases, incomplete ownership and amount-only evidence
    remain held. A receipt item is compared with its complete parent purchase.
    This grants no source, posting or replay authority.
    """
    from ..utils import normalize_store
    from ..reconciliation import merchants_match,parse_store_aliases
    if len(row)!=13 or row[12]!='active' or not _date(row[1]) or _date(row[1])==result.date:return False
    names=(normalize_store(row[2]),normalize_store(result.merchant))
    if any(len(n)<4 or n in {'unknown','手入力','店名不明','店舗不明'} for n in names):return False
    try:aliases=parse_store_aliases(db.get("'店舗'!A2:C"))
    except Exception:return False
    if merchants_match(row[2],result.merchant,aliases):return False
    from ..manual_entry import expense_id,UUID
    if row[8]=='manual' and not row[9] and str(row[10]).startswith('manual:')and UUID.fullmatch(row[10][7:]):
        return row[0]==expense_id(row[10][7:])and sum(bool(r)and r[0]==row[0]for r in table_rows(db,'支出明細'))==1
    from ..auto_expense import PAYMENT_SOURCES,expense_id as payment_expense_id
    if row[8]in PAYMENT_SOURCES:
        # Same different-day AND different-merchant requirement above. Reuse
        # the existing purchase owner verifier instead of treating every native
        # payment row as an unprovable amount-only collision.
        if row[9]or type(row[10])is not str or not row[10]or row[0]!=payment_expense_id(row[10]):return False
        from types import SimpleNamespace
        from ..receipt_purchase_link import existing_purchase
        try:payment=existing_purchase(db,SimpleNamespace(date=_date(row[1]),merchant=row[2],total=_money(row[4])))
        except (StateError,ValueError,TypeError):return False
        return payment is not None and payment['expense_row']==row
    if row[8]!='receipt' or not str(row[9]).startswith('R-') or row[10]!='receipt:'+row[9][2:]:return False
    parents=[r for r in table_rows(db,'レシート')if r and r[0]==row[9]]
    if len(parents)!=1 or len(parents[0])<4:return False
    parent=parents[0]
    if (_date(parent[1])!=_date(row[1]) or not merchants_match(parent[2],row[2],aliases)
            or merchants_match(parent[2],result.merchant,aliases) or _money(parent[3])<=0):return False
    children=[r for r in table_rows(db,'支出明細')if len(r)==13 and r[9]==row[9]and r[12]=='active']
    return (len({r[0]for r in children})==len(children)and row in children
        and all(r[8]=='receipt'and r[10]==row[10]and _date(r[1])==_date(parent[1])and merchants_match(r[2],parent[2],aliases)for r in children)
        and sum(_money(r[4])for r in children)==_money(parent[3]))

def check_duplicates(db,source_id,result,*,verified_distinct=frozenset(),linked_expense_id=''):
    """Same identity is handled by exact replay; other matching totals are held."""
    rid='R-'+source_id;iid='receipt:'+source_id
    if any(r and r[0] in {rid,iid} for title in ('レシート','取込データ') for r in table_rows(db,title)):
        raise StateError('canary_existing_identity_without_intent')
    for row in table_rows(db,'レシート'):
        if len(row)<4:continue
        if row[0] in verified_distinct:continue
        day=_date(row[1])
        if day and _money(row[3])==result.total and abs((date.fromisoformat(day)-date.fromisoformat(result.date)).days)<=7:
            raise StateError('canary_possible_duplicate')
    for row in table_rows(db,'支出明細'):
        if len(row)<5:continue
        if linked_expense_id and row[0]==linked_expense_id:continue
        if len(row)>12 and row[12] in {'superseded','excluded'}:continue
        if len(row)>9 and row[9] in verified_distinct:continue
        day=_date(row[1])
        if day and _money(row[4])==result.total and abs((date.fromisoformat(day)-date.fromisoformat(result.date)).days)<=7:
            if distinct_recorded_expense(db,row,result):continue
            raise StateError('canary_possible_duplicate')

class PlanningDB:
    """Exercise the real writer without persistence; refuse any other capability."""
    def __init__(self,categories):self.cats=categories;self.plan=[]
    def categories(self):return self.cats
    def import_ids(self):return set()
    def receipt_ids(self):return set()
    def expense_index(self):return {}
    def ensure_expense_status_column(self):pass
    def append(self,title,rows):
        if title not in TABLES:raise StateError('canary_write_forbidden')
        self.plan.extend((title,deepcopy(row)) for row in rows)
