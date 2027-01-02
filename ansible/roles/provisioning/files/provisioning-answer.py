#!/usr/bin/env python3
"""Releases one approved answer, once, to the machine its plan is for (#1237, brief 5611). Standard library, loopback,
behind nginx, one request at a time. The official installer does the rest (its HTTP fetch, its webhook).

An authorization is opened from the workstation (make provisioning-authorize: the authorized plan, an observation of
the machine) and sent here over SSH; this service never makes or extends one. What a request says is a claim from the
LAN: its identifiers select an authorization, they prove nothing.
- POST /answer (HTTPS): the answer only if exactly one authorization is open, not expired, and names this machine: the
  posted card addresses hold its plan's, the serial and UUID are the plan's when it has them, the product and the ISO
  release are the plan's. It is used, on disk, before the answer is sent, and the answer file is removed: a second
  request is refused. Every refusal is one text; the reason goes to the journal with the authorization's id only.
- POST /clear (HTTPS): the authorization's disks to clear (#1237, comment 5667), for the live system that starts the
  installer, on the answer's own rule (exactly one open authorization, not expired, names this machine); it leaves the
  authorization open, so the installer's own request still decides the answer. Each disk by its pin and size, as the
  plan the operator authorized lists it: the list comes from the authorization, never from the machine.
- POST /installed/<id> (HTTPS): the installer's post-installation notice, kept once for that installation (used, the
  same machine), which closes it. No notice leaves it used, never open.
- Every refused request that names an authorization is also kept on it (time and reason): the finish command stops on
  one, since the answer may have gone to another machine (make provisioning-finish).
- POST /waiting (HTTPS): a machine in discovery that waits for its approval (#1304) asks whether an authorization is
  open for it, on the answer's own rule; it starts the installer itself when one is (and the installer still asks for
  its answer). Nothing is noted on an authorization: a question, not a request. The machine's model is kept, by a
  digest of its cards, for the waiting-machines metric (admin metrics), which names no serial and no card.
- GET /authorized/<card>.ipxe (HTTP): the menu's fragment: `set class` to what the menu may start by itself for that
  card (classify) and, while an open authorization names it, `set authorized <host>`. The class comes from the
  authorizations and the card registry the workstation keeps here (admin card), never from the machine.
State: one JSON file per authorization, the registry and the waiting machines, each written whole, under one lock
shared with the admin commands (open, list, revoke, notice, status, card, cards, waiting,
metrics), which run as this service's
user (provisioning-authorization)."""
import datetime
import fcntl
import hashlib
import http.server
import json
import os
import re
import sys
from pathlib import Path

SCHEMA = "doku.network-authorization/1"
REFUSED = b"no answer for this machine: ask the operator for a new authorization\n"
STAMP = "%Y-%m-%dT%H:%M:%SZ"
MAX_VALIDITY = datetime.timedelta(hours=4)
KEEP = 200
LIMIT = 1 << 20
ID = re.compile(r"[0-9a-f]{32}")
MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")
FORMS = {"system_uuid": re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
         "system_serial": re.compile(r"[A-Za-z0-9._-]{1,64}")}
KEYS = {"schema", "id", "device", "match", "iso", "plan_digest", "answer_sha256", "created", "expires", "clear"}
PIN_KEYS = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")
PIN_VALUE = re.compile(r"[A-Za-z0-9#+.:=@_-]{1,128}")
MAX_CLEAR = 16
KEEP_REFUSALS = 20
CARD_CLASSES = ("installed", "hold")  # the registry's; "authorized" and "new" are never stored
FORGOTTEN = "forgotten"  # the registry's too: a card whose past authorizations no longer count, until the next one
KEEP_WAITING = 50
WAITING_FOR = datetime.timedelta(days=1)  # a machine that stopped asking longer ago is forgotten
MODEL = re.compile(r"[A-Za-z0-9 ._()/+-]{1,64}")
NOTICE_CARDS = "network-interfaces"  # proxmox-post-hook's form (kebab-case)


class Refusal(Exception):
    """Why a request gets the one refusal text: for the journal, never for the machine."""

    def __init__(self, reason, record=None):
        super().__init__(reason)
        self.reason, self.record = reason, record


def stamp(moment):
    return moment.strftime(STAMP)


