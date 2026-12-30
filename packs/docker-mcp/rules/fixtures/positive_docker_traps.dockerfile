# Positive Dockerfile fixture for Docker MCP Scar Pack

FROM python:latest

FROM ghcr.io/example/alpine
FROM --platform=linux/amd64 node:22

ARG GITHUB_TOKEN=ghp_exampletoken123

ENV DB_PASSWORD="super-secret-value"
ENV AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI
