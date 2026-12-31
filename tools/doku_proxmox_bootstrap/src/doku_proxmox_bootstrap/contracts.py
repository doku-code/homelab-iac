"""The provisioning data contracts this package is authoritative for, and their structural check (#1152).

Each contract is `doku.<name>/<major>`, one closed JSON Schema file under schemas/. A producer checks what it emits, a
consumer what it reads, both with check(): a document of another major of the same contract is refused as such before
anything else. The structure is that of deployment_input.structure (the subset of JSON Schema the files use; a keyword
outside it makes the check fail, so a file cannot promise a check this code does not make).
"""
import json
from pathlib import Path

from . import Refused
from .deployment_input import structure

SCHEMAS = Path(__file__).resolve().parent / "schemas"
# Contract id → its schema file. What doku-netbox owns (doku.host-intent/1) is not here: its schema lives there.
CONTRACTS = {
    "doku.hardware-observation/1": "hardware-observation-1.schema.json",
    "doku.deployment-input/1": "deployment-input-1.schema.json",
    "doku.deployment-plan/1": "deployment-plan-1.schema.json",
    "doku.installation-result/1": "installation-result-1.schema.json",
}


def schema_file(contract):
    return SCHEMAS / CONTRACTS[contract]


def schema(contract):
    return json.loads(schema_file(contract).read_text())


def errors(document, contract):
    """Why document is not a `contract`: another major of it named as such, otherwise every structural reason."""
    name = contract.rsplit("/", 1)[0]
    seen = document.get("schema") if isinstance(document, dict) else None
    if isinstance(seen, str) and seen != contract and seen.startswith(name + "/"):
        return [f"$.schema: {seen} is another major of {name}; this code reads {contract} only"]
    return structure(document, schema(contract))


def check(document, contract, what):
    """document unchanged, or Refused with every reason."""
    found = errors(document, contract)
    if found:
        raise Refused(f"{what} is not a valid {contract}:\n  " + "\n  ".join(found))
    return document
