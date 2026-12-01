# 既存確認機能の統合接続

本番接続・金融write・旧受付廃止・資産削除は未実施。
この文書とコードは本番変更の承認を代替しない。

## 統合基盤

PR #208の既存Google receipt store、owner OAuth / Execution API、ScriptLock、
固定snapshot、既存writerを、最新mainとPR #227の総額遮断へローカル統合した。
最新mainのカード復旧・銀行処理・Amazon診断を旧branchの内容で上書きしない。
AGENTS.mdは最新mainのカード承認境界を含む内容を保持した。
新規サービス、認証機構、Drive資源、workflow、金融有効化flagは追加していない。
既存試験の再dispatchもしていない。

## 共有銀行契約の固定比較

初回の全体CIは、共有workflow/production_flowのreceipt専用差分によって銀行の固定コードSHA
2検査が停止した。無関係なテスト失敗として除外せず、候補の昇格を停止して差分を精査した。
`tests/test_review_bank_boundary.py`は承認済みmain `dbdf9b4`のGit objectから採取した
固定基準と、全7契約ファイルを比較する。5ファイルは同一、残る2ファイルも次の追加だけを
取り除いた構造が基準と一致することを要求する。

- 共有workflow: 既存owner receipt OAuthとbindingの2設定のみ。schedule/権限/銀行設定は同一。
- production_flow: receipt以外/previewから新tokenを除去し、receipt Applyだけへ現在の
  private parent attemptを渡す2条件分岐。銀行/cardを含むその他全構造は同一。

銀行分岐・schedule・追加権限の変化をこの比較で隠せないことも検証する。
この固定比較と既存銀行/card回帰を伴う候補SHA `ddd7355b...`の追加をDraft差分に明示する。
これは公開mainや本番の承認済み一覧更新ではなく、後続のmain/配備承認対象の一部。
過去の固定業務記録、署名証拠、UNKNOWN、金融許可、原本保持、検査条件は変更しない。

| 用途 | 再利用する正本・検証・処理 | 統合で残る接続 |
|---|---|---|
| 一般レシート | #205の1行・商品枠・登録1チェック、receipt_review_cases、receipt_hosted、NativeReceiptWriter | 本番binding・配備・承認済み金融接続と独立readback |
| 旧要確認 | receipt_review_migration → 同じmake_case / make_row → receipt_legacy_posting → 既存ReceiptConfirmation writer | 原本版と保存候補の確定、承認後のGoogle永続移行・本番接続 |
| 医療 | ReceiptConfirmationの完全手入力と既存native validator / writer | 共通確認行からのpurpose付き受付。一般の候補・AI・writerに流さない |
| PDF | 既存page / Unit registry、pdf_intake_runner、目的別検証・writer | 共通確認行への構造・種類・Unit入力の接続。構造確定と記帳権限を分離 |
| 金銭照合 | daily_money_review / amazon_money_runtimeの既存要求・Google永続結果 | 共通入口から同じ固定ID要求へ接続。receipt総額記帳には変換しない |
| 既存支出の修正 | DailyCorrectionsの固定ID・before/after照合・要求履歴 | 共通入口から同じ既存修正契約へ接続。新規記帳権限を作らない |

一般だけの新確認シートを全種別対応済みとは呼ばない。
承認済み14項目のcodec・同じGoogle owner/ScriptLock・用途別native検証の接続と制約は
[同じ確認タブの用途別接続](review-unified-ui-contract.md)に記録する。
新しい共通入口も1行1案件・確認1タブ、入力とメモの保持、内部のフルURL往復を
増やさない方針を維持する。画面構成の変更は実対象・入力保持・影響を具体化して
既存UIの承認境界を満たしてから実装・配備する。

## 旧案件の事前準備

`python -m app.receipt_review_migration --input PRIVATE_INPUT --output NEW_PRIVATE_PLAN`
はローカルの読取り専用準備。入力と既存計画の上書きを拒否し、標準出力には件数だけを出す。
原本・候補・本人入力・履歴を含む計画は指定した私的ローカルファイルにだけ保存する。
Google側の状態更新、AI、authority、記帳、原本操作は行わない。

- 移行対象IDの全リストを要求し、欠落・余分な案件・重複を黙って除外しない。
- 保存解析の原本ID/bytes hash/versionと現在原本の独立観測を分ける。
- 保存された表現の解析hash、取込行、商品候補を相互照合し、モデルの数値変換や
  デフォルト追加で旧hashを再生成・置換しない。
- 元の判断・メモ・結果・リンク・候補・履歴・総額確認を証跡として保持する。
  本人総額確認に原本版の結合がなければ履歴に残し、別版へ確認済みを転用しない。
- 証拠がそろう場合だけ既存make_case / make_rowで未登録の下書きを準備する。
  旧「支出として計上」を新しい登録操作へ昇格させない。
- 原本対応・候補・既存所有権の問題は理由付きhold。欠落商品の推測、AI再送、
  新UUIDによる所有権・UNKNOWNの解除はしない。

`prepared`はUI下書きの契約検証であり、実移行や金融writeの許可ではない。
実移行時には同じ原本と旧snapshotを独立再読取りし、既存Google storeへ意図を保存してから
同一ScriptLock経路で案件を設置し、旧入力・新下書き・履歴を読戻す必要がある。

## 旧会計行への接続（独立合成検証）

