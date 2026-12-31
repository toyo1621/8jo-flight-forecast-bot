"""Export the already computed ferry board, without another forecast request."""

import json
import re
import shutil
from urllib.parse import urlsplit

from flight_forecast.domains import FERRY, FERRY_URL, SITE_URL


def _preview(html):
    html = html.replace('content="index,follow"', 'content="noindex,follow"')
    return re.sub(r'<script\b[^>]*\bdata-cf-beacon=[^>]*></script>', "", html)


def export_ferry(source, target, html, trends_html, manifest):
    from flight_forecast.build_static import write_search_assets

    target.mkdir(exist_ok=False)
    preview = FERRY_URL != FERRY
    html = html.replace("../static/", "/static/").replace(
        'href="../"', f'href="{SITE_URL}"'
    )
    identity = f'<meta name="forecast-artifact-id" content="{manifest["artifact_id"]}">'
    html = html.replace("</head>", f"{identity}</head>")
    # The trends page is one level deeper than the board. Its ../ link
    # stays relative so it goes back to the ferry site, not to the flights.
    trends_html = trends_html.replace("../../static/", "/static/")
    trends_html = trends_html.replace("</head>", f"{identity}</head>")
    if preview:
        trends_html = _preview(trends_html)
        html = _preview(html)
    if f'<link rel="canonical" href="{FERRY_URL}">' not in html or "../static/" in html:
        raise ValueError("Invalid ferry canonical or asset path")
    if f'<link rel="canonical" href="{FERRY_URL}trends/">' not in trends_html or "../static/" in trends_html:
        raise ValueError("Invalid ferry trends canonical or asset path")
    for path in set(re.findall(r'(?:href|src)="(/static/[^"]+)"', html + trends_html)):
        relative = urlsplit(path).path.lstrip("/")
        if ".." in relative.split("/"):
            raise ValueError("Invalid ferry asset path")
        dest = target / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, dest)
    (target / "index.html").write_text(html)
    (target / "trends").mkdir()
    (target / "trends/index.html").write_text(trends_html, encoding="utf-8")
    (target / "build-manifest.json").write_text(
        json.dumps(
            {
                key: manifest[key]
                for key in ("artifact_id", "generated_at", "code_version")
            }
        )
        + "\n"
    )
    (target / "_headers").write_text("/*\n  Cache-Control: no-cache, must-revalidate\n")
    if preview:
        (target / "robots.txt").write_text("User-agent: *\nAllow: /\n")
    else:
        write_search_assets(target, [FERRY, f"{FERRY}trends/"], root=FERRY)
