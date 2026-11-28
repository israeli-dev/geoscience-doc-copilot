"""
PetroLens v3.5 PRODUCTION - ACCURACY + NO FALLBACK + 503/426 FIX + SPINNER FIX
- Accuracy: 150k chars, 8192 tokens
- Deep = gemini-3.1-pro-preview ONLY (no fallback)
- Normal = gemini-3-flash-preview ONLY (no fallback)
- Retry: max 2 times, 15s + 30s wait for preview overload
- Returns 503 JSON (not 500) so frontend spinner stops cleanly
- Handles 404/426 model blocked for Sep 2026 keys

WHAT THIS MODULE DOES (plain English)
-------------------------------------
One endpoint: POST /api/upload-report
  1. Receive an uploaded geoscience document (PDF, DOCX, TXT or MD).
  2. Extract its plain text.
  3. Ask Gemini (Flash = fast, Pro = deep) to act as a Senior Petroleum
     Geologist and return a strict JSON verdict.
  4. Sanitise / clamp the numbers in Python so the frontend can trust them.
  5. Return {analysis, filename, model_used} as JSON.
"""

from fastapi import APIRouter, UploadFile, File, Form, HTTPException
import fitz  # PyMuPDF - reads PDF pages and extracts their text
import os, re, json, time  # os=env vars, re=regex, json=parse, time=retry delays
from dotenv import load_dotenv
from fastapi.responses import JSONResponse

# Make sure .env values (like GEMINI_API_KEY) are available to os.getenv().
load_dotenv()
router = APIRouter()

from google import genai
from google.genai import types

# Accept either variable name so users who followed older Google docs
# (GOOGLE_API_KEY) are not blocked.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
# Create the client once at import time. If there is no key we keep `client`
# as None and let the endpoint return a clear error instead of crashing at boot.
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# Two deliberately different models - no silent fallback between them.
MODEL_FAST = "gemini-3-flash-preview"  # Standard mode: faster, higher daily quota
MODEL_DEEP = "gemini-3.1-pro-preview"  # Deep mode: slower, deeper reasoning, tiny quota

# ---------------------------------------------------------------------------
# The "brain": the instruction the model receives.
#
# It is a two-step prompt:
#   Step 1 - decide whether the document is even about oil & gas.
#   Step 2 - only for valid documents, score the petroleum system and produce
#            the executive numbers (volumes, rates, pressures, verdict).
#
# The literal `{report_text}` placeholder near the bottom is replaced with the
# extracted document text at request time (see upload_report below).
# ---------------------------------------------------------------------------
EXECUTIVE_PROMPT = """
You are a Senior Petroleum Geologist with 25 years Niger Delta deepwater experience (if the field is not in Niger Delta, then assume a senior petroleum geologist role in that field or basin), reporting to VP Exploration. You are also a strict Document Classifier.

TASK: Step 1 - CLASSIFY, Step 2 - EVALUATE ONLY IF OIL & GAS.

### STEP 1: DOCUMENT CLASSIFICATION GATE
Classify into:
A. VALID OIL & GAS GEOSCIENCE: petroleum system elements
B. INVALID / NON-OIL & GAS: Medical, legal, CV, etc.

IF B: Return JSON with is_oil_gas_document=false, commercial_viability_score 0, verdict "REJECT - NOT OIL & GAS"

### STEP 2: IF VALID OIL & GAS:
1. PETROLEUM SYSTEM CONFIDENCE 0-100 capped, prob 0.05-0.99
2. POSg = P_source × P_reservoir × P_trap × P_seal × P_charge (Rose 1987)
3. EXECUTIVE FIELDS: dominant_fluid, oil_quality, gas_quality, formation_pressure, pressure_gradient, volumetrics STOIIP/GIIP/recoverable, production_forecast initial_rate/field_life/eur

OUTPUT STRICT JSON ONLY:
{
  "is_oil_gas_document": true,
  "commercial_viability_score": 0-100,
  "commercial_verdict": "DEVELOP" | "APPRAISE" | "REJECT",
  "petroleum_system": {
    "Source": {"score": 0-100, "prob": 0.05-0.95, "comment": "Good - Abundance is good.", "detail": "..."},
    "Reservoir": {"score": 0-100, "prob": 0-1, "comment": "Very Good - Quality well documented.", "detail": "..."},
    "Trap": {"score": 0-100, "prob": 0-1, "comment": "Excellent - Well defined on PSDM.", "detail": "..."},
    "Seal": {"score": 0-100, "prob": 0-1, "comment": "Moderate - Quality not well documented in crestal area.", "detail": "..."},
    "Charge": {"score": 0-100, "prob": 0-1, "comment": "Excellent - Timing post-dates trap formation.", "detail": "..."}
  },
  "posg": 0.0-1.0,
  "posg_breakdown": {"source": 0.75, "reservoir": 0.80, "trap": 0.85, "seal": 0.70, "charge": 0.90},
  "dominant_fluid": "Black Oil (32°API) - Light Sweet",
  "fluid_analysis": {"dominant_fluid": "...", "oil_quality": "...", "gas_quality": "..."},
  "formation_pressure": "8450 psi",
  "pressure_gradient": "0.65 psi/ft - Moderately Overpressured",
  "volumetrics": {"stoiip": "285 MMbbl", "giip": "420 Bcf", "recoverable_oil": "95 MMbbl", "recoverable_gas": "294 Bcf", "rf_oil": "33%", "rf_gas": "70%"},
  "production_forecast": {"initial_rate": "12,500 bopd + 8 MMscf/d", "plateau": "4.2 years", "field_life": "18 years", "eur": "4.8 MMboe/well"},
  "risk_factors": ["Top Seal Breach - High", "Compartmentalization - Medium", "Overpressure - Medium"],
  "executive_summary": "3-6 sentences for VP",
  "recommendation": "Proceed to FEED"
}
Geoscience Report Text:
{report_text}
"""


