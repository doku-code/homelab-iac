#!/usr/bin/env python3
"""Windmill administration from the workstation (M009, ADR-005).

  scripts/windmill-admin.py bootstrap   replace the built-in administrator password, create the workspace and the
                                        automation token, give the workspace its read-only NetBox token
  scripts/windmill-admin.py push        publish the scripts and schedules of windmill/ (create or update; never
                                        delete); a schedule's `enabled` follows its file
  scripts/windmill-admin.py run <path> [json arguments]   run one script and print its result
  scripts/windmill-admin.py sso [e-mail ...]   sign-in through Authentik (ADR-017); the listed Authentik accounts
                                        become Windmill administrators at their first sign-in

Credentials come from the environment only and are never printed: WINDMILL_ADMIN_PASSWORD and NETBOX_READ_TOKEN
(bootstrap), PLANE_API_KEY (bootstrap, optional: the Plane reconciliation's variable), WINDMILL_TOKEN (push, run,
sso), SSO_WINDMILL_CLIENT_SECRET (sso). Store paths /windmill, /netbox, /plane and /authentik.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("WINDMILL_URL", "https://windmill.doku-lab.net")
WORKSPACE = "homelab"
ADMIN = "admin@windmill.dev"
BUILT_IN_PASSWORD = "changeme"  # public default of every new Windmill; bootstrap replaces it
LANGUAGES = {".py": "python3"}
# Script settings a .script.yaml may carry besides summary, description and kind (Windmill's script fields).
SCRIPT_SETTINGS = ("concurrent_limit", "concurrency_time_window_s", "timeout")
# Schedule fields a .schedule.yaml carries (Windmill's NewSchedule; `enabled` is set separately on update).
SCHEDULE_FIELDS = ("schedule", "timezone", "script_path", "args", "summary", "retry", "no_flow_overlap")
# Workspace variables written by bootstrap: path -> (environment name, description, required).
VARIABLES = {
    "f/netbox/read_token": ("NETBOX_READ_TOKEN", "Read-only NetBox API token of the account automation-read (written by make windmill-bootstrap)", True),
    "f/plane/api_key": ("PLANE_API_KEY", "Plane API key of the reconciliation f/plane/reconcile (Phase /plane, written by make windmill-bootstrap)", False),
}
AUTHENTIK = os.environ.get("AUTHENTIK_URL", "https://auth.doku-lab.net")


def die(message):
    print(f"windmill-admin: {message}", file=sys.stderr)
    sys.exit(2)


def call(method, path, token=None, body=None, expect=(200, 201)):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"{URL}/api{path}", data=data, method=method, headers={"Accept": "application/json"})
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status, text = response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        status, text = error.code, error.read().decode()
    if expect is not None and status not in expect:
        # Windmill's error bodies are short messages; they do not echo the request.
        die(f"{method} {path}: HTTP {status} {text[:300]}")
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def login(password):
    status, token = call("POST", "/auth/login", body={"email": ADMIN, "password": password}, expect=None)
    return token if status == 200 and isinstance(token, str) else None


def cmd_bootstrap():
    password = os.environ.get("WINDMILL_ADMIN_PASSWORD") or die("set WINDMILL_ADMIN_PASSWORD in the environment (store path /windmill)")
    os.environ.get("NETBOX_READ_TOKEN") or die("set NETBOX_READ_TOKEN in the environment (store path /netbox)")
    if len(password) < 16 or password == BUILT_IN_PASSWORD:
        die("WINDMILL_ADMIN_PASSWORD must be a real password of at least 16 characters")
    session = login(password)
    if session is None:
        session = login(BUILT_IN_PASSWORD) or die("neither the stored password nor the built-in one is accepted")
        call("POST", "/users/setpassword", session, {"password": password})
        session = login(password) or die("the new password is not accepted")
        print(f"{ADMIN}: built-in password replaced")
    else:
        print(f"{ADMIN}: password already set")
    if login(BUILT_IN_PASSWORD) is not None:
        die("the built-in password still works")

    _, exists = call("POST", "/workspaces/exists", session, {"id": WORKSPACE})
    if exists is True:
        print(f"workspace {WORKSPACE}: exists")
    else:
        call("POST", "/workspaces/create", session, {"id": WORKSPACE, "name": WORKSPACE})
        print(f"workspace {WORKSPACE}: created")

    for path, (name, description, required) in VARIABLES.items():
        value = os.environ.get(name)
        if not value:
            if required:
                die(f"set {name} in the environment")
            print(f"variable {path}: {name} not in the environment, left as it is")
            continue
        folder = path.split("/")[1]
        status, _ = call("GET", f"/w/{WORKSPACE}/folders/get/{folder}", session, expect=None)
        if status != 200:
            call("POST", f"/w/{WORKSPACE}/folders/create", session, {"name": folder})
        status, _ = call("GET", f"/w/{WORKSPACE}/variables/get/{path}", session, expect=None)
        if status == 200:
            call("POST", f"/w/{WORKSPACE}/variables/update/{path}", session, {"value": value, "is_secret": True, "description": description})
            print(f"variable {path}: updated")
        else:
            call("POST", f"/w/{WORKSPACE}/variables/create", session, {"path": path, "value": value, "is_secret": True, "description": description})
            print(f"variable {path}: created")

    if os.environ.get("WINDMILL_TOKEN"):
        print("automation access already in the store (WINDMILL_TOKEN), nothing created")
        return
    _, token = call("POST", "/users/tokens/create", session, {"label": "homelab-iac workstation (store path /windmill)"})
    stored = subprocess.run([sys.executable, str(ROOT / "scripts/secrets.py"), "set", "/windmill"], input=f"WINDMILL_TOKEN={token}\n", text=True)
    if stored.returncode != 0:
        die("the token was created but not stored; delete it in Windmill (account settings) and run again")
    print("automation token: created and stored")


def local_scripts():
    """path in Windmill -> (file, metadata) for every script under windmill/."""
    found = {}
    for source in sorted((ROOT / "windmill").glob("[fu]/**/*")):
        if source.suffix in LANGUAGES:
            metadata = yaml.safe_load(source.with_suffix(".script.yaml").read_text())
            found[str(source.relative_to(ROOT / "windmill").with_suffix(""))] = (source, metadata)
    return found


def local_schedules():
    """path in Windmill -> definition for every windmill/**/<name>.schedule.yaml."""
    found = {}
    for source in sorted((ROOT / "windmill").glob("[fu]/**/*.schedule.yaml")):
        found[str(source.relative_to(ROOT / "windmill")).removesuffix(".schedule.yaml")] = yaml.safe_load(source.read_text())
    return found


def cmd_push():
    token = os.environ.get("WINDMILL_TOKEN") or die("set WINDMILL_TOKEN in the environment (store path /windmill)")
    for path, (source, metadata) in local_scripts().items():
        content = source.read_text()
        status, current = call("GET", f"/w/{WORKSPACE}/scripts/get/p/{path}", token, expect=None)
        settings = {key: metadata[key] for key in SCRIPT_SETTINGS if key in metadata}
        wanted = (content, metadata["summary"], metadata["description"], settings)
        if status == 200 and (current["content"], current["summary"], current["description"],
                              {key: current.get(key) for key in settings}) == wanted:
            print(f"{path}: unchanged")
            continue
        # The form (argument names, types, defaults) is derived from the signature of main().
        body = {"path": path, "summary": metadata["summary"], "description": metadata["description"], "content": content,
                "language": LANGUAGES[source.suffix], "kind": metadata.get("kind", "script"), "schema": signature_schema(content),
                **settings}
        if status == 200:
            body["parent_hash"] = current["hash"]
        call("POST", f"/w/{WORKSPACE}/scripts/create", token, body)
        print(f"{path}: {'updated' if status == 200 else 'created'} ({hashlib.sha256(content.encode()).hexdigest()[:12]})")
    for path, definition in local_schedules().items():
        fields = {key: definition[key] for key in SCHEDULE_FIELDS if key in definition}
        enabled = definition.get("enabled") is True
        status, current = call("GET", f"/w/{WORKSPACE}/schedules/get/{path}", token, expect=None)
        if status != 200:
            call("POST", f"/w/{WORKSPACE}/schedules/create", token, {"path": path, "is_flow": False, "enabled": enabled, **fields})
            print(f"schedule {path}: created ({'enabled' if enabled else 'disabled'})")
            continue
        if {key: current.get(key) for key in fields} != fields:
            call("POST", f"/w/{WORKSPACE}/schedules/update/{path}", token, {k: v for k, v in fields.items() if k != "script_path"})
            print(f"schedule {path}: updated")
        if current.get("enabled") is not enabled:
            call("POST", f"/w/{WORKSPACE}/schedules/setenabled/{path}", token, {"enabled": enabled})
            print(f"schedule {path}: {'enabled' if enabled else 'disabled'}")
        else:
            print(f"schedule {path}: {'enabled' if enabled else 'disabled'}, unchanged")


def signature_schema(content):
    """The form of a script: the arguments of main() with their type and default (strings, integers, booleans)."""
    import ast
    main = next(node for node in ast.parse(content).body if isinstance(node, ast.FunctionDef) and node.name == "main")
    types = {"str": "string", "int": "integer", "bool": "boolean", "float": "number"}
    defaults = [None] * (len(main.args.args) - len(main.args.defaults)) + list(main.args.defaults)
    properties, required = {}, []
    for argument, default in zip(main.args.args, defaults):
        annotation = getattr(argument.annotation, "id", "str")
        properties[argument.arg] = {"type": types.get(annotation, "string"), "description": ""}
        if default is None:
            required.append(argument.arg)
        else:
            properties[argument.arg]["default"] = ast.literal_eval(default)
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": properties, "required": required}


def cmd_run(args):
    if not args:
        die("usage: windmill-admin.py run <path> [json arguments]")
    token = os.environ.get("WINDMILL_TOKEN") or die("set WINDMILL_TOKEN in the environment (store path /windmill)")
    arguments = json.loads(args[1]) if len(args) > 1 else {}
    _, job = call("POST", f"/w/{WORKSPACE}/jobs/run/p/{args[0]}", token, arguments)
    for _ in range(120):
        status, result = call("GET", f"/w/{WORKSPACE}/jobs_u/completed/get_result_maybe/{job}", token, expect=None)
        if status == 200 and result.get("completed"):
            print(json.dumps(result["result"], indent=1))
            sys.exit(0 if result.get("success") else 1)
        time.sleep(2)
    die(f"job {job} did not finish within four minutes")


def sso_client(secret):
    """The entry Windmill's own settings page writes for Authentik (instance settings, key `oauths`)."""
    base = f"{AUTHENTIK}/application/o"
    return {"id": "windmill", "secret": secret, "display_name": "Authentik", "pkce": True,
            "login_config": {"auth_url": f"{base}/authorize/", "token_url": f"{base}/token/", "userinfo_url": f"{base}/userinfo/",
                             "scopes": ["openid", "profile", "email"]},
            "connect_config": {"auth_url": f"{base}/authorize/", "token_url": f"{base}/token/", "scopes": ["openid"]}}


