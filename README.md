# Ulti-cloud Cluster Distribution (`dist-ucloud`)

Official Debian/Ubuntu-style package archive and Bill of Materials for
[Ulti-cloud](https://github.com/jgarzik/ucloud) clusters.

Published at `https://jgarzik.github.io/dist-ucloud/` and signed automatically
in GitHub Actions with **Keyless Sigstore OIDC** (zero stored signing keys,
Fulcio + Rekor transparency log).

## Channels

- `dists/testing/` — pre-release validation channel
- `dists/stable/` — production channel for autonomous fleets

Each channel publishes:

- `Release.json` — TUF-hardened release descriptor (`serial`, `valid_until`,
  `min_ucloud_version`, `phased_percent`, `yanked`, `advisories`, and exact
  `packages.json` byte size + SHA-256)
- `Release.json.sigstore.json` — Keyless Sigstore OIDC bundle verified natively
  in Rust by `ucloud-ctl` and `clu`
- `packages.json` — full-stack package catalog (`os-ubuntu-24.04`,
  `ucloud-node`, `ucloud-cli`, `ucloud-etcd`, `k3s`, `cert-manager`,
  `longhorn`) with declarative dependencies, step policies, and SHA-256 pins

## Local verification

```bash
python3 -m unittest discover -s tests -v
python3 scripts/build-archive.py --output site
```
