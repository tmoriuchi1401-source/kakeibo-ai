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

| 用途 | 再利用する正本・検証・処理 | 統合で残る接続 |
|---|---|---|
| 一般レシート | #205の1行・商品枠・登録1チェック、receipt_review_cases、receipt_hosted、NativeReceiptWriter | 本番binding・配備・承認済み金融接続と独立readback |
| 旧要確認 | receipt_review_migration → 同じmake_case / make_row | 原本版と保存候補の確定、旧会計行を扱う既存confirmation writerへの接続 |
| 医療 | ReceiptConfirmationの完全手入力と既存native validator / writer | 共通確認行からのpurpose付き受付。一般の候補・AI・writerに流さない |
| PDF | 既存page / Unit registry、pdf_intake_runner、目的別検証・writer | 共通確認行への構造・種類・Unit入力の接続。構造確定と記帳権限を分離 |
| 金銭照合 | daily_money_review / amazon_money_runtimeの既存要求・Google永続結果 | 共通入口から同じ固定ID要求へ接続。receipt総額記帳には変換しない |
| 既存支出の修正 | DailyCorrectionsの固定ID・before/after照合・要求履歴 | 共通入口から同じ既存修正契約へ接続。新規記帳権限を作らない |

一般だけの新確認シートを全種別対応済みとは呼ばない。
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

既存NativeReceiptWriterの新規append契約は、すでに取込IDがある旧案件を拒否する。
この重複防止を迂回しない。旧案件はReceiptConfirmationの既存行更新計画・読戻し契約との
明示的な接続が別途必要で、事前準備だけを本番記帳完成とは扱わない。

## 廃止の順序

全種別の一元受付・旧案件の証跡保持移行・本番接続・iPhone実機受入が完了してから、
旧受付とCOREのreview_apply / review_refreshを停止する。
永続親ledgerの履歴キー、元の会計行、原本、受付履歴、UNKNOWN・恒久フェンスは削除しない。
旧シート等はコード・数式・リンク・Script・workflow・永続状態の参照監査と復元手段を
確定し、既存承認境界に従って削除してから独立検証する。
