import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

from flight_forecast.app_config import MAX_PROBABILITY, flights_on
from flight_forecast.build_static import SITE_URL
from flight_forecast.score_feed import DISCLAIMER, STATUS_LABELS


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonicals = []
        self.descriptions = []
        self.robots = set()
        self.titles = []
        self.h1_count = 0
        self.links = []
        self.json_ld = []
        self.forecast_artifact_ids = []
        self.forecast_code_versions = []
        self.forecast_config_versions = []
        self.forecast_snapshot_counts = []
        self._json_ld_parts = None
        self._title_parts = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "canonical":
            self.canonicals.append(values.get("href"))
        if tag == "meta" and values.get("name") == "description":
            self.descriptions.append(values.get("content"))
        if tag == "meta" and (values.get("name") or "").strip().lower() in ("robots", "googlebot"):
            directives = (values.get("content") or "").lower().replace(",", " ").split()
            self.robots.update(directives)
        if tag == "meta" and values.get("name") == "forecast-artifact-id":
            self.forecast_artifact_ids.append(values.get("content"))
        if tag == "meta" and values.get("name") == "forecast-code-version":
            self.forecast_code_versions.append(values.get("content"))
        if tag == "meta" and values.get("name") == "forecast-config-version":
            self.forecast_config_versions.append(values.get("content"))
        if tag == "meta" and values.get("name") == "forecast-snapshot-count":
            self.forecast_snapshot_counts.append(values.get("content"))
        if tag == "h1":
            self.h1_count += 1
        if tag == "title":
            self._title_parts = []
        if tag == "a" and values.get("href"):
            self.links.append(values["href"])
        if tag == "script" and values.get("type") == "application/ld+json":
            self._json_ld_parts = []

    def handle_endtag(self, tag):
        if tag == "script" and self._json_ld_parts is not None:
            self.json_ld.append("".join(self._json_ld_parts).strip())
            self._json_ld_parts = None
        if tag == "title" and self._title_parts is not None:
            self.titles.append("".join(self._title_parts).strip())
            self._title_parts = None

    def handle_data(self, data):
        if self._json_ld_parts is not None:
            self._json_ld_parts.append(data)
        if self._title_parts is not None:
            self._title_parts.append(data)


def _schema_types(value):
    if not isinstance(value, dict):
        return set()
    graph = value.get("@graph")
    nodes = graph if isinstance(graph, list) else [value]
    return {
        node.get("@type")
        for node in nodes
        if isinstance(node, dict) and isinstance(node.get("@type"), str)
    }


def _output_path(output_dir, url):
    parsed = urlparse(url)
    base_path = urlparse(SITE_URL).path
    if not parsed.path.startswith(base_path):
        return None
    relative = parsed.path[len(base_path) :]
    return output_dir / relative / "index.html" if not Path(relative).suffix else output_dir / relative


def _sitemap_urls(sitemap, errors):
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    seen = set()
    for entry in sitemap.findall("s:url", namespace):
        locations = entry.findall("s:loc", namespace)
        if len(locations) != 1 or not locations[0].text:
            errors.append("sitemapの各URLには空でないlocが1件必要です。")
            continue
        url = locations[0].text
        if url in seen:
            errors.append(f"sitemap URLが重複しています: {url}")
            continue
        seen.add(url)
        # Each phase publishes a root and directory URLs under its own HTTPS
        # prefix. Reject aliases and traversal before resolving local files.
        if not url.startswith(SITE_URL) or not re.fullmatch(r"(?:[\w-]+/)*", url[len(SITE_URL):]):
            errors.append(f"sitemapに正規URL以外が含まれています: {url}")
            continue
        yield url


