# AI-Powered VMware Dashboard

A monitoring stack for VMware infrastructure across multiple data centers (SJC1 and MUC1), built with Prometheus, Grafana, and custom Python exporters. Metrics are collected from vRealize Operations (vROps) and pushed to Grafana Cloud for visualization.

## Architecture

```
VMware vROps (SJC1 / MUC1)
        │
        ▼
┌─────────────────────────────────────────────┐
│              nabox (localhost)            │
│                                             │
│  Python Exporters (Docker containers)       │
│  ├── ESXi Exporter   × 2  (MUC1, SJC1)     │
│  ├── vSAN Exporter   × 2  (MUC1, SJC1)     │
│  ├── Cluster Exporter × 2 (MUC1, SJC1)     │
│  ├── PDU Exporter    × 2  (MUC1, SJC1)     │
│  └── ServiceCatalog Exporter × 1           │
│                                             │
│  Prometheus  ──remote_write──►  Grafana Cloud│
│  Grafana     ◄── nginx (HTTPS) ◄── browser  │
│  Alertmanager                               │
│  Dozzle (log viewer)                        │
└─────────────────────────────────────────────┘
```

## Services

### Prometheus Exporters

| Container | Port | Description |
|-----------|------|-------------|
| `prometheus-exporter-muc1` | 8000 | ESXi host metrics — MUC1 vROps |
| `prometheus-exporter-sjc1` | 8001 | ESXi host metrics — SJC1 vROps |
| `prometheus-vsan-exporter-muc1` | 8078 | vSAN cluster metrics — MUC1 |
| `prometheus-vsan-exporter-sjdc` | 8075 | vSAN cluster metrics — SJC1 |
| `prometheus-cluster-exporter-muc1` | 8062 | VMware cluster metrics — MUC1 |
| `prometheus-cluster-exporter-sjc1` | 8060 | VMware cluster metrics — SJC1 |
| `pdu_watts_collect-muc1` | 8012 | PDU power (watts) via NetPRTG — MUC1 |
| `pdu_watts_collect-sjc1` | 8011 | PDU power (watts) via NetPRTG — SJC1 |
| `servicecatalog-exporter` | 8090 | VM inventory metrics from Zion API |

### Infrastructure

| Container | Port | Description |
|-----------|------|-------------|
| `prometheus-server` | 9090 | Metrics collection, storage (3 years retention), remote write to Grafana Cloud |
| `alertmanager` | 9093 | Alert routing via email |
| `grafana` | — | Dashboards (served via nginx HTTPS) |
| `nginx` | 443 | HTTPS reverse proxy for Grafana (`grafana.example.com`) |
| `dozzle` | 8080 | Docker container log viewer |

### Metrics Collected

**ESXi Exporter** (`vrops_prometheus.py` v1.4)
- CPU capacity usage and contention
- Memory usage, balloon, contention, swap rate
- Network packet drop rate
- vMotion count, VM count, uptime

**vSAN Exporter** (`vsan_prometheus.py` v1.4.1)
- Disk space (total / used / usage %)
- IOPS (read / write / total)
- Throughput (read / write / total)
- Latency (read / write / average)
- Congestion and outstanding I/O

**Cluster Exporter** (`vrops_prometheus_cluster.py` v1.1)
- CPU usage average
- Memory usage average
- Disk latency (total / read / write)
- Disk IOPS and throughput

**PDU Exporter** (`pdu_watts_collect.py` v1.0)
- Per-PDU power consumption in watts (via NetPRTG API)

**ServiceCatalog Exporter** (`servicecatalog.py` v1.0.0)
- VM inventory grouped by service contact team and data center location (from Zion API)
- Refreshed every 24 hours

## Repository Structure

```
.
├── docker-compose.yml              # Full stack definition
├── prometheus.yml.template         # Prometheus config template (Grafana Cloud credentials use ${VAR})
├── prometheus.rules.yml            # Alerting rules (ExporterDown)
├── alertmanager.yml                # Alertmanager email routing config
├── .env.example                    # Required environment variable keys (no values)
├── nginx/
│   └── nginx.conf                  # HTTPS reverse proxy config
├── vrops_prometheus/
│   └── vrops_prometheus.py         # ESXi metrics exporter
├── vsan_prometheus/
│   └── vsan_prometheus.py          # vSAN metrics exporter
├── vrops_cluster_prometheus/
│   └── vrops_prometheus_cluster.py # Cluster metrics exporter
├── pdu_watts_collect/
│   └── pdu_watts_collect.py        # PDU power exporter (NetPRTG)
└── servicecatalog/
    └── servicecatalog.py           # VM inventory exporter (Zion API)
```

