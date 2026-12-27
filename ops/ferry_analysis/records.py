"""Read only forecast inputs and public call records. No database or ODPT access."""

import json
import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

from flight_forecast.app_config import JST
from flight_forecast.domains import FERRY_URL
from flight_forecast.ferry import _row
from flight_forecast.ferry_alerts import HOURS, ORIGINAL, REFERENCE
from flight_forecast.ferry_departures import DEPARTURE
from flight_forecast.ferry_islands import (
    ISLANDS,
    _models,
    predict,
    route_inputs,
    wave_inputs,
)
from flight_forecast.ferry_model import ferry_score
from flight_forecast.ferry_trial import MIKURA_V2_KEY, MIYAKE_KEY
from ops.ferry_analysis import weighted

NAMES = {"hachijo": "八丈島", "miyake": "三宅島", "mikura": "御蔵島"}
SLUGS = {"hachijo": "hachijojima", "miyake": "miyakejima", "mikura": "mikurasima"}
POINTS = ORIGINAL | REFERENCE
SITE = FERRY_URL


class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        if tag == "td":
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.rows[-1].append(" ".join("".join(self.cell).split()))
            self.cell = None


def outcomes(html, island, month, now, days=35):
    """Going to the island proxies the AM call, departing it the PM call."""
    parser = _Table()
    parser.feed(html)
    rows = parser.rows
    name = NAMES[island]
    if (
        len(rows) < 2
        or rows[0][1:3] != [name + "行き", name + "発"]
        or rows[1][1:3] != ["大型客船"] * 2
    ):
        raise ValueError("Unexpected island or vessel")
    today = now.astimezone(JST).date()
    seen = set()
    result = []
    for row in rows[2:]:
        if len(row) != 4:
            raise ValueError("Unexpected call record")
        day = date.fromisoformat(row[0][:10].replace("/", "-"))
        if day in seen or day.strftime("%Y%m") != month:
            raise ValueError("Invalid or duplicate date")
        seen.add(day)
        if not today - timedelta(days=days) <= day < today:
            continue
        for leg, value in zip(("am", "pm"), row[1:3], strict=True):
            if island == "hachijo" and leg == "pm":
                continue
            port = re.fullmatch(r"〇 ([^<>]{1,30}港)", value)
            if not port and value != "×":
                continue
            result.append(
                {
                    "arrival_date": day.isoformat(),
                    "island": island,
                    "leg": leg,
                    "cancelled": value == "×",
                    "port": port[1] if port else None,
                    "checked_at": now.isoformat(),
                    "source_url": record_url(island, month),
                }
            )
    return result


def record_url(island, month):
    return f"https://tma.main.jp/tokai/{SLUGS[island]}.php?ym={month}"


