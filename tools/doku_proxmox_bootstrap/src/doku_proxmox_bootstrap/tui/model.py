"""The provisioning terminal interface's state and rules, with no drawing and no terminal (#1235).

A Session holds what the console reads (the fresh observation, the site's settings, the base deployment input, the
authorization envelope, whether the credentials are ready, the stick's identity) and what the operator did (the
derived input, its plan, the confirmation, the requests for the controller). Every action is a function
Session -> Session: nothing is changed in place, so a screen can never show a state no rule produced.

What is reused, never implemented again: envelope.derived_refusals (what a local change may be),
deployment_input.check (what may be planned), answer.render and plan.build (the answer and the plan's digest),
observation.interfaces (whether a card can carry the installer's filter), observation.identity and .problems.

Two levels of authorization (the lead's comment 5166 and 5292): the envelope bounds what may be installed; the typed
host name confirms the exact plan, by its digest. A change that moves the digest voids the confirmation; the envelope
stays valid until its expiry. Installation is permitted only with an envelope inside its window, a derived input inside
it, a plan, no blocking finding, the credentials ready, the stick identified, and the confirmation of this digest; the
handoff then checks everything again against a fresh observation.

On-site selection (#1236, comment 5546): with a doku.onsite-authorization/1 in place of an envelope there is no
base input. The first derived input is the fresh observation under the authorization's intent with no target and no
management card (envelope.derive): nothing is preselected. The operator chooses the one target (never the stick, a
removable or a USB disk), acknowledges each of its signatures (a), and chooses a card with a link; every other field
is the intent's, exactly (envelope.onsite_refusals). From the plan on, nothing differs from a known machine.

No secret value is ever held for display: the credentials are a readiness (the root password's crypt, checked for its
shape and this host's salt, never shown, nor its length or a prefix).
"""
import copy
import dataclasses
import json
from pathlib import Path
from typing import Callable, Optional

from .. import Refused, answer, deployment_input, envelope, observation, plan
from .. import identity as machine

OFFLINE, CONNECTED = "OFFLINE", "CONNECTED"
# The finding of an observed machine that is not the input's (identity.py); the identity screen looks for it.
IDENTITY_DIFFERS = "the machine's identity (system serial or UUID, or its cards and component serials) is not the input's"
BLOCKING, WARNING = "blocking", "warning"
# The fields a request for the controller may name (the lead's comment 5166): everything the approved intent or IPAM
# owns, and the disks or cards outside the envelope.
CONTROLLER_FIELDS = ("hostname", "domain", "address", "gateway", "dns", "profile", "membership",
                     "out-of-band management", "disk", "card")


@dataclasses.dataclass(frozen=True)
class Finding:
    level: str
    text: str


@dataclasses.dataclass(frozen=True)
class Request:
    """A change that needs the controller: recorded and shown, never applied here."""
    field: str
    value: str


@dataclasses.dataclass(frozen=True)
class Context:
    """What the console reads and cannot change."""
    settings: dict
    first_boot: bytes
    base: Optional[dict] = None          # the base deployment input; None: no inventory at hand
    envelope: Optional[dict] = None      # the authorization envelope; None: none at hand
    password_hash: Optional[str] = None  # the root password's crypt: readiness only, never shown
    stick: Optional[str] = None          # a udev value of the provisioning stick's disk
    mode: str = OFFLINE


@dataclasses.dataclass(frozen=True)
class Session:
    context: Context
    seen: dict                       # the fresh observation
    derived: Optional[dict] = None   # the input the console plans (the base, or a local change of it)
    answer_text: Optional[str] = None
    plan: Optional[dict] = None
    findings: tuple = ()
    confirmed: Optional[str] = None  # the plan digest the typed host name confirmed
    confirmed_at: str = ""           # when it was confirmed, by the console's clock (the stick's boot step bounds it)
    handed_banner: str = ""          # while a handoff is in force: what q and x do now, drawn on every screen
    requests: tuple = ()
    message: str = ""
    history: tuple = ()              # earlier derived inputs, for undo
    envelope_line: str = ""          # why the envelope is usable or not
    clock: str = ""                  # the clock's reading the rules last ran with


# ── What the hardware says ─────────────────────────────────────────────────────────────────────────────────────────


