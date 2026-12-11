#!/usr/bin/env python3
"""Redaction of the log streams before Loki (TASK-103).

services/observability/redaction.alloy holds the one `loki.process "redact"` component that every pipeline writes
through. This test reads its stages back from that file (so the model below cannot drift from what Alloy runs),
checks that each expression is RE2 (what Alloy compiles: no lookaround, no back-reference) with one capture group,
applies them in order to synthetic sample lines of every stream Loki receives or will receive (k3s pods with the
Traefik access log, Argo CD, Plane, Vaultwarden; the journals of the VMs, the edge pair's access log, Authentik and
its outpost through Docker's journald driver), and asserts that no secret survives and that the diagnostics
(host, path, method, status, router, client, user name, error text) do.

It also checks the wiring: the cluster's collector carries a verbatim copy of the component, the agent template
includes the file, and in both nothing but "redact" forwards to loki.write.

Model of Alloy's stages (loki.process, as in Promtail): stage.drop drops a line its expression matches anywhere;
stage.replace finds every match and replaces the text of each capture group with `replace` (a Go template; ours
are plain strings). Python's `re` and Go's RE2 agree on the constructs allowed here (both leftmost-first).
Offline: no network, no alloy binary; the agent template is rendered with the repository's own ansible-playbook
when .venv exists, otherwise that part is skipped and says so.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "services/observability"
REDACTION = OBS / "redaction.alloy"
ROLE = ROOT / "ansible/roles/alloy_agent"


def alloy_string(literal):
    """Decode an Alloy double-quoted string; only the escapes this file uses are accepted."""
    out, i = [], 0
    while i < len(literal):
        char = literal[i]
        if char == "\\":
            following = literal[i + 1]
            assert following in '\\"', f"unexpected escape \\{following} in {literal!r}"
            out.append(following)
            i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


STRING = r'"((?:[^"\\]|\\.)*)"'


def stages(text):
    found = []
    for kind, body in re.findall(r"\n\tstage\.(\w+) \{\n(.*?)\n\t\}", text, re.S):
        fields = {name: alloy_string(value) for name, value in re.findall(rf"\t\t(\w+)\s*=\s*{STRING}", body)}
        found.append((kind, fields))
    return found


RE2_SPACE = "\t\n\f\r "  # RE2's \s: no \v (Python's \s has it, and Unicode spaces without re.ASCII)


def re2_model(expression):
    r"""The expression as Python must read it to behave as RE2 does on our constructs (review item 9b):
    - \s is [\t\n\f\r ] in RE2: translated here, inside and outside a character class (Python adds \v);
    - \b, \d and \w are ASCII in RE2: the expression is compiled with re.ASCII;
    - (?i) folds case with Unicode simple folding in RE2 (s also matches U+017F, k U+212A); with re.ASCII Python
      folds ASCII only, so Alloy masks at least what the model masks: the model errs towards a leak, never towards
      a false pass of a diagnostic sample. Nothing else of the two engines' differences is used (no lookaround,
      no back-reference, no possessive or atomic group: check_re2); leftmost-first alternation in both.
    Nothing in the gate's environment compiles RE2 (no Go toolchain, no alloy binary, no re2 module), so the
    expressions' first real compilation is `alloy fmt` and one evaluation on the first host (the guide's checklist)."""
    out, i, in_class = [], 0, False
    while i < len(expression):
        char = expression[i]
        if char == "\\":
            pair = expression[i:i + 2]
            if pair == "\\s":
                out.append(RE2_SPACE.replace("\t", "\\t").replace("\n", "\\n").replace("\f", "\\f").replace("\r", "\\r") if in_class
                           else "[\\t\\n\\f\\r ]")
            else:
                assert pair not in ("\\S", "\\W", "\\w", "\\D", "\\p", "\\P"), f"{pair}: add it to re2_model before using it"
                out.append(pair)
            i += 2
            continue
        if char == "[" and not in_class:
            in_class = True
            out.append(char)
            if expression[i + 1:i + 2] == "^":
                out.append("^")
                i += 1
            if expression[i + 1:i + 2] == "]":  # a literal ] first in a class
                out.append("]")
                i += 1
        elif char == "]" and in_class:
            in_class = False
            out.append(char)
        else:
            out.append(char)
        i += 1
    return "".join(out)


def check_re2(expression):
    for construct in ("(?=", "(?!", "(?<=", "(?<!", "(?>", "(?P=", "*+", "++", "?+"):
        assert construct not in expression, f"not RE2 ({construct}): {expression}"
    assert not re.search(r"(?<!\\)\\[1-9]", expression), f"back-reference: {expression}"
    assert not re.search(r"\(\?(?!:|i\))", expression), f"unknown group syntax: {expression}"
    return re.compile(re2_model(expression), re.ASCII)


def check_re2_assumptions():
    """One sample per documented difference between Python's re and RE2 (re2_model)."""
    space = check_re2(r"a\sb")
    assert space.search("a b") and space.search("a\tb") and not space.search("a\vb"), "RE2's \\s has no \\v"
    assert check_re2(r"x[^\s]y").search("x\vy") and not check_re2(r"x[^\s]y").search("x y"), "also inside a class"
    assert not check_re2(r"a\sb").search("a\u00a0b"), "no Unicode space"
    assert not check_re2(r"\d").search("\u0663") and check_re2(r"\d").search("3"), "ASCII digits only"
    assert check_re2(r"\bx").search("\u00e9x"), "ASCII word boundary: an accented letter is not a word character"
    assert not check_re2(r"(?i)password").search("pa\u017fsword"), "ASCII folding in the model; RE2 matches here (masks more)"
    assert check_re2(r"[]a]").search("]") and check_re2(r"[^]a]").search("b"), "a ] first in a class is literal"


def fingerprint(text):
    """The value of the redaction label: a hash of every stage's kind, expression and replacement or drop reason, in
    order (the generator of redaction.alloy computes the same). Review item 3: a line carrying another value, or none,
    went through another redaction or none; alert RedactionOutdated in log-alerts.yml compares with this value."""
    rows = ["\t".join((kind, fields["expression"], fields.get("replace", fields.get("drop_counter_reason", ""))))
            for kind, fields in stages(text) if kind in ("drop", "replace")]
    return "r-" + hashlib.sha256("\n".join(rows).encode()).hexdigest()[:12]


def check_fingerprint():
    text = REDACTION.read_text()
    labels = re.findall(r'\n\tstage\.static_labels \{\n\t\tvalues = \{ redaction = "(r-[0-9a-f]{12})" \}\n\t\}\n\}\n$', text)
    assert labels == [fingerprint(text)], f"the last stage labels each line redaction=\"{fingerprint(text)}\" (regenerate redaction.alloy)"
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "log-alerts.yml").read_text())["groups"] for r in g["rules"]}
    expr = rules["RedactionOutdated"]["expr"]
    assert f'redaction!="{fingerprint(text)}"' in expr and 'job=~"journal|pods"' in expr, "the alert compares with the current fingerprint"
    assert rules["RedactionOutdated"]["labels"]["severity"] == "critical"


