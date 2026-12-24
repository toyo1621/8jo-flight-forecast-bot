"""Deployment phases. Only switch public links after HTTPS verification."""

import os

LEGACY = "https://toyo1621.github.io/8jo-flight-forecast-bot/"
FLIGHT = "https://flightscore.8jo.app/"
FERRY = "https://38score.8jo.app/"


def sites(phase):
    if phase not in ("", "preview", "ferry", "both"):
        raise ValueError("Unknown SCORE_DOMAINS phase")
    return (
        FLIGHT if phase == "both" else LEGACY,
        FERRY if phase in ("ferry", "both") else LEGACY + "38/",
    )


SITE_URL, FERRY_URL = sites(os.getenv("SCORE_DOMAINS", ""))
