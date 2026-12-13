# 通常接続・旧経路の廃止（開発中、未配備）

PR243の固定原本・非金融移行を通常の記帳権限へ拡大しない。移行完了の実証と、
通常接続の開発・本番承認を分ける。既存の確認タブ、40商品、登録1回、OAuth、
GitHub Cloudの共通lock、native validator/writerを引き継ぐ。

通常接続は金融flagの変更だけでは完成しない。旧2件のreview_only_planが通常inboxを
歴史folderへ固定している。本差分では、hosted owner設置済みの通常scanが旧医療apply、
旧UIの入力読込み・種類回答によるrouting、render、設定更新、旧archiveを呼ばないようにする。
現在の本番には未反映で、review_only_plan設置中の空scanと旧環境だけの経路は変更しない。
通常scanは既存bindingと親の一時planを必須とし、欠落・STOP・UNKNOWN・金融ONは停止する。
新規一般の親子planと、医療/不明の既存native質問を保持し、AI許可や金融権限を発行しない。
旧plan/UUID/入力/結果を失わず退役させ、実際の親子起動の入口を統合側へ切り替える必要がある。
旧待機6件とPDFを表示したことは、native判断反映や金融接続の完成を意味しない。

固定原本planのnative snapshotは移行許可の証拠として不変に保持する。一方、正当な
native判断・記帳の後には事業状態のsnapshotが変わる。正常な変化のたびに原本planや
OAuthを変更したり、旧snapshotを再適用したりしない。原本metadataの観測と、操作対象の
native freshness/金融権限を分離し、両方を独立検証する。

`receipt_native_source_observer.py`はそのための未接続の読み取り部品である。受信JSONを
witnessと扱わず、既存ReceiptConfirmation/ReimportStore/RegistryStoreの実readerから
固定native keyと現在のsnapshotを読み直す。SourceID/hash/versionを含むsource digestは
既設planと完全一致するものだけを受け付け、owner OAuth/SA両方のmetadataと権限を照合する。
医療は本人所有の既設bindingだけとし、結果は常にAI・金融・原本操作の権限なしとする。
新たな認証・永続store・writer・一般共有ファイルの受付は提供しない。

移行用の既存`SharedSourceBindings.verify`とそのsnapshot制限は変更しない。
この部品だけを本番のfactoryへ接続しない。既存の登録snapshot/UUID・Root requestの
所有権・native current digest・金融実行権限・既存writer intent/readbackの検証を伴う
接続差分と、実起動構成での検証をまとめてから本番承認を求める。

実行入口を使う合成回帰では、旧医療の確定選択を残したまま金融write/旧画面操作0、
一般の親子plan、医療/不明のnative質問、境界欠落時のGoogle呼出し前停止を確認する。
新しい通常scanが作った医療/種類不明のnative質問だけを、同じ親attemptの一時planから
既存ownerへ渡す。`receipt_scan_questions`は全対象のnative key/snapshot、現在のinbox、
原本ID/hash/version、既存会計/歴史/PDF所有権、金融OFFを最初の受付前に検証する。
旧入力・旧質問を採用せず、既存UUIDがあれば保持する。既存のstarted→intake→draft、
登録→native validator→同じ結果の経路を再利用し、応答不明はstartedで停止する。
複数案件には既存の読取り間隔制御を使う。追加Script・認証・永続store・writerは作らない。
既設review_only_plan中の本番にはこの経路を有効化しない。通常scanの接続差分は未配備で、
旧plan退役、実起動の受入れ、native判断の適用、全用途の入口接続は別に残る。
この差分だけで旧UIを削除しない。

