"""Build standalone pages for local testing or both production hosts."""

import argparse
import base64
import json
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path

from astro import JST, position, solar
from weather import forecasts

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"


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
    data = packed(
        {"start": start.isoformat(), "az": bearing, "raw": raw, "astro": tables}
    )
    (build / "test-data.json").write_text(data)
    for mode, title, art in [("star", "星空", "stars"), ("sunset", "夕焼け", "sunset")]:
        dest = build / mode
        dest.mkdir(exist_ok=True)
        hero = (
            "data:image/webp;base64,"
            + base64.b64encode((WEB / (art + ".webp")).read_bytes()).decode()
        )
        style = (WEB / "style.css").read_text().replace("HERO_ASSET", hero)
        script = "\n".join(
            (WEB / n).read_text() for n in ("load.js", "model.js", "app.js")
        )
        html = (
            (WEB / "shell.html")
            .read_text()
            .replace("TITLE", title)
            .replace("MODE", mode)
            .replace(
                "SKY_NOTE",
                "星の配置はイメージです。"
                if mode == "star"
                else "夕日は春の位置をイメージして描いています。",
            )
        )
        html = (
            html.replace("<!--style-->", style)
            .replace("/*script*/", script)
            .replace("/*payload*/", data)
        )
        if production:
            summary = (
                "月明かりや雲の高さ、視程から、星が見えそうな時間を比較できます。"
                if mode == "star"
                else "島の上空と日没方向の沖合の雲から、夕日と夕焼けの見えやすさを比べられます。"
            )
            html = html.replace("試作版", "ベータ版").replace(
                "noindex,nofollow", "index,follow"
            )
            html = html.replace(
                "</head>",
                f'<link rel="canonical" href="https://{mode}.8jo.app/">'
                f'<meta name="description" content="八丈島の{title}スコア。{summary}7日間の早見表と気象モデル別の予報を掲載。"></head>',
            )
            for name in ("star", "sunset"):
                html = html.replace(
                    f'href="../{name}/"', f'href="https://{name}.8jo.app/"'
                )
            (dest / "version.json").write_text(
                packed({"code_version": os.environ.get("GITHUB_SHA", "local")})
            )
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