def validate_score_feed(output_dir, manifest):
    directory = output_dir / "api" / "v1"
    errors = []
    assets = [output_dir / "static" / f"flight-score{name}.js" for name in ("", "-demo", "-embed")]
    for path in [directory / "index.html", *assets]:
        if not path.is_file():
            errors.append(f"連携ファイルがありません: {path.relative_to(output_dir)}")
    try:
        data = json.loads((directory / "forecast.json").read_text(encoding="utf-8"))
        if data["version"] != 1 or data["route"] != "HND-HAC":
            errors.append("連携データのバージョンまたは路線が不正です。")
        if any(data[key] != manifest[key] for key in ("artifact_id", "generated_at")):
            errors.append("連携データとmanifestの公開版が一致しません。")
        if data["disclaimer"] != DISCLAIMER:
            errors.append("連携データの免責文が一致しません。")
        first = date.fromisoformat(data["reference_date"])
        expected = {
            (day.isoformat(), spec["number"])
            for day in (first + timedelta(days=i) for i in range(3))
            for spec in flights_on(day)
        }
        flights = data["flights"]
        if len(flights) != len(expected) or {(r["date"], r["flight"]) for r in flights} != expected:
            errors.append("連携データの対象日・便名が不正です。")
            return errors
        home = (output_dir / "index.html").read_text(encoding="utf-8")
        for row in flights:
            if row["status_label"] != STATUS_LABELS[row["status"]]:
                errors.append("連携データの表示名が一致しません。")
            models = row["model_scores"]
            if not isinstance(models, dict) or set(models) != {"GFS", "ECMWF"}:
                errors.append("連携データの比較モデルが不正です。")
                continue
            if row["status"] == "available":
                if type(row["score"]) not in (float, int) or not 0 <= row["score"] <= MAX_PROBABILITY:
                    errors.append("連携スコアが範囲外です。")
                key = f"flight-{row['date']}-{row['flight']}"
                updated, generated, until, expires = (
                    datetime.fromisoformat(stamp) for stamp in (
                        data["updated_at"], data["generated_at"], row["display_until"], data["expires_at"]
                    )
                )
                if not updated <= generated < until <= expires:
                    errors.append(f"連携データの表示期限が不正です: {key}")
                tile = home.partition(f'id="{key}"')[2].partition("</article>")[0]
                if f'<strong>{row["score"]}</strong>' not in tile:
                    errors.append(f"連携スコアがトップページと一致しません: {key}")
                for model, value in models.items():
                    marker = f'alt="{model}"'
                    item = tile.partition(marker)[2].partition("</li>")[0]
                    if value is None and not item:
                        continue
                    if (type(value) not in (float, int) or not 0 <= value <= MAX_PROBABILITY
                            or f"<span>{value}</span>" not in item):
                        errors.append(f"{model}がトップページと一致しません: {key}")
                path = output_dir / "forecast" / row["date"] / "index.html"
                if row["detail_url"] != f"{SITE_URL}forecast/{row['date']}/#{key}" or (
                    not path.is_file() or f'id="{key}"' not in path.read_text(encoding="utf-8")
                ):
                    errors.append(f"連携データの詳細リンクが不正です: {key}")
            elif any(value is not None for value in models.values()) or any(
                row[key] is not None for key in ("score", "grade", "risk", "display_until", "detail_url")
            ):
                errors.append("非表示便に連携スコアまたは詳細情報が含まれています。")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        errors.append(f"api/v1/forecast.jsonが不正です: {exc}")
    return errors


