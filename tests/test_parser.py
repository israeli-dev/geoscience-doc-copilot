"""
API smoke tests.

NOTE: these tests currently reference a module/route that no longer exists in
this repository:
  * `app.main` does not exist (the app lives in `main.py` at the repo root).
  * `/health` returns {"status": "ok"} but the assertion expects "healthy".
  * `/api/v1/analyze-report` is not registered anywhere.
They are kept as-is here; update the imports/paths if you want them green.
"""

from fastapi.testclient import TestClient
from app.main import app

# TestClient lets us call the ASGI app directly, without running a server.
client = TestClient(app)


def test_health_check():
    """The health endpoint should return 200 and a healthy status string."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_analyze_report_empty_payload():
    """An empty report text should be rejected with 400 and a clear message."""
    response = client.post("/api/v1/analyze-report", json={"report_text": ""})
    assert response.status_code == 400
    assert response.json()["detail"] == "Report text cannot be empty."
