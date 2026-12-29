"""Render the Tokyo to Hachijojima overnight ferry by arrival date in Japan."""

import logging
from datetime import date, datetime, timedelta

from flask import render_template

from flight_forecast.app_config import JST
from flight_forecast.ferry_alerts import (
    CAUTION,
    LABELS,
    RISE,
    WARNING,
    analyze,
    past_example,
    yaene_advisory,
)
from flight_forecast.ferry_cache import fill_missing, save_weather
from flight_forecast.ferry_departures import load_departures, save_departure
from flight_forecast.ferry_history import similar_history
from flight_forecast.ferry_islands import island_boards
from flight_forecast.ferry_model import (
    ferry_score,
    gust_adjustment,
    score_trip,
)
from flight_forecast.ferry_odpt import (
    CANCELLED,
    DISPLAY_LIMIT,
    REVIEW,
    Notice,
    Report,
    load_report,
)
from flight_forecast.ferry_operations import ARRIVAL_CLOCKS
from flight_forecast.ferry_weather import fetch_ferry_weather, missing_trip
from flight_forecast.score_limits import bounded_score, score_cap, score_floor

OFFICIAL = "https://www.tokaikisen.co.jp/schedule/#Hachijojima"
WEEK = "月火水木金土日"
GUIDE = {"alert_labels": LABELS, "caution": CAUTION, "warning": WARNING, "rise": RISE}
# 250 matched arrivals (2026-04-14 to 2026-12-19). Index zero is the
# departure day, i.e. one day before arrival. Model and historical baseline.
HORIZON = (
    (0.048579109, 0.188580401),
    (0.054910461, 0.188677380),
    (0.076073553, 0.188587275),
    (0.103771540, 0.188612574),
    (0.108476983, 0.188495372),
    (0.110683986, 0.188343173),
    (0.154485976, 0.188413070),
    (0.187230448, 0.188441343),
    (0.205325474, 0.188346598),
    (0.213558733, 0.188569869),
    (0.238328582, 0.188428646),
)
# Manual notices must match this direction, service and arrival date.
CANCELLATIONS = {
    "2026-12-21": ("現地海上不良", datetime(2026, 12, 20, 13, tzinfo=JST)),
}
FEATURES = {
    "miyake_m": ("三宅島の波高", "m"),
    "mikura_m": ("御蔵島の波高", "m"),
    "hachijo_m": ("八丈島の波高", "m"),
    "miyake_s": ("三宅島の波周期", "秒"),
    "mikura_s": ("御蔵島の波周期", "秒"),
    "hachijo_s": ("八丈島の波周期", "秒"),
    "hachijo_msl_hpa": ("八丈島の海面気圧", "hPa"),
    "allmax": ("3島の往復最大波高", "m"),
}


def _with_operations(report, operations, now):
    """Merge only matching island calls. A plan cannot lift a cancellation."""
    notices = report.notices.copy()
    calls = report.calls.copy()
    today = now.date()
    tomorrow = today + timedelta(days=1)
    for (day, island, leg), op in operations.items():
        final = op.status in ("運航済み", "欠航済み")
        if day not in (today.isoformat(), tomorrow.isoformat()):
            continue
        if day != today.isoformat() and (final or leg != "am"):
            continue
        if island not in ("miyake", "mikura", "hachijo") or leg not in ("am", "pm"):
            continue
        if island == "hachijo" and (leg != "am" or day in CANCELLATIONS):
            continue
        if final:
            until = int(datetime.combine(tomorrow, datetime.min.time(), JST).timestamp())
        else:
            # Retain the announcement time shown to readers. A successful
            # recheck of the dated official row can refresh its display window.
            checked = op.verified_at or op.issued
            if not op.issued <= checked <= now:
                continue
            until = int(checked.timestamp()) + DISPLAY_LIMIT
            if op.decision_at is not None:
                until = min(until, int(op.decision_at.timestamp()))
        if until <= now.timestamp() or op.issued > now:
            continue
        target = notices if island == "hachijo" else calls
        key = day if island == "hachijo" else (day, island, leg)
        existing = target.get(key)
        odpt_review_at = None
        if existing:
            if existing.status == op.status == CANCELLED and op.event:
                # A supplementary reason must not shorten or extend the ODPT notice.
                if until >= existing.until:
                    target[key] = Notice(
                        CANCELLED, existing.issued, existing.until, existing.port, op.event
                    )
                continue
            if existing.status == REVIEW and op.status == "出航予定":
                # Keep both sources visible until the first one expires.
                odpt_review_at = existing.issued
                until = min(existing.until, until)
            elif existing.status == op.status == REVIEW and op.event:
                until = min(existing.until, until)
            elif (
                (existing.status == CANCELLED and op.status != "欠航済み")
                or (existing.status == REVIEW and not final and op.status != CANCELLED)
            ):
                continue
        target[key] = Notice(
            op.status, op.issued, until, op.port, op.event, odpt_review_at=odpt_review_at
        )
    return Report(notices, report.issued, report.partial, calls, report.times)


