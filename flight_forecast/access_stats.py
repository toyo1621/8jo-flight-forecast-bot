import json
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

import requests

from flight_forecast.app_config import JST
from flight_forecast.domains import FERRY, FLIGHT, LEGACY, sites

GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"
DEFAULT_HOST = "toyo1621.github.io"
DEFAULT_PATH_PATTERN = "/8jo-flight-forecast-bot%"
FERRY_PATH = urlsplit(LEGACY).path + "38/"
FERRY_HOST = urlsplit(FERRY).hostname
FERRY_TRACKING_START = "2026-12-28"
ACCESS_STATS_DAYS = 7
DEFAULT_ACCESS_STATS_FILE = (
    Path(__file__).resolve().parent.parent / ".cache" / "access_stats.json"
)
UTC = timezone.utc
ACCESS_STATS_STATUSES = {"available", "stale", "unavailable"}

DAILY_PAGEVIEWS_QUERY = """
query DailyPageViews($accountTag: string, $start: Time, $end: Time, $host: string, $path: string) {
  viewer {
    accounts(filter: { accountTag: $accountTag }) {
      rumPageloadEventsAdaptiveGroups(
        filter: {
          datetime_geq: $start
          datetime_lt: $end
          requestHost: $host
          requestPath_like: $path
        }
        limit: 10000
        orderBy: [count_DESC]
      ) {
        count
        dimensions {
          requestPath
        }
      }
    }
  }
}
"""


def _utc_window_for_jst_day(day):
    start = datetime.combine(day, time.min, tzinfo=JST).astimezone(UTC)
    end = start + timedelta(days=1)
    return start.isoformat(timespec="seconds").replace("+00:00", "Z"), end.isoformat(
        timespec="seconds"
    ).replace("+00:00", "Z")


def _pageview_counts(payload, host):
    if not isinstance(payload, dict):
        raise TypeError("Cloudflare Analyticsの応答形式が正しくありません。")
    if payload.get("errors"):
        raise ValueError("Cloudflare Analytics APIがクエリを拒否しました。")

    try:
        accounts = payload["data"]["viewer"]["accounts"]
    except (KeyError, TypeError):
        raise ValueError("Cloudflare Analyticsのデータが見つかりません。") from None
    if not isinstance(accounts, list) or len(accounts) != 1:
        raise ValueError("Cloudflare Analyticsのアカウント応答が正しくありません。")

    groups = accounts[0].get("rumPageloadEventsAdaptiveGroups")
    if not isinstance(groups, list):
        raise TypeError("Cloudflare Analyticsの日別データが正しくありません。")
    if len(groups) >= 10000:
        raise ValueError("Cloudflare Analyticsの日別データが取得上限に達しました。")

    totals = {"flight": 0, "ferry": 0}
    for group in groups:
        if not isinstance(group, dict):
            raise TypeError("Cloudflare Analyticsの集計行が正しくありません。")
        count = group.get("count")
        if isinstance(count, bool) or not isinstance(count, (int, float)) or count < 0:
            raise ValueError("Cloudflare Analyticsのアクセス数が正しくありません。")
        dimensions = group.get("dimensions")
        path = dimensions.get("requestPath") if isinstance(dimensions, dict) else None
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError("Cloudflare Analyticsのページパスが正しくありません。")
        ferry = host == FERRY_HOST or (
            host == DEFAULT_HOST
            and (path == FERRY_PATH.rstrip("/") or path.startswith(FERRY_PATH))
        )
        totals["ferry" if ferry else "flight"] += int(count)
    return totals


def _fetch_daily_counts(
    day,
    account_id,
    api_token,
    host=DEFAULT_HOST,
    path_pattern=DEFAULT_PATH_PATTERN,
    session=None,
):
    start, end = _utc_window_for_jst_day(day)
    response = (session or requests).post(
        GRAPHQL_URL,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        },
        json={
            "query": DAILY_PAGEVIEWS_QUERY,
            "variables": {
                "accountTag": account_id,
                "start": start,
                "end": end,
                "host": host,
                "path": path_pattern,
            },
        },
        timeout=20,
    )
    response.raise_for_status()
    return _pageview_counts(response.json(), host)


def fetch_daily_pageviews(
    day,
    account_id,
    api_token,
    host=DEFAULT_HOST,
    path_pattern=DEFAULT_PATH_PATTERN,
    session=None,
):
    counts = _fetch_daily_counts(day, account_id, api_token, host, path_pattern, session)
    return counts["ferry" if host == FERRY_HOST else "flight"]


def _parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _date_label(day):
    return f"{day.month}/{day.day}"


