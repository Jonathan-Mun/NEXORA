"""Valide les exemples : *.valid.json doit passer, *.invalid.json doit échouer."""
import json, sys
from pathlib import Path
from jsonschema import Draft202012Validator

root = Path(__file__).resolve().parent.parent / "protocols"
ok = True
for schema_file in sorted(root.glob("*.schema.json")):
    name = schema_file.name.split(".")[0]
    validator = Draft202012Validator(json.loads(schema_file.read_text()))
    for kind, should_pass in (("valid", True), ("invalid", False)):
        for ex in sorted((root / "examples").glob(f"{name}.{kind}*.json")):
            passes = not list(validator.iter_errors(json.loads(ex.read_text())))
            good = passes == should_pass
            ok &= good
            print(("OK  " if good else "FAIL"), ex.name)
sys.exit(0 if ok else 1)