def udev_values(disk):
    return {disk["udev"][k] for k in observation.FILTER_KEYS if k in disk["udev"]}


def stick_disk(context, seen):
    """The observed disk that is the provisioning stick, or None."""
    if not context.stick:
        return None
    found = [d for d in seen["storage"] if context.stick in udev_values(d)]
    return found[0] if len(found) == 1 else None


def is_stick(context, seen, disk):
    """Whether an input disk is the observed stick: any of its identities among the observed stick's own (#1235 review 1,
    finding 8: whatever identity --stick named). An unidentified stick is a blocking finding of its own."""
    found = stick_disk(context, seen)
    return found is not None and bool(set(disk["udev"].values()) & udev_values(found))


def hardware_findings(context, seen):
    """What the observation itself says: a disk not read or not described (blocking), the stick, narrow links."""
    found = [Finding(BLOCKING, text) for text in observation.problems(seen)]
    if stick_disk(context, seen) is None:
        found.append(Finding(BLOCKING, "the provisioning stick is not identified among the observed disks: without it "
                                       "no disk can be ruled out as the stick"))
    for d in seen["storage"]:
        link = d.get("link") or {}
        if link.get("width_neg") and link.get("width_cap") and link["width_neg"] < link["width_cap"]:
            found.append(Finding(WARNING, f"{observation.printable(d['name_kernel'])} links at x{link['width_neg']} of "
                                          f"x{link['width_cap']}"))
    return found


def identity_agrees(seen, identity):
    """Whether the observed machine's identity is the input's, by the one rule (identity.py)."""
    try:
        return observation.identity(seen) == identity
    except Refused:
        return False


def bound_words(identity):
    """What the plan binds the machine by, in the screens' words."""
    return "serial and UUID" if machine.form(identity) == "system" else "its wired cards and component serials"


def agreement(document, seen, context):
    """Why the observation does not show the machine and disks the input describes (empty: it does). The stick's own
    disk is compared by identity and size only: writing the stick again may change its file systems' fingerprints
    (#1235 review 1, finding 6)."""
    reasons, stick = [], stick_disk(context, seen)
    try:
        observation.identity(seen)  # its refusal, when there is one, is the reason
        if not identity_agrees(seen, document["target"]["identity"]):
            reasons.append(IDENTITY_DIFFERS + (": another machine" if machine.form(document["target"]["identity"]) == "system"
                                               else ": another machine, or a card or memory module changed: observe it again"))
    except Refused as refusal:
        reasons.append(str(refusal))
    listed = set()
    for d in document["disks"]:
        value = deployment_input.pin(d)[1]
        found = [o for o in seen["storage"] if value in udev_values(o)]
        listed |= {id(o) for o in found}
        if len(found) != 1:
            reasons.append(f"disk {value}: observed {len(found)} times, not once")
            continue
        (o,) = found
        prints = sorted(s["fingerprint"] for s in (o["signatures"] or []))
        if o is stick and d["role"] != "target":
            if o["size_bytes"] != d["size_bytes"]:
                reasons.append(f"disk {value}: the stick's size changed since the input was made")
        elif o["size_bytes"] != d["size_bytes"] or prints != sorted(s["fingerprint"] for s in d["signatures"]):
            reasons.append(f"disk {value}: its size or signatures changed since the input was made")
    for o in seen["storage"]:
        if id(o) not in listed:
            reasons.append(f"disk {observation.printable(o['name_kernel'])}: observed, not in the input")
    if stick is not None and any(d["role"] == "target" and set(d["udev"].values()) & udev_values(stick)
                                 for d in document["disks"]):
        reasons.append("the provisioning stick is the target")
    wired = {c["mac_permanent"]: c for c in seen["network"] if not c["wireless"] and c["mac_permanent"]}
    for card in document["network"]["interfaces"]:
        if card["management"] and card["mac"] not in wired:
            reasons.append(f"the management card {card['mac']} is not observed")
        elif card["management"] and wired[card["mac"]]["link"]["carrier"] is False:
            reasons.append(f"the management card {card['mac']} has no link")
    return reasons


