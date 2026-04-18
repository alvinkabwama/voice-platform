# config.py
# ─────────────────────────────────────────────────────────────────────────────
# This file reads environment variables from the .env file and makes them
# available to the rest of the application as a single `settings` object.
# Any time the app needs a secret or URL (e.g. the database connection string),
# it imports `settings` from here instead of reading os.environ directly.
# ─────────────────────────────────────────────────────────────────────────────

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # The full PostgreSQL connection string, e.g.:
    # postgresql+asyncpg://user:password@localhost:5432/dbname
    # "asyncpg" is the async driver — required because we use async SQLAlchemy.
    DATABASE_URL: str

    # Secret key used to sign and verify JWT tokens.
    # Must be long and random — anyone with this key can forge tokens.
    SECRET_KEY: str

    # Comma-separated list of allowed frontend origins for CORS.
    # CORS (Cross-Origin Resource Sharing) controls which websites are allowed
    # to call our API from a browser. Default: localhost:3000 (Next.js dev server).
    ALLOWED_ORIGINS: str = "http://localhost:3000"

    # Vapi API key — used to make calls to the Vapi REST API (e.g. fetch assistant details).
    # Found in: Vapi Dashboard → bottom-left profile → API Keys.
    VAPI_API_KEY: str = ""

    # Vapi webhook secret — must match the x-vapi-secret header value set in
    # Vapi Org Settings → HTTP Headers. Used to verify that incoming webhook
    # requests are genuinely from Vapi and not from an unknown third party.
    VAPI_WEBHOOK_SECRET: str = ""

    # Tell pydantic-settings to load values from the .env file automatically.
    model_config = {"env_file": ".env"}


# Create a single shared instance used across the whole app.
settings = Settings()
