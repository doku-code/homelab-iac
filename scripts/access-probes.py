#!/usr/bin/env python3
"""Writes the access probes (TASK-104) into services/observability/infrastructure.alloy from the one declaration of
what a person or a machine meets at each name: the `access` fields of ansible/vars/dns.yml's answers.

  scripts/access-probes.py          rewrite the generated block of infrastructure.alloy
  scripts/access-probes.py --check  fail when the block differs from what this script writes (tests/access.py)

Per probed name, from the observability VM on the LAN, through the LAN's DNS and the name's front door, as a browser:
  check="http"  the name's URL with the module of its declaration (page, sign_in, refusal), the certificate verified;
                each declared machine path with the module machine (2xx, 401 or 403 from the application, no redirect)
  check="dns"   the LAN's shared DNS address asked for the name: one A answer, the declared one
Every target carries the labels host, access, door (edge, cluster or direct, from the declared answer), check,
path and, on a name that is a monitored host, monitored (its instance): one series per name, path and measure.
Retired and not-operational names are not probed. A parked name (its backend stopped on purpose, #1101) keeps its DNS
probe and gets no HTTP probe: its page and machine paths stay declared for when it is un-parked.
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DNS = ROOT / "ansible/vars/dns.yml"
ALLOY = ROOT / "services/observability/infrastructure.alloy"
BEGIN = "// BEGIN access probes: written by scripts/access-probes.py from ansible/vars/dns.yml (TASK-104); do not edit here.\n"
END = "// END access probes\n"


def edge_address():
    """The edge pair's shared address: the default of the edge root's service_address (its one definition; the
    inventory gets it from that root's output, ansible/vars/edge.yml names no address)."""
    text = (ROOT / "terraform/stacks/edge/variables.tf").read_text()
    block = re.search(r'variable "service_address" \{(.*?)\n\}', text, re.S).group(1)
    return re.search(r'default\s*=\s*"([0-9.]+)"', block).group(1)


# The LAN's shared DNS address (AdGuard Home), and the two front doors: the edge pair's shared address and k3s's
# ingress (kube-vip's address, the role default docs-maps reads too). Read from the repository, never repeated here.
LAN_DNS = f"{yaml.safe_load(DNS.read_text())['adguard_service_address']}:53"
DOORS = {edge_address(): "edge",
         yaml.safe_load((ROOT / "ansible/roles/k3s/defaults/main.yml").read_text())["k3s_vip"]: "cluster"}
PROBED = ("page", "sign-in", "refusal")
NOT_PROBED = ("retired", "not-operational")
# Routed, its backend stopped on purpose (services/parked-hosts.yaml): the DNS answer is checked, nothing that needs the
# backend is. Its path and machine paths keep what they will be probed with once it is un-parked.
PARKED = ("parked",)
FIELDS = {"domain", "answer", "access", "path", "scheme", "machine", "reason", "status", "monitored", "method"}
# What a refusal may be: the protocol's own refusal of an anonymous GET, or 204 where the application takes a GET
# without a body as an empty write (VictoriaMetrics' /api/v1/write, read live 2026-12-08). Never 404: the edge answers
# it for a route it does not have, so a lost route would pass; never 200 or a redirect, which a page or a sign-in gives.
REFUSALS = (204, 400, 401, 403, 405)
# The one exception to a GET (#319): a refusal declared `method: POST` with status 400 is asked with a POST without a
# body. Loki 3.6 answers a GET of its push path with the same 404 as the edge for a lost route, but refuses an empty
# POST with 400 (read live 2026-12-09, directly and through the edge; nothing is stored). Never with a body.
POST_REFUSALS = (400,)
# What tells Authentik's sign-in page from any other page: its flow interface (the element every flow page renders).
SIGN_IN_MARK = "ak-flow-executor"
MODULES = {
    # A page, after any redirect of the application itself; ending on the sign-in is not the page.
    "page": {"prober": "http", "timeout": "10s", "http": {
        "preferred_ip_protocol": "ip4", "follow_redirects": True, "fail_if_body_matches_regexp": [SIGN_IN_MARK]}},
    # Someone not signed in: the redirects end on Authentik's sign-in page (a loop or another page fails).
    "sign_in": {"prober": "http", "timeout": "15s", "http": {
        "preferred_ip_protocol": "ip4", "follow_redirects": True, "fail_if_body_not_matches_regexp": [SIGN_IN_MARK]}},
    # A path machines use: the application answers itself, never a redirect (to a sign-in or anywhere).
    "machine": {"prober": "http", "timeout": "10s", "http": {
        "preferred_ip_protocol": "ip4", "follow_redirects": False,
        "valid_status_codes": [200, 201, 202, 203, 204, 401, 403]}},
}


def method_of(entry):
    """GET, or POST where an entry declares it: only a refusal with a status of POST_REFUSALS."""
    method = entry.get("method", "GET")
    assert method == "GET" or (method == "POST" and entry.get("access") == "refusal" and entry.get("status") in POST_REFUSALS), \
        f"{entry['domain']}: method {method}: only GET, or POST for a refusal with status {POST_REFUSALS}"
    return method


def declarations():
    """The declared names, in the order of dns.yml: dicts with host, answer, access, door, url, path, machine, reason."""
    found = []
    for entry in yaml.safe_load(DNS.read_text())["adguard_rewrites"]:
        assert set(entry) <= FIELDS, f"{entry['domain']}: unknown fields {set(entry) - FIELDS}"
        access = entry.get("access")
        assert access in PROBED + PARKED + NOT_PROBED, f"{entry['domain']}: access is {access!r}, one of {PROBED + PARKED + NOT_PROBED}"
        scheme, path = entry.get("scheme", "https"), entry.get("path", "/")
        status = entry.get("status")
        assert (status is not None) == (access == "refusal"), f"{entry['domain']}: a refusal declares its status, nothing else does"
        assert status is None or status in REFUSALS, f"{entry['domain']}: status {status} is not a refusal ({REFUSALS})"
        method = method_of(entry)
        found.append({"host": entry["domain"], "answer": entry["answer"], "access": access,
                      "door": DOORS.get(entry["answer"], "direct"), "scheme": scheme, "path": path,
                      "url": f"{scheme}://{entry['domain']}{path}", "machine": list(entry.get("machine", [])),
                      "reason": entry.get("reason", ""), "status": status, "monitored": entry.get("monitored", ""),
                      "method": method})
    return found


def module_of(name):
    """The probe module of a name's own path: page, sign_in, refusal_<its status>, or refusal_post_<its status>."""
    if name["access"] != "refusal":
        return name["access"].replace("-", "_")
    return f"refusal_post_{name['status']}" if name["method"] == "POST" else f"refusal_{name['status']}"


def modules(names):
    """MODULES and one refusal module per declared method and status: that status only, no redirect followed. A GET,
    or a POST where declared; never a body."""
    found = dict(MODULES)
    for method, status in sorted({(n["method"], n["status"]) for n in names if n["access"] == "refusal"}):
        found[module_of({"access": "refusal", "method": method, "status": status})] = {"prober": "http", "timeout": "10s", "http": {
            "preferred_ip_protocol": "ip4", "method": method, "follow_redirects": False, "valid_status_codes": [status]}}
    return found


def slug(host, path=""):
    name = host.removesuffix(".doku-lab.net").replace(".", "-")
    tail = "-".join(part for part in path.replace(".", "-").split("/") if part)
    return f"{name}-{tail}" if tail else name


def flow(value):
    """YAML flow style on one line, without double quotes or backslashes (Alloy reads the config as a string)."""
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{key}: {flow(item)}" for key, item in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(flow(item) for item in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    assert "'" not in value and '"' not in value and "\\" not in value, value
    return value if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) else f"'{value}'"


