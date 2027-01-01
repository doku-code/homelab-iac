"""The provisioning terminal interface's drawing: a Session and a View in, the terminal's lines out (#1235).

render() is pure: no terminal, no curses, exactly `rows` lines of at most `cols` characters, so every screen can be
captured and tested as text. Keyboard only and no colour: state is written in words and markers (`>` the cursor,
`!` a finding, ERASE, KEEP, THIS STICK, [controller]), so a remote KVM or a serial console loses nothing. Below 80x24 it
says so and draws nothing else.

Every value that came from the machine passes through observation.printable before it is formatted, and every line
drawn keeps printable ASCII only (anything else is '?', #1235 review 1, finding 10): one character is one column, so a
wide character can never push a marker off its line. The machine's own
serials and hardware addresses may be shown (it is its own console); no secret value is, nor its length or a prefix.
"""
import dataclasses
import textwrap

from .. import deployment_input, observation, plan as plan_module
from .. import identity as machine
from . import model

MIN_ROWS, MIN_COLS = 24, 80
TITLES = ("Hardware", "Identity", "Network", "Storage", "Credentials", "Plan", "Approve")
FOOTERS = {
    1: "1-7 screen  Up/Down move  Enter details  r re-read hardware  q quit",
    2: "1-7 screen  PgUp/PgDn scroll  c request a change for the controller  q quit",
    3: "1-7 screen  Up/Down move  Space management card  c request a change  q quit",
    4: "1-7 screen  Up/Down  Space target  k keep out  u undo  Enter details  c request",
    5: "1-7 screen  q quit",
    6: "1-7 screen  PgUp/PgDn scroll  w write the session report  q quit",
    7: "type the host name (every key types)  Enter confirm  Esc back  h hand off",
}
# On site the storage screen has one key more (#1236 comment 5546): a acknowledges the target's next signature.
ONSITE_STORAGE = "1-7  Up/Down  Space target  a acknowledge erase  k keep out  u undo  Enter more"


def footer(session, screen):
    return ONSITE_STORAGE if screen == 4 and model.onsite(session.context) else FOOTERS[screen]
P = observation.printable


def carrier(link):
    """A card's link as the screens say it: "not read" when it could not be (the card down, #1236 comment 5510)."""
    value = (link or {}).get("carrier")
    return "link up" if value is True else "no carrier" if value is False else "not read"


@dataclasses.dataclass(frozen=True)
class View:
    screen: int = 1
    cursor: int = 0
    scroll: int = 0
    follow: bool = True       # the body keeps the cursor's line in view; PgUp/PgDn scroll freely (review 5565, M5)
    details: bool = False
    typing: str = ""          # the host name being typed on screen 7
    prompt: str = ""          # a request being typed ("field value"), when not empty
    prompting: bool = False


def gib(size):
    return f"{size / 2 ** 30:.0f} GiB" if size >= 2 ** 30 else f"{size / 2 ** 20:.0f} MiB"


def short(digest):
    return f"{digest[:4]}...{digest[-2:]}" if digest else "-"


def state(session):
    if session.confirmed and model.permitted(session)[0]:
        return "CONFIRMED"
    ok, _ = model.permitted(session, confirmation=False)
    return "NOT CONFIRMED" if ok else "NOT PERMITTED"


def observed_name(session, document_disk):
    """The kernel name of the observed disk an input disk is (by its identity), or '?'."""
    values = set(document_disk["udev"].values())
    found = [d for d in session.seen["storage"] if values & model.udev_values(d)]
    return P(found[0]["name_kernel"]) if len(found) == 1 else "?"


def is_stick(session, disk):
    """The observed stick, as the rules recognise it (#1235 review 2, N3): an input disk through the model's function, an
    observed disk by being the observed stick itself."""
    if "role" in disk:
        return model.is_stick(session.context, session.seen, disk)
    return disk is model.stick_disk(session.context, session.seen)


def tri(value, yes="yes", no="no"):
    return {True: yes, False: no, None: "unknown"}[value]


