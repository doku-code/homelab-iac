#!/usr/bin/env bash
# Fixed address of the Home Assistant OS VM (TASK-040). The appliance has no cloud-init and no SSH user, so the
# address is set once from inside: the Proxmox guest agent runs Home Assistant's own `ha network` command, which
# is what the interface's Settings > System > Network page does. The setting lives on the VM's disk.
# Usage: tofu -chdir=terraform/stacks/home-assistant output -json network | scripts/haos-network.sh apply|status
# `status` only reads. `apply` changes nothing when the address is already the wanted one.
set -euo pipefail

action="${1:?apply or status}"
case "$action" in apply|status) ;; *) echo "usage: $0 apply|status" >&2; exit 2;; esac
wanted="$(cat)"
field() { printf '%s' "$wanted" | python3 -c 'import json,sys; v=json.load(sys.stdin)[sys.argv[1]]; print(",".join(v) if isinstance(v, list) else v)' "$1"; }
node="$(field node)" vmid="$(field vm_id)" ipv4="$(field ipv4)" gateway="$(field gateway)" dns="$(field dns)"

case "$node" in pve-management) host=192.168.0.10;; pve-core) host=192.168.0.11;; pve-infra) host=192.168.0.12;; pve-compute) host=192.168.0.14;; pve-lab) host=192.168.0.16;; *) echo "refused: $node is not a doku-lab node" >&2; exit 2;; esac
[[ "$vmid" =~ ^39[0-9]$ ]] || { echo "refused: VMID $vmid is not in the home automation range 390-399" >&2; exit 2; }
[[ "$ipv4" =~ ^192\.168\.0\.9[1-9]/24$ ]] || { echo "refused: $ipv4 is not in 192.168.0.91-99/24" >&2; exit 2; }
[[ "$gateway" =~ ^192\.168\.0\.[0-9]{1,3}$ ]] || { echo "refused: bad gateway $gateway" >&2; exit 2; }
[[ "$dns" =~ ^[0-9.,]+$ ]] || { echo "refused: bad resolvers $dns" >&2; exit 2; }

ssh -o BatchMode=yes "root@$host" bash -s -- "$action" "$vmid" "$ipv4" "$gateway" "$dns" <<'REMOTE'
set -euo pipefail
action="$1" vmid="$2" ipv4="$3" gateway="$4" dns="$5"
guest() { qm guest exec "$vmid" --timeout 120 -- "$@" | python3 -c 'import json,sys; r=json.load(sys.stdin); sys.stdout.write(r.get("out-data","")); sys.stderr.write(r.get("err-data","")); sys.exit(r.get("exitcode",1))'; }
# The Supervisor answers a few minutes after the very first boot.
for _ in $(seq 1 60); do guest ha network info --raw-json >/dev/null 2>&1 && break; sleep 10; done
state() {
  guest ha network info --raw-json | python3 -c '
import json, sys
data = json.load(sys.stdin)["data"]
port = next(i for i in data["interfaces"] if i["primary"])
v4 = port["ipv4"]
print(port["interface"], v4["method"], ",".join(v4["address"]), v4["gateway"] or "-", ",".join(v4["nameservers"]), port["ipv6"]["method"], ",".join(port["ipv6"]["address"]) or "-")'
}
read -r port method address gw servers v6method v6address <<<"$(state)"
echo "now: $port ipv4 $method $address gateway $gw resolvers $servers; ipv6 $v6method $v6address"
if [ "$method" = static ] && [ "$address" = "$ipv4" ] && [ "$gw" = "$gateway" ] && [ "$servers" = "$dns" ]; then echo "unchanged"; exit 0; fi
[ "$action" = apply ] || { echo "differs from $ipv4 gateway $gateway resolvers $dns (make home-assistant-network)"; exit 0; }
# First boot: the Supervisor updates itself and installs Home Assistant Core. Changing the address in the middle
# cuts those downloads (seen on 2026-11-29: they resumed by themselves after a few minutes), so wait for them.
for _ in $(seq 1 120); do
  guest ha jobs info --raw-json 2>/dev/null | python3 -c 'import json,sys; sys.exit(1 if any(not j["done"] for j in json.load(sys.stdin)["data"]["jobs"]) else 0)' && break
  sleep 10
done
arguments=(--ipv4-method static --ipv4-address "$ipv4" --ipv4-gateway "$gateway")
IFS=, read -ra list <<<"$dns"
for server in "${list[@]}"; do arguments+=(--ipv4-nameserver "$server"); done
guest ha network update "$port" "${arguments[@]}"
sleep 5
read -r port method address gw servers v6method v6address <<<"$(state)"
echo "set: $port ipv4 $method $address gateway $gw resolvers $servers; ipv6 $v6method $v6address"
REMOTE
