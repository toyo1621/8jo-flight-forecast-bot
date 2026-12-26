# 八丈島便 運航の目安

[![CI](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/ci.yml)
[![Pages](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/pages.yml/badge.svg)](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/pages.yml)
[![Data Collection](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/data_collection.yml/badge.svg)](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/data_collection.yml)

**[公開サイトを開く](https://toyo1621.github.io/8jo-flight-forecast-bot/)** · [スコアの見方・計算方法](https://toyo1621.github.io/8jo-flight-forecast-bot/guide/) · [運営者へのお問い合わせ](https://forms.gle/7m2JsHjdi2dNe4Rk6)

羽田から八丈島に向かうANA1891・ANA1893・ANA1895の3便について、今の気象予報と似た条件の過去の運航実績から、**運航参考スコア（100点満点の尺度・表示上限は当日・前日97点、2日前95点、3日前93点、4日前91点、5〜6日前90点、7〜10日前87点）**を出す個人のデータ分析プロジェクトです。

> [!IMPORTANT]
> 参考スコアは将来の運航確率や飛行の安全性を示すものではありません。実際の運航は[ANA公式](https://www.ana.co.jp/fs/dom/jp/)、気象は気象庁などの公式情報をご確認ください。

## 三御八航路の大型客船

[大型客船はこちら](https://toyo1621.github.io/8jo-flight-forecast-bot/38/)。3島早見表で三宅島・御蔵島の朝昼と八丈島着の参考スコアを11日先まで比較できます。東京・竹芝を前夜に出港する便は島の寄港予定日で掲載しています。海況の根拠と[運航参考スコアの仕組み](docs/ferry.md)も確認できます。

## なぜ作ったのか

島を出る日も、誰かを迎える日も。「この日は飛びそうかな」と気になるのは、八丈島で暮らす私にとって身近なことです。似た天気のとき、過去の便はどうなったのか。数字だけでなく、その根拠も見られたら、予定を立てるときの小さな手がかりになると思い、作り始めました。

このサイトは個人で運営しており、永久無料でご利用いただけます。データの蓄積と検証を続け、あとから運航結果に合わせて公開時のスコアを書き換えたり、未取得の結果を欠航として扱ったりはしません。

## 他の島への横展開も歓迎です

ほかの島で「島の便も、似た気象条件のときにどうだったか見られたら」と思う方がいたら、ぜひ[お問い合わせフォーム](https://forms.gle/7m2JsHjdi2dNe4Rk6)から気軽に連絡ください。このリポジトリをたたき台にしても、考え方だけ持ち帰ってもらっても歓迎です。**データの探し方、実績の集め方、検証や公開の進め方**など、八丈島版でやってきたことをお伝えします。まだ構想だけでも大丈夫です。

島ごとに便や空港、風の影響、利用できるデータは違います。八丈島の係数をそのまま流用するのではなく、対象路線や空港座標、運航結果の取得元を見直し、現地の実績で確かめるのが出発点です。現状は八丈島向けの実装で、設定だけで他の島に切り替えられるわけではありません。[移植時の確認項目](docs/development.md#他の島に展開するとき)をまとめています。

## 公開サイトで見られること

| 画面 | 内容 |
| --- | --- |
| [トップ](https://toyo1621.github.io/8jo-flight-forecast-bot/) | 今日・明日・明後日は3便のカード。大きな数字はJMA主予報ベース、小さな米国・欧州の旗と数字はGFS・ECMWFの比較スコア。3〜10日先は、便ごとのスコアと日ごとの天候信頼度を早見表に表示。行を開くと算出根拠を確認できます。 |
| 日付別・便の詳細 | ビルドでは今日から10日先までの日別予報を用意。各便の気象、リスク、計算に使った類似実績を最大10件表示。終了済みの当日便は「予測表示終了」、必要なデータが足りない便は「算出不可」。 |
| [過去の予測と結果](https://toyo1621.github.io/8jo-flight-forecast-bot/history/) | 過去に公開した参考スコアと運航結果を比較。履歴の一般公開範囲は日本時間の**前月・前々月**。保存や内部検証の対象期間とは別です。 |
| [風向・風速別](https://toyo1621.github.io/8jo-flight-forecast-bot/wind/)・[視程・低層雲量・降水量別](https://toyo1621.github.io/8jo-flight-forecast-bot/visibility/) | 過去の気象条件別に、実績件数と欠航・引き返しの割合を表示。風向別の表は8方位を基本とし、平均風速と最大瞬間風速でそれぞれ16方位の表も開けます。風向・風速別は3件未満、視程・低層雲量・降水量別は5件未満の区分で割合を表示しません。欠航原因や将来の欠航確率を示すものではありません。 |

## スコアとデータ

1. [Open-MeteoのJMA GSM・MSMモデル](https://open-meteo.com/en/docs/jma-api)を主予報に使います。JMAで提供されない最大瞬間風速と視程はOpen-Meteo標準予報で補います。GFS・ECMWFのアンサンブルは比較スコアと、予報シナリオのばらつきの表示に使います。
2. [公共交通オープンデータセンター（ODPT）](https://www.odpt.org/)等で確認した対象3便の実績をBigQueryに蓄積し、風向・平均風速・最大瞬間風速が近い候補を便番号で分けずに探します。通常は±20°・±3m/s・±5m/s。条件を段階的に広げても5件未満なら算出しません。
3. 条件に合う候補は計算に全件使います。予報突風15m/s未満は単純集計、15m/s以上だけは、距離の計算で突風差を1.5倍重視して近い実績を重く扱います。
4. 視程、雨、低層雲、強風・突風などに応じて基礎値を補正します。[台風影響目安](https://8jo-typhoon-ensemble.toyo1621.workers.dev/?source=jma)による台風の数値補正は、公式進路と影響度の内訳を確認できる場合に限ります。対象台風がいない場合の「広域の気象影響」は参考表示です。

実績にひもづく気象データにはモデル値や補完値が含まれ、空港の実測値とは限りません。[計算仕様](docs/forecast_spec.md)で選定や補正の詳細を、[評価方法](docs/evaluation.md)で公開値と運航実績の比較方法を説明しています。

## 運航参考スコアの連携

[表示デモと組み込み手順](https://toyo1621.github.io/8jo-flight-forecast-bot/api/v1/) ／ [公開JSON](https://toyo1621.github.io/8jo-flight-forecast-bot/api/v1/forecast.json)

Pagesのビルドでトップと同じ3日分を出力します。搭乗日と便名で照合し、出発前の羽田発3便に限り、予報取得時刻と提供元を添えて表示します。欠航・表示終了・算出不可・期限切れのスコアは表示しません。静的ファイルなので、利用側でも現在時刻と `expires_at`・`display_until` の照合が必要です。埋め込み部品の判定テストは `node --test tests/test_flight_score.mjs` で実行できます。

## 公開・開発

GitHub Actionsが予報・実績を取得し、Pythonで定期生成した静的ページをGitHub Pagesに公開します。閲覧者のブラウザからBigQueryに直接接続する構成ではありません。ビルドで記録した予測は、公開HTMLと成果物IDを照合できた場合に公開済みとして扱います。

- **更新予定（JST）**: 06時台〜21時台は毎時00分・30分、夜間は毎時00分。実際の更新は遅れることがあるため、画面上の予報取得時刻をご確認ください。
- **運航実績の収集**: 09:23・14:23・18:23・21:23に実行予定。予報更新とは別処理です。
- **公開の確認**: [ビルドマニフェスト](https://toyo1621.github.io/8jo-flight-forecast-bot/build-manifest.json)はページの生成時刻、公開元コミットと実行IDを記録します。画面上の予報取得時刻とは別です。

```text
flight_forecast/   予測・データ収集と保存・静的サイト生成・管理コマンド
templates/        HTMLテンプレート
static/           CSS・JavaScript・画像
tests/            外部サービスの認証なしで実行できるPythonテスト
ops/              Cloudflareの定期更新・監視用Workerの実装・テスト
docs/             現行の仕様・開発・運用の文書と過去の検証メモ
.github/          CI・収集・評価・Pages公開、Issueテンプレート
```

初めて触る方は[開発ガイド](docs/development.md)、運用する方は[運用手順](docs/operations.md)へ。ほかの資料は[ドキュメント一覧](docs/README.md)からたどれます。脆弱性や秘密情報に関わる連絡は[セキュリティ方針](SECURITY.md)をご覧ください。

## 気象業務法とライセンス

既存の気象予報と運航実績を用いた個人の分析で、独自に天気を予報することが目的ではありません。この説明は適法性を保証するものではありません。個人開発・無料公開でも、公開範囲や利用目的に応じて、[気象庁の予報業務許可の案内](https://www.jma.go.jp/jma/kishou/minkan/kyoka.html)やデータ提供元の利用条件をご確認ください。

コードは[MIT License](LICENSE)です。気象・運航の外部データに同じライセンスがそのまま適用されるわけではありません。転載・再配布・外部サービスへの組み込みにあたっては、[Open-Meteo利用規約](https://open-meteo.com/en/terms)・[データライセンス](https://open-meteo.com/en/licence)や[ODPTの利用条件](https://www.odpt.org/)等を確認してください。
