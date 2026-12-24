"""Capture the published Hachijo flight board as a PNG. No posting or scheduling."""

import argparse
import math
import os
import shutil
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen

SITE = "https://toyo1621.github.io/8jo-flight-forecast-bot/"
if os.getenv("SCORE_DOMAINS") == "both":
    SITE = "https://flightscore.8jo.app/"
JST = timezone(timedelta(hours=9))
WIDTH = 980
CARD_DAYS = 3
TABLE_DAYS = 8
WEATHER_CREDIT = "気象データ：気象庁・GFS・ECMWFほか（Open-Meteo経由）"


def auto_mode(now, last_arrival, all_expired):
    # Match the site's display window. These are arrival times, not departure times.
    if all_expired or now > last_arrival + timedelta(minutes=30):
        return "night"
    return "day"


def serve_public_asset(route):
    # Use the system CA store and skip third-party analytics.
    url = route.request.url
    if not url.startswith(SITE):
        route.abort()
        return
    with urlopen(url, timeout=20) as response:
        route.fulfill(body=response.read(), content_type=response.headers["Content-Type"])


def capture(page, mode, output, now):
    board = page.locator("[data-forecast-board][data-interactive=true]")
    board.wait_for(state="visible", timeout=10000)
    today = now.date()
    if board.get_attribute("data-reference-date") != today.isoformat():
        raise ValueError("公開ページの基準日が日本時間の今日と一致しません。")

    days = board.locator(".days > .day")
    week = board.locator("[data-week-day]")
    expected = [(today + timedelta(days=i)).isoformat() for i in range(CARD_DAYS + TABLE_DAYS)]
    dates = board.locator(".day-heading time, [data-week-day] summary time")
    if dates.evaluate_all("items => items.map(t => t.dateTime)") != expected:
        raise ValueError("カードと早見表の日付が今日から10日先まで連続していません。")
    if days.count() != CARD_DAYS or week.count() != TABLE_DAYS or any(
        day.locator(".forecast-tile").count() != 3 for day in days.all()
    ):
        raise ValueError("3便の表示を確認できません。")
    if not days.nth(1).locator("[data-forecast-relative]").is_visible():
        raise ValueError("相対日付が表示されていません。")

    footer = board.locator(".forecast-board__footer p")
    if "ANA公式" not in footer.inner_text():
        raise ValueError("スコアの注意書きを確認できません。")
    credit = footer.locator(".forecast-board__credit")
    if not credit.is_visible() or credit.inner_text() != WEATHER_CREDIT:
        raise ValueError("気象データの出典を確認できません。")
    page.evaluate("document.fonts.ready")
    if not days.locator(".flights").evaluate_all(
        "rows => rows.every(row => new Set([...row.querySelectorAll('.forecast-tile')].map(t => t.offsetTop)).size === 1)"
    ):
        raise ValueError("3便が横並びになっていません。")
    if not days.locator("img").evaluate_all("images => images.every(i => i.complete && i.naturalWidth > 0)"):
        raise ValueError("比較モデルの画像を読み込めません。")
    if mode == "auto":
        flights = days.first.locator(".forecast-tile")
        arrival = flights.last.locator(".forecast-tile__identity p").inner_text().split()[0]
        last = datetime.combine(today, time.fromisoformat(arrival), JST)
        expired = flights.filter(has_text="予測表示終了").count() == 3
        mode = auto_mode(now, last, expired)

    # Include the credit and leave the following link outside the crop.
    bottom = math.ceil(credit.evaluate("el => el.getBoundingClientRect().bottom + scrollY")) + 6
    starts = {
        "day": board.locator(".forecast-board__header"),
        "night": days.nth(1).locator(".day-heading"),
    }
    print(page.locator(".header--home .updated").inner_text())
    for name in starts if mode == "both" else [mode]:
        top = math.floor(starts[name].evaluate("el => el.getBoundingClientRect().top + scrollY")) - 9
        if top < 0 or bottom <= top or bottom > page.evaluate("document.body.scrollHeight"):
            raise ValueError("撮影範囲がページの外です。")
        clip = {"x": 0, "y": top, "width": WIDTH, "height": bottom - top}
        png = page.screenshot(clip=clip, animations="disabled", full_page=True, type="png")
        output.mkdir(exist_ok=True, parents=True)
        path = output / f"hachijo-{now:%Y%m%d-%H%M%S}-{name}.png"
        with path.open("xb") as image:
            image.write(png)
        print(path, clip)


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["auto", "day", "night", "both"], default="auto")
    parser.add_argument("--output-dir", type=Path, default=Path("dist/screenshots"))
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(
            viewport={"width": WIDTH, "height": 1800},
            device_scale_factor=2, timezone_id="Asia/Tokyo", locale="ja-JP",
        )
        page.route("**/*", serve_public_asset)
        page.goto(f"{SITE}?capture={int(datetime.now(JST).timestamp())}", timeout=60000)
        capture(page, args.mode, args.output_dir, datetime.now(JST))
        browser.close()


if __name__ == "__main__":
    main()
