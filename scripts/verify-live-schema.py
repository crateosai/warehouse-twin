import json
from pathlib import Path

from jsonschema import Draft7Validator, FormatChecker


root = Path(__file__).resolve().parent.parent
schema = json.loads((root / "schemas/live-v1.schema.json").read_text())
fixtures = json.loads((root / "schemas/fixtures/live-v1.json").read_text())
Draft7Validator.check_schema(schema)
for name in ("snapshot", "history", "pickFrame", "statusFrame", "resetFrame", "ingest"):
    validator = Draft7Validator(
        {"$ref": f"#/definitions/{name}", "definitions": schema["definitions"]},
        format_checker=FormatChecker(),
    )
    validator.validate(fixtures[name])
    print(f"Live v1 {name} fixture valid")
