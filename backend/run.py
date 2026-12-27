
import os
import uvicorn

if __name__ == "__main__":
    # Use Railway's assigned port in production.
    # Fall back to 8080 when running locally.
    port = int(os.getenv("PORT", "8080"))

    # Auto-reload is useful locally, but should be disabled in production.
    reload_enabled = os.getenv("APP_ENV", "development") != "production"

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        reload=reload_enabled
    )
