import json
import os
import shutil
from datetime import datetime
from xml.sax.saxutils import escape

from flask import render_template

from flight_forecast.access_stats import load_access_stats
from flight_forecast.app_config import (
    FORECAST_CONFIG_VERSION,
    JST,
    LOW_PROBABILITY_THRESHOLD,
    flights_on,
    winter_schedule,
)
from flight_forecast.bigquery_storage import (
    fetch_detailed_history,
    fetch_published_forecast_archive,
    fetch_visibility_history,
    save_prediction_publication_candidates,
    save_prediction_snapshots,
)
from flight_forecast.domains import FERRY, FERRY_URL, LEGACY, SITE_URL
from flight_forecast.ferry import render_ferry
from flight_forecast.ferry_departures import CACHE as FERRY_CACHE
from flight_forecast.ferry_operations import load_operations
from flight_forecast.ferry_statistics import build_ferry_cancellation_summary
from flight_forecast.forecast_archive import build_archive_days, public_archive_days
from flight_forecast.forecast_cache import format_forecast_timestamp
from flight_forecast.prediction_provenance import (
    build_artifact_id,
    build_prediction_snapshot_rows,
    runtime_prediction_identity,
)
from flight_forecast.presentation import active_forecast_days, build_forecast_board
from flight_forecast.score_feed import build_score_feed
from flight_forecast.visibility_statistics import build_visibility_cancellation_summary
from flight_forecast.web_app import (
    BASE_DIR,
    app,
    build_daily_forecasts,
    load_forecast_bundle,
)
from flight_forecast.wind_statistics import build_wind_cancellation_summary

DIST_DIR = BASE_DIR / "dist"
FAVICON_VERSION = "20260905-1"
FERRY_PATH = "38/"
FERRY_TRENDS_URL = f"{FERRY_URL}trends/"

GUIDE_URL = f"{SITE_URL}guide/"
HISTORY_URL = f"{SITE_URL}history/"
WIND_URL = f"{SITE_URL}wind/"
VISIBILITY_URL = f"{SITE_URL}visibility/"
ABOUT_URL = f"{SITE_URL}about/"
PRIVACY_URL = f"{SITE_URL}privacy/"
FLIGHTS_URL = f"{SITE_URL}flights/"
DEFAULT_TITLE = "八丈島の飛行機｜羽田発ANA便の運航目安と欠航傾向"
DEFAULT_DESCRIPTION = (
    "今日から10日先まで、羽田発・八丈島行きのANA3便の運航目安を便ごとに確認できます。"
    "風や視界、雨の影響と、過去の欠航・引き返しの傾向を掲載。最新の運航状況はANA公式でご確認ください。"
)


def archive_description(day):
    results = [
        f"{label}{day[key]}便"
        for key, label in (
            ("operated_count", "運航"),
            ("cancelled_count", "欠航"),
            ("returned_count", "引き返し"),
            ("missing_count", "結果未取得"),
        )
        if day[key]
    ]
    return (
        f"{day['long_date_label']}の羽田発・八丈島行きANA便は{'、'.join(results)}。"
        "便ごとに当時の運航参考スコアと気象条件、実際の運航結果を照らし合わせられます。"
    )


def breadcrumb_schema(*items):
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": position,
                "name": name,
                **({"item": url} if url else {}),
            }
            for position, (name, url) in enumerate(items, start=1)
        ],
    }


def page_schema(page_type, name, url, description, breadcrumbs, **extra):
    page = {
        "@type": page_type,
        "name": name,
        "url": url,
        "description": description,
        "inLanguage": "ja-JP",
        "isPartOf": {"@type": "WebSite", "name": "八丈島の飛行機運航目安", "url": SITE_URL},
        **extra,
    }
    if page_type == "Dataset":
        page.pop("isPartOf", None)
    breadcrumb = breadcrumb_schema(*breadcrumbs)
    breadcrumb.pop("@context")
    return {
        "@context": "https://schema.org",
        "@graph": [page, breadcrumb],
    }