既存NativeReceiptWriterの新規append契約は、すでに取込IDがある旧案件を引き続き拒否する。
明示的なlegacy envelopeに限り、ReceiptConfirmationの既存`_plan` / `_write_accounting_plan`
を再利用する。新しい金融writerや総額1明細への変換は作らない。

- 保存解析・候補・原本版・旧取込行・レシート行・本人判断を結合し、既存支出がある案件は拒否。
- 新登録前の旧判断・メモは変更しない。既存plannerの本人判断保護は、同一の凍結旧行がある
  legacy接続だけでその行を保持したまま利用し、他の呼出しでは従来通り拒否する。
- 登録1回の固定snapshotを再検証し、既存レシート/取込行を更新、商品別支出だけを追加する。
  新規receipt/importを重ねず、旧時刻と未解決でない注記を保持する。
- 各操作直前に権限・Google意図・原本・登録snapshot・旧判断、完全な書込み済prefixを再検証。
  読戻しでは対象差分を戻した値/数式のdigestが操作前の会計範囲と一致することを要求する。
  更新先の数式を上書きせず、他の行の変更・重複・欠落・並べ替え中の座標変化で停止する。
- 部分書込みや応答不明後に欠けた行を埋めない。最終応答喪失も完全readbackと最終権限照合が
  そろう場合だけ完了。既存のGoogle busy/request-startedフェンスを維持する。
- financial OFFの未記帳結果は、後日のflag変更だけでは再実行しない。

`HostedReceiptPipeline.stage_legacy`は同じGoogle ownerとScriptLockのintakeを使う。
既定OFFの明示的な移行モードと金融OFF、既存native権限、原本と旧会計行の再照合、
既存所有権/PDF ownershipの独立確認を要求する。UI設置前にGoogle側へbusy意図を保存し、
設置応答不明は新しいUUIDでやり直さない。下書き・証跡を保持し、登録や金融書込みは行わない。
通常の本番factoryは移行を有効化せず、環境変数による有効化経路もない。
後続の限定接続では、別承認で既存Google receipt stateへ固定entryとdigestを持つ
`review_only_plan`を追加した場合だけ、2件以内の完全手入力下書きを設置する。
この計画は金融OFFを必須とし、同じowner/request/ScriptLockを使う。既設案件は同じ
entry digestと受付履歴がある場合だけ再利用し、started/UNKNOWNは再試行しない。
既存の`drive_receipts`実行と親attemptを再利用し、既存preflightのrunner一時planへ
確認専用であることを伝える。原本走査・AI factory・旧医療writer・原本移動・表示の
金融的な更新を通らず、金融DBもread-only facadeで構成する。
Google側の計画と一時planが不一致、またはowner binding/state欠落なら旧経路へ戻さない。
新しいworkflow・サーバー・認証・Driveファイルは追加せず、定期設定も変更しない。
初回namespace設置もWindowsから書かず、同じGitHub receipt childで実施する。
別承認で既存owner SecretのJSONへ非公開の固定`review_only_plan`を含める。
OAuthのclient/grant/scopesは維持し、計画はOAuth要求へ送らない。
案件の受付値だけを既存のGoogle state/Scriptへ渡す。
既存preflightは既存runner一時planだけを準備し、子は既存のprivate parent attempt・
owner receiver・112列・未処理受付なし・両原本/旧行/各native所有権を検証する。
既存Google stateの他キーを全て保持してnamespaceを1回だけ追加し、既存write/readbackと
最終parent照合を行う。既設namespaceの置換や、STOP/UNKNOWNを空にする処理はない。
state設置の応答不明も既存parentのfailed/pendingフェンスで停止し、再送しない。
PDFの過去所有権照合は同じ会計bookに結合された既存設定・owner/SA ACL・registry anchorを
再検証し、read-onlyの`open_ownership_registry`で全ページを読む。元のPDF inboxと現在の
receipt inboxの違いは、原本ID/hashの所有権の有無とは区別する。PDF取込側のfolder gateは
従来どおり一致を必須とし、この読取りからsource admission・AI・金融・Cloud権限を発行しない。
現在は実装/合成検証のみ。Script/book/Secret/binding/Google state/dispatchは別承認が必要。
合成テストでの接続成功は本番記帳・実移行の証明ではない。

## 同じ案件の結果とUNKNOWN

Native記帳前に既存ScriptLock受信側へ`記帳照合中`を1回保存・読戻しする。
この状態は`financial_write_count: null`で、件数0や金融権限を主張しない。
採用済みの結果表示式は既存の「結果不明・照合待ち」へ倒れるため、画面配置・式・下書きを
変更せず、runner消失後にも「未記帳」と誤表示しない。
markerの結果不明時は金融書込み0で停止。記帳後は同じrequest/snapshot/planの完全読戻しが
ある場合だけ既存finishで`記帳済み`を表示する。異なるplan、marker省略、再送は拒否する。
UNKNOWNのrearm・記帳再試行・原本移動は行わない。

この受信契約はScript本体との同時配備が必要。旧受信側のままではmarkerを拒否して
金融書込み前に停止する。実Script上書き・配備・金融有効化は別途の本番承認対象。

## 廃止の順序

全種別の一元受付・旧案件の証跡保持移行・本番接続・iPhone実機受入が完了してから、
旧受付とCOREのreview_apply / review_refreshを停止する。
永続親ledgerの履歴キー、元の会計行、原本、受付履歴、UNKNOWN・恒久フェンスは削除しない。
旧シート等はコード・数式・リンク・Script・workflow・永続状態の参照監査と復元手段を
確定し、既存承認境界に従って削除してから独立検証する。
