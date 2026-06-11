#!/usr/bin/env python3
"""
vSAN SSD Status Prometheus Exporter
Version 1.0.0

Collects per-disk vSAN SSD health for every ESXi host across two vCenters
(DCS + Foreman) in SJC1 and exposes it for Prometheus.

Why this exporter is different from the other vROps-based exporters in this
repo: SSD wear / SMART / endurance-class (Type) data is NOT available in
vROps or the vCenter REST API. It only exists on the ESXi host itself via
esxcli. So this exporter:

  1. Queries the vCenter REST API (via the vcenter-proxy reverse proxy) to get
     the list of clusters and connected hosts.
  2. SSHes into each ESXi host and runs read-only esxcli commands to read
     SMART wear, vSAN disk health (congestion / space) and device identity.
  3. Maps the disk model to an endurance class (Type: RI / MU / WI) using a
     built-in lookup table (esxcli does not expose this).

Collection is expensive (SSH to ~53 hosts, several minutes), so it runs in a
background thread once per day (at --refresh-hour, default 09:00) and caches
the result. Every Prometheus scrape returns the cached snapshot instantly.

Metric design (info-metric pattern, ideal for Grafana tables):
  vsan_ssd_wear_percent{host,device}              <remaining life %>   (SSD only)
  vsan_ssd_congestion_value{host,device}          <vSAN congestion>
  vsan_ssd_capacity_gb{host,device}               <GB>  (capacity tier only)
  vsan_ssd_used_gb{host,device}                   <GB>  (capacity tier only)
  vsan_ssd_info{host,device,ssd_name,vcenter,cluster,model,type,role,rev} 1
  vsan_ssd_scrape_failed_hosts                    <count>
  vsan_ssd_last_collection_timestamp              <unix epoch>

Grafana table join example:
  vsan_ssd_wear_percent
    * on(host,device)
    group_left(ssd_name,model,type,role,cluster) vsan_ssd_info
"""

from prometheus_client import start_http_server
from prometheus_client.core import GaugeMetricFamily, REGISTRY
import argparse
import concurrent.futures
import json
import re
import subprocess
import threading
import time
import datetime
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --------------------------------------------------------------------------
# CLI arguments
# --------------------------------------------------------------------------
parser = argparse.ArgumentParser(description='vSAN SSD Status Prometheus Exporter')
parser.add_argument('--vcenter-dcs-url',
                    default='https://vcenter-proxy.example.com/vcenter',
                    help='DCS vCenter base URL (reverse proxy)')
parser.add_argument('--vcenter-foreman-url',
                    default='https://vcenter-proxy.example.com/foreman',
                    help='Foreman vCenter base URL (reverse proxy)')
parser.add_argument('--vcenter-user',
                    default='administrator@vsphere.local',
                    help='vCenter username')
parser.add_argument('--vcenter-password',
                    required=True,
                    help='vCenter password')
parser.add_argument('--ssh-key',
                    default='/root/.ssh/id_ed25519',
                    help='SSH private key path used to reach ESXi hosts')
parser.add_argument('--ssh-user',
                    default='root',
                    help='SSH user for ESXi hosts')
parser.add_argument('--ssh-proxy-jump',
                    default='',
                    help='Optional SSH jump/bastion to reach ESXi, e.g. '
                         '"root@JUMPHOST_IP". On nabox, ESXi is only reachable '
                         'via the apigw host, so set this to the apigw jump. '
                         'Implemented via ProxyCommand (works on any OpenSSH '
                         'version). Empty = direct connection (local testing).')
parser.add_argument('--ssh-concurrency',
                    type=int,
                    default=8,
                    help='Number of ESXi hosts to SSH in parallel (default: 8). '
                         'Kept modest because hosts are reached via a ProxyJump '
                         'bastion that rate-limits simultaneous auth; connections '
                         'are multiplexed (ControlMaster) so this is plenty fast.')
parser.add_argument('--port',
                    type=int,
                    default=8079,
                    help='Port to expose metrics (default: 8079)')
