#!/usr/bin/env bash
# Regenerates root-plan-create.json (MACHINE=live-discovery: root-plan-live-discovery.json; MACHINE=installer:
# root-plan-installer.json): `tofu show -json` of a
# create plan of the real root terraform/stacks/disposable-vm for the fixture lease (lease.json), offline.
#
# The root is copied to a temporary directory; for that copy only, the module source may be rewritten to a local
# mirror of doku-tofu-modules (MODULES_MIRROR=/path/to/doku-tofu-modules.git), never in the repository. The real
# bpg/proxmox provider plans against https://proxmox.invalid:8006/ with a dummy token and -refresh=false: Proxmox
# is never contacted (the .invalid name does not resolve, though looking it up may reach the local resolver); init
# downloads the provider from the registry and the module from its source (or the mirror); no state is written.
# Only the sections the guard and doku-netbox read are kept (no configuration block, which would carry the
# mirror path, no timestamp).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"
machine="${MACHINE:-standard}"
case "$machine" in standard) out=root-plan-create.json ;; live-discovery|installer) out="root-plan-$machine.json" ;; *) echo "MACHINE: standard, live-discovery or installer" >&2; exit 2 ;; esac
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
cp -r "$repo/terraform/stacks/disposable-vm" "$work/root"
if [ -n "${MODULES_MIRROR:-}" ]; then
  # Plain string replacement of a percent-encoded path: no sed, so no character in the path breaks it.
  python3 - "$work/root/main.tf" "$MODULES_MIRROR" <<'PY'
import sys, urllib.parse
path, mirror = sys.argv[1], urllib.parse.quote(sys.argv[2])  # a URL path: "#" and the like percent-encoded
text = open(path).read()
source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//"
assert text.count(source) == 1, "module source not found exactly once"
open(path, "w").write(text.replace(source, f"git::file://{mirror}//"))
PY
fi
python3 - "$here/lease.json" "$work/vars.json" "$machine" <<'PY'
import json, sys
lease = json.load(open(sys.argv[1]))
machine = {} if sys.argv[3] == "standard" else {"machine": sys.argv[3]}
json.dump({**machine, "name": lease["name"], "vmid": lease["vmid"], "address": lease["address"], "node": "pve-lab",
           "size": "medium" if machine else "small",
           "lease_id": lease["lease_id"], "image_id": "media:import/20261201-debian-13-genericcloud-amd64.qcow2",
           "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureFixtureFixtureFixtureFixtureFixture fixture@offline"},
          open(sys.argv[2], "w"))
PY
export TF_DATA_DIR="$work/tf-data" TF_IN_AUTOMATION=1
export PROXMOX_VE_ENDPOINT="https://proxmox.invalid:8006/"
export PROXMOX_VE_API_TOKEN='fixture@pve!offline=00000000-0000-0000-0000-000000000000'
tofu -chdir="$work/root" init -input=false -lockfile=readonly -no-color -backend-config="path=$work/terraform.tfstate" >/dev/null
tofu -chdir="$work/root" plan -input=false -refresh=false -no-color -var-file="$work/vars.json" -out="$work/up.tfplan" >/dev/null
tofu -chdir="$work/root" show -json "$work/up.tfplan" > "$work/show.json"
# Written next to the plan first and moved over the fixture only when complete: a failure leaves the old fixture.
python3 - "$work/show.json" "$work/$out" <<'PY'
import json, sys
plan = json.load(open(sys.argv[1]))
keep = ("format_version", "terraform_version", "variables", "planned_values", "resource_changes", "output_changes", "errored")
assert plan.get("resource_changes"), "plan without resource changes"
with open(sys.argv[2], "w") as out:
    json.dump({k: plan[k] for k in keep if k in plan}, out, indent=2, sort_keys=True)
    out.write("\n")
PY
mv -- "$work/$out" "$here/$out"
echo "wrote $here/$out"
