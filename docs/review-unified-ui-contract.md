# 同じ確認タブの用途別接続

2026-11-30、本人が「同じ確認タブの拡張案で進める」と明示承認。
対象は既存98列・下書き・登録1チェックを保持した右側14項目追加の実装方針。
本番配備、実データ移行、金融write、削除、認証権限追加は含まない。

## 列と入力保持

1行1案件・確認1タブを維持。最初の98列を並べ替えたり別用途へ転用したりしない。
一般行はCUにACCOUNTING_POSTを付けるだけで、登録snapshotは従来と同一。
既存メモ・入力・UUID・受付履歴は保持する。G103/H301の既存環境を変更しない。

| 追加列 | 内容 |
|---|---|
| CU | 処理目的（固定） |
| CV–CZ | 日付、店舗・施設、実支払額・変更後金額、カテゴリ、支払方法 |
| DA–DD | 既存取引ID、変更前・比較対象、商品名・補足の修正、対応の選択 |
| DE–DH | PDF対象ページ、区切り・結合、種類・privacy判断、保留・対象外理由 |

`Purposes.gs`のupgrade plan/request builderは右側14列の追加・初期値・表示設定だけを作る。
既存行順・入力を含む最初の98列のdigestと独立readbackを要求する。
計画作成はread-only。別途承認後だけ呼ぶ管理用`receiptReviewUpgradeUnified`を追加した。
既存ScriptLock内でbackend/登録OFF・STOPなし・処理中/UNKNOWN受付なしを確認し、
既存catalog/request/UIの対応と第一98列の入力・数式・書式・入力規則・注記・保護を固定する。
同じbookへの列追加を1回実行し、RESTによる独立読戻しで元98列と履歴の完全保持を確認する。
実行中markerを先にSTOPへ保存し、応答不明・競合・読戻し差異ではSTOPを残して再送しない。
自分の操作が完全検証された場合だけそのmarkerを終了し、登録はOFFのまま保持する。
対象Script/book・受付停止・全量退避を確定する前に本番へ適用しない。現時点は合成検証のみ。

## 同じowner、異なるnative目的

case catalogとrequest ledgerは既存の`_receipt_cases` / `_receipt_requests`を共用する。
native key / snapshot / purposeを固定し、行番号や新しいreceipt風IDで対象を作り直さない。
原本版が未確認、旧nativeがpending、またはLEGACY_UNMAPPED_HOLDは表示専用。
原本リンクを残すことは原本bytes/versionの検証や記帳許可の代替ではない。

| 用途 | 再利用と現在の接続 |
|---|---|
| 一般・移行可能な旧receipt | 従来の98列、item validator、hosted ownerと既存NativeReceiptWriter。金融applyはhard OFF |
| 医療 | ReceiptConfirmationの完全手入力parser / planner。保存候補を入力へ採用せず、外部AI呼出しなし |
| 既存取引修正 | DailyCorrectionsの固定ID・before/after・カテゴリvalidatorをread-only previewとして共用 |
| 金銭照合 | MoneyReviewsの既存検証をpreviewで共用。通知の記帳化、金額・容量・リンク先の迂回を拒否 |
| PDF | 既存RegistryStoreのpage/Unitを一意参照。Drive版とnative認証接続が未確認なので保留。構造を金融権限へ昇格させない |
| 未対応旧receipt | 移行preflightの原本参照・判断・候補有無・履歴をrawのまま表示専用保持。AI再解析や候補の推測なし |

2026-12-01の本人承認により、候補未回収でも原本・旧行の対応が確認されたものは
`prepare_manual`で完全手入力の下書きを作れる。既存の商品8枠は空欄で開始し、
右側の既存日付・店舗・実支払額・支払方法・種別を使う。旧値は未検証の旧解析値と
明示し、訂正後の値と混同しない。DGは「種類・privacy判断」に一般化する。
旧解析hash・本人判断・候補探索・全旧行はimmutable native snapshotへ保持し、
新しい登録snapshotと分離する。完全手入力の一般/医療はいずれもAIを呼ばない。
原本対応不明・既存所有権・pending/UNKNOWN・恒久フェンスは従来の表示専用を維持する。

