FROM python:3.11-slim-bullseye

ENV http_proxy=http://proxy.example.com:8080
ENV https_proxy=http://proxy.example.com:8080

ADD . /prometheus/vrops_prometheus
WORKDIR /prometheus/vrops_prometheus

RUN apt-get update && apt-get install -y curl
RUN pip install -r requirements.txt

CMD [ "python", "./vrops_prometheus.py" ]