def validate_site(output_dir):
    errors = []
    manifest_path = output_dir / "build-manifest.json"
    if not manifest_path.is_file():
        errors.append("build-manifest.jsonがありません。公開成果物の追跡情報を確認できません。")
        manifest = {}
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"build-manifest.jsonが不正です: {exc}")
            manifest = {}
    artifact_id = manifest.get("artifact_id")
    snapshot_ids = manifest.get("snapshot_ids")
    if not isinstance(artifact_id, str) or not artifact_id:
        errors.append("build-manifest.jsonのartifact_idがありません。")
    if not isinstance(snapshot_ids, list) or any(
        not isinstance(value, str) or not value for value in snapshot_ids
    ):
        errors.append("build-manifest.jsonのsnapshot_idsが不正です。")
    for field in ("generated_at", "code_version", "config_version"):
        if not isinstance(manifest.get(field), str) or not manifest[field]:
            errors.append(f"build-manifest.jsonの{field}がありません。")
    if (
        isinstance(manifest.get("snapshot_count"), int)
        and isinstance(snapshot_ids, list)
        and manifest["snapshot_count"] != len(snapshot_ids)
    ):
        errors.append("snapshot_countとsnapshot_idsの件数が一致しません。")
    quality = manifest.get("forecast_quality")
    quality_fields = (
        "pending_flight_count", "weather_missing_flight_count", "available_flight_count"
    )
    if not isinstance(quality, dict) or any(
        type(quality.get(field)) is not int or quality[field] < 0 for field in quality_fields
    ):
        errors.append("build-manifest.jsonのforecast_qualityが不正です。")
    else:
        pending = quality["pending_flight_count"]
        missing = quality["weather_missing_flight_count"]
        available = quality["available_flight_count"]
        if missing + available > pending:
            errors.append("forecast_qualityの件数が一致しません。")
        if pending and missing == pending:
            errors.append("未終了便の必須気象データが全面欠測です。公開できません。")

    sitemap = ElementTree.parse(output_dir / "sitemap.xml")
    sitemap_urls = list(_sitemap_urls(sitemap, errors))
    if SITE_URL in sitemap_urls:
        errors.extend(validate_score_feed(output_dir, manifest))
    elif (output_dir / "index.html").is_file():
        errors.append(f"sitemapにトップページがありません: {SITE_URL}")
    sitemap_files = {_output_path(output_dir, url) for url in sitemap_urls}
    for path in sorted((output_dir / "forecast").glob("*/index.html")):
        if path not in sitemap_files:
            errors.append(f"公開対象外の日別ファイルが残っています: {path.relative_to(output_dir)}")
    seen_titles = {}
    for url in sitemap_urls:
        page_path = _output_path(output_dir, url)
        if page_path is None or not page_path.is_file():
            errors.append(f"sitemap URLに対応するファイルがありません: {url}")
            continue
        parser = PageParser()
        parser.feed(page_path.read_text(encoding="utf-8"))
        if url == SITE_URL and parser.forecast_artifact_ids != [artifact_id]:
            errors.append(
                f"トップページのforecast-artifact-idがmanifestと一致しません: "
                f"{parser.forecast_artifact_ids} != {artifact_id}"
            )
        if url == SITE_URL and parser.forecast_code_versions != [manifest.get("code_version")]:
            errors.append("トップページのforecast-code-versionがmanifestと一致しません。")
        if url == SITE_URL and parser.forecast_config_versions != [manifest.get("config_version")]:
            errors.append("トップページのforecast-config-versionがmanifestと一致しません。")
        if url == SITE_URL and parser.forecast_snapshot_counts != [str(manifest.get("snapshot_count"))]:
            errors.append("トップページのforecast-snapshot-countがmanifestと一致しません。")
        if parser.canonicals != [url]:
            errors.append(f"canonicalがURLと一致しません: {url} {parser.canonicals}")
        if parser.robots.intersection({"noindex", "none"}):
            errors.append(f"sitemapのURLがnoindexまたはnoneに設定されています: {url}")
        if len(parser.descriptions) != 1 or not parser.descriptions[0]:
            errors.append(f"meta descriptionが一つではありません: {url}")
        if len(parser.titles) != 1 or not parser.titles[0]:
            errors.append(f"titleが一つではありません: {url}")
        elif parser.titles[0] in seen_titles:
            errors.append(f"titleが重複しています: {url} {seen_titles[parser.titles[0]]}")
        else:
            seen_titles[parser.titles[0]] = url
        if parser.h1_count != 1:
            errors.append(f"h1が一つではありません: {url} ({parser.h1_count})")
        schema_types = set()
        for value in parser.json_ld:
            try:
                schema_types.update(_schema_types(json.loads(value)))
            except json.JSONDecodeError as exc:
                errors.append(f"JSON-LDが不正です: {url} ({exc})")
        if url == SITE_URL and "WebSite" not in schema_types:
            errors.append("トップページにWebSite構造化データがありません。")
        if url != SITE_URL and "BreadcrumbList" not in schema_types:
            errors.append(f"下層ページにBreadcrumbList構造化データがありません: {url}")
        for href in parser.links:
            if href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            resolved = urljoin(url, href)
            parsed = urlparse(resolved)
            if parsed.netloc != urlparse(SITE_URL).netloc or not parsed.path.startswith(
                urlparse(SITE_URL).path
            ):
                continue
            target = _output_path(output_dir, resolved)
            if target is not None and not target.is_file():
                errors.append(f"内部リンク切れ: {url} -> {href}")
    return errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    errors = validate_site(args.output_dir)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        raise SystemExit(1)
    print("Static SEO validation passed.")


if __name__ == "__main__":
    main()
