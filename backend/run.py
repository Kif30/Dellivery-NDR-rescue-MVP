"""Authoritative backend entrypoint for both local development and Railway production."""

import logging
import os

import uvicorn

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dellivery.startup")


def main() -> None:
    raw_port = os.getenv("PORT", "8080").strip()
    try:
        port = int(raw_port)
        if not (1 <= port <= 65535):
            raise ValueError("port out of range")
    except ValueError as exc:
        raise RuntimeError(f"Invalid PORT value {raw_port!r}: must be an integer 1-65535") from exc

    app_env = os.getenv("APP_ENV", "development").strip().lower()
    reload_enabled = app_env in ("development", "dev", "local")
    host = "0.0.0.0"

    log.info("Starting uvicorn host=%s port=%d app_env=%s reload=%s", host, port, app_env, reload_enabled)
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload_enabled,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
