"""Read-only checks for bookmarks, SEO and release identity during domain migration."""

import argparse
import json
from datetime import date
from functools import cache

from flight_forecast.domains import FERRY, LEGACY, sites
from flight_forecast.verify_ferry import read_public, verify


def check(phase):
    site, ship = sites(phase)

    @cache
    def bookmark(path):
        # GitHub Pages must redirect the project URL, stripping only the repo
        # prefix and preserving both the path and the cache-busting query.
        return read_public(LEGACY + path, expected_url=site + path)

    feed = json.loads(bookmark("api/v1/forecast.json"))
    identity = feed["artifact_id"]
    if not identity or feed["source"]["url"] != site or feed["route"] != "HND-HAC":
        raise ValueError("Unexpected forecast feed")
    if f'name="forecast-artifact-id" content="{identity}"' not in bookmark(""):
        raise ValueError("Flight HTML and JSON releases differ")
    day = date.fromisoformat(feed["reference_date"])
    for path in ("", f"forecast/{day}/", "flights/ana1891/", "wind/"):
        if f'rel="canonical" href="{site}{path}"' not in bookmark(path):
            raise ValueError(f"Flight canonical mismatch: {path}")
    if site not in bookmark("static/flight-score.js"):
        raise ValueError("Embed uses the wrong site")
    sitemap = bookmark("sitemap.xml")
    if f"<loc>{site}</loc>" not in sitemap or (LEGACY + "38/" in sitemap) != (
        ship != FERRY
    ):
        raise ValueError("Flight sitemap mismatch")
    if phase:
        verify(identity, preview=phase == "preview")
    if ship == FERRY:
        for path, dest in (
            ("38/", FERRY),
            ("ferry/", FERRY),
            ("38/trends/", FERRY + "trends/"),
        ):
            body = bookmark(path)
            for tag in (
                f'location.replace("{dest}" + location.search + location.hash)',
                f'content="0;url={dest}"',
                f'rel="canonical" href="{dest}"',
            ):
                if tag not in body:
                    raise ValueError(f"Broken ferry redirect: {path}")
        if f"<loc>{FERRY}trends/</loc>" not in read_public(FERRY + "sitemap.xml"):
            raise ValueError("Missing ferry trends sitemap entry")
    else:
        if 'id="ferry-app"' not in bookmark("38/") or 'id="period"' not in bookmark(
            "38/trends/"
        ):
            raise ValueError("Legacy ferry pages unavailable")
    return identity


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("legacy", "preview", "ferry", "both"))
    phase = parser.parse_args().phase
    print(phase, check("" if phase == "legacy" else phase))
