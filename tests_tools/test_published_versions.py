"""Owner-only stable publication and version-only dispatch contracts."""
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/resolve_stable_publication.py"
spec = importlib.util.spec_from_file_location("stable_publication", SCRIPT)
publication = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publication)


VERSION = "v0.1.1"
REVISION = "a" * 40
DIGEST = "sha256:" + "b" * 64
WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


def fake_github(rows):
    def run(*args):
        path = args[-1]
        if "/commits/" in path:
            assert path.endswith("refs%2Ftags%2F" + VERSION)
            return json.dumps({"sha": REVISION})
        if "/workflows/" in path:
            identity = {"full_name": publication.REPOSITORY}
            return json.dumps([{"workflow_runs": [
                {"id": index, "run_attempt": 1, "event": "workflow_dispatch", "head_branch": "main",
                 "conclusion": "success", "repository": identity, "head_repository": identity,
                 "display_title": publication.TITLE if legacy else f"{publication.TITLE} {version}",
                 "path": f".github/workflows/{publication.WORKFLOW}"}
                for index, (legacy, version, _) in enumerate(rows, 1)]}])
        if "/jobs?" in path:
            index = int(path.split("/runs/")[1].split("/")[0])
            legacy, version, digest = rows[index - 1]
            name = "publish" if legacy else f"Stable Events {version} {REVISION} {digest}"
            return json.dumps([{"jobs": [{"name": name, "id": index, "conclusion": "success"}]}])
        assert args[:2] == ("run", "view")
        _, version, digest = rows[int(args[2]) - 1]
        if digest == "expired":
            raise subprocess.CalledProcessError(1, args, stderr="failed to get logs: HTTP 410")
        record = json.dumps({"version": version, "revision": REVISION, "digest": digest})
        return f"publish\tUNKNOWN STEP\t2026-12-01T00:00:00Z {record}"
    return run


@pytest.mark.parametrize("legacy", [True, False])
def test_only_matching_authorized_version_and_unambiguous_bytes_are_accepted(legacy):
    rows = [(legacy, "v0.1.0", "sha256:" + "c" * 64), (legacy, VERSION, DIGEST)]
    assert publication.resolve(VERSION, fake_github(rows + rows)) == (REVISION, DIGEST)
    with pytest.raises(ValueError, match="No unique published digest"):
        publication.resolve(VERSION, fake_github(rows + [(legacy, VERSION, "sha256:" + "d" * 64)]))
    with pytest.raises(ValueError, match="No unique published digest"):
        publication.resolve(VERSION, fake_github(rows[:1]))


def test_workflows_expose_only_the_version():
    for name in ("publish-stable-runtime.yml", "publish-azure-runtime.yml"):
        trigger = (WORKFLOWS / name).read_text().split("permissions:", 1)[0]
        assert [line.strip() for line in trigger.splitlines() if line.startswith("      ")
                and not line.startswith("       ")] == ["version:"]


def test_missing_historical_logs_do_not_block_an_independent_record():
    rows = [(True, "v0.1.0", "expired"), (True, VERSION, DIGEST)]
    assert publication.resolve(VERSION, fake_github(rows)) == (REVISION, DIGEST)
    with pytest.raises(ValueError, match="No unique published digest"):
        publication.resolve(VERSION, fake_github(rows + [(False, VERSION, "sha256:" + "c" * 64)]))
    assert publication.resolve(VERSION, fake_github(rows[:1]), allow_unpublished=True) == (REVISION, None)
