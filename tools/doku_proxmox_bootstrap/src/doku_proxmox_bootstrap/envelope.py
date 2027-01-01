"""The authorization envelope (doku.authorization-envelope/1): what the operator's decision for one machine allows to be
installed on it, and what the machine's console may still choose inside it (#1235, the lead's comment 5292).

Two levels of authorization. The envelope comes from the controller side, after the operator's decision for that
machine: it binds one base deployment input by its SHA-256 and the plan authorized for it by its digest (the console
recomputes that plan and compares, #1235 review 1, finding 4), and opens exactly three choices,

- which candidate disk is the target, that candidate's fingerprints approved for destruction copied from the envelope,
  never typed (a profile of one disk; for a profile of more than one, a mirror, the envelope authorizes exactly the
  base plan's target set, checked once as a set, and no member is exchanged on the console: the lead's decision, #1236
  comment 5526);
- a candidate kept out of the installation;
- the card that carries the management address, among management_macs.

Every other field of the base input stays as it is (host name, domain, address, gateway, DNS, profile, membership, the
other disks, the keys, the secret reference): a derived input that differs there is refused, and the difference named
as a change for the controller, which makes a new envelope. The on-site confirmation (the typed host name) binds the
derived plan's digest, not the envelope; the envelope stays valid until its expiry.

Only controller-side code calls build() (today the `envelope` stage, behind the stick stage's gate: the authorized
digest of the base input's plan). The console reads an envelope (read) and checks what it derived (derived_refusals);
nothing here lets it make, widen or extend one, and an altered envelope fails its digest.

The clock: created and expires are read against the reader's clock. Offline that is the machine's own, which may be
wrong; connected, the controller's. A clock before the creation time is refused as firmly as one after the expiry, and
both times are shown (window).

On-site selection (#1236, the lead's comment of 2027-01-01 and comment 5546) is a second schema beside it,
doku.onsite-authorization/1: one named host's intent with no hardware identity, for the machine the stick starts on.
The console derives the input from the fresh observation and the operator's two choices (derive), and
onsite_refusals holds it to the intent exactly; everything after (the plan, the typed host name bound to its digest,
the boot step) is the same as for a known machine, whose envelope keeps its exact-match rule.
"""
import copy
import datetime
import hashlib
import json
import re

from . import Refused, __version__, contracts, observation
from .deployment_input import SCHEMA_ID as INPUT_SCHEMA, VALIDATION_DOMAIN, VALIDATION_ONLY_PROFILES, \
    digest as input_digest, intent_meaning, meaning, pin
from .plan import STAMP, expiry as plan_expiry

SCHEMA = "doku.authorization-envelope/1"
DECISION = re.compile(r"[A-Za-z0-9#:._/ -]{1,120}")
# The fields of a deployment input the envelope opens; everything else must equal the base input's.
MIRROR_FIXED = ("a mirror's targets are changed on the controller, with a new plan and a new authorization, never "
                "exchanged here")
OPENED = "disks[].role, disks[].approved_for_destruction, network.interfaces[].management"


def envelope_digest(envelope):
    core = {k: v for k, v in envelope.items() if k != "digest"}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def stamp(moment):
    return moment.astimezone(datetime.timezone.utc).strftime(STAMP)


def parse(value):
    """A UTC time of the envelope; Refused when it is none (the schema's pattern admits month 13)."""
    try:
        return datetime.datetime.strptime(value, STAMP).replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        raise Refused(f"{str(value)[:32]!r} is not a time (YYYY-MM-DDTHH:MM:SSZ)") from None


def identity(disk):
    """The disk's identity as the envelope and the plan name it: the udev property the answer file selects it by."""
    return dict(zip(("property", "value"), pin(disk)))


def device(document):
    return {"netbox_device_id": document["source"]["netbox"]["device_id"], "asset_tag": document["target"]["asset_tag"],
            "system_identity": dict(sorted(document["target"]["identity"].items()))}


def closed(document):
    """The input without the opened fields: what a derived input must keep exactly."""
    fixed = copy.deepcopy(document)
    for disk in fixed["disks"]:
        disk.pop("role", None)
        disk.pop("approved_for_destruction", None)
    for card in fixed["network"]["interfaces"]:
        card.pop("management", None)
    return fixed