def load():
    text = REDACTION.read_text()
    assert text.count('loki.process "redact" {') == 1 and text.count("forward_to = [loki.write.default.receiver]") == 1
    compiled = []
    for kind, fields in stages(text):
        if kind == "static_labels":
            continue  # the fingerprint label, last: check_fingerprint
        assert kind in ("drop", "replace"), kind
        pattern = check_re2(fields["expression"])
        if kind == "replace":
            assert set(fields) == {"expression", "replace"}, fields
            assert pattern.groups == 1, f"one capture group: {fields['expression']}"
            assert "{{" not in fields["replace"], "the replacement is a plain string"
        else:
            assert set(fields) == {"expression", "drop_counter_reason"}, fields
        compiled.append((kind, pattern, fields.get("replace")))
    assert len(compiled) + text.count("stage.static_labels") == text.count("stage.") >= 15, "every stage is read by the model"
    drops = [i for i, (kind, _, _) in enumerate(compiled) if kind == "drop"]
    assert drops == list(range(len(drops))), "drop stages come first"
    return compiled


def apply(compiled, line):
    for kind, pattern, replacement in compiled:
        if kind == "drop":
            if pattern.search(line):
                return None
            continue

        def substitute(match):
            start, end = match.span(1)
            if start < 0:
                return match.group(0)
            offset = match.start(0)
            whole = match.group(0)
            return whole[:start - offset] + replacement + whole[end - offset:]

        line = pattern.sub(substitute, line)
    return line


# Synthetic values only (shapes from the triage of 2026-12-05, no real value). Every one must disappear.


def synthetic_jwt(claims):
    """A token of the right shape, built here so no token-shaped literal sits in the repository."""
    part = lambda value: base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part(claims)}.{part('synthetic-signature')}"


JWT = synthetic_jwt({"email": "synthetic@example.org", "timestamp": 1})  # Plane's invitation token
STATE_JWT = synthetic_jwt({"iss": "synthetic", "redirect": "/", "sid": "x", "state": "y"})  # the outpost's state
SECRETS = {
    "code": "SYNCODEa1b2c3d4e5f6", "state": "SYNSTATEz9y8x7w6v5u4", "bearer": "SYNBEARERtok3n0001", "basic": "c3luOnN5bnBhc3M=",
    "cookie_session": "SYNSESSIONc00k1e", "cookie_proxy": "SYNPROXYc00k1e", "pve": "PVE:root@pam:SYNPVETICKET", "set_cookie": "SYNSETCOOKIE77",
    "client_secret": "SYNCLIENTSECRET42", "password": "SYNPASSWORDx1", "url_password": "SYNURLPW99", "amz_sig": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
    "amz_cred": "GK0123456789abcdef01234567", "amz_token": "SYNSECTOKEN555", "access_token": "SYNACCESStok", "refresh": "SYNREFRESHtok",
    "id_token": "SYNIDtoken", "jwt": JWT, "state_jwt": STATE_JWT, "phase": "pss_service:v2:aaaa:bbbb:cccc:dddd", "api_key": "plane_api_SYNKEY",
    "enc_code": "SYNENCcode", "enc_state": "SYNENCstate", "sig": "SYNSIGv4lue", "x_authentik_jwt": "SYNXAKJWT", "token": "SYNTOKENq1",
    "pw_escaped": "SYNESCPW1", "dict_secret": "SYNDICTSECRET", "args_code": "SYNARGSCODE0123456789", "args_state": "SYNARGSSTATE0123456789",
    "vault_truncated": "eyJ0eXAiOiJKV1QiLCJhbGci", "sigv4_header": "f0e1d2c3b4a5968778695a4b3c2d1e0f",
}
S = SECRETS
AMP = "\\u0026"  # Traefik's JSON writes & in RequestPath as &

