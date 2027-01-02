import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from flight_forecast.build_static import add_brand_assets, build_site
from flight_forecast.validate_static_site import validate_site


@pytest.fixture(autouse=True)
def stub_detailed_history():
    history = [
        {
            "date": "2026-08-23",
            "flight_number": "ANA1891",
            "status": "運航",
            "wind_direction": 180.0,
            "wind_speed": 5.0,
            "wind_gusts": 12.0,
        }
    ]
    visibility_history = [
        {"date": "2026-08-23", "flight_number": "ANA1891", "status": "運航",
         "visibility": 4.3, "cloud_cover_low": 65.0, "precipitation": 0.0},
        {"date": "2026-08-24", "flight_number": "ANA1893", "status": "欠航",
         "visibility": 1.3, "cloud_cover_low": 90.0, "precipitation": None},
    ]
    with (
        patch("flight_forecast.ferry.fetch_ferry_weather", side_effect=TimeoutError),
        patch("flight_forecast.build_static.load_operations", return_value={}),
        patch("flight_forecast.build_static.fetch_detailed_history", return_value=history),
        patch("flight_forecast.build_static.fetch_visibility_history", return_value=visibility_history),
    ):
        yield history


def test_completed_today_does_not_publish_this_months_saved_result(tmp_path):
    from flight_forecast.web_app import build_daily_forecasts

    now = datetime(2026, 9, 6, 22, tzinfo=timezone(timedelta(hours=9)))
    days = build_daily_forecasts({"2026-09-06T08:00": {}}, current_time=now)
    archive_rows = [{
        "forecast_target_date": "2026-09-06", "flight_number": number,
        "model": "jma_seamless", "probability": 75,
        "publication_status": "published", "calculation_status": "available",
        "prediction_generated_at": "2026-09-06T06:00:00+09:00",
        "outcome_status": "運航" if number == "ANA1891" else None,
    } for number in ("ANA1891", "ANA1893", "ANA1895")]
    def sample_stats(count):
        return {
            "days": [
                {"date": f"2026-09-0{day}", "label": f"9/{day}", "pageviews": count}
                for day in range(1, 8)
            ],
            "generated_at": "2026-09-07T12:00+09:00",
            "status": "available",
        }

    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value={
            "weather": {}, "ensembles": {}, "typhoon_impacts": {}, "notices": [],
        }),
        patch("flight_forecast.build_static.build_daily_forecasts", return_value=days),
        patch("flight_forecast.build_static.build_prediction_snapshot_rows", return_value=[{"snapshot_id": "s"}]),
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1),
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=1),
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=archive_rows),
        patch("flight_forecast.build_static.load_access_stats", return_value={
            **sample_stats(7891), "ferry": sample_stats(1234),
        }),
    ):
        build_site(tmp_path, current_time=now)
    home = (tmp_path / "index.html").read_text()
    result = (tmp_path / "forecast/2026-09-06/index.html").read_text()
    history = (tmp_path / "history/index.html").read_text()
    assert home.count('id="date-2026-09-06"') == 1
    assert home.count('class="forecast-tile__empty">予測表示終了') == 3
    assert 'href="wind/">風向・風速別の欠航傾向</a>' in home
    assert 'href="visibility/">視程・低層雲量・降水量別の欠航傾向</a>' in home
    assert home.index('class="about"') < home.index('class="analysis-links"') < home.index('<footer>')
    assert home.index('class="forecast-index"') < home.index('class="analysis-links"')
    assert 'href="history/">過去の予測と結果</a>' in home
    assert 'href="38/">大型客船はこちら</a>' in home
    assert 'href="ferry/"' not in home
    assert home.index('class="analysis-links"') < home.index("大型客船はこちら") < home.index("<footer>")
    ferry = (tmp_path / "38" / "index.html").read_text()
    assert "海況予報を取得できませんでした" in ferry
    assert json.loads((tmp_path / "build-manifest.json").read_text())["ferry_refresh_needed"]
    url = "https://toyo1621.github.io/8jo-flight-forecast-bot/38/"
    assert f'<link rel="canonical" href="{url}">' in ferry
    assert "BreadcrumbList" in ferry
    assert 'href="trends/"' in ferry and 'href="trends/#period"' in ferry
    trends = (tmp_path / "38/trends/index.html").read_text()
    for page in (home, ferry, trends):
        assert page.count("data-cf-beacon=") == 1
        assert page.count("お問い合わせフォーム（Googleフォーム）を開く") == 1
        assert page.count('href="https://forms.gle/7m2JsHjdi2dNe4Rk6"') == 1
        assert 'href="https://x.com/toyo1621"' in page
        assert 'href="https://www.instagram.com/toyo1621/"' in page
        assert page.index('id="contact-title"') < page.index("過去7日間のアクセス数")
        assert page.count('class="access-stat"') == 7
    for page in (ferry, trends):
        assert "三御八航路の運航目安と欠航傾向の合計" in page
        assert page.count("<strong>1,234</strong>") == 7
        assert "<strong>7,891</strong>" not in page
    assert home.count("<strong>7,891</strong>") == 7
    assert "<strong>1,234</strong>" not in home
    assert f'<link rel="canonical" href="{url}trends/">' in trends
    assert "2024-06-01/2026-12-25" in trends and "BreadcrumbList" in trends
    assert "2024/06/01〜2026/12/25" in trends and "3日分は除外" in trends
    assert "935便" in trends and "運航767便・欠航168便" in trends and "18.0%" in trends
    assert "ECMWF Open Data" in trends and "モデルの学習に使った" not in trends
    assert "3便未満" in trends and "3〜19便" in trends
    assert 'href="../"' in trends and 'href="../../static/ferry/trends.css?' in trends
    for section in ("direction", "previous", "monthly"):
        assert f'href="trends/#{section}"' in ferry
        assert f'href="#{section}"' in trends and f'id="{section}"' in trends
    for section, columns, right_label in (
        ("pressure", 5, "1020<span>hPa以上</span>"), ("period", 4, "8<span>秒以上</span>"),
        ("direction", 5, "西〜北"), ("previous", 3, "前日欠航"),
    ):
        overview, detail = trends.split(f'id="{section}"', 1)[1].split("</section>", 1)[0].split("<details")
        assert overview.split("<tfoot>")[0].count('scope="row"') == 7
        assert detail.count('scope="row"') == 14
        for table, lowest in ((overview, "1.5未満"), (detail, "1.0未満")):
            assert table.count('scope="col"') == columns
            assert f'<th scope="col">{right_label}</th>' in table
            labels = [r.split("</strong>", 1)[0] for r in table.split('<th scope="row"><strong>')[1:]]
            assert labels[0] == "4.0以上" and labels[-1] == lowest
            lower_bounds = [float(label.split("〜")[0]) for label in labels[1:-1]]
            assert lower_bounds == sorted(lower_bounds, reverse=True)
        assert "波高を0.25m刻みでみる" in detail
    assert "<strong>データ不足</strong>" in trends
    assert "<strong>2.4%</strong>" in trends and "<strong>17.9%</strong>" in trends
    assert "1010hPa未満では39便中7便が欠航し、1020hPa以上では38便すべてが運航" in trends
    assert "1025" not in trends and "9秒以上" not in trends
    comparison = trends.split('id="low-wave-title"', 1)[1].split("</aside>", 1)[0]
    assert "波高2.5m未満の欠航率" in comparison and "609便中12便が欠航" in comparison
    for band, rate, count in (("7秒未満", "0.7", "2/269"), ("7秒台", "4.5", "8/179"), ("8秒以上", "1.2", "2/161")):
        item = comparison.split(f"<dt>{band}</dt>", 1)[1].split("</dd>", 1)[0]
        assert f"<strong>{rate}%</strong>" in item and f"<small>{count}便</small>" in item
    assert "波周期が長いほど欠航率が上がるとは限りません" in comparison
    assert "66便中22便が八重根港" in trends and "104便中0便が八重根港" in trends
    assert "前日も記録がある931便" in trends and "計88回" in trends
    assert "89/764便" in trends and "79/167便" in trends
    months = trends.split('id="monthly"', 1)[1].split("</section>", 1)[0]
    assert months.count('scope="row"') == 12
    assert "6/93便" in months and "24/93便" in months
    sitemap = (tmp_path / "sitemap.xml").read_text()
    assert sitemap.count(f"<loc>{url}</loc>") == 1
    assert sitemap.count(f"<loc>{url}trends/</loc>") == 1
    assert "/ferry/" not in sitemap
    legacy = (tmp_path / "ferry" / "index.html").read_text()
    assert f'<link rel="canonical" href="{url}">' in legacy
    assert 'location.replace("../38/" + location.search + location.hash)' in legacy
    assert '<meta http-equiv="refresh" content="0;url=../38/">' in legacy
    assert 'href="../38/"' in legacy
    assert "ferry-app" not in legacy
    assert "data-cf-beacon" not in legacy
    assert "大型客船はこちら" not in result
    assert 'class="analysis-links"' not in result
    assert "<h2>実際の運航結果</h2>" not in result
    assert "公開時の予測" not in result
    assert "予測表示終了" in result
    assert "forecast/2026-09-06/" not in history