def parse(text):
    return datetime.datetime.strptime(text, STAMP).replace(tzinfo=datetime.timezone.utc)


def write_whole(path, data):
    """path holds data or what it held before, never a part: temporary file, fsync, rename, fsync of the directory."""
    partial = path.parent / f".{path.name}.partial"
    with open(partial, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(partial, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class State:
    """The state directory, used under its lock only (with State(directory) as state: ...)."""

    def __init__(self, directory):
        self.root = Path(directory)

    def __enter__(self):
        for name in ("authorizations", "answers", "notices"):
            (self.root / name).mkdir(mode=0o700, exist_ok=True)
        self.lock = open(self.root / "lock", "a")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        self.lock.close()

    def records(self):
        found = []
        for path in sorted((self.root / "authorizations").glob("*.json")):
            try:
                found.append(json.loads(path.read_text()))
            except (OSError, ValueError):
                raise Refusal(f"{path.name} is unreadable: a person looks at it before anything is answered") from None
        return found

    def save(self, record):
        write_whole(self.root / "authorizations" / f"{record['id']}.json", (json.dumps(record, indent=2) + "\n").encode())

    def answer_path(self, record):
        return self.root / "answers" / f"{record['id']}.toml"

    def forget_answer(self, record):
        self.answer_path(record).unlink(missing_ok=True)

    def read_json(self, name, default):
        try:
            return json.loads((self.root / name).read_text())
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            raise Refusal(f"{name} is unreadable: a person looks at it before anything is answered") from None

    def write_json(self, name, data):
        write_whole(self.root / name, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())

    def note(self, refusal, now):
        """A refused request that named an authorization, kept on it (time and reason, the latest few)."""
        if refusal.record is not None:
            refusal.record["refused"] = (refusal.record.get("refused", []) + [{"at": stamp(now), "reason": refusal.reason}])[-KEEP_REFUSALS:]
            self.save(refusal.record)


def status(record, now):
    """open, expired, used, closed or revoked: an open one past its expiry is expired, never answered."""
    return "expired" if record["state"] == "open" and now > parse(record["expires"]) else record["state"]


def identifiers(document, cards_key="network_interfaces"):
    """What an installer's request or notice claims: the firmware's serial and UUID (absent when it has none), every
    card's address, the product and the ISO release; lower case as the plan's. Each document in its own form: the
    answer request's keys are snake_case (proxmox-fetch-answer, network_interfaces), the notice's kebab-case
    (proxmox-post-hook, network-interfaces); a document in the other form names no card, so names nothing."""
    if not isinstance(document, dict):
        raise Refusal("not a JSON object")
    document = document["sysinfo"] if isinstance(document.get("sysinfo"), dict) else document
    get = lambda parent, key: parent.get(key) if isinstance(parent.get(key), dict) else {}  # noqa: E731
    text = lambda value: value.strip() if isinstance(value, str) and value.strip() else None  # noqa: E731
    system = get(get(document, "dmi"), "system")
    cards = document.get(cards_key) if isinstance(document.get(cards_key), list) else []
    return {"system_uuid": (text(system.get("uuid")) or "").lower() or None, "system_serial": text(system.get("serial")),
            "macs": {c["mac"].strip().lower() for c in cards if isinstance(c, dict) and isinstance(c.get("mac"), str)},
            "product": get(document, "product").get("product"),
            "release": (str(get(document, "iso").get("release")), str(get(document, "iso").get("isorelease")))}


def names(record, seen):
    """Whether a request claims the plan's machine: every card address the authorization names among the request's,
    and its serial and UUID when it names them."""
    match = record["match"]
    return set(match["macs"]) <= seen["macs"] and all(seen[k] == match[k] for k in FORMS if k in match)


def answer(directory, body, now):
    """(HTTP status, content type, body) for the installer's request; the authorization used before the answer leaves."""
    try:
        seen = identifiers(json.loads(body))
        with State(directory) as state, noted(state, now):
            record = the_open_one(state, seen, now)
            if seen["product"] != "pve" or seen["release"] != (record["iso"]["release"], record["iso"]["isorelease"]):
                raise Refusal("the installer is another product or release than the plan's", record)
            try:
                text = state.answer_path(record).read_bytes()
            except OSError:
                raise Refusal("the authorization's answer is missing", record) from None
            if hashlib.sha256(text).hexdigest() != record["answer_sha256"]:
                raise Refusal("the answer on disk is not the authorized one", record)
            record.update(state="used", used=stamp(now))
            state.save(record)  # used before sent: a lost response costs a new authorization, never a second installation
            state.forget_answer(record)
    except (ValueError, RecursionError):
        return refuse(Refusal("the request is not JSON"))
    except Refusal as refusal:
        return refuse(refusal)
    log(f"answered: authorization {record['id'][:8]}… for {record['device']}, used")
    return 200, "application/toml", text


class noted:
    """Keeps a refusal that names an authorization on it, under the state's lock, and lets it go on."""

    def __init__(self, state, now):
        self.state, self.now = state, now

    def __enter__(self):
        return self

    def __exit__(self, kind, refusal, trace):
        if isinstance(refusal, Refusal):
            self.state.note(refusal, self.now)
        return False


def the_open_one(state, seen, now):
    """The one open authorization that names this machine, or Refusal (naming the latest one that does, if any)."""
    named = [r for r in state.records() if names(r, seen)]
    open_ = [r for r in named if status(r, now) == "open"]
    if len(open_) != 1:
        latest = max(named, key=lambda r: r["created"]) if named else None
        raise Refusal(f"{len(open_)} open authorizations name this machine"
                      + (f"; the latest is {status(latest, now)}" if latest and not open_ else ""), latest)
    return open_[0]


def clear(directory, body, now):
    """(HTTP status, content type, body): the disks to clear of the one open authorization that names this machine, for
    the live system about to start the installer. The authorization stays open; the time is kept on it."""
    try:
        seen = identifiers(json.loads(body))
        with State(directory) as state, noted(state, now):
            record = the_open_one(state, seen, now)
            record["clear_sent"] = stamp(now)
            state.save(record)
    except (ValueError, RecursionError):
        return refuse(Refusal("the request is not JSON"))
    except Refusal as refusal:
        return refuse(refusal)
    listed = record.get("clear", [])
    log(f"disks to clear sent: authorization {record['id'][:8]}… for {record['device']}, {len(listed)} disk(s)")
    return 200, "application/json", (json.dumps({"device": record["device"], "clear": listed}) + "\n").encode()


def refuse(refusal):
    log(f"refused: {refusal.reason}" + (f" (authorization {refusal.record['id'][:8]}…)" if refusal.record else ""))
    return 403, "text/plain", REFUSED


def log(line):
    print(line, file=sys.stderr, flush=True)


def classify(state, mac, now):
    """(class, host) for a card, what the menu may start by itself (#1304), in this order:
    - hold: the registry says a person decides (a known machine whose old disk must not start, a retired one); with an
      open authorization, its entry is shown and still waits for a person;
    - authorized: exactly one open authorization names the card (the host's name with it); two or more are a doubt;
    - installed: the registry says so, or the latest authorization that names the card closed with its notice: the menu
      leaves to the machine's own disk;
    - new: nothing here names the card, or a person forgot it since: the read-only discovery starts, and the machine
      waits for its approval.
    None, and the menu starts nothing, on a doubt: the state cannot be read, two open authorizations name the card, the
    latest one was used and its installation never sent its notice (what its disk holds is not known), the registry says another
    thing."""
    records = state.records()
    named = [r for r in records if mac in r["match"]["macs"]]
    open_ = [r for r in named if status(r, now) == "open"]
    registered = state.read_json("cards.json", {}).get(mac)
    if len(open_) > 1 or registered not in (None, FORGOTTEN, *CARD_CLASSES):
        return None, None
    host = open_[0]["device"] if open_ else None
    if registered == "hold":
        return "hold", host
    if host:
        return "authorized", host
    latest = max(named, key=lambda r: r["created"])["state"] if named and registered != FORGOTTEN else None
    if latest == "used":
        return None, None
    if registered == "installed" or latest == "closed":
        return "installed", None
    return "new", None


def menu(directory, card, now):
    """The menu's fragment for a card (12 hex digits, iPXE's hexraw): `set class <class>` (classify) and the host's name
    while exactly one open authorization names that card; nothing when in doubt, so the menu starts nothing. It decides
    no installation: the answer is decided on the installer's own request."""
    mac = ":".join(card[i:i + 2] for i in range(0, 12, 2))
    try:
        with State(directory) as state:
            kind, host = classify(state, mac, now)
    except Refusal as refusal:
        log(f"menu: {refusal.reason}")
        kind, host = None, None
    return b"#!ipxe\n" + (f"set class {kind}\n".encode() if kind else b"") + \
        (f"set authorized {host}\n".encode() if host else b"")


def model_of(document):
    """The machine's model as it claims it, for the metric: a short printable name, or "unknown"."""
    value = document.get("model") if isinstance(document, dict) else None
    value = " ".join(value.split()) if isinstance(value, str) else ""
    return value if MODEL.fullmatch(value) else "unknown"


def waiting(directory, body, now):
    """(HTTP status, content type, body) for a machine in discovery that waits: {"state": "authorized"} when exactly
    one open authorization names it (the answer's rule), {"state": "waiting"} otherwise. Kept: its model and when it
    last asked, by a digest of its cards; never its serial or a card."""
    try:
        document = json.loads(body)
        seen = identifiers(document)
        if not seen["macs"]:
            raise Refusal("a waiting machine names no card")
        key = hashlib.sha256(",".join(sorted(seen["macs"])).encode()).hexdigest()[:16]
        with State(directory) as state:
            open_ = [r for r in state.records() if names(r, seen) and status(r, now) == "open"]
            machines = {k: v for k, v in state.read_json("waiting.json", {}).items()
                        if now - parse(v["last"]) <= WAITING_FOR}
            machines[key] = {"model": model_of(document), "first": machines.get(key, {}).get("first", stamp(now)),
                             "last": stamp(now)}
            machines = dict(sorted(machines.items(), key=lambda kv: kv[1]["last"])[-KEEP_WAITING:])
            state.write_json("waiting.json", machines)
    except (ValueError, RecursionError, KeyError, TypeError):
        return refuse(Refusal("the request is not JSON of its form"))
    except Refusal as refusal:
        return refuse(refusal)
    answer_ = {"state": "authorized" if len(open_) == 1 else "waiting"}
    return 200, "application/json", (json.dumps(answer_) + "\n").encode()


def installed(directory, record_id, body, now):
    """(status, body): the post-installation notice of a used authorization, from the same machine, kept once."""
    try:
        seen = identifiers(json.loads(body), NOTICE_CARDS)
        with State(directory) as state, noted(state, now):
            record = next((r for r in state.records() if r["id"] == record_id), None)
            if record is None:
                raise Refusal(f"no authorization {record_id}")
            if record["state"] != "used":
                raise Refusal(f"the authorization is {status(record, now)}", record)
            if not names(record, seen):
                raise Refusal("the notice is from another machine", record)
            write_whole(state.root / "notices" / f"{record_id}.json", body)
            record.update(state="closed", closed=stamp(now))
            state.save(record)
            register_installed(state, record)
    except (ValueError, RecursionError):
        log(f"notice refused: not JSON (authorization {record_id[:8]}…)")
        return 403, REFUSED
    except Refusal as refusal:
        log(f"notice refused: {refusal.reason}" + (f" (authorization {refusal.record['id'][:8]}…)" if refusal.record else ""))
        return 403, REFUSED
    log(f"notice: authorization {record_id[:8]}… for {record['device']} closed, the notice kept")
    return 200, b"recorded\n"


def checked_bundle(bundle, now):
    """The record and the answer an open request carries, or SystemExit with the reason."""
    if not isinstance(bundle, dict) or set(bundle) != {"authorization", "answer"} or not isinstance(bundle["answer"], str):
        raise SystemExit("not an authorization bundle")
    record, text = bundle["authorization"], bundle["answer"]
    if not isinstance(record, dict) or set(record) != KEYS or record["schema"] != SCHEMA:
        raise SystemExit(f"not a {SCHEMA}")
    match, iso = record["match"], record["iso"]
    ok = (isinstance(record["id"], str) and ID.fullmatch(record["id"])
          and isinstance(record["device"], str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", record["device"])
          and isinstance(match, dict) and set(match) - {"macs"} <= set(FORMS)
          and isinstance(match.get("macs"), list) and match["macs"]
          and all(isinstance(m, str) and MAC.fullmatch(m) for m in match["macs"])
          and all(isinstance(match[k], str) and FORMS[k].fullmatch(match[k]) for k in set(match) - {"macs"})
          and all(isinstance(record[k], str) and re.fullmatch(r"[0-9a-f]{64}", record[k])
                  for k in ("plan_digest", "answer_sha256"))
          and isinstance(iso, dict) and set(iso) == {"release", "isorelease"}
          and all(isinstance(v, str) and re.fullmatch(r"[0-9]+(\.[0-9]+)?", v) for v in iso.values()))
    if not ok:
        raise SystemExit("the authorization's fields are not of their form")
    listed = record["clear"]
    if not (isinstance(listed, list) and len(listed) <= MAX_CLEAR
            and all(isinstance(e, dict) and set(e) == {"property", "value", "size_bytes"} and e["property"] in PIN_KEYS
                    and isinstance(e["value"], str) and PIN_VALUE.fullmatch(e["value"])
                    and type(e["size_bytes"]) is int and e["size_bytes"] > 0 for e in listed)
            and len({(e["property"], e["value"]) for e in listed}) == len(listed)):
        raise SystemExit(f"clear: at most {MAX_CLEAR} disks, each once, by its pin (ID_SERIAL, ID_SERIAL_SHORT or ID_WWN) "
                         "and size")
    try:
        created, expires = parse(record["created"]), parse(record["expires"])
    except (TypeError, ValueError):
        raise SystemExit("created and expires: UTC times") from None
    if not created - datetime.timedelta(minutes=10) <= now < expires or expires - created > MAX_VALIDITY:
        raise SystemExit(f"the authorization is not valid now, or for longer than {MAX_VALIDITY}")
    if hashlib.sha256(text.encode()).hexdigest() != record["answer_sha256"]:
        raise SystemExit("the answer is not the one the authorization names")
    if not re.search(r'^root-password-hashed = "\$6\$', text, re.M) or re.search(r"^root-password\s*=", text, re.M):
        raise SystemExit("the answer holds no password hash, or a plain password")
    if not re.search(rf'^url = "https://[^"/]+/installed/{record["id"]}"$', text, re.M):
        raise SystemExit("the answer does not send its notice to this authorization")
    return record, text


def admin_open(directory, bundle, now):
    record, text = checked_bundle(bundle, now)
    with State(directory) as state:
        records = state.records()
        if any(r["id"] == record["id"] for r in records) or len(records) >= KEEP:
            raise SystemExit("this authorization exists already, or too many are kept: remove the handled ones first")
        for other in (r for r in records if status(r, now) == "open"):
            if other["device"] == record["device"] or set(other["match"]["macs"]) & set(record["match"]["macs"]):
                raise SystemExit(f"authorization {other['id']} for {other['device']} is open for the same machine: "
                                 "revoke it first")
        cards = state.read_json("cards.json", {})
        write_whole(state.answer_path(record), text.encode())
        state.save({**record, "state": "open"})
        forgotten = {mac for mac in record["match"]["macs"] if cards.get(mac) == FORGOTTEN}
        if forgotten:  # from here on, this authorization says what the card is
            state.write_json("cards.json", {mac: kind for mac, kind in cards.items() if mac not in forgotten})
    return f"opened {record['id']} for {record['device']} until {record['expires']} (plan {record['plan_digest'][:16]})"


def admin_list(directory, now):
    with State(directory) as state:
        records = state.records()
        for record in records:
            if status(record, now) == "expired":
                state.forget_answer(record)
    lines = [f"{r['id']}  {r['device']:<24} {status(r, now):<8} created {r['created']}  expires {r['expires']}"
             + "".join(f"  {k} {r[k]}" for k in ("used", "closed", "revoked") if k in r) for r in records]
    return "\n".join(lines) or "no authorization"


def admin_revoke(directory, record_id, now):
    with State(directory) as state:
        record = next((r for r in state.records() if r["id"] == record_id), None)
        if record is None or record["state"] not in ("open", "used", "closed"):
            raise SystemExit(f"no open, used or closed authorization {record_id}")
        record.update(state="revoked", revoked=stamp(now))
        state.save(record)
        state.forget_answer(record)
    return f"revoked {record_id} for {record['device']}"


def admin_notice(directory, record_id):
    """The kept notice of a closed authorization: its host keys check the first SSH connection to the new host. None for
    a revoked one: the operator revokes when the machine's own screen did not show the installation finishing (anyone
    who took the answer on the LAN knows the notice's address)."""
    if not ID.fullmatch(record_id):
        raise SystemExit("an authorization id: 32 hex digits")
    with State(directory) as state:
        record = next((r for r in state.records() if r["id"] == record_id), None)
        if record is None or record["state"] != "closed":
            raise SystemExit(f"authorization {record_id} is {record['state'] if record else 'unknown'}: no notice is given")
        try:
            return (state.root / "notices" / f"{record_id}.json").read_text()
        except OSError:
            raise SystemExit(f"no notice for authorization {record_id}") from None


def admin_status(directory, record_id, now):
    """One authorization as the finish command reads it: its state (expired when open past its expiry), its times, the
    refused requests that named it, whether the disks to clear were sent, and the installer's notice once closed."""
    if not ID.fullmatch(record_id):
        raise SystemExit("an authorization id: 32 hex digits")
    with State(directory) as state:
        record = next((r for r in state.records() if r["id"] == record_id), None)
        if record is None:
            raise SystemExit(f"no authorization {record_id}")
        shown = {k: record[k] for k in ("id", "device", "plan_digest", "created", "expires", "used", "closed", "revoked",
                                        "clear_sent", "refused") if k in record}
        shown.update(state=status(record, now), clear=len(record.get("clear", [])))
        if record["state"] == "closed":
            try:
                shown["notice"] = json.loads((state.root / "notices" / f"{record_id}.json").read_text())
            except (OSError, ValueError):
                shown["notice"] = None
    return json.dumps(shown, sort_keys=True)


def register_installed(state, record):
    """A closed authorization's cards: installed here, so the menu leaves to the machine's disk (a held card stays held)."""
    cards = state.read_json("cards.json", {})
    cards.update({mac: "installed" for mac in record["match"]["macs"] if cards.get(mac) != "hold"})
    state.write_json("cards.json", cards)


def admin_card(directory, mac, kind):
    """The registry: a card is `installed` (the menu leaves to its disk by itself), `hold` (a person decides, nothing
    starts) or forgotten (`forget`: a new machine again). Kept on this VM only, never in Git."""
    mac = mac.lower()
    if not MAC.fullmatch(mac) or kind not in (*CARD_CLASSES, "forget"):
        raise SystemExit("card <aa:bb:cc:dd:ee:ff> installed|hold|forget")
    with State(directory) as state:
        cards = state.read_json("cards.json", {})
        if kind == "forget":
            cards.pop(mac, None)
            named = [r for r in state.records() if mac in r["match"]["macs"]]
            if named and max(named, key=lambda r: r["created"])["state"] in ("used", "closed"):
                cards[mac] = FORGOTTEN  # installed from here before: that no longer counts; an open one still decides
        else:
            cards[mac] = kind
        state.write_json("cards.json", cards)
    return f"card {mac}: {kind}"


def admin_cards(directory, now):
    """Every registered card with its class, and the cards of closed authorizations (installed by them)."""
    with State(directory) as state:
        cards = state.read_json("cards.json", {})
        closed = {mac: r["device"] for r in state.records() if r["state"] == "closed" for mac in r["match"]["macs"]}
    lines = [f"{mac}  {kind}" for mac, kind in sorted(cards.items())]
    lines += [f"{mac}  installed (authorization closed for {device})" for mac, device in sorted(closed.items()) if mac not in cards]
    return "\n".join(lines) or "no card"


def waiting_now(directory, now):
    with State(directory) as state:
        machines = state.read_json("waiting.json", {})
    return [entry for entry in machines.values() if now - parse(entry["last"]) <= WAITING_FOR]


def admin_waiting(directory, now):
    """The machines that asked for their approval in the last day: model, first and last time (no serial, no card)."""
    lines = [f"{entry['model']}  waiting since {entry['first']}, last asked {entry['last']}"
             for entry in sorted(waiting_now(directory, now), key=lambda e: e["first"])]
    return "\n".join(lines) or "no machine waits"


def admin_metrics(directory, now):
    """The waiting machines as node_exporter's textfile format: when each model last asked (seconds), one series per
    model; no serial, no card."""
    latest = {}
    for entry in waiting_now(directory, now):
        moment = int(parse(entry["last"]).timestamp())
        latest[entry["model"]] = max(latest.get(entry["model"], 0), moment)
    name = "provisioning_machine_waiting_last_seen_timestamp_seconds"
    return "\n".join([f"# HELP {name} When a machine in discovery of this model last asked for its approval.",
                      f"# TYPE {name} gauge", *[f'{name}{{model="{model}"}} {value}' for model, value in sorted(latest.items())]])


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 20

    def reply(self, code, kind, data):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        size = self.headers.get("Content-Length", "")
        return self.rfile.read(int(size)) if size.isascii() and size.isdigit() and 0 < int(size) <= LIMIT else None

    def do_GET(self):
        found = re.fullmatch(r"/authorized/([0-9a-f]{12})\.ipxe", self.path)
        if not found:
            return self.reply(404, "text/plain", b"not found\n")
        self.reply(200, "text/plain", menu(self.server.directory, found.group(1), utcnow()))

    def do_POST(self):
        notice, data = re.fullmatch(r"/installed/([0-9a-f]{32})", self.path), self.body()
        if self.path == "/answer":
            self.reply(*(answer(self.server.directory, data, utcnow()) if data else refuse(Refusal("no body of its size"))))
        elif self.path == "/waiting":
            self.reply(*(waiting(self.server.directory, data, utcnow()) if data else refuse(Refusal("no body of its size"))))
        elif self.path == "/clear":
            self.reply(*(clear(self.server.directory, data, utcnow()) if data else refuse(Refusal("no body of its size"))))
        elif notice:
            code, text = installed(self.server.directory, notice.group(1), data, utcnow()) if data else (403, REFUSED)
            self.reply(code, "text/plain", text)
        else:
            self.reply(404, "text/plain", b"not found\n")

    def log_message(self, *args):  # the journal gets the decisions above, never a request line
        pass


def admin(command, rest):
    if command == "open" and len(rest) == 1:
        try:
            bundle = json.loads(sys.stdin.read(LIMIT))
        except ValueError:
            raise SystemExit("not JSON") from None
        return admin_open(rest[0], bundle, utcnow())
    if command == "list" and len(rest) == 1:
        return admin_list(rest[0], utcnow())
    if command == "revoke" and len(rest) == 2:
        return admin_revoke(rest[0], rest[1], utcnow())
    if command == "notice" and len(rest) == 2:
        return admin_notice(rest[0], rest[1]).rstrip("\n")
    if command == "status" and len(rest) == 2:
        return admin_status(rest[0], rest[1], utcnow())
    if command == "card" and len(rest) == 3:
        return admin_card(rest[0], rest[1], rest[2])
    if command == "cards" and len(rest) == 1:
        return admin_cards(rest[0], utcnow())
    if command == "waiting" and len(rest) == 1:
        return admin_waiting(rest[0], utcnow())
    if command == "metrics" and len(rest) == 1:
        return admin_metrics(rest[0], utcnow())
    raise SystemExit("serve <port> <directory> | admin open|list|cards|waiting|metrics <directory> | admin revoke|notice|status <directory> <id>"
                     " | admin card <directory> <card> installed|hold|forget")


def main(argv):
    if argv[:1] == ["serve"] and len(argv) == 3:
        server = http.server.HTTPServer(("127.0.0.1", int(argv[1])), Handler)
        server.directory = argv[2]
        server.serve_forever()
    elif argv[:1] == ["admin"] and len(argv) >= 3:
        try:
            print(admin(argv[1], argv[2:]))
        except Refusal as refusal:
            raise SystemExit(refusal.reason) from None
    else:
        raise SystemExit("serve <port> <directory> | admin open|list|cards|waiting|metrics <directory> | admin revoke|notice|status <directory> <id>"
                     " | admin card <directory> <card> installed|hold|forget")


if __name__ == "__main__":
    main(sys.argv[1:])
