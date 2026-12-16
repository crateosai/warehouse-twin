import argparse
import gzip
import hashlib
import json
from pathlib import Path

from jsonschema import Draft7Validator, FormatChecker

EPCIS_SCHEMA_SHA256 = "0f46ff694efffd8d8ce840a33dfde84228add11b516b8b258f3200740ae210af"
ROOT = Path(__file__).resolve().parent.parent


def validate(validator: Draft7Validator, data, file: Path) -> None:
    error = next(validator.iter_errors(data), None)
    if error is not None:
        raise SystemExit(f"{file} at {error.json_path}: {error.message}")


parser = argparse.ArgumentParser(description="Validate Twin datasets against the published GS1 and Twin schemas.")
parser.add_argument("epcis_schema", type=Path)
parser.add_argument("bundles", nargs="+", type=Path)
args = parser.parse_args()
gs1 = args.epcis_schema.read_bytes()
if hashlib.sha256(gs1).hexdigest() != EPCIS_SCHEMA_SHA256:
    raise SystemExit("EPCIS schema does not match the pinned GS1 EPCIS 2.0.1 artifact")

checker = FormatChecker()
epcis_validator = Draft7Validator(json.loads(gs1), format_checker=checker)
facility_validator = Draft7Validator(json.loads((ROOT / "schemas/facility.schema.json").read_text()), format_checker=checker)

for bundle in args.bundles:
    facility_file = bundle / "facility.json"
    facility = json.loads(facility_file.read_text())
    validate(facility_validator, facility, facility_file)
    events_file = bundle / "events.epcis.json"
    if facility["meta"]["encoding"] == "gzip":
        events_file = events_file.with_suffix(".json.gz")
        with gzip.open(events_file, "rt") as stream:
            events = json.load(stream)
    else:
        events = json.loads(events_file.read_text())
    validate(epcis_validator, events, events_file)
    print(f"{bundle}: facility schema and {len(events['epcisBody']['eventList'])} EPCIS events valid")