def dns_module(name):
    exact = name["answer"].replace(".", "[.]")
    return {"prober": "dns", "timeout": "5s", "dns": {
        "query_name": name["host"], "query_type": "A", "preferred_ip_protocol": "ip4",
        "validate_answer_rrs": {"fail_if_none_matches_regexp": [f"IN[[:space:]]+A[[:space:]]+{exact}$"],
                                "fail_if_not_matches_regexp": [f"IN[[:space:]]+A[[:space:]]+{exact}$"]}}}


def target(name, address, module, labels):
    lines = ["\ttarget {", f'\t\tname    = "{name}"', f'\t\taddress = "{address}"', f'\t\tmodule  = "{module}"',
             "\t\tlabels  = {" + ", ".join(f'{key} = "{value}"' for key, value in labels.items()) + "}", "\t}"]
    return "\n".join(lines)


def http_targets(names):
    """(job name, url, module, labels) of every HTTP probe."""
    found = []
    for n in names:
        if n["access"] not in PROBED:
            continue
        base = {"host": n["host"], "door": n["door"], "check": "http", **({"monitored": n["monitored"]} if n["monitored"] else {})}
        found.append((f"access-{slug(n['host'])}", n["url"], module_of(n), {**base, "access": n["access"], "path": n["path"]}))
        for path in n["machine"]:
            found.append((f"access-{slug(n['host'], path)}", f"{n['scheme']}://{n['host']}{path}", "machine",
                          {**base, "access": "machine", "path": path}))
    return found