# ── Screen bodies ─────────────────────────────────────────────────────────────────────────────────────────────────


def hardware(session, view):
    seen = session.seen
    system, bios = seen["identity"]["system"], seen["identity"]["bios"]
    boot, cpu, memory, mgmt = seen["boot"], seen["cpu"], seen["memory"], seen["management"]
    tpm = boot.get("tpm") or {}
    lines = [f" System     {P(system['manufacturer'] or '?')} {P(system['product'] or '?')}"
             + (f" (family {P(system['family'])})" if system.get("family") else ""),
             f"            serial {P(system['serial'] or 'not read')}, UUID {P(system['uuid'] or 'not read')}",
             f" Firmware   {P(bios['vendor'] or '?')} {P(bios['version'] or '?')} ({P(bios['date'] or '?')})   "
             f"{P(boot['mode']).upper()}   Secure Boot {P(boot['secure_boot'])}   "
             + (f"TPM {P(tpm.get('version'))}" if tpm.get("present") else f"TPM {tri(tpm.get('present'), 'yes', 'none')}"),
             f" Processor  {P(cpu['model'] or '?')}, {cpu['sockets']} socket(s), {cpu['cores']} cores, "
             f"{cpu['threads']} threads, VT {tri(cpu['virtualization'], 'on', 'off')}",
             f" Memory     {gib(memory['total_bytes'])} in {len(memory['modules'])} module(s)"]
    for m in memory["modules"]:
        lines.append(f"            {P(m['locator'])}: {gib(m['size_bytes'])} {P(m['type'] or '?')} "
                     f"{m['speed_mts'] or '?'} MT/s {P(m['manufacturer'] or '')} {P(m['part_number'] or '')}".rstrip())
    lines.append(f" Management Intel ME {tri(mgmt['mei'], 'seen', 'not seen')}, IPMI "
                 f"{tri(mgmt['ipmi'], 'seen', 'not seen')}, AMT state not observed")
    for index, c in enumerate(seen["network"]):
        link = c["link"] or {}
        lines.append((" Network    " if index == 0 else "            ")
                     + f"{P(c['name_kernel']):<9}{(str(link.get('speed_mbps')) + ' Mb/s') if link.get('speed_mbps') else '':<10}"
                     f"{carrier(link):<11}{P(c['mac_permanent'] or c['mac_current'] or '?')}"
                     + ("  wireless" if c["wireless"] else ""))
    disks = seen["storage"]
    for index, d in enumerate(disks):
        mark = ">" if view.cursor == index else " "
        signed = "not read" if d["signatures"] is None else (f"{len(d['signatures'])} signed" if d["signatures"] else "empty")
        lines.append((" Storage   " if index == 0 else "           ") + mark
                     + f"{P(d['name_kernel']):<9}{P(d['kind']).upper():<6}{gib(d['size_bytes']):>9}  "
                       f"{P(d['model'] or '?')[:16]:<16} {signed:<9}" + (" THIS STICK" if is_stick(session, d) else ""))
    if view.details and disks:
        d = disks[min(view.cursor, len(disks) - 1)]
        lines += disk_details(d)
    findings = [f for f in session.findings if not f.text.startswith(("no authorization", "hardware:"))] \
        if session.derived is None else model.hardware_findings(session.context, seen)
    for index, f in enumerate(findings):
        lines.append((" Findings   " if index == 0 else "            ") + f"! {f.text}")
    return lines


def disk_details(d):
    lines = [f"   details of {P(d['name_kernel'])}: {d['size_bytes']} bytes, removable {tri(d['removable'])}, "
             f"rotational {tri(d['rotational'])}"]
    lines += [f"     {P(k)}={P(v)}" for k, v in sorted(d["udev"].items())]
    if d["signatures"] is None:
        lines.append("     signatures: NOT READ (contents unknown)")
    for s in d["signatures"] or []:
        lines.append(f"     existing: {P(s['kind'])} on {P(s['device'])} ({P(s['fingerprint'][:16])}...)")
    if d.get("link"):
        lines.append(f"     link x{d['link'].get('width_neg')} of x{d['link'].get('width_cap')}")
    return lines