def test_add_brand_assets_recognizes_current_site_title():
    html = "<head>\n  <title>八丈島の飛行機運航目安｜羽田便の天気・過去実績</title>\n</head>"

    branded = add_brand_assets(html)

    assert 'href="static/favicon-32.png?' in branded
    assert 'href="static/favicon-16.png?' in branded
    assert 'href="static/apple-touch-icon.png?' in branded
    assert "<title>八丈島の飛行機運航目安｜羽田便の天気・過去実績</title>" in branded


def test_build_site_persists_prediction_snapshots_before_rendering(tmp_path):
    bundle = {
        "weather": {},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
        "data_updated_at": "2026-08-24T00:00:00+09:00",
    }
    rows = [{"snapshot_id": "snapshot-1", "code_version": "sha", "config_version": "cfg"}]
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch(
            "flight_forecast.build_static.build_daily_forecasts",
            return_value=[
                {
                    "date": "2026-08-24",
                    "date_label": "8/24",
                    "weekday": "月",
                    "flights": [],
                    "confidence": {"grade": None, "label": "評価不可", "lead_days": 0},
                }
            ],
        ),
        patch("flight_forecast.build_static.build_prediction_snapshot_rows", return_value=rows),
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1) as save_snapshots,
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=1),
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=[]),
        patch("flight_forecast.build_static.load_access_stats", return_value={"days": []}),
    ):
        build_site(tmp_path)

    save_snapshots.assert_called_once_with(rows)
    assert (tmp_path / "index.html").exists()
    assert "Sitemap: https://toyo1621.github.io/8jo-flight-forecast-bot/sitemap.xml" in (
        tmp_path / "robots.txt"
    ).read_text(encoding="utf-8")
    assert "<loc>https://toyo1621.github.io/8jo-flight-forecast-bot/</loc>" in (
        tmp_path / "sitemap.xml"
    ).read_text(encoding="utf-8")
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert 'rel="canonical"' in html
    assert "<title>八丈島の飛行機｜羽田発ANA便の運航目安と欠航傾向</title>" in html
    assert '<h1>八丈島便 運航の目安</h1>' in html
    assert html.index('data-forecast-board') < html.index('class="forecast-index"')
    board_footer = html.split('class="forecast-board__footer"', 1)[1].split("</div>", 1)[0]
    assert board_footer.index("ANA公式でご確認ください。") < board_footer.index('class="forecast-board__credit"')
    assert board_footer.index("気象データ：気象庁・GFS・ECMWFほか") < board_footer.index("東京都の運航状況")
    assert 'href="https://open-meteo.com/"' in board_footer
    assert 'href="https://creativecommons.org/licenses/by/4.0/"' in html
    assert html.index('class="about"') < html.index('class="analysis-links"') < html.index('<footer>')
    assert (
        '<meta name="google-site-verification" '
        'content="uqqq0NUofXd_HvVElpSmwF8uGZWy70xdrY71bj7hq6U">'
    ) in html
    assert '"@type": "WebApplication"' in html
    assert '"@type": "WebSite"' in html
    assert (tmp_path / "guide" / "index.html").exists()
    guide_html = (tmp_path / "guide" / "index.html").read_text(encoding="utf-8")
    assert "もう一方は減点幅を半分にして掛けます" in guide_html
    assert "合成で×0.77" in guide_html
    assert "推定最大横風が10m/s未満" in guide_html and "差が0以上7.5m/s未満" in guide_html
    assert "小×0.9875・中×0.9625" in guide_html and "小×0.99375・中×0.98125" in guide_html
    assert "突風が20m/s以上21m/s未満のとき" in guide_html and "今日から3日先まで" in guide_html
    assert "23m/sで×0.80、25m/sで×0.75、27m/sで×0.70" in guide_html
    assert "風向・視程・降水・低層雲・台風による減点がない" in guide_html
    assert "視程3km以上5km未満は小（×0.95）" in guide_html
    assert "平均風速4m/s以上を小（×0.975）" in guide_html
    assert "視程4kmで南風リスク中" in guide_html and "合わせて×0.81" in guide_html
    assert "最も厳しい係数だけを適用します" not in guide_html
    assert (tmp_path / "history" / "index.html").exists()
    assert (tmp_path / "wind" / "index.html").exists()
    assert (tmp_path / "about" / "index.html").exists()
    assert (tmp_path / "privacy" / "index.html").exists()
    about_html = (tmp_path / "about" / "index.html").read_text(encoding="utf-8")
    assert "八丈島で暮らす私にとって" in about_html
    assert "暮らしの中で繰り返し向き合う課題" in about_html
    assert "大切にしていること" in about_html
    assert "今後について" in about_html
    assert 'href="../guide/"' in about_html
    assert 'href="../history/"' in about_html
    assert "将来の運航確率や飛行の安全性を示すものではありません" in about_html
    assert "実行や公開反映が遅れる場合" in about_html
    for number in ("ana1891", "ana1893", "ana1895"):
        flight_page = tmp_path / "flights" / number / "index.html"
        assert flight_page.exists()
        assert '"@type": "BreadcrumbList"' in flight_page.read_text(encoding="utf-8")
    assert (tmp_path / "404.html").exists()
    guide_html = (tmp_path / "guide" / "index.html").read_text(encoding="utf-8")
    assert "https://toyo1621.github.io/8jo-flight-forecast-bot/guide/" in (
        tmp_path / "sitemap.xml"
    ).read_text(encoding="utf-8")
    assert "旅行者向けの使い方" in guide_html
    assert "画面に出てくる天候用語" in guide_html
    assert "よくある質問" in guide_html
    assert "例えば、基礎値80に0.9の補正を適用すると72です。" in guide_html
    assert "スコアも上がったり下がったりします" in guide_html
    assert '<p class="page-nav"><a href="../">トップページへ｜今日の八丈島便の運航目安を見る</a></p>' in guide_html
    assert '<p class="eyebrow">GUIDE / HACHIJIMA</p>' not in guide_html
    assert '<h1 class="visually-hidden">八丈島便の欠航リスク・運航目安の見方</h1>' in guide_html
    contact_link = 'href="https://forms.gle/7m2JsHjdi2dNe4Rk6"'
    assert contact_link in html
    assert contact_link in guide_html
    assert "お問い合わせフォーム（Googleフォーム）を開く" in html
    assert "お問い合わせフォーム（Googleフォーム）を開く" in guide_html
    assert 'href="https://x.com/toyo1621"' in html
    assert 'href="https://www.instagram.com/toyo1621/"' in html
    assert 'href="https://x.com/toyo1621"' in guide_html
    assert 'href="https://www.instagram.com/toyo1621/"' in guide_html
    assert html.index('class="contact-section"') < html.index('class="access-stats"')
    assert (tmp_path / "build-manifest.json").exists()
    assert 'name="forecast-artifact-id"' in html
    sitemap = (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://toyo1621.github.io/8jo-flight-forecast-bot/flights/ana1891/" in sitemap
    assert "https://toyo1621.github.io/8jo-flight-forecast-bot/wind/" in sitemap
    assert "https://toyo1621.github.io/8jo-flight-forecast-bot/visibility/" in sitemap
    visibility_html = (tmp_path / "visibility" / "index.html").read_text(encoding="utf-8")
    assert "視程・低層雲量・降水量別の欠航傾向" in visibility_html
    assert "気象値は便の予定時刻付近に保存された予報・補完値" in visibility_html
    assert "欠測または不正値により除外1件" in visibility_html
    assert 'href="../wind/"' in visibility_html
    wind_html = (tmp_path / "wind" / "index.html").read_text(encoding="utf-8")
    assert "風向・風速別の欠航傾向" in wind_html
    for measure in ("平均風速", "最大瞬間風速"):
        matrix = wind_html.split(f"風向×{measure}</h2>", 1)[1].split("</section>", 1)[0]
        overview, detail = matrix.split('<details class="wind-detail">')
        assert overview.count('scope="row"') == 8
        assert "北北東" not in overview
        assert f"風向8方位と{measure}別の欠航割合" in overview
        assert "16の風向でみる" in detail.split("</summary>")[0]
        assert detail.count('scope="row"') == 16
        assert "北北東" in detail
        assert f"風向16方位と{measure}別の欠航割合" in detail
    assert "3件未満" in wind_html and "3〜19件" in wind_html
    assert "5件未満" not in wind_html
    assert "14m/s以上" in wind_html and "25m/s以上" in wind_html
    assert "風が原因と確認された欠航率ではありません" in wind_html
    assert "実績から読み取れること・読み取れないこと" in wind_html
    import json
    import re
    schema = json.loads(re.search(
        r'<script type="application/ld\+json">(.*?)</script>', wind_html,
    ).group(1))
    dataset = schema["@graph"][0]
    assert len(dataset["description"]) >= 50
    assert "3件未満" in dataset["description"]
    assert "8方位と16方位" in dataset["description"]
    assert "isPartOf" not in dataset
    assert dataset["creator"]["name"] == "toyo1621"


def test_build_site_records_generation_after_source_retrieval(tmp_path):
    reference_time = datetime(2026, 8, 24, 1, tzinfo=timezone(timedelta(hours=9)))
    retrieved_at = datetime(2026, 8, 24, 1, 0, 2, tzinfo=reference_time.tzinfo)
    generated_at = datetime(2026, 8, 24, 1, 0, 3, tzinfo=reference_time.tzinfo)
    events = []
    bundle = {
        "weather": {},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
        "source_updated_at": {"weather": retrieved_at.isoformat()},
    }
    days = [{
        "date": "2026-08-24",
        "date_label": "8/24",
        "weekday": "月",
        "flights": [],
        "confidence": {"grade": None, "label": "評価不可", "lead_days": 0},
    }]

    def load_bundle(_logger):
        events.append("source_retrieved")
        return bundle

    def build_forecasts(*_args, **_kwargs):
        events.append("forecast_built")
        return days

    def provide_now():
        events.append("generation_time_recorded")
        return generated_at

    with (
        patch("flight_forecast.build_static.load_forecast_bundle", side_effect=load_bundle),
        patch("flight_forecast.build_static.build_daily_forecasts", side_effect=build_forecasts),
        patch(
            "flight_forecast.build_static.build_prediction_snapshot_rows",
            return_value=[{"snapshot_id": "snapshot-1"}],
        ) as build_rows,
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1),
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=1),
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=[]),
        patch("flight_forecast.build_static.load_access_stats", return_value={"days": []}),
    ):
        build_site(tmp_path, current_time=reference_time, now_provider=provide_now)

    assert events == ["source_retrieved", "forecast_built", "generation_time_recorded"]
    assert generated_at > retrieved_at
    assert build_rows.call_args.kwargs["generated_at"] == generated_at.isoformat()