def _sitemap_entry(entry):
    if isinstance(entry, str):
        entry = {"url": entry}
    last_modified = entry.get("last_modified")
    if isinstance(last_modified, datetime):
        last_modified = last_modified.date().isoformat()
    elif last_modified and hasattr(last_modified, "isoformat"):
        last_modified = last_modified.isoformat()
    lastmod = f"<lastmod>{escape(str(last_modified)[:10])}</lastmod>" if last_modified else ""
    return f"  <url><loc>{escape(entry['url'])}</loc>{lastmod}</url>\n"


def write_search_assets(output_dir, page_urls=None, *, root=SITE_URL):
    page_urls = page_urls or [SITE_URL, GUIDE_URL]
    sitemap_urls = "".join(_sitemap_entry(entry) for entry in page_urls)
    (output_dir / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {root}sitemap.xml\n",
        encoding="utf-8",
    )
    (output_dir / "sitemap.xml").write_text(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">\n"
        f"{sitemap_urls}"
        "</urlset>\n",
        encoding="utf-8",
    )


def add_brand_assets(html, asset_prefix=""):
    favicon_path = f"{asset_prefix}static/favicon-32.png"
    if favicon_path not in html:
        html = html.replace(
            "</title>",
            (
                "</title>\n"
                f"  <link rel=\"icon\" type=\"image/png\" sizes=\"32x32\" href=\"{asset_prefix}static/favicon-32.png?v={FAVICON_VERSION}\">\n"
                f"  <link rel=\"icon\" type=\"image/png\" sizes=\"16x16\" href=\"{asset_prefix}static/favicon-16.png?v={FAVICON_VERSION}\">\n"
                f"  <link rel=\"apple-touch-icon\" sizes=\"180x180\" href=\"{asset_prefix}static/apple-touch-icon.png?v={FAVICON_VERSION}\">\n"
                f"  <link rel=\"stylesheet\" href=\"{asset_prefix}static/favicon-brand.css?v={FAVICON_VERSION}\">"
            ),
            1,
        )
    if "class=\"footer-logo\"" not in html:
        html = html.replace(
            "    <footer>\n",
            (
                "    <footer>\n"
                f"      <img class=\"footer-logo\" src=\"{asset_prefix}static/logo.svg?v=20260713-2\" "
                "alt=\"\" aria-hidden=\"true\">\n"
            ),
            1,
        )
    return html


def forecast_publication_quality(days, current_time):
    pending = [
        flight
        for day in days
        if day["date"] >= current_time.date().isoformat()
        for flight in day["flights"]
        if flight.get("calculation_status") != "expired"
    ]
    return {
        "pending_flight_count": len(pending),
        "weather_missing_flight_count": sum(
            flight.get("calculation_status") == "weather_missing" for flight in pending
        ),
        "available_flight_count": sum(
            flight.get("calculation_status") == "available" for flight in pending
        ),
    }


def build_site(output_dir=DIST_DIR, current_time=None, now_provider=None):
    live_build = current_time is None and now_provider is None
    now_provider = now_provider or (lambda: datetime.now(JST))
    current_time = (current_time or now_provider()).astimezone(JST)
    today = current_time.date()
    today_iso = today.isoformat()
    bundle = load_forecast_bundle(print)
    history = fetch_detailed_history()
    days = build_daily_forecasts(
        bundle["weather"],
        bundle["ensembles"],
        current_time=current_time,
        typhoon_impacts_by_date=bundle["typhoon_impacts"],
        history=history,
    )
    if not days:
        raise RuntimeError("予報日が0件です。空の成果物を公開しません。")
    quality = forecast_publication_quality(days, current_time)
    if quality["pending_flight_count"] and (
        quality["weather_missing_flight_count"] == quality["pending_flight_count"]
    ):
        raise RuntimeError("未終了便の必須気象データが全面欠測です。前回の公開を維持します。")

    # The prediction is generated only after all source data has been retrieved.
    generated_at = now_provider().isoformat()
    identity = runtime_prediction_identity()
    config_version = bundle.get("config_version") or FORECAST_CONFIG_VERSION
    snapshot_rows = build_prediction_snapshot_rows(
        days,
        bundle,
        generated_at=generated_at,
        run_id=identity["run_id"],
        run_attempt=identity["run_attempt"],
    )
    if not snapshot_rows:
        raise RuntimeError("予報スナップショットが0件です。空の成果物を公開しません。")
    artifact_id = build_artifact_id(
        identity["run_id"],
        identity["run_attempt"],
        generated_at,
        identity["code_version"],
        config_version,
        snapshot_ids=[row["snapshot_id"] for row in snapshot_rows],
    )
    snapshot_count = save_prediction_snapshots(snapshot_rows)
    candidate_count = save_prediction_publication_candidates(
        snapshot_rows,
        artifact_id=artifact_id,
        run_id=identity["run_id"],
        run_attempt=identity["run_attempt"],
        created_at=generated_at,
    )
    print(f"BigQueryに予測スナップショットを {snapshot_count} 件保存しました。")
    print(f"公開候補を {candidate_count} 件記録しました: {artifact_id}")
    historical_days = public_archive_days(
        build_archive_days(fetch_published_forecast_archive()), today
    )
    print(f"公開対象の過去スナップショットは {len(historical_days)} 日分です。")
    wind_summary = build_wind_cancellation_summary(history)
    print(f"風向別の過去実績を {wind_summary['sample_count']} 件集計しました。")
    visibility_summary = build_visibility_cancellation_summary(fetch_visibility_history())
    print(f"視程・低層雲量・降水量別に {visibility_summary['confirmed_count']} 件の確定実績を確認しました。")
    access_stats = load_access_stats()
    ferry_stats = access_stats.get("ferry", {})
    updated_at = format_forecast_timestamp(bundle.get("data_updated_at")) or "取得時刻不明"
    current_days = [day for day in days if day["date"] >= today_iso]
    board = build_forecast_board(current_days, today)
    feed = build_score_feed(
        board, updated_at=bundle.get("data_updated_at"), generated_at=generated_at,
        artifact_id=artifact_id, site_url=SITE_URL,
    )
    display_days = active_forecast_days(current_days)
    date_pages = [
        (
            output_dir / "forecast" / day["date"] / "index.html",
            f"{SITE_URL}forecast/{day['date']}/",
            day,
        )
        for day in current_days
    ]
    archive_date_pages = [
        (
            output_dir / "forecast" / day["date"] / "index.html",
            f"{SITE_URL}forecast/{day['date']}/",
            {**day, "search_description": archive_description(day)},
        )
        for day in historical_days
    ]
    flight_pages = []
    for position, flight_spec in enumerate(flights_on(today), start=1):
        number = flight_spec["number"]
        slug = number.lower()
        page_url = f"{FLIGHTS_URL}{slug}/"
        forecasts = []
        for day in display_days:
            flight = next(
                (item for item in day["flights"] if item.get("raw_number") == number),
                None,
            )
            if flight:
                forecasts.append({"day": day, "flight": flight})
        records = [
            {"day": day, "flight": flight}
            for day in historical_days
            for flight in day["flights"]
            if flight["number"] == number
        ]
        confirmed_records = [item for item in records if item["flight"]["outcome_confirmed"]]
        operated_count = sum(
            item["flight"]["outcome_class"] == "operated" for item in confirmed_records
        )
        flight_pages.append(
            {
                "path": output_dir / "flights" / slug / "index.html",
                "url": page_url,
                "number": number,
                "label": f"{number}（{position}便）",
                "position": position,
                "arrival_time": flight_spec["time"],
                "winter_schedule": winter_schedule(today),
                "forecasts": forecasts,
                "records": records[:12],
                "confirmed_count": len(confirmed_records),
                "operated_count": operated_count,
                "disrupted_count": len(confirmed_records) - operated_count,
            }
        )
    page_urls = [
        {"url": SITE_URL, "last_modified": bundle.get("data_updated_at")},
        *([] if FERRY_URL == FERRY else [{"url": FERRY_URL}, {"url": FERRY_TRENDS_URL}]),
        {"url": GUIDE_URL},
        {"url": HISTORY_URL, "last_modified": historical_days[0]["date"] if historical_days else None},
        {"url": WIND_URL, "last_modified": wind_summary["last_date"]},
        {"url": VISIBILITY_URL, "last_modified": visibility_summary["last_date"]},
        {"url": ABOUT_URL},
        {"url": PRIVACY_URL},
        *({"url": page["url"], "last_modified": bundle.get("data_updated_at")} for page in flight_pages),
        *(
            {"url": page_url, "last_modified": bundle.get("data_updated_at")}
            for _, page_url, _ in date_pages
        ),
        *(
            {"url": page_url, "last_modified": day.get("last_modified")}
            for _, page_url, day in archive_date_pages
        ),
    ]
    with app.app_context():
        html = render_template(
            "index.html",
            board=board,
            error=None,
            updated_at=updated_at,
            notices=bundle["notices"],
            low_probability_threshold=LOW_PROBABILITY_THRESHOLD,
            access_stats=access_stats,
            site_url=SITE_URL,
            page_url=SITE_URL,
            page_title=DEFAULT_TITLE,
            page_description=DEFAULT_DESCRIPTION,
            page_heading="八丈島便 運航の目安",
            page_variant="home",
            ferry_url=FERRY if FERRY_URL == FERRY else FERRY_PATH,
            asset_prefix="",
            has_date_pages=True,
            artifact_id=artifact_id,
            forecast_generated_at=generated_at,
            forecast_code_version=identity["code_version"],
            forecast_config_version=config_version,
            forecast_snapshot_count=snapshot_count,
            flight_pages=flight_pages,
            structured_data={
                "@context": "https://schema.org",
                "@graph": [
                    {
                        "@type": "WebSite",
                        "name": "八丈島の飛行機運航目安",
                        "alternateName": "八丈島便 運航の目安",
                        "url": SITE_URL,
                        "inLanguage": "ja-JP",
                    },
                    {
                        "@type": "WebApplication",
                        "name": "八丈島の飛行機運航目安",
                        "description": DEFAULT_DESCRIPTION,
                        "url": SITE_URL,
                        "applicationCategory": "TravelApplication",
                        "operatingSystem": "Web",
                        "inLanguage": "ja-JP",
                        "isAccessibleForFree": True,
                    },
                ],
            },
        )
        guide_html = render_template(
            "guide.html",
            site_url=SITE_URL,
            page_url=GUIDE_URL,
            structured_data=page_schema(
                "WebPage",
                "八丈島便の欠航リスク・運航目安の見方",
                GUIDE_URL,
                "八丈島便の運航参考スコア、JMA・GFS・ECMWF、台風接近リスクの見方を説明します。",
                (("トップ", SITE_URL), ("見方・計算方法", None)),
            ),
        )
        archive_structured_data = page_schema(
            "CollectionPage",
            "過去の予測と運航結果",
            HISTORY_URL,
            "八丈島便の前月・前々月の公開時予測と実際の運航結果を確認できます。",
            (("トップ", SITE_URL), ("過去の予測と運航結果", None)),
        )
        history_html = render_template(
            "history.html",
            archive_days=historical_days,
            access_stats=access_stats,
            page_url=HISTORY_URL,
            structured_data=archive_structured_data,
        )
        wind_html = render_template(
            "wind.html",
            summary=wind_summary,
            access_stats=access_stats,
            page_url=WIND_URL,
            structured_data=page_schema(
                "Dataset",
                "八丈島便の風向・風速別の欠航傾向",
                WIND_URL,
                f"羽田発八丈島行きANA1891・ANA1893・ANA1895便の保存された運航実績を、8方位と16方位の風向別に、平均風速と最大瞬間風速の区分ごとに集計した資料です。欠航・引き返し件数と対象件数を併記し、{wind_summary['minimum_sample']}件未満はデータ不足として表示します。風が原因と確認された欠航率や将来の欠航確率ではありません。",
                (("トップ", SITE_URL), ("風向・風速別の欠航傾向", None)),
                temporalCoverage=(
                    f"{wind_summary['first_date']}/{wind_summary['last_date']}"
                    if wind_summary["first_date"] and wind_summary["last_date"]
                    else None
                ),
                creator={"@type": "Person", "name": "toyo1621", "url": ABOUT_URL},
            ),
        )
        visibility_html = render_template(
            "visibility.html",
            summary=visibility_summary,
            access_stats=access_stats,
            page_url=VISIBILITY_URL,
            structured_data=page_schema(
                "Dataset",
                "八丈島便の視程・低層雲量・降水量別の欠航傾向",
                VISIBILITY_URL,
                "羽田発八丈島行きANA1891・ANA1893・ANA1895便の保存された運航実績について、便の予定時刻付近の気象データを視程・低層雲量・降水量ごとに分けて集計した資料です。条件別の欠航・引き返し件数と対象件数を併記し、5件未満はデータ不足と表示します。気象が原因と確認された欠航率や将来の欠航確率ではありません。",
                (("トップ", SITE_URL), ("視程・低層雲量・降水量別の欠航傾向", None)),
                temporalCoverage=(
                    f"{min(metric['first_date'] for metric in visibility_summary['metrics'] if metric['first_date'])}/{visibility_summary['last_date']}"
                    if visibility_summary["last_date"] else None
                ),
                creator={"@type": "Person", "name": "toyo1621", "url": ABOUT_URL},
            ),
        )
        info_pages = [
            (
                "about",
                ABOUT_URL,
                {
                    "eyebrow": "ABOUT",
                    "title": "このサイトについて",
                    "description": "八丈島の島民としての課題意識から生まれた、運航実績と気象条件を分析する個人プロジェクトです。制作の背景、運営者、使用データ、更新・訂正方針を説明します。",
                    "lead": "八丈島で暮らす中で気になる運航実績と見通しを、気象条件と過去の記録から分析する、個人運営の無料参考サイトです。",
                    "sections": [
                        {
                            "title": "制作の背景と運営者",
                            "wide": True,
                            "paragraphs": [
                                "八丈島で暮らす私にとって、飛行機がどれくらい飛ぶのか、予定日に飛びそうかという過去の運航率や今後の見通しは、暮らしの中で繰り返し向き合う課題です。島外への移動や来島者を迎える予定を考えるときにも、気になります。",
                                "データを集めて身近な課題を分析してみたいという興味から、開発者 toyo1621 が趣味として個人で開発を始めました。気象条件に近い過去の運航実績を整理し、島で暮らす人、島を訪れる人、来島者を迎える人の参考になることを目指しています。",
                                "航空会社、空港、気象庁、公共交通オープンデータセンターの公式サービスではありません。運航可否の最終確認はANA公式情報を優先してください。",
                            ],
                            "links": [
                                {"label": "開発者のX", "url": "https://x.com/toyo1621", "external": True},
                                {"label": "開発者のInstagram", "url": "https://www.instagram.com/toyo1621/", "external": True},
                            ],
                        },
                        {
                            "title": "大切にしていること",
                            "wide": True,
                            "paragraphs": [
                                "現在は個人で無料公開し、収益化よりもデータの蓄積、分析の検証、地域への還元、利用者からの意見を大切にしています。",
                                "データの出典、計算方法、判断できない条件を説明し、参考スコアと公式の運航情報を区別します。スコアは将来の運航確率や飛行の安全性を示すものではありません。",
                                "公開時のスコアとその後の運航結果を比較し、データ不足や欠測を隠さず、改善を続けていきます。気象条件と欠航の関係だけで、欠航原因を断定しません。",
                            ],
                            "links": [
                                {"label": "見方・計算方法", "url": "../guide/", "external": False},
                                {"label": "過去の予測と結果", "url": "../history/", "external": False},
                            ],
                        },
                        {
                            "title": "使用データ",
                            "wide": False,
                            "paragraphs": [
                                "気象庁(JMA)モデルをOpen-Meteo経由で取得し、GFS・ECMWFを比較表示します。運航実績は公共交通オープンデータセンター等から収集し、BigQueryに保存した対象3便の記録を使います。公開ページから生データのダンプは配布しません。",
                                "気象データには予報モデル値や過去の補完値を含み、すべてが空港の実測値ではありません。外部データの利用や転載には、各提供元の利用条件が適用されます。",
                            ],
                            "links": [
                                {"label": "Open-Meteoの利用規約", "url": "https://open-meteo.com/en/terms", "external": True},
                                {"label": "公共交通オープンデータセンター", "url": "https://www.odpt.org/", "external": True},
                            ],
                        },
                        {
                            "title": "更新と訂正",
                            "wide": False,
                            "paragraphs": [
                                "予報ページは日中は30分ごと、夜間は1時間ごとの再生成を予定しています。実行や公開反映が遅れる場合があるため、画面上の取得時刻を確認してください。取得障害時は公開済みサイトを維持し、再計算できていない値を新しいスコアとして扱いません。",
                                "誤りを確認した場合は、元の公開スコアを後から結果に合わせて書き換えず、実績または説明を訂正します。",
                            ],
                            "links": [],
                        },
                        {
                            "title": "今後について",
                            "wide": True,
                            "paragraphs": [
                                "将来的には、地域の事業者にも役立つ分析や情報提供を検討しています。まずは無料公開を通じて利用場面を知り、検証と改善を積み重ねます。法人向けの情報提供や外部サービスへの組み込みは将来の構想です。",
                                "個人開発・無料公開であることだけで、許可や利用条件の確認が不要になるわけではありません。提供範囲や利用目的を広げる際は、法制度とデータ提供元の利用条件を確認します。この説明は適法性や利用許諾を保証するものではありません。",
                            ],
                            "links": [
                                {"label": "気象業務法・気象予報業務許可について", "url": "https://www.jma.go.jp/jma/kishou/minkan/kyoka.html", "external": True},
                            ],
                        },
                    ],
                },
            ),
            (
                "privacy",
                PRIVACY_URL,
                {
                    "eyebrow": "PRIVACY",
                    "title": "プライバシーについて",
                    "description": "八丈島便の運航目安におけるアクセス解析、外部リンク、お問い合わせの取り扱いを説明します。",
                    "lead": "このサイトで利用するアクセス解析と、外部サービスへ移動した後の情報の扱いをまとめています。",
                    "sections": [
                        {"title": "アクセス解析", "wide": True, "paragraphs": ["利用状況を把握するためCloudflare Web Analyticsでページビューを集計しています。サイト上では過去7日間の集計値だけを表示し、個人を識別するアクセス履歴は公開しません。"], "links": [{"label": "Cloudflare Web Analyticsの説明", "url": "https://www.cloudflare.com/web-analytics/", "external": True}]},
                        {"title": "お問い合わせ", "wide": False, "paragraphs": ["お問い合わせフォームはGoogleフォームを使用します。フォームへ移動後に入力した情報はGoogleのサービス上で扱われます。必要以上の個人情報を入力しないでください。"], "links": []},
                        {"title": "外部リンク", "wide": False, "paragraphs": ["ANA、東京都、気象庁、Open-Meteo、X、Instagramなどの外部サイトには、それぞれのプライバシーポリシーが適用されます。"], "links": []},
                    ],
                },
            ),
        ]
        rendered_info_pages = [
            (
                output_dir / slug / "index.html",
                render_template(
                    "info_page.html",
                    page_url=page_url,
                    access_stats=access_stats,
                    structured_data=page_schema(
                        "AboutPage" if slug == "about" else "WebPage",
                        context["title"],
                        page_url,
                        context["description"],
                        (("トップ", SITE_URL), (context["title"], None)),
                    ),
                    **context,
                ),
            )
            for slug, page_url, context in info_pages
        ]
        rendered_date_pages = [
            (
                page_path,
                add_brand_assets(
                    render_template(
                        "index.html",
                        days=[day],
                        error=None,
                        updated_at=updated_at,
                        notices=bundle["notices"],
                        low_probability_threshold=LOW_PROBABILITY_THRESHOLD,
                        access_stats=access_stats,
                        site_url=SITE_URL,
                        page_url=page_url,
                        page_title=(
                            f"{day['date'].replace('-', '/')}の八丈島便運航目安｜ANA羽田発3便"
                        ),
                        page_description=(
                            f"{day['date'].replace('-', '/')}の羽田発八丈島行きANA1891・ANA1893・"
                            "ANA1895便の運航目安、欠航リスク、天気、JMA・GFS・ECMWF比較を確認できます。"
                        ),
                        page_heading=f"{day['date_label']}の八丈島便 運航目安",
                        page_variant="date",
                        asset_prefix="../../",
                        today_day=day,
                        artifact_id=artifact_id,
                        forecast_generated_at=generated_at,
                        forecast_code_version=identity["code_version"],
                        forecast_config_version=config_version,
                        forecast_snapshot_count=snapshot_count,
                        flight_pages=flight_pages,
                        structured_data=page_schema(
                            "WebPage",
                            f"{day['date']}の八丈島便運航目安",
                            page_url,
                            f"{day['date']}の羽田発八丈島行きANA3便の運航目安と天気です。",
                            (("トップ", SITE_URL), (f"{day['date']}の運航目安", None)),
                            dateModified=generated_at,
                        ),
                    ),
                    asset_prefix="../../",
                ),
            )
            for page_path, page_url, day in date_pages
        ]
        rendered_archive_pages = [
            (
                page_path,
                add_brand_assets(
                    render_template(
                        "archive_date.html",
                        day=day,
                        page_url=page_url,
                        access_stats=access_stats,
                        structured_data=page_schema(
                            "Article",
                            f"{day['long_date_label']}の八丈島便 公開時予測と運航結果",
                            page_url,
                            day["search_description"],
                            (
                                ("トップ", SITE_URL),
                                ("過去の予測と運航結果", HISTORY_URL),
                                (day["long_date_label"], None),
                            ),
                            headline=f"{day['long_date_label']}の八丈島便 公開時予測と運航結果",
                            datePublished=day["date"],
                            dateModified=(
                                day["last_modified"].isoformat()
                                if hasattr(day.get("last_modified"), "isoformat")
                                else str(day.get("last_modified") or day["date"])
                            ),
                            mainEntityOfPage=page_url,
                        ),
                    ),
                    asset_prefix="../../",
                ),
            )
            for page_path, page_url, day in archive_date_pages
        ]
        rendered_flight_pages = [
            (
                page["path"],
                render_template(
                    "flight_page.html",
                    page=page,
                    page_url=page["url"],
                    site_url=SITE_URL,
                    access_stats=access_stats,
                    structured_data=page_schema(
                        "WebPage",
                        f"{page['label']} 羽田発八丈島行きの運航目安・過去実績",
                        page["url"],
                        f"{page['number']}便の直近11日間の運航目安、天気リスク、過去の運航結果を確認できます。",
                        (
                            ("トップ", SITE_URL),
                            (page["label"], None),
                        ),
                    ),
                ),
            )
            for page in flight_pages
        ]
        not_found_html = render_template("404.html", site_url=SITE_URL)
        # Flight rendering can span midnight. Date the marine API request
        # independently while preserving explicit test/reference clocks.
        ferry_time = now_provider().astimezone(JST) if live_build else current_time
        ferry_html = render_ferry(
            ferry_time,
            FERRY_URL,
            access_stats=ferry_stats,
            structured_data=(
                {
                    "@context": "https://schema.org",
                    "@type": "WebSite",
                    "name": "三御八航路 運航の目安",
                    "url": FERRY_URL,
                    "inLanguage": "ja-JP",
                }
                if FERRY_URL == FERRY
                else breadcrumb_schema(("トップ", SITE_URL), ("三御八航路 運航の目安", None))
            ),
            cache=FERRY_CACHE if live_build else None,
            operations=load_operations(ferry_time) if live_build else None,
            odpt_key=os.environ.get("FERRY_ODPT_API_KEY", "") if live_build else "",
        )
        sea_history = build_ferry_cancellation_summary()
        sea_description = (
            f"東京・竹芝発、八丈島着の大型客船{sea_history['sample_count']}便の寄港実績を、"
            "波高と海面気圧・波周期・波向・前日の運航状況で比較。底土港と八重根港の寄港実績、連続欠航の日数、月別の欠航率も掲載しています。"
        )
        trends_html = render_template(
            "ferry/trends.html",
            access_stats=ferry_stats,
            summary=sea_history,
            description=sea_description,
            page_url=FERRY_TRENDS_URL,
            structured_data=page_schema(
                "Dataset",
                "三御八航路・八丈島着の海況別の欠航傾向",
                FERRY_TRENDS_URL,
                sea_description,
                (("三御八航路 運航の目安", FERRY_URL), ("データから見る欠航傾向", None)),
                temporalCoverage=f"{sea_history['first_date']}/{sea_history['last_date']}",
                creator={"@type": "Person", "name": "toyo1621", "url": ABOUT_URL},
            ),
        )
        trends_page = trends_html
        if FERRY_URL == FERRY:
            trends_page = render_template(
                "ferry/redirect.html", target=FERRY_TRENDS_URL, page_url=FERRY_TRENDS_URL
            )
        ferry_redirect = render_template(
            "ferry/redirect.html", target=FERRY if FERRY_URL == FERRY else "../38/", page_url=FERRY_URL
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / ".nojekyll").touch()
    write_search_assets(output_dir, page_urls)
    (output_dir / "index.html").write_text(add_brand_assets(html), encoding="utf-8")
    ferry_dir = output_dir / FERRY_PATH
    ferry_dir.mkdir(exist_ok=True)
    (ferry_dir / "index.html").write_text(
        ferry_redirect if FERRY_URL == FERRY else ferry_html, encoding="utf-8"
    )
    trends_dir = ferry_dir / "trends"
    trends_dir.mkdir(exist_ok=True)
    (trends_dir / "index.html").write_text(trends_page, encoding="utf-8")
    legacy_dir = output_dir / "ferry"
    legacy_dir.mkdir(exist_ok=True)
    (legacy_dir / "index.html").write_text(ferry_redirect, encoding="utf-8")
    guide_dir = output_dir / "guide"
    guide_dir.mkdir(parents=True, exist_ok=True)
    guide_dir.joinpath("index.html").write_text(
        add_brand_assets(guide_html, asset_prefix="../"),
        encoding="utf-8",
    )
    history_dir = output_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    history_dir.joinpath("index.html").write_text(
        add_brand_assets(history_html, asset_prefix="../"), encoding="utf-8"
    )
    wind_dir = output_dir / "wind"
    wind_dir.mkdir(parents=True, exist_ok=True)
    wind_dir.joinpath("index.html").write_text(
        add_brand_assets(wind_html, asset_prefix="../"), encoding="utf-8"
    )
    visibility_dir = output_dir / "visibility"
    visibility_dir.mkdir(parents=True, exist_ok=True)
    visibility_dir.joinpath("index.html").write_text(
        add_brand_assets(visibility_html, asset_prefix="../"), encoding="utf-8"
    )
    for page_path, page_html in rendered_info_pages:
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(
            add_brand_assets(page_html, asset_prefix="../"), encoding="utf-8"
        )
    output_dir.joinpath("404.html").write_text(
        add_brand_assets(not_found_html, asset_prefix=SITE_URL), encoding="utf-8"
    )
    for page_path, page_html in [
        *rendered_date_pages,
        *rendered_archive_pages,
        *rendered_flight_pages,
    ]:
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(page_html, encoding="utf-8")
    shutil.copytree(BASE_DIR / "static", output_dir / "static", dirs_exist_ok=True)
    feed_dir = output_dir / "api" / "v1"
    feed_dir.mkdir(parents=True, exist_ok=True)
    (feed_dir / "forecast.json").write_text(
        json.dumps(feed, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    shutil.copyfile(BASE_DIR / "templates" / "score_feed.html", feed_dir / "index.html")
    if SITE_URL != LEGACY:
        for path in [feed_dir / "index.html", output_dir / "static/flight-score.js"]:
            path.write_text(path.read_text().replace(LEGACY, SITE_URL))
    manifest = {
        "artifact_id": artifact_id,
        "generated_at": generated_at,
        "run_id": identity["run_id"],
        "run_attempt": identity["run_attempt"],
        "code_version": identity["code_version"],
        "config_version": config_version,
        "snapshot_count": snapshot_count,
        "candidate_count": candidate_count,
        "snapshot_ids": sorted({row["snapshot_id"] for row in snapshot_rows}),
        "forecast_day_count": len(days),
        "forecast_quality": quality,
        "ferry_refresh_needed": 'data-ferry-refresh="needed"' in ferry_html,
        "current_date_page_count": len(rendered_date_pages),
        "archive_page_count": len(rendered_archive_pages),
    }
    if live_build and manifest["ferry_refresh_needed"]:
        print("::warning::三御八航路の新しい海況予報を取得できません。次の予備実行で再確認します。")
    (output_dir / "build-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if os.getenv("SCORE_DOMAINS"):
        from flight_forecast.ferry_site import export_ferry

        export_ferry(output_dir, output_dir.parent / "dist-ferry", ferry_html, trends_html, manifest)
    print(
        f"Built {output_dir / 'index.html'} with {len(days)} forecast days, "
        f"{len(rendered_date_pages)} current date pages, "
        f"{len(rendered_archive_pages)} archive pages, and supporting pages."
    )


if __name__ == "__main__":
    build_site()
