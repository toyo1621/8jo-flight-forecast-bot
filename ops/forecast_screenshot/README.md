# 八丈島便の投稿用スクリーンショット

公開トップページをChromiumで開き、スクロールバーを含めず、横幅980 CSS px・倍率2でPNGを保存します。撮影時に公開中の予報を使用します。予報の更新、予約、Xへの投稿は行いません。

Python 3.12、Playwright、Chromium、日本語フォント（Noto Sans CJK JPなど）を使います。サイト用の仮想環境とは別に用意できます。システムの `chromium` があれば優先し、なければPlaywrightのChromiumを使います。

```sh
python3 -m pip install playwright
python3 -m playwright install chromium
python3 ops/forecast_screenshot/capture.py
python3 ops/forecast_screenshot/capture.py --mode both --output-dir /tmp/flight-shots
```

- `auto`（既定）は日本時間で当日の最終便の到着予定時刻から30分を過ぎるか、当日3便すべてが「予測表示終了」になると夜用を選びます。投稿時刻や出発時刻の判定は含みません。
- `day` は「便ごとの運航目安」から、`night` は「明日」の見出しから撮影します。`both` は同じ公開画面で両方の範囲を確認できます。
- 昼夜とも、3〜10日先の早見表（8日分）の下の注意書きと「気象データ：気象庁・GFS・ECMWFほか（Open-Meteo経由）」の行まで写します。公開画面の基準日が今日と一致しない場合や、必要な行や出典がない場合は保存せずに終了します。
- 既定の保存先は `dist/screenshots/`、ファイル名は撮影日時（日本時間）と昼夜区分を含みます。予報取得時刻は画面外なので標準出力に表示します。