def differences(base, other, path="$"):
    """The paths where two JSON values differ (the first level that differs, not every leaf below it)."""
    if isinstance(base, dict) and isinstance(other, dict):
        for key in sorted(set(base) | set(other)):
            if key not in base or key not in other:
                yield f"{path}.{key}"
            else:
                yield from differences(base[key], other[key], f"{path}.{key}")
    elif isinstance(base, list) and isinstance(other, list) and len(base) == len(other):
        for index, (a, b) in enumerate(zip(base, other)):
            yield from differences(a, b, f"{path}[{index}]")
    elif base != other:
        yield path


def with_target(document, candidate):
    """The input with `candidate` (an envelope entry) the one target and every other disk kept out."""
    derived = copy.deepcopy(document)
    for disk in derived["disks"]:
        if identity(disk) == {"property": candidate["property"], "value": candidate["value"]}:
            disk["role"], disk["approved_for_destruction"] = "target", sorted(candidate["approved_for_destruction"])
        else:
            disk["role"], disk["approved_for_destruction"] = "excluded", []
    return derived


def with_card(document, mac):
    derived = copy.deepcopy(document)
    for card in derived["network"]["interfaces"]:
        card["management"] = card["mac"] == mac
    return derived


def build(document, profiles, settings, *, decision, created, expires, base_plan, candidates=(), cards=()):
    """The envelope for a checked base input (deployment_input.check). The base input's target disks are candidates
    with their approvals, its management card allowed; candidates adds disks of the base input, each
    {"id": one of its udev values, "approved": its fingerprints}; cards adds cards of the base input by MAC.

    Refused: a candidate the base input does not list exactly once, removable or of unknown removability, on USB, with a
    signature not approved or an approval of a signature it does not hold, or that the deployment input's own checks
    would refuse as the target; a card the base input does not list; a decision without a reference; an expiry not after
    the creation, or later than the base input's plan would expire; a base_plan (the authorized, verified plan) that is
    not the base input's. For a profile of more than one disk (a mirror) the candidates are exactly the base input's
    targets, checked once as a set: an extra candidate is refused (#1236 comment 5526). Controller-side code only."""
    if not isinstance(decision, str) or not DECISION.fullmatch(decision):
        raise Refused("the decision: where the operator's decision is recorded (a work package and its comment)")
    if base_plan["digests"]["input"] != input_digest(document):
        raise Refused("the base plan is not this input's plan: plan it and have that plan authorized")
    profile = profiles[document["profile"]]
    entries = [{**identity(d), "approved_for_destruction": sorted(d["approved_for_destruction"])}
               for d in document["disks"] if d["role"] == "target"]
    if profile["disks"] > 1 and candidates:
        raise Refused(f"profile {document['profile']} installs on {profile['disks']} disks: the envelope authorizes "
                      f"exactly the base plan's targets; {MIRROR_FIXED}")
    for extra in candidates:
        found = [d for d in document["disks"] if extra["id"] in d["udev"].values()]
        if len(found) != 1:
            raise Refused(f"candidate {extra['id']}: the base input lists {len(found)} disks with that identity, not one")
        (disk,) = found
        approved, held = sorted(set(extra["approved"])), {s["fingerprint"] for s in disk["signatures"]}
        if disk["removable"] is not False or disk["kind"] == "usb":
            raise Refused(f"candidate {extra['id']}: a removable disk, or one whose removability is unknown, is never a "
                          "candidate")
        if set(approved) - held:
            raise Refused(f"candidate {extra['id']}: approves {len(set(approved) - held)} signature(s) it does not hold")
        if held - set(approved):
            raise Refused(f"candidate {extra['id']}: {len(held - set(approved))} of its signature(s) not approved for "
                          "destruction: it could never be the target")
        entry = {**identity(disk), "approved_for_destruction": approved}
        if any((e["property"], e["value"]) == (entry["property"], entry["value"]) for e in entries):
            raise Refused(f"candidate {extra['id']}: already a candidate")
        entries.append(entry)
    for entry in entries if profile["disks"] == 1 else ():
        refused = meaning(with_target(document, entry), profile)
        if refused:
            raise Refused(f"candidate {entry['value']}: as the target, the input would be refused:\n  "
                          + "\n  ".join(refused))
    refused = meaning(document, profile) if profile["disks"] > 1 else []
    if refused:  # the set, once
        raise Refused("the base input's targets, as a set, would be refused:\n  " + "\n  ".join(refused))
    (base_card,) = [c["mac"] for c in document["network"]["interfaces"] if c["management"]]
    macs = [base_card]
    known = {c["mac"] for c in document["network"]["interfaces"]}
    for mac in cards:
        mac = mac.lower()
        if mac not in known:
            raise Refused(f"card {mac}: not a card of the base input")
        if mac not in macs:
            macs.append(mac)
    if expires <= created:
        raise Refused(f"the envelope would expire ({stamp(expires)}) before it is made ({stamp(created)})")
    _, until = plan_expiry(document, settings)
    if expires > until:
        raise Refused(f"the envelope would outlive the base input's plan ({stamp(until)}): observe the machine again, "
                      "or an earlier expiry")
    envelope = {"schema": SCHEMA, "generator": __version__, "device": device(document),
                "base_input": {"sha256": input_digest(document)},
                "base_plan": {"digest": base_plan["digest"]}, "candidate_disks": entries, "management_macs": macs,
                "layouts": [document["profile"]], "created": stamp(created), "expires": stamp(expires),
                "decision": {"reference": decision}}
    envelope["digest"] = envelope_digest(envelope)
    return contracts.check(envelope, SCHEMA, "the envelope")


def opened(envelope, document):
    """What the envelope opens beyond the base input's own plan: (kind, the base input's disk or the MAC) for each
    candidate that plan keeps and each card other than its management card. Empty: the plan's authorization covers
    the envelope; otherwise the envelope needs its own (#1235 review 1, finding 5)."""
    targets = {tuple(identity(d).values()) for d in document["disks"] if d["role"] == "target"}
    (card,) = [c["mac"] for c in document["network"]["interfaces"] if c["management"]]
    found = []
    for candidate in envelope["candidate_disks"]:
        if (candidate["property"], candidate["value"]) not in targets:
            (disk,) = [d for d in document["disks"] if tuple(identity(d).values()) == (candidate["property"],
                                                                                      candidate["value"])]
            found.append(("disk", disk))
    found += [("card", mac) for mac in envelope["management_macs"] if mac != card]
    return found


def opened_lines(envelope, document):
    """One line per opened choice, for the operator to authorize the envelope's digest on."""
    lines = []
    for kind, item in opened(envelope, document):
        if kind == "disk":
            name, value = pin(item)
            lines.append(f"MAY BE ERASED  {item['size_bytes'] / 2**30:.0f} GiB  {item['model']}  {name}={value}  "
                         f"({len(item['signatures'])} signature(s), kept by the plan)")
        else:
            lines.append(f"MAY CARRY THE MANAGEMENT ADDRESS  card {item}  (not the plan's card)")
    return lines


def window(envelope, now):
    """(permitted by the clock, the line that says so with both times and the clock's)."""
    created, expires = parse(envelope["created"]), parse(envelope["expires"])
    times = f"made {envelope['created']}, expires {envelope['expires']}; this machine's clock reads {stamp(now)}"
    if now < created:
        return False, f"the clock is before the envelope was made ({times}): the clock is wrong or the envelope is not this one's"
    if now > expires:
        return False, f"the envelope expired ({times})"
    return True, f"valid ({times}; offline, only as good as this clock)"


def verify(envelope, base):
    """The envelope, if it is one for this base input and unaltered (its window aside); Refused otherwise."""
    contracts.check(envelope, SCHEMA, "the envelope")
    if envelope_digest(envelope) != envelope["digest"]:
        raise Refused("the envelope was altered after it was made: its digest does not match its content")
    for name in ("created", "expires"):
        try:
            parse(envelope[name])
        except Refused as refusal:
            raise Refused(f"the envelope's {name}: {refusal}") from None
    if envelope["base_input"]["sha256"] != input_digest(base):
        raise Refused("the envelope is for another deployment input: this machine's input is not the one decided on")
    if envelope["device"] != device(base):
        raise Refused("the envelope names another device than the deployment input")
    return envelope


def read(envelope, base, now):
    """The envelope, if it is one for this base input, unaltered and inside its window by `now`; Refused otherwise."""
    verify(envelope, base)
    ok, line = window(envelope, now)
    if not ok:
        raise Refused(line)
    return envelope


def candidate_of(envelope, disk):
    mine = identity(disk)
    return next((c for c in envelope["candidate_disks"] if (c["property"], c["value"]) == (mine["property"], mine["value"])),
                None)


