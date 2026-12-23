"""Turn a release tag into the image version. Used by .github/workflows/container.yml.

Prints `version=` and `latest=` lines for GITHUB_OUTPUT. A tag must be `v` plus a
semantic version (https://semver.org). `latest=true` only for a stable version, so
v1.2.0-rc.1 never moves the image's :latest tag. Build metadata (`+...`) is
refused, because an image tag cannot hold a plus sign.
"""
import re
import sys

NUMBER = r"(?:0|[1-9][0-9]*)"
PART = rf"(?:{NUMBER}|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
TAG = re.compile(rf"v({NUMBER}\.{NUMBER}\.{NUMBER}(-{PART}(?:\.{PART})*)?)")


def parse(tag):
    """(version, stable) for a release tag. Raises ValueError for anything else."""
    match = TAG.fullmatch(tag)
    if not match:
        raise ValueError(f"{tag!r} is not a release tag. Use v1.2.3 or v1.2.3-rc.1")
    return match.group(1), match.group(2) is None


def main(args):
    if len(args) != 1:
        print("usage: release_tag.py TAG", file=sys.stderr)
        return 2
    try:
        version, stable = parse(args[0])
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print(f"version={version}")
    print(f"latest={'true' if stable else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