parser.add_argument('--refresh-interval',
                    type=int,
                    default=86400,
                    help='Minimum seconds between full collections (default: 86400)')
parser.add_argument('--refresh-hour',
                    type=int,
                    default=9,
                    help='Hour of day (local) to run the daily collection. '
                         'Use -1 to ignore the hour gate (collect immediately, for testing).')
args = parser.parse_args()


# --------------------------------------------------------------------------
# Endurance class (Type) lookup — esxcli does not expose this.
# Derived from manufacturer datasheets (verified June 2026).
#   RI = Read-Intensive, MU = Mixed-Use, WI = Write-Intensive
# --------------------------------------------------------------------------
def ssd_type(model, is_ssd):
    if not is_ssd:
        return 'HDD'
    m = (model or '').upper().replace(' ', '')
    if m.startswith('SSDSC2KB') or m.startswith('INTELSSDSC2KB'):
        return 'RI'   # Intel D3-S4510
    if m.startswith('SSDSC2KG') or m.startswith('INTELSSDSC2KG'):
        return 'MU'   # Intel D3-S4610
    if m.startswith('MZ7LH'):
        return 'RI'   # Samsung PM883
    if m.startswith('MZ7LM'):
        return 'RI'   # Samsung (vendor-confirmed RI)
    if m.startswith('MZ7L3') or m.startswith('SAMSUNGMZ7L3'):
        return 'RI'   # Samsung PM893
    if m.startswith('MZILS'):
        return 'RI'   # Samsung PM1633 (SAS)
    if m.startswith('HFS'):
        return 'RI'   # SK Hynix SE5110
    if m.startswith('KHK6'):
        return 'RI'   # Kioxia HK6-R
    if m.startswith('MTFDDAK'):
        return 'RI'   # Micron 5200
    return 'unknown'


# --------------------------------------------------------------------------
# vCenter REST: get cluster -> host list for both vCenters
# --------------------------------------------------------------------------
def _vc_token(base):
    r = requests.post(f'{base}/api/session',
                      auth=(args.vcenter_user, args.vcenter_password),
                      headers={'Content-Type': 'application/json'},
                      verify=False, timeout=30)
    return r.text.strip().strip('"')


def _vc_get(base, token, path):
    r = requests.get(f'{base}{path}',
                     headers={'vmware-api-session-id': token},
                     verify=False, timeout=30)
    return r.json()


def get_hosts():
    """Return list of (vcenter, cluster_name, host_name) for CONNECTED hosts."""
    result = []
    for vc_name, base in (('DCS', args.vcenter_dcs_url),
                          ('Foreman', args.vcenter_foreman_url)):
        try:
            token = _vc_token(base)
            clusters = _vc_get(base, token, '/api/vcenter/cluster')
            cmap = {c['cluster']: c['name'] for c in clusters}
            for cid, cname in cmap.items():
                hosts = _vc_get(base, token,
                                f'/api/vcenter/host?clusters={cid}')
                for h in hosts:
                    if h.get('connection_state') == 'CONNECTED':
                        result.append((vc_name, cname, h['name']))
        except Exception as e:
            print(f"[get_hosts] {vc_name} failed: {e}", flush=True)
    return result


# --------------------------------------------------------------------------
# SSH esxcli: per-host SSD collection
# --------------------------------------------------------------------------
REMOTE_CMD = r'''
for d in $(esxcli vsan storage list 2>/dev/null | awk '/Device:/{print $2}'); do
  echo "DEV|$d"
  esxcli storage core device list -d $d 2>/dev/null | grep -E 'Model:|Revision:|Is SSD:'
  esxcli storage core device smart get -d $d 2>/dev/null | awk '/Media Wearout Indicator/{print "WEAR|"$4}'
done
echo "===MAP==="
esxcli vsan storage list 2>/dev/null | grep -E 'Device:|VSAN UUID:|Is Capacity Tier:'
echo "===HEALTH==="
esxcli vsan debug disk list 2>/dev/null
'''