# What a confirmation was given on: any difference here, in a re-read or at the handoff, voids it (#1235 review 1,
# finding 1). Whole parts, compared exactly: a card added, a link lost, a disk attached and detached again all count.
HARDWARE = ("identity", "storage", "network")
# Left out of that comparison (#1235 review 2, N4, the lead's decision): what changes by itself and identifies nothing,
# the negotiated PCIe link speed of a disk or a card (power saving lowers it) and a network card's negotiated speed.
# Identity, sizes, signatures, which cards exist and their addresses stay in it; inside one boot a card's link state too
# (across boots it is left out, #1236 comment 5510: model.stable).
NEGOTIATED = {"storage": (("link", "speed_neg"),), "network": (("pci_link", "speed_neg"), ("link", "speed_mbps"))}


def comparable(seen, part):
    """One part of an observation as the comparison reads it: a copy without the negotiated values."""
    value = copy.deepcopy(seen.get(part))
    for item in value if isinstance(value, list) else []:
        for section, key in NEGOTIATED.get(part, ()):
            if isinstance(item, dict) and isinstance(item.get(section), dict):
                item[section].pop(key, None)
    return value


def hardware_differences(before, after):
    """The parts of two observations that differ (empty: the same machine in the same state)."""
    return [part for part in HARDWARE if comparable(before, part) != comparable(after, part)]


def stable(seen, part):
    """One part as the comparison across two boots reads it (#1236 review 1, finding 5): comparable(), without the
    kernel's names (a disk's, each signature's /dev name, a card's), which follow the order the kernel enumerated the
    devices in, and in an order of its own (sorted by content), not the enumeration's. Sizes, identities, signatures
    and their fingerprints, cards and MACs stay; a card's link (carrier, state, speed) is left out: the console reads it
    with the card up for a moment, the boot step's collector with it down (#1236 comment 5510)."""
    value = comparable(seen, part)
    if not isinstance(value, list):
        return value
    for item in value:
        if isinstance(item, dict):
            item.pop("name_kernel", None)
            if part == "network":  # read with the card up in one boot, down in the next (#1236 comment 5510)
                item.pop("link", None)
            if isinstance(item.get("signatures"), list):
                for signature in item["signatures"]:
                    if isinstance(signature, dict):
                        signature.pop("device", None)
                item["signatures"] = sorted(item["signatures"], key=lambda v: json.dumps(v, sort_keys=True))
    return sorted(value, key=lambda v: json.dumps(v, sort_keys=True))


def across_boots_differences(before, after):
    """The parts that differ between the confirmation's observation and the next boot's (the stick's boot step). The
    comparison inside one boot (hardware_differences: a re-read, the handoff) stays exact."""
    return [part for part in HARDWARE if stable(before, part) != stable(after, part)]


def onsite(context):
    """Whether the console chooses on site (a doku.onsite-authorization/1 in place of an envelope)."""
    return envelope.is_onsite(context.envelope)


def salt_for(context, document):
    """The salt the crypt must carry: an on-site authorization's intent gives it, a known machine's input otherwise."""
    return answer.onsite_salt(context.envelope["intent"]) if onsite(context) else answer.salt(document)


def read_authorization(context, now):
    """The envelope or the on-site authorization read again: its digest, its binding and its window; Refused if not."""
    if onsite(context):
        return envelope.read_onsite(context.envelope, context.settings, context.first_boot, now)
    return envelope.read(context.envelope, context.base, now)


def credentials_ready(context, document):
    """(ready, the line shown): the crypt's shape and this host's salt; never the value, its length or a prefix."""
    if not context.password_hash:
        return False, "root password: missing (not in the bundle)"
    if not answer.HASH.fullmatch(context.password_hash) or \
            not context.password_hash.startswith(f"$6${salt_for(context, document)}$"):
        return False, "root password: not this host's (another host's salt or not a crypt)"
    return True, "root password: ready (reference only, never shown)"


# ── Recomputing ───────────────────────────────────────────────────────────────────────────────────────────────────