def identity(session, view):
    document, context = session.derived, session.context
    if document is None:
        return [" Inventory       none at hand: review only, nothing is planned", "",
                " Without a deployment input no installation is permitted."]
    t = document["target"]
    agrees = model.identity_agrees(session.seen, t["identity"])  # compared here, never read from a finding's text
    matched = (machine.describe(t["identity"]) + " read on this machine "
               "(on-site selection: the plan binds them)") if model.onsite(context) else \
        ", identified by " + machine.describe(t["identity"]) + (" (exact)" if agrees else ": DOES NOT MATCH this machine")
    lines = [f" Inventory       {'on-site selection' if model.onsite(context) else 'deployment input'} for "
             f"{t['name']} ({context.mode.lower()})",
             f" NetBox device   {document['source']['netbox']['device_id']}" + (", " if model.onsite(context) else "")
             + matched,
             f" Asset tag       {t['asset_tag']}",
             f" Hostname        {document['host']['hostname']:<42}[controller]",
             f" Domain          {document['host']['domain']:<42}[controller]",
             f" Deployment      {document['profile']:<42}[controller]",
             f" Membership      {('standalone' if t['intended_cluster'] is None else 'member of ' + t['intended_cluster']):<42}[controller]",
             f" Lifecycle       {t['lifecycle']}, {t['kind']}"
             + (f", replaces {t['previous']['name']}" if t["previous"] else ""),
             f" Authorization   {authorization_name(context) + ', decision ' + context.envelope['decision']['reference'] if context.envelope else 'none'}",
             f"                 {session.envelope_line}",
             "",
             " [controller] fields change the approved intent: a change is recorded as a",
             " request for the controller and is not applied here."]
    lines += [f" requested: {r.field} -> {r.value}" for r in session.requests]
    return lines


def authorization_name(context):
    return "on-site authorization" if model.onsite(context) else "envelope"


def network(session, view):
    document, envelope_doc = session.derived, session.context.envelope
    if model.onsite(session.context):  # any wired card with its permanent MAC and a link may be chosen
        allowed = {c["mac_permanent"] for c in session.seen["network"] if not c["wireless"] and c["mac_permanent"]
                   and (c["link"] or {}).get("carrier") is True}
    else:
        allowed = set(envelope_doc["management_macs"]) if envelope_doc else set()
    management = {c["mac"] for c in (document or {}).get("network", {}).get("interfaces", []) if c["management"]}
    lines = ["   Card      Link        MAC                 Use"]
    for index, c in enumerate(session.seen["network"]):
        mac, link = c["mac_permanent"], c["link"] or {}
        use = ("management" if mac in management else "allowed" if mac in allowed else "-") if mac else "no permanent MAC"
        lines.append((" >" if view.cursor == index else "  ")
                     + f" {P(c['name_kernel']):<9} {carrier(link):<11} "
                       f"{P(mac or c['mac_current'] or '?'):<19} {use}" + ("  wireless" if c["wireless"] else ""))
    if document:
        net, host = document["network"], document["host"]
        lines += ["", f" Address   {net['address']:<40}[controller]", f" Gateway   {net['gateway']:<40}[controller]",
                  f" DNS       {net['dns']:<40}[controller]",
                  f" Name      {host['hostname'] + '.' + host['domain']:<40}[controller]",
                  " IPAM      conflicts not checked offline" if session.context.mode == model.OFFLINE else
                  " IPAM      checked by the controller",
                  "", " The management card is a local choice among the cards "
                  + ("with a link:" if model.onsite(session.context) else "the envelope allows:"),
                  " NetBox records which card holds the address, so the installation result",
                  " carries it and the reconciliation shows it as a line to review."]
    return lines


