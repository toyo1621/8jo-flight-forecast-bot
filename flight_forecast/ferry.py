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
from flight_forecast.ferry_departures import load_departures, save_departure
from flight_forecast.ferry_history import similar_history
from flight_forecast.ferry_model import MAX_SCORE, score_trip
from flight_forecast.ferry_odpt import CANCELLED, DISPLAY_LIMIT, REVIEW, load_report
from flight_forecast.ferry_weather import fetch_ferry_weather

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


def _score_label(score):
    return "<0.1" if score < 0.05 else f"{min(score, MAX_SCORE):.1f}"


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
        "confirmed": alert.issued.strftime("%m/%d %H:%M"),
        "odpt_until": alert.until,
    }
    if alert.status == REVIEW:
        return {**info, "review": True}
    if alert.status == CANCELLED:
        return {
            **info,
            "official": CANCELLED,
            "short": "八丈島行き欠航",
            "reason": "東海汽船の運航情報で八丈島行きの欠航を確認したため、参考スコアは表示しません。",
        }
    return {}


def _display_deductions(score, deductions):
    """Distribute tenths by largest remainder to match the displayed score."""
    target = round((MAX_SCORE - round(score, 1)) * 10)
    tenths = {name: int(value * 10) for name, value in deductions.items()}
    order = sorted(deductions, key=lambda k: deductions[k] * 10 - tenths[k], reverse=True)
    remainder = target - sum(tenths.values())
    for key in order[:remainder]:
        tenths[key] += 1
    return {name: value / 10 for name, value in tenths.items()}


def _decision(row, notice):
    if notice.get("official"):
        return {
            "score": None,
            "state": CANCELLED,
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
    score = min(raw, MAX_SCORE)
    deductions = _display_deductions(score, row["deductions"])
    label = max(deductions, key=deductions.get)
    if not deductions[label]:
        short = "表示上の減点なし"
        reason = f"表示上限の{MAX_SCORE:.1f}点です。"
    elif label == "基準点との差":
        short = f"基準点との差 −{deductions[label]:.1f}点"
        reason = "上限と基準点の差が減点の中で最も大きくなっています。"
    else:
        short = f"{label} −{deductions[label]:.1f}点"
        reason = f"最も大きな減点は{label}です。"
    risk = "低め" if score > 80 else "注意" if score > 50 else "高め"
    return {
        "score": score,
        "score_label": _score_label(score),
        "cap_reduction": raw - score,
        "low": score < 60,
        "official": None,
        "symbol": "◎"
        if score >= 95
        else "〇"
        if score >= 75
        else "△"
        if score >= 35
        else "×",
        "display_deductions": deductions,
        "short": short,
        "reason": f"欠航リスクは{risk}。{reason}",
    }


def _row(trip, now, notice):
    row = {**trip, "sea": None, "low": False, "pressure_used": None}
    inputs = trip
    if trip["route"]:
        sea = analyze(trip["route"])
        if sea["south"] != trip["allmax"]:
            raise ValueError("The five original passages must be used for scoring")
        days_to_arrival = trip["lead"] + 1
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
    brier, climate = HORIZON[trip["lead"]]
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
        return {**result, **notice, "state": CANCELLED}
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


def render_ferry(now, page_url, *, cache=None, odpt_key=""):
    """Keep an outage of the marine service isolated from the flight publication."""
    now = now.astimezone(JST)
    records = load_departures(now, cache)
    report = load_report(odpt_key, now)
    context = {
        "page_url": page_url,
        "odpt_checked": report.issued and report.issued.strftime("%m/%d %H:%M"),
        "odpt_until": report.issued and int(report.issued.timestamp()) + DISPLAY_LIMIT,
        "odpt_partial": report.partial,
        "updated_at": now.strftime("%Y/%m/%d %H:%M"),
        "horizon": HORIZON,
        "official_url": OFFICIAL,
        "max_score": MAX_SCORE,
        "guide": GUIDE,
    }
    try:
        weather = fetch_ferry_weather(now.date(), allow_partial=True)
        board, payload = make_board(
            weather, now, records=records, notices=report.notices
        )
        html = render_template(
            "ferry/index.html", ferry=board, payload=payload, **context
        )
        save_departure(now, records, weather[0], cache)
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
            status = item.get("official", REVIEW)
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