# SSH multiplexing: share ONE authenticated connection to the jump host /
# each ESXi host. This is critical when ESXi is reached via a ProxyJump bastion
# (sjc1-sshproxy1): without it, N parallel connections trigger N simultaneous
# auth attempts on the bastion and trip its rate-limit ("Permission denied").
# With ControlMaster, the bastion is authenticated once and reused.
_SSH_MUX_OPTS = [
    '-o', 'ControlMaster=auto',
    '-o', 'ControlPath=/tmp/vsanssd-mux-%r@%h:%p',
    '-o', 'ControlPersist=120',
]


def _ssh_cmd(host, remote):
    cmd = ['ssh', '-o', 'StrictHostKeyChecking=accept-new',
           '-o', 'ConnectTimeout=20', '-o', 'BatchMode=yes',
           '-i', args.ssh_key]
    if args.ssh_proxy_jump:
        # Reach ESXi through the apigw jump host via ProxyCommand (works on any
        # OpenSSH version, unlike -J which needs 7.3+). The same key is used for
        # both the jump hop and the ESXi hop.
        proxy = (f'ssh -i {args.ssh_key} -o StrictHostKeyChecking=accept-new '
                 f'-o BatchMode=yes -W %h:%p {args.ssh_proxy_jump}')
        cmd += ['-o', f'ProxyCommand={proxy}']
    cmd += _SSH_MUX_OPTS
    cmd += [f'{args.ssh_user}@{host}', remote]
    return cmd


def warmup_proxy(hosts):
    """Open one connection serially before the parallel pool, so the bastion's
    master connection is established once (single auth) and then shared."""
    if not hosts:
        return
    _, _, first = hosts[0]
    try:
        subprocess.run(_ssh_cmd(first, 'true'),
                       capture_output=True, text=True, timeout=40)
        print(f'[collect] proxy warmup via {first} ok', flush=True)
    except Exception as e:
        print(f'[collect] proxy warmup failed: {e}', flush=True)


def collect_host_ssd(host):
    """SSH one host; return list of per-disk dicts. Raises on SSH failure."""
    p = subprocess.run(_ssh_cmd(host, REMOTE_CMD),
                       capture_output=True, text=True, timeout=90)
    if p.returncode != 0 or '===HEALTH===' not in p.stdout:
        raise RuntimeError(f'ssh rc={p.returncode}')
    return _parse_host_output(p.stdout)