通常inbox切替の準備として、`receipt_normal_scope`と既存Scriptの原本検証に
歴史scopeの読取りと`receipt_normal_cutover`の固定切替操作を追加した。本番は未配備・未実行。
別承認の切替操作が同じnative storeへ旧plan・完了済み要求・旧新bindingと
独立読戻しを保存した場合だけ、通常受付は現在inboxを用い、旧planと完全一致する
原本は歴史folderを保持する。owner/Script/deployment/確認bookは変更せず、folderだけを区別する。
完了要求本体は既存requestsに保持する。Pythonの固定JSONを既存の上限付き圧縮退避で保存し、
Scriptでは数値の再シリアライズに頼らず固定JSONのhashと現在の要求を照合する。
元の要求・検証結果は不変。別承認の既存金融処理が追加する型検証済みposting intentは別履歴として扱い、
この退避自体は金融権限を発行しない。未完了intentは既存のUNKNOWN/再送禁止で停止する。
旧request/UUID/結果を再発行せず、原本ID/hash/version/privacyの変更、保存した要求の改変、
未完了の切替、旧planの残存、金融ONは停止する。古いSecretのreview_only_planも
通常scanへ暗黙採用せず拒否する。既設9原本の固定条件は変更しない。
Pythonのowner/factoryが使うfolder resolverと、実Scriptの既存登録状態読戻しを合成検証する。
切替操作は、既存のREADONLY親・共通Actions lockと同じ子を用い、Google永続記録を
started→switched→verified→completeへ進める。ScriptLock内で受付/backendを停止し専用STOPを保持、
folderだけを変更し、UI/会計/原本metadataと別RPCによる受信設定の読戻し後に再開する。
Scriptの他プロパティは実行直前のdigestを保持し、停止・変更・再開中の差分で停止する。
既存のSheets読取り間隔制御を用い、各Script変更前に読取りquotaの時間窓を空ける。
429を理由に変更操作を再送しない。待機後も親・原本・入力・状態の固定条件を繰り返し検証する。
予定された別系統の会計進捗を承認待ちの全期間固定せず、共通lock内で取得した最新の会計を前後照合する。
未完了・応答不明では自動再送・復元・フェンス解除をしない。本人の編集停止が成立する保守時間を必要とし、
警告やScriptLockだけで人の編集を排他できるとは扱わない。画面や原本は変更しない。
通常実行・定期runでは一時設定が切替を選択しない。設定欠落・別operator/金融設定との混在、
親権限の欠落は通常scan/AIへのfallbackと金融親の開始を拒否する。

本番適用には、新しい固定head・CI・既存Reviewソースの必要差分配備・独立読戻し・
旧新binding/原本scope/全41案件の固定証拠・編集停止条件と別承認が必要。
Cloudの通常inbox Secretと候補IDが一致することをpreviewで確認し、applyでも同じ検証を繰り返す。
完了後は既存のGitHub受信bindingを同じIDの新folderへ合わせ、owner Secretの旧review_only_planと
一時review_normal_cutoverだけを除く。OAuth/client/scope/共有権限を変更しない。
これらGitHub設定の更新は本コードから自動送信しない。設定が残る間は通常scanを安全に停止し、
切替を自動再実行しない。この残設定の削除も固定手順として同じ本番承認案に含める。
全用途の実入口、native判断適用と
実Google登録/結果表示・実定期・iPhone受入れは別に残る。旧シートの削除許可にはならない。
旧原本2案件は既存のposting completeと現在会計の全12工程を固定ID・値・数式で
独立読戻しし、記帳済みであることを再確認した。この2案件を再記帳せず、追加の
列UI用金融経路の開発対象にしない。保存された8商品snapshot・UUID・結果を保持する。
家族用の本人/妻の手入力・取消と30履歴の再開条件は、この旧原本2案件とは別である。

共有親のreceipt専用差分は、固定5ブロックを逆変換して承認済みmain244
`62fe781968be72ec2f54fc3618d7a691e2c452f1`の親ファイル全体へ戻す検証を行う。
銀行/cardの契約に認識させる候補SHA追加もDraft差分に含むが、過去の業務記録・
署名・コードdescriptor・銀行の分岐/schedule/権限・本番許可は変更しない。
宣言ブロック内外の銀行分岐やcredential条件の変更は、固定比較と従来のAST検証で拒否する。

