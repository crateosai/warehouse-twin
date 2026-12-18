"""The facility schema's optional master records, and the ASNs a generated day writes.

The records example is the synthetic fixture the app tests import. Each schema rule has a
negative case: a record the published schema must refuse.
"""

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft7Validator, FormatChecker

import validate as validate_mod

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "schemas/facility.schema.json").read_text())
EXAMPLE = json.loads((ROOT / "verification/fixtures/master-records/facility.json").read_text())


def errors(document, definition: str | None = None) -> list[str]:
    schema = SCHEMA if definition is None else {"$ref": f"#/definitions/{definition}", "definitions": SCHEMA["definitions"]}
    return [error.message for error in Draft7Validator(schema, format_checker=FormatChecker()).iter_errors(document)]


def test_records_example_matches_the_published_schema():
    Draft7Validator.check_schema(SCHEMA)
    assert errors(EXAMPLE) == []
    master = EXAMPLE["master"]
    # Attributes the schema does not name stay valid: items, orders, locations, ASN lines, blocks.
    assert {"ti", "hi", "packLevels"} <= set(master["skus"]["BLUE"])
    assert "customers" in master and "lot" in master["asns"]["ASN-1"]["lines"][0]


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m["inventoryDetail"][0].pop("qty"),
        lambda m: m["inventoryDetail"][0].update(qty=1.5),
        lambda m: m["inventoryDetail"][0].update(lot=2611),
        lambda m: m.update(inventoryDetail={"B-07|BLUE": 18}),
        lambda m: m["asns"]["ASN-1"].pop("lines"),
        lambda m: m["asns"]["ASN-1"]["lines"][0].pop("sku"),
        lambda m: m["asns"]["ASN-1"]["lines"][0].update(pallets=-1),
        lambda m: m["asns"]["ASN-1"].update(appointment="2026-11-03T13:00:00Z"),
    ],
    ids=[
        "detail-without-qty", "detail-fractional-qty", "detail-numeric-lot", "detail-map",
        "asn-without-lines", "asn-line-without-sku", "asn-negative-pallets", "asn-text-appointment",
    ],
)
def test_schema_refuses_malformed_master_records(change):
    document = copy.deepcopy(EXAMPLE)
    change(document["master"])
    assert errors(document)


def test_generated_day_writes_its_asns(small_run):
    ctx, _, master, events, _ = small_run
    asns = master["asns"]
    assert sorted(asns) == sorted(ctx.master.asns)
    for asn_id, asn in asns.items():
        assert errors(asn, "asn") == []
        trailer = master["trailers"][asn["trailerId"]]
        assert trailer["direction"] == "IN" and trailer["asnId"] == asn_id
        assert asn["doorId"] in master["locations"]
        assert all(line["sku"] in master["skus"] and line["kind"] in ("PALLET", "CASE") for line in asn["lines"])
    assert validate_mod._referential_integrity(master, events) == []


def test_generator_refuses_an_asn_on_an_outbound_trailer_or_for_an_unknown_sku(small_run):
    _, _, master, events, _ = small_run
    master = copy.deepcopy(master)
    asn_id, asn = sorted(master["asns"].items())[0]
    master["trailers"][asn["trailerId"]]["direction"] = "OUT"
    asn["lines"][0]["sku"] = "SKU-UNKNOWN"
    problems = validate_mod._referential_integrity(master, events)
    assert f"asn {asn_id}: trailer '{asn['trailerId']}' is not its inbound trailer" in problems
    assert f"asn {asn_id}: unknown sku 'SKU-UNKNOWN'" in problems


@pytest.mark.parametrize("case", json.loads((ROOT / "verification/fixtures/master-records/transport-cases.json").read_text()))
def test_transport_contract(case):
    document = copy.deepcopy(EXAMPLE)
    document["master"][case["block"]][case["id"]][case["field"]] = case["value"]
    assert (not errors(document)) == case["valid"]


def test_generator_rejects_picking_bin_as_receiving_door(small_run):
    _, _, master, events, _ = small_run
    master = copy.deepcopy(master)
    asn = next(iter(master["asns"].values()))
    asn["doorId"] = next(key for key, loc in master["locations"].items() if loc["type"] == "EACH_PICK")
    assert any("DOCK_IN" in problem for problem in validate_mod._referential_integrity(master, events))


def test_generator_rejects_ledger_picks_with_no_matching_event(small_run):
    _, meta, master, events, handling = small_run
    original = next(row for row in handling if row["type"] == "PICK" and row.get("orderLineId"))
    # Keep the original event IDs and times. Only the phantom pick's line differs.
    phantom = {**original, "id": "SYNTHETIC-EXTRA-PICK", "orderLineId": "SYNTHETIC-NO-EVENT"}
    problems = validate_mod.validate_bundle(meta=meta, master=master, events=events, handling=[*handling, phantom])
    assert "handling ledger disagrees with event log for SYNTHETIC-NO-EVENT: " + f"{phantom['qty']} vs 0 units" in problems