def dns_targets(names):
    return [(f"dns-{slug(n['host'])}", LAN_DNS, f"dns_{slug(n['host']).replace('-', '_')}",
             {"host": n["host"], "access": n["access"], "door": n["door"], "check": "dns", "path": ""}, dns_module(n))
            for n in names if n["access"] in PROBED + PARKED]


def block(names):
    http, dns = http_targets(names), dns_targets(names)
    out = [BEGIN.rstrip("\n"),
           "// Access probes (TASK-104): each name as a person or a machine meets it, through the LAN's DNS and the name's",
           "// front door, the certificate verified (no insecure_skip_verify). Modules: page (a page, never the sign-in),",
           "// sign_in (ends on Authentik's sign-in page), refusal_<status> (that refusal of a GET, no redirect), refusal_post_<status> (that",
           "// refusal of a POST without a body, where declared), machine (the application answers, no redirect). The DNS",
           "// probes ask the LAN's shared address for each name and want exactly the declared answer.",
           'prometheus.exporter.blackbox "access" {',
           f'\tconfig = "{flow({"modules": modules(names)})}"', ""]
    out += [target(*t) + "\n" for t in http]
    out[-1] = out[-1].rstrip("\n")
    out += ["}", "", 'prometheus.exporter.blackbox "access_dns" {',
            f'\tconfig = "{flow({"modules": {module: config for _, _, module, _, config in dns}})}"', ""]
    out += [target(name, address, module, labels) + "\n" for name, address, module, labels, _ in dns]
    out[-1] = out[-1].rstrip("\n")
    out += ["}", "",
            'prometheus.scrape "probe_access" {', "\ttargets         = prometheus.exporter.blackbox.access.targets",
            '\tjob_name        = "probe"', '\tscrape_interval = "60s"', '\tscrape_timeout  = "20s"',
            "\tforward_to      = [prometheus.relabel.probes.receiver]", "}", "",
            # One lookup per name a minute on the LAN's resolver: negligible, and the same interval as the web probes.
            'prometheus.scrape "probe_access_dns" {', "\ttargets         = prometheus.exporter.blackbox.access_dns.targets",
            '\tjob_name        = "probe"', '\tscrape_interval = "60s"', '\tscrape_timeout  = "10s"',
            "\tforward_to      = [prometheus.relabel.probes.receiver]", "}", END.rstrip("\n")]
    return "\n".join(out) + "\n"


def render(text, names):
    """infrastructure.alloy with the generated block replaced (or appended once, the first time)."""
    if BEGIN in text:
        head, rest = text.split(BEGIN, 1)
        _, tail = rest.split(END, 1)
        return head + block(names) + tail
    return text.rstrip("\n") + "\n\n" + block(names)


def main():
    names = declarations()
    text = ALLOY.read_text()
    wanted = render(text, names)
    if "--check" in sys.argv:
        if wanted != text:
            sys.exit("stale access probes in services/observability/infrastructure.alloy: run scripts/access-probes.py")
        return
    ALLOY.write_text(wanted)
    print(f"written: {ALLOY.relative_to(ROOT)} ({len(http_targets(names))} HTTP and {len(dns_targets(names))} DNS probes)")


if __name__ == "__main__":
    main()
