"""Validate the published URLs, independently of the forecast data fetch."""

import json

import pytest

from flight_forecast import validate_static_site as validator
from flight_forecast.build_static import write_search_assets
from flight_forecast.domains import FERRY, FLIGHT, LEGACY, sites


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(validator, "SITE_URL", FLIGHT)
    manifest = {
        "artifact_id": "test",
        "snapshot_ids": ["sample"],
        "generated_at": "2026-12-31T09:00:00+09:00",
        "code_version": "test",
        "config_version": "test",
        "forecast_quality": {
            "pending_flight_count": 1,
            "weather_missing_flight_count": 0,
            "available_flight_count": 1,
        },
    }
    (tmp_path / "build-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return tmp_path


def write_page(site, extras=""):
    guide = site / "guide"
    guide.mkdir()
    (guide / "index.html").write_text(
        f"""<!doctype html><html lang="ja"><head>
        <link rel="canonical" href="{validator.SITE_URL}guide/">
        <meta name="robots" content="index,follow">{extras}
        <meta name="description" content="運航目安の見方"><title>見方</title>
        <script type="application/ld+json">{{"@type":"BreadcrumbList"}}</script>
        </head><body><h1>見方</h1><a href="?tab=flight#score">スコア</a></body></html>""",
        encoding="utf-8",
    )


@pytest.mark.parametrize("phase", ["", "preview", "ferry", "both"])
def test_canonical_directory_urls_in_each_migration_phase(site, monkeypatch, phase):
    root, _ = sites(phase)
    monkeypatch.setattr(validator, "SITE_URL", root)
    write_search_assets(site, [root + "guide/"], root=root)
    write_page(site, '<meta name="googlebot" content="noimageindex">')
    assert validator.validate_site(site) == []


def test_sitemap_rejects_duplicate_before_rechecking_page(site):
    write_page(site)
    url = FLIGHT + "guide/"
    write_search_assets(site, [url, url], root=FLIGHT)
    assert validator.validate_site(site) == [f"sitemap URLが重複しています: {url}"]


def test_sitemap_cannot_omit_published_home(site):
    (site / "index.html").write_text("<h1>運航目安</h1>", encoding="utf-8")
    write_page(site)
    write_search_assets(site, [FLIGHT + "guide/"], root=FLIGHT)
    assert validator.validate_site(site) == [
        f"sitemapにトップページがありません: {FLIGHT}"
    ]


@pytest.mark.parametrize("location", ["", "<loc/>", "<loc>one</loc><loc>two</loc>"])
def test_sitemap_requires_one_location_per_entry(site, location):
    (site / "sitemap.xml").write_text(
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url>{location}</url></urlset>",
        encoding="utf-8",
    )
    assert validator.validate_site(site) == [
        "sitemapの各URLには空でないlocが1件必要です。"
    ]


@pytest.mark.parametrize(
    "url",
    [
        LEGACY + "guide/",
        FERRY + "guide/",
        "http://flights.8jo.app/guide/",
        "https://flights.8jo.app.example.com/guide/",
        "/guide/",
        FLIGHT + "guide/?x=1",
        FLIGHT + "guide/#heading",
        FLIGHT + "guide/?",
        FLIGHT + "guide/#",
        FLIGHT + "guide/index.html",
        FLIGHT + "guide",
        FLIGHT + "guide//",
        FLIGHT + "../guide/",
        FLIGHT + "guide/%2e%2e/",
    ],
)
def test_sitemap_rejects_other_origins_and_noncanonical_paths(site, url):
    write_search_assets(site, [url], root=FLIGHT)
    assert validator.validate_site(site) == [
        f"sitemapに正規URL以外が含まれています: {url}"
    ]


@pytest.mark.parametrize(
    "directives",
    [
        '<meta name="robots" content="NOINDEX, follow">',
        '<meta name="Robots" content="none">',
        '<meta name="Googlebot" content="nofollow noindex">',
    ],
)
def test_noindex_on_sitemap_page_overrides_other_directives(site, directives):
    write_page(site, directives)
    url = FLIGHT + "guide/"
    write_search_assets(site, [url], root=FLIGHT)
    assert validator.validate_site(site) == [
        f"sitemapのURLがnoindexまたはnoneに設定されています: {url}"
    ]
