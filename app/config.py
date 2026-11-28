"""
Central application settings.

Values are read from environment variables, and `load_dotenv()` also reads a
local `.env` file so developers don't have to export variables by hand.
Copy `.env.example` to `.env` and fill in your own values to get started.
"""

import os
from dotenv import load_dotenv

# Load key=value pairs from a .env file in the project root, if one exists.
# Variables already set in the real environment always win over the file.
load_dotenv()


class Settings:
    """
    Simple settings container.

    Each attribute is pulled from an environment variable, with a safe default
    so the app can still import (and report a clear error later) when a value
    is missing.
    """

    # Google Gemini API key. Empty string means "not configured" - the upload
    # route checks for this and returns a helpful 500 error instead of failing
    # deep inside the SDK.
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")

    # "development" or "production" - handy for enabling/disabling debug output.
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")

    # Port the server should listen on. The platform usually injects this.
    PORT: int = int(os.getenv("PORT", 8000))


# Single shared instance imported across the app: `from app.config import settings`
settings = Settings()
