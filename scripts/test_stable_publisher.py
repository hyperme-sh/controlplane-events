"""Exercise the release workflow's digest contract with synthetic qualification data."""

import json
import os
from pathlib import Path
import subprocess
from textwrap import dedent
import unittest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


def workflow_block(filename, start, end):
    text = (WORKFLOWS / filename).read_text()
    position = text.index(start)
    return dedent(text[position:text.index(end, position)])


class EventsPublisher(unittest.TestCase):
    def test_runtime_publication_log_provides_the_digest(self):
        block = workflow_block("publish-stable-runtime.yml", "          digest=$(", "          export DOCKER_CONFIG")
        repo = "ghcr.io/hyperme-sh/controlplane-events/runtime"
        revision = "a" * 40
        record = {"published": repo + ":test", "revision": revision,
                  "registry_digests": [repo + "@" + DIGEST]}
        for records, expected, allowed in [
            ([record], "", True),
            ([record], DIGEST, True),
            ([record], OTHER, False),
            ([record, record], "", False),
            ([{**record, "revision": "b" * 40}], "", False),
            ([{**record, "registry_digests": [repo + "@" + DIGEST, repo + "@" + OTHER]}], "", False),
            ([], "", False),
        ]:
            with self.subTest(records=records, expected=expected):
                log = "\n".join("package\tUNKNOWN STEP\t2026-11-29T10:00:00Z " + json.dumps(row) for row in records)
                result = subprocess.run(
                    ["bash", "-euc", 'gh() { printf "%s\n" "$LOG"; }\n' + block + 'printf "%s" "$digest"'],
                    env={**os.environ, "EXPECTED_DIGEST": expected, "LOG": log, "repo": repo, "revision": revision,
                         "GITHUB_REPOSITORY": "hyperme-sh/controlplane-events", "QUALIFICATION_RUN": "12",
                         "qualification_attempt": "3", "job": "23"},
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode == 0, allowed, result.stderr)
                if allowed:
                    self.assertEqual(result.stdout, DIGEST)
