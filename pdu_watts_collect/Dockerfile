FROM python:3.11-slim-bullseye

ENV http_proxy=http://proxy.example.com:8080
ENV https_proxy=http://proxy.example.com:8080


ADD . /prometheus/pdu_watts_collect
WORKDIR /prometheus/pdu_watts_collect


RUN apt-get update && apt-get install -y curl
RUN pip install -r requirements.txt


CMD [ "python", "./pdu_watts_collect.py" ]
