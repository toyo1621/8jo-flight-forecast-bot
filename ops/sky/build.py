"""Build local sky previews or all three static production sites."""

import argparse
import base64
import json
import os
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path

from astro import JST, position, solar
from home import build_home
from weather import forecasts

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"

SITES = {
    "star": {
        "title": "星空",
        "art": "stars.webp",
        "topic": "今夜の星の見えやすさと7日間の予報",
        "summary": "八丈島で星が見えそうな時間を、今夜から7日間の予報で比較できます。"
        "月齢や月の出、雲量、視程をもとに、1時間ごとの星空スコアを表示します。",
        "question": "八丈島で星を見るなら何時ごろ？",
        "tip": "「7日間の早見表」で日付を選び、「時間別の予報」で雲量と月高度を見比べてください。"
        "月が明るい日でも、月の出の前や月が沈んだ後に雲が少なければ、暗い星を探しやすくなります。",
        "safety": "暗い海岸や崖には近づかないでください。",
        "note": "星の配置はイメージです。",
    },
    "sunset": {
        "title": "夕焼け",
        "art": "sunset.webp",
        "topic": "日没時刻・方角と7日間の予報",
        "summary": "八丈島の日没時刻と方角、夕日と夕焼けの見えやすさを7日間の予報で比較できます。"
        "島の上空と日没方向の100km沖までの雲量から、空の染まりやすさを見積もります。",
        "question": "八丈島で夕日や夕焼けを見るには？",
        "tip": "「7日間の早見表」で日付を選び、日没時刻と方角を確認してください。"
        "沈む太陽を見たい日は「夕日スコア」、雲が赤く染まる景色を楽しみたい日は「夕焼けスコア」が目安です。"
        "観察時間は日没の15分前から25分後までを目安にしています。",
        "safety": "太陽は直接見つめないでください。",
        "note": "夕日は春の位置をイメージして描いています。",
    },
}


def almanac(day):
    a = solar(day)
    dt = datetime.combine(day, time(0), JST)
    a["hours"] = []
    for h in range(16, 32):
        pos = position(dt + timedelta(hours=h))
        # Short arrays reduce the size of the standalone page.
        a["hours"].append([pos[k] for k in ("sun", "moon", "illum")])
    return a


def packed(value):
    return json.dumps(
        value, separators=(",", ":"), allow_nan=False, ensure_ascii=False
    ).replace("<", r"\u003c")


def publish_metadata(dest, mode, site, name, title):
    """All discovery URLs point to the custom domain, even on workers.dev."""
    url = f"https://{mode}.8jo.app/"
    (dest / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {url}sitemap.xml\n"
    )
    (dest / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{url}</loc></url>\n</urlset>\n"
    )
    schema = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "url": url,
        "name": name,
        "description": site["summary"],
        "inLanguage": "ja",
    }
    return f"""<link rel="canonical" href="{url}">
<link rel="preload" as="image" type="image/webp" href="{site["art"]}">
<meta name="description" content="{escape(site["summary"])}">
<meta property="og:type" content="website">
<meta property="og:locale" content="ja_JP">
<meta property="og:site_name" content="{escape(name)}">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(site["summary"])}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{url}{site["art"]}">
<meta property="og:image:alt" content="南原千畳岩海岸から見た八丈小島と{site["title"]}のイラスト">
<script type="application/ld+json">{packed(schema)}</script>"""


def make(start, refresh=False, production=False):
    dates = [start + timedelta(days=n) for n in range(-2, 750)]
    tables = {day.isoformat(): almanac(day) for day in dates}
    bearing = round(tables[(start + timedelta(days=3)).isoformat()]["sunsetAz"])
    try:
        raw = forecasts(start, bearing, refresh)
        print(start, bearing, raw["retrieved"])
    except (OSError, ValueError, TypeError, KeyError):
        if not production:
            raise
        raw = None
        print("::warning::Initial forecast unavailable, loading in browser.")
    build = ROOT / "dist"
    build.mkdir(exist_ok=True)
    sha = os.environ.get("GITHUB_SHA", "local")
    if production:
        build_home(build / "home", sha)
    data = packed(
        {"start": start.isoformat(), "az": bearing, "raw": raw, "astro": tables}
    )
    (build / "test-data.json").write_text(data)
    for mode, site in SITES.items():
        dest = build / mode
        dest.mkdir(exist_ok=True)
        name = f"八丈島の{site['title']}スコア"
        title = f"{name}｜{site['topic']}"
        art = WEB / site["art"]
        if production:
            hero = art.name
            (dest / hero).write_bytes(art.read_bytes())
            metadata = publish_metadata(dest, mode, site, name, title)
        else:
            # Standalone previews do not retain public discovery files on rebuild.
            for file in ("sitemap.xml", "robots.txt", "version.json", art.name):
                (dest / file).unlink(missing_ok=True)
            hero = (
                "data:image/webp;base64," + base64.b64encode(art.read_bytes()).decode()
            )
            metadata = ""
        style = (WEB / "style.css").read_text().replace("HERO_ASSET", hero)
        script = "\n".join(
            (WEB / n).read_text() for n in ("load.js", "model.js", "app.js")
        )
        html = (
            (WEB / "shell.html")
            .read_text()
            .replace("TITLE", escape(title))
            .replace("SITE_NAME", escape(name))
            .replace("<!--metadata-->", metadata)
            .replace("MODE", mode)
            .replace("SKY_NOTE", escape(site["note"]))
            .replace("SKY_QUESTION", escape(site["question"]))
            .replace("SKY_TIP", escape(site["tip"]))
            .replace("SKY_SAFETY", escape(site["safety"]))
        )
        html = (
            html.replace("<!--style-->", style)
            .replace("/*script*/", script)
            .replace("/*payload*/", data)
        )
        if production:
            html = html.replace("試作版", "ベータ版").replace(
                "noindex,nofollow", "index,follow"
            )
            for name in ("star", "sunset"):
                html = html.replace(
                    f'href="../{name}/"', f'href="https://{name}.8jo.app/"'
                )
            (dest / "version.json").write_text(packed({"code_version": sha}))
        (dest / "index.html").write_text(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, default=None)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--production", action="store_true")
    opts = parser.parse_args()
    now = datetime.now(JST)
    prior = now.date() - timedelta(days=1)
    night = prior if now.strftime("%H:%M") < solar(prior)["dawn"] else now.date()
    make(opts.day or night, opts.refresh, opts.production)
