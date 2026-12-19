"""Loker AI worker entry point (skeleton)."""

from __future__ import annotations

import logging
import signal
import threading

logger = logging.getLogger("loker_ai.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    stop = threading.Event()

    def handle_signal(signum: int, _frame: object) -> None:
        logger.info("loker-ai worker received signal %s; stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    logger.info("loker-ai worker started; queue consumer not implemented yet")
    stop.wait()
    logger.info("loker-ai worker stopped")


if __name__ == "__main__":
    main()