def _notice(arrival, now, notices):
    manual = CANCELLATIONS.get(arrival)
    if manual and manual[1] <= now:
        reason, confirmed = manual
        return {
            "short": reason,
            "confirmed": confirmed.strftime("%m/%d %H:%M"),
            "official": CANCELLED,
            "reason": f"東海汽船が{reason}のため八丈島行きの欠航を発表しました。公式発表を優先し、参考スコアは表示しません。",
        }
    alert = notices.get(arrival)
    if not alert:
        return {}
    info = {
        "notice": alert,
        "confirmed": (alert.odpt_review_at or alert.issued).strftime("%m/%d %H:%M"),
        "odpt_until": alert.until,
    }
    if alert.status == REVIEW or alert.odpt_review_at:
        return {**info, "review": True}
    if alert.status in (CANCELLED, "欠航済み"):
        return {
            **info,
            "official": alert.status,
            "short": "八丈島行き欠航",
            "reason": "東海汽船の運航情報で八丈島行きの欠航を確認したため、参考スコアは表示しません。",
        }
    return info


def _display_parts(row, score, days):
    """Compare pressure last and split the wave effect across both orders."""
    def tenths(value):
        return round(round(bounded_score(value, days), 1) * 10)

    base = tenths(row["avg"])
    waves = row["wave_scores"]
    neutral = tenths(waves["both"])
    height_first = tenths(waves["height"]) - base
    height_last = neutral - tenths(waves["period"])
    height = round((height_first + height_last) / 2)
    return {
        "波高": height / 10,
        "波周期": (neutral - base - height) / 10,
        "海面気圧": (tenths(score) - neutral) / 10,
    }