def build_access_stats(
    today=None,
    days=ACCESS_STATS_DAYS,
    tracking_started_on=None,
    fetcher=fetch_daily_pageviews,
    **fetcher_kwargs,
):
    today = today or datetime.now(JST).date()
    if isinstance(today, datetime):
        today = today.date()
    if not isinstance(today, date) or days <= 0:
        raise ValueError("アクセス数の日付範囲が正しくありません。")

    started_on = _parse_date(tracking_started_on) if tracking_started_on else None
    result_days = []
    for offset in range(days - 1, -1, -1):
        current_day = today - timedelta(days=offset)
        pageviews = None
        if started_on is None or current_day >= started_on:
            pageviews = fetcher(current_day, **fetcher_kwargs)
        result_days.append(
            {
                "date": current_day.isoformat(),
                "label": _date_label(current_day),
                "pageviews": pageviews,
            }
        )
    return {
        "days": result_days,
        "generated_at": datetime.now(JST).isoformat(timespec="minutes"),
        "source": "Cloudflare Web Analytics",
        "status": "available",
        "status_reason": None,
    }


def _default_access_stats(status="unavailable", status_reason=None):
    return {
        "days": [],
        "generated_at": None,
        "source": None,
        "status": status,
        "status_reason": status_reason,
    }


def load_access_stats(path=None):
    path = Path(path) if path is not None else DEFAULT_ACCESS_STATS_FILE
    if not path.exists():
        return _default_access_stats()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _default_access_stats()
    if not isinstance(payload, dict) or not isinstance(payload.get("days"), list):
        return _default_access_stats()
    normalized = dict(payload)
    ferry = normalized.get("ferry")
    if not isinstance(ferry, dict) or not isinstance(ferry.get("days"), list):
        normalized.pop("ferry", None)
    status = normalized.get("status")
    if status not in ACCESS_STATS_STATUSES:
        status = "available" if normalized["days"] else "unavailable"
    normalized["status"] = status
    normalized.setdefault("status_reason", None)
    return normalized


def write_access_stats(payload, path=None):
    path = Path(path) if path is not None else DEFAULT_ACCESS_STATS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _stale(payload):
    if payload.get("days"):
        payload["status"] = "stale"
        payload["status_reason"] = "cloudflare_unavailable"
        payload["stale_at"] = datetime.now(JST).isoformat(timespec="minutes")
    else:
        payload = _default_access_stats(
            status="unavailable", status_reason="cloudflare_unavailable"
        )
        payload["checked_at"] = datetime.now(JST).isoformat(timespec="minutes")
    return payload


def mark_access_stats_stale(path=None):
    """Keep the last successful counts visible while recording API failure."""
    payload = load_access_stats(path)
    ferry = payload.pop("ferry", None)
    payload = _stale(payload)
    if ferry is not None:
        payload["ferry"] = _stale(ferry)
    write_access_stats(payload, path)
    return payload


def fetch_from_environment(today=None):
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    api_token = os.getenv("CLOUDFLARE_ANALYTICS_API_TOKEN")
    if not account_id or not api_token:
        raise ValueError("Cloudflare Analytics用の環境変数が設定されていません。")
    today = today or datetime.now(JST).date()
    host = os.getenv("CLOUDFLARE_ANALYTICS_HOST", DEFAULT_HOST)
    pattern = os.getenv("CLOUDFLARE_ANALYTICS_PATH", DEFAULT_PATH_PATTERN)
    flight_url, ferry_url = sites(os.getenv("SCORE_DOMAINS", ""))

    # On GitHub Pages both boards share a host. Group once per JST day,
    # keep only the two totals and never cache or publish the paths.
    @cache
    def counts(day, hostname, path_pattern):
        return _fetch_daily_counts(day, account_id, api_token, hostname, path_pattern)

    def views(day, board, url):
        # Cutover can fall in the middle of a JST day. Only the actual
        # content pages carry a beacon (never previews or redirects).
        if url in (FLIGHT, FERRY):
            old = counts(day, DEFAULT_HOST, DEFAULT_PATH_PATTERN)[board]
            return old + counts(day, urlsplit(url).hostname, "/%")[board]
        return counts(day, host, pattern)[board]

    flight = build_access_stats(
        today=today,
        tracking_started_on=os.getenv("CLOUDFLARE_ANALYTICS_START_DATE"),
        fetcher=lambda day: views(day, "flight", flight_url),
    )
    try:
        flight["ferry"] = build_access_stats(
            today=today,
            tracking_started_on=FERRY_TRACKING_START,
            fetcher=lambda day: views(day, "ferry", ferry_url),
        )
        # The first build runs before the beacon can record any visits.
        current = flight["ferry"]["days"][-1]
        if current["date"] == FERRY_TRACKING_START and current["pageviews"] == 0:
            current.update(pageviews=None, pending=True)
    except (requests.RequestException, ValueError, TypeError, KeyError):
        print("::warning::船のアクセス数を取得できませんでした。")
        flight["ferry"] = _stale(load_access_stats().get("ferry", {}))
    return flight


if __name__ == "__main__":
    if sys.argv[1:] == ["--mark-stale"]:
        mark_access_stats_stale()
    elif sys.argv[1:]:
        raise SystemExit("usage: python -m flight_forecast.access_stats [--mark-stale]")
    else:
        write_access_stats(fetch_from_environment())
