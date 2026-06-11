# vSAN SSD Status Exporter

Prometheus exporter that collects **per-disk vSAN SSD health** for every ESXi
host across the two SJC1 vCenters (DCS + Foreman) and exposes it for Grafana.

Unlike the other exporters in this repo (which pull from vROps), SSD wear /
SMART / endurance-class data is **not in vROps or the vCenter REST API** — it
only exists on the ESXi host. So this exporter combines three sources:

1. **vCenter REST** (via `vcenter-proxy` reverse proxy) → cluster + host list
2. **SSH `esxcli`** → SMART wear, vSAN disk health (congestion / space), device identity
3. **Built-in model→Type lookup** → endurance class (RI / MU / WI), since esxcli has no such field

## Collection schedule

SSH-ing ~53 hosts takes minutes, so collection runs in a **background thread**:
- once on startup, then
- once per day at `--refresh-hour` (default 09:00 local), gated by `--refresh-interval` (default 86400s).

Every Prometheus scrape returns the **cached** snapshot instantly — the
`/metrics` endpoint never blocks on SSH.

## Metrics (info-metric pattern)

| Metric | Labels | Notes |
|--------|--------|-------|
| `vsan_ssd_wear_percent` | `host, device` | SMART Media Wearout (remaining %). SSD only. |
| `vsan_ssd_congestion_value` | `host, device` | vSAN congestion (0 = none) |
| `vsan_ssd_capacity_gb` | `host, device` | Capacity tier only |
| `vsan_ssd_used_gb` | `host, device` | Capacity tier only |
| `vsan_ssd_info` | `host, device, ssd_name, vcenter, cluster, model, type, role, rev` | Value always `1`; carries descriptive labels |
| `vsan_ssd_scrape_failed_hosts` | — | Hosts that failed SSH in the last run |
| `vsan_ssd_last_collection_timestamp` | — | Unix epoch of last full collection |

- `device` = `naa.*` (unique join key)
- `ssd_name` = `"<host> / <naa.*>"` (human-readable)
- `type` = `RI` / `MU` / `WI` / `HDD` / `unknown`
- `role` = `cache` / `capacity`

## Grafana table query

Join the numeric metric with the info metric to get one row per disk with all
columns:

```promql
vsan_ssd_wear_percent
  * on(host, device)
  group_left(ssd_name, model, type, role, cluster) vsan_ssd_info
```

### Ready-made dashboard

`grafana-vsan-ssd-dashboard.json` in this folder is an importable dashboard
with a per-disk table that mirrors the HTML audit table:

`Host | Device | Role | Type | Model | Rev | Wear % | Congestion | Capacity | Used | Reserved`

It uses 6 Instant queries (one per metric) joined by `device` (outer), then an
**Organize** transform. Column behavior:
- **Wear %** — color-coded by 70/50 thresholds (green / yellow / red), replacing
  the HTML emoji 等級 column. Empty for HDDs (`—`).
- **Type** — RI (yellow) / MU (green) / WI (blue) / HDD (text) via value mapping.
- **Congestion** — numeric only; turns red when > 0.
- **Capacity / Used / Reserved** — three separate GB columns; cache disks show `—`.

> On import, pick the Prometheus datasource. The Organize transform's column
> names (`host 1`, `Value #Wear`, …) match Grafana's join output for these exact
> 6 queries; if Grafana ever renames duplicate columns differently, adjust the
> Organize transform's hidden/renamed fields in the panel editor.

## Run locally (testing)

```bash
python3 vsan_ssd_status.py \
  --vcenter-password '<pw>' \
  --ssh-key ~/.ssh/id_ed25519 \
  --port 8079 \
  --refresh-hour -1          # -1 = collect immediately, ignore the 09:00 gate

curl -s http://localhost:8079/metrics | grep vsan_ssd_
```

Requires network access to `vcenter-proxy.example.com` (vCenter proxy) and
SSH reachability to the ESXi hosts.

## CLI arguments

| Arg | Default | Description |
|-----|---------|-------------|
| `--vcenter-dcs-url` | `https://vcenter-proxy.example.com/vcenter` | DCS vCenter base URL |
| `--vcenter-foreman-url` | `https://vcenter-proxy.example.com/foreman` | Foreman vCenter base URL |
| `--vcenter-user` | `administrator@vsphere.local` | vCenter username |
| `--vcenter-password` | *(required)* | vCenter password |
| `--ssh-key` | `/root/.ssh/id_ed25519` | SSH private key to reach ESXi |
| `--ssh-user` | `root` | SSH user for ESXi |
| `--port` | `8079` | Metrics port |
| `--refresh-interval` | `86400` | Min seconds between collections |
| `--refresh-hour` | `9` | Hour of day to collect; `-1` = ignore gate |

## Deployment (nabox)

**Network path — important.** nabox itself **cannot** SSH to ESXi directly (an
ACL blocks it). ESXi is reachable only via the **apigw** host
(`JUMPHOST_IP`, `vcenter-proxy`), which has special ACL permission and can reach
every ESXi. So the exporter connects:

```
container (nabox) → apigw (JUMPHOST_IP) → ESXi → esxcli
```

This is configured with `--ssh-proxy-jump root@JUMPHOST_IP` (implemented via
`ProxyCommand`). Verified working end-to-end: nabox's existing
`/root/.ssh/id_ed25519` authenticates both to apigw and from apigw to ESXi — so
**no key needs to be copied**, just mount that one key read-only.

Service is defined in the root `docker-compose.yml` (`vsan-ssd-status-sjc1`,
port 8079):

```yaml
volumes:
  - /root/.ssh/id_ed25519:/root/.ssh/id_ed25519:ro
command: ["python","./vsan_ssd_status.py","--vcenter-user","${VCENTER_USER}","--vcenter-password","${VCENTER_PASSWORD}","--port","8079","--refresh-hour","9","--ssh-proxy-jump","${ESXI_SSH_PROXY}"]
```

These `.env` variables drive it (config is externalized, not hard-coded):

| `.env` var | nabox value | local value |
|------------|-------------|-------------|
| `VCENTER_USER` | `administrator@vsphere.local` | same |
| `VCENTER_PASSWORD` | *(the vCenter password)* | same |
| `ESXI_SSH_PROXY` | `root@JUMPHOST_IP` (apigw jump) | *(empty — local `~/.ssh/config` handles the jump)* |

The scrape job is in `prometheus.yml.template`
(`SJC1-vSAN-SSD` → `localhost:8079`).

> **Same code, two environments.** `--ssh-proxy-jump` is optional (empty =
> direct/local-config). So your laptop runs it with no proxy arg (uses your
> `~/.ssh/config`), while nabox sets `ESXI_SSH_PROXY` to go via apigw — no code
> change needed.

> The container's `openssh-client` (installed via the Dockerfile) is a modern
> OpenSSH, so `ProxyCommand` and connection multiplexing work fine even though
> the nabox host's own ssh is older.

### Adding a new SSD model to the Type lookup

`Type` (RI/MU/WI) is derived from the disk model by `ssd_type()` in
`vsan_ssd_status.py` — a built-in lookup, no external file. If a new disk model
appears it shows `type="unknown"`. To fix: look up the model's endurance class
on the vendor datasheet, add a `model.startswith(...)` branch to `ssd_type()`,
commit, push, and rebuild the image on nabox.

## Version

1.0.0 — initial release.
