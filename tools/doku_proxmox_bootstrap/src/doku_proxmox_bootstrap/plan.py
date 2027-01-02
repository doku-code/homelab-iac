"""The deployment plan (doku.deployment-plan/1): what the operator reads and authorizes, and its digest.

The digest covers what the destructive authorization is bound to (the asset, its identity, the target and excluded
disks, the card), every input of the artifact (the deployment input, the answer file, the first-boot script, the
source ISO, the assistant's pins and the container recipe) and the expiry, not the time the plan was made: the same plan
made twice has the same digest, and any change of what would be installed, where, from what or until when gives
another. The expiry is the observation's time plus plan_validity_days: planning again never renews it.
The iso stage recomputes the plan and refuses a difference.
"""
import base64
import datetime
import hashlib
import json

from . import Refused, __version__, contracts
from . import identity as machine
from .deployment_input import cleared, digest as input_digest, filters, pin
from .iso import STAGING, assistant_script

STAMP = "%Y-%m-%dT%H:%M:%SZ"
# How far ahead of this machine's clock an observation's time may be (clocks differ a little), never more.
CLOCK_SKEW = datetime.timedelta(minutes=10)


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)

SCHEMA = "doku.deployment-plan/1"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def bound(document):
    """What the authorization binds: the asset and the stable identities the installer and the gate check."""
    target, disks = document["target"], document["disks"]
    (card,) = [i for i in document["network"]["interfaces"] if i["management"]]
    made = {
        "netbox_device_id": document["source"]["netbox"]["device_id"],
        "asset_tag": target["asset_tag"],
        "system_identity": dict(sorted(target["identity"].items())),
        "target_disks": [{"property": name, "value": value} for _, name, value in filters(document)],
        "excluded_disks": [dict(zip(("property", "value"), pin(d))) for d in disks if d["role"] == "excluded"],
        "management_mac": card["mac"],
    }
    # The disks to clear, bound by the digest (#1237): only when there are any, so every plan without one keeps its digest.
    if cleared(document):
        made["cleared_disks"] = cleared(document)
    return made


def digests(document, answer_text, first_boot, settings):
    iso, assistant = settings["iso"], settings["assistant"]
    return {
        "input": input_digest(document),
        "answer": sha256_bytes(answer_text.encode()),
        "first_boot": sha256_bytes(first_boot),
        "source_iso": iso["sha256"],
        "assistant": f"{assistant['package_version']} {assistant['image']}",
        # Every pin of the assistant (repository, suite, keyring, image) and the commands it runs, by placeholders.
        "assistant_recipe": sha256_bytes(json.dumps(
            {"settings": assistant, "script": assistant_script(assistant, "/source/SOURCE", "OUTPUT", "INSPECTED", STAGING)},
            sort_keys=True).encode()),
    }


