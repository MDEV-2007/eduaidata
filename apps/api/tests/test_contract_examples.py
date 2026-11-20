"""The synthetic example payloads and the envelope schema agree with the v1.5.0 YAML contracts.

No dependency on a JSON-Schema library: the checks below are the ones that matter (field
allowlists, required fields, types, envelope keys)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import yaml

CONTRACTS = Path(__file__).resolve().parents[3] / "data" / "contracts" / "ilmildizi"
EXAMPLES = json.loads((CONTRACTS / "examples" / "v1.5.0.synthetic.json").read_text("utf-8"))
SCHEMA = json.loads((CONTRACTS / "eduexport.v1.5.0.envelope.schema.json").read_text("utf-8"))
RECORD_DATASETS = ("assessment_attempts", "question_responses")
TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "date": (str,),
}


def _contract(name: str) -> dict[str, Any]:
    spec: dict[str, Any] = yaml.safe_load((CONTRACTS / f"{name}.v1.5.0.yaml").read_text("utf-8"))
    return spec


def test_record_examples_match_the_yaml_contracts() -> None:
    for dataset in RECORD_DATASETS:
        fields = {f["name"]: f for f in _contract(dataset)["fields"]}
        for key in (dataset, f"{dataset}_changes"):
            page = EXAMPLES.get(key)
            if page is None:
                continue
            assert page["is_synthetic"] is True and page["contract"] == dataset
            for record in page["records"]:
                assert set(record) <= set(fields), set(record) - set(fields)
                for name, spec in fields.items():
                    value = record.get(name)
                    if value is None:
                        assert spec.get("required", True) is False or name == "source_revision", (
                            name
                        )
                        continue
                    assert isinstance(value, TYPES[spec["type"]]), name
                    if spec["type"] == "date":
                        date.fromisoformat(value)


def test_manifest_example_lists_exactly_the_contract_fields() -> None:
    manifest = EXAMPLES["manifest"]
    assert manifest["contract"] == "manifest" and manifest["is_synthetic"] is True
    for dataset in RECORD_DATASETS:
        contract_fields = {f["name"] for f in _contract(dataset)["fields"]} - {"source_revision"}
        assert set(manifest["datasets"][dataset]["fields"]) == contract_fields
        assert manifest["datasets"][dataset]["modes"] == ["snapshot", "changes"]


def test_every_example_has_the_envelope_the_schema_requires() -> None:
    common = set(SCHEMA["$defs"]["common"]["required"])
    page_keys = set(SCHEMA["$defs"]["page"]["required"])
    allowed = set(SCHEMA["$defs"]["page"]["properties"]["contract"]["enum"])
    for key, body in EXAMPLES.items():
        if key.startswith("_"):
            continue
        assert common <= set(body), key
        if body["contract"] == "manifest":
            assert set(SCHEMA["$defs"]["manifest"]["required"]) <= set(body)
        else:
            assert page_keys <= set(body) and body["contract"] in allowed, key
            assert len(body["records"]) <= 5000