def test_build_site_rejects_nonempty_weather_that_produces_no_forecast_days(tmp_path):
    bundle = {
        "weather": {"2026-08-24T08:00": {"wind_speed": 4.0}},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
    }
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch("flight_forecast.build_static.build_daily_forecasts", return_value=[]),
        patch("flight_forecast.build_static.save_prediction_snapshots") as save_snapshots,
        pytest.raises(RuntimeError, match="空の成果物"),
    ):
        build_site(tmp_path)

    save_snapshots.assert_not_called()


def test_build_site_rejects_empty_forecast_days_even_when_archive_exists(tmp_path):
    bundle = {"weather": {}, "ensembles": {}, "typhoon_impacts": {}, "notices": []}
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch("flight_forecast.build_static.build_daily_forecasts", return_value=[]),
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=[{"date": "2026-08-23"}]),
        pytest.raises(RuntimeError, match="空の成果物"),
    ):
        build_site(tmp_path)

    assert not (tmp_path / "index.html").exists()


def test_build_site_aborts_before_writing_html_when_archive_read_fails(tmp_path):
    bundle = {
        "weather": {"2026-08-24T08:00": {"wind_speed": 4.0}},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
    }
    day = {"date": "2026-08-24", "flights": []}
    rows = [{"snapshot_id": "snapshot-1", "code_version": "sha", "config_version": "cfg"}]
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch("flight_forecast.build_static.build_daily_forecasts", return_value=[day]),
        patch("flight_forecast.build_static.build_prediction_snapshot_rows", return_value=rows),
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1),
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=1),
        patch(
            "flight_forecast.build_static.fetch_published_forecast_archive",
            side_effect=RuntimeError("BigQuery unavailable"),
        ),
        pytest.raises(RuntimeError, match="BigQuery unavailable"),
    ):
        build_site(tmp_path, current_time=datetime(2026, 8, 24, 12, tzinfo=timezone(timedelta(hours=9))))

    assert not (tmp_path / "index.html").exists()


