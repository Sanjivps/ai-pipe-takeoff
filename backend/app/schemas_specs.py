"""API models for notes, specifications and drawing-derived material rules.

Geometry in display-space PDF points (see app/pipeline/types.py). Mirrored in
frontend/src/api/types.ts.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

BBox = tuple[float, float, float, float]
Location = Literal["above_grade", "below_grade"]


# ------------------------------------------------------------------ notes

class NoteItemOut(BaseModel):
    number: Optional[str] = None  # "1", "4A", "B"; None for an unnumbered note
    text: str
    bbox: BBox
    markers: list[int] = Field(default_factory=list)  # indexes into SheetNotesOut.markers


class NoteBlockOut(BaseModel):
    heading: str  # as printed, e.g. "PLUMBING PLAN NOTES:"
    kind: Literal["general", "keyed"]
    bbox: BBox
    items: list[NoteItemOut] = Field(default_factory=list)


class NoteMarkerOut(BaseModel):
    """A keyed-note number on the drawing (in a hexagon, circle or diamond)."""

    number: str
    bbox: BBox  # the enclosing shape
    shape: str  # hexagon | circle | diamond
    block: int  # index into SheetNotesOut.blocks
    item: int  # index into that block's items


class ScheduleFlagOut(BaseModel):
    """A branch whose drawn size differs from the fixture connection schedule (review flag)."""

    pipe_id: str
    fixture_tag: str
    fixture_type: str
    system: str
    schedule_size_in: float
    drawn_size_in: Optional[float] = None
    reason: str
    fixture_bbox: Optional[BBox] = None
    resolved: bool = False  # the estimator verified or edited the pipe since


class SpecParagraphOut(BaseModel):
    number: str = ""
    text: str
    bbox: Optional[BBox] = None


class SpecSectionOut(BaseModel):
    number: str  # CSI number, e.g. "22 13 16"
    title: str
    bbox: Optional[BBox] = None
    paragraphs: list[SpecParagraphOut] = Field(default_factory=list)
    sheet_id: Optional[str] = None
    sheet_number: Optional[str] = None


class SheetNotesOut(BaseModel):
    sheet_id: str
    blocks: list[NoteBlockOut] = Field(default_factory=list)
    markers: list[NoteMarkerOut] = Field(default_factory=list)
    specifications: list[SpecSectionOut] = Field(default_factory=list)  # CSI sections on this sheet
    schedule_flags: list[ScheduleFlagOut] = Field(default_factory=list)
    read: bool = False  # False: the sheet was analyzed before notes were read (re-analyze to read them)


# ------------------------------------------------------------------ material rules

class SpecRuleEdit(BaseModel):
    """The estimator's change to one specification-derived rule (stored in project settings)."""

    material: Optional[str] = None  # replaces the material name
    stick_length_ft: Optional[float] = Field(default=None, gt=0, le=100)
    enabled: Optional[bool] = None  # False = ignore the rule


class SpecRuleSource(BaseModel):
    sheet_id: Optional[str] = None
    sheet_number: Optional[str] = None
    section: str
    section_title: str = ""
    paragraph: str = ""
    text: str = ""
    bbox: Optional[BBox] = None
    read_by: Literal["parser", "ai"] = "parser"


class SpecMaterialRuleOut(BaseModel):
    key: str
    system: str
    location: Optional[Location] = None  # None = any location
    min_size_in: float = 0.0
    max_size_in: float = 99.0
    material: str  # effective (edited) name
    material_code: Optional[str] = None
    stick_length_ft: float
    enabled: bool = True
    edited: bool = False
    derived_material: str  # as read from the specification
    derived_stick_length_ft: float
    source: SpecRuleSource


class SpecMaterialRulesOut(BaseModel):
    rules: list[SpecMaterialRuleOut] = Field(default_factory=list)
    sections: list[SpecSectionOut] = Field(default_factory=list)  # every CSI section found in the project
    unstructured: list[str] = Field(default_factory=list)  # piping sections whose rules could not be read


class SpecRuleUpdate(BaseModel):
    material: Optional[str] = Field(default=None, max_length=200)
    stick_length_ft: Optional[float] = Field(default=None, gt=0, le=100)
    enabled: Optional[bool] = None
