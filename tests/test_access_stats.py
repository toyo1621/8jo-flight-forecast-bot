import json
from datetime import date
from unittest.mock import Mock

import pytest

from flight_forecast.access_stats import (
    DAILY_PAGEVIEWS_QUERY,
    _utc_window_for_jst_day,
    build_access_stats,
    fetch_daily_pageviews,
    fetch_from_environment,
    load_access_stats,
    mark_access_stats_stale,
)


def test_utc_window_for_jst_day_is_exactly_one_day():
    start, end = _utc_window_for_jst_day(date(2026, 8, 24))

    assert start == "2026-08-23T15:00:00Z"
    assert end == "2026-08-24T15:00:00Z"


def test_fetch_daily_pageviews_sums_only_flight_paths():
    response = Mock()
    response.json.return_value = {
        "data": {
            "viewer": {
                "accounts": [
                    {
                        "rumPageloadEventsAdaptiveGroups": [
                            {
                                "count": 15,
                                "dimensions": {
                                    "requestPath": "/8jo-flight-forecast-bot/38/"
                                },
                            },
                            {
                                "count": 2,
                                "dimensions": {
                                    "requestPath": "/8jo-flight-forecast-bot/"
                                },
                            },
                            {
                                "count": 3,
                                "dimensions": {
                                    "requestPath": "/8jo-flight-forecast-bot/forecast/2026-08-24/"
                                },
                            },
                        ]
                    }
                ]
            }
        },
        "errors": None,
    }
    session = Mock()
    session.post.return_value = response

    result = fetch_daily_pageviews(
        date(2026, 8, 24),
        account_id="account-id",
        api_token="token",
        session=session,
    )

    assert result == 5
    response.raise_for_status.assert_called_once()
    request = session.post.call_args.kwargs["json"]
    assert request["query"] == DAILY_PAGEVIEWS_QUERY
    assert request["variables"]["start"] == "2026-08-23T15:00:00Z"
    assert request["variables"]["end"] == "2026-08-24T15:00:00Z"


def test_fetch_daily_pageviews_rejects_graphql_errors():
    response = Mock()
    response.json.return_value = {"errors": [{"message": "unauthorized"}]}
    session = Mock()
    session.post.return_value = response

    with pytest.raises(ValueError, match="クエリを拒否"):
        fetch_daily_pageviews(
            date(2026, 8, 24),
            account_id="account-id",
            api_token="token",
            session=session,
        )


def test_build_access_stats_marks_pre_tracking_days_unmeasured():
    requested_days = []

    def fake_fetcher(day, **kwargs):
        requested_days.append(day)
        return 7

    result = build_access_stats(
        today=date(2026, 8, 24),
        tracking_started_on="2026-08-24",
        fetcher=fake_fetcher,
    )

    assert [item["pageviews"] for item in result["days"]] == [
        None,
        None,
        None,
        None,
        None,
        None,
        7,
    ]
    assert requested_days == [date(2026, 8, 24)]
    assert result["status"] == "available"


def test_load_access_stats_returns_default_for_invalid_json(tmp_path):
    path = tmp_path / "access_stats.json"
    path.write_text(json.dumps({"days": "invalid"}), encoding="utf-8")

    assert load_access_stats(path) == {
        "days": [],
        "generated_at": None,
        "source": None,
        "status": "unavailable",
        "status_reason": None,
    }


def test_mark_access_stats_stale_preserves_last_successful_counts(tmp_path):
    path = tmp_path / "access_stats.json"
    path.write_text(
        json.dumps(
            {
                "days": [{"date": "2026-08-24", "pageviews": 12}],
                "generated_at": "2026-08-24T09:00+09:00",
                "source": "Cloudflare Web Analytics",
                "status": "available",
            }
        ),
        encoding="utf-8",
    )

    result = mark_access_stats_stale(path)

    assert result["status"] == "stale"
    assert result["status_reason"] == "cloudflare_unavailable"
    assert result["days"][0]["pageviews"] == 12
    assert result["generated_at"] == "2026-08-24T09:00+09:00"
    assert load_access_stats(path)["status"] == "stale"


def test_mark_access_stats_stale_without_previous_data_is_unavailable(tmp_path):
    path = tmp_path / "access_stats.json"

    result = mark_access_stats_stale(path)

    assert result["days"] == []
    assert result["status"] == "unavailable"
    assert result["status_reason"] == "cloudflare_unavailable"


