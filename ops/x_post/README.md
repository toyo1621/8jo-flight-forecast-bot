# 八丈島便のX自動投稿

[Hachijo X posts](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/x_post.yml) が、公開サイトに表示中の予報を撮影して **@kabutsu8jo** に投稿します。2026年12月17日から毎日、日本時間で次の4回です。

| 撮影開始 | 内容 |
| --- | --- |
| 06:55 | ANA1891（1便） |
| 12:00 | ANA1893（2便） |
| 15:25 | ANA1895（3便） |
| 22:00 | 翌日の3便 |

日中は今日から、夜は明日から10日先の早見表と出典までを撮影します。本文には日付・対象便・予報取得時刻・注意書きが入り、URLは付けません。日中の時刻は冬ダイヤの羽田発30分前です。固定時刻のため、2027年3月28日以降のダイヤが判明したら `prepare.py` の時刻と予備cronを確認してください。

## 初回の設定

1. [X Developer Console](https://console.x.com/) で管理するアプリを用意し、ユーザー認証の権限を **Read and write** にします。DM権限は不要です。@kabutsu8jo 用の OAuth 1.0a アクセストークンを権限設定後に発行します。アプリ所有者が別アカウントの場合、その所有者用のトークンは使えません。
2. [公式料金](https://docs.x.com/x-api/getting-started/pricing)と利用可能なクレジット、[自動化ルール](https://help.x.com/en/rules-and-policies/x-automation)を確認します。自動アカウントのラベルや管理者アカウントの紐付けが必要な場合はXで設定します。
3. [GitHub の Actions Secrets](https://github.com/toyo1621/8jo-flight-forecast-bot/settings/secrets/actions) の New repository secret で下表の4つを登録します。チャット、コード、ログには値を書きません。4つが揃えば次の自動枠から実際に送信されます。

| Secret名 | Xでの名称 |
| --- | --- |
| X_API_KEY | API Key / Consumer Key |
| X_API_SECRET | API Key Secret / Consumer Secret |
| X_ACCESS_TOKEN | Access Token |
| X_ACCESS_TOKEN_SECRET | Access Token Secret |

## 運用と停止

- 通常のPages処理の完了と、各投稿時刻の13分前に設定した予備cronが起動のきっかけです。公開処理には手を加えず、追加の予報更新も行いません。準備は最大30分前からで、指定時刻になってから撮影します。起動や通信が遅れる場合があり、5分以上遅れた場合は投稿しません。
- サイトと公開JSONの生成物ID、日付、有効期限、対象便を確認します。X API の `GET /2/users/me` が対象アカウントと一致した場合のみ、画像1枚をアップロードして投稿します。
- 送信前に、同日・同時刻の重複を避けるため画像と本文を `x-post-YYYYMMDD-HHMM` として3日間保存します。送信失敗や応答途絶でも同じ枠を自動再送しません。実際の投稿は最終ステップの投稿URLとX上で確認してください。失敗時の手動投稿前にも、必ずX上で重複がないことを確認します。
- **Run workflow** はプレビュー専用です。Actions の実行結果にある Artifacts の `x-preview-...` から画像と本文を確認できます。Summary で4件のSecretが揃ったかだけを確認でき、Xの認証確認や投稿は行いません。対象ファイルのmainへの反映時も同様です。
- 一時停止は Actions → Hachijo X posts → … → Disable workflow。進行中の実行も停止する場合は、該当の実行を Cancel workflow してください。サイトの更新は継続します。
