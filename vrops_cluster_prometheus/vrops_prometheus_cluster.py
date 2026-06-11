###Version 1.1###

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
"cpu|capacity_usagepct_average",
"mem|usage_average",
"disk|totalLatency_average",
"disk|totalReadLatency_average",
"disk|totalWriteLatency_average",
"disk|commandsAveraged_average",
"disk|numberReadAveraged_average",
"disk|numberWriteAveraged_average",
"disk|usage_average",
"disk|read_average",
"disk|write_average",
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

def get_cluster(): #get_cluster
    url = "https://"+args.vrops_host+"/suite-api/api/resources"
    headers = {
      'Authorization': "vRealizeOpsToken "+ token,
      'Accept': 'application/json'
    }
    querystring = {"resourceKind": "ClusterComputeResource"}
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    json_data = json.loads(response.text)
    uuid_to_clustername = {}
    cluster_resource_name_list = []
    cluster_resource_uuid_list = []
    for resource in json_data['resourceList']:
        for x in resource['resourceStatusStates']:
            if "resourceStatus" in x:
                esxi_living_status = x['resourceStatus']
                if esxi_living_status == "DATA_RECEIVING":
                     cluster_resource_name = resource['resourceKey']['name']
                     cluster_resource_uuid = resource['identifier']
                     uuid_to_clustername[cluster_resource_uuid] = cluster_resource_name
                     cluster_resource_name_list.append(cluster_resource_name)
                     cluster_resource_uuid_list.append(cluster_resource_uuid)
    return(uuid_to_clustername,cluster_resource_uuid_list)

def get_vrops_metrics():
    get_cluster_list = get_cluster()
    url = "https://"+args.vrops_host+ "/suite-api/api/resources/stats/latest"
    querystring = {"resourceId":[(get_cluster_list[1])],"statKey":[statKey],"":""}
    headers = {
        'Authorization': "vRealizeOpsToken "+ token,
        'Accept': "application/json",
        }
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    output_data = json.loads(response.text)
    metrics_data = []
    for data in output_data['values']:
        for metric in data['stat-list']['stat']:
            clusteruuid = (data["resourceId"])
            key = (metric['statKey']['key'])
            metrics = (metric['data'])
            clustername = (get_cluster_list[0])[clusteruuid]
            metrics_data.append((clustername, key.replace("|", "_").replace(":", "_").replace(" ", "_"), float(metrics[0])))
    return (metrics_data)

#################Start Web Server#################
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
        datas = get_vrops_metrics()
        for data in datas:
            c = GaugeMetricFamily((data[1]), '', labels=['Cluster'])
            c.add_metric([data[0]], data[2])
            yield c

REGISTRY.register(CustomCollector())

if __name__ == '__main__':
    # Start up the server to expose the metrics.
    start_http_server(args.export_port)
    # Generate some requests.
    while True:
        process_request(random.random())
