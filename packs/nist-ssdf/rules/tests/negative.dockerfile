FROM --platform=linux/amd64 python:3.12-slim@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef AS builder
FROM registry.example.com:5000/org/tools:1.2@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef AS tools

RUN curl -fsSL https://example.org/tool.tar.gz -o /tmp/tool.tar.gz \
    && echo "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef  /tmp/tool.tar.gz" | sha256sum -c -

FROM --platform=linux/amd64 builder AS runtime
COPY --from=tools /tmp/tool.tar.gz /app/tool.tar.gz

FROM --platform=linux/amd64 scratch AS minimal
COPY --from=runtime /app/tool.tar.gz /tool.tar.gz
