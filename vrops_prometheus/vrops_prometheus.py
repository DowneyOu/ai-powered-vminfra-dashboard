###Version 1.4###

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

#################get token#################
vrops_admin = args.vrops_admin
vrops_password = args.vrops_admin_password

statKey = [
           "summary|number_vmotion",
           "mem|vmmemctl_average",
           "mem|host_usagePct",
           "cpu|capacity_contentionPct",
           "cpu|capacity_usagepct_average",
           "mem|host_contentionPct",
           "mem|swapinRate_average",
           "mem|swapoutRate_average",
           "net:Aggregate of all instances|droppedPct",
           "sys|uptime_latest",
           "summary|total_number_vms"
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

def get_esxi_name_uuid():   #get_esxi_name_uuid
    uuid_to_esxiname = {}
    esxiuuid_list = []
    url = "https://"+args.vrops_host+ "/suite-api/api/resources"
    querystring = {"resourceKind": "HostSystem"}
    headers = {
        'Authorization': "vRealizeOpsToken " + token,
        'Accept': "application/json",
    }
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    json_data = json.loads(response.text)

    for resource in json_data['resourceList']:
        for x in resource['resourceStatusStates']:
            if "resourceStatus" in x:
                esxi_living_status = x['resourceStatus']
                if esxi_living_status == "DATA_RECEIVING" or "UNKNOWN":
                     esxi_name = resource['resourceKey']['name']
                     esxi_uuid = resource['identifier']
                     uuid_to_esxiname[esxi_uuid] = esxi_name
                     esxiuuid_list.append((esxi_uuid))
    return(uuid_to_esxiname,esxiuuid_list )


def get_esxi_properties():  #get_esxi_properties
    get_esxi_name_uuid_list = get_esxi_name_uuid()
    url = "https://" + args.vrops_host + "/suite-api/api/resources/properties"
    querystring = {"resourceId":(get_esxi_name_uuid_list[1])}
    headers = {
        'Authorization': "vRealizeOpsToken "+ token,
        'Accept': 'application/json'
    }
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    json_data = json.loads(response.text)

    #######get_esxi_parentCluster
    esxi_to_parent_cluster = {}
    properties_to_value = {}
    esxi_version_list = []
    esxi_hardware_mode_list = []
    esxi_connectiontate_list = []
    for resource in json_data['resourcePropertiesList']:
        for x in resource['property']:
            if "name" in x:
                properties_name = x['name']
                properties_to_value[properties_name] = x['value']
        esxiuuid = resource['resourceId']
        parent_cluster = ('standalone' if properties_to_value["summary|parentCluster"] is '' else properties_to_value["summary|parentCluster"])
        esxiname = (get_esxi_name_uuid_list[0])[esxiuuid]
        esxi_to_parent_cluster[esxiname] = parent_cluster
        #####get_esxi_version
        esxi_version_metrics = properties_to_value["summary|version"]
        clustername = esxi_to_parent_cluster[(get_esxi_name_uuid_list[0])[esxiuuid]]
        esxi_version = esxi_version_metrics[0:3]
        esxi_version_list.append(((clustername +'@'+(get_esxi_name_uuid_list[0])[esxiuuid]), "summary_version", float(esxi_version)))
        #####get_esxi_hareware_spec
        esxi_hardware_model_metrics = properties_to_value["hardware|vendorModel"]
        if esxi_hardware_model_metrics == "Dell Inc. PowerEdge R620":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(1)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R630":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(2)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R640":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(3)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R720xd":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(4)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R730xd":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(5)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R740xd":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(6)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R650":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(7)))
        elif esxi_hardware_model_metrics == "Dell Inc. PowerEdge R750xd":
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(8)))
        else:
            esxi_hardware_mode_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "hardware_vendorModel", float(0)))
        ####check_esxi_connection
        esxi_connectiontate_metrics = properties_to_value["runtime|connectionState"]
        if esxi_connectiontate_metrics == "connected":
            esxi_connectiontate_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "runtime_connectionState", float(0)))
        else:
            esxi_connectiontate_list.append(((clustername + '@' + (get_esxi_name_uuid_list[0])[esxiuuid]), "runtime_connectionState", float(1)))
    return(esxi_version_list+esxi_hardware_mode_list+esxi_connectiontate_list)

def get_vrops_metrics():
    get_esxi_name_uuid_list = get_esxi_name_uuid()
    url = "https://" + args.vrops_host + "/suite-api/api/resources/properties"
    querystring = {"resourceId":(get_esxi_name_uuid_list[1])}
    headers = {
        'Authorization': "vRealizeOpsToken " + token,
        'Accept': 'application/json'
    }
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    json_data = json.loads(response.text)

    #######get_esxi_parentCluster
    esxi_to_parent_cluster = {}
    properties_to_value = {}

    for resource in json_data['resourcePropertiesList']:
        for x in resource['property']:
            if "name" in x:
                properties_name = x['name']
                properties_to_value[properties_name] = x['value']
        esxiuuid = resource['resourceId']
        parent_cluster = ('standalone' if properties_to_value["summary|parentCluster"] is '' else properties_to_value[
            "summary|parentCluster"])
        esxiname = (get_esxi_name_uuid_list[0])[esxiuuid]
        esxi_to_parent_cluster[esxiname] = parent_cluster

    url = "https://"+args.vrops_host+ "/suite-api/api/resources/stats/latest"
    querystring = {"resourceId":[(get_esxi_name_uuid_list[1])],"statKey":[statKey],"":""}
    headers = {
        'Authorization': "vRealizeOpsToken "+ token,
        'Accept': "application/json",
        }
    response = requests.request("GET", url, headers=headers, params=querystring, verify=False)
    output_data = json.loads(response.text)
    metrics_data = []
    for data in output_data['values']:
        for metric in data['stat-list']['stat']:
            esxiuuid = (data["resourceId"])
            key = (metric['statKey']['key'])
            metrics = (metric['data'])
            clustername = esxi_to_parent_cluster[(get_esxi_name_uuid_list[0])[esxiuuid]]
            metrics_data.append(((clustername +'@'+(get_esxi_name_uuid_list[0])[esxiuuid]), key.replace("|", "_").replace(":", "_").replace(" ", "_"), float(metrics[0])))
    return (metrics_data+(get_esxi_properties()))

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
            c = GaugeMetricFamily((data[1]), '', labels=['ESXi'])
            c.add_metric([data[0]], data[2])
            yield c

REGISTRY.register(CustomCollector())

if __name__ == '__main__':
    # Start up the server to expose the metrics.
    start_http_server(args.export_port)
    # Generate some requests.
    while True:
        process_request(random.random())