def _decision(row, notice):
    if notice.get("official"):
        return {
            "score": None,
            "state": notice["official"],
            "badge": "東海汽船の公式発表",
        }
    if not row["route"]:
        return {
            "score": None,
            "official": None,
            "state": "予報なし",
            "short": "海況データ欠測",
            "badge": "運航参考スコア",
            "reason": "必要な予報がそろわないため、この便の表示を見合わせます。",
        }
    if row["outside"]:
        reasons = []
        for key in row["outside"]:
            label, unit = FEATURES[key]
            lo, hi = row["bounds"][key]
            reasons.append(
                f"{label} {row[key]:g} {unit}（学習範囲 {lo:g}〜{hi:g} {unit}）"
            )
        return {
            "score": None,
            "official": None,
            "state": "判定保留",
            "badge": "運航参考スコア",
            "short": "学習範囲外",
            "reason": "、".join(reasons)
            + " が学習範囲外のため、参考スコアを保留します。欠航を意味する表示ではありません。",
        }
    raw = 100 * (1 - row["risk"])
    # lead counts days to departure. Today's saved forecast also has lead=0.
    days = row.get("forecast_lead", row["lead"]) + 1
    gust = next((p.get("gust") for p in row["route"]
                 if isinstance(p, dict) and p.get("hr") == 9), None)
    level, factor = gust_adjustment(gust)
    before = bounded_score(raw, days)
    score = ferry_score(row["risk"], days, gust)
    parts = _display_parts(row, before, days)
    raw *= factor
    label = max(parts, key=lambda key: abs(parts[key]))
    if not parts[label]:
        short = "標準点と同じ"
        reason = "各項目の変化は表示上0.0点です。"
    else:
        value = parts[label]
        sign = "＋" if value > 0 else "−"
        short = f"{label} {sign}{abs(value):.1f}点"
        reason = f"最も大きな{'加点' if value > 0 else '減点'}は{label}です。"
    risk = "低め" if raw > 80 else "注意" if raw > 50 else "高め"
    return {
        "score": score,
        "score_label": f"{score:.1f}",
        "gust": gust,
        "gust_factor": factor,
        "gust_level": level,
        "before_gust": before,
        "display_base": bounded_score(row["avg"], days),
        "ceiling": score_cap(days),
        "floor_applied": raw < score_floor(days),
        "cap_reduction": max(0.0, raw - score_cap(days)),
        "low": raw < 60,
        "official": None,
        "symbol": "◎"
        if score >= 95
        else "〇"
        if score >= 75
        else "△"
        if score >= 35
        else "×",
        "display_parts": parts,
        "neutral_score": bounded_score(row["wave_scores"]["both"], days),
        "short": short,
        "reason": f"欠航リスクは{risk}。{reason}",
    }


def _row(trip, now, notice):
    row = {**trip, "sea": None, "low": False, "pressure_used": None}
    row["forecast_lead"] = trip.get("forecast_lead", trip["lead"])
    inputs = trip
    if trip["route"]:
        sea = analyze(trip["route"])
        if sea["south"] != trip["allmax"]:
            raise ValueError("The five original passages must be used for scoring")
        days_to_arrival = row["forecast_lead"] + 1
        model = score_trip(trip, days_to_arrival=days_to_arrival)
        pressure = "hachijo_msl_hpa"
        upper = model["bounds"][pressure][1]
        # Limit the effect of unusually high pressure to its training maximum.
        # Low-pressure and other out-of-range conditions remain on hold.
        if model["outside"] == [pressure] and trip[pressure] > upper:
            inputs = {**trip, pressure: upper}
            model = score_trip(inputs, days_to_arrival=days_to_arrival)
            row["pressure_used"] = upper
        row.update(model, sea=sea)
    row.update(_decision(row, notice))
    row.update(notice)
    if row["score"] is not None:
        row["history"] = similar_history(inputs, outward=row.get("outward", False))
    arrival = date.fromisoformat(trip["arr"])
    day = arrival.strftime("%m/%d")
    weekday = WEEK[arrival.weekday()]
    brier, climate = HORIZON[row["forecast_lead"]]
    row.update(
        day=day,
        weekday=weekday,
        arrival=f"{day}（{weekday}）",
        relative={1: "明日", 2: "明後日", 3: "3日後"}.get(
            (arrival - now.date()).days, ""
        ),
        brier=brier,
        climate=climate,
    )
    return row


def _today(now, records, notices):
    day = now.date()
    result = {
        "arr": day.isoformat(),
        "arrival": f"{day:%m/%d}（{WEEK[day.weekday()]}）",
    }
    notice = _notice(day.isoformat(), now, notices)
    if notice.get("official"):
        return {**result, **notice, "state": notice["official"]}
    record = records.get(day)
    if record:
        try:
            captured = datetime.fromisoformat(record["captured"]).astimezone(JST)
            return {
                **_row(record["trip"], captured, notice),
                "saved_at": captured.strftime("%m/%d %H:%M"),
            }
        except (TypeError, ValueError, KeyError, IndexError):
            logging.getLogger(__name__).warning("出港前の海況データが不完全です。")
    return {**result, **notice, "state": "出港前の予報記録なし"}