def extract_text(file_bytes, filename):
    """
    Turn an uploaded file into plain text for the model.

    Supported: PDF (via PyMuPDF), DOCX (via python-docx), and anything else is
    treated as a UTF-8 text file. The legacy binary .DOC format is rejected
    because it cannot be read reliably without extra system tools.

    Raises HTTPException(400) when the file yields almost no text - usually a
    scanned/image-only PDF - or for old .DOC uploads.
    """
    text = ""
    fname = filename.lower()

    if fname.endswith(".pdf"):
        # Open the PDF straight from memory (no temp file needed) and append
        # the text of every page.
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        for page in doc:
            text += page.get_text("text") + "\n"
        doc.close()

    elif fname.endswith(".docx"):
        from docx import Document
        import io
        # python-docx expects a file-like object, so wrap the bytes in BytesIO.
        doc = Document(io.BytesIO(file_bytes))
        # Body paragraphs first...
        for para in doc.paragraphs:
            text += para.text + "\n"
        # ...then tables, which often hold the porosity/volume numbers we need.
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    text += cell.text + " "
                text += "\n"

    elif fname.endswith(".doc"):
        raise HTTPException(status_code=400, detail="Old .DOC format (binary). Please save as .DOCX or PDF and re-upload.")

    else:
        # TXT / MD / unknown: best-effort UTF-8 decode, skipping bad bytes.
        text = file_bytes.decode("utf-8", errors="ignore")

    # A model cannot do anything useful with a near-empty document, so fail
    # fast with an actionable message.
    if len(text.strip()) < 20:
        raise HTTPException(status_code=400, detail=f"Text too short ({len(text)} chars). Scanned image PDF?")

    # Guard against huge documents blowing the model's context window.
    if len(text) > 150000:
        text = text[:150000] + "\n...[truncated]"

    return text


