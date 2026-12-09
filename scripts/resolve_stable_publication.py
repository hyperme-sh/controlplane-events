"""Read the successful stable publisher's record for an authorized Events tag."""

import argparse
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


def legacy_record(run, jobs, command):
    publishers = [job for job in jobs if job["name"] == "publish" and job["conclusion"] == "success"]
    if len(publishers) != 1:
        raise ValueError("Missing or ambiguous stable publication job")
    try:
        log = command("run", "view", str(run["id"]), "--repo", REPOSITORY, "--attempt",
                      str(run["run_attempt"]), "--job", str(publishers[0]["id"]), "--log")
    except subprocess.CalledProcessError as error:
        if re.search(r"HTTP (404|410)\b|log not found|logs? (?:have |has )?expired",
                     error.stderr or "", re.IGNORECASE):
            return None
        raise
    found = re.findall(r'^publish\t[^\t\r\n]+\t\S+ (\{"version":.*\})\r?$', log, re.MULTILINE)
    if len(found) != 1:
        raise ValueError("Missing or ambiguous stable publication record")
    return json.loads(found[0])


def version_record(version, revision, jobs):
    prefix = f"Stable Events {version} {revision} "
    entries = [job for job in jobs if job["name"].startswith("Stable Events ")]
    if len(entries) != 1 or entries[0]["conclusion"] != "success" or not entries[0]["name"].startswith(prefix):
        raise ValueError("Missing or mismatched stable publication record")
    return entries[0]["name"][len(prefix):]


def published_digest(version, revision, runs, command):
    digests = set()
    for run in runs:
        title = run["display_title"]
        if title not in {TITLE, f"{TITLE} {version}"} or not eligible(run):
            continue
        path = f"repos/{REPOSITORY}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
        jobs = records(json.loads(command("api", "--paginate", "--slurp", path)), "jobs")
        if title == TITLE:
            record = legacy_record(run, jobs, command)
            if record is None or record["version"] != version:
                continue
            if record["revision"] != revision:
                raise ValueError("Stable publication revision differs from the authorized tag")
            digest = record["digest"]
        else:
            digest = version_record(version, revision, jobs)
        if not DIGEST.fullmatch(digest):
            raise ValueError("Invalid stable OCI digest")
        digests.add(digest)
    if len(digests) > 1:
        raise ValueError("No unique published digest for the authorized version")
    return next(iter(digests), None)


def resolve(version, command=gh, allow_unpublished=False):
    if not VERSION.fullmatch(version):
        raise ValueError("Expected an existing stable Events version")
    api = f"repos/{REPOSITORY}"
    revision = json.loads(command("api", f"{api}/commits/refs%2Ftags%2F{version}"))["sha"]
    if not REVISION.fullmatch(revision):
        raise ValueError("Invalid source tag revision")
    pages = json.loads(command("api", "--paginate", "--slurp",
                               f"{api}/actions/workflows/{WORKFLOW}/runs?per_page=100"))
    digest = published_digest(version, revision, records(pages, "workflow_runs"), command)
    if not digest and not allow_unpublished:
        raise ValueError("No unique published digest for the authorized version")
    return revision, digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("--allow-unpublished", action="store_true")
    args = parser.parse_args()
    try:
        sha, value = resolve(args.version, allow_unpublished=args.allow_unpublished)
        print(f"revision={sha}\ndigest={value or ''}")
    except (ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Stable publication refused: {error}")