def make_board(weather, now, *, records=None, notices=None):
    if len(weather) != len(HORIZON):
        raise ValueError("Expected eleven ferry arrivals")
    records = records or {}
    notices = notices or {}
    days, trips = [], []
    for lead, trip in enumerate(weather):
        arrival = now.date() + timedelta(days=lead + 1)
        if (
            trip["lead"] != lead
            or date.fromisoformat(trip["arr"]) != arrival
            or date.fromisoformat(trip["dep"]) != arrival - timedelta(days=1)
        ):
            raise ValueError("Mismatched ferry dates")
        row = _row(trip, now, _notice(trip["arr"], now, notices))
        days.append(row)
        trips.append(
            {
                key: row[key]
                for key in ("lead", "dep", "arr", "route", "sea", "hachijo_msl_hpa")
            }
        )
        if "cached_at" in trip:
            trips[-1]["cached_at"] = trip["cached_at"].isoformat()
    board = {
        "near": days[:3],
        "week": days[3:],
        "period": days[3]["day"] + "〜" + days[-1]["day"],
        "today": _today(now, records, notices),
        "official_url": OFFICIAL,
        "example": past_example(),
        **GUIDE,
    }
    # Only the next three cards, never today's saved forecast or the weekly table.
    for row in board["near"]:
        if not row.get("official"):
            row["yaene"] = yaene_advisory(row["route"])
    return board, {"trips": trips, "fetched_at": now.isoformat()}


def _attach_comparisons(trip, now):
    """Run the same scoring rules per source. Cache only the five pairs of scores."""
    gfs = trip.pop("_gfs", None)
    pressure = trip.pop("_ec_pressure", None)
    ec = {**trip, "hachijo_msl_hpa": pressure} if pressure is not None else None
    pairs = {str(h): {} for h in (5, 6, 9, 13, 14)}
    for label, source in (("GFS", gfs), ("ECMWF", ec)):
        if not source:
            continue
        try:
            scores = {9: _row(source, now, {})["score"]}
            for island in island_boards([source]):
                for call in island["days"][0]["calls"]:
                    scores[call["hour"]] = call["score"]
            for point in source["route"]:
                hour = point["hr"]
                if hour in scores and point.get("gust") is not None:
                    pairs[str(hour)][label] = scores[hour]
        except (OSError, KeyError, ValueError, TypeError, ArithmeticError):
            logging.getLogger(__name__).exception("%sの比較を保留します。", label)
    trip["comparison"] = pairs


def _decorate_islands(islands, report, now):
    for island in islands:
        island["today"] = island["saved"] or {
            "arr": now.date().isoformat(),
            "calls": [{"score": None}, {"score": None}],
        }
        for day in [island["today"], *island["days"]]:
            for leg, call in zip(("am", "pm"), day["calls"], strict=True):
                key = (day["arr"], island["slug"], leg)
                default = ARRIVAL_CLOCKS[island["slug"]] if leg == "am" else None
                call["clock"] = report.times.get(key, default)
                notice = report.calls.get(key)
                if notice:
                    call["notice"] = notice
                    call["cancelled"] = notice.status in (CANCELLED, "欠航済み")


def _common_morning(report, day):
    """Only group the outbound announcement if all three calls agree."""
    item = report.notices.get(day)
    if not item or day in CANCELLATIONS or item.status in ("就航予定", "出航予定"):
        return None
    others = [report.calls.get((day, slug, "am")) for slug in ("miyake", "mikura")]
    if any(not c or c.status != item.status or c.event != item.event for c in others):
        return None
    return Notice(
        item.status, item.issued, min(item.until, *(c.until for c in others)), event=item.event
    )


def _weather_for_board(now, path):
    try:
        weather = fetch_ferry_weather(now.date(), allow_partial=True)
    except (OSError, ValueError) as exc:
        # requests.RequestException (including TLS timeouts) is an OSError.
        logging.getLogger(__name__).warning(
            "大型客船の海況予報を再取得できません (%s)。", type(exc).__name__
        )
        weather = [missing_trip(now.date(), lead) for lead in range(len(HORIZON))]
    for trip in weather:
        if "_ec_pressure" in trip or "_gfs" in trip:
            _attach_comparisons(trip, now)
    fill_missing(now, weather, path)
    if not any(t["route"] for t in weather):
        raise ValueError("有効な船の海況予報がありません。")
    return weather


