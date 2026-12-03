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
native質問を統合受付へ自動反映する接続は未完成であり、このscan差分だけで旧UIを削除しない。

PDFの商品構造を既存validatorへ渡す際は、`receipt_registered_pdf`が実際のowner RPC、
同じ固定Script/book/folder binding、Rootの同じ登録requestと凍結snapshot、現在のnative Unit、
原本metadataを照合する。既存`ConfirmedItems`へ入力検証の証拠を変換し、疑似OIDC、Cloud Runの
MAC、AI許可、金融grantは生成しない。本人が「原本と全商品を確認」を選び登録した場合だけ、
既存validatorの限定された商品構造確認を満たす。その他のnative保留条件、数量/追加/除外の
未対応保留、医療privacyは維持する。検証済みの同じ登録を読取り観測する場合も再claimしない。
native state/authority/金融writeは0で、記帳接続の完成を意味しない。

PR243の実Google読戻しで確認した、支払額未入力の差額数式のeffectiveValue省略も回帰対象とする。
同じPDF案件の空の支払入力と、承認済み配置から生成される正確な差額式だけを空文字として読む。
別の数式、実際の計算エラー、欠落した数値合計・結果、入力0円を空欄として扱わない。
これは非金融intake照合の読み取り修正であり、UNKNOWN解除や金融再送を許可しない。

未完了：旧planの退役、通常inboxと統合受付の起動接続、native判断/金融適用、通常取引の修正開始導線、
PDFのpurpose別適用、旧UI/受付/処理経路の廃止と参照閉鎖、資産削除、iPhone実機、実定期成功。
登録チェックを入れただけで権限を生成せず、金融write・原本操作・削除は既存承認境界を維持する。