def _parse_host_output(out):
    dev_block, rest = out.split('===MAP===', 1)
    map_block, health_block = (rest.split('===HEALTH===') + [''])[:2]

    # --- DEV block: model / revision / is_ssd / wear per device ---
    dev_info = {}
    cur = None
    for line in dev_block.splitlines():
        s = line.strip()
        m = re.match(r'DEV\|(\S+)', s)
        if m:
            cur = m.group(1)
            dev_info[cur] = {'model': '', 'rev': '', 'is_ssd': False, 'wear': None}
            continue
        if not cur:
            continue
        m = re.match(r'Model:\s*(.*)', s)
        if m:
            dev_info[cur]['model'] = m.group(1).strip()
        m = re.match(r'Revision:\s*(.*)', s)
        if m:
            dev_info[cur]['rev'] = m.group(1).strip()
        m = re.match(r'Is SSD:\s*(\w+)', s)
        if m:
            dev_info[cur]['is_ssd'] = (m.group(1) == 'true')
        m = re.match(r'WEAR\|(\d+)', s)
        if m:
            dev_info[cur]['wear'] = int(m.group(1))

    # --- MAP block: device <-> vSAN UUID, tier ---
    uuid2dev = {}
    dev_tier = {}
    cur = None
    for line in map_block.splitlines():
        s = line.strip()
        m = re.match(r'Device:\s*(\S+)', s)
        if m:
            cur = m.group(1)
            continue
        m = re.match(r'VSAN UUID:\s*(\S+)', s)
        if m and cur:
            uuid2dev[m.group(1)] = cur
        m = re.match(r'Is Capacity Tier:\s*(\w+)', s)
        if m and cur:
            dev_tier[cur] = 'capacity' if m.group(1) == 'true' else 'cache'

    # --- HEALTH block: congestion + space per UUID ---
    health = {}
    cur_uuid = None
    section = None
    for line in health_block.splitlines():
        s = line.strip()
        m = re.match(r'UUID:\s*(\S+)', s)
        if m:
            cur_uuid = m.group(1)
            health[cur_uuid] = {'cong_val': None, 'cap': None, 'used': None, 'reserved': None}
            section = None
            continue
        if not cur_uuid:
            continue
        if s.startswith('Congestion Health:'):
            section = 'cong'
            continue
        if s.startswith('Space Health:'):
            section = 'space'
            continue
        if s.startswith(('Overall Health', 'Metadata Health', 'Operational Health')):
            section = None
            continue
        m = re.match(r'Congestion Value:\s*(\d+)', s)
        if m:
            health[cur_uuid]['cong_val'] = int(m.group(1))
        if section == 'space':
            m = re.match(r'Capacity:\s*([\d.]+)', s)
            if m:
                health[cur_uuid]['cap'] = float(m.group(1))
            m = re.match(r'Used:\s*([\d.]+)', s)
            if m:
                health[cur_uuid]['used'] = float(m.group(1))
            m = re.match(r'Reserved:\s*([\d.]+)', s)
            if m:
                health[cur_uuid]['reserved'] = float(m.group(1))

    # --- combine per device ---
    dev2uuid = {v: k for k, v in uuid2dev.items()}
    disks = []
    for dev, info in dev_info.items():
        u = dev2uuid.get(dev)
        h = health.get(u, {})
        disks.append({
            'device': dev,
            'model': info['model'],
            'rev': info['rev'],
            'is_ssd': info['is_ssd'],
            'wear': info['wear'],
            'role': dev_tier.get(dev, 'unknown'),
            'type': ssd_type(info['model'], info['is_ssd']),
            'cong_val': h.get('cong_val'),
            'cap': h.get('cap'),
            'used': h.get('used'),
            'reserved': h.get('reserved'),
        })
    return disks


# --------------------------------------------------------------------------
# Background collection with daily schedule + cache
# --------------------------------------------------------------------------
_cache = {'disks': [], 'failed_hosts': 0, 'ts': 0.0}
_cache_lock = threading.Lock()


def _collect_one(entry):
    """Worker: SSH one host, tag each disk with vcenter/cluster/host.
    Returns (disks_list, failed_host_or_None)."""
    vc_name, cluster, host = entry
    try:
        disks = collect_host_ssd(host)
    except Exception as e:
        print(f'[collect] FAIL {host}: {e}', flush=True)
        return ([], host)
    for d in disks:
        d['vcenter'] = vc_name
        d['cluster'] = cluster
        d['host'] = host
    return (disks, None)


def _full_collection():
    print('[collect] starting full collection...', flush=True)
    started = time.time()
    hosts = get_hosts()
    print(f'[collect] {len(hosts)} CONNECTED hosts from vCenter', flush=True)
    all_disks = []
    failed = 0
    # Warm up ONE shared connection to the bastion first, then run the pool.
    # Parallel SSH cuts the run from ~30 min (sequential) to ~1-2 min.
    # Concurrency is kept modest (default 8) and connections are multiplexed
    # so the ProxyJump bastion is not overwhelmed by simultaneous auth.
    warmup_proxy(hosts)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.ssh_concurrency) as ex:
        for disks, failed_host in ex.map(_collect_one, hosts):
            all_disks.extend(disks)
            if failed_host:
                failed += 1
    with _cache_lock:
        _cache['disks'] = all_disks
        _cache['failed_hosts'] = failed
        _cache['ts'] = time.time()
    print(f'[collect] done: {len(all_disks)} disks, {failed} failed hosts, '
          f'{time.time() - started:.0f}s', flush=True)