通常PDFの子処理は既存のpage/Unit engineを保ち、表示対象だけを
`UnifiedPDFProjection`へ渡す。旧PDF SheetのProjection・snapshot・確認リンクを呼ばず、
native処理後に現在のregistryから同じ構造/種類/Unitのcaseを作る。親planの原本
ID/hash/version、現在のinbox/owner、native registry/全page、Rootと会計の所有権、
金融OFFを検証し、既存intake/validator/結果数式を再利用する。
金融OFFで待つだけの正常Unitは人の確認案件にしない。旧UIへ投影済み、または
旧確認済みで統合側に対応がないUnitは自動採用せず保持する。応答不明のintentは停止する。
既存UUID/入力/結果を保ち、新規表示は既存の2案件上限と読取り間隔を使う。
完了済み列や旧画面をここで消さず、画面整理は記帳処理と分離した別工程に残す。
この接続は未配備。旧plan退役、native判断の適用、全用途の
入口切替とGoogle実受入れが揃うまでは、通常運用復旧や旧資産の削除完了とは扱わない。

新案件・登録後の警告例外は既存`receiptColumnEditable_`から生成し、同じ管理descriptionの
warningOnlyルール1件がある場合だけ`unprotectedRanges`を更新する。新しいルール・権限を
作らず、他ルール、warningOnly、ID、説明、editorを保持する。新案件追加の既存装飾後と、
登録要求の永続保存・独立読戻し後にだけ実行し、全入力と固定案件対応、要求、ルールを再読戻しする。
登録済み・保留・容量超過には編集例外を付けない。Googleの空配列省略も同じ空maskとして扱う。
これは承認済み警告の維持であり、新規UI項目・配置・登録方法を追加しない。
警告は人の列移動の排他や金融権限ではなく、GridRange競合による警告位置の不一致も検出対象とする。
警告更新の失敗・応答消失は値を含まない診断だけを残し、受付の再送、記帳やCOREの停止、
STOP解除を行わない。同じ実行中の警告再送も行わない。将来の実案件の警告操作性とiPhone受入れは
未完了であり、この合成検証を案件列自動削除の安全性の証明に使わない。本番には未配備。

PDFの商品構造を既存validatorへ渡す際は、`receipt_registered_pdf`が実際のowner RPC、
同じ固定Script/book/folder binding、Rootの同じ登録requestと凍結snapshot、現在のnative Unit、
原本metadataを照合する。既存`ConfirmedItems`へ入力検証の証拠を変換し、疑似OIDC、Cloud Runの
MAC、AI許可、金融grantは生成しない。本人が「原本と全商品を確認」を選び登録した場合だけ、
既存validatorの限定された商品構造確認を満たす。その他のnative保留条件、数量/追加/除外の
未対応保留、医療privacyは維持する。検証済みの同じ登録を読取り観測する場合も再claimしない。
この登録validatorだけではnative state/authority/金融writeは0で、記帳接続の完成を意味しない。

## PDF Unitの限定記帳接続（固定金融設定未導入・未有効化）

`receipt_pdf_posting`は、別途明示承認された1つのPDF Unitを既存の金融親attempt、
既存owner RPCとScriptLock、native RegistryStoreのCAS、PageIntakeとmaterializerへ接続する。
新しいwriter、認証、Sheet、Cloud基盤、OIDC/MAC発行器は追加しない。既存owner Secretに
固定した`review_pdf_posting`がない通常・定期実行はこの経路へ入らない。この設定は未導入である。
旧2案件に対する金融承認をPDFへ流用しない。

固定対象は1案件のcase/source/nativeRef/商品ID/登録UUID/凍結入力/既存の未記帳結果、
予定明細のdigest・件数・合計、既設9原本planとregistry、受信Script/deployment/確認book/folder/ownerの
接続digest、承認理由と有効期間である。会計bookと確認book、歴史原本folderと現在の受付folderを
同一と仮定しない。別の既存受信設定へ変わった場合も固定承認対象が変わるため停止する。
無関係な正常定期処理によるRoot全体や会計全体の更新を承認recordへ固定しない。
既存の共通Actions lock内で最新の全会計7表・値・数式・表構造とnative registryを読み直し、
同じ対象と予定内容が一致する場合だけ新しい実行時planに固定する。原本planの再適用はしない。

