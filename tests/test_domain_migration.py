import json
import os
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from flight_forecast.domains import FERRY, FLIGHT, LEGACY, sites
from flight_forecast.validate_static_site import PageParser
from flight_forecast.verify_domains import check
from flight_forecast.verify_ferry import read_public


def test_public_hosts_and_default_phase():
    assert sites("") == sites("preview") == (LEGACY, LEGACY + "38/")
    assert sites("ferry") == (LEGACY, "https://38score.8jo.app/")
    assert sites("both") == ("https://flights.8jo.app/", "https://38score.8jo.app/")
    with pytest.raises(ValueError):
        sites("invalid")


def test_public_check_rejects_lost_query_or_wrong_path():
    with patch("flight_forecast.verify_ferry.urlopen") as fetch:
        response = fetch.return_value.__enter__.return_value
        response.status = 200
        response.url = FLIGHT
        with pytest.raises(ValueError, match="redirect"):
            read_public(LEGACY + "38/", expected_url=FLIGHT + "38/")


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
    home = (flight / "index.html").read_text()
    for landing in (home, board):
        assert landing.count('href="https://8jo.app/">八丈島の永久無料webアプリ｜') == 1
        for sky in ("star", "sunset"):
            assert landing.count(f'href="https://{sky}.8jo.app/"') == 1
    error = (flight / "404.html").read_text()
    assert 'content="noindex"' in error
    for target in ("static/styles.css?", "static/favicon-32.png?"):
        assert f'href="{site}{target}' in error
    assert f'href="{site}"' in error
    assert f'href="{site}history/"' in error
    parser = PageParser()
    parser.feed(board)
    assert len(parser.json_ld) == 1
    if phase != "preview":
        site_data = json.loads(parser.json_ld[0])
        assert site_data["@type"] == "WebSite" and site_data["url"] == FERRY
    for field, value in (
        ("title", parser.titles[0]),
        ("description", parser.descriptions[0]),
        ("url", canonical),
    ):
        assert board.count(f'property="og:{field}"') == 1
        assert f'property="og:{field}" content="{value}"' in board
    assert f'href="{site}"' in board
    assert f'rel="canonical" href="{canonical}"' in board
    assert (ship / "static/ferry/style.css").is_file()
    assert (ship / "static/ferry/app.js").is_file()
    identity = json.loads((flight / "build-manifest.json").read_text())["artifact_id"]
    assert identity == json.loads((ship / "build-manifest.json").read_text())["artifact_id"]
    assert f'name="forecast-artifact-id" content="{identity}"' in board
    trends = (ship / "trends/index.html").read_text()
    original = (flight / "38/trends/index.html").read_text()
    assert f'name="forecast-artifact-id" content="{identity}"' in trends
    for page in board, trends:
        assert page.count("data-cf-beacon=") == (0 if phase == "preview" else 1)
    assert f'property="og:url" content="{canonical}"' in board
    assert f'rel="canonical" href="{canonical}trends/"' in trends
    assert 'href="trends/"' in board and 'href="../"' in trends
    assert 'href="/static/ferry/trends.css?' in trends and (ship / "static/ferry/trends.css").is_file()
    assert 'href="/static/styles.css?' in trends and (ship / "static/styles.css").is_file()

    def serve(request, timeout):
        assert request.get_header("User-agent") == "8jo-flight-forecast-verifier/1"
        path, query = request.full_url.split("?", 1)
        if path.startswith(LEGACY):
            path = site + path.removeprefix(LEGACY)
        if path.startswith(FERRY):
            file = ship / path.removeprefix(FERRY)
        else:
            file = flight / path.removeprefix(site)
        if file.is_dir():
            file = file / "index.html"
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.url = path + "?" + query
        response.read.return_value = file.read_bytes()
        return response

    with patch("flight_forecast.verify_ferry.urlopen", side_effect=serve):
        assert check(phase) == identity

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
    assert f'content="0;url={FERRY}trends/"' in original
    assert "data-cf-beacon" not in original
    for path in ("38", "ferry"):
        redirect = (flight / path / "index.html").read_text()
        assert "data-cf-beacon" not in redirect
        assert f'rel="canonical" href="{FERRY}"' in redirect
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
