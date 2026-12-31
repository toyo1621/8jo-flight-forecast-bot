"""Build the 8jo.app directory independently of forecast availability."""

import json
from pathlib import Path
from shutil import copyfile

WEB = Path(__file__).resolve().parent / "web"
URL = "https://8jo.app/"
ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">
  <rect width="48" height="48" rx="9" fill="#08131f"/>
  <path stroke="#82d2ff" stroke-linecap="round" stroke-width="2.4" fill="none"
    d="M5 32h38M11 37h26M17 42h14M7 32l13-12 18 12"/>
  <path fill="#fff" d="M31 3Q32 12 41 13Q32 14 31 23Q30 14 21 13Q30 12 31 3Z"/>
</svg>
"""


def build_home(dest: Path, sha: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    copyfile(WEB / "home.html", dest / "index.html")
    copyfile(WEB / "sunset.webp", dest / "sunset.webp")
    (dest / "favicon.svg").write_text(ICON, encoding="utf-8")
    (dest / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {URL}sitemap.xml\n", encoding="utf-8"
    )
    # Each of the four linked sites owns its own sitemap.
    (dest / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{URL}</loc></url>\n</urlset>\n",
        encoding="utf-8",
    )
    (dest / "version.json").write_text(
        json.dumps({"code_version": sha}) + "\n", encoding="utf-8"
    )
