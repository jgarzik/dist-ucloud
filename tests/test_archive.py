"""Unit tests for dist-ucloud archive generation and safety invariants."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import pathlib
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "build_archive", REPO_ROOT / "scripts" / "build-archive.py"
)
assert SPEC is not None and SPEC.loader is not None
build_archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_archive)


class ArchiveBuildTests(unittest.TestCase):
    def test_builds_testing_and_stable_archives_with_valid_hashes(self) -> None:
        pkgs = build_archive.load_packages(REPO_ROOT / "packages")
        now = dt.datetime(2026, 12, 31, 20, 0, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)
            for channel in ("testing", "stable"):
                rel = build_archive.build_channel(
                    REPO_ROOT / "channels" / f"{channel}.json",
                    pkgs,
                    out,
                    now,
                    verify_upstream=False,
                )
                idx_bytes = (
                    out / "dists" / channel / "packages.json"
                ).read_bytes()
                self.assertEqual(rel["channel"], channel)
                self.assertEqual(rel["packages_index_size"], len(idx_bytes))
                self.assertEqual(
                    rel["packages_index_sha256"],
                    hashlib.sha256(idx_bytes).hexdigest(),
                )
                idx = json.loads(idx_bytes)
                names = {p["name"] for p in idx["packages"]}
                self.assertTrue(
                    {
                        "os-ubuntu-24.04",
                        "ucloud-node",
                        "ucloud-cli",
                        "ucloud-etcd",
                        "k3s",
                        "cert-manager",
                        "longhorn",
                    }.issubset(names)
                )
                os_pkg = next(
                    p for p in idx["packages"] if p["name"] == "os-ubuntu-24.04"
                )
                self.assertIn("noble", os_pkg["os_spec"]["codenames"])
                self.assertIn("resolute", os_pkg["os_spec"]["codenames"])

    def test_rejects_yanked_target_version(self) -> None:
        pkgs = build_archive.load_packages(REPO_ROOT / "packages")
        cfg = json.loads(
            (REPO_ROOT / "channels" / "testing.json").read_text(
                encoding="utf-8"
            )
        )
        cfg["yanked"] = [
            {
                "package": "ucloud-node",
                "version": cfg["versions"]["ucloud-node"],
                "reason": "broken build",
            }
        ]
        with self.assertRaises(ValueError):
            build_archive.validate_channel_dag(cfg, pkgs)

    def test_rejects_circular_dependencies(self) -> None:
        bad = {
            "a": {
                "name": "a",
                "version": "1.0.0",
                "driver": "k8s-manifest",
                "pre_depends": [{"package": "b"}],
                "catalog": [],
            },
            "b": {
                "name": "b",
                "version": "1.0.0",
                "driver": "k8s-manifest",
                "pre_depends": [{"package": "a"}],
                "catalog": [],
            },
        }
        with self.assertRaises(ValueError):
            build_archive.check_no_cycles(bad)


if __name__ == "__main__":
    unittest.main()