def storage(session, view):
    document, context = session.derived, session.context
    if document is None:
        return [" No deployment input: the disks are on screen 1."]
    profile = context.settings["deployment_profiles"][document["profile"]]
    on_site = model.onsite(context)
    lines = [f" Profile {document['profile']}: {profile['disks']} disk, {profile['filesystem']}, at least "
             f"{gib(profile['min_size_bytes'])}", " (the profile lists no alternative layout)", "",
             "   Disk      Size     Model              Signatures  Use        " + ("Choice" if on_site else "Envelope")]
    for index, d in enumerate(document["disks"]):
        if on_site:  # the stick, a removable or a USB disk is never offered (#1236 comment 5546)
            shared = sum(1 for o in document["disks"] if deployment_input.pin(d)[1] in o["udev"].values()) > 1
            choice = "never" if is_stick(session, d) or d["removable"] is not False or d["kind"] == "usb" or shared \
                else "may"
        else:
            choice = "candidate" if context.envelope and model.envelope.candidate_of(context.envelope, d) else "-"
        use = "THIS STICK" if is_stick(session, d) else ("ERASE" if d["role"] == "target" else "KEEP")
        kinds = ",".join(sorted({s["kind"] for s in d["signatures"]}))
        lines.append((" > " if view.cursor == index else "   ")
                     + f"{observed_name(session, d):<9} {gib(d['size_bytes']):>8} {d['model'][:18]:<18} "
                       f"{(kinds or 'none')[:11]:<11} {use:<10} {choice}")
        if on_site:  # the serial tells identical models apart
            name, value = deployment_input.pin(d)
            serial = d["udev"].get("ID_SERIAL_SHORT") or value
            acknowledged = (f", {len(d['approved_for_destruction'])} of {len(d['signatures'])} acknowledged"
                            if d["role"] == "target" and d["signatures"] else "")
            lines.append(f"             serial {P(serial)[:40]}  {d['kind']}{acknowledged}")
    if view.details and document["disks"]:
        d = document["disks"][min(view.cursor, len(document["disks"]) - 1)]
        name, value = deployment_input.pin(d)
        lines += [f"   stable id {name}={value}, {d['size_bytes']} bytes"]
        lines += [f"   existing: {s['kind']} ({s['fingerprint'][:16]}...), "
                  f"{'approved for destruction' if s['fingerprint'] in d['approved_for_destruction'] else 'kept'}"
                  for s in d["signatures"]]
    return lines


def credentials(session, view):
    document = session.derived
    if document is None:
        return [" No deployment input: no credential is referenced."]
    _, line = model.credentials_ready(session.context, document)
    ref = document["secrets"]["root_password"]
    lines = [f" {line}", f"   reference {ref['store']} {ref['path']} {ref['key']}",
             f" SSH public keys: {len(document['ssh_public_keys'])} (no private key on the media)"]
    lines += [f"   {plan_module.key_line(k)}" for k in document["ssh_public_keys"]]
    lines += ["", " Secret values are never shown here: not the value, its length or any part."]
    return lines


def plan_screen(session, view):
    document, made = session.derived, session.plan
    if document is None or made is None:
        return [" No plan: " + ("; ".join(model.blocking(session)[:4]) or "nothing to plan")]
    profile = session.context.settings["deployment_profiles"][document["profile"]]
    t, net, host = document["target"], document["network"], document["host"]
    lines = [f" Machine    {t['name']}, {model.bound_words(made['bound']['system_identity'])} bound, NetBox device "
             f"{made['bound']['netbox_device_id']}",
             f" Install    Proxmox VE {document['os']['release']}, profile {document['profile']}, "
             f"{profile['cluster']}, {profile['reboot_mode']} at end"]
    for d in document["disks"]:
        kind = "ERASE   " if d["role"] == "target" else ("EXCLUDED" if is_stick(session, d) else "KEEP    ")
        note = "this stick" if is_stick(session, d) else (f"{len(d['signatures'])} signature(s)"
                                                           + (": untouched" if d["role"] != "target" else ""))
        lines.append(f" {kind}   {observed_name(session, d):<8} {gib(d['size_bytes']):>8} {d['model'][:18]}  ({note})")
    (card,) = [c["mac"] for c in net["interfaces"] if c["management"]]
    lines += [f" Network    {card}  {net['address']}  gw {net['gateway']}  dns {net['dns']}",
              f" Name       {host['hostname']}.{host['domain']}",
              f" Access     root password from the secret store (reference only), {len(document['ssh_public_keys'])} SSH key(s)",
              f" Plan       {made['digest']}", f"            valid until {made['valid_until']}"]
    warnings = [f.text for f in session.findings if f.level == model.WARNING]
    lines += [f" Warnings   ! {w}" for w in warnings] or [" Warnings   none"]
    blocks = model.blocking(session)
    lines += [f" Blocking   ! {b}" for b in blocks] or [" Blocking   none"]
    return lines


