# 開発ガイド

対象は羽田発・八丈島着のANA3便です。運航参考スコアは、似た風の実績と気象リスクを組み合わせた参考値で、将来の運航確率や飛行の安全性ではありません。現行ルールは[計算仕様](forecast_spec.md)を参照してください。

## セットアップとテスト

CIと同じPython 3.12を使い、コマンドはリポジトリのルートで実行します。

```bash
git clone https://github.com/toyo1621/8jo-flight-forecast-bot.git
cd 8jo-flight-forecast-bot
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt -c requirements.lock
python -m pytest -q
python -m ruff check .
```

Windows PowerShellでは作成を `py -3.12 -m venv .venv`、有効化を `.\.venv\Scripts\Activate.ps1` で行います。pytestはBigQueryと外部APIをモックするため、通常は認証なしで実行できます。FlaskとPages相当の生成は[Webの手順](web.md)へ。

## コードの入口

| 場面 | 参照先 |
| --- | --- |
| 便、到着時刻、予報参照時刻、空港座標、係数 | [app_config.py](../flight_forecast/app_config.py) |
| 気象入力と各モデルの組み立て | [web_app.py](../flight_forecast/web_app.py)、[外部APIクライアント](../flight_forecast/clients/) |
| 候補の選定・点数の計算 | [history_selection.py](../flight_forecast/history_selection.py)、[forecast_engine.py](../flight_forecast/forecast_engine.py) |
| 運航結果の収集、入力ステータス、BigQuery | [data_collector.py](../flight_forecast/data_collector.py)、[flight_metadata.py](../flight_forecast/flight_metadata.py)、[bigquery_storage.py](../flight_forecast/bigquery_storage.py) |
| HTMLの生成と画面表示 | [build_static.py](../flight_forecast/build_static.py)、[presentation.py](../flight_forecast/presentation.py)、[templates/](../templates/)、[static/](../static/) |

### 変更時に守ること

- スコアの基になる実績は対象3便で共通です。過去便の便番号では候補を絞りません。有効な風や履歴が足りない場合は「算出不可」のままにします。
- 日付や確定状態を確認できない結果を欠航に変換せず、欠測を0で置き換えません。確定結果と気象の取得可否は分け、記録済みの既知値を不明値で上書きしません。[収集結果の整合性](collection_outcomes.md)を参照してください。
- 過去の公開予測は値と来歴を保存します。現在の係数で再計算しません。スコアの定義を変えるときは設定版と回帰テストを更新し、公開後はマニフェストとHTMLを照合します。

## データ収集と手動管理

設定は[.env.example](../.env.example)を参照。ODPTのキーとBigQueryのApplication Default Credentialsは手元の環境で管理し、Gitには入れません。既存の本番プロジェクトではなく、権限を絞った検証用データセットで試してください。

- `python -m flight_forecast.data_collector --demo`: 保存せず収集処理の動きを確認。
- `python -m flight_forecast.data_collector`: 通常収集。確認済みの結果をBigQueryに保存する運用コマンドです。
- `python -m flight_forecast.import_user_csv --csv <CSV>`: 旧データの移行用。CSVはPages生成・予報計算の入力ではなく、取り込み先はBigQueryです。CSVの場所とコマンドの既定値は従来どおりです。
- バックフィル、リプレイ、ステータス整理、公開後の確認は[運用手順](operations.md)へ。操作によってはBigQueryを書き換えるため、対象・環境・読み取りモードを先に確認します。

## 他の島に展開するとき

1. **路線を決める。** 出発・到着空港、便番号、時刻、季節ダイヤを確認します。便設定・空港座標だけでなく、収集対象・表示文面・公開先にも八丈島固有の設定があります。
2. **データを探す。** 便ごとの実績と、到着空港付近の同じ時刻の気象が必要です。ODPT等で対象路線・日付・確定結果を取れるか、取得・公開・再配布条件も確認します。運航結果、予報、観測、補完値を混同しないよう、時刻と出典を残します。
3. **現地データで検証する。** 風向・風速・視程などを照合し、別の島で八丈島の係数をそのまま使わないようにします。以前の日の実績だけで予測を作り、実績が少ない条件では無理に数値を出しません。
4. **別の環境で試す。** 自分のデータセット・公開先・認証に分け、既存の台風影響APIが対象空港に適さなければ、その処理は流用しません。[公開時のチェック](operations.md#公開後確認)も参考にしてください。

まだデータ源を探している段階でも、[お問い合わせ](https://forms.gle/7m2JsHjdi2dNe4Rk6)いただければ、八丈島版で試した収集・検証・公開の進め方をお伝えします。
