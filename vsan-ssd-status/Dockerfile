FROM python:3.11-slim-bullseye

ENV http_proxy=http://proxy.example.com:8080
ENV https_proxy=http://proxy.example.com:8080


ADD . /prometheus/vsan-ssd-status
WORKDIR /prometheus/vsan-ssd-status


RUN apt-get update && apt-get install -y curl openssh-client
RUN pip install -r requirements.txt


CMD [ "python", "./vsan_ssd_status.py" ]