SAMPLES = [
    # (stream, line, what must survive; "dropped" or "unchanged" instead)
    ("k3s Traefik access log (pod kube-system/traefik), every header field present",
     json.dumps({"ClientHost": "192.168.0.39", "DownstreamStatus": 302, "Duration": 2100000, "OriginStatus": 0, "RequestHost": "hubble.doku-lab.net",
                 "RequestMethod": "GET", "RequestPath": "/outpost.goauthentik.io/callback?X-authentik-auth-callback=true&code=" + S["code"] + "&state=" + S["state_jwt"],
                 "RouterName": "kube-system-hubble-ui-abc@kubernetescrd", "ServiceName": "kube-system-hubble-ui-80@kubernetescrd", "StartUTC": "2026-12-05T19:00:00Z",
                 "entryPointName": "websecure", "request_Authorization": "Bearer " + S["bearer"], "request_Cookie": "authentik_session=" + S["cookie_session"],
                 "downstream_Set-Cookie": "authentik_proxy_8f3a=" + S["set_cookie"] + "; Path=/", "request_X-Authentik-Jwt": S["x_authentik_jwt"],
                 "request_User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"}).replace("&", AMP),
     ['"RequestPath": "/outpost.goauthentik.io/callback"', '"RequestHost": "hubble.doku-lab.net"', '"DownstreamStatus": 302', '"RouterName": "kube-system-hubble-ui-abc@kubernetescrd"',
      '"ClientHost": "192.168.0.39"', "Firefox/140.0", '"OriginStatus": 0']),
    ("k3s Traefik access log, compact JSON, a sign-in redirect",
     '{"ClientHost":"192.168.0.39","DownstreamStatus":302,"RequestHost":"home.doku-lab.net","RequestMethod":"GET","RequestPath":"/api/snapshot?token=' + S["token"] + '",'
     '"RouterName":"homepage-homepage@kubernetescrd","downstream_Location":"https://auth.doku-lab.net/application/o/authorize/?client_id=homepage' + AMP + 'state=' + S["state_jwt"] + '",'
     '"request_User-Agent":"Mozilla/5.0"}',
     ['"RequestPath":"/api/snapshot"', '"downstream_Location":"https://auth.doku-lab.net/application/o/authorize/"', '"DownstreamStatus":302']),
    ("edge pair access log (journal of infra-edge-01), presigned S3 URL",
     '{"ClientHost":"192.168.0.39","DownstreamStatus":403,"OriginStatus":403,"RequestHost":"s3.doku-lab.net","RequestMethod":"GET","RequestPath":"/bucket/object.tar?X-Amz-Algorithm=AWS4-HMAC-SHA256'
     + AMP + 'X-Amz-Credential=' + S["amz_cred"] + '%2F20261205%2Fgarage%2Fs3%2Faws4_request' + AMP + 'X-Amz-Security-Token=' + S["amz_token"] + AMP + 'X-Amz-Signature=' + S["amz_sig"] + '",'
     '"RouterName":"s3@file","ServiceName":"s3@file","entryPointName":"websecure"}',
     ['"RequestPath":"/bucket/object.tar"', '"RequestHost":"s3.doku-lab.net"', '"DownstreamStatus":403', '"RouterName":"s3@file"']),
    ("presigned URL in an application's own log",
     "GET /bucket/object.tar?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=" + S["amz_cred"] + "%2F20261205&X-Amz-Signature=" + S["amz_sig"] + "&X-Amz-Security-Token=" + S["amz_token"] + " 200",
     ["GET /bucket/object.tar?X-Amz-Algorithm=", "X-Amz-Credential=<redacted>", "X-Amz-Signature=<redacted>", " 200"]),
    ("Traefik process log: forward authentication unreachable",
     '2026-12-05T14:21:41Z ERR Error calling http://authentik-server.authentik.svc/outpost.goauthentik.io/auth/traefik error="dial tcp 192.168.0.54:9000: connect: connection refused" middlewareName=homepage-authentik@kubernetescrd',
     ["unchanged"]),
    ("Argo CD server (pod argocd/argocd-server)",
     'time="2026-12-05T20:01:00Z" level=info msg="Callback: /auth/callback?code=' + S["code"] + '&state=' + S["state"] + '"',
     ['msg="Callback: /auth/callback?code=<redacted>&state=<redacted>"', "level=info"]),
    ("Authentik server request line (journal, Docker journald driver)",
     json.dumps({"auth_via": "unauthenticated", "domain_url": "auth.doku-lab.net",
                 "event": "/application/o/authorize/?client_id=hubble&redirect_uri=https%3A%2F%2Fhubble.doku-lab.net%2Foutpost.goauthentik.io%2Fcallback%3FX-authentik-auth-callback%3Dtrue&response_type=code&scope=openid&state=" + S["state_jwt"],
                 "host": "auth.doku-lab.net", "level": "info", "logger": "authentik.asgi", "method": "GET", "remote": "192.168.0.72", "runtime": 25, "scheme": "https", "status": 302,
                 "user": "", "user_agent": "Mozilla/5.0"}, sort_keys=True),
     ["/application/o/authorize/?client_id=hubble", "redirect_uri=https%3A%2F%2Fhubble.doku-lab.net%2Foutpost.goauthentik.io%2Fcallback", "response_type=code", '"status": 302', '"remote": "192.168.0.72"']),
    ("Authentik embedded outpost: the callback",
     json.dumps({"event": "/outpost.goauthentik.io/callback?X-authentik-auth-callback=true&code=" + S["code"] + "&state=" + S["state_jwt"], "host": "hubble.doku-lab.net",
                 "level": "info", "logger": "authentik.outpost.proxyv2.application", "method": "GET", "remote": "192.168.0.39", "status": 302, "user": "akadmin"}, sort_keys=True),
     ['"event": "/outpost.goauthentik.io/callback?', '"host": "hubble.doku-lab.net"', '"status": 302', '"user": "akadmin"', "code=<redacted>", "state=<redacted>"]),
    ("Authentik embedded outpost: a forward-authentication check",
     '{"event":"/outpost.goauthentik.io/auth/traefik","host":"hubble.doku-lab.net","level":"info","logger":"authentik.outpost.proxyv2.application","method":"GET","remote":"10.42.1.109","scheme":"http","size":0,"status":302,"user":"","user_agent":"Mozilla/5.0"}',
     ["unchanged"]),
    ("Authentik event: failed sign-in",
     json.dumps({"action": "login_failed", "client_ip": "192.168.0.39", "context": {"password": S["password"], "stage": {"name": "default-authentication-password"}, "username": "akadmin"},
                 "event": "Created Event", "level": "info", "logger": "authentik.events.models"}, sort_keys=True),
     ['"action": "login_failed"', '"username": "akadmin"', '"client_ip": "192.168.0.39"', "default-authentication-password"]),
    ("Authentik event: authorize_application with the request's arguments",
     json.dumps({"action": "authorize_application", "context": {"authorized_application": {"name": "Grafana"}, "http_request": {
         "args": {"client_id": "grafana", "code": S["args_code"], "state": S["args_state"], "redirect_uri": "https://grafana.doku-lab.net/login/generic_oauth"},
         "method": "GET", "path": "/application/o/authorize/"}}, "event": "Created Event", "user": {"username": "akadmin"}}, sort_keys=True),
     ['"client_id": "grafana"', '"path": "/application/o/authorize/"', '"redirect_uri": "https://grafana.doku-lab.net/login/generic_oauth"', '"username": "akadmin"']),
    ("HTTP dump with headers (an application at debug level)",
     "Authorization: Bearer " + S["bearer"] + "\tCookie: authentik_session=" + S["cookie_session"] + "; authentik_proxy_8f3a=" + S["cookie_proxy"],
     ["Authorization: "]),
    ("Set-Cookie of Proxmox",
     'level=info msg="response" Set-Cookie="PVEAuthCookie=' + S["pve"] + '; path=/; secure" host=pve-core.doku-lab.net status=200',
     ['level=info msg="response"']),
    ("session cookie by name in free text",
     "proxy session authentik_proxy_8f3a=" + S["cookie_proxy"] + " expired for host=hubble.doku-lab.net",
     ["expired for host=hubble.doku-lab.net", "authentik_proxy_8f3a=<redacted>"]),
    ("Plane worker process_logs",
     "[2026-12-04 16:00:00,000: INFO/ForkPoolWorker-2] plane.bgtasks.logger_task.process_logs " + json.dumps({"headers": {"X-Api-Key": S["api_key"], "Authorization": "Bearer " + S["bearer"]},
                                                                                                             "body": "{}", "response_body": "{}", "token_identifier": "f" * 64}),
     ["dropped"]),
    ("Plane worker workspace_invitation task arguments",
     "[2026-12-04 19:24:00,000: INFO/MainProcess] Task plane.bgtasks.workspace_invitation_task.workspace_invitation[0c2f] received args=('invitee@example.org', 'ws-uuid', '" + S["jwt"] + "', 'https://plane.doku-lab.net', 'inviter@example.org')",
     ["Task plane.bgtasks.workspace_invitation_task.workspace_invitation[0c2f] received", "<jwt>", "https://plane.doku-lab.net"]),
    ("plane-web Caddy access log with request headers",
     json.dumps({"level": "info", "logger": "http.log.access", "msg": "handled request", "request": {"remote_ip": "10.42.1.109", "client_ip": "192.168.0.39", "method": "GET", "host": "plane.doku-lab.net",
                 "uri": "/api/v1/users/me/?token=" + S["token"], "headers": {"Cookie": ["session-id=" + S["cookie_session"]], "Authorization": ["Bearer " + S["bearer"]],
                                                                             "X-Api-Key": [S["api_key"]], "User-Agent": ["Mozilla/5.0"]}}, "status": 429}),
     ['"uri": "/api/v1/users/me/?token=<redacted>"', '"status": 429', '"client_ip": "192.168.0.39"', '"User-Agent": ["Mozilla/5.0"]']),
    ("Vaultwarden: truncated access_token in the query",
     "[2026-12-02 10:00:00.000][request][INFO] GET /notifications/hub?access_token=" + S["vault_truncated"],
     ["[request][INFO] GET /notifications/hub?access_token=<redacted>"]),
    ("journal: an Ansible module invocation",
     "Invoked with url=https://example.org/x url_password=" + S["url_password"] + " login_password=" + S["password"] + " client_secret=" + S["client_secret"] + " force=False",
     ["Invoked with url=https://example.org/x", "force=False"]),
    ("Phase backend request with a service token",
     '192.168.0.32 "GET /service/secrets/ HTTP/1.1" 401 Authorization="Bearer ' + S["phase"] + '"',
     ['"GET /service/secrets/ HTTP/1.1" 401']),
    ("Phase token in free text", "token " + S["phase"] + " rejected", ["rejected"]),
    ("Garage S3 SigV4 Authorization header",
     "Authorization: AWS4-HMAC-SHA256 Credential=" + S["amz_cred"] + "/20261205/garage/s3/aws4_request, SignedHeaders=host;x-amz-date, Signature=" + S["sigv4_header"],
     ["SignedHeaders=host;x-amz-date"]),
    ("basic credentials", 'authorization="Basic ' + S["basic"] + '" then Basic ' + S["basic"] + " and basic auth disabled for /metrics", ["basic auth disabled for /metrics"]),
    ("JWT in free text", "outpost: state " + S["state_jwt"] + " invalid, restarting flow", ["outpost: state <jwt> invalid, restarting flow"]),
    ("body logged as an escaped JSON string",
     json.dumps({"msg": "request", "body": json.dumps({"password": S["pw_escaped"], "username": "akadmin"})}),
     ['\\"username\\": \\"akadmin\\"']),
    ("Python dictionary in a task line", "settings {'client_secret': '" + S["dict_secret"] + "', 'name': 'grafana'}", ["'name': 'grafana'"]),
    ("redirect target URL-encoded in rd=",
     "GET /outpost.goauthentik.io/start?rd=https%3A%2F%2Fhubble.doku-lab.net%2F%3Fcode%3D" + S["enc_code"] + "%26state%3D" + S["enc_state"] + "%26view%3Dflows 302",
     ["GET /outpost.goauthentik.io/start?rd=https%3A%2F%2Fhubble.doku-lab.net%2F", "%26view%3Dflows 302"]),
    ("access, id and refresh tokens, jwt and sig in a query",
     "GET /cb?access_token=" + S["access_token"] + "&id_token=" + S["id_token"] + "&refresh_token=" + S["refresh"] + "&sig=" + S["sig"] + "&jwt=" + S["jwt"] + " 200",
     ["GET /cb?access_token=<redacted>&id_token=<redacted>&refresh_token=<redacted>&sig=<redacted>&jwt=<redacted> 200"]),
]

