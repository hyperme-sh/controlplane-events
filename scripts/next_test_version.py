"""Select a TEST runtime tag from Git tags on the package's major/minor line."""

import re
import sys
import tomllib
from pathlib import Path

NUMBER = r"(?:0|[1-9][0-9]*)"
PACKAGE_VERSION = re.compile(rf"({NUMBER}\.{NUMBER})\.{NUMBER}")


def next_version(package_version: str, revision: str, tags: list[tuple[str, str]]) -> str:
    version = PACKAGE_VERSION.fullmatch(package_version)
    if not version or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected a stable package version and full source revision")

    line = version[1]
    tag_pattern = re.compile(rf"(test-)?v{re.escape(line)}\.({NUMBER})")
    patches = []
    existing = []
    for name, commit in tags:
        match = tag_pattern.fullmatch(name)
        if match:
            patch = int(match[2])
            patches.append(patch)
            if match[1] and commit == revision:
                existing.append(patch)
    patch = max(existing) if existing else max(patches, default=-1) + 1
    return f"v{line}.{patch}"


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    with (root / "pyproject.toml").open("rb") as project:
        package_version = tomllib.load(project)["project"]["version"]
    tags = [tuple(line.rstrip("\n").split("\t")) for line in sys.stdin]
    print(next_version(package_version, sys.argv[1], tags))