Google上の実支払額入力、商品合計、差額0と正確な生成式をowner RPCでも照合する。
空欄の支払額、privacy未確定、医療・給与、native保留、既存claim、既存確認、入力不一致、
上限超過は記帳へ進めない。全商品は既存native codec/validatorの制約内で処理し、
未対応の数量・追加・除外は保留する。Rootの通常金融flagはOFFのままとする。

Rootの旧登録request/resultを保持したまま、同じUUIDに限定金融intentを追加する。
その保存・独立読戻し後にだけ同じowner RPCで「記帳照合中」へ遷移し、再claim/rearmしない。
各append前にprivate金融親、期限、原本metadata・既存共有権限、同じ凍結入力、
Root intent、全registry、既存の会計prefixを再確認する。native intentも同じUUIDを用いる。
金融7表の読戻しで予定明細以外の差分がない場合だけnative完了・同じ確認タブへの結果表示を行う。
旧未記帳の検証結果は上書きせず、記帳intent内に結果を追記する。

応答不明、部分反映、CAS不一致、予期しない会計差分はRoot/native/金融親の停止を保持する。
既存の通常・旧手動PDF recoverからこの未完了intentを自動完了させない。再送・穴埋め禁止。
結果表示の応答不明でも旧登録UUIDを再送しない。原本bytes取得・AI・原本操作は0である。

合成検証は実際の親の一時scan生成・子引数/設定の受渡しと認証情報除外、owner HTTP codec、
実Script、native CAS、既存materializer、7表読戻し、結果表示を通す。実Google記帳の証拠とは扱わない。
PR244の固定headは別承認でmain反映・既存Hosted配備v15・独立読戻しまで完了した。
固定金融設定の導入と金融writeはその承認に含めず、未有効化のままとする。

PR243の実Google読戻しで確認した、支払額未入力の差額数式のeffectiveValue省略も回帰対象とする。
同じPDF案件の空の支払入力と、承認済み配置から生成される正確な差額式だけを空文字として読む。
別の数式、実際の計算エラー、欠落した数値合計・結果、入力0円を空欄として扱わない。
これは非金融intake照合の読み取り修正であり、UNKNOWN解除や金融再送を許可しない。

未完了：旧planの退役、通常inboxと統合受付の起動接続、native判断/金融適用、通常取引の修正開始導線、
PDFのpurpose別適用、旧UI/受付/処理経路の廃止と参照閉鎖、資産削除、iPhone実機、実定期成功。
登録チェックを入れただけで権限を生成せず、金融write・原本操作・削除は既存承認境界を維持する。

既存取引修正のbackend入口は`HostedReceiptPipeline.correction_target/start_correction`へ接続した。
既存DailyCorrectionsの固定支出ID・現在行・カテゴリsnapshotを選択前後と受付前後に照合し、
同じ統合確認の案件列、登録、native validator、結果表示を用いる。旧queued/pending要求は採用しない。
同じnative snapshotの再選択は既存案件へ戻すだけで入力・UUIDを上書きせず、nativeが変わった
既存案件は自動更新しない。金融OFF・既存のCloud親・共通lockを必要とし、旧plan中や金融ONは拒否する。
このbackend APIを呼ぶ対象選択UI・本番入口は未接続。既出の履歴側選択案は回答待ちを維持し、
画面を先行変更しない。native修正適用、同じ支出を再び修正する際の新しいnative revisionとの
受付履歴接続、実Google/iPhone受入れも残る。現段階を全用途接続の完了としない。

金銭照合のbackendは`money_target/start_money`から、既存MoneyReviewsのpreview validatorで
実際に適格な選択肢だけを作り、同じ案件列・登録・既存validatorへ接続する。取引IDとnative文書、
紐付け先の全支出ID/現在行、返金元、既存要求を前後照合する。紐付け/返金元の候補が無効なら
別の対応へ暗黙に切り替えず停止する。通知と失敗要求から支出作成を許さず、失敗の確認は再実行にしない。
旧queued/pending・結果不明を採用せず、応答消失は既存startedフェンスを保持する。
入力・UUID保持は既存修正と同じowner/catalog照合を共用する。native intent保存・適用・会計更新は0。
本番用factoryも既存のread-only projection store/会計DBで構築する。未更新projectionは保留し、
表示のためにrefreshや保存を行わない。既存IDを追加の短い上限で切り捨てず、native制約を維持する。
このbackendに既存の候補/対象選択を渡す本番入口と旧フォームの受付廃止は未接続であり、
日常画面を先行変更しない。新しいUI項目・タブ・Script・認証・writerは追加しない。本番未配備。