# Review round 1, item 1: a value holding an escaped quote or a backslash, and every element of an array.
S.update({"esc_quote": "test-not-a-secret-e1", "esc_backslash": "test-not-a-secret-e2", "esc_inner_quote": "test-not-a-secret-e3",
          "array_first": "test-not-a-secret-e4", "array_second": "test-not-a-secret-e5", "kv_quote": "test-not-a-secret-e6",
          "kv_in_json": "test-not-a-secret-e7", "path_quote": "test-not-a-secret-e8", "dict_quote": "test-not-a-secret-e9",
          "esc_array": "test-not-a-secret-ea"})
SAMPLES += [
    ("JSON value with an escaped quote", '{"password":"ab\\"' + S["esc_quote"] + '","user":"akadmin"}', ['"user":"akadmin"']),
    ("escaped JSON value with a backslash",
     json.dumps({"body": json.dumps({"password": "a\\" + S["esc_backslash"], "username": "akadmin"})}), ['\\"username\\": \\"akadmin\\"']),
    ("escaped JSON value with an escaped quote and a comma",
     json.dumps({"body": json.dumps({"password": 'a",' + S["esc_inner_quote"], "username": "akadmin"})}), ['\\"username\\": \\"akadmin\\"']),
    ("JSON array, second element", json.dumps({"Cookie": [S["array_first"], S["array_second"]], "status": 200}), ['"Cookie": ["<redacted>"]', '"status": 200']),
    ("escaped JSON array", json.dumps({"body": json.dumps({"Set-Cookie": ["a=" + S["esc_array"], "b"], "username": "akadmin"})}), ['\\"username\\": \\"akadmin\\"']),
    ("key=value, quoted value with an escaped quote", 'login password="ab\\"' + S["kv_quote"] + '" user=akadmin', ["user=akadmin"]),
    ("key=value inside a JSON string", json.dumps({"msg": 'login password="' + S["kv_in_json"] + '" user=akadmin'}), ["user=akadmin"]),
    ("Traefik RequestPath with an escaped quote before the query", '{"RequestPath":"/a\\"b?code=' + S["path_quote"] + '","DownstreamStatus":400}',
     ['"RequestPath":"/a\\"b"', '"DownstreamStatus":400']),
    ("Python dictionary, value quoted with \" because it holds a '", "settings {'client_secret': \"it's-" + S["dict_quote"] + "\", 'name': 'grafana'}", ["'name': 'grafana'"]),
]

# Item 2: key names of the secret/access/private/signing/client key family, and the password of a URL's userinfo.
S.update({"aws_secret": "test-not-a-secret-k1", "json_secret_key": "test-not-a-secret-k2", "dict_private_key": "test-not-a-secret-k3",
          "pg_url": "test-not-a-secret-k4", "redis_url": "test-not-a-secret-k5", "signing_key": "test-not-a-secret-k6"})
SAMPLES += [
    ("environment: AWS_SECRET_ACCESS_KEY", "env AWS_ACCESS_KEY_ID=GKexample AWS_SECRET_ACCESS_KEY=" + S["aws_secret"] + " AWS_REGION=garage", ["AWS_REGION=garage"]),
    ("JSON secret_key", json.dumps({"secret_key": S["json_secret_key"], "bucket": "plane"}), ['"bucket": "plane"']),
    ("Python dictionary private_key", "{'private_key': '" + S["dict_private_key"] + "', 'kid': 'k1'}", ["'kid': 'k1'"]),
    ("logfmt signing_key", "level=warn signing_key=" + S["signing_key"] + " msg=rotated", ["level=warn", "msg=rotated"]),
    ("database URL with a password", "connecting to postgresql://plane:" + S["pg_url"] + "@db/plane failed", ["postgresql://plane:<redacted>@db/plane failed"]),
    ("Redis URL, password without a user", "REDIS_URL=redis://:" + S["redis_url"] + "@redis:6379/0", ["redis://:<redacted>@redis:6379/0"]),
]
# Item 4: session cookies by name in JSON and Python dictionaries; Gitea/Forgejo's remember cookie, Nextcloud's token,
# session id and instance-id session cookie (sources in docs/guides/tracing-a-failed-request.md). nc_username stays.
S.update({"json_proxy_cookie": "test-not-a-secret-c1", "dict_session_cookie": "test-not-a-secret-c2", "gitea_remember": "test-not-a-secret-c3",
          "nc_token": "test-not-a-secret-c5", "nc_instance": "test-not-a-secret-c6"})
SAMPLES += [
    ("session cookie as a JSON key", '{"authentik_proxy_8f3a":"' + S["json_proxy_cookie"] + '","path":"/"}', ['"path":"/"']),
    ("session cookie in a Python dictionary", "cookies {'authentik_session': '" + S["dict_session_cookie"] + "', 'max_age': 86400}", ["'max_age': 86400"]),
    ("Gitea/Forgejo remember cookie in free text", "restored gitea_incredible=" + S["gitea_remember"] + " for user akadmin", ["for user akadmin"]),
    ("Nextcloud token and instance session cookie", "nc_username=akadmin nc_token=" + S["nc_token"] + " ocabc123def4=" + S["nc_instance"] + " remember-me",
     ["nc_username=akadmin", "remember-me"]),
]

# Item 5: API key and token headers in plain text, secrets as command-line options, a Basic credential without a digit.
S.update({"x_api_key": "test-not-a-secret-h1", "amz_token_header": "test-not-a-secret-h2", "private_token": "test-not-a-secret-h3",
          "flag_password": "test-not-a-secret-h4", "flag_token": "test-not-a-secret-h5", "basic_letters": "dXNlcjpwYXNz"})
