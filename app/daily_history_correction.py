"""Approved history selector; no live install, registration or financial apply.

The optional marker is installed only by a separately approved cutover. Display
refresh renders candidates; the existing hosted owner explicitly stages the
selected native target. The one registration remains in unified confirmation.
"""
from hashlib import sha256

from .daily_view import SHEETS, HOME_LOOKUP_ROW, cells, dropdown, grid
from .monthly_projection import ProjectionError

MARKER = 'kakeibo_history_correction_selection_v1'
REGION = "'履歴'!A63:C70"


class HistoryCorrectionSelection:
    def __init__(self, daily):
        self.daily = daily

    def installed(self, metadata=None):
        metadata = self.daily.verify() if metadata is None else metadata
        found = [m for m in (metadata or {}).get('developerMetadata', [])
                 if m.get('metadataKey') == MARKER]
        if not found:
            return False
        if len(found) != 1 or found[0].get('metadataValue') != sha256(self.daily.source_id.encode()).hexdigest():
            raise ProjectionError('history_correction_binding_invalid')
        from .daily_choices import MARKER as CHOICES_MARKER
        choices = [m for m in (metadata or {}).get('developerMetadata', []) if m.get('metadataKey') == CHOICES_MARKER]
        if len(choices) != 1 or choices[0].get('metadataValue') != sha256(self.daily.source_id.encode()).hexdigest():
            raise ProjectionError('history_correction_choices_binding_invalid')
        return True

    def upgrade_requests(self):
        """Pure plan after full native-input preflight, never a live installer."""
        if self.installed():
            return []
        from .daily_choices import installed as choices_installed
        if not choices_installed(self.daily):
            raise ProjectionError('history_correction_existing_choices_required')
        db = self.daily.db
        value = db._execute_sheet_read(lambda: db.svc.spreadsheets().get(
            spreadsheetId=db.sid, ranges=[REGION],
            fields='sheets(properties.sheetId,merges,data(startRow,startColumn,rowData.values))'))
        sheets = value.get('sheets', [])
        if len(sheets) != 1 or sheets[0]['properties']['sheetId'] != SHEETS['履歴'][0]:
            raise ProjectionError('history_correction_read_incomplete')
        if any(m.get('startRowIndex',0)<70 and m.get('endRowIndex',0)>62
               and m.get('startColumnIndex',0)<3 and m.get('endColumnIndex',0)>0
               for m in sheets[0].get('merges',[])):
            raise ProjectionError('history_correction_upgrade_occupied')
        for block in sheets[0].get('data', []):
            for row in block.get('rowData', []):
                for cell in row.get('values', []):
                    if (cell.get('userEnteredValue') not in (None, {}, {'stringValue': ''})
                            or any(cell.get(k) for k in ('note', 'dataValidation', 'textFormatRuns', 'chipRuns'))
                            or cell.get('userEnteredFormat', {}).get('textFormat', {}).get('link')):
                        raise ProjectionError('history_correction_upgrade_occupied')
        from .daily_choices import page_dropdown
        return [cells('履歴', 63, [
                    ['既存支出の修正対象を選ぶ'], ['対象（固定ID）'], ['候補ページ', 1],
                    ['統合確認への受付結果', '未選択'], ['修正・登録は既存の統合確認で行う']], width=3),
                dropdown('履歴', 64, 1, source=f"='_候補'!$D$2:$D${HOME_LOOKUP_ROW-1}", strict=False),
                page_dropdown('履歴', 65, 1, 1, 1),
                {'repeatCell': {'range': grid('履歴', 63, 70), 'cell': {'userEnteredFormat': {
                    'wrapStrategy': 'WRAP', 'verticalAlignment': 'MIDDLE', 'textFormat': {'fontSize': 11}}},
                    'fields': 'userEnteredFormat(wrapStrategy,verticalAlignment,textFormat)'}},
                {'repeatCell': {'range': grid('履歴', 64, 65, 1, 2), 'cell': {'userEnteredFormat': {
                    'backgroundColor': {'red': 1, 'green': .98, 'blue': .85}}},
                    'fields': 'userEnteredFormat.backgroundColor'}},
                {'createDeveloperMetadata': {'developerMetadata': {'metadataKey': MARKER,
                    'metadataValue': sha256(self.daily.source_id.encode()).hexdigest(),
                    'visibility': 'DOCUMENT', 'location': {'spreadsheet': True}}}}]

    def values(self):
        blocks = self.daily.read_ranges(["'履歴'!B64:B65"])
        rows = blocks[0]
        return tuple(rows[i][0] if len(rows) > i and rows[i] else '' for i in range(2))

    def controls(self):
        choice, page = self.values()
        return dict(history_correction_selection_enabled=True,
                    history_correction_choice=choice, history_expense_choice_page=page or 1)

    def _result(self, before, message):
        if self.values() != before:
            return False
        identity = str(before[0]).split('｜', 1)[0].strip()
        self.daily.update_outputs([cells('履歴', 66, [[f'対象 {identity}\n{message}']], left=1, width=1)])
        return self.values() == before

    def stage(self, runtime):
        """Explicit existing-owner call; no display-refresh or legacy apply call."""
        if not self.installed():
            return dict(history_selection='disabled', financial_write_count=0)
        from .receipt_existing_review import context
        _, service = context(runtime)
        if (getattr(service.db, 'sid', None) != self.daily.source_id
                or getattr(runtime.writer.db, 'sid', None) != self.daily.source_id):
            raise ProjectionError('history_correction_source_binding_invalid')
        before = self.values()
        choice = before[0]
        if choice == '':
            return dict(history_selection='empty', financial_write_count=0)
        if type(choice) is not str or not choice.split('｜', 1)[0].strip():
            raise ProjectionError('history_correction_selection_invalid')
        # Do not adopt or race the old durable inbox or a checked legacy form.
        if (any(r.get('state') not in {'applied', 'failed'} for r in service._requests()['requests'].values())
                or self.daily.form()[0][7] is True):
            self._result(before, '保留：旧受付の未完了要求を照合してください')
            return dict(history_selection='held', financial_write_count=0)
        selected = runtime.correction_target(choice.split('｜', 1)[0].strip())
        if self.values() != before:
            raise ProjectionError('history_correction_selection_changed')
        result = runtime.start_correction(selected)
        if result.get('financial_write_count') != 0 or result.get('status') not in {'needs_review', 'already_staged'}:
            raise ProjectionError('history_correction_stage_unknown')
        displayed = self._result(before, '同じ案件へ戻ります' if result['status'] == 'already_staged'
                                 else '統合「確認」に表示済み・修正して登録してください')
        return dict(result, history_selection='staged', selection_result_displayed=displayed)


def open_selection(source_db, services, env):
    """Reuse the bound daily copy and projection; no new resource or mode."""
    if not env.get('KAKEIBO_DAILY_SPREADSHEET_ID'):
        return None
    from .daily_runtime import daily_from_environment
    daily = daily_from_environment(source_db, services._get('corrections').store, env)
    return daily if HistoryCorrectionSelection(daily).installed() else None
