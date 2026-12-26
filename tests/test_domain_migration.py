import json
import os
import subprocess
import sys

import pytest

from flight_forecast.domains import FERRY, FLIGHT, LEGACY, sites


@pytest.mark.parametrize("phase", ["preview", "ferry", "both"])
def test_split_publication(phase, tmp_path):
    # Run in a fresh interpreter as in Actions, with all external providers stubbed.
    root = tmp_path / "build"
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q",
         "tests/test_build_static.py::test_build_site_publishes_only_previous_two_months_of_history",
         "--basetemp", str(root)],
        env={**os.environ, "SCORE_DOMAINS": phase}, check=True,
    )
    flight = next(p.parent for p in root.glob("test*0/build-manifest.json"))
    ship = root / "dist-ferry"
    site, canonical = sites(phase)
    board = (ship / "index.html").read_text()
    assert f'href="{site}"' in board
    assert f'rel="canonical" href="{canonical}"' in board
    assert (ship / "static/ferry/style.css").is_file()
    assert (ship / "static/ferry/app.js").is_file()
    identity = json.loads((flight / "build-manifest.json").read_text())["artifact_id"]
    assert identity == json.loads((ship / "build-manifest.json").read_text())["artifact_id"]
    assert f'name="forecast-artifact-id" content="{identity}"' in board
    trends = (ship / "trends/index.html").read_text()
    original = (flight / "38/trends/index.html").read_text()
    assert f'rel="canonical" href="{canonical}trends/"' in trends
    assert 'href="trends/"' in board and 'href="../"' in trends
    assert 'href="/static/ferry/trends.css?' in trends and (ship / "static/ferry/trends.css").is_file()
    assert 'href="/static/styles.css?' in trends and (ship / "static/styles.css").is_file()
    if phase == "preview":
        assert "noindex" in trends and "noindex" not in original
        assert 'id="pressure"' in original and 'id="period"' in original
        assert LEGACY + "38/trends/" in (flight / "sitemap.xml").read_text()
        assert "noindex" in board and not (ship / "sitemap.xml").exists()
        assert 'id="ferry-app"' in (flight / "38/index.html").read_text()
        assert LEGACY + "38/" in (flight / "sitemap.xml").read_text()
        return
    assert "noindex" not in trends and FERRY + "trends/" in (ship / "sitemap.xml").read_text()
    assert f'location.replace("{FERRY}trends/" + location.search + location.hash)' in original
    for path in ("38", "ferry"):
        redirect = (flight / path / "index.html").read_text()
        assert f'location.replace("{FERRY}" + location.search + location.hash)' in redirect
        assert f'content="0;url={FERRY}"' in redirect
    assert FERRY in (flight / "index.html").read_text()
    assert FERRY not in (flight / "sitemap.xml").read_text()
    assert FERRY in (ship / "sitemap.xml").read_text()
    assert "noindex" not in board
    assert site + "forecast/" in (flight / "sitemap.xml").read_text()
    if phase == "both":
        assert FLIGHT in (flight / "static/flight-score.js").read_text()
        assert FLIGHT in (flight / "api/v1/index.html").read_text()
        assert LEGACY not in (flight / "index.html").read_text()