def test_build_site_records_candidates_separately_from_snapshot_save(tmp_path):
    bundle = {
        "weather": {},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
    }
    rows = [{"snapshot_id": "snapshot-1", "code_version": "sha", "config_version": "cfg"}]
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch(
            "flight_forecast.build_static.build_daily_forecasts",
            return_value=[
                {
                    "date": "2026-08-24",
                    "date_label": "8/24",
                    "weekday": "月",
                    "flights": [],
                    "confidence": {"grade": None, "label": "評価不可", "lead_days": 0},
                }
            ],
        ),
        patch("flight_forecast.build_static.build_prediction_snapshot_rows", return_value=rows),
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1) as save_snapshots,
        patch(
            "flight_forecast.build_static.save_prediction_publication_candidates", return_value=1
        ) as save_candidates,
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=[]),
        patch("flight_forecast.build_static.load_access_stats", return_value={"days": []}),
    ):
        build_site(tmp_path)

    save_snapshots.assert_called_once_with(rows)
    save_candidates.assert_called_once()
    assert save_candidates.call_args.args[0] == rows


def test_build_site_writes_shareable_date_pages(tmp_path):
    bundle = {
        "weather": {},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
        "data_updated_at": "2026-08-24T00:00:00+09:00",
    }
    day = {
        "date": "2026-08-25",
        "date_label": "8/25",
        "weekday": "火",
        "flights": [],
        "confidence": {
            "grade": None,
            "label": "評価不可",
            "source": "lead_time_caution",
            "lead_days": 1,
            "caution": "アンサンブル予報が不足しています。",
        },
    }
    rows = [{"snapshot_id": "snapshot-1", "code_version": "sha", "config_version": "cfg"}]
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch("flight_forecast.build_static.build_daily_forecasts", return_value=[
            day,
            {**day, "date": "2026-09-01", "date_label": "9/1", "confidence": {
                "grade": "C",
                "label": "30ポイント以内",
                "source": "ensemble",
                "available_models": ["GFS"],
                "valid_member_count": 31,
                "expected_member_count": 31,
                "spread": 25,
                "models": {},
            }},
        ]),
        patch("flight_forecast.build_static.build_prediction_snapshot_rows", return_value=rows),
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1),
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=1),
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=[]),
        patch("flight_forecast.build_static.load_access_stats", return_value={"days": []}),
    ):
        build_site(tmp_path, current_time=datetime(2026, 8, 24, tzinfo=timezone.utc))

    date_page = tmp_path / "forecast" / "2026-08-25" / "index.html"
    assert date_page.exists()
    date_html = date_page.read_text(encoding="utf-8")
    assert 'class="confidence confidence--unavailable"' in date_html
    assert '<span>天候信頼度</span>' in date_html
    assert '<strong>評価不可</strong>' in date_html
    graded_html = (tmp_path / "forecast/2026-09-01/index.html").read_text(encoding="utf-8")
    assert 'class="confidence confidence--c"' in graded_html
    assert '<strong>C</strong>' in graded_html
    assert '（気象モデルの予報シナリオの一致度）' in graded_html
    assert '<link rel="canonical" href="https://toyo1621.github.io/8jo-flight-forecast-bot/forecast/2026-08-25/">' in date_html
    assert 'href="../../static/styles.css?' in date_html
    assert 'href="../../"' in date_html
    assert '<p class="page-nav"><a href="../../">トップページへ｜今日の八丈島便の運航目安を見る</a></p>' in date_html
    assert '<p class="eyebrow">HND / HAC</p>' not in date_html
    assert '<h1 class="visually-hidden">8/25の八丈島便 運航目安</h1>' in date_html
    assert "<title>2026/08/25の八丈島便運航目安｜ANA羽田発3便</title>" in date_html
    assert '"@type": "BreadcrumbList"' in date_html
    assert 'href="https://forms.gle/7m2JsHjdi2dNe4Rk6"' in date_html
    assert "お問い合わせフォーム（Googleフォーム）を開く" in date_html
    assert 'href="https://x.com/toyo1621"' in date_html
    assert 'href="https://www.instagram.com/toyo1621/"' in date_html
    assert date_html.index('class="contact-section"') < date_html.index('class="access-stats"')
    assert 'href="forecast/2026-08-25/"' in (
        tmp_path / "index.html"
    ).read_text(encoding="utf-8")
    assert "https://toyo1621.github.io/8jo-flight-forecast-bot/forecast/2026-08-25/" in (
        tmp_path / "sitemap.xml"
    ).read_text(encoding="utf-8")
    assert (tmp_path / "forecast/2026-09-01/index.html").exists()
    assert "forecast/2026-09-01/" in (tmp_path / "sitemap.xml").read_text()
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert 'id="date-2026-09-01" data-week-day' in home
    assert 'id="date-2026-09-03" data-week-day' in home
    assert 'id="date-2026-09-04"' not in home


