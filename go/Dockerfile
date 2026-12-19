# syntax=docker/dockerfile:1.7
# Multi-stage build; distroless static runtime (no shell/package manager).
FROM golang:1.27-bookworm@sha256:c86144cee9ad7147914f483dad1b52a6442f6330eb5f092b9647d1719822990c AS builder

WORKDIR /src
COPY go.mod ./
COPY . .

RUN CGO_ENABLED=0 GOOS=linux GOARCH=${TARGETARCH:-amd64} \
    go build -trimpath -ldflags="-s -w" -o /out/loker-api ./cmd/api

FROM gcr.io/distroless/static-debian12:nonroot@sha256:afa5c872c891853ca7fcf1f12c3edb23f7eeef36189728842dd51042ff57f7ab

WORKDIR /app
COPY --from=builder /out/loker-api /app/loker-api

USER nonroot:nonroot
EXPOSE 8080

ENTRYPOINT ["/app/loker-api"]
