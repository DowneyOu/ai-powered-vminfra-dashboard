#!/usr/bin/env python3
"""
ServiceCatalog Prometheus Exporter
Version 1.0.0

This exporter fetches VM data from Zion API and exposes metrics for Prometheus.
Metrics are grouped by serviceContactTeam and location (DC).
"""

from prometheus_client import start_http_server
from prometheus_client.core import GaugeMetricFamily, REGISTRY
import requests
import json
import argparse
import time
import urllib3
from collections import defaultdict, Counter

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# test line for git pr workflows
# Configuration: Command-line argument parsing
# This exporter supports custom API URL, authentication token, and port configuration
# Parse command line arguments
parser = argparse.ArgumentParser(description='ServiceCatalog Prometheus Exporter')
parser.add_argument('--api-url',
                    default='https://inventory-api.example.com/rest/host/v2',
                    help='Zion API URL (default: https://inventory-api.example.com/rest/host/v2)')
parser.add_argument('--token',
                    required=True,
                    help='Zion API authentication token')
parser.add_argument('--port',
                    type=int,
                    default=9100,
                    help='Port to expose metrics (default: 9100)')
parser.add_argument('--refresh-interval',
                    type=int,
                    default=86400,
                    help='Data refresh interval in seconds (default: 86400)')
args = parser.parse_args()

# Global cache for VM data
vm_data_cache = []
last_fetch_time = 0

def fetch_vm_data():
    """
    Fetch VM data from Zion API
    Returns list of VM dictionaries
    """
    global vm_data_cache, last_fetch_time

    current_time = time.time()

    # Return cached data if still fresh
    if vm_data_cache and (current_time - last_fetch_time) < args.refresh_interval:
        return vm_data_cache

    print(f"Fetching VM data from Zion API...")

    try:
        headers = {
            'X-ZION-TOKEN': args.token,
            'Accept': 'application/json'
        }

        # Fetch all Active VMs
        params = {
            'type': 'VM',
            'limit': 0  # Get all VMs
        }

        response = requests.get(
            args.api_url,
            headers=headers,
            params=params,
            verify=False,
            timeout=120
        )

        if response.status_code == 200:
            json_data = response.json()
            vm_data_cache = json_data.get('data', [])
            last_fetch_time = current_time
            print(f"Successfully fetched {len(vm_data_cache)} VMs")
            return vm_data_cache
        else:
            print(f"Error fetching data: HTTP {response.status_code}")
            return vm_data_cache  # Return old cache if available

    except Exception as e:
        print(f"Exception while fetching data: {e}")
        return vm_data_cache  # Return old cache if available


def process_vm_data(vm_list):
    """
    Process VM data and aggregate by serviceContactTeam and location

    Returns dictionary with structure:
    {
        'team_name': {
            'SJC1': {'vm_count': X, 'cpu': Y, 'ram_gb': Z, 'disk_gb': A, 'power_on': B, 'power_off': C},
            'MUC1': {...},
            'total_power_on': X,
            'total_power_off': Y,
            'primary_owner': 'most_common_primary',
            'secondary_owner': 'most_common_secondary'
        }
    }
    """
    # Only process Active VMs from SJC1 and MUC1
    active_vms = [vm for vm in vm_list
                  if vm.get('status') == 'Active'
                  and vm.get('location') in ['SJC1', 'MUC1']]

    # Initialize aggregation structure
    aggregated_data = defaultdict(lambda: defaultdict(lambda: {
        'vm_count': 0,
        'cpu': 0,
        'ram_gb': 0,
        'disk_gb': 0,
        'power_on': 0,
        'power_off': 0
    }))

    # Track owner information per team
    team_primary_owners = defaultdict(list)
    team_secondary_owners = defaultdict(list)

    # Supported locations (data centers) - Only SJC1 and MUC1
    supported_locations = ['SJC1', 'MUC1']

    for vm in active_vms:
        team = vm.get('serviceContactTeam')

        # Skip VMs without team assignment
        if not team or team == '':
            continue

        # Sanitize team name for Prometheus (replace spaces and special chars)
        team_sanitized = team.replace(' ', '_').replace('-', '_').replace('/', '_')

        location = vm.get('location', 'Unknown')
        power_state = vm.get('powerState', 'unknown')

        # Get resource values (handle None/null values)
        cpu = vm.get('cpuNum') or 0
        ram_mb = vm.get('ramMB') or 0
        hdd_mb = vm.get('hddMB') or 0

        # Convert to GB
        ram_gb = int(ram_mb / 1024)
        disk_gb = int(hdd_mb / 1024)

        # Track owner information
        primary_contact = vm.get('primaryEscalationContact')
        secondary_contact = vm.get('secondaryEscalationContact')

        # primaryEscalationContact and secondaryEscalationContact are arrays
        if primary_contact and len(primary_contact) > 0:
            team_primary_owners[team_sanitized].append(primary_contact[0])
        if secondary_contact and len(secondary_contact) > 0:
            team_secondary_owners[team_sanitized].append(secondary_contact[0])

        # Aggregate by location
        if location in supported_locations:
            aggregated_data[team_sanitized][location]['vm_count'] += 1
            aggregated_data[team_sanitized][location]['cpu'] += cpu
            aggregated_data[team_sanitized][location]['ram_gb'] += ram_gb
            aggregated_data[team_sanitized][location]['disk_gb'] += disk_gb

            if power_state == 'poweredOn':
                aggregated_data[team_sanitized][location]['power_on'] += 1
            elif power_state == 'poweredOff':
                aggregated_data[team_sanitized][location]['power_off'] += 1

        # Track total power state per team
        if power_state == 'poweredOn':
            aggregated_data[team_sanitized]['total_power_on'] = \
                aggregated_data[team_sanitized].get('total_power_on', 0) + 1
        elif power_state == 'poweredOff':
            aggregated_data[team_sanitized]['total_power_off'] = \
                aggregated_data[team_sanitized].get('total_power_off', 0) + 1

    # Find the most common owner for each team
    for team in aggregated_data:
        # Find most common primary owner
        if team in team_primary_owners and team_primary_owners[team]:
            primary_counter = Counter(team_primary_owners[team])
            most_common_primary = primary_counter.most_common(1)[0][0]
            aggregated_data[team]['primary_owner'] = most_common_primary
        else:
            aggregated_data[team]['primary_owner'] = 'Unknown'

        # Find most common secondary owner
        if team in team_secondary_owners and team_secondary_owners[team]:
            secondary_counter = Counter(team_secondary_owners[team])
            most_common_secondary = secondary_counter.most_common(1)[0][0]
            aggregated_data[team]['secondary_owner'] = most_common_secondary
        else:
            aggregated_data[team]['secondary_owner'] = 'Unknown'

    # Ensure all teams have all locations (even if zero)
    for team in aggregated_data:
        for loc in supported_locations:
            if loc not in aggregated_data[team]:
                aggregated_data[team][loc] = {
                    'vm_count': 0,
                    'cpu': 0,
                    'ram_gb': 0,
                    'disk_gb': 0,
                    'power_on': 0,
                    'power_off': 0
                }

    return dict(aggregated_data)


