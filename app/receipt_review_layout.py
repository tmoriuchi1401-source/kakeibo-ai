"""Approved column-per-case presentation, independent of financial schemas.

MAX_ITEMS is the single authored capacity. The old eight-slot offsets are a
historical wire codec, not another active UI. The generated Script manifest is
checked against this module; no UUID, item ID, native state or history is minted.
"""
from copy import deepcopy
from .page_receipt_model import digest

MAX_ITEMS = 40
LEGACY_ITEMS = 8
ITEM_WIDTH = 9
PREFIX_WIDTH = 112
WIDTH = PREFIX_WIDTH + (MAX_ITEMS - LEGACY_ITEMS) * ITEM_WIDTH
SCHEMA = 'receipt-review-columns-v1'
ITEM_LABELS = ('商品名', '数量', '行金額', '大カテゴリ', '小カテゴリ', '種類', '対象商品', '採用／除外', '原本照合（保存値）')
COMMON = (
    ('案件ID', 0), ('種別', 1), ('日付', 'date'), ('店舗・施設', 'merchant'),
    ('原本リンク', 2), ('実支払額', 'amount'), ('商品合計', 4), ('差額', 5),
    ('検証・記帳結果', 6), ('途中メモ', 7), ('登録（全商品を確認）', 8),
    ('確認内容', 'purpose'), ('種類・privacy判断', 110), ('カテゴリ', 102), ('支払方法', 103),
    ('既存取引ID', 104), ('変更前・比較対象', 105), ('対応の選択', 107),
    ('PDF対象ページ', 108), ('PDF区切り・結合', 109), ('商品名・補足の修正', 106),
    ('保留・対象外理由', 111), ('税の扱い', 96), ('総額の原本照合（保存値）', 97),
    ('旧解析総額（保存値）', 3), ('収録商品数', 'item_count'),
    ('操作の案内', 'legend'), ('商品明細', 'section'),
)
LEGEND = f'黄＝入力、青＝計算、緑＝結果、灰＝固定。折りたたみは全案件共通。登録は全{MAX_ITEMS}枠が対象です。'
PURPOSE_LABELS = dict(ACCOUNTING_POST='商品明細の記帳', STRUCTURE_REVIEW='PDFページの区切り確認',
    METADATA_REVIEW='PDFページの種類確認', TRANSACTION_CORRECTION='既存取引の修正',
    RECONCILIATION_REVIEW='金銭の照合', DISPLAY_ONLY='保留内容の確認')


def item_offset(index):
    if type(index) is not int or not 0 <= index < MAX_ITEMS:raise ValueError('review_item_capacity')
    return 9 + index * ITEM_WIDTH if index < LEGACY_ITEMS else PREFIX_WIDTH + (index - LEGACY_ITEMS) * ITEM_WIDTH


def item_values(row):
    capacity = MAX_ITEMS if len(row) == WIDTH else LEGACY_ITEMS
    return [v for i in range(capacity) for v in row[item_offset(i):item_offset(i)+ITEM_WIDTH]]


def item_keys(entry, capacity=MAX_ITEMS):
    if capacity not in (LEGACY_ITEMS, MAX_ITEMS):raise ValueError('review_item_capacity')
    if entry.get('schema') == 'receipt-review-b1':
        keys = [r[0] for r in entry['candidate_rows'][:capacity]]
        keys += ['new:' + digest([entry['case_id'], i])[:24] for i in range(len(keys), capacity)]
        if keys[:LEGACY_ITEMS] != entry['slots']:raise ValueError('review_item_binding')
        return keys
    if entry.get('kind')=='pdf_accounting':
        import json
        view=json.loads(entry['native_snapshot_json']).get('items_view')
        if view:
            keys=view['item_ids'][:capacity]
            return keys+['new:'+digest([entry['case_id'],i])[:24] for i in range(len(keys),capacity)]
    return ['new:' + digest([entry['case_id'], i])[:24] for i in range(capacity)]


def expand(row, entry):
    """Keep every old position and value; append only the extra item fields."""
    if len(row) == WIDTH:return deepcopy(row)
    if len(row) == 98:
        from .receipt_review_purposes import extend_general_row
        row = extend_general_row(row)
    if len(row) != PREFIX_WIDTH:raise ValueError('review_layout_width')
    result = deepcopy(row) + [''] * (WIDTH - PREFIX_WIDTH)
    ordinary = entry.get('schema') == 'receipt-review-b1'
    manual = entry.get('kind') == 'legacy_manual'
    originals = []
    if ordinary:
        from .receipt_review_cases import preview, LABELS
        originals = preview(entry, [])['original_items']
        result[6] = f'保留：商品数上限{MAX_ITEMS}件' if len(originals) > MAX_ITEMS else row[6]
        if len(originals) <= MAX_ITEMS and str(row[6]).startswith('保留：商品数上限'):
            result[6] = '編集中・未登録'
    for i in range(LEGACY_ITEMS, MAX_ITEMS):
        values = ['', '', '', '', '', '商品', '指定なし', '採用', False] if ordinary or manual else [''] * ITEM_WIDTH
        if ordinary and i < len(originals):
            old = originals[i]
            values = [old['name'], old['quantity'], old['amount'], *(old['category'] or ['', '']),
                      LABELS[old['kind']], '指定なし', '採用', False]
        start = item_offset(i);result[start:start+ITEM_WIDTH] = values
    if entry.get('kind')=='pdf_accounting':
        import json
        view=json.loads(entry['native_snapshot_json']).get('items_view')
        if view:
            for i in range(MAX_ITEMS):
                start=item_offset(i);result[start:start+ITEM_WIDTH]=deepcopy(view['cells'][i*ITEM_WIDTH:(i+1)*ITEM_WIDTH])
    return result


