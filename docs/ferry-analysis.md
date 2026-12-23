# 三御八航路の分析用 BigQuery

`Archive and evaluate ferry forecasts` は GitHub Pages の公開とは独立した処理。船の公開や運航スコアは分析テーブルを参照しない。既存の Google Cloud 連携を使い、東京リージョンの `hachijo-flight-forecast.flight_forecast` に以下のテーブルを作成する。飛行機のテーブルは読み書きしない。

| テーブル | 1行の単位 | 主な項目 |
| --- | --- | --- |
| `ferry_analysis_predictions` | 寄港日・島・朝昼・取得時刻 | 現行の欠航推定値、点数、前回案、試作値、検証の種類、分析コードのSHA |
| `ferry_analysis_sea` | 寄港日・航路上の時刻・取得時刻 | 往復9地点の波高・周期・波向、八丈島9時の海面気圧、取得できた風浪・うねり・表層流・推定波力 |
| `ferry_analysis_outcomes` | 寄港日・島・朝昼 | 欠航フラグ、寄港時の港名、確認時刻と記録元 |
| `ferry_analysis_backtests` | 月・対象・モデル | 過去検証の月別件数と誤差計算用の合計。今後の成績には含めない |

全時刻は日本時間で日付を判定する。BigQuery の TIMESTAMP は絶対時刻。八丈島は朝の到着、三宅島と御蔵島は朝と昼を分ける。同一時刻の入力を再処理しても追加しない。予測値は変更せず、同じ時刻・同じ現行値で試作値だけ欠けている場合は後から補える。実績については新しい確認で変更が判明したものだけ訂正する。異なるラベルやスキーマの同名テーブルでは処理を中止する。

## 取得と集計

- 9時17分と21時47分に公開ページの海況と直近の出港前キャッシュを読み、23時17分にも出港前の取りこぼしを確認する。GitHub Actions の予定時刻には遅延があり得る。全更新の保存は保証しない。サイトへのデータ書き戻しはない。
- `captured_at` は元の予報の取得時刻。 `lead_days` は取得日から寄港日までの日数で1〜11。寄港前日22時30分以降に取得された当該便の予報は集計から除く。判定保留は NULL。試作値はキャッシュにある同じ寄港日・取得時刻のものだけを使う。
- 現行値は対になる試算記録があればその値を使い、その他は取得済みの予報から分析時点のコードで再計算する。 `analysis_sha` は分析コードの版。実際の掲載履歴を証明するものではない。 `base_risk` は表示の上下限を掛ける前の欠航推定値で、`model_score` は上下限を適用した運航スコア。欠航発表などの公式表示は計算に使わない。
- 9時17分に「東京諸島の運航記録」の前日までの35日間を再確認する。島行きを朝、島発を昼の代理とし、港名付きの〇と×のみを採用。空欄、調査中、港名不明は未確定扱い。欠航と抜港の区別や原因の特定はできない。公式の確定履歴とは限らない。重複日付や島名の不一致はその月を保留し、ジョブに失敗を表示する。
- 海況は公開ページと同じ Open-Meteo 経由の ECMWF WAM と補助予報を使用。波向は波の来る方位。風浪、うねり、表層流などは参考データで、欠測は0に変換しない。
- 既存の月別集計は[2026年12月23日の検証](https://github.com/toyo1621/8jo-flight-forecast-bot/actions/runs/51251820302)と同じ135行。4月14日〜12月20日、八丈島のみ12月19日まで。2予報比較の `mikura_pm_paired` は昼の部分集合。`SUM(sum_p2 - 2*sum_p_cancelled + cancelled) / SUM(n)` がブライアスコア。同じ対象の異なるモデルを合算しない。

## 分析の実行

GitHub Actions の当該ワークフローで main を選択する。 `full` は全処理、`snapshots` は予報収集を行う。読み取り専用の `report-all`、`report-season`、`report-wave` はそれぞれ全体・季節別・波向8方位別で、過去365日分を集計する。出力は島・朝昼・リード日数・検証の版ごとの集計値に限定。1クエリ当たりの課金対象バイト数は64 MiBを上限とする。上限は利用料の無料保証ではない。

`ops/ferry_analysis/evaluation.sql` は、対象ごとに最後の予報を1件だけ採用し、未確定・保留を除く。試作との比較には `paired_brier` と `trial_brier`、`paired_missed` と `trial_missed`、`paired_false_alerts` と `trial_false_alerts` を使う。試作がない便を試作の成績に含めない。欠航推定値0.5以上を欠航側とする検証用の区分は公開画面の色分けと異なる。

見逃しと空振りを詳しく調べる場合は、同じ SQL の `matched` までを使い、後続の集計を次に置き換える。 `@start` と `@end` は寄港日の範囲。

```sql
SELECT arrival_date, island, leg, lead_days, captured_at, base_risk, trial_risk,
       IF(y = 1, '見逃し', '空振り') AS error_type,
       wave_m, wave_from_deg, period_s, pressure_hpa, swell_m, current_mps, port
FROM matched
WHERE (base_risk >= 0.5) != (y = 1)
ORDER BY arrival_date DESC, island, leg, lead_days
```
