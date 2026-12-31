#!/usr/bin/env python3
"""Build and validate Ulti-cloud Cluster Distribution archive outputs.

Reads packages/*.json and channels/{testing,stable}.json, checks schema,
dependency DAG acyclicity, yanked guards, and (optionally) upstream artifact
SHA-256 and byte sizes, then emits deterministic dists/<channel>/Release.json,
packages.json, and a static index.html suitable for GitHub Pages / HTTPS mirrors.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import sys
import urllib.request
from typing import Any

SCHEMA_VERSION = 1
USER_AGENT = "dist-ucloud-builder/1"


def canonical_json_bytes(obj: Any) -> bytes:
    """Serialize obj as deterministic UTF-8 JSON with trailing newline."""
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")


def load_packages(packages_dir: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Load all packages/*.json files keyed by package name."""
    pkgs: dict[str, dict[str, Any]] = {}
    for path in sorted(packages_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        name = data.get("name")
        if not name or name != path.stem:
            raise ValueError(
                f"{path}: package name {name!r} must match filename {path.stem!r}"
            )
        if name in pkgs:
            raise ValueError(f"duplicate package definition: {name}")
        pkgs[name] = data
    if not pkgs:
        raise ValueError(f"no package definitions found in {packages_dir}")
    return pkgs


def validate_channel_dag(
    channel_cfg: dict[str, Any],
    all_pkgs: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build channel PackageSpec list and verify acyclicity & invariants."""
    versions: dict[str, str] = channel_cfg["versions"]
    yanked = {
        (y["package"], y["version"]) for y in channel_cfg.get("yanked", [])
    }
    phased = int(channel_cfg.get("phased_percent", 100))
    if not (0 <= phased <= 100):
        raise ValueError(f"phased_percent out of range: {phased}")

    specs: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}

    for pkg_name in sorted(versions):
        if pkg_name not in all_pkgs:
            raise ValueError(
                f"channel references unknown package '{pkg_name}'"
            )
        target_ver = versions[pkg_name]
        if (pkg_name, target_ver) in yanked:
            raise ValueError(
                f"channel target {pkg_name}@{target_ver} is listed as yanked"
            )
        spec = dict(all_pkgs[pkg_name])
        spec["version"] = target_ver
        catalog = spec.get("catalog", [])
        if spec["driver"] not in ("os-apt", "node-reboot"):
            if not any(entry["version"] == target_ver for entry in catalog):
                raise ValueError(
                    f"{pkg_name}: target version {target_ver!r} missing from "
                    "catalog"
                )
        validate_artifact_hashes(pkg_name, catalog)
        specs.append(spec)
        by_name[pkg_name] = spec

    check_no_cycles(by_name)
    return specs


def validate_artifact_hashes(
    pkg_name: str, catalog: list[dict[str, Any]]
) -> None:
    """Verify every catalog artifact carries a valid 64-hex SHA-256 and URL."""
    for entry in catalog:
        ver = entry["version"]
        for arch, art in entry.get("artifacts", {}).items():
            urls = art.get("urls", [])
            if not urls or not all(u.startswith("https://") for u in urls):
                raise ValueError(
                    f"{pkg_name}@{ver} ({arch}): artifact urls must be HTTPS"
                )
            sha = art.get("sha256", "")
            if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
                raise ValueError(
                    f"{pkg_name}@{ver} ({arch}): invalid sha256 {sha!r}"
                )


def check_no_cycles(by_name: dict[str, dict[str, Any]]) -> None:
    """Run Kahn's topological check over package dependencies."""
    adj: dict[str, set[str]] = {name: set() for name in by_name}
    indeg: dict[str, int] = {name: 0 for name in by_name}

    for name, spec in by_name.items():
        deps = list(spec.get("pre_depends", [])) + list(spec.get("depends", []))
        for entry in spec.get("catalog", []):
            deps.extend(entry.get("pre_depends", []))
            deps.extend(entry.get("depends", []))
        for dep in deps:
            dep_pkg = dep["package"]
            if dep_pkg not in by_name:
                raise ValueError(
                    f"{name}: depends on unknown package '{dep_pkg}'"
                )
            if dep_pkg != name and name not in adj[dep_pkg]:
                adj[dep_pkg].add(name)
                indeg[name] += 1

    ready = sorted(k for k, d in indeg.items() if d == 0)
    visited = 0
    while ready:
        cur = ready.pop(0)
        visited += 1
        for nxt in sorted(adj[cur]):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
    if visited != len(by_name):
        cyclic = sorted(k for k, d in indeg.items() if d > 0)
        raise ValueError(f"circular dependency detected: {', '.join(cyclic)}")


def verify_upstream_artifacts(specs: list[dict[str, Any]]) -> None:
    """Download every referenced target artifact and verify SHA-256 & size."""
    checked: set[tuple[str, str]] = set()
    for spec in specs:
        for entry in spec.get("catalog", []):
            for arch, art in entry.get("artifacts", {}).items():
                expected_sha = art["sha256"]
                expected_size = art.get("size")
                for url in art["urls"]:
                    key = (url, expected_sha)
                    if key in checked:
                        continue
                    req = urllib.request.Request(
                        url, headers={"User-Agent": USER_AGENT}
                    )
                    hasher = hashlib.sha256()
                    total = 0
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        while True:
                            chunk = resp.read(1024 * 1024)
                            if not chunk:
                                break
                            hasher.update(chunk)
                            total += len(chunk)
                    actual_sha = hasher.hexdigest()
                    if actual_sha != expected_sha:
                        raise ValueError(
                            f"SHA-256 mismatch for {spec['name']}@"
                            f"{entry['version']} ({arch}) {url}: expected "
                            f"{expected_sha}, got {actual_sha}"
                        )
                    if expected_size is not None and total != expected_size:
                        raise ValueError(
                            f"size mismatch for {spec['name']}@"
                            f"{entry['version']} ({arch}) {url}: expected "
                            f"{expected_size}, got {total}"
                        )
                    print(
                        f"verified {spec['name']}@{entry['version']} ({arch}): "
                        f"{total} bytes"
                    )
                    checked.add(key)


def build_channel(
    channel_path: pathlib.Path,
    all_pkgs: dict[str, dict[str, Any]],
    out_dir: pathlib.Path,
    now: dt.datetime,
    verify_upstream: bool,
) -> dict[str, Any]:
    """Build dists/<channel>/{packages.json,Release.json}."""
    cfg = json.loads(channel_path.read_text(encoding="utf-8"))
    channel = cfg["channel"]
    if channel != channel_path.stem:
        raise ValueError(
            f"{channel_path}: channel {channel!r} != stem {channel_path.stem!r}"
        )

    specs = validate_channel_dag(cfg, all_pkgs)
    if verify_upstream:
        verify_upstream_artifacts(specs)

    index_obj = {
        "schema_version": SCHEMA_VERSION,
        "packages": specs,
    }
    index_bytes = canonical_json_bytes(index_obj)
    index_sha = hashlib.sha256(index_bytes).hexdigest()

    valid_days = int(cfg.get("valid_days", 21))
    valid_until = now + dt.timedelta(days=valid_days)
    serial = int(cfg["serial"])
    release_id = f"{now.strftime('%Y.%m.%d')}-{serial}"

    release_obj = {
        "schema_version": SCHEMA_VERSION,
        "repo": cfg["repo"],
        "channel": channel,
        "release_id": release_id,
        "serial": serial,
        "published_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "valid_until": valid_until.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "min_ucloud_version": cfg["min_ucloud_version"],
        "phased_percent": int(cfg.get("phased_percent", 100)),
        "packages_index_path": "packages.json",
        "packages_index_sha256": index_sha,
        "packages_index_size": len(index_bytes),
        "yanked": cfg.get("yanked", []),
        "advisories": cfg.get("advisories", []),
    }
    release_bytes = canonical_json_bytes(release_obj)

    ch_dir = out_dir / "dists" / channel
    ch_dir.mkdir(parents=True, exist_ok=True)
    (ch_dir / "packages.json").write_bytes(index_bytes)
    (ch_dir / "Release.json").write_bytes(release_bytes)
    return release_obj


def write_landing_page(
    out_dir: pathlib.Path, releases: list[dict[str, Any]]
) -> None:
    """Emit a minimal static landing page for GitHub Pages."""
    rows = []
    for rel in releases:
        ch = rel["channel"]
        rows.append(
            f"<li><strong>{ch}</strong>: "
            f"<a href=\"dists/{ch}/Release.json\">Release.json</a> | "
            f"<a href=\"dists/{ch}/Release.json.sigstore.json\">"
            "Sigstore bundle</a> | "
            f"<a href=\"dists/{ch}/packages.json\">packages.json</a> "
            f"(serial {rel['serial']}, release {rel['release_id']}, "
            f"valid until {rel['valid_until']})</li>"
        )
    html = (
        "<!doctype html>\n"
        "<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Ulti-cloud Cluster Distribution Archive</title></head>"
        "<body><h1>Ulti-cloud Cluster Distribution Archive</h1>"
        "<p>Signed with GitHub Actions Keyless Sigstore OIDC.</p>"
        f"<ul>{''.join(rows)}</ul></body></html>\n"
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent,
    )
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        default=pathlib.Path("site"),
    )
    parser.add_argument(
        "--verify-upstream",
        action="store_true",
        help="Download every referenced artifact URL and check SHA-256 & size.",
    )
    args = parser.parse_args()

    all_pkgs = load_packages(args.repo_root / "packages")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    releases = []
    for ch_file in sorted((args.repo_root / "channels").glob("*.json")):
        rel = build_channel(
            ch_file, all_pkgs, args.output, now, args.verify_upstream
        )
        releases.append(rel)
        print(
            f"built dists/{rel['channel']}/Release.json "
            f"(serial={rel['serial']}, id={rel['release_id']})"
        )
    write_landing_page(args.output, releases)
    return 0


if __name__ == "__main__":
    sys.exit(main())