def parse_gemini_json(raw_text):
    """
    Extract a JSON object from the model's reply.

    Even when told "JSON only", LLMs sometimes wrap the answer in markdown
    fences or add a sentence before/after it. We try, in order:
      1. Parse the whole reply as JSON.
      2. Pull out a ```json ... ``` fenced block.
      3. Pull out the first {...} block and strip trailing commas.
      4. Give up with a ValueError containing the first 1000 chars for debugging.
    """
    # Attempt 1: the ideal case - clean JSON, nothing else.
    try:
        return json.loads(raw_text)
    except:
        pass

    # Attempt 2: markdown code fence, e.g. ```json { ... } ```
    m = re.search(r"```json\s*(\{.*?\})\s*```", raw_text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except:
            pass

    # Attempt 3: grab the outermost-looking object and remove trailing commas
    # (a common LLM syntax slip that breaks json.loads).
    m = re.search(r"\{.*\}", raw_text, re.DOTALL)
    if m:
        clean = re.sub(r",\s*}", "}", m.group(0))
        clean = re.sub(r",\s*]", "]", clean)
        try:
            return json.loads(clean)
        except:
            pass

    raise ValueError(f"Failed to parse JSON. Raw: {raw_text[:1000]}")


def ensure_industry_standard(data):
    """
    Clean up and re-derive the model's numbers so the frontend can trust them.

    The model is helpful but not always numerically disciplined, so we:
      * clamp each component score to 0-100 and each probability to 0.05-0.99;
      * recompute POSg ourselves as the product of the five probabilities
        (Source x Reservoir x Trap x Seal x Charge, Rose 1987) instead of
        trusting the model's arithmetic;
      * rebuild `posg_breakdown` so it always matches the components;
      * clamp the overall commercial viability score to 0-100.

    Non oil & gas documents are returned untouched - they have no scores.
    """
    # Rejected documents have nothing to normalise.
    if data.get("is_oil_gas_document") == False:
        return data

    petro = data.get("petroleum_system", {})
    for k,v in petro.items():
        # int(...) also guards against the model returning a string like "85".
        v["score"] = min(100, max(0, int(v.get("score", 50))))
        v["prob"] = min(0.99, max(0.05, float(v.get("prob", 0.5))))

    # POSg = multiplicative combination of the independent element chances.
    probs = [v["prob"] for v in petro.values()]
    posg = 1.0
    for p in probs:
        posg *= p

    data["petroleum_system"] = petro
    data["posg"] = round(posg, 4)
    # Mirror the same probabilities into a flat, lower-case breakdown object;
    # the default values only apply if an element is missing entirely.
    data["posg_breakdown"] = {
        "source": petro.get("Source", {}).get("prob", 0.75),
        "reservoir": petro.get("Reservoir", {}).get("prob", 0.80),
        "trap": petro.get("Trap", {}).get("prob", 0.85),
        "seal": petro.get("Seal", {}).get("prob", 0.70),
        "charge": petro.get("Charge", {}).get("prob", 0.90),
    }
    data["commercial_viability_score"] = min(100, max(0, int(data.get("commercial_viability_score", 50))))
    return data


@router.post("/upload-report")
async def upload_report(file: UploadFile = File(...), deep: str = Form("false")):
    """
    Analyse one uploaded geoscience document.

    Form fields:
      file  - the document (PDF / DOCX / TXT / MD), required.
      deep  - "true" for the slower, deeper Pro model; anything else = Flash.

    Success response: {"analysis": {...}, "filename": "...", "model_used": "..."}

    Failure responses return JSON with a "detail" message and an
    "is_quota_error" flag, and use specific status codes so the Streamlit UI
    can show a helpful message and stop its spinner:
      400 - bad/unreadable file
      404 - model not available for this API key
      429 - quota exhausted
      503 - Google models temporarily overloaded (safe to retry later)
      500 - anything else
    """
    # Fail early with a clear message if the server has no API key at all.
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY not set")

    # Read the whole upload into memory, then extract its text.
    file_bytes = await file.read()
    text = extract_text(file_bytes, file.filename or "report.pdf")
    # Inject the document into the prompt template.
    prompt = EXECUTIVE_PROMPT.replace("{report_text}", text)

    # Pick the model: deep="true" -> Pro, otherwise -> Flash.
    is_deep = deep.lower() == "true"
    mname = MODEL_DEEP if is_deep else MODEL_FAST

    print(f"[PROD v3.5] Model={mname} Deep={is_deep} File={file.filename} Chars={len(text)}")

    max_retries = 2  # total attempts (not retries-after-first) to keep quota use low
    last_error = None
    raw = None

    # -----------------------------------------------------------------------
    # Attempt loop with error classification.
    #
    # We inspect the error text because the SDK raises generic exceptions.
    # Different causes need different handling:
    #   - model blocked (404/426) -> no point retrying, tell the user
    #   - overloaded  (503)       -> wait 15s then 30s and try again
    #   - quota       (429)       -> Pro: fail immediately; Flash: short wait
    #   - anything else           -> short wait, then final failure below
    # -----------------------------------------------------------------------
    for attempt in range(1, max_retries + 1):
        try:
            print(f"[TRY {attempt}/{max_retries}] {mname} -> {file.filename}")
            resp = client.models.generate_content(
                model=mname,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,        # Low = consistent, factual, less creative
                    max_output_tokens=8192,  # Room for the full JSON report
                    top_p=0.9,               # Slightly wider than greedy decoding
                )
            )
            raw = resp.text
            print(f"[SUCCESS] {mname} attempt {attempt} returned {len(raw)} chars")
            break
        except Exception as e:
            last_error = e
            err_str = str(e)
            print(f"[FAIL {attempt}/{max_retries}] {mname} -> {err_str[:600]}")

            # --- Classify the failure from the error message ---
            is_quota = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str.lower()
            is_overload = "503" in err_str or "overloaded" in err_str.lower() or "UNAVAILABLE" in err_str or "high demand" in err_str.lower()
            is_model_blocked = "404" in err_str or "426" in err_str or "not found" in err_str.lower() or "not supported" in err_str.lower() or "model" in err_str.lower() and "not found" in err_str.lower()

            # Model not permitted for this key: retrying cannot help, so stop now.
            # 404 (not the usual 500) tells the UI this is a config issue.
            if is_model_blocked:
                print(f"[BLOCKED] Model {mname} not available for this API key (Sep 2026 keys only allow gemini-3-*)")
                return JSONResponse(
                    status_code=404,
                    content={
                        "detail": f"Model {mname} not available for this API key. Your Sep 2026 key only supports gemini-3-flash-preview and gemini-3.1-pro-preview. You are already using the correct models. If you see this on Flash, try again - Google allowlist issue.",
                        "is_quota_error": False
                    }
                )

            # No attempts left - leave the loop and report via the block below.
            if attempt == max_retries:
                print(f"[FINAL FAIL] {mname} after {max_retries} attempts")
                break

            # ---- Decide whether/how long to wait before the next attempt ----
            if is_overload:
                # Preview models get demand spikes; a longer wait often clears them.
                wait = 15 if attempt == 1 else 30
                print(f"[RETRY] Preview overload, waiting {wait}s before retry {attempt+1}")
                time.sleep(wait)
                continue
            elif is_quota:
                if mname == MODEL_DEEP:
                    # Pro has no free quota on the free tier - waiting is useless.
                    return JSONResponse(
                        status_code=429,
                        content={
                            "detail": f"Deep Analysis (Pro) has 0 free quota on free tier. Uncheck 'Deep Analysis' to use {MODEL_FAST} (20/day free) or add billing at https://ai.google.dev/gemini-api/docs/billing.",
                            "is_quota_error": True
                        }
                    )
                else:
                    # Flash may be rate-limited per minute; a short pause can help.
                    wait = 10
                    print(f"[QUOTA] Flash quota, waiting {wait}s")
                    time.sleep(wait)
                    continue
            else:
                # Unknown/unexpected error: brief pause, then maybe try once more.
                wait = 3
                time.sleep(wait)
                continue

    # -----------------------------------------------------------------------
    # If we never got any text back, translate the last error into the most
    # accurate HTTP status and user-facing message.
    # -----------------------------------------------------------------------
    if not raw:
        err_str = str(last_error) if last_error else "Unknown"
        is_overload_final = "503" in err_str or "UNAVAILABLE" in err_str or "overloaded" in err_str.lower() or "high demand" in err_str.lower()

        # 503 (not 500) is important: the frontend treats it as "try again
        # shortly" and stops its spinner cleanly.
        if is_overload_final:
            return JSONResponse(
                status_code=503,
                content={
                    "detail": f"Google preview models are currently overloaded (high demand spike, temporary 1-2 mins). Model {mname} will recover shortly. Please wait 60 seconds and click Generate again. No quota used.",
                    "is_quota_error": False
                }
            )

        # Quota exhausted after all retries - message differs per model.
        if "429" in err_str or "quota" in err_str.lower():
            if mname == MODEL_DEEP:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": f"Deep Analysis quota exceeded. Pro model ({MODEL_DEEP}) has 0 free quota. Uncheck Deep Analysis for Flash (20/day free).",
                        "is_quota_error": True
                    }
                )
            else:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": f"Daily quota exceeded (20/day on {MODEL_FAST}). Retried {max_retries} times. Wait 60s or try tomorrow 8am Lagos.",
                        "is_quota_error": True
                    }
                )

        # Last resort: generic server error with the raw reason included.
        return JSONResponse(
            status_code=500,
            content={
                "detail": f"AI service failed after {max_retries} retries: {err_str[:800]}",
                "is_quota_error": False
            }
        )

    # A reply that is present but virtually empty is also unusable.
    if not raw or len(raw.strip()) < 10:
        raise HTTPException(status_code=500, detail=f"Gemini empty response for {mname}")

    # Convert the model's reply into a dict, then clean/clamp the numbers.
    try:
        analysis = parse_gemini_json(raw)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"JSON parse failed: {e} | Raw: {raw[:2000]}")

    analysis = ensure_industry_standard(analysis)

    # `model_used` lets the UI show which model produced the result.
    return {"analysis": analysis, "filename": file.filename, "model_used": mname}