## 通常画像の種類判断から医療手入力への接続（別の後続開発・既定OFF）

新しい通常画像の種類確認で「医療」「対象外」を登録した場合に限り、既存nativeの
kind判断へ接続する。`review_intake_kind_application`のversionと別承認参照を既存owner設定へ
明示した場合だけ使用し、現在の本番設定には導入していない。固定PR251/252やPR244の承認を拡大しない。
同じowner APIの凍結登録、共通Actions親、現在の原本ID/hash/version/folder/所有権、
既存会計/PDF所有権、金融OFFとnative waiting snapshotを前後で再照合する。
旧plan/共有・歴史原本・旧入力・既存medical nativeの採用は拒否する。

適用intentは既存requestへ保存して読戻してから、同じnative JSON内の旧intake回答と
必要な新しいmedical waiting項目だけを1回更新する。旧UUID・snapshot・全履歴は保持し、
医療項目は完全な空入力から始める。既存のnative生成関数と閉鎖理由を共用する。
金融・AI・原本操作は0。一般回答・判断不可・保留、およびPDF全体のkind回答は既存検証のみで、
PDFのページ/Unit/構造/記帳境界を変更しない。新しいUI項目・別tab・Script・認証は作らない。

native読戻しと同じtabの結果が確定した後に、証明された新規medical項目を同じ既存受付へ渡す。
引継ぎ前にrunnerが消えても、新規medicalの受付だけを再開し、旧登録や種類判断は繰り返さない。
受付のstartedは従来どおり再送しない。既存のquota間隔を再利用し、1回の呼出しで新規1案件までとする。
native更新・結果表示・引継ぎの応答不明は既存Rootのstartedフェンスを保持する。
適用記録は既存requestの圧縮保存を利用し、旧readerは未知のapplicationを拒否する。
対応readerを外して未完了要求を再送したり、旧Native入力へ戻して解放したりしない。
汎用設定や画面編集から金融権限は発行せず、本番反映/種類判断の有効化/実Google受入れは別承認。

## 保存容量の修復（独立した後続開発・未有効化）

通常案件を継続保存すると、Pythonのtransport上限内でも既存Scriptの1000000 UTF-16文字上限を
超える不整合を合成再現した。固定headの反映承認は通常inbox起動や保存形式の移行を含まない。

後続codecは既存gzip/SHA256検証を再利用し、同じnativeファイルのhosted recordsとrequestsを
損失なく保存する。入力・全商品・原本ID/hash/version・UUID・状態・intent・既存履歴は保持する。
旧JSON形式の読書きはそのまま。新形式は物理schemaを変更して旧Python/Scriptが拒否できるようにし、
新readerだけが既存の論理形式へ復元する。codecは記帳権限やUNKNOWN解除を発行しない。

物理JSONの1000000 UTF-16文字と既存chunkの600000 raw bytes/200000 packed bytesは維持する。
新形式の展開budgetは合計ASCII文字列8000000文字・最大32 chunk、records/requestsそれぞれ
10000件に固定し、不足・重複・不明collection・checksum不一致・source/state/要求index不一致・
非有限数値・予算超過を拒否する。上限を超える保存は
transportへ送る前に停止する。新規ファイル、旧履歴の削除、部分保存へのfallbackは行わない。