def derived_refusals(envelope, base, derived):
    """Why a derived input is not inside the envelope; empty when it is. Each reason names the field: a field the
    envelope does not open is a change for the controller. The caller still runs deployment_input.check on it."""
    found = contracts.errors(derived, "doku.deployment-input/1")
    if found:
        return found
    controller = list(differences(closed(base), closed(derived)))
    if controller:
        return [f"{path}: differs from the decided input: a change for the controller (a new envelope), not made here"
                for path in controller]
    reasons = []
    for index, (before, after) in enumerate(zip(base["disks"], derived["disks"])):
        where, candidate = f"disks[{index}] ({identity(after)['value']})", candidate_of(envelope, after)
        if candidate is None:
            if (after["role"], after["approved_for_destruction"]) != (before["role"], before["approved_for_destruction"]):
                reasons.append(f"{where}: not a candidate of the envelope: its role is the controller's")
        elif after["role"] == "target":
            if sorted(after["approved_for_destruction"]) != sorted(candidate["approved_for_destruction"]):
                reasons.append(f"{where}: its approvals are not the envelope's for this candidate")
        elif after["approved_for_destruction"]:
            reasons.append(f"{where}: a kept disk approves no destruction")
    cards = [c["mac"] for c in derived["network"]["interfaces"] if c["management"]]
    if len(cards) != 1:
        reasons.append(f"network.interfaces: {len(cards)} management cards: exactly one")
    elif cards[0] not in envelope["management_macs"]:
        reasons.append(f"network.interfaces: the management card {cards[0]} is not one the envelope allows")
    if derived["profile"] not in envelope["layouts"]:
        reasons.append(f"profile {derived['profile']}: not a layout the envelope allows")
    return reasons


# ── On-site selection (doku.onsite-authorization/1) ─────────────────────────────────────────────────────────────


ONSITE = "doku.onsite-authorization/1"
ONSITE_MAX = datetime.timedelta(hours=72)      # the lead's decision: several machines racked over more than one day
ONSITE_DEFAULT = datetime.timedelta(hours=24)
# A deployment input's hardware: what the intent leaves out and the console derives from the fresh observation.
HARDWARE_FIELDS = (("source", "observation"), ("target", "identity"), ("network", "interfaces"), ("disks",))


def is_onsite(document):
    return isinstance(document, dict) and document.get("schema") == ONSITE


def intent_of(document):
    """A deployment input without its schema and its hardware: what an on-site authorization fixes."""
    intent = copy.deepcopy(document)
    intent.pop("schema", None)
    for path in HARDWARE_FIELDS:
        node = intent
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(path[-1], None)
    return intent


def canonical_sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def plan_inputs(settings, first_boot):
    return {"settings_sha256": canonical_sha256(settings), "first_boot_sha256": hashlib.sha256(first_boot).hexdigest()}


def intent_refusals(intent, settings):
    """Why the intent cannot be installed on site (empty: it can): the profile one disk, the release the pinned one,
    the intent's own meaning (deployment_input.intent_meaning)."""
    profiles = settings["deployment_profiles"]
    name = intent["profile"]
    if name not in profiles:
        return [f"profile {name}: not among the settings' profiles ({sorted(profiles)})"]
    profile = profiles[name]
    reasons = []
    if profile["disks"] != 1:
        reasons.append(f"profile {name} installs on {profile['disks']} disks: on-site selection chooses exactly one "
                       "target disk (a profile of one disk only)")
    if name in VALIDATION_ONLY_PROFILES and intent["host"]["domain"] != VALIDATION_DOMAIN:
        reasons.append(f"profile {name}: a validation profile, for a machine of the domain {VALIDATION_DOMAIN} only")
    if intent["os"]["release"] != settings["iso"]["release"]:
        reasons.append(f"os.release {intent['os']['release']}: the pinned ISO is {settings['iso']['release']}")
    return reasons + intent_meaning(intent, profile)


def build_onsite(intent, settings, first_boot, *, decision, created, expires):
    """The on-site authorization of one named host's intent. Refused: an intent the schema or its meaning refuses (a
    hardware field in it among them), a profile of more than one disk, a decision without a reference, an expiry not
    after the creation or more than ONSITE_MAX after it. Controller-side code only (the onsite-bundle stage)."""
    if not isinstance(decision, str) or not DECISION.fullmatch(decision):
        raise Refused("the decision: where the operator's decision is recorded (a work package and its comment)")
    if expires <= created:
        raise Refused(f"the authorization would expire ({stamp(expires)}) before it is made ({stamp(created)})")
    if expires - created > ONSITE_MAX:
        raise Refused(f"an on-site authorization lasts at most {ONSITE_MAX.total_seconds() / 3600:.0f} hours")
    made = {"schema": ONSITE, "generator": __version__, "selection": "on-site", "intent": copy.deepcopy(intent),
            "plan_inputs": plan_inputs(settings, first_boot), "created": stamp(created), "expires": stamp(expires),
            "decision": {"reference": decision}}
    made["digest"] = envelope_digest(made)
    contracts.check(made, ONSITE, "the on-site authorization")
    reasons = intent_refusals(made["intent"], settings)
    if reasons:
        raise Refused("the intent cannot be installed on site:\n  " + "\n  ".join(reasons))
    return made