def render_ferry(
    now, page_url, *, cache=None, odpt_key="", breadcrumbs=None, operations=None, access_stats=None
):
    """Keep an outage of the marine service isolated from the flight publication."""
    now = now.astimezone(JST)
    records = load_departures(now, cache)
    report = _with_operations(load_report(odpt_key, now), operations or {}, now)
    context = {
        "page_url": page_url,
        "access_stats": access_stats or {},
        "breadcrumbs": breadcrumbs,
        "odpt_checked": report.issued and report.issued.strftime("%m/%d %H:%M"),
        "odpt_until": report.issued and int(report.issued.timestamp()) + DISPLAY_LIMIT,
        "odpt_partial": report.partial,
        "port_notices": report.calls,
        "schedule_checked": max((op.issued for op in (operations or {}).values()), default=None),
        "updated_at": now.strftime("%Y/%m/%d %H:%M"),
        "horizon": HORIZON,
        "official_url": OFFICIAL,
        "score_caps": [score_cap(day) for day in (1, 2, 3, 4, 5, 7)],
        "score_floors": [score_floor(day) for day in (1, 4, 7)],
        "guide": GUIDE,
    }
    try:
        weather_path = cache.with_suffix(".weather.json") if cache is not None else None
        weather = _weather_for_board(now, weather_path)
        board, payload = make_board(
            weather, now, records=records, notices=report.notices
        )
        reused = [t for t in weather if "cached_at" in t]
        if reused:
            only_cached = not any(t["route"] and "cached_at" not in t for t in weather)
            stamps = sorted({t["cached_at"] for t in reused})
            if only_cached:
                payload["fetched_at"] = stamps[0].isoformat()
            context.update(
                only_cached=only_cached,
                cached_since=stamps[0].strftime("%m/%d %H:%M"),
                cached_until=stamps[-1].strftime("%m/%d %H:%M") if len(stamps) > 1 else None,
                cached_days="・".join(t["arr"][5:].replace("-", "/") for t in reused),
            )
            logging.getLogger(__name__).warning(
                "船の直近予報を利用します。%d日分、最古の取得時刻 %s", len(reused), stamps[0]
            )
        try:
            islands = island_boards(weather, records.get(now.date()))
            _decorate_islands(islands, report, now)
        except (KeyError, OSError, ValueError, TypeError, ArithmeticError):
            logging.getLogger(__name__).exception("途中島の試算を保留します。")
            islands = []
        if islands:
            # Preserve uncancelled model scores separately from the parallel estimates.
            scores = {
                str(c["hour"]): c["score"]
                for island in islands for c in island["days"][0]["calls"]
            }
            weather[0]["port_scores"] = payload["trips"][0]["port_scores"] = scores
        html = render_template(
            "ferry/index.html",
            ferry=board,
            payload=payload,
            islands=islands,
            common_morning=_common_morning(report, board["near"][0]["arr"]),
            **context,
        )
        if "cached_at" not in weather[0]:
            save_departure(now, records, weather[0], cache)
        save_weather(now, weather, weather_path)
        return html
    except Exception:
        logging.getLogger(__name__).exception(
            "大型客船の予報は取得不可。飛行機の公開を続行します。"
        )
        notices = []
        for offset in range(1, len(HORIZON) + 1):
            arrival = now.date() + timedelta(days=offset)
            item = _notice(arrival.isoformat(), now, report.notices)
            if not item:
                continue
            status = item["notice"].status if "notice" in item else item["official"]
            line = f"{arrival:%m/%d} 八丈島着は{status}"
            if item.get("odpt_until"):
                notices.append({"text": line, "odpt_until": item["odpt_until"]})
            else:
                notices.append(f"{line}（{item['short']}、{item['confirmed']} 確認）。")
        return render_template(
            "ferry/index.html",
            ferry=None,
            today=_today(now, records, report.notices),
            notices=notices,
            **context,
        )
