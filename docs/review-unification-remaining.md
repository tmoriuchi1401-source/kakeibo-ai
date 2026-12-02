# 統合確認の残工程（2026-12-02）

既存の同じ確認タブ・owner・ScriptLockとnative validatorを再利用する接続準備。
[architecture-contract.md](architecture-contract.md)と既存の承認境界は維持する。
固定された限定writeは通常運用・他案件の金融承認ではない。
私的な会計・原本・移行証跡はGit/PR/CIへ含めず、独立した非公開監査に保持する。

## 既存native PDFの接続準備

同じowner/case/request/ScriptLockを再利用し、`PDFReviews`が既存registryと
Googleのchecksum・版・所有者・保存場所を読み取る。SourceRefからDrive版を
作り出さない。通常inboxと旧PDF inboxを混同せず、read-only ownership openerを使う。
通常のwritable Contextとそのinbox/privacy/authority guardは変更しない。

固定原本版とnative snapshotが一致する場合に限り、既存のPDF構造・種類purposeを
同じ登録snapshotから検証できる。構造はページ全件を順序どおり一度ずつ含む
区切りだけを受け付ける。種類判断は自動/既存の医療・給与判定を一般化しない。
これらは検証専用で、native authorityの更新、AI送信、金融write、原本操作を行わない。
旧Cloud proofをowner自己申告へ置き換えない。

原本のGoogle所有者が既存登録guardのowner bindingと異なる場合は、
既存Scriptはそのままでは登録を拒否する。過去の所有者の変更を立証せずに
「原本が変わった」と断定せず、所有者対応未確認の表示専用保留とする。
所有者変更・guard迂回・実移行はしない。登録接続前に既存の共有構成を照合する。

現在の8商品枠を超えるUnitは全件編集できない。総額1明細化、取引分割、
未表示商品の自動採用はしない。既存112列を維持した拡張にも事前のUI承認を要する。
承認前にUIを拡張しない。Unitの商品編集・native記帳接続は未完了として保持する。

## 残工程と削除条件

旧待機案件の原文・8入力・本人判断を保持する。
表示専用の候補catalogを作っただけでは移行完了としない。
PDF、金銭照合、既存取引修正、通常登録のnative適用まで接続を確認してから、
旧受付・旧処理の実効参照を廃止する。review_apply/review_refresh全体の削除は、
receipt以外の機能が残っているため行わない。

原本、会計、受付履歴、UNKNOWN、監査証跡、永続状態は保持する。
カテゴリ操作は新旧支出のナビゲーション数式から参照されており削除対象ではない。
外部Script、Properties、trigger、外部数式・リンクの参照閉包と復元手段は未完了。
削除候補の確定、別承認、実削除、削除後独立検証を終えるまでGoalは未完了。
本変更には本番配備、実データ移行、金融接続の有効化、資産削除を含めない。

## 合成検証と実運用との差

実Script受信コードの登録→claim→backend検証→結果表示を、既存RegistryStoreと
合成Google transportで通す。原本版/checksum/所有者の変更、metadata readの応答不明、
全ページの欠落・重複・順序不一致でfail-closedにする。UNKNOWNは再claimしない。
metadata成功後もregistry、authority、会計、親ledgerが変化しないことを照合する。
本番では別途、共有・source/Unit/purpose・現行版・入力・既存受付を照合し、
承認された固定移行と接続、iPhone実機、定期運用、廃止・削除後読戻しを要する。
