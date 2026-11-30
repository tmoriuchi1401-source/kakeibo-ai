# 確認・修正統合の監査と総額記帳の遮断

2026-11-30。統合作業は未完了。本記録は本番変更・金融write・削除の許可ではない。
原本、個人データ、実ID、監査snapshot、資格はこのリポジトリへ保存しない。

## 現行と再利用先

監査時のmainは `dbdf9b4c3ebcd566a022ced39ced3b97afc10405`。
直近本番jobのvalidated値は同じSHAで、mainのCI46249949730は成功。
GitHubの直近実行記録、現行Sheetsのmetadata・限定range、既存Google永続状態を読取り確認した。
Variable一覧の現在値、配備中Script本文・version・trigger・Properties全体は独立確認未了。
過去のPR本文を現行の実効構成の証拠へ転用しない。

| 機能 | 現行の参照元・保存先・受付経路 | 未解決／統合時の扱い |
|---|---|---|
| 要確認 | `review_pipeline.py`、管理ブックの取込データ→要確認。L:P本人入力、Q結果。旧CLI→CORE | 旧receipt 2案件。原本リンク・本人判断・備考を保持 |
| 領収書確認 | `receipt_confirmation.py` / `receipt_confirmation_production.py`。Google receipt storeのconfirmation_itemsが正本、管理ブックは表示と本人入力 | store94履歴、waiting6（医療1・受付5）。閉鎖済み・supersededも証跡として保持 |
| PDFページ確認 | `pdf_intake_production.py` / `pdf_intake_runner.py`。既存Google PDF registry、PDFページ確認、_PDF確認受付 | 構造とACCOUNTING_POSTのpurposeを分離。件数・受付・参照の全量照合は未了 |
| 日常画面の確認 | `daily_sheets.read_existing_reviews`→`daily_view`。現行は旧画面へのリンク集 | 表示の更新日は古い。表示された未解決数を現在の全量とみなさない |
| 金銭照合 | `daily_money_review.py` / `amazon_money_runtime.py`。既存projection/storeの受付と結果 | 既存権限・一回要求・二重計上防止を再利用。receiptの総額記帳へ流用しない |
| 既存取引修正 | `daily_corrections.py` / `daily_runtime.py`。日常確認の固定ID要求→Google永続要求→backend→結果 | 既存stable IDとbefore/after照合を維持。新規receipt記帳とは別purpose |
| 新確認シート | #202/#205の確認1タブ、商品枠、_receipt_casesと_receipt_requests。ScriptLock、固定snapshot、backend検証 | 実一般試験1ブック・後続合成ブック・hosted E2Eブックに履歴あり。いずれも本番一元窓口と認定できない |

PR #195/#196は仕様・商品修正計画・旧総額遮断、#201/#202はSheets受付とsnapshot、
#203/#204は単発送信と恒久フェンス、#205は登録1チェックと追記型再評価、
#208は既存hosted receipt owner・PAT非中継RPC・Google永続状態・既存writer接続を再利用する。
#206のPC依存方式やGoogleへのPAT中継を新しい本番経路には採用しない。
新規サーバー・認証基盤・試験ブックは作らない。

## 今回の実装

PR #196の既存変更だけを最新mainへ移した。
旧`ReviewApprovalPipeline.apply`の「支出として計上」は、receiptの総額を単一支出へ変換せず保留する。
receiptデータ元またはreceipt取込IDで判定し、片方の分類だけが変わっても迂回させない。
本人判断・本人メモは消さず、未反映理由を同じ旧行へ返す。
非receipt決済の既存動作は維持する。
金額不一致の説明は支払総額・読取明細合計・差額・未記帳状態を分けて表示する。

本番未配備の修正であり、現行本番がすでに遮断済みとは扱わない。
COREの依存グラフ、workflow、validated SHA、金融writer、authorityは変更していない。
`review_apply` / `review_refresh`は現行のCOREと永続親ledgerから参照されている。
非receiptへの影響と代替受付が未検証のため、この段階でコマンドや親state keyを削除しない。

## 移行の停止理由

旧2案件の取込行・判断・備考と原本へのリンクは確認できた。
しかし比較リンクは取込行の備考のみを指し、現在の管理ブックには`解析候補明細`がない。
現在のreceipt store全体にも両原本IDはなく、保存済み候補・原本版・履歴との結合は未確認。
全Driveや過去バックアップに候補が存在しないと断定していない。
取得できた原本metadataには移行に必要なversion/bytes hashの独立証明がない。
解析hashを原本bytes hashとして扱わず、差額から商品行を推測せず、UI移行だけのためAI再送もしない。

実移行の前に、同一原本の保存済み解析候補または原本根拠を伴う本人の全明細入力を確保し、
元の本人総額確認をその当時の原本版へ結合する必要がある。
旧入力・旧履歴・新しい入力を区別し、元の判断を新しい登録要求や記帳authorityへ昇格させない。
候補不足の場合は入力保持の表示専用保留として移す計画を先に確定し、登録可能と表示しない。
原本の不一致、候補結合不整合、UNKNOWNが判明した依存経路は停止する。

## 定期運用の観測

11/30の既存本番ログでは銀行・カードの専用scheduleはtrue、CORE・receiptはfalse。
CORE run46383779407は`preview / core`の成功で、定期Applyの成功ではない。
銀行schedule run46344135476とカードschedule run46384230045は実処理ステップ成功。
カードの最終報告は金融要求0、親ledger complete。
観測した親generation1466の11sourceは全てready、attempt/error空。
古いUNKNOWN・archive・恒久フェンスの解消や削除の証拠にはならない。
本作業によるdispatch・Variable/Secret変更・定期設定変更・金融writeは0。

## 削除監査と残作業

管理41タブ・日常7タブのmetadata一覧と試験資産一覧、限定readbackは私的監査記録に保持。
旧要確認・領収書確認・PDFページ確認は現行コード・リンク・永続状態から参照されている。
隠しシートは受付・カテゴリ候補・グラフ等の現行参照があり、hiddenだけで削除候補としない。
試験ブックには受付snapshot・結果・UNKNOWN関連証跡があるため、更新日時や名称で削除しない。
削除確定0、削除実施0。復元可能な全量退避・参照閉包の証明も未了。

次の順序は、旧候補と原本identityの照合、#208の最新mainへの最小整合、全種別の一元導線と
移行の固定計画、無write検証、既存境界に従う本番接続とiPhone実機受入、旧受付停止、
参照ゼロと復元手段を確認した削除一覧の確定、承認済み削除、独立再読取り。
会計行・原本・受付履歴・UNKNOWN・監査証跡・現行永続状態は保持する。

本番変更・金融write・削除の承認要求は、それぞれ実対象・固定差分・検証・復元範囲を
具体化してから行う。現段階では包括承認を求めない。

## 検証

関連回帰132件合格。旧receiptの総額遮断、本人入力保持、元分類不整合の迂回拒否、
PayPay等の既存動作、証拠リンク、日常修正、COREの既存source分離を含む。
既存SDKのdeprecation warning1件。実iPhone・本番記帳・本番移行・削除後検証は未実施。