def published(html):
    tag = re.search(
        r'<script id="ferry-data" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    if not tag:
        raise ValueError("No public ferry data")
    payload = json.loads(tag[1])
    if [t["lead"] for t in payload["trips"]] != list(range(11)):
        raise ValueError("Expected eleven arrival days")
    return payload


def _trial(cache, island, leg, trip, captured):
    if trip["lead"] or island == "hachijo":
        return {}
    key = MIYAKE_KEY if island == "miyake" else MIKURA_V2_KEY
    record = cache.get(key, {}).get(trip["arr"], {})
    if record.get("arr") != trip["arr"] or record.get("captured") != captured:
        return {}
    values = record.get(leg, {})
    if not values:
        return {}
    return {
        "trial_version": key.lstrip("_"),
        "trial_risk": values["trial"],
        "prior_risk": values.get("prior"),
        "base_risk": values["base"],
        "components": json.dumps(
            {k: v for k, v in values.items() if k not in ("base", "trial", "prior")},
            allow_nan=False,
        ),
    }


def _hachijo(trip, points, inputs, stamp):
    # Match the production pressure cap, 4–6 day rule and range checks.
    # Score without looking at an official status or the observed result.
    data = {**trip, "allmax": inputs["peak"]}
    for hour, name in ((5, "miyake"), (6, "mikura"), (9, "hachijo")):
        data[name + "_m"] = points[hour]["ec_hs"]
        data[name + "_s"] = points[hour]["ec_t"]
    row = _row(data, stamp, {})
    return row["risk"] if row["score"] is not None else None


def forecast(trip, captured, now, cache, source, revision):
    stamp = datetime.fromisoformat(captured)
    if stamp.tzinfo is None or stamp > now:
        raise ValueError("Invalid issue time")
    stamp = stamp.astimezone(JST)
    day = date.fromisoformat(trip["arr"])
    lead = (day - stamp.date()).days
    if (
        not 1 <= lead <= 11
        or lead != trip["lead"] + 1
        or day - timedelta(days=1) != date.fromisoformat(trip["dep"])
    ):
        raise ValueError("Inconsistent forecast date or horizon")
    if (lead == 1 and stamp.time() >= DEPARTURE) or not trip["route"]:
        return [], []
    if [p["hr"] for p in trip["route"]] != list(HOURS) or any(
        POINTS[p["hr"]] != p["island"] for p in trip["route"]
    ):
        raise ValueError("Invalid route")
    common = {
        "arrival_date": trip["arr"],
        "captured_at": stamp.isoformat(),
        "lead_days": lead,
        "input_source": source,
        "analysis_sha": revision,
    }
    seas = []
    for p in trip["route"]:
        seas.append(
            dict(
                **common,
                hour_jst=p["hr"],
                point=p["island"],
                direction=p["leg"],
                wave_m=p["ec_hs"],
                period_s=p["ec_t"],
                wave_from_deg=p.get("ec_d"),
                pressure_hpa=trip["hachijo_msl_hpa"],
                wind_wave_m=p.get("ww"),
                wind_wave_from_deg=p.get("wd"),
                swell_m=p.get("sw"),
                swell_from_deg=p.get("sd"),
                swell_period_s=p.get("st"),
                current_mps=p.get("u"),
                current_direction_deg=p.get("ud"),
                wave_power_kwm=p.get("flux"),
            )
        )
    points, inputs = route_inputs(trip)
    calls = []
    for island, hours in (
        ("hachijo", (9,)),
        *((s, info[1:]) for s, info in ISLANDS.items()),
    ):
        for leg, hour in zip(("am", "pm"), hours):
            trial = _trial(cache, island, leg, trip, captured)
            if trial:
                risk = trial.pop("base_risk")
            elif island == "hachijo":
                risk = _hachijo(trip, points, inputs, stamp)
            else:
                stages = _models()[island + "_" + leg]
                model = (
                    stages.get("later", stages["next"]) if lead > 1 else stages["next"]
                )
                risk = predict(model, {**wave_inputs(points[hour]), **inputs})
            for value in (risk, trial.get("trial_risk"), trial.get("prior_risk")):
                if value is not None and (
                    type(value) not in (int, float) or not 0 <= value <= 1
                ):
                    raise ValueError("Invalid cancellation estimate")
            score = (
                None
                if risk is None
                else ferry_score(risk, lead, points[hour].get("gust"))
            )
            if lead == 1 and island != "hachijo":
                score = trip.get("port_scores", {}).get(str(hour), score)
                if score is not None and (type(score) not in (int, float) or not 0 <= score <= 100):
                    raise ValueError("Invalid published call score")
            calls.append(
                dict(
                    **common,
                    island=island,
                    leg=leg,
                    hour_jst=hour,
                    base_risk=risk,
                    model_score=score,
                    **trial,
                )
            )
            weighted.add_score(calls[-1], trip, points, inputs)
    return calls, seas


def collect(payload, cache, now, revision):
    """Include saved last calls across midnight. Never attach trials to another run."""
    snapshots = {}
    if payload:
        for trip in payload["trips"]:
            # Never count a re-displayed estimate as a new prediction.
            if "cached_at" in trip or not trip["route"]:
                continue
            snapshots[(trip["arr"], payload["fetched_at"])] = (trip, "pages")
    for day in (now.date(), now.date() + timedelta(days=1)):
        row = cache.get(day.isoformat())
        if row and row["trip"]["arr"] == day.isoformat() and row["trip"]["lead"] == 0:
            snapshots[(day.isoformat(), row["captured"])] = (row["trip"], "cache")
    calls, seas = [], []
    for (_, stamp), (trip, source) in snapshots.items():
        c, s = forecast(trip, stamp, now, cache, source, revision)
        calls.extend(c)
        seas.extend(s)
    return calls, seas