手入力の登録は同じcatalog/request/ScriptLockを共用し、backendで原本bytes/version、
旧行・本人判断・現在カテゴリを再読取する。商品別の合計・税/値引き配賦は既存の
item validator、会計計画はReceiptConfirmationを再利用する。医療は現在の医療カテゴリに
限定し、既知医療の一般化を拒否する。登録/claim/結果不明は既存の再送禁止フェンスを保持。
金融applyは未接続・OFFで、結果は同じ行に「検証済み・未記帳」または保留を返す。
専用シート・Driveファイル・登録経路は追加しない。本番配備/実移行は未実施。

新しいpurpose ownerは既存Google receipt-ownerのrequestsに参照と状態だけを保存する。
nativeの会計/原本所有権は元の各native状態に残し、別ストア・新サーバー・認証基盤を作らない。
設置前と登録前後にnative正本を読み、Medicalはキャッシュされたstoreを再利用せず再読取りする。
保存解析等の数値表現を変えないよう、native evidenceは元表現のJSON文字列とdigestで保持する。

本番factoryのnative servicesは既存bindingとreadonly clientから遅延生成し、無関係な
正常案件の表示のために他用途のストアを走査しない。現在のnative用途接続は検証専用で、
会計・metadata authorityの適用は未接続。金融flagだけで未記帳要求を再実行しない。
旧日常画面の受付停止や既存financial authorityの移植は本変更の一部として実行していない。

## 登録、結果不明、旧経路

登録1回のsnapshotを同じScriptLockで保存し、backendでnative正本・入力を再検証して、
同じ行へ未記帳/未反映・保留を返す。入力不備だけは元snapshotのまま次のUUIDを発行でき、
前回結果と編集中の値を保持する。native更新・pending・UNKNOWNはその例外にしない。
unknownは件数nullの「結果不明・照合待ち」を表示し、Googleのstartedフェンスを残す。
処理中表示も「照合待ち」とし、旧nativeの金融効果を0件や未記帳と断定しない。

新規AI予約より先に既存のreceipt/import IDを確認し、未移行の旧所有権を新UUIDへ移さない。
旧manifestのnew/heldを送信許可として利用しない。既存の確定保存解析だけを再利用する。
統合ownerが保持する原本は旧reimportのAIや旧confirmationのwriterへ戻さない。
旧CORE経路の完全廃止・要確認シート削除はまだ行わず、依存参照と証跡を維持する。

独立合成検証は実Script受信コード・既存native validator・Google store実装を使う。
本番の配備、実iPhone、PC-OFFの定期運用、native金融接続、削除後検証の証明ではない。

## 原本手入力8商品と外税の検証

一般（非医療）の原本手入力で商品8枠が埋まる場合、既存の入力メモに
`原本の外税：税抜1003円／税率8%／税額80円／税込1083円。` のように原本の
4数値を明記できる。これは入力者の原本照合の申告であり、AI解析の回収、本人認証、
金融writeの許可ではない。同じ登録1回で凍結されるメモを既存backendが検証する。
8枠すべてが採用した商品・同一カテゴリ・対象指定なしで、税別、税率8%または10%、
商品合計＝税抜、端数切捨て税額、税込＝実支払額が一致する場合だけ外税1明細を
既存の明細検証へ渡す。原本identity・旧判断・重複・UNKNOWNの照合は従来どおり行う。
混合カテゴリ、税の二重入力、複数の税記述、不完全な数値は保留し、差額推定・按分・
商品集約・金券判断は行わない。メモの既存の自由記述は保持する。

シート・列・入力枠・数式・登録経路・Scriptは変更しない。画面の明細合計／差額は
8枠の合計／実支払額との差を引き続き示す。外税を含むbackend検証結果は既存の
同一案件の結果欄に表示する。現在は金融OFFの検証のみであり、記帳完了ではない。
この処理コードのmain反映・有効化は固定headの別承認後とする。