## Deployment

### Prerequisites

- Docker and Docker Compose installed on the host
- External Docker volumes already created:
  ```bash
  docker volume create prometheus-data
  docker volume create alertmanager-data
  docker volume create grafana-data
  ```
- Docker images built (custom Python exporters):
  ```bash
  ./build-images.sh
  ```

### First-Time Setup

**1. Create `.env` from the example file**
```bash
cp .env.example .env
vi .env    # fill in all values
chmod 600 .env
```

**2. Generate `prometheus.yml`**

Prometheus does not support environment variable substitution natively.
The Grafana Cloud credentials must be injected via `envsubst` before starting the stack:

```bash
set -a && source .env && set +a
envsubst < prometheus.yml.template > prometheus.yml
```

**3. Start the stack**
```bash
cd /prometheus/dcs_vrops
docker-compose up -d
```

**4. Verify all services are running**
```bash
docker-compose ps
```

### Routine Restart (no config changes)

```bash
cd /prometheus/dcs_vrops
docker-compose up -d
```

### After Updating Grafana Cloud Token

```bash
# 1. Update GRAFANA_CLOUD_PASSWORD in .env
vi .env

# 2. Regenerate prometheus.yml
set -a && source .env && set +a
envsubst < prometheus.yml.template > prometheus.yml

# 3. Reload Prometheus config (no full restart needed)
docker-compose kill -s SIGHUP prometheus-server
```

> All other services (vROps, PDU, Grafana, etc.) pick up `.env` changes automatically on `docker-compose up -d`.

## Secrets Management

All sensitive credentials are stored in `.env` (not tracked by git).

| Variable | Description |
|----------|-------------|
| `VROPS_ADMIN_PASSWORD` | vROps admin password (shared across MUC1 and SJC1) |
| `PDU_SJC1_TOKEN` | NetPRTG API token — SJC1 |
| `PDU_SJC1_DEVICE_ID` | NetPRTG device group ID — SJC1 |
| `PDU_MUC1_TOKEN` | NetPRTG API token — MUC1 |
| `PDU_MUC1_DEVICE_ID` | NetPRTG device group ID — MUC1 |
| `DOZZLE_KEY` | Dozzle auth key |
| `DOZZLE_USERNAME` | Dozzle login username |
| `DOZZLE_PASSWORD` | Dozzle login password |
| `SERVICECATALOG_TOKEN` | Zion API JWT token (expires periodically — must rotate) |
| `GF_SECURITY_ADMIN_PASSWORD` | Grafana admin password |
| `GRAFANA_CLOUD_USERNAME` | Grafana Cloud remote write username |
| `GRAFANA_CLOUD_PASSWORD` | Grafana Cloud remote write API key |

> `prometheus.yml` is also excluded from git — it contains the rendered credentials and is regenerated locally via `envsubst`.

## Git Workflow

This repo is synced across three locations: **nabox VM**, **GitHub**, and **local machine**.
GitHub is the single source of truth. Never sync nabox and local directly.

```
local machine  ──push/pull──►  GitHub  ◄──push/pull──  nabox VM
```

**Pushing changes:**
```bash
git add <files>
git commit -m "description"
git push origin main        # personal repo
git push team main          # team repo (trendai-ameait)
```

**Pulling updates on nabox:**
```bash
cd /prometheus/dcs_vrops
git pull
docker-compose up -d    # only if docker-compose.yml changed
```

> `.env`, `prometheus.yml`, and `ssl/` are not tracked by git. Sync `.env` manually via `scp` if needed.

## Alerting

An alert fires when any exporter is unreachable for more than 5 minutes (`ExporterDown` rule in `prometheus.rules.yml`). Alerts are routed through Alertmanager (`alertmanager.yml`) via email.

## Maintainer

Downey Ou
