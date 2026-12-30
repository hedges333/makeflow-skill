# Clean Dockerfile fixture for Docker MCP Scar Pack
# FROM python:latest
# ENV DB_PASSWORD="commented-out-example"

FROM --platform=linux/amd64 python:3.12-slim@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef AS builder
ARG TOKEN_ISSUER
WORKDIR /build
ARG GITHUB_TOKEN=
COPY requirements.lock ./
RUN --mount=type=secret,id=pip_token \
    --mount=type=cache,target=/root/.cache/pip \
    pip install --require-hashes -r requirements.lock

FROM --platform=linux/amd64 builder AS runtime
ENV APP_ENV=production
ENV POSTGRES_PASSWORD_FILE=/run/secrets/db_password
ENV API_TOKEN_PATH=/run/secrets/api_token
ENV TLS_PRIVATE_KEY_DIR=/run/secrets/tls
USER 10001:10001
ENTRYPOINT ["python3", "-m", "app"]

FROM --platform=linux/amd64 scratch AS minimal
COPY --from=runtime /build /app
