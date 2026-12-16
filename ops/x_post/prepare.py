"""Plan a JST post and capture the published board. No X credentials needed."""

import argparse
import json
import shutil
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import urlopen

from ops.forecast_screenshot.capture import (
    JST,
    SITE,
    WIDTH,
    capture,
    serve_public_asset,
)

START = date(2026, 12, 17)
AUTO_POST_TIME = "06:55"
# Other times select the content of manual previews only.
PREVIEW_SLOTS = {AUTO_POST_TIME: "ANA1891", "12:00": "ANA1893", "15:25": "ANA1895", "22:00": None}
GRACE = timedelta(minutes=5)
OUTPUT = Path("dist/x-post")


def due_slot(now):
    now = now.astimezone(JST)
    target = datetime.fromisoformat(f"{now.date()}T{AUTO_POST_TIME}:00+09:00")
    if now.date() >= START and target - timedelta(minutes=30) <= now < target + GRACE:
        return target
    return None


def check_window(target, now):
    if target != due_slot(now) or now < target:
        raise ValueError("投稿時間外です。送信を中止します。")


def checked_time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("タイムゾーンのない時刻です。")
    return stamp.astimezone(JST)


def caption(feed, artifact, now, flight):
    today = now.date()
    updated = checked_time(feed["updated_at"])
    generated = checked_time(feed["generated_at"])
    expires = checked_time(feed["expires_at"])
    if not (
        artifact and artifact != "unknown" and artifact == feed["artifact_id"]
        and feed["version"] == 1 and feed["route"] == "HND-HAC"
        and feed["reference_date"] == today.isoformat()
        and updated.date() == today and updated <= generated <= now + timedelta(minutes=1)
        and now + timedelta(minutes=1) < expires
    ):
        raise ValueError("公開画面と予報データが不一致、または予報が期限切れです。")
    day = today if flight else today + timedelta(days=1)
    rows = [r for r in feed["flights"] if r["date"] == day.isoformat()
            and (not flight or r["flight"] == flight)]
    if not any(r["status"] == "cancelled" or (
        r["status"] == "available" and r["score"] is not None
        and checked_time(r["display_until"]) > now + timedelta(minutes=1)
    ) for r in rows):
        raise ValueError("対象便の有効な予報・欠航発表がありません。")
    subject = f"{flight}（{list(PREVIEW_SLOTS.values()).index(flight) + 1}便）" if flight else "明日の3便"
    return (
        f"【{day.month}/{day.day}（{'月火水木金土日'[day.weekday()]}）羽田発→八丈島】\n"
        f"{subject}の運航目安\n"
        f"予報取得 {updated.month}/{updated.day} {updated:%H:%M}（日本時間）\n\n"
        "スコアは独自の参考指標です。実際の運航確率ではありません。"
        "最新の運航状況はANA公式でご確認ください。\n#八丈島"
    )


def prepare(target=None):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"))
        page = browser.new_page(viewport={"width": WIDTH, "height": 1800},
                                device_scale_factor=2, timezone_id="Asia/Tokyo", locale="ja-JP")
        page.route("**/*", serve_public_asset)
        if target:
            time.sleep(max(0, target.timestamp() - time.time()))
            check_window(target, datetime.now(JST))
        # A deployment can switch between the two reads. Never mix publications.
        for attempt in range(3):
            query = f"?capture={time.time_ns()}"
            page.goto(SITE + query, timeout=60000)
            artifact = page.locator('meta[name="forecast-artifact-id"]').get_attribute("content")
            with urlopen(SITE + "api/v1/forecast.json" + query, timeout=15) as response:
                feed = json.load(response)
            if artifact == feed["artifact_id"]:
                break
            if attempt < 2:
                time.sleep(4)
        now = datetime.now(JST)
        clock = target.strftime("%H:%M") if target else next(
            (clock for clock in PREVIEW_SLOTS if clock >= now.strftime("%H:%M")), "22:00"
        )
        flight = PREVIEW_SLOTS[clock]
        text = caption(feed, artifact, now, flight)
        capture(page, "day" if flight else "night", OUTPUT, now)
        browser.close()
    print(text)
    (OUTPUT / "caption.txt").write_text(text, encoding="utf-8")
    (OUTPUT / "metadata.json").write_text(json.dumps({
        "target": target.isoformat() if target else None,
        "expires_at": feed["expires_at"], "artifact": artifact,
    }), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--target")
    args = parser.parse_args()
    if args.plan:
        target = due_slot(datetime.now(JST))
        if target:
            print(f"target={target.isoformat()}")
            print(f"name=x-post-{target:%Y%m%d-%H%M}")
    else:
        target = checked_time(args.target) if args.target else None
        if target and target != due_slot(datetime.now(JST)):
            raise SystemExit("指定枠の準備時間外です。")
        prepare(target)
