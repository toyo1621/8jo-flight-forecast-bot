# Web application

The Flask preview and the static generator share the presentation code. The generator builds up to eleven forecast dates for three ANA flights from Haneda to Hachijojima. The homepage displays cards for the first three days and a compact table for days three through seven. Values are reference scores, not flight probabilities.

## Run locally

Install dependencies using the [development guide](development.md), then run
`flask --app flight_forecast.web_app run` from the repository root.

Open <http://127.0.0.1:5000/>. Live inputs require access to forecast APIs and BigQuery via Application Default Credentials. Use a non-production dataset with your own configuration for development.

## Static build and GitHub Pages

```bash
python -m flight_forecast.build_static
```

The [Pages workflow](../.github/workflows/pages.yml) builds and deploys `dist/` on the [configured schedule](../README.md) and on pushes to `main` or manual runs. The displayed update time is the acquisition time of the forecast bundle actually in use, not the page generation time. A main forecast cache is accepted only when it is at most seven hours old.

**The build command writes prediction snapshots and publication candidates to
the configured BigQuery dataset.** Do not run it against a production dataset
just to preview a change. For an offline build test, use the fixture-based
tests in `tests/`.

The build creates date pages as well as `/history/`, `/wind/`, `/visibility/`,
`/about/`, `/privacy/`, and a custom `404.html`. Public archives cover the
[previous two calendar months](history_page.md); an unverified flight outcome
is not treated as a cancellation.

`python -m flight_forecast.validate_static_site dist` checks that every sitemap URL exists, canonical
URLs match, descriptions and H1 elements are present, JSON-LD parses, and internal
links resolve. The Pages workflow runs this check before uploading its artifact.

## Dynamic deployment

The included `Procfile` starts the Flask application with Gunicorn:

```text
web: gunicorn flight_forecast.web_app:app
```

Use `/health` as the health-check path. Store no database dump or service-account key in the deployment artifact.
