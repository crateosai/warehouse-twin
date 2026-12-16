"""The run records the facility schema describes under ``meta``: the day a run was given, its
roster, the labour standards file it named and its stock check. Each block has a record the
published schema accepts and malformed ones it must refuse."""

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft7Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "schemas/facility.schema.json").read_text())
META = SCHEMA["properties"]["meta"]["properties"]

GOOD = {
    "orderBook": {
        "kind": "store", "digest": "460410f41fb74bad", "orders": 360, "lines": 15081, "units": 39434,
        "routes": 5, "trucks": 40, "stores": 360,
    },
    "shifts": {
        "people": {
            "CA-01": {
                "role": "CART_PICKER", "shift": "early", "start": 1781503200000, "end": 1781533800000, "staysOn": False,
                "gaps": [
                    {"kind": "break", "paid": True, "scheduled": 1781510400000, "minutes": 15.0, "start": 1781511010730, "end": 1781511910730},
                    {"kind": "lunch", "paid": False, "scheduled": 1781517600000, "minutes": 30.0},
                ],
            },
        },
        "shifts": {"early": {"start": 1781503200000, "end": 1781533800000}},
        "crew": {"early": {"CART_PICKER": 10}},
        "moves": True,
    },
    "standardsFile": {"name": "store-day", "digest": "919448e4692e8db7", "derived": ["wrap_ms", "load_ms"]},
    "stockCheck": {"A": {"open": 10, "received": 4, "picked": 3, "close": 11, "at": {"EACH_PICK": 5, "RACK_RESERVE": 6}}},
}


def errors(block: str, document) -> list[str]:
    schema = {**META[block], "definitions": SCHEMA["definitions"]}
    return [error.message for error in Draft7Validator(schema, format_checker=FormatChecker()).iter_errors(document)]


@pytest.mark.parametrize("block", sorted(GOOD))
def test_the_schema_accepts_each_run_record(block):
    assert errors(block, GOOD[block]) == []
    # Open to what a producer adds. A stock check's own keys are its stock classes.
    extended = copy.deepcopy(GOOD[block])
    (extended["A"] if block == "stockCheck" else extended)["sitePlan"] = "north"
    assert errors(block, extended) == []


def test_run_records_are_optional():
    assert not {"orderBook", "shifts", "standards", "standardsFile", "stockCheck"} & set(SCHEMA["properties"]["meta"]["required"])


@pytest.mark.parametrize(
    "block, change",
    [
        ("orderBook", lambda d: d.pop("digest")),
        ("orderBook", lambda d: d.update(orders=-1)),
        ("shifts", lambda d: d.pop("people")),
        ("shifts", lambda d: d["people"]["CA-01"].pop("role")),
        ("shifts", lambda d: d["people"]["CA-01"].update(start="06:00")),
        ("shifts", lambda d: d["people"]["CA-01"]["gaps"][0].pop("paid")),
        ("standardsFile", lambda d: d.pop("derived")),
        ("standardsFile", lambda d: d.update(digest="919448E4692E8DB7")),
        ("standardsFile", lambda d: d.update(digest="/private/input/my-site.json")),
        ("standardsFile", lambda d: d.update(derived=["wrap_ms", "wrap_ms"])),
        ("stockCheck", lambda d: d["A"].pop("close")),
        ("stockCheck", lambda d: d["A"].update(open="many")),
    ],
)
def test_the_schema_refuses_a_malformed_run_record(block, change):
    document = copy.deepcopy(GOOD[block])
    change(document)
    assert errors(block, document)
