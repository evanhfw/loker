# syntax=docker/dockerfile:1.7
# Multi-stage build; distroless Python 3.13 runtime (matches requires-python >=3.12).
FROM python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

# Install the package and its runtime dependency tree into an isolated target dir.
# Using --target avoids copying a builder-specific venv into the distroless image.
RUN pip install --no-cache-dir --target /opt/loker-deps .

FROM gcr.io/distroless/python3-debian13:nonroot@sha256:ea9e345788506e3b546f48ac256f461ab4c98bd08360878ae27fb1ec500304f0

WORKDIR /app
ENV PYTHONPATH=/opt/loker-deps \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=builder /opt/loker-deps /opt/loker-deps

USER nonroot:nonroot
EXPOSE 8080 9100

ENTRYPOINT ["/usr/bin/python3"]
# Same image runs the worker with: command ["-m", "loker_ai.worker"]
CMD ["-m", "uvicorn", "loker_ai.main:app", "--host", "0.0.0.0", "--port", "8080"]
