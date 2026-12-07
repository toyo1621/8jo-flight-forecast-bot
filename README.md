# 羽田発・八丈島行き フライト運航統計参考値

[![CI](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/ci.yml)
[![Pages](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/pages.yml/badge.svg)](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/pages.yml)
[![Data Collection](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/data_collection.yml/badge.svg)](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/workflows/data_collection.yml)

羽田空港から八丈島空港へ向かうANA便について、対象3便の過去の運航実績と気象情報、現在の気象予報を組み合わせ、運航参考スコアを表示する個人のデータ分析プロジェクトです。

**公開サイト:** [八丈島便 運航の目安](https://toyo1621.github.io/8jo-flight-forecast-bot/)

> [!IMPORTANT]
> 表示する数値は、過去の類似事例とリスク補正から算出する参考スコアです。将来の運航確率や、飛行の安全性を示すものではありません。移動の予定や安全上の判断には、気象庁等の公式情報とANAの最新運航情報を利用してください。

## なぜ作ったのか

八丈島で暮らす私にとって、「飛行機はどれくらい飛ぶのか」「自分の予定日に飛びそうか」という過去の運航率や今後の見通しは、暮らしの中で繰り返し向き合う課題です。島外への移動や来島者を迎える予定を考えるときにも、運航の見通しが気になります。

データを集めて身近な課題を分析してみたいという興味から、趣味として個人で開発を始めました。八丈島便の運航実績と気象条件を蓄積し、「似た条件では過去にどうなっていたか」を見られるようにしています。島で暮らす人、島を訪れる人、来島者を迎える人にとって、状況を理解するための参考になればと考えています。

## 大切にしていること

- データの出典、計算方法、判断できない条件を説明し、参考スコアと公式の運航情報を区別します。
- 公開時のスコアとその後の運航結果を比較できるようにし、元の公開値を後から結果に合わせて書き換えません。
- データ不足や欠測を隠さず、分析方法を検証しながら改善を続けます。気象条件と欠航の関係だけで、欠航原因を断定しません。
- 現在は個人で無料公開し、収益化よりもデータの蓄積、分析の検証、地域への還元、利用者からの意見を大切にしています。

## 今後について

将来的には、地域の事業者にも役立つ分析や情報提供を検討しています。まずは無料公開を通じて利用場面を知り、検証と改善を積み重ねます。法人向けの情報提供や外部サービスへの組み込みは将来の構想であり、提供範囲を広げる際は、法制度とデータ提供元の利用条件を確認します。

## 主な機能

- ANA1891・ANA1893・ANA1895について、当日から10日後までの運航統計参考値を表示
- 便カードの主表示にJMA主予報、比較欄にGFS・ECMWF・JMAの統計参考値を表示
- 運航統計参考値に「◎」「〇」「△」「×」の記号を付与
- GFS・ECMWF・JMAはSVG旗アイコン付きで表示
- 風向、風速、最大瞬間風速、低層雲量、視程、降水量、気圧を考慮
- 各便の「詳しく見る(運航実績・気象情報)」から、詳しい気象情報と対象3便共通の類似気象条件における過去実績10件を表示
- 過去実績を16方位と風速帯に分け、平均風速・最大瞬間風速ごとの欠航傾向を件数付きで表示
- GFS・ECMWFアンサンブル予報による天候信頼度A〜Eを表示
- 気象庁(JMA)のGSM・MSM予報を主予報として統計参考値を計算
- 日本周辺の短期予報ではJMAを主軸としつつ、GFS・ECMWFも比較材料として表示
- 外部の台風影響目安（JMAモード）から日別の飛行機向け影響度を取得し、「台風接近リスク」を表示
- 運航統計参考値60%未満の便をオレンジで強調（警告の有無とは独立）
- PC・スマートフォン対応のシンプルなWeb UI
- GitHub Pagesで公開し、JST 06時台〜21時台は毎時、夜間は00:17・03:17に自動更新。07:30・18:30の投稿に向け、該当する時間帯は07:07・18:07に前倒し（実行や公開反映が遅れる場合があります）
- Open-Meteo障害時のエラー表示と信頼度の暫定評価
- 当日の対象3便は、表示対象時刻を過ぎた場合も「終了」として残し、欠測便も「算出不可」と理由付きで表示
- Cloudflare Web Analytics障害時も予報公開を継続し、アクセス数は前回値を`stale`または`unavailable`として表示
- CI、データ品質チェック、Dependabot、Issueテンプレートによる運用保守

## ディレクトリ構成

```text
flight_forecast/   Python本体（予測・収集・保存・公開・管理コマンド）
  clients/        外部APIクライアント
tests/            オフラインの単体・統合・ワークフローテスト
templates/        HTMLテンプレート
static/           CSS・JavaScript・画像
docs/             計算仕様・運用手順・設計資料
.github/          CI・収集・Pages公開のワークフロー
```

コマンドはリポジトリ直下で実行します。静的生成は
`python -m flight_forecast.build_static`、収集は
`python -m flight_forecast.data_collector`、テストは`python -m pytest -q`です。
旧来の`python ファイル名.py`は、`python -m flight_forecast.モジュール名`へ変更してください。
`.cache/`と`dist/`は従来どおり直下に生成されます。移行用CSVの位置も維持しています。

## システム構成

```mermaid
flowchart LR
    O[ODPT API] --> C[運航実績収集]
    M[JMA GSM・MSM<br>Open-Meteo経由] --> P[運航統計参考値エンジン]
    E[GFS・ECMWF アンサンブル] --> P
    T[台風影響目安 JMAモード] --> P
    C --> Q[(BigQuery)]
    Q --> P
    P --> B[静的サイト生成]
    B --> G[GitHub Pages]
```

GitHub Actionsが次の処理を行います。

1. Open-Meteo経由でJMAのGSM・MSM主予報と、GFS・ECMWFアンサンブル予報を当日を含む11日分（10日後まで）取得
2. 台風影響目安サイトのJMAモードから日別の飛行機向け影響度を取得
3. BigQueryから過去の運航実績と気象情報を取得
4. 便ごとの運航統計参考値、天候信頼度、類似過去実績を計算
5. `flight_forecast/build_static.py`でHTMLとCSSを`dist/`へ生成
6. GitHub Pagesへデプロイ

収集ではODPT・気象APIのraw応答を秘匿情報除去後にBigQueryへ保存し、便ごとの確定結果だけを本表へ保存します。未確定・日付不明の情報は実績にしません。気象欠測でも確定結果は保持します。移行と運用は[収集結果の整合性](docs/collection_outcomes.md)を参照してください。

Pagesの静的生成時には、JMA・GFS・ECMWFの各統計参考値と予測時点のデータ来歴を、内容ハッシュで重複排除した不変レコードとしてBigQueryの`prediction_snapshots`へ保存します。HTML生成前の行は`prediction_publications`で`candidate`として記録し、公開URLのHTTP応答とartifact IDを確認できた行だけを`published`へ更新します。取得時刻が分からない旧データは`unknown`として、後続の時系列評価で現在の予報と混ぜません。

公開成果物には`build-manifest.json`を含め、artifact ID、コードSHA、設定版、生成時刻、snapshot ID一覧を確認できます。公開確認ではキャッシュを避けたURLでトップHTMLと`build-manifest.json`の両方を照合し、Pagesの反映遅延を上限付きで約2分30秒待ちます。それでも一時的に失敗した場合は、Actionsの`Retry publication confirmation`へ同じartifact IDを入力し、再デプロイせずに公開確認とBigQuery反映だけを再実行します。ローカルでは`python -m flight_forecast.publish_prediction_snapshots --artifact-id <id> --public-url <url>`でも同じ処理を実行できます。

週次Actionsで実績と結合した公開値を時系列分割で検証し、モデル別・便別・リード日別のBrier score・信頼度曲線・ベースライン比較をartifactとして保存します。評価データ不足は精度0や推測値に置き換えず、`insufficient_data`として報告します。評価の定義は[`docs/evaluation.md`](docs/evaluation.md)にまとめています。

`.github/workflows/pages.yml`は、JST 06時台〜21時台は毎時17分（07時・18時は07分）、夜間は00:17・03:17に実行する設定です。定期更新と収集後の再公開では、同一SHAのCI成功を確認したうえで公開用依存だけを使用します。コード変更時と通常の手動実行では、同じPages経路内でも全テストとLintを実行します。診断レポートとPages成果物の保持期間は30日です。GitHub Actionsのスケジュール実行や公開反映が遅れる場合があります。

## データソース

### 運航情報

[公共交通オープンデータセンター（ODPT）](https://www.odpt.org/)から、対象便の運航ステータスを取得します。ODPT APIの利用にはAPIキーが必要です。

### 気象情報

[Open-Meteo](https://open-meteo.com/en/docs/jma-api)経由で、気象庁(JMA)のGSM・MSMモデルから八丈島空港周辺（緯度33.115、経度139.782）の次のデータを取得します。

- 風向
- 風速
- 最大瞬間風速
- 低層雲量
- 視程
- 降水量
- 気圧
- GFS・ECMWFアンサンブル予報

主予報にはOpen-Meteoの`jma_seamless`を指定します。これは日本周辺では高解像度のMSM、先の期間では全球GSMをつなぐ予報です。JMAモデルが直接提供しない最大瞬間風速と視程だけは、リスク項目を失わないようOpen-Meteo標準予報で補完します。GFS・ECMWFの62通りのアンサンブルは天候信頼度と比較用の統計参考値に使用します。

### 台風影響度

[八丈島・東京方面 台風影響目安](https://8jo-typhoon-ensemble.toyo1621.workers.dev/?source=jma)の公開JSON APIをJMAモードで取得し、日別の`targets.flight.riskLevel`と公式進路の有無を区別します。対象台風がいない場合の影響度は「広域の気象影響（参考）」と表示し、進路未確認の場合と同様に台風補正を行いません。当日を含む11日分が必要です。取得できない日を`low`とはみなさず、その日は補正を適用しない旨を画面に表示します。API全体の取得に失敗した場合のみ、7時間以内のキャッシュがあれば前回の影響度を使用します。

### 過去データ

過去の運航実績と対応する気象情報は、`hachijo-flight-forecast.flight_forecast.flight_weather_logs`としてBigQueryだけに保存します。レコードは`date + flight_number`で識別し、不要な連番IDは使用しません。SQLダンプはリポジトリから削除し、再コミット防止のため`.gitignore`にも登録しています。CSVは移行入力として一時的に残していますが、実行時の参照先や配信元には使用しません。

過去の視程・1時間降水量の欠損はOpen-Meteo Historical Forecastで補完し、`visibility_source`・`precipitation_source`に出典を保存します。補完値は空港の実測観測ではなく、過去の数値予報モデル値です。降水量は各便の基準時刻におけるmm/hで保存します。

公開サイトの「風向・風速別の欠航傾向」は、風向・平均風速・最大瞬間風速がそろった運航実績だけを集計します。平均風速と最大瞬間風速は別々に7区分へ分けます。欠航理由が未確認の記録も含むため、表示する割合は風による欠航確率ではなく、その風の条件で発生した全欠航・引き返しの割合です。5件未満の区分は割合を表示せず「データ不足」とします。

「視程・低層雲量・降水量別の欠航傾向」は、運航結果が確定した対象3便をBigQueryから別に読み、各気象項目を独立した母数で集計します。視程は1・2・3・5km、低層雲量は25・50・75%、降水量は0・1.5・6mm/hで区分し、5件未満は割合を隠します。気象値は予定時刻付近に保存された予報・補完値で空港の実測値ではなく、示すのは当該条件の全欠航・引き返しの割合です。気象原因と確認された欠航率や将来の欠航確率と解釈しません。

## 運航統計参考値の計算

`flight_forecast/forecast_engine.py`は、対象3便共通の実績から、予報された風向・平均風速・最大瞬間風速に近い過去レコードを段階的に検索します。過去便の便番号は候補の絞り込みに使いません。

画面の主予報にはOpen-Meteo経由のJMA GSM・MSMモデルを使用します。便カードと詳細画面の比較欄にはGFS・ECMWF・JMAを併記し、JMA欄は主予報と同じ値を表示します。コード上の`probability`は既存互換のフィールド名であり、統計的に校正された確率を意味しません。

1. 風向差30度以内、風速差3 m/s以内
2. 該当データが5件未満なら、風向差45度以内、風速差5 m/s以内
3. 条件を最大まで広げても有効な履歴が5件未満なら、統計参考値を算出せず「算出不可」と表示

運航結果を次の重みで集計します。

| 運航結果 | 重み |
| --- | ---: |
| 運航・遅延・運航(条件付) | 1.00 |
| 欠航・条件付き→引返欠航 | 0.00 |

未取得・空欄・未対応ステータスは0点として扱わず、保存と集計の両方から除外します。

履歴不足時は`calculation_status=insufficient_history`、`probability=null`として扱い、気象補正・台風補正・記号・色・モデル比較の数値へ変換しません。十分な履歴がある場合だけ、段階的に絞り込んだレコードから統計参考値を計算します。

欠航理由は天候・運航・空港・その他・未知を別カテゴリで保持します。理由の出所・観測時刻・分類信頼度もnullableで保存し、出所不明の旧行は不明のまま扱います。未確認の欠航を天候起因へ推測変換せず、外部評価では全件と天候起因限定、条件付運航の扱いを変えた感度分析を分けます。

さらに視程不良、降水、低層雲、強風・突風、台風接近リスクの条件で参考値を補正します。低層雲量80%超では0.9、95%以上では0.75を掛けます。航空会社都合や機材繰りなど気象以外の要因を考慮し、表示上限は97%です。

視程3 km以上5 km未満で0.9、2 km以上3 km未満で0.8、1 km以上2 km未満で0.7、1 km未満で0.6を掛けます。降水は1.5 mm/h以上6 mm/h未満を「降水注意弱」として0.85、6 mm/h以上を「降水注意強」として0.7を掛けます。突風は10〜15 m/s未満・15〜20 m/s未満・20 m/s以上をそれぞれ小0.975・中0.925・大0.80、平均風速は4〜6.5 m/s未満・6.5〜10 m/s未満・10 m/s以上をそれぞれ小0.975・中0.95・大0.90とします。注意表示は該当するものをすべて表示します。

風の係数は、同じ平均風速を使う南風・強風のうち厳しい方だけを選び、それと突風の係数を合成します。厳しい方はそのまま適用し、もう一方は減点幅を半分にします。例えば南風0.80・強風0.90・突風0.925なら、強風は重ねず、`0.80 × {1 − (1 − 0.925) × 0.5} = 0.77`です。片方だけが該当する場合はその係数を適用し、同じ係数同士でも一方だけを半減します。追加減点の重み0.5は検証中の仮説値です。保存する個別係数は半減後の実効値とし、過去の公開値は書き換えません。

公式進路が確認できた場合の台風接近リスクは、外部サイトの日別の飛行機向け影響度から判定します。`low`は補正なし、`medium`はリスク小として0.9、`high`はリスク中として0.8、`severe`はリスク大として0.7を、因子内訳が取得できる場合だけJMA主予報、GFS、ECMWFの表示値に掛けます。進路情報のない旧キャッシュや因子内訳を失った応答は注意表示だけにし、同じ日の全便へ同じ影響度を適用します。適用前後の値と外部因子は予測スナップショットへ保存します。

これらのしきい値、補正倍率、表示色の境界値、信頼度A〜Eの境界値は`flight_forecast/app_config.py`に集約しています。

風向120°〜240°かつ平均風速4 m/s以上では「南風リスク」を表示して係数を適用します。風速4〜6.5 m/s未満・6.5〜9 m/s未満・9 m/s以上を小0.95・中0.90・大0.85とし、風向120°〜190°では1段階上げ、最大で特大0.80とします。これらは公式な運航基準ではなく、蓄積データとの相関を継続検証するための仮説的なしきい値です。詳細は[`docs/forecast_spec.md`](docs/forecast_spec.md)を参照してください。

## 予報シナリオの一致度A〜E

Open-MeteoのGFS・ECMWFアンサンブル予報をモデル別に扱い、複数の気象シナリオごとに統計参考値を再計算します。各モデルの中央80%に含まれる参考値の幅が狭いほど一致度を高く表示します。GFSとECMWFはpoolせず、利用可能モデルの最悪gradeを要約します。モデルごとにmember数、期待数、欠測率、JMA baselineで固定した変数を表示・保存し、片方のみ成功した場合はpartial、必要member不足は評価不可とします。

| 信頼度 | 統計参考値の予測幅 | 意味 |
| --- | ---: | --- |
| A | 10ポイント以内 | 高い |
| B | 20ポイント以内 | やや高い |
| C | 30ポイント以内 | 標準 |
| D | 40ポイント以内 | 低め |
| E | 40ポイント超 | 低い |

これはモデル内のシナリオばらつきを示す指標であり、実際の運航を保証する精度評価や信頼区間ではありません。必要memberが不足した場合はA〜Eを作らず、lead timeは別の注意情報として表示します。

便カードと詳細画面には、GFS・ECMWFそれぞれ31メンバーから算出した統計参考値の中央値と、JMA主予報と同じ統計参考値を併記します。モデル差そのものを運航リスクとは判定しません。

## 画面表示のルール

- 便カードの参考スコアが60未満の場合のみ、枠とスコアをオレンジで表示します。
- 便カードの主予報値には`(JMA主予報 / 過去実績×リスクによる参考スコア)`を添えます。
- 便カードにはGFS・ECMWF・JMAの比較用統計参考値を表示し、各モデル名の横にSVG旗アイコンを表示します。
- 統計参考値の左には記号を表示します。95%以上は`◎`、75%以上は`〇`、35%以上は`△`、35%未満は`×`です。
- 詳細画面は`詳しく見る(運航実績・気象情報)`から開きます。
- 「南風注意」「強風注意」「突風注意」「低層雲の影響注意」などの警告表示と、カードの色は別々に判定します。
- 当日の便は到着予定時刻から30分を過ぎると「終了」として表示し、次の便や別日の予測を「今日」と誤表示しません。
- 詳細画面の類似過去実績は対象3便共通で選び、計算と同じ候補から突風の近さを重視した風条件の近い順に最大10件を表示します。

## 気象業務法への配慮

本プロジェクトは、気象現象そのものを独自に予報することを目的としていません。第三者が提供する気象予報データを入力とし、過去の運航実績との類似性とリスク補正から運航参考スコアを表示する試験的な取り組みです。

気象庁は、数値予報モデルの結果について、加工や表示方法によっては独自の予報と見なされる可能性があると案内しています。本サイトでは、公式予報や航空会社の判断と誤認されないよう、データ出典、算出方法、参考値であることを明示しています。

この説明は法的助言や適法性の保証ではありません。個人開発・無料公開であることだけで、許可や利用条件の確認が不要になるとは考えていません。機能、対象範囲、利用目的、商用化方針を変更する際は、必要に応じて気象庁等やデータ提供元へ確認します。

- [気象庁「予報業務の許可について」](https://www.jma.go.jp/jma/kishou/minkan/kyoka.html)
- [気象庁「予報業務許可についてよくお寄せいただくご質問」](https://www.jma.go.jp/jma/kishou/minkan/q_a_m.html)

## ローカル環境のセットアップ

Python 3.10以上を推奨します。

```bash
git clone https://github.com/toyo1621/8jo-flight-forecast-bot.git
cd 8jo-flight-forecast-bot
python -m venv .venv
```

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

macOS / Linux:

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
```

## Webサイトの実行

Flask開発サーバーを起動します。

```bash
flask --app flight_forecast.web_app run
```

ブラウザで<http://127.0.0.1:5000/>を開きます。

GitHub Pagesと同じ静的サイトを生成する場合:

```bash
python -m flight_forecast.build_static
```

生成結果は`dist/index.html`へ出力されます。

## 運航データの収集

`.env.example`を`.env`へコピーし、ODPT APIキーを設定します。

```ini
ODPT_API_KEY=your_odpt_api_key_here
```

デモモード:

```bash
python -m flight_forecast.data_collector --demo
```

通常収集:

```bash
python -m flight_forecast.data_collector
```

通常収集は当日・前日の対象便を照合し、日付と確定状態を検証できた便から保存します。予定・遅延中を運航実績へ変換しません。気象取得失敗は運航結果と独立に記録し、既存気象値をNULLで上書きしません。管理者訂正は保護し、競合は監査記録へ残します。JST 09:23・14:23・18:23・21:23に収集します（GitHubの遅延・実行抜けはあり得ます）。

過去に保存された未取得・未対応ステータス行だけを削除する場合:

```bash
python -m flight_forecast.data_collector --cleanup-only
```

過去のCSVを取り込む場合:

```bash
python -m flight_forecast.import_user_csv --csv path/to/past_flights.csv
```

CSV取り込み先もBigQueryだけです。`運航`と旧表記の`通常`は`運航`、`条件付→運航`・`条件付き運航`・`条件付き→就航`は`運航(条件付)`として保存します。通常運航か条件付き運航か判別できない場合も、飛んだ事実だけを示す`運航`を使用します。`欠航(強風)`のような括弧内の理由は`status_reason`へ分離します。Open-Meteo Archiveの取得失敗・欠測時は全件を中止し、不完全な行を保存しません。過去視程は`flight_forecast/backfill_bigquery_visibility.py`、過去降水量は`flight_forecast/backfill_bigquery_precipitation.py`でHistorical Forecastから補完します。降水量補完は既定でdry-runとなり、`--apply`を付けた場合だけNULL行を更新します。

## テスト

```bash
python -m pytest -q
python -m ruff check .
```

Web表示、信頼度計算、外部API障害時の表示、ヘルスチェックを検証します。

データ品質チェック:

```bash
python -m flight_forecast.data_quality --format markdown --output data_quality_report.md --fail-on error
```

GitHub Actionsでは、BigQuery上の重複、未知ステータス、未知便名、日付形式不正、欠航理由欠損、気象欠測をチェックし、Step Summaryとartifactにレポートを残します。

## 運用・セキュリティ

- GitHub ActionsはCI、CodeQL、Pages公開、日次収集の4系統で実行します。各workflowにはtimeoutを設定し、実行が長時間ぶら下がらないようにしています。
- Google Cloud認証はWorkload Identity Federationを使い、サービスアカウントJSONキーは保存しません。
- `ODPT_API_KEY`はGitHub Secretsで管理し、`.env`や認証ファイルはコミットしません。
- 依存関係はDependabotで週次確認し、CIでは`pip-audit`、定期実行ではCodeQLを使って既知脆弱性とコード上の問題を検査します。
- データ修正と運用障害はGitHub Issueテンプレートで記録できます。

詳細は[`SECURITY.md`](SECURITY.md)、[`docs/operations.md`](docs/operations.md)、[`docs/architecture.md`](docs/architecture.md)、[`docs/nfr_scorecard.md`](docs/nfr_scorecard.md)を参照してください。

## 主なファイル

| パス | 役割 |
| --- | --- |
| `flight_forecast/web_app.py` | Flaskアプリ、取得・キャッシュ・表示のオーケストレーション |
| `flight_forecast/clients/` | Open-Meteo・台風影響度APIのHTTPクライアントとレスポンス解析 |
| `flight_forecast/ensemble_evaluation.py` | memberを一度だけ評価し、モデル別集計を導出 |
| `flight_forecast/ensemble_quality.py` | モデル別のアンサンブル品質・欠測要約 |
| `flight_forecast/app_config.py` | 予報日数、確率しきい値、補正倍率などの共通設定 |
| `flight_forecast/forecast_cache.py` | Open-Meteo取得失敗時に使う前回予報キャッシュ |
| `flight_forecast/presentation.py` | 便カード・詳細画面向けの表示用データ整形 |
| `flight_forecast/forecast_engine.py` | 対象3便共通の過去実績に基づく運航統計参考値の計算 |
| `flight_forecast/build_static.py` | GitHub Pages用の静的HTML生成 |
| `flight_forecast/data_collector.py` | 当日の運航・気象情報の収集 |
| `flight_forecast/bigquery_storage.py` | BigQueryの読み書き |
| `flight_forecast/bigquery_schema.py` | BigQuery設定、スキーマ、テーブル作成 |
| `flight_forecast/data_quality.py` | BigQueryのデータ品質チェック |
| `flight_forecast/backfill_bigquery_visibility.py` | 過去の視程欠損を補完 |
| `flight_forecast/backfill_bigquery_precipitation.py` | 過去の1時間降水量欠損をdry-runまたは補完 |
| `flight_forecast/import_user_csv.py` | 過去運航実績の取り込み |
| `templates/index.html` | WebページのHTML |
| `static/styles.css` | Webページのスタイル |
| `static/flags/*.svg` | GFS・ECMWF・JMA表示用の旗アイコン |
| `.github/workflows/pages.yml` | 日中毎時・夜間3時間間隔のPages更新 |
| `.github/workflows/data_collection.yml` | 日次のデータ収集 |
| `SECURITY.md` | 秘密情報・依存更新・インシデント対応方針 |
| `.github/ISSUE_TEMPLATE/` | データ修正・運用障害の受付テンプレート |

AIエージェント向けの実装・運用ガイドは[`README_AI.md`](README_AI.md)を参照してください。

## 現在の制約と今後の予定

- 参考スコアは蓄積済みデータの量と品質に依存します。
- 気象以外の機材繰り、乗員、空港運用などは予測できません。
- Open-MeteoやODPTの仕様変更・障害の影響を受けます。
- 過去データの保存・参照先はBigQueryだけです。CSVは移行完了後に削除する予定です。
- 統計参考値は校正済み確率ではありません。週次の時系列外部評価でBrier score・ECE・信頼度ビン・ベースラインを記録していますが、サンプル不足時は`insufficient_data`とし、運航保証や信頼区間とは解釈しません。

## ライセンス

ソースコードは[MIT License](LICENSE)で公開しています。外部サービスから取得した気象・運航データに、このライセンスがそのまま適用されるわけではありません。

外部データの利用、転載、商用利用、外部サービスへの組み込みには、各提供元の利用規約・ライセンス・帰属表示の条件を確認してください。無料のサイト連携であっても、提供先の利用目的によって確認が必要です。

- [Open-Meteoの利用規約](https://open-meteo.com/en/terms)
- [Open-Meteoのデータライセンス](https://open-meteo.com/en/licence)
- [公共交通オープンデータセンター](https://www.odpt.org/)
