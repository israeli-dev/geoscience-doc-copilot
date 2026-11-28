"""
PetroLens Executive v3.5 Production - FIXED: Analyze only on button click

Streamlit frontend for the PetroLens API.

Flow:
  1. User uploads a report and picks Standard (Flash) or Deep (Pro).
  2. Nothing runs until "Analyze" is clicked - this intentionally saves API
     quota and avoids re-running on every widget interaction.
  3. The file is POSTed to the FastAPI backend, which returns the JSON analysis.
  4. The result is cached in st.session_state and rendered as gauges, a bar
     chart, fluid/volume tables and a downloadable executive PDF.
"""

import streamlit as st
import requests
import plotly.graph_objects as go
from datetime import datetime
import io
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.units import inch

# Page config must be the first Streamlit call in the script.
st.set_page_config(page_title="PetroLens Executive v3.5 Production", layout="wide", page_icon="🛢")

# Backend endpoints. API_URL does the analysis; WAKEUP_URL is a cheap ping that
# wakes the free-tier Render server before a long request is attempted.
API_URL = "https://geoscience-doc-copilot-1.onrender.com/api/upload-report"
WAKEUP_URL = "https://geoscience-doc-copilot-1.onrender.com/"


def calc_posg(probs_dict):
    """
    Compute POSg (Probability of Success, geological) as the product of the
    element probabilities (Rose 1987).

    Each probability is clamped to 0.05-0.99 so a stray 0 or 1 from the model
    cannot wipe out or fully guarantee the whole result.
    """
    p = 1.0
    for v in probs_dict.values():
        p *= max(0.05, min(0.99, float(v)))
    return p


def normalize_elements(raw_breakdown):
    """
    Convert whatever shape the backend returned into the canonical
    { "Source"|"Reservoir"|"Trap"|"Seal"|"Charge": {score, prob, comment, detail} }
    structure that the charts and PDF expect.

    Two input shapes are handled:
      * Already element-based (contains a "Source" key) -> clamp values only.
      * Legacy viability_breakdown (source_rock, reservoir_quality, trap_seal,
        ...) -> rescale each 0-N sub-score into a 0-1 probability and 0-100 score.
    """
    # --- Shape 1: already element-based -------------------------------
    if isinstance(raw_breakdown, dict) and "Source" in raw_breakdown:
        elements = {}
        for k, v in raw_breakdown.items():
            score = int(min(100, max(0, float(v.get("score", 50)))))
            # If the model omitted "prob", derive it from the score.
            prob = float(min(0.99, max(0.05, float(v.get("prob", score/100)))))
            elements[k] = {"score": score, "prob": prob, "comment": v.get("comment",""), "detail": v.get("detail","")}
        return elements

    # --- Shape 2: legacy breakdown with max-scaled sub-scores ----------
    bd = raw_breakdown or {}
    # Defaults (18/20, 30/40, ...) keep the UI sensible when a key is missing.
    # "Seal" reuses the trap_seal value but discounted, since seal is usually
    # less certain than trap geometry.
    elements = {
        "Source": {"score": int(min(100, (bd.get("source_rock", 18)/20)*100)), "prob": min(0.99, max(0.05, bd.get("source_rock", 18)/20)), "comment": "Source rock presence & maturity.", "detail": ""},
        "Reservoir": {"score": int(min(100, (bd.get("reservoir_quality", 30)/40)*100)), "prob": min(0.99, max(0.05, bd.get("reservoir_quality", 30)/40)), "comment": "Reservoir quality.", "detail": ""},
        "Trap": {"score": int(min(100, (bd.get("trap_seal", 16)/20)*100)), "prob": min(0.99, max(0.05, bd.get("trap_seal", 16)/20)), "comment": "Trap geometry.", "detail": ""},
        "Seal": {"score": int(min(100, (bd.get("trap_seal", 16)/20)*90)), "prob": min(0.99, max(0.05, (bd.get("trap_seal", 16)/20)*0.9)), "comment": "Seal capacity.", "detail": ""},
        "Charge": {"score": 85, "prob": 0.82, "comment": "Charge timing.", "detail": ""},
    }
    return elements


