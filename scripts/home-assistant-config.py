#!/usr/bin/env python3
"""Home Assistant configuration from Git (TASK-040): the packages in services/home-assistant/packages.

  push    copy every package into /config/packages on the VM (Git owns that directory: a package removed from Git is
          removed there), make sure configuration.yaml loads the directory, let Home Assistant check the whole
          configuration, then reload what the packages define. Adding the include line needs one restart of Home
          Assistant Core, done only with --restart-approved.
  status  read only: the automations and scripts Home Assistant has loaded from the packages.

The VM is a Home Assistant OS appliance with no SSH user: files go through the Proxmox guest agent into the
`homeassistant` container. Reloads and status use the REST API with HOME_ASSISTANT_TOKEN (secret store path
/home-assistant, a long-lived token of the local-only `automation` user), e.g.
  scripts/secrets.py run /home-assistant -- make home-assistant-config HOME_ASSISTANT_CONFIG_APPROVED=yes
"""
import json
import os
import pathlib
import shlex
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule (scripts/http_json.py)
PACKAGES = ROOT / "services/home-assistant/packages"
NODE, VMID, URL = "192.168.0.10", "390", "http://192.168.0.91"
INCLUDE = "homeassistant:\n  packages: !include_dir_named packages\n"
RELOAD = ("input_boolean", "script", "automation")


def die(message):
    sys.exit(f"home-assistant-config: {message}")


def guest(*argv, stdin=None):
    """Run a command in the VM through the guest agent; return its standard output."""
    remote = ["qm", "guest", "exec", VMID, "--timeout", "300"] + (["--pass-stdin", "1"] if stdin is not None else [])
    # ssh hands the remote shell one string: quote every word so `sh -c '...'` arrives whole.
    cmd = ["ssh", "-o", "BatchMode=yes", f"root@{NODE}", shlex.join(remote + ["--", *argv])]
    result = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    if result.returncode != 0:
        die(f"guest agent: {result.stderr.strip()[:300]}")
    reply = json.loads(result.stdout)
    if reply.get("exitcode", 1) != 0:
        die(f"{' '.join(argv[:4])} failed: {(reply.get('err-data') or reply.get('out-data') or '').strip()[:600]}")
    return reply.get("out-data", "")


def container(script, stdin=None):
    return guest("docker", "exec", "-i", "homeassistant", "sh", "-c", script, stdin=stdin)


def api(method, path, body=None):
    token = os.environ.get("HOME_ASSISTANT_TOKEN")
    if not token:
        die("HOME_ASSISTANT_TOKEN is not set (scripts/secrets.py run /home-assistant -- ...)")
    try:
        answer = http_json.request(method, f"{URL}{path}", body=body, auth=f"Bearer {token}", accept=None,
                                   headers={"Content-Type": "application/json"})
    except http_json.RedirectRefused as error:
        die(f"{method} {path}: {error.reason}")
    return answer.ok(f"{URL}{path}").json(invalid="raise")


def push(restart_approved):
    files = sorted(PACKAGES.glob("*.yaml"))
    if not files:
        die(f"no package in {PACKAGES}")
    container("mkdir -p /config/packages")
    for path in files:
        container(f"cat > /config/packages/.{path.name}.new && mv /config/packages/.{path.name}.new /config/packages/{path.name}",
                  stdin=path.read_text())
        print(f"copied {path.name}")
    wanted = {p.name for p in files}
    for name in container("ls /config/packages").split():
        if name.endswith(".yaml") and name not in wanted:
            container(f"rm -f /config/packages/{name}")
            print(f"removed {name} (not in Git)")

    config = container("cat /config/configuration.yaml")
    restart = False
    if "!include_dir_named packages" not in config:
        if any(line.startswith("homeassistant:") for line in config.splitlines()):
            die("configuration.yaml already has a homeassistant: block; add `packages: !include_dir_named packages` to it by hand")
        if not restart_approved:
            die("configuration.yaml does not load the packages yet: adding it restarts Home Assistant Core once; "
                "run again with --restart-approved")
        container("cp /config/configuration.yaml /config/configuration.yaml.before-packages && "
                  "cat - /config/configuration.yaml.before-packages > /config/configuration.yaml",
                  stdin=INCLUDE + "\n")
        restart = True
        print("configuration.yaml loads /config/packages (previous file kept as configuration.yaml.before-packages)")

    guest("ha", "core", "check")
    print("configuration valid (ha core check)")
    if restart:
        guest("ha", "core", "restart")
        print("Home Assistant Core restarted")
    else:
        for domain in RELOAD:
            api("POST", f"/api/services/{domain}/reload", {})
        print(f"reloaded {', '.join(RELOAD)}")


def status():
    states = api("GET", "/api/states")
    for state in sorted(states, key=lambda s: s["entity_id"]):
        if state["entity_id"].split(".")[0] in ("automation", "script", "input_boolean"):
            print(f"{state['entity_id']:45} {state['state']:5} {state['attributes'].get('friendly_name', '')}")


def main(argv):
    if argv[:1] == ["push"]:
        push("--restart-approved" in argv[1:])
    elif argv == ["status"]:
        status()
    else:
        die("usage: home-assistant-config.py push [--restart-approved] | status")


if __name__ == "__main__":
    main(sys.argv[1:])
