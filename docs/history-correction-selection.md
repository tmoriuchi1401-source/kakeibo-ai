# 履歴から同じ統合確認案件への修正対象選択

旧日常「確認」を廃止する準備として、既存「履歴」のA63:C70へ対象選択を
置く。2026-12-06の本人承認Cは、この設計の実装と隔離検証に限定する。
本番Sheet編集、marker設置、配備、native金融適用、旧受付の廃止は含まない。
完成headと実切替は、退避・実受入れ条件を揃えて別途承認する。

B64は既存の固定支出ID候補、B65は既存の候補ページ、B66はその固定IDに
対応する受付結果。候補は既存の`_候補`D列とページ関数を再利用する。
履歴A11:D60、検索・年月・ページ、既存リンクは変更しない。
旧修正フォームの値、メモ、checkbox、UUIDは消さず、自動採用しない。

`HistoryCorrectionSelection.upgrade_requests`は計画だけを返す。
既存の候補markerとsource bindingを確認し、A63:C70のnative値・注記・
入力規則・rich入力・リンク・重なる結合があれば停止する。
新規タブ・Script・URL・認証・登録checkboxは作らない。

既存daily bindingと新しいmarkerが揃うまで選択経路は無効。
表示refreshは候補の描画だけで、案件開始・登録・記帳は呼ばない。
既存HostedReceiptPipelineのpending処理が同じproduction owner/lockで
`correction_target`と`start_correction`を呼び、選択した対象の空欄案件を
同じ統合「確認」へ表示する。同じ対象なら既存の入力・メモ・UUIDへ戻る。
変更内容の入力と登録1回、その後のvalidator・結果表示は既存経路を使う。

実行主体・source binding・現在会計・カテゴリ・native snapshotを再検証する。
旧queued/pending/UNKNOWNやチェック済み旧フォームは照合待ちで保持する。
選択変更は別対象への入力転記にしない。開始後の応答不明は既存started
フェンスを残し、新しいUUIDや再送で回避しない。
結果表示だけが失われても、既存案件を読戻して追加intakeなしで照合できる。
表示には対象の固定IDを含め、選択が変わった後の結果を別案件の成功に見せない。

隔離検証は実際の既存column Script・登録・native validatorを使う。
本番金融write・AI・原本操作は行わず、医療privacy・UNKNOWN・恒久フェンスを
維持する。UIの本番/iPhone受入れと旧フォーム廃止は未完了。
