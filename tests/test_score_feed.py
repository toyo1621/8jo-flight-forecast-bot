import json
from datetime import date

import pytest

from flight_forecast.build_static import SITE_URL
from flight_forecast.presentation import build_forecast_board
from flight_forecast.score_feed import build_score_feed

STAMP = "2026-12-16T07:00:00+09:00"


def feed(updated=STAMP, generated=STAMP, **changes):
    flight = {
        "raw_number": "ANA1891",
        "probability": 82.5,
        "calculation_status": "available",
        "similar_history": [{"status": "private"}],
        "wind_speed": 9.0,
        "gfs_probability": 12.3,
        "ecmwf_probability": 91.2,
        "warning_msg": "視程不良リスク小（4km）、突風注意小 (予報突風: 10.5 m/s)",
        **changes,
    }
    days = [
        {
            "date": f"2026-12-{d}",
            "flights": [flight, {**flight, "raw_number": "ANA1892"}],
        }
        for d in range(15, 20)
    ]
    return build_score_feed(
        build_forecast_board(days, date(2026, 12, 16)),
        updated_at=updated,
        generated_at=generated,
        artifact_id="forecast-id",
        site_url=SITE_URL,
    )


def test_feed_selects_only_the_published_scores_and_hnd_flights():
    data = feed()
    assert data["disclaimer"] == "独自の参考指標です。運航可否は最終的に機長・航空会社の判断に従ってください。"
    assert data["artifact_id"] == "forecast-id"
    assert data["expires_at"] == "2026-12-16T09:30:00+09:00"
    assert [(f["date"], f["flight"]) for f in data["flights"]] == [
        (f"2026-12-{d}", f"ANA189{n}") for d in range(16, 19) for n in (1, 3, 5)
    ]
    assert data["flights"][0] == {
        "flight": "ANA1891",
        "date": "2026-12-16",
        "score": 82.5,
        "model_scores": {"GFS": 12.3, "ECMWF": 91.2},
        "status_label": "予測表示中",
        "grade": "〇",
        "status": "available",
        "display_until": "2026-12-16T08:50:00+09:00",
        "risk": "視程不良リスク小 ほか",
        "detail_url": SITE_URL + "forecast/2026-12-16/#flight-2026-12-16-ANA1891",
    }
    assert data["flights"][1]["status"] == "unavailable"
    assert all(
        key not in json.dumps(data)
        for key in ("wind_speed", "private", "gfs_probability", "4km")
    )


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"calculation_status": "insufficient_history"}, "unavailable"),
        ({"calculation_status": "weather_missing"}, "unavailable"),
        ({"calculation_status": "expired"}, "expired"),
        ({"service_announcement": {"status": "cancelled"}}, "cancelled"),
        ({"probability": float("nan")}, "unavailable"),
        ({"probability": True}, "unavailable"),
        ({"probability": 98}, "unavailable"),
        ({"generated": "2026-12-16T08:50:00+09:00"}, "expired"),
        (
            {
                "updated": "2026-12-16T06:00:00+09:00",
                "generated": "2026-12-16T08:30:00+09:00",
            },
            "stale",
        ),
        ({"updated": "2026-12-16T07:01:00+09:00"}, "stale"),
        ({"updated": None}, "stale"),
        ({"updated": "invalid"}, "stale"),
    ],
)
def test_unavailable_entries_never_disclose_scores(changes, status):
    row = feed(**changes)["flights"][0]
    assert row["status"] == status
    assert row["model_scores"] == {"GFS": None, "ECMWF": None}
    if status == "expired":
        assert row["status_label"] == "予測表示終了"
    assert all(
        row[k] is None
        for k in ("score", "grade", "risk", "detail_url", "display_until")
    )


def test_night_expiry_follows_fetch_not_build_and_keeps_zero():
    result = feed(updated="2026-12-15T18:00:00Z", probability=0, warning_msg="特になし")
    assert result["expires_at"] == "2026-12-16T07:30:00+09:00"
    row = result["flights"][0]
    assert (row["grade"], row["score"], row["risk"]) == ("×", 0, None)


@pytest.mark.parametrize("value", [None, True, -1, 98, float("nan"), float("inf")])
def test_model_scores_preserve_zero_and_reject_invalid_values_independently(value):
    row = feed(gfs_probability=value, ecmwf_probability=0)["flights"][0]
    assert row["score"] == 82.5
    assert row["model_scores"] == {"GFS": None, "ECMWF": 0}
