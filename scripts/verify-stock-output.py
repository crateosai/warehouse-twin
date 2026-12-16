"""Exercise a downstream reader using the same synthetic input as the importer tests."""

import json
from pathlib import Path
import subprocess
import tempfile

from jsonschema import Draft7Validator

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "verification/fixtures/master-records"


def run(script, *args):
    return subprocess.run(
        ["node", ROOT / "scripts" / script, *args],
        cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True,
    ).stdout


def main():
    schema = json.loads((ROOT / "schemas/stock-balance.schema.json").read_text())
    Draft7Validator.check_schema(schema)
    validator = Draft7Validator(schema)
    with tempfile.TemporaryDirectory() as directory:
        bundle = Path(directory) / "records"
        run("import-csv.mjs", EXAMPLE / "events.csv", EXAMPLE / "facility.json", bundle)
        result = json.loads(run("read-stock.mjs", bundle, "B-07", "BLUE"))
        validator.validate(result)
        if (result["site"], result["opening"], result["closing"]) != ("KESTREL", 18, 16):
            raise ValueError("Expected KESTREL B-07 BLUE to go from 18 to 16")
        if validator.is_valid({**result, "closing": "16"}):
            raise ValueError("Stock counts must be numeric")
        print(json.dumps(result))


if __name__ == "__main__":
    main()
