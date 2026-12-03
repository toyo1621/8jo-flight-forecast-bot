from datetime import date

import requests

from flight_forecast.clients.http import request_with_retries
from flight_forecast.typhoon_impact import normalize_typhoon_impact


def _track_status(payload):
    tracks = payload.get("typhoonTracks")
    if isinstance(tracks, list) and any(isinstance(track, dict) and track for track in tracks):
        return "confirmed"
    diagnostics = payload.get("diagnostics")
    # An empty track list alone also occurs when the provider cannot verify a track.
    if tracks == [] and isinstance(diagnostics, list) and any(
        isinstance(item, dict)
        and item.get("source") == "jma-bosai-typhoon"
        and item.get("status") == "not_configured"
        and item.get("message") == "JMA台風JSONに現在対象の台風はありません。"
        for item in diagnostics
    ):
        return "no_active_typhoon"
    return "unconfirmed"


def parse_typhoon_impact_response(payload, source, valid_levels):
    if not isinstance(payload, dict) or payload.get("source") != source:
        raise ValueError("台風影響度APIのデータソースが正しくありません。")

    days = payload.get("days")
    if not isinstance(days, list) or not days:
        raise ValueError("台風影響度APIの日別データがありません。")

    source_details = payload.get("sourceDetails") or {}
    score_config = payload.get("scoreConfig") or {}
    if not isinstance(source_details, dict) or not isinstance(score_config, dict):
        raise ValueError("台風影響度APIのメタデータが正しくありません。")  # noqa: TRY004
    factor_weights = (score_config.get("targetWeights") or {}).get("flight", {})
    factor_max_values = score_config.get("factorMaxValues", {})
    track_status = _track_status(payload)
    impacts = {}
    for day in days:
        if not isinstance(day, dict):
            continue
        targets = day.get("targets")
        target = targets.get("flight", {}) if isinstance(targets, dict) else {}
        if not isinstance(target, dict):
            target = {}
        level = target.get("riskLevel")
        date_string = day.get("date")
        try:
            date.fromisoformat(date_string)
        except (TypeError, ValueError):
            continue
        if date_string in impacts:
            raise ValueError(f"台風影響度APIに日付の重複があります: {date_string}")
        if isinstance(date_string, str) and level in valid_levels:
            impacts[date_string] = normalize_typhoon_impact(
                {
                    "risk_level": level,
                    "track_status": track_status,
                    "score": target.get("score"),
                    "factors": target.get("factors", {}),
                    "inputs": target.get("inputs", {}),
                    "reasons": target.get("reasons", []),
                    "source_mode": source_details.get("mode"),
                    "source_provider": source_details.get("weatherProvider"),
                    "typhoon_provider": source_details.get("typhoonProvider"),
                    "score_config_version": score_config.get("version"),
                    "factor_weights": factor_weights,
                    "factor_max_values": factor_max_values,
                }
            )
    if not impacts:
        raise ValueError("台風影響度APIに利用可能な飛行機向け影響度がありません。")
    return impacts


def fetch_typhoon_impacts(endpoint, source, valid_levels, request_get=None, timeout=15):
    response = request_with_retries(
        request_get or requests.get,
        endpoint,
        params={"source": source},
        timeout=timeout,
    )
    return parse_typhoon_impact_response(response.json(), source, valid_levels)
