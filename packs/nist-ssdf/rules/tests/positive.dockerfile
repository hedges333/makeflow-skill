FROM python:latest
FROM python:3.12@sha256:short
FROM registry.example.com:5000/org/app:latest
FROM ghcr.io/org/app
FROM --platform=linux/amd64 python:latest

RUN curl -fsSL https://example.org/bootstrap.sh | bash
RUN pip install --trusted-host example.org demo-pkg
