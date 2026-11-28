"""
Pydantic models describing the request/response shapes for the geoscience API.

Pydantic validates incoming JSON automatically: wrong types or out-of-range
values (e.g. a viability score of 150) are rejected with a 422 before any of
our own code runs. These models also generate the schema shown in /docs.
"""

from typing import List, Optional
from pydantic import BaseModel, Field


class GeoscienceReportRequest(BaseModel):
    """Body of a text-based analysis request: the raw document text."""

    report_text: str = Field(..., description="Raw text from geological/petroleum survey document")


class FormationDetail(BaseModel):
    """One geological formation found in the report."""

    formation_name: str = Field(..., description="Name of rock/geological formation")
    # Optional because not every report states a depth.
    depth_meters: Optional[float] = Field(None, description="Depth recorded in meters")
    lithology: str = Field(..., description="Rock type (e.g., Sandstone, Shale, Limestone)")


class GeoscienceReportAnalysis(BaseModel):
    """Structured analysis returned to the client."""

    field_location: str = Field(..., description="Geographic or basin location")
    primary_minerals: List[str] = Field(..., description="Key minerals or hydrocarbon indicators identified")
    formations: List[FormationDetail] = Field(..., description="Extracted structural formations")
    # ge/le make this a true 0-100 percentage; anything outside fails validation.
    commercial_viability_score: int = Field(..., description="Objective viability rating from 0 to 100", ge=0, le=100)
    summary: str = Field(..., description="2-sentence executive summary of geological potential")
