"""Read the successful stable publisher's receipt for an authorized Events tag."""

import json
import re
import subprocess
import sys


REPOSITORY = "hyperme-sh/controlplane-events"
WORKFLOW = "publish-stable-runtime.yml"
TITLE = "Publish stable Events OCI runtime"
VERSION = re.compile(r"v0\.1\.(?:0|[1-9][0-9]*)")
REVISION = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True,
                          timeout=60).stdout


def records(pages, field):
    return [entry for page in pages for entry in page[field]]


def eligible(run):
    return (run["path"] == f".github/workflows/{WORKFLOW}" and run["event"] == "workflow_dispatch"
            and run["head_branch"] == "main" and run["conclusion"] == "success"
            and run["head_repository"]["full_name"] == REPOSITORY
            and run["repository"]["full_name"] == REPOSITORY)


def legacy_receipt(run, jobs, command):
    publishers = [job for job in jobs if job["name"] == "publish" and job["conclusion"] == "success"]
    if len(publishers) != 1:
        raise ValueError("Missing or ambiguous stable publication job")
    log = command("run", "view", str(run["id"]), "--repo", REPOSITORY, "--attempt",
                  str(run["run_attempt"]), "--job", str(publishers[0]["id"]), "--log")
    found = re.findall(r'^publish\t[^\t\r\n]+\t\S+ (\{"version":.*\})\r?$', log, re.MULTILINE)
    if len(found) != 1:
        raise ValueError("Missing or ambiguous stable publication record")
    return json.loads(found[0])


def resolve(version, command=gh):
    if not VERSION.fullmatch(version):
        raise ValueError("Expected an existing stable Events version")
    api = f"repos/{REPOSITORY}"
    revision = json.loads(command("api", f"{api}/commits/refs%2Ftags%2F{version}"))["sha"]
    if not REVISION.fullmatch(revision):
        raise ValueError("Invalid source tag revision")
    pages = json.loads(command("api", "--paginate", "--slurp",
                               f"{api}/actions/workflows/{WORKFLOW}/runs?per_page=100"))
    runs = [run for run in records(pages, "workflow_runs") if eligible(run)]
    # Versioned publisher runs retain their receipt in job metadata after logs expire.
    current = [run for run in runs if run["display_title"] == f"{TITLE} {version}"]
    candidates = current or [run for run in runs if run["display_title"] == TITLE]
    digests = set()
    for run in candidates:
        jobs_path = f"{api}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
        jobs = records(json.loads(command("api", "--paginate", "--slurp", jobs_path)), "jobs")
        if current:
            prefix = f"Stable Events {version} {revision} "
            entries = [job["name"] for job in jobs if job["name"].startswith("Stable Events ")]
            if len(entries) != 1 or not entries[0].startswith(prefix) or not any(
                job["name"] == entries[0] and job["conclusion"] == "success" for job in jobs
            ):
                raise ValueError("Missing or mismatched stable publication receipt")
            digest = entries[0][len(prefix):]
        else:
            receipt = legacy_receipt(run, jobs, command)
            if receipt["version"] != version:
                continue
            if receipt["revision"] != revision:
                raise ValueError("Stable publication revision differs from the authorized tag")
            digest = receipt["digest"]
        if not DIGEST.fullmatch(digest):
            raise ValueError("Invalid stable OCI digest")
        digests.add(digest)
    if len(digests) != 1:
        raise ValueError("No unique published digest for the authorized version")
    return digests.pop()


if __name__ == "__main__":
    try:
        selected, = sys.argv[1:]
        print(f"digest={resolve(selected)}")
    except (ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Stable receipt refused: {error}")