SAMPLES += [
    ("plain-text API key and token headers", "X-Api-Key: " + S["x_api_key"] + "\tX-Amz-Security-Token: " + S["amz_token_header"] + "\tPRIVATE-TOKEN: " + S["private_token"] + "\tAccept: */*",
     ["Accept: */*", "X-Api-Key: <redacted>", "PRIVATE-TOKEN: <redacted>"]),
    ("secrets as command-line options", "exec psql --host db --password " + S["flag_password"] + " --token '" + S["flag_token"] + "' --port 5432", ["--host db", "--port 5432"]),
    ("Basic credential of letters only (user:pass)", "Authorization header was Basic " + S["basic_letters"] + ", rejected", [", rejected"]),
]
# Item 8: X-authentik-username stays (the operator's diagnostic), every other X-authentik-* header is masked; an OAuth
# value in a JSON field is masked when opaque (24+ token characters, or 16+ with a digit or ._~+/=-), a word stays.
S.update({"xak_jwt": "test-not-a-secret-x1", "xak_groups": "test-not-a-secret-x2", "xak_uid": "test-not-a-secret-x3", "xak_user": "test-not-a-secret-x4",
          "xak_usernames": "test-not-a-secret-x5", "state_letters": "testnotasecretlettersonly", "code_mid_digit": "testnot1asecret0x"})
SAMPLES += [
    ("forward-authentication headers in plain text", "X-authentik-username: akadmin\tX-authentik-jwt: " + S["xak_jwt"] + "\tX-authentik-groups: " + S["xak_groups"],
     ["X-authentik-username: akadmin", "X-authentik-jwt: <redacted>"]),
    ("forward-authentication headers as JSON", '{"X-authentik-username":"akadmin","X-authentik-uid":"' + S["xak_uid"] + '","X-authentik-user":"' + S["xak_user"]
     + '","X-authentik-usernames":"' + S["xak_usernames"] + '"}', ['"X-authentik-username":"akadmin"']),
    ("opaque OAuth values in JSON: letters only but long, a digit in the middle",
     '{"state":"' + S["state_letters"] + '","code":"' + S["code_mid_digit"] + '","client_id":"grafana"}', ['"client_id":"grafana"']),
]

# Item 10: Traefik writes a kept header under origin_ too (the backend's answer): its Location loses its query as well.
S.update({"origin_location": "test-not-a-secret-o1"})
SAMPLES += [
    ("Traefik origin_Location (the backend's redirect)", '{"DownstreamStatus":302,"OriginStatus":302,"origin_Location":"https://plane.doku-lab.net/cb?next=' + S["origin_location"] + '"}',
     ['"origin_Location":"https://plane.doku-lab.net/cb"', '"OriginStatus":302']),
]


def check_partial_lines():
    """Item 10: the agent drops every part of a container line Docker's journald driver split (a continuation part has
    lost its key names). The relabel rule is applied here as Prometheus relabelling does: the source labels joined by
    the separator, the regex anchored at both ends."""
    template = (ROLE / "templates/config.alloy.j2").read_text()
    journal = template.split('loki.relabel "journal" {')[1].split("\n}\n")[0]
    rule = re.search(r'source_labels = \["__journal_container_partial_message", "__journal_container_partial_id"\]\s*'
                     r'separator\s*=\s*";"\s*regex\s*=\s*"([^"]+)"\s*action\s*=\s*"drop"', journal)
    assert rule, "the journal relabelling drops the parts of a split container line"
    dropped = lambda message, part_id: re.fullmatch(rule.group(1), f"{message};{part_id}") is not None
    assert dropped("true", "") and dropped("true", "4f2a") and dropped("", "4f2a"), "every part, the last one too where the release writes an id"
    assert not dropped("", "") and not dropped("false", ""), "a whole line stays"


# Item 9a: lines that only one stage handles (the stages for plain X-authentik headers, bearer tokens and S3 key ids
# were always beaten to it by an earlier stage in the samples above).
S.update({"xak_plain": "test-not-a-secret-u1", "bearer_free": "test-not-a-secret-u2", "akia": "AKIA" + "TESTNOTASECRET01"})
SAMPLES += [
    ("forward-authentication header passed on, in an error message", "upstream rejected X-authentik-uid=" + S["xak_plain"] + " for /admin", ["for /admin"]),
    ("bearer token in an error message", "retrying with bearer " + S["bearer_free"] + " after 401", ["after 401"]),
    ("S3 access key id on its own", "garage: key " + S["akia"] + " has no access to bucket plane", ["has no access to bucket plane"]),
]

# Review round 2, item 1: a database or broker URL whose password holds a raw / ? # or @; a web URL keeps the
# general stage (user, host and path stay). A query holding an @ takes the host with the password (accepted).
S.update({"pg_slash": "test-not-a-secret-r1", "redis_at": "test-not-a-secret-r2", "pg_query_at": "test-not-a-secret-r3",
          "two_urls_pg": "test-not-a-secret-r4", "two_urls_redis": "test-not-a-secret-r5", "https_userinfo": "test-not-a-secret-r6"})
SAMPLES += [
    ("database URL, password with a raw /", "DATABASE_URL=postgresql://plane:ab/" + S["pg_slash"] + "@db/plane", ["postgresql://plane:<redacted>@db/plane"]),
    ("Redis URL, password with a raw @", "connecting to redis://:p@" + S["redis_at"] + "@redis:6379 failed", ["redis://:<redacted>@redis:6379 failed"]),
    ("database URL with an @ in its query: the host goes too", "dsn postgresql://u:" + S["pg_query_at"] + "@host/db?x=a@b ok", ["dsn postgresql://u:<redacted>@b ok"]),
    ("two URLs on one line", "postgresql://a:" + S["two_urls_pg"] + "@db1/x and redis://:" + S["two_urls_redis"] + "@cache:6379 configured",
     ["postgresql://a:<redacted>@db1/x and redis://:<redacted>@cache:6379 configured"]),
    ("web URL with userinfo", "git clone https://deploy:" + S["https_userinfo"] + "@git.doku-lab.net/x.git", ["https://deploy:<redacted>@git.doku-lab.net/x.git"]),
]

# Review round 2, item 4: byte and number values; the media servers' token headers and query parameters; Nextcloud's
# instance cookie needs a digit, so a 12-letter word beginning with oc stays.
S.update({"dict_bytes": "test-not-a-secret-n1", "json_number": "73190258461", "plex_header": "test-not-a-secret-n3", "plex_query": "test-not-a-secret-n4",
          "emby_header": "test-not-a-secret-n5", "mediabrowser_query": "test-not-a-secret-n6", "dict_number": "90817263544"})
SAMPLES += [
    ("Python dictionary, a bytes value and a number", "creds {'password': b'" + S["dict_bytes"] + "', 'pin': 1, 'secret': " + S["dict_number"] + ", 'user': 'akadmin'}",
     ["'user': 'akadmin'", "'password': b<redacted>"]),
    ("JSON field named like a secret holding a number", '{"password": ' + S["json_number"] + ', "user": "akadmin"}', ['"password": "<redacted>"', '"user": "akadmin"']),
    ("media servers' tokens, header and query", "X-Plex-Token: " + S["plex_header"] + "\tX-Emby-Token: " + S["emby_header"]
     + "\tGET /library/sections?X-Plex-Token=" + S["plex_query"] + "&X-MediaBrowser-Token=" + S["mediabrowser_query"] + " 200",
     ["GET /library/sections?X-Plex-Token=<redacted>&X-MediaBrowser-Token=<redacted> 200"]),
]

