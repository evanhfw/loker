"""Loker AI service (API + worker) foundation."""

from fastapi import FastAPI

app = FastAPI(title="Loker AI", version="0.1.0")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "loker-ai"}
