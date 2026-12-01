"""Production schema for interpreted guest replies (documented in docs/AI_INTERPRETATION.md)."""
from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, Field, field_validator

Attendance = Literal["ATTENDING", "DECLINED", "MAYBE", "UNCLEAR"]


class DietaryItem(BaseModel):
    label: str = Field(min_length=1, max_length=80, description="Normalised requirement, e.g. 'Vegetarian', 'Nut allergy'")
    persons: int | None = Field(default=1, ge=1, le=50,
                                description="How many people have it. null = the whole party.")
    raw: str = Field(default="", max_length=300)

    @field_validator("label")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("empty label")
        return v


class Interpretation(BaseModel):
    attendance: Attendance
    plus_ones: int | None = Field(default=None, ge=0, le=20,
                                  description="Additional people the guest brings (not counting the guest). null if not stated.")
    dietary_requirements: list[DietaryItem] = Field(default_factory=list, max_length=20)
    no_dietary_requirements: bool = Field(default=False, description="Guest explicitly said they have none.")
    needs_clarification: bool = False
    contradictory: bool = False
    do_not_contact: bool = False
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(default="", max_length=400)
    interpreter: str = ""

    def public(self) -> dict:
        return self.model_dump()