ITEM5_UNCHANGED = [
    "ssh -p 2222 admin@192.168.0.10 failed",  # -p is a port as often as a password: not matched
    "basic authentication disabled for /metrics",
    # Item 6: the outpost's sign-in-loop diagnostic; "cookie" inside a longer word is not a Cookie header.
    '{"error":"securecookie: the value is not valid","event":"failed to get session","level":"warning"}',
    # Item 8: a word-like state is a diagnostic, not a secret.
    '{"phase":"Running","state":"CrashLoopBackOff","reason":"BackOff"}',
    # Round 2, item 4: a 12-letter word beginning with oc is not Nextcloud's instance cookie.
    "occupational: yes, octoberfests=3",
]

MORE_UNCHANGED = ITEM5_UNCHANGED + [  # lines that must pass untouched, added by the review items
    "GET http://host:8080/path@x 200",
    "fetched http://git.doku-lab.net:3000/ for admin@example.org",
    "mailto:admin@example.org https://grafana.doku-lab.net/d/x",
]

# Only the blackbox exporter's probe from the observability VM that met a 2xx or 3xx is dropped (review item 7): a
# User-Agent is the client's choice, and a refusal (4xx) or a failure (5xx) always stays. Traefik writes its keys in
# alphabetical order: ClientHost, DownstreamStatus, ..., request_User-Agent.
def access_line(client, status, agent, host="hubble.doku-lab.net"):
    return (f'{{"ClientHost":"{client}","DownstreamStatus":{status},"RequestHost":"{host}","RequestPath":"/",'
            f'"RouterName":"x@kubernetescrd","request_User-Agent":"{agent}"}}')


PROBER, BLACKBOX = "192.168.0.55", "Blackbox Exporter/0.27.0"
PROBE_OK = access_line(PROBER, 302, BLACKBOX)
PROBE_KEPT = [
    access_line(PROBER, 401, BLACKBOX),  # a refusal stays, whoever asked
    access_line(PROBER, 502, BLACKBOX),  # a probe that met a 5xx stays
    access_line("192.168.0.39", 302, BLACKBOX),  # the User-Agent alone proves nothing
    access_line("192.168.0.39", 403, BLACKBOX),  # nobody hides a 403 behind the prober's User-Agent
    access_line("10.42.1.7", 302, "homelab-metrics", "home.doku-lab.net"),  # Homepage's checks: the pod range is not the prober's
    access_line(PROBER, 302, "Mozilla/5.0"),  # a person on the observability VM
]
PERSON = access_line("192.168.0.39", 302, "Mozilla/5.0")

# Diagnostics nobody wants masked: these pass through untouched.
UNCHANGED = [
    'level=info msg="Patroni state=running role=primary"',
    "basic auth disabled for /metrics",
    '{"state":"running","code":200,"token_type":"Bearer"}',
    "GET /application/o/authorize/?client_id=grafana&response_type=code&scope=openid 302",
    "Cookie banner shown to user akadmin",
    "kubelet: secretName=wiki-tls mounted",
]