def _scheduler_loop():
    """Run a full collection once on startup, then once per day at refresh-hour."""
    # Initial collection on startup so /metrics has data quickly.
    _full_collection()
    while True:
        with _cache_lock:
            last_ts = _cache['ts']
        now = time.time()
        due_by_interval = (now - last_ts) >= args.refresh_interval
        hour_ok = (args.refresh_hour < 0 or
                   datetime.datetime.now().hour == args.refresh_hour)
        if due_by_interval and hour_ok:
            _full_collection()
        time.sleep(60)


# --------------------------------------------------------------------------
# Prometheus collector — reads the cache, never blocks on SSH
# --------------------------------------------------------------------------
class VsanSsdCollector:
    def collect(self):
        with _cache_lock:
            disks = list(_cache['disks'])
            failed = _cache['failed_hosts']
            ts = _cache['ts']

        wear = GaugeMetricFamily(
            'vsan_ssd_wear_percent',
            'SSD remaining life percent (SMART Media Wearout Indicator)',
            labels=['host', 'device'])
        cong = GaugeMetricFamily(
            'vsan_ssd_congestion_value',
            'vSAN disk congestion value (0 = none)',
            labels=['host', 'device'])
        cap = GaugeMetricFamily(
            'vsan_ssd_capacity_gb',
            'vSAN capacity-tier disk total capacity in GB',
            labels=['host', 'device'])
        used = GaugeMetricFamily(
            'vsan_ssd_used_gb',
            'vSAN capacity-tier disk used capacity in GB',
            labels=['host', 'device'])
        reserved = GaugeMetricFamily(
            'vsan_ssd_reserved_gb',
            'vSAN capacity-tier disk reserved capacity in GB',
            labels=['host', 'device'])
        info = GaugeMetricFamily(
            'vsan_ssd_info',
            'vSAN SSD descriptive labels (value always 1)',
            labels=['host', 'device', 'ssd_name', 'vcenter', 'cluster',
                    'model', 'type', 'role', 'rev'])

        for d in disks:
            host = d['host']
            dev = d['device']
            ssd_name = f"{host} / {dev}"
            info.add_metric(
                [host, dev, ssd_name, d['vcenter'], d['cluster'],
                 d['model'] or 'unknown', d['type'], d['role'], d['rev'] or 'unknown'],
                1)
            if d['wear'] is not None:
                wear.add_metric([host, dev], d['wear'])
            if d['cong_val'] is not None:
                cong.add_metric([host, dev], d['cong_val'])
            if d['cap'] is not None:
                cap.add_metric([host, dev], d['cap'])
            if d['used'] is not None:
                used.add_metric([host, dev], d['used'])
            if d.get('reserved') is not None:
                reserved.add_metric([host, dev], d['reserved'])

        yield info
        yield wear
        yield cong
        yield cap
        yield used
        yield reserved

        failed_m = GaugeMetricFamily(
            'vsan_ssd_scrape_failed_hosts',
            'Number of hosts that failed SSH collection in the last run')
        failed_m.add_metric([], failed)
        yield failed_m

        ts_m = GaugeMetricFamily(
            'vsan_ssd_last_collection_timestamp',
            'Unix timestamp of the last successful full collection')
        ts_m.add_metric([], ts)
        yield ts_m


def main():
    print(f'Starting vSAN SSD Status Exporter on port {args.port}', flush=True)
    print(f'refresh-interval={args.refresh_interval}s refresh-hour={args.refresh_hour}',
          flush=True)
    REGISTRY.register(VsanSsdCollector())
    start_http_server(args.port)
    print(f'Metrics at http://0.0.0.0:{args.port}/metrics', flush=True)
    t = threading.Thread(target=_scheduler_loop, daemon=True)
    t.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print('\nShutting down...', flush=True)


if __name__ == '__main__':
    main()
