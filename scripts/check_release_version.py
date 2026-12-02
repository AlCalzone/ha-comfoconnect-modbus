"""Check that a release tag matches the version in manifest.json.

The release workflow runs this script with the tag name in the RELEASE_TAG
environment variable. A leading "v" in the tag is ignored. Run it from the
repository root:

    RELEASE_TAG=1.2.3 python scripts/check_release_version.py
"""

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "custom_components" / "comfoconnect_modbus" / "manifest.json"


def main() -> int:
    """Compare the tag with the manifest version and report a mismatch."""
    tag = os.environ.get("RELEASE_TAG", "")
    if not tag:
        print("::error::RELEASE_TAG is not set")
        return 1
    tag_version = tag.removeprefix("v")
    manifest_version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
    if tag_version != manifest_version:
        print(
            f"::error::The release tag {tag!r} does not match version "
            f"{manifest_version!r} in manifest.json"
        )
        return 1
    print(f"The release tag {tag!r} matches version {manifest_version!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
