####version 1.4.1###
#test PR

from prometheus_client import start_http_server, Summary
import random
import time
import requests
import json
import argparse
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

parser = argparse.ArgumentParser()
parser.add_argument('vrops_host')
parser.add_argument('export_port', type=int)
parser.add_argument('vrops_admin')
parser.add_argument('vrops_admin_password')
args = parser.parse_args()

vrops_admin = args.vrops_admin
vrops_password = args.vrops_admin_password

statKey = [
"summary|total_number_hosts",
"summary|total_number_diskgroups",
"summary|total_number_vms",
"vsan|diskSpace|totalDiskSpace",
"vsan|diskSpace|usedDiskSpace",
"vsan|diskSpace|diskSpaceUsed",          ##used%
"vSAN|Performance|iopsWrite",
"vSAN|Performance|iopsRead",
"vsan|performance|total_iops",
"vsan|performance|throughputWrite",
"vsan|performance|throughputRead",
"vsan|performance|total_throughput",
"vsan|performance|latencyAvgWrite",
"vsan|performance|latencyAvgRead",
"vsan|performance|total_latency",
"vsan|performance|congestion",
"vsan|performance|oio",
"vsan|dedupCompressOverview|usedBefore",
"vsan|dedupCompressOverview|usedAfter",
"vsan|dedupCompressOverview|ratio",
"vsan|dedupCompressOverview|savings",
"vsan|componentLimit|componentLimitUsed",
"vsan|componentLimit|usedComponentLimit",
"vsan|componentLimit|totalComponentLimit",
"summary|total_number_cache_disks",
"summary|total_number_capacity_disks",
"kpi|diskGroupCapacityFree_min",
"kpi|diskGroupWriteBufferFree_min",
"kpi|hostVMKernelPacketDropped_sum",
"kpi|diskGroupErrors_sum",
"kpi|capacityDiskLatency_max",
"kpi|diskGroupCacheLatency_max",
"kpi|diskGroupReadCacheHitRate_min",
"kpi|diskGroupCongestionAbove60_count",
"kpi|diskGroupCongestion_max",
"vsan|resync|bytesLeftToResync",
"vsan|resync|resyncingObjects"
           ]

#################get token#################
url = "https://"+args.vrops_host+"/suite-api/api/auth/token/acquire"
payload = "{\n\"username\" : \""+vrops_admin+"\",\n\"authSource\" : \"Local\",\n\"password\" : \""+vrops_password+"\"\n}"
headers = {
    'Content-Type': "application/json",
    'Accept': "application/json"
    }
response = requests.request("POST", url, data=payload, headers=headers, verify=False)
json_data = json.loads(response.text)
token = json_data['token']

def get_vsan_cluster(): #get_vsan_cluster
    url = "https://" + args.vrops_host + "/suite-api/api/resources?resourceKind=VirtualSANDCCluster"
    payload = {}
    headers = {
        'Authorization': "vRealizeOpsToken " + token,
        'Accept': 'application/json'
    }
    response = requests.request("GET", url, headers=headers, data=payload, verify=False)
    json_data = json.loads(response.text)
    uuid_to_vsanclustername = {}
    vsan_cluster_name_list = []
    vsan_cluster_uuid_list = []
    for x in json_data['resourceList']:
        vsan_cluster_name = x['resourceKey']['name']
        vsan_cluster_uuid = x['identifier']
        uuid_to_vsanclustername[vsan_cluster_uuid] = vsan_cluster_name.replace("vSAN Cluster(", "").replace(")", "")
        vsan_cluster_name_list.append(vsan_cluster_name.replace("vSAN Cluster(", "").replace(")", ""))
        vsan_cluster_uuid_list.append(vsan_cluster_uuid)
    return(uuid_to_vsanclustername,vsan_cluster_uuid_list)

def get_vsan_cluster_properties():  #get_vsan_cluster_properties
    get_vsan_cluster_list = get_vsan_cluster()
    url = "https://"+args.vrops_host+"/suite-api/api/resources/properties"
    querystring = {"resourceId":(get_vsan_cluster_list[1])}
    headers = {
      'Authorization': "vRealizeOpsToken " + token,
      'Accept': 'application/json'
    }

    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    json_data = json.loads(response.text)
    vsan_resync_status_list= []
    properties_to_value = {}
    for resource in json_data['resourcePropertiesList']:
        for x in resource['property']:
            if "name" in x:
                properties_name = x['name']
                properties_to_value[properties_name] = x['value']
        vsancluster_uuid = resource['resourceId']
        clustername = (get_vsan_cluster_list[0])[vsancluster_uuid]
        vsan_resync_status = properties_to_value["vsan|resync|status"]
        if vsan_resync_status == "Not running":
            vsan_resync_status_list.append((clustername,"vsan_resync_status", float(0)))
        elif vsan_resync_status == "Running":
            vsan_resync_status_list.append((clustername,"vsan_resync_status", float(1)))
        else:
            vsan_resync_status_list.append((clustername,"vsan_resync_status", float(2)))
    return(vsan_resync_status_list)

def get_export_metrics():
    get_vsan_cluster_list = get_vsan_cluster()
    exporter_metrics = []
    url = "https://"+args.vrops_host+"/suite-api/api/resources/stats/latest"
    querystring = {"resourceId": [(get_vsan_cluster_list[1])], "statKey": [statKey]}
    headers = {
      'Authorization': "vRealizeOpsToken " + token,
      'Accept': 'application/json'
    }
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    output_data = json.loads(response.text)
    for data in output_data['values']:
        for metric in data['stat-list']['stat']:
            clusteruuid = (data["resourceId"])
            key = (metric['statKey']['key'])
            metrics = (metric['data'])
            vsanclustername = (get_vsan_cluster_list[0])[clusteruuid]
            exporter_metrics.append((str(vsanclustername),key.replace("|", "_").replace(":", "_").replace(" ", "_"), float(metrics[0])))
    return (exporter_metrics+(get_vsan_cluster_properties()))

############Start Web Server
print("Start Web Server")
# Create a metric to track time spent and requests made.
REQUEST_TIME = Summary('request_processing_seconds', 'Time spent processing request')
# Decorate function with metric.
@REQUEST_TIME.time()
def process_request(t):
    """A dummy function that takes some time."""
    time.sleep(t)

from prometheus_client.core import GaugeMetricFamily, REGISTRY
class CustomCollector(object):
    def collect(self):
        datas = get_export_metrics()
        for data in datas:
            c = GaugeMetricFamily((data[1]), '', labels=['vSAN'])
            c.add_metric([data[0]], data[2])
            yield c

REGISTRY.register(CustomCollector())
if __name__ == '__main__':
    # Start up the server to expose the metrics.
    start_http_server(args.export_port)
    # Generate some requests.
    while True:
        process_request(random.random())
