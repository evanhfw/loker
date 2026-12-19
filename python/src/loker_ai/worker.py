"""Loker AI worker entry point (skeleton)."""

from __future__ import annotations

import logging

logger = logging.getLogger("loker_ai.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    logger.info("loker-ai worker skeleton started; queue consumer not implemented yet")


if __name__ == "__main__":
    main()
