# au PAYカード：12月の固定無write失敗と復旧候補

レシート改善とは独立したカード限定差分。実会計へのwrite、失敗runのrerun、
予約・intent・checkpoint・既存UNKNOWNの変更は、この候補の準備では行わない。

## 12/18 run 50233730007の到達点

固定head `1499639935be7ffee5595fd4c349ff51f9dc0db7`、job `154929613659`、
attempt 1、schedule。release guardと依存導入は成功し、Applyは
`native_guard / previous_dispatch_no_retry`で終了した。
native/parent予約、checkpoint、parent completionは`not_started`、金融は`not_reached`。

ログの失敗結論だけではなく、GitHub GETでrun、actor、hosted job、各step、
固定workflow blobと実行コードblobを照合した。コード上、該当guardはGmail収集、
money writer構築、prepare、能力発行、予約、金融writerより前にある。

独立GETしたcard nativeのmodifiedTimeは`2026-12-09T04:53:20.893Z`、version 336。
以下10 runのうち最初の12/9実行よりも前で、現在まで同一nativeを保持している。
現在のnative 5 SQLiteをメモリ上のSELECTだけで検査し、対象runの保存実行identityが
ないこと、現役lease 0、capabilityとjournalの既存checkpoint検証を確認した。
単なる「intentがない」「readyだから安全」という推論は用いない。

checkpointは`2026-12-08T20:02:46+09:00`。12/8正規成功run `48045632718`の
保護coverage結果と実Actions成功を照合した。現在のparent card countsは対応する
最終native結果と一致し、全parent sourceはready、attempt/error空である。

93件のnative履歴、manifest 41件、capability 41件、journal 195件を保持。
既存UNKNOWN_NO_REPLAY 3件、予約3件、intent 1件を消していない。
既存の検証済みUNKNOWN archive 3件、予約receipt 1件、成功coverage 8件も検証した。
12/18の新しい予約・intent・金融write・checkpoint更新はなかったと判定する。

## 停止連鎖を構成する10 run

| run | 停止位置 | 固定診断 |
| --- | --- | --- |
| 48294091664 | Apply冒頭、Google構築前 | release_guard / competing_run |
| 48569947159 | native履歴guard | previous_dispatch_no_retry |
| 48813281480 | native履歴guard | previous_dispatch_no_retry |
| 48988297864 | Google資格情報注入前。依存/Apply stepはskipped | competing_run |
| 49116425441 | Google資格情報注入前。依存/Apply stepはskipped | competing_run |
| 49310157350 | Google資格情報注入前。依存/Apply stepはskipped | competing_run |
| 49629974292 | native履歴guard | previous_dispatch_no_retry |
| 49789441138 | native履歴guard | previous_dispatch_no_retry |
| 50233730007 | native履歴guard | previous_dispatch_no_retry |
| 50449015862 | native履歴guard | previous_dispatch_no_retry |

各runは個別のhead、作成時刻、job、step、workflow blobに固定する。
失敗の履歴はfailureのまま残し、旧runをcurrentとして再利用することも拒否する。
競合guardは変更しない。元の競合相手は保存診断に含まれず、相手identityを断定しない。

## 候補の復旧経路

既存予約復旧entryは現役pending予約を必要とし、今回のready状態には適用できない。
既存の固定no-write証明と同様に、GET専用の履歴proofを上記10 runに限って追加する。
新しい復旧workflow、store、金融writer、認証、スキーマは設けない。

認証前は証明の延期だけを許す。runtimeはprepare等より前に、10 run全件と
保護native/parentを検証する。最初の後続処理ではnativeとparent-card全体、
12/8成功anchorのhashを固定する。他sourceの正当な完了はcard不一致にしないが、
いずれかのsourceがpending/errorなら停止する。

後続処理が進んだ後も元anchorを保持し、元checkpointから開始する唯一の成功coverageと、
全10失敗より後に作成された実Actions成功を要求する。時刻だけのcheckpoint前進、
失敗履歴の欠落、別failure、rerun、未証明successを認めない。

通常authority、HMAC、alias、UNKNOWN、lease、journal、main/validated、共通排他、
14日/500メール/100候補上限、checkpoint後置、exact readbackを維持する。
レシート、銀行、手入力、カテゴリ設定、定期設定はこの差分に含めない。

## 未取込の独立照合（12/19 19:31:38 JST）

最終checkpointから既存2日overlapを適用した12/6 20:02:46～12/19 19:31:38。
Gmailは26通を全件取得し、canonical/source hash・保存alias・既存行・moneyと照合した。

| 区分 | 件数 | 経路 |
| --- | ---: | --- |
| 通常支出候補 | 18 | カード取込後、既存COREのstable支出ID/J紐付け |
| au PAYチャージ | 17 | transfer_aupay_charge。支出追加0 |
| 既存取込との照合 | 3 | 追加登録0 |
| money系確認待ち | 10 | 全10件が現money book未登録。金融計上せずreview保持 |
| 非canonical再送入力 | 38 | 35件へ加算しない |

parser/line review、identity衝突、通常カードの未解決照合は0。
カード取込計画は35行、直接の支出追加0行。実金額・個別取引は非公開証拠だけに保持する。
money10件の理由は`legacy_unsettled_purchase_possible`で、一般支出へ昇格させない。

35行を加えたdetached projectionを既存AutoExpensePipelineで照合した結果、
支出18件、already posted 0、stable IDの既存支出0、チャージ選択0。
カテゴリ提案は既存規則どおりで、未分類fallbackを含む。
未分類を確定分類済みとは呼ばない。これは実取込後の実行authorityではなく、
実際の取込・alias完了後にfresh計画を再作成する必要がある。

実会計全表の値/数式を含む独立観測は、前回観測と完全一致。
今回の追加write/二重計上は0。既存照合3件を新しい二重計上とは扱わず、
過去の全会計が重複0であるとの広い主張もしない。

## 復旧実行と完了条件

候補コードの本番適用は、固定head/tree・CI・読取り照合を提示してから扱う。
現在のmain/validatedや本番状態を、候補の開発成功だけで変更しない。
新しいmainの正規CI後、既存のvalidated昇格手順と正規hosted Applyを用いる。
未知の金融結果があれば再送せず、独立read-only reconciliationで停止する。

通常窓の限界は**12/20 20:02:46 JST**。現在は14日以内である。
超過後は既存のmanual cutoff/expected_plan_sha256を使い、各窓の開始を実checkpoint
minus 2 days、終了を実now以下かつ開始から14日以内にする。窓の成功・native/parent
ready・実会計・review・alias・coverageを読戻した後だけ、次窓をfresh再計画する。
固定cutoffの分割は既存経路であり、14日上限緩和やcheckpointの飛越ではない。
現在時刻より未来のcutoffや未実行第1窓を成功と仮定した第2窓の実行を認めない。

完了判定には、実取込35件のexact readback、支出18件のstable ID/J対応と
チャージ支出0、money10件の明示保留、既存会計/入力/履歴/UNKNOWNの保持、
今回の二重計上0、最新coverage/native/parent整合と正規定期の実成功が必要。
候補の合成試験・GET履歴proof合格だけでは、本番復旧完了と報告しない。

完全な原本/取引identity・会計値・私的観測はGitに含めず、独立監査のbyte digestを
`aupay_card_december_no_write.AUDIT_BYTES_SHA256`へ固定する。