def base_plan_refusals(context, now):
    """Why the base input's plan, made again here, is not the one the envelope's decision authorized (empty: it is).
    A changed profile, ISO pin, assistant or first-boot script gives another digest (#1235 review 1, finding 4)."""
    base, profiles = context.base, context.settings["deployment_profiles"]
    if base["profile"] not in profiles:
        return [f"the base input's profile {base['profile']} is not among the settings' profiles"]
    text = answer.render(base, profiles[base["profile"]], context.password_hash)
    made = plan.build(base, text, context.first_boot, context.settings, now)
    wanted = context.envelope["base_plan"]["digest"]
    if made["digest"] != wanted:
        return [f"the base input's plan made here ({made['digest'][:12]}) is not the plan authorized "
                f"({wanted[:12]}): the settings, a pin or the first-boot script changed; a new plan and envelope"]
    return []


def recompute(session, derived, now, message=""):
    """The session with `derived` as the input: every rule run again, the plan made again, the confirmation kept only
    when the plan's digest did not move."""
    context, seen = session.context, session.seen
    findings = hardware_findings(context, seen)
    text = made = None
    line = "no authorization envelope: installation not permitted (review only)"
    if derived is None:
        findings.append(Finding(BLOCKING, "no deployment input: review only, nothing is planned"))
    else:
        if context.envelope is None:
            findings.append(Finding(BLOCKING, "no authorization envelope"))
        else:
            try:
                ok, line = envelope.window(context.envelope, now)
            except Refused as refusal:
                ok, line = False, str(refusal)
            if not ok:
                findings.append(Finding(BLOCKING, line))
            if onsite(context):
                findings += [Finding(BLOCKING, r) for r in envelope.onsite_refusals(
                    context.envelope, derived, context.settings["deployment_profiles"])]
            else:
                findings += [Finding(BLOCKING, r)
                             for r in envelope.derived_refusals(context.envelope, context.base, derived)]
        findings += [Finding(BLOCKING, f"hardware: {r}") for r in agreement(derived, seen, context)]
        profiles = context.settings["deployment_profiles"]
        try:
            deployment_input.check(derived, profiles, context.settings["iso"]["release"])
            ready, _ = credentials_ready(context, derived)
            if ready and context.envelope is not None and not onsite(context):
                findings += [Finding(BLOCKING, r) for r in base_plan_refusals(context, now)]
            if ready:
                text = answer.render(derived, profiles[derived["profile"]], context.password_hash,
                                     salt_for(context, derived))
                made = plan.build(derived, text, context.first_boot, context.settings, now)
            else:
                findings.append(Finding(BLOCKING, "credentials not ready: nothing can be planned"))
        except Refused as refusal:
            findings += [Finding(BLOCKING, r.strip()) for r in str(refusal).split("\n") if r.strip()
                         and not r.strip().endswith("refused:")]
    # A confirmation survives only an unchanged digest with nothing blocking: no state shows it while the
    # installation is not permitted.
    still = made and session.confirmed == made["digest"] and not any(f.level == BLOCKING for f in findings)
    confirmed = session.confirmed if still else None
    if session.confirmed and not confirmed:
        message = (message + " " if message else "") + "The earlier confirmation is void."
    return dataclasses.replace(session, derived=derived, answer_text=text, plan=made, findings=tuple(findings),
                               confirmed=confirmed, message=message, envelope_line=line, clock=envelope.stamp(now))


def start(context, seen, now):
    """The first session: the fresh observation checked (Refused when it is not one), the base input as the derived
    one, the envelope read as far as it is one for this input (an unusable one is a finding, never a crash)."""
    observation.check(seen)
    message = ""
    if context.envelope is not None:
        try:
            if onsite(context):
                envelope.verify_onsite(context.envelope, context.settings, context.first_boot)
            elif context.base is None:
                raise Refused("there is no deployment input for it")
            else:
                envelope.verify(context.envelope, context.base)
        except Refused as refusal:
            context, message = dataclasses.replace(context, envelope=None), f"The envelope is not usable: {refusal}"
    base = copy.deepcopy(context.base) if context.base is not None else None
    if onsite(context):  # no target and no card: the operator chooses both (nothing preselected)
        try:
            base = envelope.derive(context.envelope, seen)
            message = ("On-site selection: choose the one disk to erase (4) and the management card (3); "
                       "nothing is preselected.")
        except Refused as refusal:
            message = f"This machine cannot be installed by on-site selection: {refusal}"
    return recompute(Session(context=context, seen=seen), base, now, message)