def cmd_sso(emails):
    token = os.environ.get("WINDMILL_TOKEN") or die("set WINDMILL_TOKEN in the environment (store path /windmill)")
    secret = os.environ.get("SSO_WINDMILL_CLIENT_SECRET") or die("set SSO_WINDMILL_CLIENT_SECRET in the environment (store path /authentik)")
    _, current = call("GET", "/settings/global/oauths", token)
    clients = dict(current) if isinstance(current, dict) else {}
    wanted = sso_client(secret)
    if clients.get("authentik") == wanted:
        print("sign-in through Authentik: already configured")
    else:
        clients["authentik"] = wanted  # other sign-in clients, if any, are kept
        call("POST", "/settings/global/oauths", token, {"value": clients})
        print("sign-in through Authentik: configured")
    # People who sign in for the first time join the workspace; Authentik decides who may sign in at all.
    call("POST", f"/w/{WORKSPACE}/workspaces/edit_auto_invite", token, {"auto_add": True, "invite_all": True, "operator": False})
    print(f"workspace {WORKSPACE}: new accounts are added automatically")
    # Windmill knows people by e-mail address and cannot read Authentik's groups in this edition, so its
    # administrators are named here. The built-in administrator keeps its password.
    for email in emails:
        if email == ADMIN:
            die(f"{ADMIN} is the local administrator and stays a password account")
        _, exists = call("GET", f"/users/exists/{email}", token)
        if exists is True:
            call("POST", f"/users/update/{email}", token, {"is_super_admin": True})
            # An account signs in one way only; these are declared as Authentik accounts.
            call("POST", f"/users/set_login_type/{email}", token, {"login_type": "authentik"})
            print(f"{email}: administrator, signs in through Authentik (account existed)")
        else:
            call("POST", "/users/create", token, {"email": email, "super_admin": True, "login_type": "authentik", "skip_email": True})
            print(f"{email}: administrator, signs in through Authentik")


def main(argv):
    if not argv or argv[0] not in ("bootstrap", "push", "run", "sso"):
        die("usage: windmill-admin.py bootstrap | push | run <path> [json arguments] | sso [e-mail ...]")
    if argv[0] == "bootstrap":
        cmd_bootstrap()
    elif argv[0] == "push":
        cmd_push()
    elif argv[0] == "sso":
        cmd_sso(argv[1:])
    else:
        cmd_run(argv[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
