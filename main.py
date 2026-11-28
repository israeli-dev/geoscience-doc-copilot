"""
PetroLens Executive API - application entry point.

This module creates the FastAPI app, wires up the routers, and exposes two
tiny "is it alive?" endpoints (`/` and `/health`). The real work (parsing a
report with Gemini) lives in `app/routers/upload.py`.

Run it with:
    uvicorn main:app --host 0.0.0.0 --port 8001 --reload
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routers import upload

# The analytics router is optional: some deployments simply don't ship it.
# Importing it inside a try/except keeps the API bootable in that case
# instead of crashing at startup with an ImportError.
try:
    from app.routers import analytics
    HAS_ANALYTICS = True
except ImportError:
    analytics = None
    HAS_ANALYTICS = False

# ---------------------------------------------------------------------------
# App instance. `title` and `version` are what you see in the /docs page.
# ---------------------------------------------------------------------------
app = FastAPI(title="PetroLens Executive API Production v3.5", version="3.5 Production")

# CORS (Cross-Origin Resource Sharing) lets browsers on a different domain
# call this API. The Streamlit frontend is hosted separately from the API,
# so without this the browser would block every request.
# NOTE: allow_origins=["*"] together with allow_credentials=True is permissive;
# this is acceptable for a public demo, not for a locked-down production API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],      # Accept requests from any origin
    allow_credentials=True,   # Allow cookies/auth headers
    allow_methods=["*"],      # Allow GET, POST, PUT, DELETE, ...
    allow_headers=["*"],      # Allow any request header
)

# All business routes are mounted under /api, e.g. POST /api/upload-report
app.include_router(upload.router, prefix="/api")

# Attach the optional analytics routes only when the module was found above.
if HAS_ANALYTICS and analytics:
    app.include_router(analytics.router, prefix="/api")


# ---------------------------------------------------------------------------
# Liveness / wake-up endpoints
# ---------------------------------------------------------------------------
@app.get("/")
def root():
    """
    Root endpoint. Used by the frontend as a cheap "wake the backend" ping
    (Render free tier sleeps when idle) and reports which optional features
    are enabled.
    """
    return {"status": "PetroLens Active", "version": "v3.5 Production", "docs": "/docs", "analytics": HAS_ANALYTICS}


@app.get("/health")
def health():
    """
    Minimal health check used by uptime monitors and deployment platforms
    to confirm the process is up and serving traffic.
    """
    return {"status": "ok", "version": "3.5"}
