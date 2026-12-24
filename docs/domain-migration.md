# 8jo.app への段階移行

GitHub Actions のリポジトリ変数 `SCORE_DOMAINS` で段階を指定する。変更は次のビルドから有効。
各段階で Pages の手動実行後に両方の公開結果を確認する。実行中の切り替えは避ける。

| 値 | GitHub Pages | Workers Static Assets |
| --- | --- | --- |
| 未設定 | 飛行機、船とも従来どおり | 配信作業なし |
| preview | 旧URLを維持 | 検証用。noindex、正規URLは旧 /38/ |
| ferry | 飛行機は旧URL。/38/ と /ferry/ を船へ転送 | 船の正式公開 |
| both | 飛行機も独自ドメイン。船への転送を継続 | 船から飛行機へのリンクも更新 |

1. Cloudflare で既存の監視 Worker とは別の名前 `8jo-38score` が未使用であることを確認する。
   8jo.app の対象アカウントに限定した Workers Scripts 編集トークンを GitHub Actions の
   リポジトリシークレット `FERRY_WORKERS_TOKEN` に保存する。DNS 編集権限は不要。
2. preview で初回公開後、Cloudflare の Worker 設定からカスタムドメイン
   `38score.8jo.app` を追加する。DNS の手動追加は不要。
   HTTPS、3島タブ、詳細、画像、CSS、JS、発表状況、/build-manifest.json の artifact_id と
   飛行機の /api/v1/forecast.json の一致を確認する。定期更新を1回以上確認する。
3. ferry に切り替え、旧 /38/ と /ferry/ の転送、クエリ・フラグメント、サイトマップ、
   分析用収集、更新監視を確認する。GitHub Pages の船の転送は HTML と JS で行う。
4. GitHub のアカウント設定で 8jo.app の所有権を TXT で検証する。外部API利用者とも移行を調整する。
   GitHub Pages の Custom domain に flightscore.8jo.app を保存し、Cloudflare で
   flightscore の CNAME を toyo1621.github.io に設定する（DNS only）。
   .app は HTTPS 必須。証明書発行中の一時的な接続不可に備えて低利用時間帯に行う。
   証明書発行と Enforce HTTPS、旧プロジェクトURLからトップ、日別、便別、/38/、
   JSON、埋め込みモジュールの転送、外部 Origin からの取得を実ブラウザで確認する。
   失敗時は直ちにカスタムドメイン設定と対応する CNAME を戻す。
5. both にして再公開後、X用画像の取得、アクセス集計、スナップショット、両サイトの正規URL、
   robots.txt、sitemap.xml を確認。各サイトを Search Console で検査し、サイトマップを送信する。
   分割移行のためサイト全体のアドレス変更は使用しない。旧URLの転送は継続する。
   既存の監視 Worker にも更新版を反映し、同名の環境変数を設定すると両サイトの公開IDを照合する。
   GitHub Actions の予備監視はリポジトリ変数を直接参照する。

船の切り戻しは飛行機の独自ドメイン設定前なら preview に戻して再公開する。
その後に撤退する場合は変数を削除して再公開し、船の旧URLが復旧してから
新ドメインの配信を停止する。飛行機移行後の全体切り戻しは先に飛行機の設定を戻し、
ferry の段階から順に戻す。停止したドメインを指すDNSレコードを残さない。
