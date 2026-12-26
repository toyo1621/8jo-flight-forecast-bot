from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "pages.yml"
RETRY_WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "retry_publication_confirmation.yml"
)


def test_access_stats_failure_cannot_block_forecast_pages_build():
    workflow = WORKFLOW.read_text(encoding="utf-8")

    assert "name: Restore access stats cache" in workflow
    assert "id: access_stats" in workflow
    assert "continue-on-error: true" in workflow
    assert "run: python -m flight_forecast.access_stats --mark-stale" in workflow
    assert "steps.access_stats.outcome != 'success'" in workflow
    assert "Add access stats status to summary" in workflow
    assert "issues: write" in workflow
    assert "Notify access analytics outage" in workflow
    assert "python -m flight_forecast.validate_static_site dist" in workflow
    assert "build-manifest.json" in workflow
    assert "name: Upload static build for diagnostics" in workflow
    assert "if-no-files-found: ignore" in workflow
    assert "needs.build.outputs.artifact_id" in workflow
    assert "python -m flight_forecast.publish_prediction_snapshots" in workflow
    assert "Confirm the live artifact and publish snapshots" in workflow
    assert "Verify the same SHA before building" in workflow
    assert "python -m pytest -q" in workflow
    assert "python -m ruff check ." in workflow


def test_pages_backup_checks_the_shared_cloudflare_slots_before_building():
    workflow = WORKFLOW.read_text(encoding="utf-8")

    assert [line.strip() for line in workflow.splitlines() if "- cron:" in line] == [
        '- cron: "7 * * * *"',
        '- cron: "37 0-12,21-23 * * *"',
    ]
    assert "github.event_name == 'schedule' ||" in workflow
    assert "github.event_name == 'workflow_dispatch' && !inputs.full_quality_checks" in workflow
    assert "github.actor != 'github-actions[bot]'" in workflow
    assert 'await publicationDue()' in workflow
    assert "!cancelled() && needs.fallback.outputs.fresh != 'true'" in workflow
    assert "!cancelled() && needs.build.result == 'success'" in workflow


def test_scheduled_pages_refresh_keeps_full_quality_checks_out_of_the_hot_path():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    full_check_condition = (
        "github.event_name == 'push' || "
        "(github.event_name == 'workflow_dispatch' && inputs.full_quality_checks)"
    )

    assert workflow.count(full_check_condition) == 3
    assert "Install publication dependencies for a lightweight refresh" in workflow
    assert "pip install -r requirements.txt -c requirements.lock" in workflow
    assert "Require a successful CI run for a lightweight refresh" in workflow
    assert "actions/workflows/ci.yml/runs?head_sha=$GITHUB_SHA" in workflow
    assert "python -m flight_forecast.validate_static_site dist" in workflow
    assert "python -m flight_forecast.data_quality" in workflow


def test_ferry_key_is_limited_to_static_build_on_main():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    step = workflow.split("      - name: Build static forecast", 1)[1].split("      - name:", 1)[0]
    assert workflow.count("secrets.ODPT_API_KEY") == 1
    assert "FERRY_ODPT_API_KEY: ${{ github.ref == 'refs/heads/main' && secrets.ODPT_API_KEY || '' }}" in step
    assert "run: python -m flight_forecast.build_static" in step


def test_marine_cache_is_separate_and_only_schedule_requests_extra_ferry_check():
    from flight_forecast.ferry_departures import CACHE

    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert f"path: .cache/{CACHE.with_suffix('.weather.json').name}" in workflow
    assert "key: ferry-weather-v1-${{ github.run_id }}-${{ github.run_attempt }}" in workflow
    assert 'const scheduled = process.env.GITHUB_EVENT_NAME === "schedule";' in workflow
    assert "{ checkFerry: scheduled }" in workflow


def test_pages_artifacts_are_retained_for_thirty_days():
    workflow = WORKFLOW.read_text(encoding="utf-8")

    assert workflow.count("retention-days: 30") == 5
    assert "name: Upload static build for diagnostics\n        if: failure()" in workflow


def test_publication_confirmation_can_be_retried_without_redeploying():
    workflow = RETRY_WORKFLOW.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in workflow
    assert "artifact_id:" in workflow
    assert "ARTIFACT_ID: ${{ inputs.artifact_id }}" in workflow
    assert "python -m flight_forecast.publish_prediction_snapshots" in workflow
    assert "actions/deploy-pages" not in workflow
    assert "pages: write" not in workflow


def test_pages_retry_selects_only_the_build_attempt_even_on_deploy_only_retry():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    name = "github-pages-${{ github.run_attempt }}"
    assert f"pages_artifact: {name}" in workflow
    upload = workflow.split("name: Upload Pages artifact", 1)[1].split("  deploy:", 1)[0]
    assert f"name: {name}" in upload
    deploy = workflow.split("name: Deploy to GitHub Pages", 1)[1].split("      - name:", 1)[0]
    assert "artifact_name: ${{ needs.build.outputs.pages_artifact }}" in deploy
