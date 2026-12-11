FROM python:3.15.0-slim-bookworm@sha256:0e019bbdfb5d9874cb2389f1c2884b64aa2ac97c99960b5bc521cef978c0617d
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY app/ /app/
COPY replay/ /replay/
ENV PYTHONPATH=/app:/replay
RUN mkdir -m 700 /export
CMD ["python3", "-B", "-m", "patchlessbench.execution.harbor_sidecar"]
