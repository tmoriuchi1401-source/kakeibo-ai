# 未署名のPDF登録準備を同じ確認案件へ表示する

`PageIntake.prepare_manual` の `candidate.posting` は、補正した入力snapshotと
parsed・plan digest・Unit bindingを保存する。これは金融authorityや本人確認proofではない。
従来の表示codecは、この未署名準備も既存の認証済み登録と同じ条件で保留し、同じ確認案件の
商品欄を空欄にしていた。フラグを削除したり、旧準備planを自動実行したりして解消しない。

新しい読取り専用のv3 projectionは、非terminal・intent/readback/authority/journalなしの
通常ページだけを対象とする。全item identity、page/manifest、旧snapshot、現在のカテゴリ・
native validator・既存materializerによるparsedとplan digestが一致する場合に、保存済みの
補正値・数量・メモを表示する。旧record・旧view・準備データ・旧hard issueは変更しない。
この表示から自動記帳へ移行せず、新しい本人登録と既存のtyped confirmationを必要とする。

旧表示snapshotは従来のcodecで読み続ける。共有原本では、v3に全く同じUnit/pageの旧表示
predecessorを保持し、その厳密な参照を既存の固定原本対応へ変換する。新旧Unit digest、
page、key、sourceが異なれば拒否する。既存の対応plan、所有者とサービスアカウントの
独立metadata照合、ACL・version・bytes・原本identity・登録actorの検証は維持する。
表示の参照変換は金融権限ではなく、登録時には現在のnative状態を再計算し、記帳中は
既存executionがclaim前後の全状態と会計planを引き続き固定する。

既存案件の表示更新は、100商品移行後の既存metadata保守経路を使う。専用の
`receipt-pdf-unsigned-prepared-refresh-v1` 計画で、同じcase/request UUIDと全predecessorを
保存し、登録履歴を追加せず商品表示を接続する。共通のメモ・日付・店舗・実支払額・
支払補助情報・対応の選択にある未送信編集は保持する。旧表示でitem identityを持たなかった
商品欄への編集、固定欄の編集、入力formula、登録済み、claim・UNKNOWN、古い原本は停止条件とする。

保守は既存hosted owner、共通concurrency、停止窓、ScriptLock、全preimageとregistryの固定、
実行前後の全セル・書式・catalog・要求履歴の独立照合を使う。AI・会計・原本操作は0で、
不明な送達を再送しない。更新後の登録1回は既存validator/writer/readbackを使用する。
旧準備、差額0円、表示更新の成功は本人承認の代わりにならない。

100商品化を完了した後の金融停止には、既存停止recordへ
`completed_capacity_digest` を明示した保守モードを使う。実際の完了済み容量履歴と現在の
100商品receiverを要し、停止前が金融ONであること、全Root、既存容量履歴の全keyとdigest、
現在の全入力・会計・registry・peerを固定する。復帰時は、この停止窓で追加された検証済み
表示更新だけを比較用コピーで逆算し、停止前Rootの完全一致と連続したUI読戻しを確認する。
以前の移行・記帳・表示更新の履歴は逆算や上書きの対象にしない。元がOFF、古い履歴の改変、
未検証の新履歴、無関係なRoot変更、40商品receiverでは金融ONへ復帰できない。

隔離試験では補正値・数量の保持、旧snapshotとの併存、共有・自己所有原本の新規登録、
記帳の独立読戻し、二重登録拒否、メモ保持と同じUUIDのScript保守、原本・ACL・Unit・
predecessor・入力の改変拒否を検証する。隔離試験は本番配備、実Google移行、本人の端末受入れと
区別し、実データの全状態照合を終えるまで本番完了とは扱わない。
