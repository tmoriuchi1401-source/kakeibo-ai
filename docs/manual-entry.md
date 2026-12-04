# 現金支出の手入力と家族認証の維持

スマホで金額を入力し、必要なら内容・日付・カテゴリ・メモを変更する。支払方法は現金、カテゴリ未選択なら「その他 / 未分類」。大カテゴリを選ぶと、小カテゴリはその配下だけをリスト表示する。受付後に GitHub Actions が正式な「支出明細」に追記して日常表示を更新する。受付から反映までは待ち時間がある。

同じ受付 ID は二度書き込まない。取消は別の受付として実行し、記帳後なら計上状態を `void` にして集計から除外する。原本行は削除しない。元の受付が先に処理されていなければ取消して書き込みを防ぐ。

## 維持要件と現在の変更範囲

2026-12-04の本人指示により、本人と妻の手入力、取消、既存writer、UUID、
受付・記帳・取消履歴を維持する。現行の家族用本人確認Scriptとowner backend、
既存デプロイ・リンク・設定・`_手入力受付`・このworkflowは資産削除から除外する。
露出トークンの失効は機能廃止ではない。

PATをGoogleに置く方式は設計契約A13に反するため再発行しない。既存の2つのScriptと
Google本人認証、既存サービスアカウント、`manual-entry.yml`、共通実行lockを使い、
起動部分だけをCloudの受付取得へ置き換える。新規Script・シート・サーバー・OAuth
client・scope・共有権限を追加しない。ここにある実装は、本番反映・配備・起動設定・
金融処理の承認を代替しない。既定では起動しない。

`apps-script/manual-entry`は既存backend、`apps-script/manual-identity`は既存の家族用
本人確認Scriptに対応する。後者のファイルを追加しても、新しいGoogle資産を作らない。
従来のGoogle本人認証・許可された家族2名・audienceと有効期限の検証を維持する。
個人メールを公開コードに埋めず、既存の固定ownerを`MANUAL_OWNER_EMAIL`へ移す。
owner変更や家族許可範囲の変更を認める設定ではない。

## 別途承認後の既存環境の切替

1. この変更を main に反映し、CI が成功した SHA を既存の `KAKEIBO_VALIDATED_MAIN_SHA` に設定する。既存の production 設定、Sheets / Drive のサービスアカウント権限を確認する。
2. 既存2プロジェクトのコード・manifest・デプロイ・設定・受付・会計・復元手段を固定する。Gitの旧owner専用UIより、現行の家族認証を優先する。既存カテゴリScript等と貼り合わせない。
3. 両Scriptの`MANUAL_OWNER_EMAIL`に旧コードで固定されていた同じownerを設定し、既存2名の許可設定と照合する。backendの`MANUAL_SPREADSHEET_ID`、両者の家族設定、既存audience、本人確認Scriptのbackend URLは保持する。秘密値を出力しない。
4. backendの`MANUAL_CLOUD_QUEUE_ENABLED`をfalseのまま必要な差分のみ配置し、既存デプロイの版を更新する。backendのowner実行、家族用Scriptのアクセス者実行と既存アクセス範囲を維持する。URL・project・scope・共有・既存監査設定を変えない。認証処理の失敗は固定エラーへ置き換え、秘密値やGoogle例外本文を出さない。受付シートは作り直さない。manifestが既存配備と一致する場合は再配備しない。
5. `KAKEIBO_MANUAL_QUEUE_MODE=preview`で受付件数・旧状態の除外・起動境界を読み取り専用で検証する。これは本番の新規記帳検証ではない。`apply`入力を送っても、この設定では書込み前に拒否する。会計・受付・原本・他の永続状態が不変であることを独立確認する。旧トークンは失効を確認し、Googleの旧propertyも値を再掲せず除去する。
6. 起動・金融処理の承認後にだけCloud設定を`apply`、backendの受付をtrueへ切り替える。新規受付から記帳・取消・同じ画面の結果まで、本人と妻それぞれの認証を確認する。新たな実記帳試験は別途金融承認に従い、合成テストを実機完了と扱わない。

Apps Script のコードを更新した場合はウェブアプリのデプロイ版も更新する。新しい main が検証 SHA と異なる間はワーカーのジョブが起動しない。既存の台帳処理と同じ production concurrency group を共有するため、受付はすぐでも反映には時間がかかることがある。

新規受付は同じ6列の台帳へ`queued`で保存する。旧`dispatching`、`dispatch_failed`、
`running`、`error`、結果不明の受付はCloud巡回で採用しない。旧UUIDを新規UUIDへ
付け替えず、履歴を上書きしない。新しい受付だけを既存writerへ渡し、claim以後の
応答不明は次回巡回で再送しない。取消も従来の固定IDと`void`を維持する。
旧結果不明の受付を、新しい取消UUIDから採用して処理することも禁止し、先に照合する。

Cloudは5分間隔の起動予定で、共有lockやGitHub側の遅延があれば待つ。最長5分の保証ではない。
一度に10件までとし、残りの未claim受付は次回へ残す。未知・不一致を集約や部分成功で隠さない。
公開repoの標準runnerを利用する前提で、追加のサーバーを作らない。
[GitHubの標準runnerの利用条件](https://docs.github.com/en/actions/concepts/billing-and-usage)も確認する。

Cloud設定が未設定/offならjobは起動せず、previewではreadonlyクライアントしか使わない。
入力・UUIDは公開workflow引数やrun名へ渡さず、台帳内に保持する。表示・ログは件数と
固定のエラーだけとし、Googleの例外本文・ID token・credential・入力内容を出さない。

切替の退避には旧PAT値を含めず、失効済みという事実と指紋だけを残す。問題発生時は
新規受付とCloud applyを停止して入力・旧attempt・新queued履歴を保持する。
旧PAT方式への復帰、処理中UUIDの再送、別UUIDでの再入力をrollbackとしない。
