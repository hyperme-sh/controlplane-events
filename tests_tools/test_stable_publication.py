"""Run the stable OCI action using only local GitHub and registry fixtures."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/publish-stable-runtime.yml"

MOCK = r'''
import json
import os
from pathlib import Path
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
repo = os.environ["GITHUB_REPOSITORY"]
registry = "ghcr.io/" + repo + "/runtime"
revision = "a" * 40
wheel = "b" * 64
digest = os.environ["DIGEST"]
version = os.environ["VERSION"]
change = os.environ["CHANGE"]

if name == "gh":
    if args[:3] == ["run", "view", "71"]:
        step = "Other step" if change == "wrong-wheel-step" else "Verify the requested version and wheel"
        record = f"Admit the exact 0.1 runtime wheel\t{step}\t2026-11-25T16:00:00.000Z Qualified wheel SHA256: {wheel}"
        if change != "missing-wheel":
            print(record)
        if change == "duplicate-wheel":
            print(record)
    elif args[0] == "run":
        published_suffix = ":test" if change == "historical-test" else ":latest"
        row = {"published": registry + published_suffix, "revision": revision,
               "registry_digests": [registry + "@" + (digest if change != "digest" else "sha256:" + "d" * 64)]}
        if change == "ambiguous":
            row["registry_digests"].append(registry + "@sha256:" + "a" * 64)
        if change != "missing":
            print("package\tPublish\t2026-11-25T16:00:00.000Z " + json.dumps(row))
    elif "/commits/" in args[1]:
        print(revision)
    elif "/attempts/" in args[-1]:
        admission = "/71/" in args[-1]
        print(json.dumps({"jobs": [{"id": 73, "conclusion": "success",
              "name": ("unexpected" if change == "admission" else "Admit the exact 0.1 runtime wheel") if admission else "package",
              "steps": [{
                  "name": "Verify the requested version and wheel" if admission else "Publish qualified current main to moving TEST",
                  "conclusion": "success",
              }]}]}))
    else:
        admission = "/release-admission.yml/" in args[-1]
        assert "/actions/workflows/" in args[-1] and "head_sha=" + revision in args[-1]
        run = {"id": 71 if admission else 72, "head_sha": "c" * 40 if change == "revision" and not admission else revision,
              "head_branch": version if admission else "main", "event": "push", "run_attempt": 1,
              "path": ".github/workflows/" + ("release-admission.yml" if admission else "ghcr-test.yml"),
              "conclusion": "success", "head_repository": {"full_name": repo}, "repository": {"full_name": repo}}
        runs = [] if change == "no-run" else [run, {**run, "id": 74}] if change == "two-runs" else [run]
        print(json.dumps([{"total_count": len(runs), "workflow_runs": runs}]))
elif args[0] == "login":
    assert sys.stdin.read() == os.environ["GH_TOKEN"]
elif args[:2] == ["manifest", "inspect"]:
    if change not in {"existing", "same-existing"}:
        print("manifest unknown", file=sys.stderr)
        sys.exit(1)
elif name == "skopeo":
    if args[0] == "copy" and args[-1].startswith("dir:"):
        assert args[-2] in {"docker://" + registry + ":sha-" + revision, "docker://" + registry + ":" + version}
        (Path(args[-1][4:]) / "manifest.json").write_bytes(b"qualified registry manifest")
    elif args[0] == "copy":
        assert args[-1] == "docker://" + registry + ":" + version
        Path(os.environ["COPIED"]).touch()
    else:
        assert args[4:6] == ["inspect", "--config"]
        print(json.dumps({"config": {"Labels": {"org.opencontainers.image.revision": revision,
               "org.opencontainers.image.version": version[1:],
               "io.hyperme.events.wheel-sha256": "c" * 64 if change == "wheel" else wheel}}}))
else:
    assert args[-1] == "{{json .Manifest}}"
    print(json.dumps({"digest": "sha256:" + "e" * 64 if change in {"existing", "replay-drift"} else digest}))
'''


@pytest.mark.parametrize("change", ["", "historical-test", "same-existing", "admission", "revision", "digest", "ambiguous", "missing",
                                    "wheel", "wrong-wheel-step", "missing-wheel", "duplicate-wheel", "existing", "no-run", "two-runs", "replay", "replay-drift"])
def test_stable_publisher_binds_the_exact_qualified_image(tmp_path, change):
    script = dedent(WORKFLOW.read_text().split("        run: |\n", 1)[1].split("\n  receipt:", 1)[0])
    for command in ("gh", "docker", "skopeo"):
        fixture = tmp_path / command
        fixture.write_text(f"#!{sys.executable}\n{MOCK}")
        fixture.chmod(0o700)
    summary, copied = tmp_path / "summary", tmp_path / "copied"
    digest = "sha256:" + hashlib.sha256(b"qualified registry manifest").hexdigest()
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"], RUNNER_TEMP=str(tmp_path),
               GITHUB_REPOSITORY="hyperme-sh/controlplane-events", GITHUB_ACTOR="fixture",
               GH_TOKEN="test-token", VERSION="v0.1.1", DIGEST=digest, SOURCE_REVISION="a" * 40,
               STABLE_DIGEST=digest if change in {"replay", "replay-drift"} else "",
               GITHUB_OUTPUT=str(tmp_path / "output"), GITHUB_STEP_SUMMARY=str(summary), COPIED=str(copied), CHANGE=change)
    result = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=10)
    if change == "replay":
        assert result.returncode == 0, result.stderr
        assert "Verified the existing" in summary.read_text() and not copied.exists()
    elif change in {"", "historical-test", "same-existing"}:
        assert result.returncode == 0, result.stderr
        assert json.loads(summary.read_text()) == {"version": "v0.1.1", "revision": "a" * 40, "digest": digest}
        assert copied.exists() is (change != "same-existing")
    else:
        assert result.returncode != 0
        assert not copied.exists() and not summary.exists()


def test_qualification_log_filter_accepts_latest_and_legacy_test_publication():
    workflow = WORKFLOW.read_text()
    anchor = "sed -nE 's/^.*(\\{\"published\":.*\\})\\r?$/\\1/p' |\n            jq -ers"
    block = workflow.split(anchor, 1)[1]
    digest_filter = block.split("\n            ')", 1)[0].split("'", 1)[1]
    repo = "ghcr.io/hyperme-sh/controlplane-events/runtime"
    revision = "a" * 40
    digest = "sha256:" + "b" * 64
    jq_args = ["jq", "-ers", "--arg", "repo", repo, "--arg", "revision", revision, digest_filter]
    for published_suffix in (":latest", ":test"):
        record = json.dumps(
            {"published": repo + published_suffix, "revision": revision,
             "registry_digests": [repo + "@" + digest]}
        )
        result = subprocess.run(jq_args, input=record + "\n", text=True, capture_output=True, check=True)
        assert result.stdout.strip() == digest


@pytest.mark.parametrize("requested,expected", [("v0.1.1", "v0.1.1"), ("0.1.1", "v0.1.1"),
                                                  ("v0.2.1", None), ("refs/heads/main", None)])
def test_manual_admission_resolves_only_the_requested_release_tag(tmp_path, requested, expected):
    workflow = (ROOT / ".github/workflows/release-admission.yml").read_text()
    resolver = workflow.split("- id: tag", 1)[1].split("- uses: actions/checkout", 1)[0]
    script = dedent(resolver.split("run: |\n", 1)[1])
    assert "ref: ${{ steps.tag.outputs.ref || github.sha }}" in workflow
    output = tmp_path / "output"
    result = subprocess.run(["bash", "-c", script], env=dict(os.environ, REQUESTED_VERSION=requested,
                            GITHUB_OUTPUT=str(output)), capture_output=True, text=True, timeout=10)
    if expected:
        assert result.returncode == 0, result.stderr
        assert output.read_text() == f"ref=refs/tags/{expected}\n"
    else:
        assert result.returncode != 0
        assert not output.exists()