class ServiceCatalogCollector:
    """
    Custom Prometheus collector for ServiceCatalog metrics
    """

    def collect(self):
        """
        Collect metrics and yield them to Prometheus
        """
        # Fetch and process VM data
        vm_list = fetch_vm_data()
        aggregated = process_vm_data(vm_list)

        # Define supported locations - Only SJC1 and MUC1
        locations = ['SJC1', 'MUC1']

        # Create metrics
        vm_qty = GaugeMetricFamily(
            'service_vm_count',
            'Number of VMs per service team and datacenter',
            labels=['ServiceName', 'DC', 'PrimaryOwner', 'SecondaryOwner']
        )

        sum_cpu = GaugeMetricFamily(
            'service_cpu_cores_total',
            'Total CPU cores per service team and datacenter',
            labels=['ServiceName', 'DC', 'PrimaryOwner', 'SecondaryOwner']
        )

        sum_ram = GaugeMetricFamily(
            'service_ram_gb_total',
            'Total RAM in GB per service team and datacenter',
            labels=['ServiceName', 'DC', 'PrimaryOwner', 'SecondaryOwner']
        )

        sum_disk = GaugeMetricFamily(
            'service_disk_gb_total',
            'Total disk space in GB per service team and datacenter',
            labels=['ServiceName', 'DC', 'PrimaryOwner', 'SecondaryOwner']
        )

        sum_power_on = GaugeMetricFamily(
            'service_vms_powered_on',
            'Total number of powered-on VMs per service team',
            labels=['ServiceName', 'PrimaryOwner', 'SecondaryOwner']
        )

        sum_power_off = GaugeMetricFamily(
            'service_vms_powered_off',
            'Total number of powered-off VMs per service team',
            labels=['ServiceName', 'PrimaryOwner', 'SecondaryOwner']
        )

        # Add metrics for each team and location
        for team, data in sorted(aggregated.items()):
            # Get owner information for this team
            primary_owner = data.get('primary_owner', 'Unknown')
            secondary_owner = data.get('secondary_owner', 'Unknown')

            # Per-location metrics
            for loc in locations:
                loc_data = data.get(loc, {
                    'vm_count': 0,
                    'cpu': 0,
                    'ram_gb': 0,
                    'disk_gb': 0
                })

                vm_qty.add_metric([team, loc, primary_owner, secondary_owner], loc_data['vm_count'])
                sum_cpu.add_metric([team, loc, primary_owner, secondary_owner], loc_data['cpu'])
                sum_ram.add_metric([team, loc, primary_owner, secondary_owner], loc_data['ram_gb'])
                sum_disk.add_metric([team, loc, primary_owner, secondary_owner], loc_data['disk_gb'])

            # Total power state metrics (no DC label)
            sum_power_on.add_metric([team, primary_owner, secondary_owner], data.get('total_power_on', 0))
            sum_power_off.add_metric([team, primary_owner, secondary_owner], data.get('total_power_off', 0))

        # Yield all metrics
        yield vm_qty
        yield sum_cpu
        yield sum_ram
        yield sum_disk
        yield sum_power_on
        yield sum_power_off


def main():
    """
    Main function to start the Prometheus exporter
    """
    print(f"Starting ServiceCatalog Prometheus Exporter on port {args.port}")
    print(f"API URL: {args.api_url}")
    print(f"Refresh interval: {args.refresh_interval} seconds")

    # Register the custom collector
    REGISTRY.register(ServiceCatalogCollector())

    # Start HTTP server
    start_http_server(args.port)

    print(f"Exporter started. Metrics available at http://localhost:{args.port}/metrics")

    # Keep the server running
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down exporter...")


if __name__ == '__main__':
    main()
