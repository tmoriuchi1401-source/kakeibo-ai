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

2026-12-02、本人が同じ確認タブの1列1案件・40商品への変更について実装・検証を承認した。
A列は項目、B列以降は案件、共通操作・用途別項目を商品より上へ置く。
既存のlogical codecをpresentation adapterで変換し、旧8枠のfrozen snapshotは変えない。
商品上限はreceipt_review_layout.MAX_ITEMSと生成Script manifestで一元管理する。
41商品以上は欠落・集約・部分記帳を行わず保留する。
PDF Unitの商品編集・native記帳接続はなお未完了。UI容量の拡張を接続完了と混同しない。

列移動後の入力・数式更新は、固定case IDと列に付随する既存Sheets developer metadataを
照合して行う。metadataは位置指定であり認可ではない。case/source/item/UUID/snapshotの
独立検証を維持する。GridRangeしか使えない入力規則更新も全案件の独立読戻しを要し、
不明・競合時はSTOPを保持する。数値列座標を恒久IDとして保存しない。

旧UIの全CellData、入力、メモ、chip、入力規則、寸法、保護、グループを退避する純粋な
移行・復元計画を実装した。未対応オブジェクト、孤立入力、未分類formulaは停止する。
復元は新しい入力・登録・追加商品・履歴の変化を上書きしない。
退避からの復元にも同じ親子・owner/ScriptLockの実行経路を用意し、独立GETで
元の全writable属性・寸法・保護・履歴を照合する。完全成功した切替だけが別承認の
復元対象であり、未完了・UNKNOWNの解除や旧runの再送として使わない。
本番cutoverの実行配線は、既存review-only親子起動・共通lock・owner/ScriptLockを再利用して実装した。
既存nativeファイルへのサイズ制限付き退避、受付の一時停止、同じtabの変換、独立読戻し、
自身のSTOP終了、受付再開を合成transportで通す。親ledgerや会計writerを呼ばない。
未完了intentがあればreceipt ownerは再試行を拒否し、無関係な11系統の親pendingを作らない。
所有者の直接編集はlockで排除できないため、実切替には短い保守時間の編集停止確認が必要。
正常な定期処理の状態更新は共通lock内の新しい証拠で照合し、長時間停止させない。
参照先の移行、Google実計算、新UIのiPhone実機は別途必要。
本番反映・配備・実データ移行の承認は今回のUI承認に含まれない。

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