def approve(session, view):
    document, made = session.derived, session.plan
    if document is None or made is None:
        return [" Nothing to approve: " + ("; ".join(model.blocking(session)[:3]) or "no plan")]
    targets = [d for d in document["disks"] if d["role"] == "target"]
    lines = []
    for d in targets:  # every signature kind in full, and what an installation's means (review 5559, finding 2)
        name, value = deployment_input.pin(d)
        lines.append(f" THIS ERASES:  {observed_name(session, d)}  {gib(d['size_bytes'])}  {d['model']}")
        lines.append(f"               (stable id {name}={value})")
        kinds = sorted({s["kind"] for s in d["signatures"]})
        held = textwrap.wrap(", ".join(P(k) for k in kinds), 60) or ["no signature"]
        lines += [f"               {'holds: ' if i == 0 else '       '}{part}" for i, part in enumerate(held)]
        if model.installation_kinds(d):
            lines.append(f"  ! THIS DISK HOLDS AN EXISTING INSTALLATION ({', '.join(model.installation_kinds(d))})")
    system = session.seen["identity"]["system"]
    bound = made["bound"]["system_identity"]
    lines += [f" Machine       serial {P(system['serial'] or 'not read')}, UUID {P(system['uuid'] or 'not read')}"
              if machine.form(bound) == "system" else
              f" Machine       identified by {machine.describe(bound)}: {P(machine.shown(bound, machine.end))}",
              f" It confirms this machine, the disk above and plan {short(made['digest'])} only; any later",
              " change voids it, and all is read and checked again before the handoff."]
    ok, reasons = model.permitted(session, confirmation=False)
    found = session.context.envelope
    if found:
        lines += [f" {'On site' if model.onsite(session.context) else 'Envelope'}   decision "
                  f"{found['decision']['reference']}",
                  f"            made {found['created']}, expires {found['expires']}",
                  f"            this clock {session.clock} (offline: only as good as it)"]
    if session.confirmed and ok:  # the model never keeps one while something blocks; the drawing checks again
        lines += ["", " CONFIRMED. h hands off to the installation."]
    elif ok:
        wanted = model.confirmation_text(session)
        prompt = (f" Type the host name, a space and the disk's short identity {P(wanted.split(' ', 1)[1])}, Esc back:"
                  if " " in wanted else " Type the host name to confirm, Esc to go back:")
        lines += ["            inside the authorized envelope: permitted after confirmation", prompt,
                  f"   > {view.typing}_"]
    else:
        lines += ["", " INSTALLATION NOT PERMITTED:"]
        lines += [f"   ! {r}" for r in reasons]
    return lines


BODIES = {1: hardware, 2: identity, 3: network, 4: storage, 5: credentials, 6: plan_screen, 7: approve}


def tabs(screen, cols):
    parts = [(f"[{i} {name}]" if i == screen else f" {i} {name} ") for i, name in enumerate(TITLES, 1)]
    text = "".join(parts)
    if len(text) > cols:
        parts = [(f"[{i}]" if i == screen else f" {i} ") for i in range(1, len(TITLES) + 1)]
        text = "".join(parts) + f"  {TITLES[screen - 1]}"
    return text


def fit(line, cols):
    """The line in exactly `cols` columns: printable ASCII only, one column each (anything else is '?')."""
    return "".join(c if " " <= c <= "~" else "?" for c in line[:cols]).ljust(cols)


def wrapped(lines, cols):
    """Lines longer than the terminal, wrapped with a hanging indent (never cut: a reason is read whole)."""
    out = []
    for line in lines:
        if len(line) <= cols:
            out.append(line)
            continue
        indent = min(len(line) - len(line.lstrip()) + 2, cols // 2)
        out += textwrap.wrap(line, cols, subsequent_indent=" " * indent, break_on_hyphens=False) or [""]
    return out


def body_lines(session, view, cols=MIN_COLS):
    return wrapped(BODIES[view.screen](session, view), cols)


def layout(session, view, rows, cols):
    """(body, height, top): the body's lines, how many fit, and the first one shown. Following the cursor, its line
    and the one after it (a disk's serial) stay in view (review 5559); after PgUp/PgDn, the scroll alone decides, so
    the whole body, the details below the disks included, can be reached (review 5565, M5)."""
    banner = 1 if session.handed_banner else 0
    height = rows - 9 - banner
    body = body_lines(session, view, cols)
    room = height - 1 if len(body) > height else height  # a body that scrolls: its last shown line is the note
    top = max(0, min(view.scroll, len(body) - room))  # so the body's last line can be reached (review 5565, M5)
    marked = [i for i, line in enumerate(body) if line.startswith(" > ")]
    if view.follow and marked and len(body) > height:
        top = max(0, min(top, marked[0]))
        top = max(top, marked[0] + 2 - room)
    return body, height, top


def render(session, view, rows, cols):
    """The terminal's lines: exactly `rows` of exactly `cols` characters (padded)."""
    if rows < MIN_ROWS or cols < MIN_COLS:
        message = f"terminal too small (needs {MIN_COLS}x{MIN_ROWS})"
        if not (session.confirmed and session.handed_banner):
            return [fit(message, cols)] + [" " * cols for _ in range(rows - 1)]
        message += (f": the handoff is in force; q restarts into the installation only at {MIN_COLS}x{MIN_ROWS} or "
                    "larger; x cancels the handoff")  # #1236 review 3, finding 7: what q and x do here
        lines = textwrap.wrap(message, cols)[:rows] if cols > 0 else []
        return [fit(line, cols) for line in lines] + [" " * cols for _ in range(rows - len(lines))]
    document = session.derived
    name = document["target"]["name"] if document else "no input"
    title = f"=== {view.screen} {TITLES[view.screen - 1]} "
    header = (f" doku-proxmox-bootstrap   {name}   {session.context.mode}   plan "
              f"{short(session.plan['digest']) if session.plan else '-'}   {state(session)}")
    banner = [f" {session.handed_banner}"] if session.handed_banner else []  # #1236 review 2, finding 4
    body, height, top = layout(session, view, rows, cols)
    shown = body[top:top + height]
    if len(body) > height:
        shown = body[top:top + height - 1]
        shown.append(f" ({top + 1}-{top + len(shown)} of {len(body)} lines: PgUp/PgDn)")
    shown += [""] * (height - len(shown))
    if view.prompting:
        message = f" request for the controller (field value): {view.prompt}_"
    else:
        message = f" {session.message}" if session.message else ""
    message = (wrapped([message], cols) + ["", ""])[:2]
    if len(wrapped([message[0] + " " + message[1]], cols)) > 2 or len(wrapped([" " + session.message], cols)) > 2:
        message[1] = message[1][:cols - 4].rstrip() + " ..."
    lines = [title + "=" * (cols - len(title)), header, "-" * cols, tabs(view.screen, cols), "-" * cols, *banner, *shown,
             "-" * cols, *message, f" {footer(session, view.screen)}"]
    return [fit(line, cols) for line in lines]