def test_build_site_publishes_only_previous_two_months_of_history(tmp_path):
    bundle = {
        "weather": {},
        "ensembles": {},
        "typhoon_impacts": {},
        "notices": [],
        "data_updated_at": "2026-11-01T00:00:00+09:00",
    }
    archive_rows = []
    for flight_number in ("ANA1891", "ANA1893", "ANA1895"):
        for model, score in (
            ("jma_seamless", 82),
            ("gfs_seamless", 76),
            ("ecmwf_ifs025", 79),
        ):
            archive_rows.append(
                {
                    "snapshot_id": f"{flight_number}-{model}",
                    "forecast_target_date": "2026-09-04",
                    "flight_number": flight_number,
                    "model": model,
                    "calculation_status": "available",
                    "probability": score,
                    "prediction_generated_at": "2026-09-04T05:00:00+09:00",
                    "outcome_status": "運航",
                    "status_reason": None,
                }
            )
    for day in ("2026-08-31", "2026-09-01", "2026-10-31", "2026-11-01"):
        archive_rows.append({
            **archive_rows[0], "snapshot_id": day, "forecast_target_date": day,
        })
    rows = [{"snapshot_id": "snapshot-1", "code_version": "sha", "config_version": "cfg"}]
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch(
            "flight_forecast.build_static.build_daily_forecasts",
            return_value=[
                {
                    "date": day,
                    "date_label": day,
                    "weekday": "日",
                    "flights": [],
                    "confidence": {"grade": None, "label": "評価不可", "lead_days": 0},
                }
                for day in ("2026-08-31", "2026-10-31", "2026-11-01", "2026-11-02")
            ],
        ),
        patch("flight_forecast.build_static.build_prediction_snapshot_rows", return_value=rows),
        patch("flight_forecast.build_static.save_prediction_snapshots", return_value=1),
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=1),
        patch(
            "flight_forecast.build_static.fetch_published_forecast_archive", return_value=archive_rows
        ),
        patch("flight_forecast.build_static.load_access_stats", return_value={"days": []}),
    ):
        build_site(tmp_path, current_time=datetime(2026, 10, 31, 15, tzinfo=timezone.utc))

    page = tmp_path / "forecast" / "2026-09-04" / "index.html"
    html = page.read_text(encoding="utf-8")
    assert page.exists()
    assert html.count('class="archive-flight"') == 3
    assert "公開時の予測" in html
    assert "実際の運航結果" in html
    assert "振り返り" in html
    assert "参考スコアは高めで、実際も運航しました。" in html
    assert 'name="description" content="2026年9月4日の羽田発・八丈島行きANA便は運航3便。' in html
    partial = (tmp_path / "forecast/2026-09-01/index.html").read_text()
    assert 'name="description" content="2026年9月1日の羽田発・八丈島行きANA便は運航1便、結果未取得2便。' in partial
    history = (tmp_path / "history/index.html").read_text(encoding="utf-8")
    flight_page = (tmp_path / "flights/ana1891/index.html").read_text(encoding="utf-8")
    sitemap = (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    for day in ("2026-09-01", "2026-09-04", "2026-10-31"):
        url = f"forecast/{day}/"
        assert all(url in html for html in (history, flight_page, sitemap))
        assert (tmp_path / url / "index.html").is_file()
    assert "forecast/2026-08-31/" not in history + flight_page + sitemap
    assert not (tmp_path / "forecast/2026-08-31/index.html").exists()
    assert "forecast/2026-11-01/" not in history
    assert "forecast/2026-11-01/" in sitemap
    assert "公開時の予測" not in (tmp_path / "forecast/2026-11-01/index.html").read_text()
    assert (tmp_path / "forecast/2026-11-02/index.html").exists()
    assert validate_site(tmp_path) == []

    stale_page = tmp_path / "forecast/2026-08-31/index.html"
    stale_page.parent.mkdir()
    stale_page.write_text("old build")
    assert validate_site(tmp_path) == [
        "公開対象外の日別ファイルが残っています: forecast/2026-08-31/index.html"
    ]


def test_public_feed_matches_rendered_forecasts_and_publication(tmp_path, stub_detailed_history):
    import json

    now = datetime.fromisoformat("2026-12-16T09:15:00+09:00")
    weather = {
        "wind_direction": 180.0, "wind_speed": 5.0, "wind_gusts": 12.0,
        "cloud_cover_low": 30, "visibility": 7.0, "precipitation": 0.0,
    }
    stub_detailed_history[0].update(weather)
    stub_detailed_history.extend([
        {**stub_detailed_history[0], "date": f"2026-08-{d}"} for d in range(10, 16)
    ])
    bundle = {
        "weather": {f"2026-12-{d}T{hour:02d}:00": weather for d in range(16, 20) for hour in (8, 13, 17)},
        "ensembles": {
            "2026-12-16T13:00": [
                {**weather, "_model": "gfs_seamless", "wind_speed": 4.0},
                {**weather, "_model": "ecmwf_ifs025", "wind_speed": 7.0},
            ]
        },
        "typhoon_impacts": {}, "notices": [], "data_updated_at": now.isoformat(),
    }
    with (
        patch("flight_forecast.build_static.load_forecast_bundle", return_value=bundle),
        patch("flight_forecast.build_static.save_prediction_snapshots", side_effect=len),
        patch("flight_forecast.build_static.save_prediction_publication_candidates", return_value=12),
        patch("flight_forecast.build_static.fetch_published_forecast_archive", return_value=[]),
        patch("flight_forecast.build_static.load_access_stats", return_value={"days": []}),
    ):
        build_site(tmp_path, now_provider=lambda: now)
    path = tmp_path / "api/v1/forecast.json"
    feed = json.loads(path.read_text())
    assert len(feed["flights"]) == 9
    assert feed["flights"][0]["status"] == "expired"
    assert feed["flights"][1]["status"] == "available"
    html = (tmp_path / "index.html").read_text()
    for row in feed["flights"][1:]:
        tile = html.split(f'id="flight-{row["date"]}-{row["flight"]}"', 1)[1].split("</article>", 1)[0]
        if (row["date"], row["flight"]) == ("2026-12-17", "ANA1893"):
            assert row["status"] == "cancelled"
            assert row["score"] is None and all(v is None for v in row["model_scores"].values())
            assert "公式発表：欠航（発表済み）" in tile
            assert "score-value--cancelled" in tile and "<strong>" in tile
            continue
        assert row["status"] == "available"
        assert f'<strong>{row["score"]}</strong>' in tile
        assert row["risk"] in tile
    assert validate_site(tmp_path) == []
    models = feed["flights"][1]["model_scores"]
    assert all(v is not None for v in models.values())
    assert models["GFS"] != models["ECMWF"]
    original = path.read_text()
    models["ECMWF"] = models["GFS"]
    path.write_text(json.dumps(feed))
    assert any("ECMWFがトップページと一致" in s for s in validate_site(tmp_path))
    feed = json.loads(original)
    feed["flights"][1]["score"] = 1.0
    path.write_text(json.dumps(feed))
    assert any("トップページと一致" in s for s in validate_site(tmp_path))
    path.write_text(json.dumps({**json.loads(original), "artifact_id": "wrong"}))
    assert any("公開版" in s for s in validate_site(tmp_path))
    path.write_text(original)