def check_samples(compiled):
    assert all(len(marker) >= 8 for marker in SECRETS.values())
    for stream, line, keep in SAMPLES:
        out = apply(compiled, line)
        if keep == ["dropped"]:
            assert out is None, f"{stream}: not dropped"
            continue
        assert out is not None, f"{stream}: dropped, but it carries diagnostics"
        if keep == ["unchanged"]:
            assert out == line, f"{stream}: changed:\n{out}"
            continue
        leaks = [name for name, value in SECRETS.items() if value in out]
        assert not leaks, f"{stream}: {leaks} survive:\n{out}"
        assert not re.search(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ", out), f"{stream}: a JWT survives"
        for wanted in keep:
            assert wanted in out, f"{stream}: lost {wanted!r}:\n{out}"
    assert apply(compiled, PROBE_OK) is None, "the prober's own probe, answered as expected, is dropped"
    for line in PROBE_KEPT:
        assert apply(compiled, line) == line, f"kept: {line}"
    assert apply(compiled, PERSON) == PERSON, "a person's redirect stays"
    for line in UNCHANGED + MORE_UNCHANGED:
        assert apply(compiled, line) == line, f"changed: {line!r} -> {apply(compiled, line)!r}"
    # Each kind of secret the brief names is carried by at least one sample.
    corpus = "\n".join(line for _, line, _ in SAMPLES)
    for needle in ("Authorization", "Cookie", "Set-Cookie", "Bearer ", "Basic ", "client_secret", "code=", "state=", "access_token=", "id_token=", "refresh_token=",
                   "password", "X-Amz-Signature", "X-Amz-Credential", "X-Amz-Security-Token", "authentik_session", "authentik_proxy_", "token=", "jwt=", "sig=", "eyJ"):
        assert needle in corpus, f"no sample carries {needle}"


def json_part(line):
    """The JSON document of a line: the whole line, or what follows a prefix (a timestamp, a logger name)."""
    for start in [0] + [i for i, c in enumerate(line) if c == "{"]:
        try:
            return json.loads(line[start:])
        except ValueError:
            continue
    return None


def check_json_stays_json(compiled):
    """Review round 2, item 2: a JSON line stays JSON after redaction, so LogQL's `| json` still parses it (and every
    string a JSON document carries inside it, a body logged as a string, stays parseable too)."""
    checked = 0
    for stream, line, _ in SAMPLES:
        document = json_part(line)
        out = apply(compiled, line)
        if document is None or out is None:
            continue
        redacted = json_part(out)
        assert redacted is not None, f"{stream}: no longer JSON after redaction:\n{out}"
        for key, value in (document.items() if isinstance(document, dict) else []):
            if isinstance(value, str) and value.startswith("{") and json_part(value) is not None:
                assert json_part(redacted.get(key, "")) is not None, f"{stream}: the JSON string in {key} is no longer JSON:\n{redacted.get(key)}"
        checked += 1
    assert checked >= 20, checked


def check_every_stage_needed(compiled):
    """Review item 9a: each stage has a sample that only it handles, so a stage made dead by an earlier one (or by a
    regression of its own expression) fails here instead of passing unnoticed."""
    lines = [line for _, line, _ in SAMPLES] + [PROBE_OK, PERSON, *PROBE_KEPT]
    expected = [apply(compiled, line) for line in lines]
    for index, (kind, pattern, _) in enumerate(compiled):
        without = compiled[:index] + compiled[index + 1:]
        assert any(apply(without, line) != out for line, out in zip(lines, expected)), \
            f"stage {index + 1} ({kind} {pattern.pattern[:60]}...) changes no sample on its own: add the sample it alone handles"


def check_cluster_wiring():
    cluster = (OBS / "cluster.alloy").read_text()
    assert REDACTION.read_text() in cluster, "cluster.alloy carries a verbatim copy of redaction.alloy (copy it again after a change)"
    assert cluster.count("loki.write.default.receiver") == 1, "only the redact component writes to Loki"
    assert cluster.count('loki.write "') == 1 and cluster.count("loki.source.") == 1
    pods = cluster.split('loki.relabel "pods" {')[1].split("\n}\n")[0]
    assert "forward_to = [loki.process.redact.receiver]" in pods, "pod logs go through redact"


def render_agent(host):
    playbook = ROOT / ".venv/bin/ansible-playbook"
    if not playbook.exists():
        return None
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        (base / "inventory.json").write_text(json.dumps({"all": {"vars": {**defaults, "ansible_connection": "local", "role_path": str(ROLE)}, "children": {
            "storage": {"hosts": {"storage-01": {"ansible_host": "192.168.0.50"}}},
            "edge": {"hosts": {"infra-edge-01": {"ansible_host": "192.168.0.72"}}},
            "observability": {"hosts": {"infra-observability-01": {"ansible_host": "192.168.0.55"}}}}}}))
        (base / "render.yml").write_text(yaml.safe_dump([{"hosts": host, "gather_facts": False, "tasks": [
            {"ansible.builtin.template": {"src": str(ROLE / "templates/config.alloy.j2"), "dest": str(base / "out")}}]}]))
        result = subprocess.run([str(playbook), "-i", str(base / "inventory.json"), str(base / "render.yml")],
                                capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
        assert result.returncode == 0, result.stdout + result.stderr
        return (base / "out").read_text()


def check_agent_wiring():
    template = (ROLE / "templates/config.alloy.j2").read_text()
    assert "lookup('ansible.builtin.file', alloy_agent_infrastructure_dir ~ '/redaction.alloy')" in template
    assert "loki.write.default.receiver" not in template, "the template never writes to Loki itself: only the included redact component does"
    rendered = {host: render_agent(host) for host in ("storage-01", "infra-edge-01", "infra-observability-01")}
    if rendered["storage-01"] is None:
        print("SKIPPED: rendering the agent template (no .venv/bin/ansible-playbook); its text was checked")
        return False
    module = REDACTION.read_text().strip()
    for host, text in rendered.items():
        assert module in text, host
        assert text.count("loki.write.default.receiver") == 1 and text.count('loki.write "') == 1, host
        journal = text.split('loki.process "journal" {')[1].split("\n}\n")[0]
        assert "forward_to = [loki.process.redact.receiver]" in journal, f"{host}: the journal goes through redact"
        assert re.search(r'source_labels = \["__journal_container_name"\]\s*\n\s*target_label\s*=\s*"container"', text), f"{host}: container lines are named"
    # The edge pair writes straight to the observability VM: its logs must not depend on the proxy they describe.
    edge = rendered["infra-edge-01"]
    assert 'url = "http://192.168.0.55:3100/loki/api/v1/push"' in edge and 'url = "http://192.168.0.55:8428/api/v1/write"' in edge
    assert 'url = "https://logs.doku-lab.net/loki/api/v1/push"' in rendered["storage-01"]


def check_alloy_blocks():
    """Every Alloy file of the repository opens and closes its blocks in order (outside strings and comments). The
    merge of f24ed13f2 left infrastructure.alloy with a stray `}` and an unclosed block: `alloy fmt`, the role's
    validate step, refuses that, so the observability VM's agent could not be configured at all."""
    for path in sorted([*OBS.glob("*.alloy"), ROLE / "templates/config.alloy.j2"]):
        text = path.read_text()
        if path.suffix == ".j2":  # Jinja's literal brace stays a brace; every other tag goes
            text = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "", text.replace("{{ '{' }}", "\0")).replace("\0", "{")
        text = re.sub(STRING, '""', text)
        depth = 0
        for number, line in enumerate(text.splitlines(), 1):
            line = line.split("//", 1)[0]
            depth += line.count("{") - line.count("}")
            assert depth >= 0, f"{path.relative_to(ROOT)}:{number}: a block is closed that was never opened"
        assert depth == 0, f"{path.relative_to(ROOT)}: {depth} block(s) never closed"


def check_dashboard():
    """Platform accessibility and authentication (item 5): generated, asks only for kept metrics, its host variable is
    every name that has a front door, and no panel can show a query string or a header."""
    # In the Grafana folder scripts/grafana-dashboards.py's FOLDERS gives it (one subdirectory per folder).
    path = next((OBS / "dashboards").glob("*/platform-access.json"), OBS / "dashboards/platform-access.json")
    generator = (ROOT / "scripts/grafana-dashboards.py").read_text()
    if '"platform-access.json"' not in generator and not path.exists():
        return False  # the first delivery: the dashboard comes with the access logs (this file is the same in both)
    board = json.loads(path.read_text())
    assert board["uid"] == "platform-access" and board["title"] == "Platform accessibility and authentication"
    assert '"platform-access.json": access' in generator, "written by scripts/grafana-dashboards.py (tests/observability.py runs its --check)"
    (variable,) = [v for v in board["templating"]["list"] if v["name"] == "host"]
    rewrites = yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]
    assert variable["query"].split(",") == sorted({r["domain"] for r in rewrites if r["answer"] in ("192.168.0.21", "192.168.0.45")})
    cluster, infra = (OBS / "cluster.alloy").read_text(), (OBS / "infrastructure.alloy").read_text()
    keep = [re.search(rf'prometheus.relabel "{name}".*?regex\s*=\s*"([^"]+)"', text, re.S).group(1) for name, text in (("traefik", cluster), ("edge", infra))]
    panels = [p for p in board["panels"] if p["type"] != "row"]
    titles = " ".join(p["title"] for p in panels)
    for wanted in ("status class", "401 and 403", "502, 503 and 504", "Redirects to the sign-in", "Sign-in failures", "Upstream connection and TLS", "Slowest"):
        assert wanted in titles, wanted
    for panel in panels:
        for target in panel["targets"]:
            expr = target["expr"]
            if target["datasource"]["uid"] == "prometheus":
                for metric in re.findall(r"\btraefik_[a-z_]+", expr):
                    assert all(re.fullmatch(k, metric) for k in keep), f"{metric} is dropped by a Traefik keep-list"
            else:
                assert target["datasource"]["uid"] == "loki"
            if panel["type"] == "logs" and "DownstreamStatus" in expr:
                shown = re.findall(r"\{\{\.(\w+)\}\}", expr)
                assert "line_format" in expr and shown and not {"downstream_Location", "request_User-Agent"} & set(shown), "a logs panel shows chosen fields only"
    assert any(p["type"] == "logs" and 'RequestHost=~"$host"' in p["targets"][0]["expr"] for p in panels), "a logs panel filtered by host"


