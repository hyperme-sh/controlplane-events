"""Offline TEST version selection and publisher wiring."""

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("test_version", ROOT / "scripts/publish_runtime.py")
version = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(version)
REVISION = "a" * 40
OTHER = "b" * 40


def test_historical_test_tags_occupy_patches_without_becoming_releases():
    tags = [("test-v0.1.7", REVISION), ("v0.1.4", OTHER)]
    assert version.choose_tag("0.1.0", REVISION, tags) == ("v0.1.8", False)


def test_only_main_publishes_the_checked_image():
    workflow = (ROOT / ".github/workflows/test-semver.yml").read_text()
    triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert triggers.strip() == "push:\n    branches: [main]"
    assert "github.repository == 'hyperme-sh/controlplane-events'" in workflow
    assert "github.ref == 'refs/heads/main'" in workflow
    assert "cancel-in-progress: false" in workflow and "queue: max" in workflow
    assert workflow.index("bash scripts/check.sh") < workflow.index('selfhost/prepare-runtime.py --wheel')
    assert workflow.index('bash scripts/check-container.sh "$image"') < workflow.index("bash scripts/publish-test-runtime.sh")
    build, publish = workflow.split("\n  publish:\n", 1)
    assert "contents: read" in build and "contents: write" not in build
    assert "needs: build" in publish and "contents: write" in publish
    assert "scripts/check.sh" not in publish
    assert "needs.build.outputs.image_ref" in publish
    assert "needs.publish.outputs.version" in publish
    assert "uses: ./.github/workflows/publish-azure-runtime.yml" in publish
    archive = (ROOT / ".github/workflows/publish-azure-runtime.yml").read_text()
    assert "workflow_dispatch" not in archive
    assert "repository=archive" in archive
    assert "ARCHIVE_AZURE_CLIENT_ID" in archive
    assert "EVENTS_TEST_ACR_CLIENT_ID" not in archive
