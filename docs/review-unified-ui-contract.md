# 同じ確認タブの用途別接続

2026-12-02の本人承認により、現在の画面は**A列に項目、B列以降に1列1案件**とする。
共通情報・登録1チェック・用途別項目を上部、商品01〜40をその下に置く。
以下の98/112列、CU–DH、E/F/G等は、履歴とbackend互換性を保つ**旧logical codecの座標**であり、
新画面の物理セル位置ではない。変換は`receipt_review_layout.py`/`Columns.gs`/`ColumnPorts.gs`で行う。
旧UIを別タブへ残したり、新規の登録・金融経路を作ったりしない。詳細は
[UI仕様10.9](iphone-receipt-review-mvp-spec.md#109-縦型1列1案件への変更承認2026-12-02)。

以下の旧座標・8枠実装の説明は移行前の契約記録であり、物理配置は上記の縦型仕様が優先する。
2026-11-30、本人が「同じ確認タブの拡張案で進める」と明示承認。
対象は既存98列・下書き・登録1チェックを保持した右側14項目追加の実装方針。
本番配備、実データ移行、金融write、削除、認証権限追加は含まない。

## 列と入力保持

1列1案件・確認1タブを維持。旧logical fieldを別用途へ転用せず、物理表示だけを変換する。
一般行の既存purposeと各logical fieldを保持する。旧8枠の登録snapshotは不変で、
新規の40枠登録だけを同じvalidatorへ渡す。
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

## 未登録旧2案件の証拠付き参照更新

原本のbytes hash・保存場所・所有者が一致し、本人も原本の変更なしと確認したが、
Drive版と旧画面の生成表示が保存時から変わった場合も、通常登録の厳密なguardは維持する。
別承認の固定recordを既存owner設定へ一時導入し、既存GitHub Cloudのreceipt metadata経路で
登録/backend OFF・金融OFFのまま限定照合する。原本や旧runを変更・再送せず、親ledgerも更新しない。

対象は保存候補未回収の未登録draft2件だけ。同じ案件ID・原本ID/hash・UUID・privacy分類、
日付/店舗等の下書き、カテゴリ、全入力を保つ。版は固定した新しい実版に限る。
旧会計行では比較リンク表示H、提案J、旧総額記帳を拒否した結果Qのみ再照合できる。
Qの既存結果は空欄に限り、更新先も空欄か現行の総額記帳拒否文のみ。L:Pの本人判断・
メモ、原本、レシート/取込/支出、その他の値は変更できない。

変更前のcase原文・入力・native requests・planを、既存receipt storeの追記履歴へ永続保存し、
startedを先に記録する。既存Hosted 1ファイルのowner専用関数がScriptLockを取り、
保存済みarchiveの実hashを読戻してから現在のcatalog参照とUIの機械列だけを更新する。
受付履歴、UUID、商品入力、メモ、数式、書式、トリガー、認証権限は維持する。
backendの原本・所有権・PDF・会計7表・入力検証と最終読戻し後に、自身のSTOPだけを終了する。
既存STOP/UNKNOWN/恒久フェンスは解除しない。応答不明・部分反映はstarted/STOPを残して停止し、
同じrecordを再実行しない。通常の参照差分を自動承認する機能ではない。

新規Sheet、Driveファイル、workflow、サーバー、認証基盤は作らない。別承認の対象は
処理コードmain/SHA、Hosted配備、固定recordによる現在参照の更新、既存設定の一時導入と
片付け・接続再開。金融write、原本操作、資産削除は含まない。合成成功を本番完了としない。

同日同額の既存支出がある場合、従来のnative重複判定を再利用して保留し、UUIDを
自動再発行しない。本人が既存PayPay支出と同じ買い物と明示確認した場合だけ、
固定recordへ既存支出13列・取込12列と本人判断を追加保存できる。現在の行がその原文と
完全一致し、日付・金額・店舗・支払方法も一致するときに既存のlinked plannerを使う。
既に別レシートへ紐付いた支出、結果不明、行や入力の変更は拒否する。新しい支出行は
作らず、既存支出の金額・カテゴリも変更しない。実際の会計表への関連付け反映は金融writeの別承認後。

既存G結果欄だけに、登録時入力の結果であること、重複候補の保留理由、本人確認した
既存支出との同一性と追加支出なし・未反映を日本語で表示する。入力欄や操作は増やさない。
更新前のG数式も固定recordに保持し、HostedのScriptLock内で対象2行だけ更新・読戻しする。
recordはhash確認付き・展開サイズ制限付きで圧縮し、既存owner Secretのサイズ内に収める。
新しいSecretやDrive保管ファイルは追加しない。展開後の原文は既存native履歴へ保持する。


## 縦型adapterと切替の検証境界（2026-12-02）

`receipt_review_layout.py`は400 logical fieldsを444表示行へ変換する。旧112位置は保持し、
追加32枠だけを末尾へ置く。商品IDは既存候補IDまたは固定case IDとslotから一意に導出し、
列位置・再読込みを理由にUUIDや商品IDを発行し直さない。
同じケースの全40枠を登録snapshotへ含め、除外・未使用も保持する。
上部の確認内容は日本語で表示し、adapter内で既存purposeコードへ戻す。
内部コードを入力欄へ露出させず、数式とbackendのpurpose照合は維持する。

登録行は11、上部4行（案件ID・種別・日付・店舗）とA列を固定する。医療/PDF/修正/照合項目は最初の商品見出しより上。
商品09–16/17–24/25–32/33–40のグループは全案件共通であり、他案件の入力を隠す自動再折畳みは行わない。
旧8枠の個別照合boolは隠し行へ保持し、操作チェックを増やさない。

新規intakeは空列挿入・metadata・初期値・catalogを同じbatchに入れる。
既存セルの部分更新はmetadata IDへのdata-filter updateとnullによる非対象セル保持を用いる。
生成数式だけをUSER_ENTERED、入力値はRAWで送る。数式の参照はCOLUMN()に従う。
列の追加/移動、固定ID/UUID/原本/ラベル/重複/欠落、入力規則、登録と結果の対応を読み直す。
metadata単独を認証や原本所有権の証拠へ昇格させない。

`receipt_review_column_cutover.py`は、既存のreview-only親子起動、共通Actions lock、
owner OAuth、同じScriptのScriptLockを使う非金融の切替operatorを提供する。
既存nativeファイルの追記履歴へ、全writable CellData・寸法・保護・旧式の数式を
同値セルの連続区間とサイズ制限付きgzipで保存する。既存の1MB上限を変更しない。
新しいDriveファイル、Secret、workflow、会計writerは追加しない。

切替は、全既存案件の原本metadata、会計7表の値/数式、無関係なtab属性・補助履歴を共通lock内で新しく固定し、
同じtabの変換、独立GET読戻し、自身のSTOP終了、既存受付の再開、最終読戻しの順とする。
正常なカード等の完了で古くなる会計全体のdigestを事前承認recordへ固定しない。
UIの入力・catalog・受付履歴は別に固定し、その変更は切替前に停止する。
応答不明はnativeの未完了intentを残し、同じrecordを再実行しない。親ledgerのpendingは作らない。
過去の完了結果が保存済みのmetadata版差を含んでも、旧source参照・snapshot・履歴を更新しない。
UI保存のための前後照合を、新しい登録・版変更・金融権限の承認へ流用しない。

ScriptLockは所有者のSheets直接編集を止めない。実切替には、所有者が短い保守時間中に
対象tabを編集しないことの明示確認を必要とする。二度の事前GETや読戻しをCASと呼ばない。
受付停止/再開は既存の管理関数を同じlock内から再利用し、trigger・OAuth・scope・定期設定を変更しない。
実際の同時編集を排除できない場合は本番切替を開始しない。

Python/Scriptの変換、実HTTP receiver、既存validator/writer、親子起動の合成検証は、
Googleの実計算や新UIのiPhone合格とは区別する。実Googleの旧配置はGETで退避し、
既存入力・結果・UUIDの変換と全writable属性の復元計画をローカルで照合した。
本番tabはまだ旧配置。参照解消、別承認、実切替後のGoogle実計算・iPhone検証が残る。
復元も新規入力・受付・追加商品を上書きせず、結果不明時は自動適用しない。

復元の実行も同じ親子起動・owner・ScriptLockで行う。別承認の
`review_column_restore`は、完全に読戻し済みの切替recordだけを指定できる。
開始前に全入力・UUID・catalog・受付履歴を再照合し、旧UIで表せない追加商品や
新しい下書きがあれば、native intentを作る前に停止する。同じtabのwritable属性・
寸法・保護・元の数式を退避から復元し、独立GETで元のsource digestを照合する。
自身の復元STOPだけを終了し、必要なら元の受付を再開する。切替や復元が未完了・
UNKNOWNの場合はこの復元経路へ入れない。旧record・入力snapshot・記帳履歴は保持する。
合成transportでの往復成功は、Google本番での切替・復元実行の承認や成功ではない。

Sheetsのmetadataは列移動に追随する[位置参照](https://developers.google.com/workspace/sheets/api/guides/metadata)として使い、
入力は[data-filter更新](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/batchUpdateByDataFilter)で指定する。
APIによるUI変換はinstallable edit triggerを起動しないが、これは
[Googleのtrigger制約](https://developers.google.com/apps-script/guides/triggers/installable#restrictions)であり、
既存snapshot・UUID・backend検証を省略する根拠にはしない。

### 切替前の認証境界とCloud preview

切替前の原本metadataは、確認tabと同じ既存owner OAuth sessionでGETする。
会計用service accountへ共有されていない過去の表示案件もあり、両認証の可視範囲を
同一と仮定しない。追加scope・共有変更・拒否時の別認証fallbackは行わない。
会計7表・native store・親ledgerは従来のservice account読み取り境界を維持する。

既存workflowの`preview / drive_receipts`は、固定切替設定が選択されている場合だけ、
同じreview-only親子起動・共通lock・owner reader・二度のUI捕捉を使う。
子のCLI modeと親のMANUAL_MODEは一致必須。previewのcontextはread-onlyで、
native intent・退避保存・受付停止・Script切替・登録・金融writeは実行しない。
通常previewへowner credentialを渡す条件は拡張しない。復元はpreview対象外。
preview成功後もapply直前に全証拠を取り直し、結果不明の旧runを再送しない。
Google実計算・移行後の独立検証・iPhone合格はapply後に別途必要である。
