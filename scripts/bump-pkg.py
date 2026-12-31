#!/usr/bin/env python3
"""Fetch upstream artifact(s), compute SHA-256 & byte size, and update a
package catalog + channel serial in dist-ucloud.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import urllib.request

USER_AGENT = "dist-ucloud-bumper/1"


def fetch_digest(url: str) -> tuple[str, int]:
    """Download an HTTPS url and return (sha256_hex, byte_size)."""
    if not url.startswith("https://"):
        raise ValueError(f"artifact URL must use https://: {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    hasher = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=120) as resp:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
            size += len(chunk)
    return hasher.hexdigest(), size


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, help="Package name")
    parser.add_argument("--version", required=True, help="New version string")
    parser.add_argument(
        "--artifact",
        action="append",
        required=True,
        help="arch=format=https://... (repeatable, e.g. amd64=deb=https://...)",
    )
    parser.add_argument(
        "--channel",
        default="testing",
        choices=["testing", "stable"],
        help="Channel to bump (default: testing)",
    )
    parser.add_argument(
        "--repo-root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent,
    )
    args = parser.parse_args()

    pkg_path = args.repo_root / "packages" / f"{args.package}.json"
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))

    artifacts = {}
    for spec in args.artifact:
        arch, fmt, url = spec.split("=", 2)
        sha, size = fetch_digest(url)
        print(f"{args.package}@{args.version} ({arch}): {sha} ({size} bytes)")
        artifacts[arch] = {
            "urls": [url],
            "sha256": sha,
            "size": size,
            "format": fmt,
        }

    catalog = pkg.setdefault("catalog", [])
    existing = next(
        (e for e in catalog if e["version"] == args.version), None
    )
    catalog = [e for e in catalog if e["version"] != args.version]
    new_entry = dict(existing) if existing else {"version": args.version}
    new_entry["artifacts"] = artifacts
    catalog.append(new_entry)
    pkg["catalog"] = catalog
    pkg_path.write_text(json.dumps(pkg, indent=2) + "\n", encoding="utf-8")

    ch_path = args.repo_root / "channels" / f"{args.channel}.json"
    ch = json.loads(ch_path.read_text(encoding="utf-8"))
    ch["versions"][args.package] = args.version
    ch["serial"] = int(ch["serial"]) + 1
    ch_path.write_text(json.dumps(ch, indent=2) + "\n", encoding="utf-8")
    print(f"updated {ch_path.name}: serial={ch['serial']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