def changed(session, derived, now, message):
    return recompute(dataclasses.replace(session, history=session.history + (session.derived,)), derived, now, message)


# ── Local changes (inside the envelope) ──────────────────────────────────────────────────────────────────────────


def disk_by_value(document, value):
    found = [d for d in document["disks"] if value in d["udev"].values()]
    return found[0] if len(found) == 1 else None


def refuse(session, message):
    return dataclasses.replace(session, message=message)


def select_target(session, value, now):
    """The candidate disk `value` (one of its udev values) becomes the target; every other disk is kept."""
    context, derived = session.context, session.derived
    if derived is None or context.envelope is None:
        return refuse(session, "No envelope: the target disk is the controller's to choose.")
    disk = disk_by_value(derived, value)
    if disk is None:
        shared = [d for d in derived["disks"] if value in d["udev"].values()]
        if len(shared) > 1:
            return refuse(session, f"{value}: {len(shared)} disks carry that identity: no stable identity tells them "
                                   "apart, so neither can be a target.")
        return refuse(session, f"{value}: not a disk of the input.")
    if is_stick(context, session.seen, disk):
        return refuse(session, "That is the provisioning stick: never a target.")
    profile = context.settings["deployment_profiles"].get(derived["profile"], {})
    if profile.get("disks", 1) > 1:  # the set is the envelope's (#1236 comment 5526): k and u only
        return refuse(session, f"Profile {derived['profile']} installs on {profile['disks']} disks: "
                               f"{envelope.MIRROR_FIXED[0].upper() + envelope.MIRROR_FIXED[1:]}. k keeps a target out, "
                               "u undoes it.")
    candidate = None if onsite(context) else envelope.candidate_of(context.envelope, disk)
    if candidate is None and not onsite(context):
        return refuse(session, f"{value}: not a candidate of the envelope. A different disk is a change for the "
                               "controller (r: request it).")
    if disk["role"] == "target":
        return refuse(session, f"{value}: already the target.")
    if onsite(context):
        return onsite_target(session, disk, value, now)
    before = deployment_input.pin(next(d for d in derived["disks"] if d["role"] == "target"))[1] \
        if any(d["role"] == "target" for d in derived["disks"]) else "none"
    old = session.plan["digest"][:8] if session.plan else "-"
    result = changed(session, envelope.with_target(derived, candidate), now, "")
    new = result.plan["digest"][:8] if result.plan else "-"
    return dataclasses.replace(result, message=f"The plan was recomputed: digest {old} -> {new}. Target "
                                               f"{before} -> {value} (inside the envelope). " + result.message)


def target_value(document):
    targets = [deployment_input.pin(d)[1] for d in document["disks"] if d["role"] == "target"]
    return targets[0] if targets else "none"


def onsite_target(session, disk, value, now):
    """On site: `disk` the one target, approving nothing yet (each signature is acknowledged with a); every other disk
    excluded. Never a removable disk, one whose removability is unknown, or a USB disk."""
    if disk["removable"] is not False or disk["kind"] == "usb":
        return refuse(session, f"{value}: a removable or USB disk, or one whose removability is unknown: never a target.")
    before, old = target_value(session.derived), session.plan["digest"][:8] if session.plan else "-"
    derived = copy.deepcopy(session.derived)
    for d in derived["disks"]:
        d["role"] = "target" if d["udev"] == disk["udev"] else "excluded"
        d["approved_for_destruction"] = []
    count = len(disk["signatures"])
    note = (f"It holds {count} signature(s): a acknowledges each, one at a time, before it can be erased."
            if count else "It holds no signature.")
    result = changed(session, derived, now, "")
    new = result.plan["digest"][:8] if result.plan else "-"
    return dataclasses.replace(result, message=f"Target {before} -> {value}. {note} Plan {old} -> {new}. "
                                               + result.message)