# The collection-side drops of #319 (measured 2026-12-09): (labels, line, dropped?). Each drop names its source and the
# message; a warning or an error of the same source, a failed gRPC call, another unit or container always stays. The
# same lines went through a local Alloy v1.22 (loki.source.api, these stages, loki.echo) with the same outcome.
NOISE = [
    ({"namespace": "windmill", "container": "windmill-worker"}, '{"timestamp":"2026-12-09T10:00:00Z","level":"INFO","fields":{"message":"ping update, memory: 123456 kB"}}', True),
    ({"namespace": "windmill", "container": "windmill-worker"}, '{"level":"WARN","fields":{"message":"ping update, memory: 123456 kB"}}', False),
    ({"namespace": "windmill", "container": "windmill-worker"}, '{"level":"INFO","fields":{"message":"job completed"}}', False),
    ({"namespace": "windmill", "container": "windmill-worker"}, '{"level":"INFO","fields":{"message":"health check completed"}}', False),
    ({"namespace": "other", "container": "windmill-worker"}, '{"level":"INFO","fields":{"message":"ping update, memory: 1"}}', False),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"level":"INFO","fields":{"message":"health check completed"}}', True),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"level":"ERROR","fields":{"message":"health check completed"}}', False),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"level":"INFO","fields":{"message":"response","status":200}}', False),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"INFO","message":"response","latency":"0","status":200,"target":"windmill_api::tracing_init","span":{"method":"GET","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/","name":"request"}}', True),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"INFO","message":"response","latency":"0","status":200,"target":"windmill_api::tracing_init","span":{"method":"GET","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/api/version","name":"request"}}', True),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"INFO","message":"response","latency":"0","status":200,"target":"windmill_api::tracing_init","span":{"method":"GET","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/api/w/main/jobs/list","name":"request"}}', False),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"INFO","message":"response","latency":"0","status":500,"target":"windmill_api::tracing_init","span":{"method":"GET","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/","name":"request"}}', False),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"INFO","message":"response","latency":"0","status":200,"target":"windmill_api::tracing_init","span":{"method":"POST","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/api/version","name":"request"}}', False),
    ({"namespace": "windmill", "container": "windmill-app"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"WARN","message":"response","latency":"0","status":200,"target":"windmill_api::tracing_init","span":{"method":"GET","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/","name":"request"}}', False),
    ({"namespace": "windmill", "container": "windmill-worker"}, '{"timestamp":"2026-12-11T18:06:17.421526Z","level":"INFO","message":"response","latency":"0","status":200,"target":"windmill_api::tracing_init","span":{"method":"GET","traceId":"6a7f6578-f5ee-4d9c-b118-70d37c59a51b","uri":"/","name":"request"}}', False),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=info msg="started call" grpc.method=GenerateManifest system=grpc', True),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=info msg="finished call" grpc.code=OK grpc.method=GenerateManifest', True),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=info msg="finished call" grpc.code=OK', True),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=info msg="finished call" grpc.code=Unknown error="rpc error"', False),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=info msg="finished call" grpc.code=OKAY', False),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=error msg="finished call" grpc.code=OK', False),
    ({"namespace": "argocd", "container": "repo-server"}, 'time="2026-12-09T10:00:00Z" level=warning msg="started call"', False),
    ({"namespace": "argocd", "container": "application-controller"}, 'level=info msg="started call"', False),
    ({"unit": "serial-getty@ttyS0.service"}, "-: failed to get terminal attributes: Input/output error", True),
    ({"unit": "serial-getty@ttyS0.service"}, "could not get terminal name: -22", True),
    ({"unit": "serial-getty@ttyS0.service"}, "something else failed", False),
    ({"unit": "init.scope"}, "serial-getty@ttyS0.service: Scheduled restart job, restart counter is at 8123.", True),
    ({"unit": "init.scope"}, "Started serial-getty@ttyS0.service - Serial Getty on ttyS0.", True),
    ({"unit": "init.scope"}, "serial-getty@ttyS0.service: Deactivated successfully.", True),
    ({"unit": "init.scope"}, "serial-getty@ttyS0.service: Failed with result 'exit-code'.", False),
    ({"unit": "init.scope"}, "serial-getty@tty1.service: Deactivated successfully.", False),
    ({"unit": "init.scope"}, "Started ssh.service - OpenBSD Secure Shell server.", False),
]


def selector_matches(selector, labels, line):
    """LogQL's stream selector (equality matchers only) and its line filters |=, !=, |~, !~ (RE2 as Python re)."""
    stream, filters = re.fullmatch(r"\{([^}]*)\}(.*)", selector).groups()
    matchers = re.findall(r'(\w+)="((?:\\.|[^"\\])*)"', stream)
    assert matchers and "=~" not in stream and "!=" not in stream, selector
    if any(labels.get(name) != json.loads(f'"{value}"') for name, value in matchers):
        return False
    tests = {"|=": lambda v: v in line, "!=": lambda v: v not in line,
             "|~": lambda v: re.search(v, line) is not None, "!~": lambda v: re.search(v, line) is None}
    one = r'\s*(\|=|!=|\|~|!~)\s*"((?:\\.|[^"\\])*)"'
    assert re.fullmatch(rf"(?:{one})*\s*", filters), f"{selector}: only line filters this model knows"
    parsed = re.findall(one, filters)
    return all(tests[op](json.loads(f'"{value}"')) for op, value in parsed)


def check_collection_drops():
    """#319: the noise dropped before the redaction, in the k3s collector's pod logs and the agents' journals."""
    cluster = (OBS / "cluster.alloy").read_text()
    pods = cluster.split('loki.process "pods_noise" {')[1].split("\n}\n")[0]
    assert 'loki.source.kubernetes "pods" {\n\ttargets    = discovery.relabel.pod_logs.output\n\tforward_to = [loki.process.pods_noise.receiver]' in cluster
    assert "forward_to = [loki.relabel.pods.receiver]" in pods, "then the relabelling, then the redaction"
    template = (ROLE / "templates/config.alloy.j2").read_text()
    journal = template.split("{% if not alloy_agent_workstation | bool %}\nloki.relabel")[1].split("{% else %}")[0]
    journal = journal.split('loki.process "journal" {')[1].split("\n}\n")[0]
    selectors = []
    for text in (pods, journal):
        for body in re.findall(r"stage\.match \{\n(.*?)\n\s*\}", text, re.S):
            fields = dict(re.findall(rf"(\w+)\s*=\s*{STRING}", body))
            assert alloy_string(fields["action"]) == "drop" and fields.get("drop_counter_reason"), body
            selectors.append(alloy_string(fields["selector"]))
    assert len(selectors) == 7, selectors
    for selector in selectors[:5]:
        assert 'namespace="' in selector and 'container="' in selector, f"{selector}: one namespace and container"
    for labels, line, dropped in NOISE:
        assert any(selector_matches(s, labels, line) for s in selectors) == dropped, f"{labels} {line!r}: {'not ' if dropped else ''}dropped"


def main():
    check_alloy_blocks()
    check_collection_drops()
    dashboard = check_dashboard() is not False
    compiled = load()
    check_re2_assumptions()
    check_samples(compiled)
    check_every_stage_needed(compiled)
    check_json_stays_json(compiled)
    check_fingerprint()
    check_cluster_wiring()
    rendered = check_agent_wiring() is not False
    check_partial_lines()
    print(f"PASS: {len(compiled)} redaction stages read from redaction.alloy (RE2, one group each); {len(SAMPLES)} sample lines of "
          "every stream lose every secret and keep their diagnostics; every stage needed; pods and journals reach Loki only through them; "
          f"the collection drops (#319) remove {sum(d for _, _, d in NOISE)} noise lines of {len(NOISE)} and keep the rest"
          + ("" if rendered else "; agent render SKIPPED (no .venv/bin/ansible-playbook)")
          + ("; access dashboard checked" if dashboard else "; no access dashboard yet (first delivery)"))


if __name__ == "__main__":
    sys.exit(main())