ReimportStore.saveは形式の有効化/解除を拒否する。形式移行は既存normal-scope切替の
`storage_migration`を明示した構成だけを使用する。別の移行承認参照・旧payload SHA256を固定し、
対応reader能力・同じ受信binding・処理中0を変更前に確認する。共通親の権限を維持して既存ScriptLockで
停止し、同じnativeファイルを1回だけ変換・独立再読取りし、marker以外の全論理Rootを比較する。
その後に既存のfolder切替/読戻し/再開を行い、旧source/plan/要求は保存する。
型変換の応答不明・データ変化・能力不足では再送や解除をせず、既存のstarted履歴とScript STOPを残す。
通常切替と形式移行はそれぞれ別の本番承認が必要で、コードや承認参照文字列だけでは実行を許可しない。
実行前には固定旧payloadの完全な復元用退避も必要。移行後に旧コードへ戻すと新schemaを拒否するため、
結果不明や新しい登録を上書きして旧JSONへ戻さず、対応readerを保持してread-only照合と別の復旧承認へ進む。
後続の合成成功だけで本番容量・Google runtime・通常AI起動・全Goalの完了を認定しない。

recordsだけを圧縮した未配備の初期試作は要求履歴の増加を解決しないため置き換えた。
物理schema `receipt-reimport-storage-v3` / `receipt_hosted_storage_v3`、reader能力
`receipt-hosted-store-v2`を固定し、旧試作の混在も拒否する。requestsの旧8商品snapshot・
UUID・入力JSON・結果をそのまま圧縮し、状態/phase等のindexを復元内容と独立照合する。
その他のRoot履歴はそのまま保持し、削除や部分保存へ逃がさない。

同じ後続branchで、既存normal-scopeのstatus/切替APIをOwnerReviewPortの閉じた関数リストへ
追加した。固定headではその2関数がリストから漏れており、通常切替の実HTTP adapterが拒否する。
従来/圧縮形式それぞれで実OwnerReviewPort→合成HTTP→実Scriptのpause/apply/resumeを確認する。
これは将来の切替準備であり、固定PRの反映申請に通常inbox切替を追加しない。

## COREの実接続確認で検出した診断欠落

main591517aで行った新規の読取り専用CORE previewは、Amazonのclients段階で失敗した。
会計7表・確認画面・原本参照・親/native状態の独立読戻しは不変で全11親READY、再送0。
当該Cloudログは`OtherError`/`not_started`で、元の認証・依存例外の種類は未確定である。
ローカルの旧Gmail認証は`invalid_grant`だが、Cloud Secretとの同一性は未証明であり、
この結果だけでCloud Secretを置き換えたり、定期設定・scopeを変更したりしない。

既存`SourceDiagnostics`が実際の`GmailPreviewAuthError`を認識せず、既知の安全な
token状態とprovider error enumも失っていたため、それらだけを既存の子→親診断へ追加した。
既存OAuth clientの公開IDだけのSHA256も保持し、Cloudと手元の認証が同じprojectかを
特定できるようにした。token/client secret/メールアカウントのdigestを出力するものではない。
CLIの実client準備から親の失敗集計までを合成回帰で通し、メール・token・provider説明文・
stderrを公開しないことを確認する。診断はリトライや金融/復旧権限ではない。
合成CIは実Google認証の有効性を保証しない。本番反映後の新しいGET-only診断と、
実定期成功の確認は別工程として保持する。旧run・旧金融attemptを再送しない。

## 実用性を優先した通常移行（2026-12-08本人指示）

正常な高頻度処理は自動化し、低頻度の例外は既存iPhone UIから安全に判断・手入力できれば
受入れ合格とする。全例外の完全自動化はGoalの完了条件にせず、実用性・頻度・保守費で
追加実装を判断する。現存する共有PDFへ適用できず未有効化だった新設の種類保存adapterは
配備前に削除した。既存種類/構造validator、入力、履歴、privacy判断は保持する。

通常移行は既存の取込準備→scan plan→Hosted factory→validator/writer→独立読戻しを通す。
取込準備の2つのowner読取りも現在の通常モードに合わせ、金融ON時は最初と最後に既存の
private production parent authorityを検査する。metadata専用親や接続先欠落から金融モードへ
入らず、legacy writerへfallbackしない。原本操作は別の未承認能力のままである。

未入力・用途未接続による確定的な非金融保留は、別の正常案件を妨げない。UNKNOWNや部分反映は
安全停止を維持する。共有原本の所有権移行、複数ページ結合、40明細超等は自動完成とせず、
既存手動経路で原本・UUID・重複防止・記帳読戻しを保全できることを対象ごとに確認する。
その手動完了も未証明なら当該対象だけを保持し、正常案件の再開を完全自動化待ちにしない。

