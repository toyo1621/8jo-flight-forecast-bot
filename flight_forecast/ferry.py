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
)
from flight_forecast.ferry_model import score_trip
from flight_forecast.ferry_weather import fetch_ferry_weather

OFFICIAL = "https://www.tokaikisen.co.jp/schedule/#Hachijojima"
WEEK = "月火水木金土日"
# 250 matched arrivals (2026-04-14 to 2026-12-19). Index zero is the
# departure day, i.e. one day before arrival. Model and historical baseline.
HORIZON = (
    (0.048579109, 0.188580401),
    (0.054910461, 0.188677380),
    (0.076073553, 0.188587275),
    (0.107826521, 0.188612574),
    (0.111368336, 0.188495372),
    (0.118817218, 0.188343173),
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
    # Avoid implying certainty for extreme, nonzero predictions.
    return "<0.1" if score < 0.05 else ">99.9" if score >= 99.95 else f"{score:.1f}"


def _decision(row, now):
    notice = CANCELLATIONS.get(row["arr"])
    if notice and notice[1] <= now:
        reason, confirmed = notice
        return {
            "score": None,
            "official": "欠航発表済み",
            "state": "欠航発表済み",
            "badge": "東海汽船の公式発表",
            "short": reason,
            "confirmed": confirmed.strftime("%m/%d %H:%M"),
            "reason": f"東海汽船が{reason}のため八丈島行きの欠航を発表しました。公式発表を優先し、参考スコアは表示しません。",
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
    score = 100 * (1 - row["risk"])
    parts = row["parts"]
    label = max(parts, key=lambda k: abs(parts[k]))
    direction = "押し上げ" if parts[label] > 0 else "押し下げ"
    risk = "低め" if score > 80 else "注意" if score > 50 else "高め"
    return {
        "score": score,
        "score_label": _score_label(score),
        "low": score < 60,
        "official": None,
        "symbol": "◎"
        if score >= 95
        else "〇"
        if score >= 75
        else "△"
        if score >= 35
        else "×",
        "short": label + f" {parts[label]:+.1f} 点",
        "reason": f"欠航リスクは{risk}。学習時の平均条件と比べ、{label}がスコアを最も大きく{direction}ています。",
    }


def make_board(weather, now):
    if len(weather) != len(HORIZON):
        raise ValueError("Expected eleven ferry arrivals")
    days, trips = [], []
    for lead, trip in enumerate(weather):
        arrival = now.date() + timedelta(days=lead + 1)
        if (
            trip["lead"] != lead
            or date.fromisoformat(trip["arr"]) != arrival
            or date.fromisoformat(trip["dep"]) != arrival - timedelta(days=1)
        ):
            raise ValueError("Mismatched ferry dates")
        row = {**trip, "sea": None, "low": False}
        if trip["route"]:
            sea = analyze(trip["route"])
            if sea["south"] != trip["allmax"]:
                raise ValueError("The five original passages must be used for scoring")
            row.update(score_trip(trip), sea=sea)
        day = arrival.strftime("%m/%d")
        weekday = WEEK[arrival.weekday()]
        brier, climate = HORIZON[lead]
        row.update(_decision(row, now))
        row.update(
            day=day,
            weekday=weekday,
            arrival=f"{day}（{weekday}）",
            relative={0: "明日", 1: "明後日", 2: "3日後"}.get(lead, ""),
            brier=brier,
            climate=climate,
        )
        days.append(row)
        # Do not expose a suppressed forecast via the graph's JSON.
        trips.append(
            {
                key: row[key]
                for key in ("lead", "dep", "arr", "route", "sea", "hachijo_msl_hpa")
            }
        )
    current = CANCELLATIONS.get(now.date().isoformat())
    today_notice = ""
    if current and current[1] <= now and now.hour < 9:
        today_notice = f"{now:%m/%d} 八丈島着は欠航発表済み（{current[0]}、{current[1]:%m/%d %H:%M} 確認）。"
    board = {
        "near": days[:3],
        "week": days[3:],
        "official_url": OFFICIAL,
        "period": days[3]["day"] + "〜" + days[-1]["day"],
        "today_notice": today_notice,
        "example": past_example(),
        "alert_labels": LABELS,
        "caution": CAUTION,
        "warning": WARNING,
        "rise": RISE,
    }
    return board, {"trips": trips, "fetched_at": now.isoformat()}


def render_ferry(now, page_url):
    """Keep an outage of the marine service isolated from the flight publication."""
    now = now.astimezone(JST)
    context = {
        "page_url": page_url,
        "updated_at": now.strftime("%Y/%m/%d %H:%M"),
        "horizon": HORIZON,
        "official_url": OFFICIAL,
    }
    try:
        board, payload = make_board(
            fetch_ferry_weather(now.date(), allow_partial=True), now
        )
        return render_template(
            "ferry/index.html", ferry=board, payload=payload, **context
        )
    except Exception:
        logging.getLogger(__name__).exception(
            "大型客船の予報は取得不可。飛行機の公開を続行します。"
        )
        # Confirmed cancellations are independent of the weather services.
        notices = []
        for key, (reason, confirmed) in CANCELLATIONS.items():
            arrival = date.fromisoformat(key)
            days = (arrival - now.date()).days
            if confirmed <= now and (1 <= days <= 11 or (days == 0 and now.hour < 9)):
                notices.append(
                    f"{arrival:%m/%d} 八丈島着は欠航発表済み（{reason}、{confirmed:%m/%d %H:%M} 確認）。"
                )
        return render_template(
            "ferry/index.html", ferry=None, notices=notices, **context
        )
