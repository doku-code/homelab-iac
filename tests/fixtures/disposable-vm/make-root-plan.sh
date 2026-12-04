#!/usr/bin/env bash
# Regenerates root-plan-create.json: `tofu show -json` of a create plan of the real root
# terraform/stacks/disposable-vm for the fixture lease (lease.json), offline.
#
# The root is copied to a temporary directory; for that copy only, the module source may be rewritten to a local
# mirror of doku-tofu-modules (MODULES_MIRROR=/path/to/doku-tofu-modules.git), never in the repository. The real
# bpg/proxmox provider plans against https://proxmox.invalid:8006/ with a dummy token and -refresh=false: the
# .invalid name never resolves, nothing is contacted. Only the sections the guard and doku-netbox read are kept
# (no configuration block, which would carry the mirror path, no timestamp).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
cp -r "$repo/terraform/stacks/disposable-vm" "$work/root"
if [ -n "${MODULES_MIRROR:-}" ]; then
  sed -i "s#git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git#git::file://${MODULES_MIRROR}#" "$work/root/main.tf"
fi
python3 - "$here/lease.json" "$work/vars.json" <<'PY'
import json, sys
lease = json.load(open(sys.argv[1]))
json.dump({"name": lease["name"], "vmid": lease["vmid"], "address": lease["address"], "node": "pve-lab", "size": "small",
           "lease_id": lease["lease_id"], "image_id": "local:import/20261201-debian-13-genericcloud-amd64.qcow2",
           "ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureFixtureFixtureFixtureFixtureFixture fixture@offline"},
          open(sys.argv[2], "w"))
PY
export TF_DATA_DIR="$work/tf-data" TF_IN_AUTOMATION=1
export PROXMOX_VE_ENDPOINT="https://proxmox.invalid:8006/"
export PROXMOX_VE_API_TOKEN='fixture@pve!offline=00000000-0000-0000-0000-000000000000'
tofu -chdir="$work/root" init -input=false -lockfile=readonly -no-color -backend-config="path=$work/terraform.tfstate" >/dev/null
tofu -chdir="$work/root" plan -input=false -refresh=false -no-color -var-file="$work/vars.json" -out="$work/up.tfplan" >/dev/null
tofu -chdir="$work/root" show -json "$work/up.tfplan" | python3 -c '
import json, sys
plan = json.load(sys.stdin)
keep = ("format_version", "terraform_version", "variables", "planned_values", "resource_changes", "output_changes", "errored")
json.dump({k: plan[k] for k in keep if k in plan}, sys.stdout, indent=2, sort_keys=True)
print()' > "$here/root-plan-create.json"
echo "wrote $here/root-plan-create.json"
