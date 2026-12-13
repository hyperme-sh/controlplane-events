"""Offline TEST version selection and publisher wiring."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("test_version", ROOT / "scripts/next_test_version.py")
version = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(version)
REVISION = "a" * 40
OTHER = "b" * 40


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ([], "v0.1.0"),
        ([("v0.1.9", OTHER), ("v0.1.10", OTHER), ("v0.2.42", OTHER)], "v0.1.11"),
        ([("test-v0.1.3", REVISION), ("v0.1.4", OTHER)], "v0.1.3"),
        ([("v0.1.3", REVISION), ("test-v0.1.4", OTHER)], "v0.1.5"),
        ([("v0.1.5-test", OTHER), ("v0.1.05", OTHER), ("test", OTHER)], "v0.1.0"),
    ],
)
def test_patch_selection_is_scoped_and_idempotent(tags, expected):
    assert version.next_version("0.1.2", REVISION, tags) == expected


@pytest.mark.parametrize("package_version", ["0.1", "v0.1.2", "0.1.2-rc"])
def test_package_version_must_be_stable(package_version):
    with pytest.raises(ValueError, match="Expected a stable package version"):
        version.next_version(package_version, REVISION, [])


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
    assert "needs.build.outputs.image_id" in publish
    assert "needs.build.outputs.image_ref" in publish
    assert "artifact-ids: ${{ needs.build.outputs.artifact_id }}" in publish
    assert publish.index("docker load") < publish.index("bash scripts/publish-test-runtime.sh")
    script = (ROOT / "scripts/publish-test-runtime.sh").read_text()
    assert 'git_tag="test-$tag"' in script
    assert 'ghcr.io/hyperme-sh/controlplane-events/runtime-test' in script
    for reference in ('$acr_version', '$ghcr:latest', '$acr:latest'):
        assert f'$(digest "{reference}")' in script
    assert "repository_dispatch" not in workflow
    assert '.config.digest == $checked' in script
    assert script.index('docker pull "$source_image"') < script.index('copy "$source_image" "$acr_version"')
    assert 'copy "$acr@$source_digest" "$acr:latest"' in script