def _analytics(monkeypatch, phase=""):
    for key, val in {
        "CLOUDFLARE_ACCOUNT_ID": "example",
        "CLOUDFLARE_ANALYTICS_API_TOKEN": "api-secret",
        "CLOUDFLARE_ANALYTICS_HOST": "flightscore.8jo.app"
        if phase == "both"
        else "toyo1621.github.io",
        "CLOUDFLARE_ANALYTICS_PATH": "/%"
        if phase == "both"
        else "/8jo-flight-forecast-bot%",
        "SCORE_DOMAINS": phase,
    }.items():
        monkeypatch.setenv(key, val)

    calls = []

    def post(url, headers, json, timeout):
        variables = json["variables"]
        calls.append((variables["host"], variables["path"]))
        assert "requestPath" in json["query"]
        if variables["host"] == "38score.8jo.app":
            paths = [("/", 5), ("/trends/", 7)]
        elif variables["host"] == "flightscore.8jo.app":
            paths = [("/", 11)]
        else:
            prefix = "/8jo-flight-forecast-bot/"
            paths = [
                (prefix, 10),
                (prefix + "forecast/2026-12-28/", 1),
                (prefix + "38/", 3),
                (prefix + "38/trends/", 4),
            ]
        groups = [
            {"dimensions": {"requestPath": path}, "count": n} for path, n in paths
        ]
        response = Mock()
        account = {"rumPageloadEventsAdaptiveGroups": groups}
        response.json.return_value = {"data": {"viewer": {"accounts": [account]}}}
        return response

    monkeypatch.setattr("flight_forecast.access_stats.requests.post", post)
    return calls


@pytest.mark.parametrize("phase", ["", "preview", "ferry", "both"])
def test_ferry_and_flight_views_are_separate_even_on_shared_host(monkeypatch, phase):
    calls = _analytics(monkeypatch, phase)
    data = fetch_from_environment(today=date(2026, 12, 28))
    split = phase in ("ferry", "both")
    assert len(calls) == (8 if split else 7)
    if split:
        assert calls[-1] == ("38score.8jo.app", "/%")
    assert [row["pageviews"] for row in data["days"]] == [11] * 7
    assert [row["pageviews"] for row in data["ferry"]["days"]] == [None] * 6 + [
        12 if split else 7
    ]
    assert "api-secret" not in json.dumps(data) and "requestPath" not in json.dumps(
        data
    )


def test_ferry_outage_preserves_only_its_own_counts(monkeypatch, tmp_path):
    _analytics(monkeypatch, "both")
    path = tmp_path / "cache.json"
    monkeypatch.setattr("flight_forecast.access_stats.DEFAULT_ACCESS_STATS_FILE", path)
    full = fetch_from_environment(today=date(2027, 1, 4))
    path.write_text(json.dumps(full))

    def counts(day, account_id, api_token, host, pattern):
        if host == "38score.8jo.app":
            raise ValueError("offline")
        return {"flight": 45, "ferry": 0}

    monkeypatch.setattr("flight_forecast.access_stats._fetch_daily_counts", counts)
    data = fetch_from_environment(today=date(2027, 1, 5))
    assert data["status"] == "available"
    assert data["days"][-1]["pageviews"] == 45
    assert data["ferry"]["status"] == "stale"
    assert data["ferry"]["days"] == full["ferry"]["days"]
    assert data["ferry"]["generated_at"] == full["ferry"]["generated_at"]
    fallback = mark_access_stats_stale()
    assert fallback["status"] == fallback["ferry"]["status"] == "stale"
    assert fallback["ferry"]["days"][-1]["pageviews"] == 12
    path.write_text(json.dumps({"days": full["days"]}))
    assert (
        fetch_from_environment(today=date(2027, 1, 5))["ferry"]["status"]
        == "unavailable"
    )


def test_missing_cloudflare_path_cannot_be_assigned_to_a_board():
    session = Mock()
    account = {"rumPageloadEventsAdaptiveGroups": [{"count": 55}]}
    session.post.return_value.json.return_value = {
        "data": {"viewer": {"accounts": [account]}}
    }
    with pytest.raises(ValueError, match="ページパス"):
        fetch_daily_pageviews(date(2026, 12, 28), "account", "token", session=session)


def test_first_publication_waits_for_ferry_beacon_then_keeps_measured_zeros(monkeypatch):
    _analytics(monkeypatch)
    monkeypatch.setattr(
        "flight_forecast.access_stats._fetch_daily_counts",
        lambda *args: {"flight": 45, "ferry": 0},
    )
    launch = fetch_from_environment(date(2026, 12, 28))["ferry"]["days"]
    assert launch[-1]["pageviews"] is None and launch[-1]["pending"]
    assert all(row["pageviews"] is None and "pending" not in row for row in launch[:-1])
    normal = fetch_from_environment(date(2026, 12, 29))["ferry"]["days"]
    assert [row["pageviews"] for row in normal[-2:]] == [0, 0]