def acknowledge(session, now):
    """On site: the target's next signature not yet approved is acknowledged for destruction, one per call."""
    derived, context = session.derived, session.context
    if derived is None or not onsite(context):
        return refuse(session, "Nothing to acknowledge: a disk's approvals are the envelope's.")
    targets = [d for d in derived["disks"] if d["role"] == "target"]
    if not targets:
        return refuse(session, "No target: choose the disk to erase first (Space).")
    (disk,) = targets[:1]
    left = [s for s in disk["signatures"] if s["fingerprint"] not in disk["approved_for_destruction"]]
    if not left:
        return refuse(session, f"{deployment_input.pin(disk)[1]}: every signature is acknowledged.")
    acknowledged = copy.deepcopy(derived)
    for d in acknowledged["disks"]:
        if d["udev"] == disk["udev"]:
            d["approved_for_destruction"] = sorted(d["approved_for_destruction"] + [left[0]["fingerprint"]])
    done = len(disk["signatures"]) - len(left) + 1
    return changed(session, acknowledged, now,
                   f"Acknowledged for destruction: {left[0]['kind']} {left[0]['fingerprint'][:16]}... on "
                   f"{deployment_input.pin(disk)[1]} ({done} of {len(disk['signatures'])}).")


def keep_out(session, value, now):
    """The candidate disk `value` is kept out of the installation (it stays untouched)."""
    derived, context = session.derived, session.context
    if derived is None or context.envelope is None:
        return refuse(session, "No envelope: which disks are kept is the controller's.")
    disk = disk_by_value(derived, value)
    if disk is None or (not onsite(context) and envelope.candidate_of(context.envelope, disk) is None):
        return refuse(session, f"{value}: not a candidate of the envelope: its role is the controller's.")
    if disk["role"] != "target":
        return refuse(session, f"{value}: already kept.")
    kept = copy.deepcopy(derived)
    for d in kept["disks"]:
        if d["udev"] == disk["udev"]:
            d["role"], d["approved_for_destruction"] = "excluded", []
    return changed(session, kept, now, f"{value} is kept out: no disk is the target now; choose a candidate.")


def select_card(session, mac, now):
    """The observed card `mac`, with a link, carries the management address (the envelope must allow it)."""
    derived, context = session.derived, session.context
    if derived is None or context.envelope is None:
        return refuse(session, "No envelope: the management card is the controller's to choose.")
    mac = mac.lower()
    if not onsite(context) and mac not in context.envelope["management_macs"]:
        return refuse(session, f"{mac}: not a card the envelope allows (r: request it from the controller).")
    linked = [c for c in session.seen["network"] if c["mac_permanent"] == mac and c["link"]["carrier"] is True]
    if not linked:
        return refuse(session, f"{mac}: no link observed on that card.")
    try:
        observation.interfaces(session.seen, mac)
    except Refused as refusal:
        return refuse(session, f"{mac}: {refusal}")
    return changed(session, envelope.with_card(derived, mac), now,
                   f"Management card -> {mac}. NetBox records which card holds the address: the installation result "
                   "carries it, and the reconciliation shows it as a line to review.")


def undo(session, now):
    if not session.history:
        return refuse(session, "Nothing to undo.")
    return recompute(dataclasses.replace(session, history=session.history[:-1]), session.history[-1], now, "Undone.")


def request(session, field, value):
    """A change for the controller: recorded, not applied."""
    if field not in CONTROLLER_FIELDS:
        return refuse(session, f"{field}: not a field a request names ({', '.join(CONTROLLER_FIELDS)}).")
    where = ("sent to the controller, which returns a new envelope" if session.context.mode == CONNECTED else
             "written into the session report: this installation needs a new bundle")
    return dataclasses.replace(session, requests=session.requests + (Request(field, str(value)),),
                               message=f"Request recorded ({field} -> {value}): not applied here; {where}.")


def void(session, why):
    """The session without its confirmation (the handoff directory is cleared by the caller's environment)."""
    if not session.confirmed:
        return dataclasses.replace(session, message=why)
    return dataclasses.replace(session, confirmed=None, message=f"{why} The earlier confirmation is void.")