## 既存購入への通常接続（実装・合成検証段階、未反映）

`receipt_purchase_link`は通常の単一ページ経路で、既存の店舗照合・分類を用い、
同日・同額・店舗一致と、取込ID→有効支出ID→取込IDの
相互対応を確認する。候補は一意、状態は既存の`auto_expense`、支出の原本紐付けは未設定を
必要とする。チャージ・送金・返金は購入候補から除外する。支払方法は補助情報とし、不明・Smart Code・一般カード・電子マネー・
表記や資金供給元の違いだけでは拒否しない。候補の一意性や既存取込と支出の相互対応を
支払方法から推定せず、複数候補・所有権不足は保留する。金額だけで紐付けない。既存購入候補の支出所有権が不足する場合は、新規支出へ進めず保留する。

既存`ReceiptConfirmation._plan`へ対象支出IDを渡し、レシート1行と`matched_receipt`の
取込1行だけを追加する。商品情報は同じnative解析結果に保持し、支出行・カテゴリ・支出総額は
変更しない。商品別カテゴリの会計反映を完了したとは扱わない。必要なカテゴリ修正は既存の
修正用途で別途確認する。複数ページ原本のUnit紐付けはこの差分の対象外で、原本全体IDを
各ページに流用しない。既存7日間の重複判定では証明済みの支出IDだけを除外し、他の候補を保持する。

実行は既存`NativeReceiptWriter`から既存の限定confirmation writerを使い、元会計の値・数式と
予定2行の厳密なprefixを照合する。各書込み直前と終了時に親権限・永続intent・原本・購入所有権を
再確認する。部分反映・UNKNOWNでは再送や穴埋めをしない。同じ確認列からの修正・登録・
読戻し・結果表示と通常自動経路を、合成IOで一連検証する。これは本番受入れやiPhone実機の証明ではない。

Script、UI、認証、税計算、writer、設定を新設しない。このコード差分だけでは金融・定期を有効化せず、
本番反映・固定対象での限定金融適用・通常有効化には別承認を必要とする。


## 登録済みPDF Unitの既存購入接続（合成検証段階）

統合確認で真正に登録したPDF Unitも、同じ`receipt_purchase_link`と`NativeReceiptWriter`へ
接続する。登録snapshot・商品ID・既存native candidateを保持し、既存購入が一意に証明できた
場合だけレシート1行・取込1行を追加する。支出行、金額、カテゴリは変更しない。
通常のRoot金融権限・共通親・Scriptのwriting/finish、原本検証とnative intentを各書込みで検査する。
過去の金融OFF固定承認は0支出行の新planを受け入れず、旧snapshot・planはそのまま読む。
UNKNOWN・部分反映では再送せず、商品情報の保持とiPhone表示の実受入れを区別する。

PDFで許容済みの未印字数量はnullのまま保持する。既存native validatorの成功と強い購入照合を
必要とし、既存購入が無い場合は新規支出へfallbackしない。通常レシートの数量検証は保持する。


## 一般の種類確認から通常取込への接続

既存の `review_intake_kind_application` が有効な場合、空の種類質問に対する
同じ確認タブの「一般（非医療）」登録を、既存の永続application経路で扱う。
旧質問・空入力・UNKNOWNのprivacy観測は保持し、非金融の種類履歴だけを閉じる。
本人の凍結回答と旧native snapshotは既存request/applicationへ残す。
新しいUI・writer・認証・送信経路は追加しない。

通常scanは原本ID・版・hash・MIMEが完全一致する閉鎖済み種類履歴だけを対象外とし、
未処理入力・医療・旧金融所有権・UNKNOWN実行・別版は従来どおり保留する。
種類回答だけではAI解析・記帳しない。次の通常処理でprivacy gate・所有権・
重複・原本の新鮮性を再検証し、単一ページPDF／一般画像だけを既存経路で処理する。
複数ページ・混在・医療の境界と医療の完全手入力は変更しない。