def plan_digest(plan):
    core = {k: plan[k] for k in ("schema", "generator", "bound", "digests", "valid_until")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def expiry(document, settings):
    """The observation's time plus plan_validity_days: an old observation gives no plan, a new plan no new days."""
    days = settings["plan_validity_days"]
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 30:
        raise Refused("plan_validity_days: an integer from 1 to 30")
    collected = document["source"]["observation"]["collected"]
    try:
        seen = datetime.datetime.fromisoformat(collected.replace("Z", "+00:00")).astimezone(datetime.timezone.utc)
        return seen, seen + datetime.timedelta(days=days)
    except (ValueError, OverflowError):
        raise Refused(f"source.observation.collected: {collected!r} is not a usable time") from None


def build(document, answer_text, first_boot, settings, now=None):
    now = now or utcnow()
    seen, until = expiry(document, settings)
    if seen > now + CLOCK_SKEW:
        raise Refused(f"the observation is dated {seen.strftime(STAMP)}, after now: check the clocks")
    if now > until:
        raise Refused(f"the observation of {seen.strftime(STAMP)} is older than plan_validity_days (the plan expired "
                      f"at {until.strftime(STAMP)}): observe the machine again")
    plan = {"schema": SCHEMA, "generator": __version__, "bound": bound(document),
            "digests": digests(document, answer_text, first_boot, settings),
            "created": now.strftime(STAMP), "valid_until": until.strftime(STAMP)}
    plan["digest"] = plan_digest(plan)
    return contracts.check(plan, SCHEMA, "the plan")


def verify(saved, current, now=None):
    """Refused unless the saved plan is the current one, untampered and still valid."""
    now = now or utcnow()
    name = SCHEMA.rsplit("/", 1)[0] + "/"
    if not isinstance(saved, dict) or not isinstance(saved.get("schema"), str) or not saved["schema"].startswith(name):
        raise Refused(f"the saved plan is not a {SCHEMA}: run the plan stage")
    if saved["schema"] != SCHEMA:
        contracts.check(saved, SCHEMA, "the saved plan")  # another major, refused as such
    try:
        recorded = plan_digest(saved)
    except KeyError:
        raise Refused("the saved plan is incomplete: run the plan stage") from None
    if recorded != saved.get("digest"):
        raise Refused("the saved plan was altered after it was made: its digest does not match its content")
    contracts.check(saved, SCHEMA, "the saved plan")
    if saved["digest"] != current["digest"]:
        changed = sorted(k for k in current["digests"] if saved["digests"].get(k) != current["digests"][k])
        if saved["bound"] != current["bound"]:
            changed.insert(0, "the bound identities")
        if saved["valid_until"] != current["valid_until"]:
            changed.append("the expiry")
        raise Refused(f"the plan changed since it was made ({', '.join(changed) or 'the generator'}): plan again and "
                      "have the new digest authorized")
    try:
        until = datetime.datetime.strptime(saved["valid_until"], STAMP).replace(tzinfo=datetime.timezone.utc)
    except (KeyError, ValueError):
        raise Refused("the saved plan has no readable validity") from None
    if now > until:
        raise Refused(f"the plan expired at {saved['valid_until']}: plan again")
    return saved


def key_line(key):
    """An SSH public key as ssh-keygen -l shows it: type, SHA256 fingerprint, comment."""
    kind, blob, *comment = key.split(" ", 2)
    fingerprint = base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode().rstrip("=")
    return f"{kind} SHA256:{fingerprint}" + (f" {comment[0]}" if comment else "")


def text(document, plan, settings, profile):
    """The human-readable plan (the operator's deliverable list, mandate extension section 4). No secret value."""
    t, host, net = document["target"], document["host"], document["network"]
    b = plan["bound"]
    lines = [f"Installation plan for {t['name']} — digest {plan['digest']}",
             f"made {plan['created']}, valid until {plan['valid_until']}; generator doku_proxmox_bootstrap {plan['generator']}",
             "",
             "Intended physical machine",
             f"  NetBox device {b['netbox_device_id']} {t['name']}, asset tag {t['asset_tag']}, {t['kind']}, status "
             f"{t['lifecycle']}" + (f"; replaces {t['previous']['name']} (retired, {t['previous']['work_package']})"
                                     if t["previous"] else ""),
             "Confirmed hardware identity (from the observation)",
             f"  identified by {machine.describe(b['system_identity'])}",
             # The components' ends only (review 5612, point 5): the full values stay in plan.json, private.
             *([f"  {k}: {v}" for k, v in b["system_identity"].items()] if machine.form(b["system_identity"]) == "system"
               else [f"  {machine.shown(b['system_identity'], machine.end)}"]),
             f"  observation {document['source']['observation']['session']} of {document['source']['observation']['collected']}"
             f" (sha256 {document['source']['observation']['sha256'][:16]}…)",
             "Hardware discrepancies",
             "  none (an input with discrepancies is refused before planning)",
             "Target installation disks (everything on them is destroyed)"]
    for d, prop, value in filters(document):
        lines.append(f"  {d['kind']} {d['model']}, {d['size_bytes']} bytes, selected by {prop}={value}")
    lines.append("Disks explicitly excluded from installation (not selected by the answer file)")
    excluded = [d for d in document["disks"] if d["role"] == "excluded"]
    for d in excluded:
        prop, value = pin(d)
        lines.append(f"  {d['kind']} {d['model']}, {d['size_bytes']} bytes, {prop}={value}"
                     + {True: ", removable", None: ", removable unknown"}.get(d["removable"], ""))
    if not excluded:
        lines.append("  none")
    lines.append("Excluded disks cleared before the installer starts (their signatures and partition tables removed;"
                 " network installation only)")
    for entry in b.get("cleared_disks", []):
        (d,) = [d for d in excluded if pin(d) == (entry["property"], entry["value"])]
        lines.append(f"  {d['kind']} {d['model']}, {d['size_bytes']} bytes, {entry['property']}={entry['value']}: "
                     f"signatures seen: {', '.join(s['kind'] for s in d['signatures']) or 'none'}; what it holds is lost")
    if not b.get("cleared_disks"):
        lines.append("  none: every excluded disk is left untouched")
    lines.append("Existing storage signatures")
    signed = [(d, s) for d in document["disks"] for s in d["signatures"]]
    for d, s in signed:
        fate = ("approved for destruction" if s["fingerprint"] in d["approved_for_destruction"] else
                "cleared before the installation (excluded disk)" if d.get("clear") else "kept (excluded disk)")
        lines.append(f"  {d['role']} {pin(d)[1]}: {s['kind']} {s['fingerprint'][:16]}…, {fate}")
    if not signed:
        lines.append("  none")
    reference = document["secrets"]["root_password"]
    lines += ["Intended network assignments",
              f"  {net['address']} via {net['gateway']}, DNS {net['dns']}, on the card {b['management_mac']} "
              f"(ID_NET_NAME_MAC); {len(net['interfaces']) - 1} other card(s) left unconfigured",
              "Intended hostname",
              f"  {host['hostname']}.{host['domain']}",
              "Intended operating system",
              f"  Proxmox VE {document['os']['release']} from {settings['iso']['url'].rsplit('/', 1)[-1]} "
              f"(sha256 {settings['iso']['sha256'][:16]}…), assistant {settings['assistant']['package_version']}",
              "Installation profile",
              f"  {document['profile']}: {profile['filesystem']}"
              + (f" {profile['zfs']['raid']}" if profile["filesystem"] == "zfs" else "")
              + f", then {profile['reboot_mode']}; {profile.get('description', '')}".rstrip("; "),
              f"  role: {profile['role']}; {profile['cluster']}"
              + (" (a cluster member later, by its own approved operation)" if profile["cluster"] == "member" else ""),
              "Credentials prepared in Phase (values never shown)",
              f"  root password, from {reference['store']} {reference['path']} {reference['key']} (only its SHA-512 crypt enters"
              " the ISO)",
              f"  root SSH public keys ({len(document['ssh_public_keys'])}; no private key on the media):",
              *[f"    {key_line(k)}" for k in document["ssh_public_keys"]],
              "NetBox resources created or modified",
              "  none by this plan (the reconcile stage lists its own)",
              "Expected changes",
              ("  the two target disks are repartitioned as one ZFS mirror and Proxmox VE installed on it; the excluded"
               " disks are not selected;" if profile["disks"] == 2 else
               "  the target disk is repartitioned and Proxmox VE installed on it; the excluded disks are not selected;"),
              ("  the machine powers off when done (from the network it restarts instead: make provisioning-finish)"
               if profile["reboot_mode"] == "power-off" else "  the machine reboots when done"),
              f"  no cluster join (intended cluster: {t['intended_cluster'] or 'none'}; enrollment is a separate, authorized step)",
              "Known limitations",
              "  the installer checks only that the filters match: zero matches stop it, several would not; this plan",
              "  refuses an identity another observed disk shares, and a disk added after the observation is not seen",
              "  until the target-side gate (#1107 step 3) or a new observation",
              "  whether a wrong card stops the installer before or after partitioning is not verified",
              "  the installer is assumed to overwrite existing signatures on the target without asking",
              *(["  ZFS takes every disk a filter matches (filter-match any): that it takes exactly these two is assumed",
                 "  until a validation run shows it (#1236)"] if profile["disks"] == 2 else []),
              "  the media never checks the system serial or UUID: if the pinned disk were moved to another machine,",
              "  only the card's MAC filter would stand between it and an installation there; the asset check is the",
              "  operator's (step 1 below) until the target-side gate",
              "Required operator actions",
              f"  1. compare the asset tag {t['asset_tag']} and the system identity above with the machine",
              f"  2. authorize this digest on the decision work package: {plan['digest']}",
              "  3. after the iso stage: compare the ISO's sha256 with the manifest, write it to the USB stick",
              "  4. boot the machine from the stick; when it is off, remove the stick, then power it on",
              ""]
    return "\n".join(lines)