def authorization_lines(made):
    """What the operator authorizes by the digest: the host, the window, and exactly what may be erased."""
    intent = made["intent"]
    host, net = intent["host"], intent["network"]
    return [f"HOST  {host['hostname']}.{host['domain']}  (NetBox device {intent['source']['netbox']['device_id']}, "
            f"asset {intent['target']['asset_tag']}), profile {intent['profile']}, Proxmox VE {intent['os']['release']}",
            f"NETWORK  {net['address']}  gateway {net['gateway']}  DNS {net['dns']}  (the card chosen on site)",
            f"VALID  {made['created']} to {made['expires']}, by the clock of the machine it is used on",
            "MAY BE ERASED  exactly one internal, non-removable disk, chosen on the console of the machine this stick "
            "starts, each of its signatures acknowledged there; every other disk is excluded and never written"]


def verify_onsite(made, settings, first_boot):
    """The authorization, if it is one, unaltered, of this package and made with these settings and this first-boot
    script (its window aside); Refused otherwise."""
    contracts.check(made, ONSITE, "the on-site authorization")
    if envelope_digest(made) != made["digest"]:
        raise Refused("the authorization was altered after it was made: its digest does not match its content")
    for name in ("created", "expires"):
        try:
            parse(made[name])
        except Refused as refusal:
            raise Refused(f"the authorization's {name}: {refusal}") from None
    if parse(made["expires"]) - parse(made["created"]) > ONSITE_MAX:
        raise Refused(f"the authorization lasts longer than {ONSITE_MAX.total_seconds() / 3600:.0f} hours")
    if made["generator"] != __version__:
        raise Refused(f"the authorization was made by doku_proxmox_bootstrap {made['generator']}, this stick runs "
                      f"{__version__}: a new bundle")
    if made["plan_inputs"] != plan_inputs(settings, first_boot):
        raise Refused("the authorization was made with other settings or another first-boot script than this stick's: "
                      "a new bundle")
    reasons = intent_refusals(made["intent"], settings)
    if reasons:
        raise Refused("the intent cannot be installed on site: " + "; ".join(reasons))
    return made


def read_onsite(made, settings, first_boot, now):
    verify_onsite(made, settings, first_boot)
    ok, line = window(made, now)
    if not ok:
        raise Refused(line)
    return made


def derive(made, seen, targets=(), approved=(), card=None):
    """The deployment input of the observed machine under the authorization's intent: targets (udev values) the target
    and every other disk excluded, approved the target's acknowledged fingerprints, card the management card's MAC
    (None: none chosen yet). Nothing is preselected: with no targets no disk is the target, and the input is refused
    until the operator chose one. Refused when the observation cannot give an input (a disk without a stable identity,
    which could not be excluded with certainty, among them)."""
    document = {"schema": INPUT_SCHEMA, **copy.deepcopy(made["intent"])}
    document["source"]["observation"] = observation.source(seen)
    document["target"]["identity"] = observation.identity(seen)
    document["network"]["interfaces"] = observation.interfaces(seen, card)
    document["disks"] = observation.disks(seen, targets, approved)
    return document


def onsite_refusals(made, derived, profiles):
    """Why a derived input is not one the on-site authorization allows; empty when it is. The intent's every field
    exactly (a difference is a change for the controller), one target at most (meaning() then asks for exactly the
    profile's one). The caller still runs deployment_input.check on it."""
    found = contracts.errors(derived, INPUT_SCHEMA)
    if found:
        return found
    reasons = [f"{path}: differs from the authorized intent: a change for the controller (a new bundle), not made here"
               for path in differences(made["intent"], intent_of(derived))]
    profile = profiles.get(derived["profile"], {})
    if profile.get("disks") != 1:
        reasons.append(f"profile {derived['profile']}: on-site selection installs on exactly one disk")
    targets = [d for d in derived["disks"] if d["role"] == "target"]
    if len(targets) > 1:
        reasons.append(f"disks: {len(targets)} targets: on-site selection chooses exactly one")
    return reasons
