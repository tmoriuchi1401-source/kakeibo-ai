# 既存の統合確認だけを処理する起動

履歴の対象選択や既存登録の受入れを通常inbox巡回から分離する。
既存workflowのowner手動実行で `scope=drive_receipts`、`mode=apply`、
`review_existing_only=true` を選ぶ。既定はfalseで、定期設定は変更しない。

既に同じ確認タブへ表示済みの要求と履歴の明示的な対象選択だけを扱う。
原本に基づく新規案件やfollow-upの自動stagingも起動しない。
同じHosted owner、共通concurrency、固定main/validated SHA、既存receipt親attempt、
ScriptLock、purpose validatorと永続フェンスを使う。新規inbox巡回、AIクライアント、
原本移動・削除、投影更新は呼ばない。会計DBは既存read-only clientで開き、
`native_apply=false` と金融OFFを必須にする。表示の成功を記帳成功と扱わない。

旧review_only_planが残る状態、他の保守/金融設定との併用、schedule、再実行、
owner以外、scan markerの欠落・改変は停止する。通常Rootへの承認済み切替、
履歴UIのmarker設置、本番main反映・起動はそれぞれ別の明示承認が必要。
この実装はそれらの承認や、金融write・原本操作・旧経路廃止を代替しない。

履歴は既存の固定支出ID選択と同じ案件への復帰を使う。入力・メモ・UUIDを
作り直さず、登録は既存の1回だけ。既存source ID/hash/version、医療privacy、
UNKNOWN・STOP・恒久フェンスは従来どおり検証する。応答不明を再送しない。
