"""Loker AI background worker: heartbeat, queue metrics endpoint, OTel spans."""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import llm_spend_cap_usd
from .metrics import Metrics
from .queue import QueueProbe
from .telemetry import TelemetryState, setup_telemetry

logger = logging.getLogger("loker_ai.worker")


class WorkerMetricsServer:
    """Exposes worker /metrics and /healthz on its own port."""

    def __init__(self, metrics: Metrics, service: str, host: str = "0.0.0.0", port: int = 9100):
        self.metrics = metrics
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/metrics":
                    body = outer.metrics.render()
                    self.send_response(200)
                    self.send_header("Content-Type", outer.metrics.content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/healthz":
                    body = json.dumps({"status": "ok", "service": service}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self._server = ThreadingHTTPServer((host, port), Handler)
        self._server.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> WorkerMetricsServer:
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="loker-worker-metrics",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)


class Worker:
    def __init__(
        self,
        state: TelemetryState,
        metrics: Metrics,
        queue_probe: QueueProbe | None = None,
        *,
        interval_seconds: float = 30.0,
        log: logging.Logger | None = None,
    ):
        self.state = state
        self.metrics = metrics
        self.queue_probe = queue_probe if queue_probe and queue_probe.configured else None
        self.interval = max(interval_seconds, 0.1)
        self.logger = log or logger

    def tick(self) -> None:
        self.metrics.set_worker_heartbeat(time.time())
        with self.state.tracer.start_as_current_span("worker.poll") as span:
            span.set_attribute("loker.worker.interval_seconds", self.interval)
            probe_ok = False
            if self.queue_probe is not None:
                probe_ok = self.queue_probe.poll(
                    self.metrics,
                    tracer=self.state.tracer,
                    logger=self.logger,
                )
            span.set_attribute("loker.queue.probe_ok", probe_ok)
            self.logger.info("worker heartbeat", extra={"worker_status": "alive"})

    def run(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            self.tick()
            stop_event.wait(self.interval)


def main() -> None:
    state = setup_telemetry("loker-worker")
    metrics = Metrics(state.config.service, state.config.env, state.config.version)
    metrics.set_llm_spend_cap(llm_spend_cap_usd())

    host = os.getenv("WORKER_METRICS_HOST", "0.0.0.0")
    port = int(os.getenv("WORKER_METRICS_PORT", "9100"))
    server = WorkerMetricsServer(metrics, state.config.service, host, port).start()
    try:
        interval = float(os.getenv("WORKER_POLL_INTERVAL_SECONDS", "30"))
    except ValueError:
        interval = 30.0

    worker = Worker(state, metrics, QueueProbe(), interval_seconds=interval, log=logger)
    stop = threading.Event()

    def handle_signal(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    logger.info("loker-ai worker started", extra={"worker_status": "started"})
    try:
        worker.run(stop)
    finally:
        server.stop()
        state.shutdown()
        logger.info("loker-ai worker stopped", extra={"worker_status": "stopped"})


if __name__ == "__main__":
    main()
