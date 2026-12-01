"""Dietary vocabulary shared by the rules interpreter and the LLM post-validator."""
from __future__ import annotations
import re

# (canonical label, regex). Order matters: more specific first.
PATTERNS: list[tuple[str, str]] = [
    ("Vegan", r"\bvegan\b|\bplant[- ]based\b"),
    ("Vegetarian", r"\bvegetarian\b|\bveggie\b|\bpure veg\b|\bveg only\b|\bveg\b(?! ?curry)"),
    ("Jain", r"\bjain\b"),
    ("Gluten-free", r"gluten|\bceliac\b|\bcoeliac\b"),
    ("Lactose-intolerant", r"lactose"),
    ("Dairy-free", r"\bdairy\b|\bmilk (?:allergy|free)\b|\bno milk\b"),
    ("Peanut allergy", r"\bpeanut"),
    ("Nut allergy", r"\bnuts?\b(?! ?meg)|\btree nut|\bcashew|\balmond|\bwalnut"),
    ("Egg-free", r"\begg(?:s|less)?\b(?! ?plant)"),
    ("Shellfish allergy", r"shellfish|\bprawn|\bshrimp|\bcrab\b|\blobster"),
    ("Pescatarian", r"pescatarian|pescetarian"),
    ("Halal", r"\bhalal\b"),
    ("Kosher", r"\bkosher\b"),
    ("No pork", r"\bpork\b|\bham\b|\bbacon\b"),
    ("No beef", r"\bbeef\b"),
    ("No alcohol", r"\bteetotal|\bno alcohol|\balcohol[- ]free"),
    ("Diabetic", r"\bdiabet"),
    ("No onion/garlic", r"\bonion|\bgarlic"),
    ("Soy-free", r"\bsoy\b|\bsoya\b"),
]
CANON = {label for label, _ in PATTERNS}

NEG_CTX = re.compile(r"(?:not|n't|never|isn't|aren't)\s+(?:a\s+|an\s+)?(?:strictly\s+)?$")


def canonical_label(raw: str) -> str:
    """Map free text from an LLM onto the vocabulary where possible, else tidy title-case."""
    t = " ".join(raw.strip().split())
    for label, rx in PATTERNS:
        if re.search(rx, t, re.I):
            return label
    return t[:80].capitalize() if t else t
