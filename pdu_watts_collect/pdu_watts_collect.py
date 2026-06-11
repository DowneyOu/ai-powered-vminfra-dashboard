##Version 1.0###
from prometheus_client import start_http_server, Summary
import requests
import json
import argparse
import time
import random

parser = argparse.ArgumentParser()
parser.add_argument('prtg_host')
parser.add_argument('prtg_user_name')
parser.add_argument('prtg_passhash')
parser.add_argument('pdu_group_id')
parser.add_argument('export_port', type=int)

args = parser.parse_args()
prtg_prtg_host = args.prtg_host
prtg_user_name = args.prtg_user_name
prtg_passhash = args.prtg_passhash
pdu_group_id = args.pdu_group_id

####get prtg pdu status
def get_prtg_pdu_status():
    url = "https://"+args.prtg_host+"/api/table.json?output=json&username="+args.prtg_user_name+"&passhash="+args.prtg_passhash+"&ID="+pdu_group_id+"&content=sensor&columns=objid,sensor,lastvalue,status,name,group,device"
    payload={}
    headers = {}
    response = requests.request("GET", url, headers=headers, data=payload, verify=False)
    json_data = json.loads(response.text)
    metrics_data = []
    for x in json_data['sensor']:
        if 'status' in x:
            status = x['status']
            # print(status)
            sensor = x['sensor']
            if status == "Up" and sensor == "Power (watts)":
                pdu_sensor_name = x['device_raw']
                pdu_sensor_lastvalue_raw = x['lastvalue_raw']
                metrics_data.append(((pdu_sensor_name.replace(" ", "_").replace("(", "").replace(")", "")),(sensor.replace(" ", "_").replace("(", "").replace(")", "")),float(pdu_sensor_lastvalue_raw)))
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
        datas = get_prtg_pdu_status()
        for data in datas:
            c = GaugeMetricFamily((data[1]), '', labels=['sensors'])
            c.add_metric([data[0]], data[2])
            yield c

REGISTRY.register(CustomCollector())

if __name__ == '__main__':
    # Start up the server to expose the metrics.
    start_http_server(args.export_port)
    # Generate some requests.
    while True:
        process_request(random.random())