def fields():
    out = list(COMMON)
    for i in range(MAX_ITEMS):
        out.append((f'商品{i+1:02d}', 'heading:' + str(i)))
        out.extend((label, item_offset(i)+j) for j, label in enumerate(ITEM_LABELS[:8]))
    # Historical per-item confirmation is retained as hidden metadata, outside
    # collapsible product groups. There is only one visible register checkbox.
    out.extend((f'商品{i+1:02d} 原本照合（保存値）',item_offset(i)+8) for i in range(MAX_ITEMS))
    out.extend((label, index) for label, index in zip(
        ('固定案件ID', '原本ID', '原本版', '原本hash', *[f'商品ID{i+1}' for i in range(LEGACY_ITEMS)],
         '要求UUID', '入力形式版', '基準digest'), range(81, 96)))
    out.append(('_layout ' + SCHEMA, 'layout'))
    return out


def foldable_ranges():
    """Keep each section's first heading outside its collapsible group.

    Google merges adjacent sibling groups. A visible heading row separates
    these groups while preserving every product field and the 40-slot codec.
    """
    keys=[key for _,key in fields()]
    return [(keys.index('heading:'+str(start))+1,
             keys.index(item_offset(0)+8 if start+LEGACY_ITEMS>=MAX_ITEMS else 'heading:'+str(start+LEGACY_ITEMS)))
            for start in range(LEGACY_ITEMS,MAX_ITEMS,LEGACY_ITEMS)]


def manifest():
    result = dict(schema=SCHEMA, max_items=MAX_ITEMS, legacy_items=LEGACY_ITEMS, item_width=ITEM_WIDTH,
                  prefix_width=PREFIX_WIDTH, width=WIDTH, fields=[list(f) for f in fields()],
                  frozen_rows=4, frozen_columns=1, label_width=100, case_width=220, font_size=11,
                  register_row=11, legend=LEGEND, purpose_labels=PURPOSE_LABELS)
    result['digest'] = digest(result)
    return result


def display_value(row, entry, key):
    ordinary = entry.get('schema') == 'receipt-review-b1'
    if type(key) is int:return row[key]
    if key == 'date':return entry['import_row'][4] if ordinary else row[99]
    if key == 'merchant':return entry['import_row'][5] if ordinary else row[100]
    if key == 'amount':return row[3] if ordinary else row[101]
    if key == 'purpose':return PURPOSE_LABELS[row[98]]
    if key == 'item_count':return max(len(entry['candidate_rows']) if ordinary else 0,sum(bool(row[item_offset(i)]) for i in range(MAX_ITEMS)))
    if key == 'legend':return LEGEND
    if key == 'section':return f'商品01〜{MAX_ITEMS}（上限超過は登録不可）'
    if key == 'layout':return SCHEMA
    if key.startswith('heading:'):return '商品' + f'{int(key.split(":")[1])+1:02d}'
    raise ValueError('review_layout_field')


def to_column(row, entry):
    row = expand(row, entry)
    return [display_value(row, entry, key) for _, key in fields()]


def from_column(column, entry):
    if type(column) is not list or len(column) != len(fields()):raise ValueError('review_layout_height')
    row = [''] * WIDTH
    for value, (_, key) in zip(column, fields()):
        if type(key) is int:row[key] = value
    ordinary = entry.get('schema') == 'receipt-review-b1'
    row[98] = 'ACCOUNTING_POST' if ordinary else entry['purpose']
    for key, index in (('date',99), ('merchant',100), ('amount',101)):
        value = column[next(i for i, (_, k) in enumerate(fields()) if k == key)]
        if not ordinary:row[index] = value
    # All virtual/static cells must still belong to the same exact case.
    for value, (_, key) in zip(column, fields()):
        if type(key) is not int and value != display_value(row, entry, key):
            raise ValueError('review_layout_binding')
    if ordinary:
        from .receipt_review_cases import machine
    else:
        from .receipt_review_purposes import machine
    if row[0] != entry['case_id'] or row[93] != entry['request_id'] or row[81:96]!=machine(entry):
        raise ValueError('review_layout_binding')
    return row


def supported_status(status):
    return status.get('ui_width') == PREFIX_WIDTH or (
        status.get('ui_width') == WIDTH and status.get('ui_layout') == SCHEMA
        and status.get('layout_digest') == manifest()['digest'])


def generated_manifest():
    import json
    return 'const REVIEW_COLUMN_LAYOUT = ' + json.dumps(manifest(), ensure_ascii=False, separators=(',', ':')) + ';\n'


if __name__ == '__main__':
    import sys
    from pathlib import Path
    target=Path(__file__).resolve().parents[1]/'apps-script/receipt-validation/Columns.gs'
    current=target.read_text(encoding='utf-8') if target.exists() else ''
    expected=generated_manifest()
    if '--write' in sys.argv:
        target.write_text(expected+current.partition('\n')[2],encoding='utf-8')
    elif not current.startswith(expected):raise SystemExit('column_layout_manifest_stale')