def create_executive_pdf(analysis, filename, posg_data, model_used):
    """
    Build the downloadable A4 executive report with ReportLab.

    The PDF contains a header, a viability summary table, the petroleum system
    confidence table, a fluid/formation/volumetrics table and the risk list.
    Returns an in-memory buffer ready for st.download_button.
    """
    # Build into memory rather than a file on disk.
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=0.5*inch, bottomMargin=0.5*inch)
    styles = getSampleStyleSheet()
    story = []  # ReportLab "flows" are appended here in order

    # Reusable paragraph styles.
    title_style = ParagraphStyle('Title', parent=styles['Heading1'], fontSize=16, textColor=colors.black, spaceAfter=6)
    normal = ParagraphStyle('Normal2', parent=styles['Normal'], fontSize=9, leading=12)
    h2 = ParagraphStyle('H2', parent=styles['Heading2'], fontSize=11, textColor=colors.HexColor("#1e40af"), spaceBefore=10, spaceAfter=4)

    # --- Header: title plus a one-line provenance/summary strip --------
    story.append(Paragraph("PetroLens - Commercial Viability Report v3.5 Production", title_style))
    story.append(Paragraph(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} | File: {filename} | Model: {model_used} | POSg: {posg_data['posg']*100:.1f}%", normal))
    story.append(Spacer(1, 8))

    # --- Top summary table (score, verdict, AFC flag, POSg) ------------
    viability_data = [
        ["Viability Score", f"{analysis.get('commercial_viability_score', 0)}/100"],
        ["Verdict", analysis.get('commercial_verdict', 'APPRAISE')],
        ["AFC Flag", analysis.get('AFC_flag', 'Med')],
        ["POSg", f"{posg_data['posg']*100:.1f}%"]
    ]
    t = Table(viability_data, colWidths=[2.2*inch, 4.3*inch])
    t.setStyle(TableStyle([('BACKGROUND', (0,0), (0,-1), colors.HexColor("#e0e7ff")), ('GRID', (0,0), (-1,-1), 0.5, colors.grey), ('FONTSIZE', (0,0), (-1,-1), 9), ('PADDING', (0,0), (-1,-1), 6)]))
    story.append(t)
    story.append(Spacer(1, 10))

    # --- Executive summary paragraph ----------------------------------
    story.append(Paragraph("Executive Summary", h2))
    story.append(Paragraph(analysis.get('executive_summary', 'No summary'), normal))
    story.append(Spacer(1, 8))

    # --- Petroleum system confidence table (one row per element) ------
    story.append(Paragraph("Petroleum System Confidence", h2))
    breakdown_data = [["Component", "Score", "Prob", "Comment"]]
    for k,v in posg_data['elements'].items():
        # Comments are trimmed so they cannot overflow the column width.
        breakdown_data.append([k, f"{v['score']}", f"{v['prob']:.2f}", v.get('comment','')[:90]])
    t2 = Table(breakdown_data, colWidths=[1.2*inch, 0.8*inch, 0.6*inch, 3.9*inch])
    t2.setStyle(TableStyle([('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1e40af")), ('TEXTCOLOR', (0,0), (-1,0), colors.white), ('GRID', (0,0), (-1,-1), 0.5, colors.grey), ('FONTSIZE', (0,0), (-1,-1), 8)]))
    story.append(t2)
    story.append(Spacer(1, 8))

    # --- Fluid, formation, volumetrics and production table -----------
    story.append(Paragraph("Fluid & Formation", h2))
    fluid = analysis.get('fluid_analysis', {})
    vol = analysis.get('volumetrics', {})
    prod = analysis.get('production_forecast', {})
    fluid_data = [
        ["Dominant Fluid", fluid.get('dominant_fluid', analysis.get('dominant_fluid','-'))],
        ["Oil Quality", fluid.get('oil_quality','-')],
        ["Gas Quality", fluid.get('gas_quality','-')],
        ["Pressure", f"{analysis.get('formation_pressure','-')} ({analysis.get('pressure_gradient','-')})"],
        ["STOIIP", vol.get('stoiip', '-')],
        ["Recoverable", vol.get('recoverable_oil', '-')],
        ["Initial Rate", prod.get('initial_rate','-')],
        ["Field Life", prod.get('field_life','-')],
    ]
    t4 = Table(fluid_data, colWidths=[2.2*inch, 4.3*inch])
    t4.setStyle(TableStyle([('GRID', (0,0), (-1,-1), 0.5, colors.grey), ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#f3f4f6")), ('FONTSIZE', (0,0), (-1,-1), 9)]))
    story.append(t4)
    story.append(Spacer(1, 8))

    # --- Numbered risk factor list ------------------------------------
    story.append(Paragraph("Risk Factors", h2))
    risks = analysis.get('risk_factors', [])
    for i, r in enumerate(risks, 1):
        story.append(Paragraph(f"{i}. {r}", normal))

    # Render the collected flows into the PDF and rewind for reading.
    doc.build(story)
    buffer.seek(0)
    return buffer


# ---------------------------------------------------------------------------
# Sidebar: mode selector and a legend explaining POSg.
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### PetroLens Executive v3.5")
    st.caption("Production - Subsurface Intelligence")
    st.divider()
    mode = st.selectbox("Analysis Mode", ["Standard", "Deep Analysis"], index=0)
    st.caption("Standard: Gemini 3 Flash • Deep: Gemini 3 Pro")
    st.divider()
    st.markdown("**Petroleum System**")
    st.caption("Source • Reservoir • Trap • Seal • Charge")
    st.markdown("**POSg**")
    st.caption("Multiplicative (Rose 1987)")

# Main page header.
st.title("PetroLens - Subsurface Intelligence")
st.caption("v3.5 Production | Commercial Viability Gauge | POSg Multiplicative")

# File uploader. Accepts PDF/DOCX/TXT/MD to match the backend's extract_text().
uploaded_file = st.file_uploader("Upload Geoscience Report (PDF/DOCX/TXT/MD)", type=["pdf","docx","txt","md"])

# Nothing to do until a file is chosen.
if uploaded_file is None:
    st.info("Upload a petroleum geoscience report to analyze commercial viability.")
    st.stop()

# Map the friendly UI mode to the parameter the backend expects.
model_param = "pro" if mode == "Deep Analysis" else "flash"

# --- Session state -------------------------------------------------------
# Streamlit re-runs the whole script on every interaction, so results must be
# stored here to survive those re-runs (and to avoid re-calling the API).
if "last_file_name" not in st.session_state:
    st.session_state.last_file_name = ""
if "last_mode" not in st.session_state:
    st.session_state.last_mode = ""
if "analysis_result" not in st.session_state:
    st.session_state.analysis_result = None

# True when the user changed the file or the mode since the last analysis.
file_changed = uploaded_file.name!= st.session_state.last_file_name or mode!= st.session_state.last_mode

# Analyze button plus a status hint next to it.
col_a, col_b = st.columns([1,3])
with col_a:
    analyze_clicked = st.button("Analyze", type="primary", use_container_width=True)
with col_b:
    if file_changed:
        st.caption(f"Ready: {uploaded_file.name} • {mode} — Click Analyze to start")
    else:
        st.caption(f"Ready to re-analyze: {uploaded_file.name} • {mode}")

# FIXED: Only analyze on button click, not on file change
should_analyze = analyze_clicked

if should_analyze:
    # Remember what was analysed so the UI can tell if it changed later.
    st.session_state.last_file_name = uploaded_file.name
    st.session_state.last_mode = mode
    st.session_state.analysis_result = None  # drop any stale result

    # Wake the backend first (free tiers sleep); ignore failures - the real
    # request below will surface any genuine connection problem.
    with st.spinner("Waking up backend..."):
        try:
            requests.get(WAKEUP_URL, timeout=10)
        except:
            pass

    # Send the file (multipart form) and the model choice.
    with st.spinner(f"Analyzing report in {mode} mode..."):
        try:
            files = {"file": (uploaded_file.name, uploaded_file.getvalue(), uploaded_file.type)}
            data = {"model": model_param}
            # 300s timeout: Deep/Pro analysis of a large report can be slow.
            resp = requests.post(API_URL, files=files, data=data, timeout=300)
        except requests.exceptions.ReadTimeout:
            st.error("Backend timeout — Render free tier is waking up. Wait 30s and click Analyze again.")
            st.stop()
        except Exception as e:
            st.error(f"Connection error: {e}")
            st.stop()

    # Any non-200 means the backend rejected the request; show its message.
    if resp.status_code!= 200:
        try:
            err = resp.json()
            msg = err.get("detail", str(err))
        except:
            msg = resp.text[:500]
        st.error(f"Backend error {resp.status_code}: {msg}")
        st.stop()

    # Cache the JSON so subsequent re-runs render without re-calling the API.
    try:
        st.session_state.analysis_result = resp.json()
    except Exception as e:
        st.error(f"Invalid response: {e}")
        st.stop()

# Use stored result (either just fetched, or from an earlier run).
result = st.session_state.analysis_result
if not result:
    st.info("👆 Click **Analyze** to run the assessment.")
    st.stop()

# ---------------------------------------------------------------------------
# Rendering section. Everything is wrapped in try/except so an unexpected
# shape from the model shows a readable error instead of crashing the app.
# ---------------------------------------------------------------------------
try:
    a = result.get("analysis", {})

    # Non oil & gas document: show why and stop (no scores to display).
    if a.get("is_oil_gas_document") == False:
        st.error("Rejected - Not Oil & Gas Document")
        st.write(f"Detected: {a.get('document_type_detected', 'Unknown')}")
        st.write(f"Reason: {a.get('rejection_reason') or a.get('executive_summary') or 'Not petroleum'}")
        st.stop()

    model_used = result.get("model_used", "gemini-3-flash-preview")

    # Build the element structure and POSg. Three cases, in order of preference:
    #   A) modern petroleum_system element object
    #   B) flat breakdown whose values are already 0-1 probabilities
    #   C) legacy breakdown with max-scaled sub-scores
    if "petroleum_system" in a and isinstance(a["petroleum_system"], dict):
        # Case A: the shape we want.
        elements = normalize_elements(a["petroleum_system"])
        breakdown = {k.lower(): v["prob"] for k,v in elements.items()}
        posg = a.get("posg") or calc_posg(breakdown)
    else:
        bd = a.get("viability_breakdown", {}) or a.get("posg_breakdown", {})
        if bd and all(isinstance(v, (int,float)) and v <= 1 for v in bd.values()):
            # Case B: values are already probabilities.
            breakdown = {k.lower(): float(v) for k,v in bd.items()}
            elements = {}
            for k, prob in breakdown.items():
                key_cap = k.capitalize()
                elements[key_cap] = {"score": int(prob*100), "prob": prob, "comment": f"{key_cap} confidence", "detail": ""}
            # Fill in any of the five standard elements the backend omitted.
            for req in ["Source","Reservoir","Trap","Seal","Charge"]:
                if req not in elements:
                    elements[req] = {"score": 70, "prob": 0.70, "comment": f"{req} inferred", "detail": ""}
            posg = a.get("posg") or calc_posg(breakdown)
        else:
            # Case C: legacy sub-scores -> normalise into elements.
            elements = normalize_elements(bd)
            breakdown = {k.lower(): v["prob"] for k,v in elements.items()}
            posg = a.get("posg") or calc_posg(breakdown)

    # Final safety clamp before anything is drawn.
    for k in elements:
        elements[k]["score"] = int(min(100, max(0, elements[k].get("score", 0))))
        elements[k]["prob"] = float(min(0.99, max(0.05, elements[k].get("prob", 0.5))))
    posg = float(min(0.99, max(0.01, posg)))
    posg_data = {"posg": posg, "breakdown": breakdown, "elements": elements}

    # --- Top row: POSg gauge, viability gauge, key metrics ------------
    col_gauge1, col_gauge2, col_verdict = st.columns([2,2,1])
    with col_gauge1:
        # Green bar if POSg >= 25%, red otherwise; coloured background zones.
        fig_gauge1 = go.Figure(go.Indicator(mode="gauge+number", value=posg*100, title={'text': "POSg - Geological CoS"}, number={'suffix': "%"}, gauge={'axis': {'range': [0, 100]}, 'bar': {'color': "#10b981" if posg>=0.25 else "#ef4444"}, 'steps': [{'range': [0, 25], 'color': "#fee2e2"}, {'range': [25, 50], 'color': "#fef3c7"}, {'range': [50, 100], 'color': "#dcfce7"}]}))
        fig_gauge1.update_layout(height=250, margin=dict(l=20,r=20,t=40,b=20))
        st.plotly_chart(fig_gauge1, use_container_width=True)
        # Show the multiplication underneath, e.g. source(0.75) × trap(0.85) = 0.512
        st.caption(f"{' × '.join([f'{k}({v:.2f})' for k,v in breakdown.items()])} = {posg:.3f}")
    with col_gauge2:
        viability = float(a.get('commercial_viability_score', 0))
        fig_gauge2 = go.Figure(go.Indicator(mode="gauge+number", value=viability, title={'text': "Viability Score"}, number={'suffix': "/100"}, gauge={'axis': {'range': [0, 100]}, 'bar': {'color': "#f59e0b"}, 'steps': [{'range': [0, 50], 'color': "#fee2e2"}, {'range': [50, 70], 'color': "#fef3c7"}, {'range': [70, 100], 'color': "#dcfce7"}]}))
        fig_gauge2.update_layout(height=250, margin=dict(l=20,r=20,t=40,b=20))
        st.plotly_chart(fig_gauge2, use_container_width=True)
    with col_verdict:
        # Three quick-read metrics: the verdict, the AFC flag, and the model.
        st.metric("Verdict", a.get('commercial_verdict', 'APPRAISE'))
        st.metric("AFC Flag", a.get('AFC_flag', 'Med'))
        st.metric("Model", model_used.split(' ')[0][:18])

    # --- Per-element confidence bar chart -----------------------------
    st.subheader("Petroleum System Confidence")
    fig2 = go.Figure()
    fig2.add_trace(go.Bar(x=list(elements.keys()), y=[v["score"] for v in elements.values()], marker=dict(color=["#1e40af","#3b82f6","#60a5fa","#93c5fd","#bfdbfe"]), width=0.35, text=[f"{v['score']}" for v in elements.values()], textposition='outside', hovertemplate="%{x}: %{y}/100<br>Prob: %{customdata:.2f}<extra></extra>", customdata=[v["prob"] for v in elements.values()]))
    # Dashed reference line at the 70/100 confidence threshold.
    fig2.add_hline(y=70, line_dash="dash", line_color="#22c55e", annotation_text="Threshold 70")
    fig2.update_layout(yaxis=dict(range=[0,105], title="Confidence /100"), height=380, bargap=0.6, showlegend=False)
    st.plotly_chart(fig2, use_container_width=True)

    # Collapsible per-element commentary from the model.
    with st.expander("Component Details"):
        for k,v in elements.items():
            st.write(f"**{k}** ({v['score']}/100, P={v['prob']:.2f}): {v.get('comment','')}")

    # --- Fluid, volumetrics and production summary --------------------
    st.divider()
    st.subheader("Fluid & Formation")
    fluid = a.get("fluid_analysis", {})
    vol = a.get("volumetrics", {})
    prod = a.get("production_forecast", {})
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"- **Dominant Fluid:** {fluid.get('dominant_fluid', a.get('dominant_fluid','-'))}\n- **Oil Quality:** {fluid.get('oil_quality','-')}\n- **Gas Quality:** {fluid.get('gas_quality','-')}\n- **Pressure:** {a.get('formation_pressure','-')} ({a.get('pressure_gradient','-')})")
    with c2:
        st.markdown(f"- **STOIIP:** {vol.get('stoiip', a.get('stoiip','-'))}\n- **Recoverable Oil:** {vol.get('recoverable_oil', a.get('recoverable_oil','-'))}\n- **Initial Rate:** {prod.get('initial_rate', a.get('initial_rate','-'))}\n- **Field Life / Plateau:** {prod.get('field_life','-')} / {prod.get('plateau','-')}")

    # --- Written executive summary ------------------------------------
    st.subheader("Executive Summary")
    st.write(a.get('executive_summary','No summary available'))

    # --- Risk factors, numbered --------------------------------------
    st.subheader("Risk Factors")
    risks = a.get('risk_factors', [])
    if risks:
        for i, r in enumerate(risks, 1):
            st.markdown(f"{i}. {r}")
    else:
        st.caption("No risk factors returned")

    # --- PDF export ---------------------------------------------------
    st.divider()
    pdf_buffer = create_executive_pdf(a, uploaded_file.name, posg_data, model_used)
    # Filename includes the POSg percentage for easy sorting of saved reports.
    st.download_button(label="Download Executive Report PDF", data=pdf_buffer, file_name=f"PetroLens_Executive_v3_5_{uploaded_file.name.split('.')[0]}_POSg{int(posg*100)}.pdf", mime="application/pdf", type="primary", use_container_width=True)
    st.caption(f"Model: {model_used} | POSg: {posg*100:.1f}% | File: {uploaded_file.name}")
except Exception as e:
    # Show both a friendly message and the full traceback for debugging.
    st.error(f"Error during analysis: {e}")
    st.exception(e)