def reobserve(session, seen, now):
    """A fresh observation replaces the old one; every rule runs again. Any difference in identity, storage or network
    voids the confirmation, whether or not a rule finds it blocking."""
    observation.check(seen)
    moved = hardware_differences(session.seen, seen)
    message = f"Hardware read again: the {', '.join(moved)} differ." if moved else "Hardware read again: unchanged."
    derived = session.derived
    if onsite(session.context) and derived is not None:  # derived again from this reading, the choices kept
        targets = [deployment_input.pin(d)[1] for d in derived["disks"] if d["role"] == "target"]
        approved = [f for d in derived["disks"] for f in d["approved_for_destruction"]]
        cards = [c["mac"] for c in derived["network"]["interfaces"] if c["management"]]
        try:
            derived = envelope.derive(session.context.envelope, seen, targets, approved, cards[0] if cards else None)
        except Refused as refusal:
            message += f" It gives no input for on-site selection: {refusal}"
    result = recompute(dataclasses.replace(session, seen=seen), derived, now, message)
    return void(result, result.message) if moved and result.confirmed else result


# ── Permission, confirmation, handoff ───────────────────────────────────────────────────────────────────────────


def blocking(session):
    return [f.text for f in session.findings if f.level == BLOCKING]


def permitted(session, confirmation=True):
    """(permitted, reasons): everything the installation needs; confirmation=False: all but the typed host name."""
    reasons = blocking(session)
    if session.plan is None and not reasons:
        reasons.append("no plan")
    if confirmation and not reasons and session.confirmed != session.plan["digest"]:
        reasons.append("not confirmed: type the host name on the approval screen")
    return not reasons, reasons


# Signature kinds that mean an installed system's storage: an LVM, ZFS or RAID member (#1236 review 5559, finding 2).
INSTALLED_KINDS = frozenset({"lvm2_member", "zfs_member", *deployment_input.RAID_MEMBERS})
SHORT_IDENTITY = 6  # the characters of a disk's serial typed with the host name


def installation_kinds(disk):
    """The kinds among the disk's signatures that mean an existing installation (LVM, ZFS or RAID)."""
    return sorted({s["kind"] for s in disk["signatures"]} & INSTALLED_KINDS)


def short_identity(disk):
    """The last characters of the disk's serial (its stable identity's value when it reports none): what the operator
    types with the host name when an on-site target holds an installation."""
    value = disk["udev"].get("ID_SERIAL_SHORT") or deployment_input.pin(disk)[1]
    return value[-SHORT_IDENTITY:]


def confirmation_text(session):
    """What confirms the plan: the host name; on site, when the target holds an existing installation, a space and
    that disk's short identity as well (#1236 review 5559, finding 2: the host name is the new host's and does not show
    the mistake on the wrong machine)."""
    document = session.derived
    extra = [short_identity(d) for d in document["disks"] if d["role"] == "target" and installation_kinds(d)] \
        if onsite(session.context) else []
    return " ".join([document["host"]["hostname"], *extra])


def confirm(session, typed, now=None):
    """The typed text (confirmation_text) confirms this plan's digest, and nothing else; any other text confirms
    nothing. now: the confirmation's time, which the handoff carries (#1236 review 1, finding 4)."""
    ok, reasons = permitted(session, confirmation=False)
    if not ok:
        return refuse(session, "Nothing can be confirmed: " + "; ".join(reasons[:3]))
    if typed != confirmation_text(session):
        wanted = "the host name and the disk's short identity" if " " in confirmation_text(session) else "the host name"
        return dataclasses.replace(session, confirmed=None,
                                   message=f"That is not {wanted}: nothing is confirmed.")
    return dataclasses.replace(session, confirmed=session.plan["digest"],
                               confirmed_at=envelope.stamp(now) if now is not None else "",
                               message=f"Confirmed: this machine, the disk marked ERASE and plan "
                                       f"{session.plan['digest'][:12]}.")


@dataclasses.dataclass(frozen=True)
class Approved:
    """What a handoff receives: the checked derived input, its answer and plan, the report of the session, and the
    fresh observation it was checked against (the stick's boot step compares its own fresh one with it, #1236)."""
    document: dict
    answer_text: str
    plan: dict
    report: str
    observation: Optional[dict] = None
    confirmed_at: str = ""  # when the plan was confirmed (the handoff's time when the console did not record one)


def report(session):
    """The session report (no secret value): the plan, the findings, the requests for the controller."""
    lines = [f"doku-proxmox-bootstrap session report ({session.context.mode})",
             f"plan: {session.plan['digest'] if session.plan else 'none'}",
             f"confirmed: {session.confirmed or 'no'}",
             f"envelope: {session.envelope_line}"]
    lines += [f"{f.level}: {f.text}" for f in session.findings]
    lines += [f"request for the controller: {r.field} -> {r.value}" for r in session.requests]
    if session.requests and session.context.mode == OFFLINE:
        lines.append("these requests need a new bundle before this machine is installed")
    return "\n".join(lines) + "\n"


