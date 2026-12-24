# 通常候補の記帳前検証

通常候補の `complete(apply=False)` は、従来は予定内容の検証にも金融ONと
書込み用runtimeを要求していた。金融OFFで対象と予定明細を先に検証するため、
既存のHosted読取り専用roleで同じ検証と計画生成を実行できるようにする。

新しいprivate selector `review_normal_candidate_plan` は、既存の
`kakeibo-production.yml` の `drive_receipts` / `preview` にだけ接続する。
独立サーバー、workflow、Google資源、認証方式、記帳writerを追加しない。
通常の定期実行や他のsourceはこのselectorに切り替えない。

対象は既存UUIDの1〜3候補で、Root、READYな親処理枠、金融値・金融metadata、
各予定明細のdigestをprivate設定に固定する。予定明細は同じ既存関数で2回生成し、
原本・取引・既存所有権・重複・現在入力・カテゴリ・registry・金融値を再確認する。
結果には一致したplan digestと行数だけを返し、原本ID、店舗、金額、明細を公開logへ出さない。
全予定明細は従来のprivate dry-run資料と照合する。

これは登録・claim・解析・記帳・状態保存・原本操作を行わない入口である。
DriveとSheetsは既存read-only clientを使い、PDF runnerの副作用callbackは拒否する。
金融OFF、native/owner apply無効の組合せだけを認め、既存writerは読取り専用roleからの
applyを引き続き拒否する。書込み経路の `normal_context` は既定の金融ON条件を保持する。
STOP、親UNKNOWN、所有権不足、原本変更、編集中・登録済み入力等を解除しない。

合成試験は実際のScript候補観測と既存native計画関数を通し、入力・Root・親・registry・
金融データの不変、AIとwriter呼出し0を検証する。本番への反映やprivate設定の設置、
親の復旧、受付再開、実記帳はそれぞれの既存承認条件に従う。
この変更の合格を、実原本の記帳可能判定や記帳完了に数えない。
