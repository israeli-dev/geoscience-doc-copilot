"""
Reusable Gemini helper for analysing geoscience text.

This is a lighter, library-style alternative to the `/api/upload-report` route:
instead of a file upload it takes already-extracted text and returns the model
answer plus metadata. Useful for scripts, notebooks or future routers.
"""

import os
import json
from dotenv import load_dotenv
from google import genai
import re

load_dotenv()
# NOTE: unlike the upload router, this client is created unconditionally, so a
# GEMINI_API_KEY must exist in the environment before this module is imported.
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

# Instructions for the model: act as a senior geologist and reply with a
# fixed-shape JSON object (no markdown) so the result is easy to consume.
SYSTEM_PROMPT = """
You are a Senior Petroleum Geologist. Evaluate commercial viability.
You MUST return ONLY valid JSON with this exact schema, no markdown:

{
  "commercial_viability_score": 0-100,
  "commercial_verdict": "DEVELOP or APPRAISE or REJECT",
  "viability_breakdown": {
    "reservoir_quality": 0-40,
    "source_rock": 0-20,
    "trap_seal": 0-20,
    "commercial_risk": 0-20
  },
  "reservoir_quality": {"porosity": "e.g. 22%", "permeability": "e.g. 150mD", "net_pay": "e.g. 15m"},
  "source_rock": {"TOC": "e.g. 2.1%", "maturity": "e.g. Ro 0.9%"},
  "trap": {"type": "e.g. rollover anticline", "seal": "e.g. Agbada shale"},
  "risk_factors": ["Risk 1", "Risk 2", "Risk 3"],
  "executive_summary": "2 sentence blunt commercial verdict",
  "AFC_flag": "Low/Med/High"
}
"""


async def parse_geoscience_report(full_text: str, deep: bool = False):
    """
    Send report text to Gemini and return a normalised analysis dict.

    Args:
        full_text: the document text (truncated to 80k chars for the model).
        deep: True -> Pro model (slower, more thorough), False -> Flash.

    Returns:
        {"model": <model name>, "analysis": {...}, "raw_text": <original reply>}
    """
    # Model choice mirrors the router: Pro for depth, Flash for speed/cost.
    model = "gemini-3.1-pro-preview" if deep else "gemini-3-flash-preview"

    # Truncate defensively so a very large report cannot exceed the context.
    prompt = f"{SYSTEM_PROMPT}\n\nREPORT:\n{full_text[:80000]}\n\nReturn JSON only."

    # A chat object keeps the prompt + reply as one conversation turn.
    chat = client.chats.create(model=model)
    resp = chat.send_message(prompt)

    # Clean markdown ```json fences if Gemini adds them
    clean_text = re.sub(r'```json|```', '', resp.text).strip()

    try:
        data = json.loads(clean_text)
    except:
        # Fallback if Gemini returns prose instead of JSON:
        # try to salvage a "NN/100" style score, else default to a middling 45.
        score_match = re.search(r'(\d+)/100', resp.text)
        score = int(score_match.group(1)) if score_match else 45
        # Build a minimal but correctly shaped object so downstream code
        # never has to handle missing keys.
        data = {
            "commercial_viability_score": score,
            "commercial_verdict": "APPRAISE" if score>=50 else "REJECT",
            "viability_breakdown": {"reservoir_quality": 20, "source_rock": 10, "trap_seal": 10, "commercial_risk": 5},
            "reservoir_quality": {"porosity": "N/A", "permeability": "N/A", "net_pay": "N/A"},
            "source_rock": {"TOC": "N/A", "maturity": "N/A"},
            "trap": {"type": "N/A", "seal": "N/A"},
            "risk_factors": ["Could not parse structured data"],
            "executive_summary": resp.text[:500],  # keep the prose for the user to read
            "AFC_flag": "Med"
        }
    # raw_text is returned for debugging / auditability.
    return {"model": model, "analysis": data, "raw_text": resp.text}