def refused_handoff(session, refusal):
    """A refused handoff voids the confirmation: the name is typed again once the reason is gone."""
    return void(session, str(refusal).replace("\n", " ") + "; read the hardware again (r on screen 1), then type the name again")


def handoff(session, fresh, now, deliver: Callable[[Approved], object]):
    """Everything checked again against a fresh observation and the clock, then deliver(Approved). Refused when the
    identity, a disk, the card, the stick, the plan's digest or expiry, the envelope or the confirmation is not as
    confirmed: an ambiguous match or any difference stops it."""
    moved = hardware_differences(session.seen, observation.check(fresh))
    again = recompute(dataclasses.replace(session, seen=fresh), session.derived, now)
    ok, reasons = permitted(again)
    if moved:
        ok, reasons = False, [f"the {', '.join(moved)} differ from what was confirmed", *reasons]
    if not ok:
        raise Refused("handoff refused:\n  " + "\n  ".join(reasons))
    if again.plan["digest"] != session.confirmed:
        raise Refused("handoff refused: the plan is not the one confirmed")
    plan.verify(session.plan, again.plan, now)
    read_authorization(again.context, now)
    return deliver(Approved(document=again.derived, answer_text=again.answer_text, plan=again.plan,
                            report=report(again), observation=again.seen,
                            confirmed_at=session.confirmed_at or envelope.stamp(now)))


class FileHandoff:
    """The handoff that writes the derived input, the answer, the plan and the report into a private directory (the
    stick's data partition later; the boot handoff is the proof of concept's).

    The directory exists only complete and only for the confirmation in force (#1235 review 1, finding 2): the files
    are written into a private temporary sibling, which is renamed to the directory last; clear() removes it and any
    partial sibling, and the console calls it at start and whenever a confirmation is voided."""
    PARTIAL = ".partial-"
    FILES = ("input.json", "answer.toml", "plan.json", "report.txt", "observation.json", "confirmation.json")

    def __init__(self, directory):
        self.directory = Path(directory)

    def partials(self):
        parent = self.directory.parent
        prefix = self.directory.name + self.PARTIAL
        return [p for p in parent.iterdir() if p.name.startswith(prefix)] if parent.is_dir() else []

    def clear(self):
        """No handoff left: the directory and every partial sibling removed (a link is removed, never followed). A
        removal that fails (a read-only partition) is a refusal that says an old handoff remains (#1235 review 2, N2)."""
        import shutil
        try:
            for path in [self.directory, *self.partials()]:
                if path.is_symlink() or path.is_file():
                    path.unlink()
                elif path.exists():
                    shutil.rmtree(path)
        except OSError as error:
            raise Refused(f"the old handoff could not be removed ({error.strerror or error.__class__.__name__}): an old "
                          f"handoff remains in {self.directory.parent}; remove it before the machine is installed") from None

    def __call__(self, approved):
        import tempfile
        from ..iso import write_private
        self.clear()
        staging = None
        try:
            self.directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=self.directory.name + self.PARTIAL, dir=self.directory.parent))
            staging.chmod(0o700)
            files = {"input.json": json.dumps(approved.document, indent=2, sort_keys=True) + "\n",
                     "answer.toml": approved.answer_text,
                     "plan.json": json.dumps(approved.plan, indent=2, sort_keys=True) + "\n",
                     "report.txt": approved.report,
                     "observation.json": json.dumps(approved.observation, indent=2, sort_keys=True) + "\n",
                     "confirmation.json": json.dumps({"confirmed_at": approved.confirmed_at}, sort_keys=True) + "\n"}
            for name in self.FILES:
                write_private(staging / name, files[name].encode())
            staging.rename(self.directory)  # the last step: before it, no handoff directory exists at all
        except OSError as error:
            self.clear()
            raise Refused(f"the handoff could not be written ({error.strerror or error.__class__.__name__}): "
                          "nothing was handed off") from None
        except BaseException:
            self.clear()
            raise
        return self.directory
