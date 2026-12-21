"""Official ITR JSON schemas, as published on the e-filing portal, and validation against them."""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft4Validator

SCHEMA_DIR = Path(__file__).parent.parent / "schemas" / "itr"

SCHEMAS = {
    ("ITR-1", "2026"): "ITR-1_2026_Main_V1.1.json",
    ("ITR-2", "2026"): "ITR-2_2026_Main_V1.2.json",
}


@lru_cache
def validator(form: str, assessment_year: str) -> Draft4Validator:
    schema = json.loads((SCHEMA_DIR / SCHEMAS[(form, assessment_year)]).read_text())
    return Draft4Validator(schema)


def schema_errors(doc: dict, form: str, assessment_year: str) -> list[str]:
    v = validator(form, assessment_year)
    return [
        f"{'/'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
        for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))
    ]
