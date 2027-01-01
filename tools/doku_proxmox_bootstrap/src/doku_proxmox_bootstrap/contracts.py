"""The provisioning data contracts this package is authoritative for, and their structural check (#1152).

Each contract is `doku.<name>/<major>`, one closed JSON Schema file under schemas/. A producer checks what it emits, a
consumer what it reads, both with check(): a document of another major of the same contract is refused as such before
anything else. structure() interprets the subset of JSON Schema the files use; a keyword outside it makes the check fail, so a
file cannot promise a check this code does not make.
"""
import json
import re
from pathlib import Path

from . import Refused
from . import identity as machine

SCHEMAS = Path(__file__).resolve().parent / "schemas"
# Contract id → its schema file. What doku-netbox owns (doku.host-intent/1) is not here: its schema lives there.
CONTRACTS = {
    "doku.hardware-observation/1": "hardware-observation-1.schema.json",
    "doku.deployment-input/1": "deployment-input-1.schema.json",
    "doku.deployment-plan/1": "deployment-plan-1.schema.json",
    "doku.installation-result/1": "installation-result-1.schema.json",
    "doku.authorization-envelope/1": "authorization-envelope-1.schema.json",
    "doku.first-boot-report/1": "first-boot-report-1.schema.json",
    "doku.onsite-authorization/1": "onsite-authorization-1.schema.json",
}


KNOWN = {"$schema", "$id", "title", "description", "type", "additionalProperties", "required", "properties", "const",
         "enum", "pattern", "minimum", "minItems", "items", "minProperties", "maxLength"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
# Where a value is never repeated in a refusal: a private key or a password pasted by mistake must not reach a log.
UNSHOWN = ("$.ssh_public_keys", "$.secrets")


def _type_ok(value, expected):
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        if name == "integer":
            if isinstance(value, int) and not isinstance(value, bool):
                return True
        elif name == "number":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return True
        elif isinstance(value, TYPES[name]) and not (name != "boolean" and isinstance(value, bool)):
            return True
    return False


def ecma(pattern):
    """JSON Schema patterns are ECMA-262: an unescaped final $ is the end of the input, where Python's also matches
    before a final newline."""
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        return pattern[:-1] + r"\Z"
    return pattern


def structure(value, node, path="$"):
    """The reasons value does not follow node (a schema node of the supported subset)."""
    unknown = set(node) - KNOWN
    if unknown:
        raise ValueError(f"schema node {path} uses unsupported keywords {sorted(unknown)}")
    errors = []
    if "const" in node and value != node["const"]:
        return [f"{path}: must be {node['const']!r}"]
    shown = "(value not shown)" if path.startswith(UNSHOWN) else repr(value)
    if "enum" in node and value not in node["enum"]:
        return [f"{path}: must be one of {node['enum']}, not {shown}"]
    if "type" in node and not _type_ok(value, node["type"]):
        return [f"{path}: must be of type {node['type']}"]
    if isinstance(value, str) and "maxLength" in node and len(value) > node["maxLength"]:
        return [f"{path}: longer than {node['maxLength']} characters"]
    if isinstance(value, str) and "pattern" in node and not re.search(ecma(node["pattern"]), value):
        errors.append(f"{path}: {shown} does not match {node['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in node and value < node["minimum"]:
        errors.append(f"{path}: below {node['minimum']}")
    if isinstance(value, dict):
        for key in node.get("required", []):
            if key not in value:
                errors.append(f"{path}: {key} is missing")
        if node.get("additionalProperties") is False:
            errors += [f"{path}: unknown key {key}" for key in value if key not in node.get("properties", {})]
        if len(value) < node.get("minProperties", 0):
            errors.append(f"{path}: needs at least {node['minProperties']} key(s)")
        for key, child in node.get("properties", {}).items():
            if key in value:
                errors += structure(value[key], child, f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < node.get("minItems", 0):
            errors.append(f"{path}: needs at least {node['minItems']} item(s)")
        if "items" in node:
            for index, item in enumerate(value):
                errors += structure(item, node["items"], f"{path}[{index}]")
    return errors


def schema_file(contract):
    return SCHEMAS / CONTRACTS[contract]


def schema(contract):
    return json.loads(schema_file(contract).read_text())


# Where a contract carries a machine's identity: one of its two forms, never a mix (identity.py, #1294), a rule the
# schema's subset cannot state.
IDENTITY_AT = {
    "doku.deployment-input/1": ("target", "identity"),
    "doku.deployment-plan/1": ("bound", "system_identity"),
    "doku.authorization-envelope/1": ("device", "system_identity"),
    "doku.installation-result/1": ("device", "system_identity"),
}


def errors(document, contract):
    """Why document is not a `contract`: another major of it named as such, otherwise every structural reason, and the
    identity's form where it carries one."""
    name = contract.rsplit("/", 1)[0]
    seen = document.get("schema") if isinstance(document, dict) else None
    if isinstance(seen, str) and seen != contract and seen.startswith(name + "/"):
        return [f"$.schema: {seen} is another major of {name}; this code reads {contract} only"]
    found = structure(document, schema(contract))
    if not found and contract in IDENTITY_AT:
        outer, key = IDENTITY_AT[contract]
        found = machine.problems(document[outer][key], f"$.{outer}.{key}")
    return found


def check(document, contract, what):
    """document unchanged, or Refused with every reason."""
    found = errors(document, contract)
    if found:
        raise Refused(f"{what} is not a valid {contract}:\n  " + "\n  ".join(found))
    return document
