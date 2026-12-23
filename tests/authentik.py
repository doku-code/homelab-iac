#!/usr/bin/env python3
"""Authentik (M014, ADR-017): render the pinned official chart with our values, check the route, the database
entry, the blueprints and that every application signing in through Authentik is wired on both sides.

No cluster or Authentik access.
"""
import importlib.util
import configparser
import re
import subprocess
import tempfile
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import assert_protected_vm  # noqa: E402

DIR = ROOT / "services/authentik"
ROLE = ROOT / "ansible/roles/authentik"
HOST = "auth.doku-lab.net"
ISSUER = f"https://{HOST}/application/o"
DEFAULTS = {"Default - Provider authorization flow (implicit consent)", "Default - Provider invalidation flow",
            "System - OAuth2 Provider - Scopes"}


class Tag:
    """A blueprint tag (!Env, !Find, !KeyOf): kept as name and value so the test can inspect it."""

    def __init__(self, name, value):
        self.name, self.value = name, value

    def __eq__(self, other):
        return isinstance(other, Tag) and (self.name, self.value) == (other.name, other.value)

    def __repr__(self):
        return f"!{self.name} {self.value}"


class BlueprintLoader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return Tag(suffix, loader.construct_scalar(node))
    return Tag(suffix, loader.construct_sequence(node, deep=True))


BlueprintLoader.add_multi_constructor("!", _tag)


def make_var(name):
    match = re.search(rf"^{name} := (.+)$", (ROOT / "Makefile").read_text(), re.M)
    assert match, name
    return match.group(1).strip()


def recipe(target):
    return re.search(rf"^{target}:.*?(?=^\S)", (ROOT / "Makefile").read_text() + "\nend:\n", re.M | re.S).group(0)


def render(name):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.filters["dictsort"] = lambda value: sorted(value.items())
    values = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values.update({"authentik_secret_names": ["AUTHENTIK_SECRET_KEY", "LDAP_OUTPOST_TOKEN", "SSO_GRAFANA_CLIENT_SECRET"], "authentik_database_password": "d" * 40,
                   "lookup": lambda plugin, name: f"<{name}>", "ansible_facts": {"default_ipv4": {"interface": "eth0"}}})
    return env.from_string((ROLE / "templates" / name).read_text()).render(**values)


def role():
    """Authentik on its own VM: pinned release, no Docker socket, shared PostgreSQL over TLS, every secret from the environment."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert re.fullmatch(r"\d{4}\.\d+\.\d+", defaults["authentik_version"]), "pinned release"
    settings = defaults["authentik_settings"]
    assert settings["AUTHENTIK_POSTGRESQL__HOST"] == "192.168.0.60" and settings["AUTHENTIK_POSTGRESQL__SSLMODE"] == "require"
    assert settings["AUTHENTIK_DISABLE_UPDATE_CHECK"] == "true" and settings["AUTHENTIK_AVATARS"] == "initials", "nothing calls out of the LAN"
    assert not [n for n in settings if re.search(r"PASSWORD|SECRET|TOKEN|KEY", n)], "no secret among the plain values"
    assert "lookup('ansible.builtin.env', 'PG_APP_AUTHENTIK_PASSWORD')" in defaults["authentik_database_password"]
    assert defaults["authentik_clients"] == "", "the list of clients has one home: the Makefile"
    project = yaml.safe_load(render("compose.yml.j2"))
    assert set(project["services"]) == {"server", "worker", "ldap"}, "no bundled database"
    for name, service in project["services"].items():
        assert "docker.sock" not in str(service), f"{name}: Authentik gets no rights over the VM's containers"
        assert service["restart"] == "unless-stopped", name
        if name == "ldap":
            continue
        assert service["image"] == f"ghcr.io/goauthentik/server:{defaults['authentik_version']}" and service["command"] == name
        assert service["env_file"] == "authentik.env"
    assert project["services"]["server"]["ports"] == ["9000:9000"] and "ports" not in project["services"]["worker"]
    assert project["services"]["worker"]["volumes"] == ["./blueprints:/blueprints/mounted/cm-authentik-blueprints:ro", "./ldap-tls:/ldap-tls:ro"], \
        "the blueprints sit where the chart mounted them: same blueprint instances after the move; the LDAPS key pair read-only"
    # The LDAP outpost: the same release, deployed here (no service connection), LDAPS only, on one port number.
    ldap = project["services"]["ldap"]
    assert ldap["image"] == f"ghcr.io/goauthentik/ldap:{defaults['authentik_version']}" and ldap["env_file"] == "ldap.env"
    assert ldap["ports"] == [f"{defaults['authentik_ldap_port']}:6636"] == ["6636:6636"], "LDAPS only: the plain port 3389 is not published"
    assert "volumes" not in ldap and "command" not in ldap and "healthcheck" not in ldap, "the image's own health check: no bind"
    outpost_environment = render("ldap.env.j2")
    assert outpost_environment.splitlines()[1:] == ["AUTHENTIK_HOST=http://server:9000", "AUTHENTIK_INSECURE=false",
                                                    "AUTHENTIK_TOKEN=<LDAP_OUTPOST_TOKEN>"], "the server inside the project, the token from the store"
    environment = render("authentik.env.j2")
    assert "AUTHENTIK_POSTGRESQL__PASSWORD=" + "d" * 40 in environment and "AUTHENTIK_SECRET_KEY=<AUTHENTIK_SECRET_KEY>" in environment
    assert "SSO_GRAFANA_CLIENT_SECRET=<SSO_GRAFANA_CLIENT_SECRET>" in environment and "AUTHENTIK_POSTGRESQL__HOST=192.168.0.60" in environment
    assert "LDAP_OUTPOST_TOKEN=<LDAP_OUTPOST_TOKEN>" in environment, "the worker writes the token's key from the same value"
    names = defaults["authentik_secret_names"]
    assert all(f"'{n}'" in names for n in make_var("AUTHENTIK_LDAP_SECRETS").split()), "the role writes the LDAP secrets the Makefile checks"
    firewall = render("firewall.nft.j2")
    assert "flush ruleset" not in firewall and "delete table inet homelab" in firewall, "Docker's own rules stay"
    assert "policy drop;" in firewall and "ip saddr 192.168.0.0/24 tcp dport 22 accept" in firewall
    forward = [line.strip() for line in firewall[firewall.index("chain forward"):].splitlines() if line.strip().startswith("iifname")]
    assert forward == ['iifname "eth0" ct state new tcp dport 6636 ip saddr != { 192.168.0.40/29, 192.168.0.48/31 } drop',
                       'iifname "eth0" ct state new tcp dport 6636 accept',
                       'iifname "eth0" ct state new ip saddr != { 192.168.0.72, 192.168.0.73, 192.168.0.40/29, 192.168.0.39, 192.168.0.30 } drop'], \
        "LDAPS from the k3s nodes only; the HTTP port for the edge pair, the k3s servers and the workstation"
    assert defaults["authentik_ldap_clients"] == yaml.safe_load((ROOT / "ansible/vars/storage.yml").read_text())["nfs_server_clients"], \
        "the k3s nodes, as the other services name them"
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    for name in ("Check the inputs", "Check that every secret is in the environment and fits an environment file", "Write Authentik's settings and keys",
                 "Write the LDAP outpost's settings and token"):
        assert tasks[name].get("no_log") is True, name
    assert tasks["Write Authentik's settings and keys"]["ansible.builtin.template"]["mode"] == "0600"
    assert tasks["Write the LDAP outpost's settings and token"]["ansible.builtin.template"]["mode"] == "0600"
    # The key pair: made on the VM once (never replaced by a run), the key readable by the containers' user only,
    # the certificate copied to the workstation for make openproject-secrets; it names the address OpenProject uses.
    generate = tasks["Generate the LDAPS key pair"]["ansible.builtin.command"]
    assert generate["creates"].endswith("/ldap-tls/tls.crt") and "-nodes" in generate["argv"] and "rsa:" not in str(generate["argv"])
    assert "subjectAltName=IP:{{ authentik_ldap_address }}" in generate["argv"]
    # A first --check on a fresh VM: no chdir into the directory that does not exist yet, and the tasks that need the
    # files wait for them.
    assert "chdir" not in generate and all(a.startswith("{{ authentik_directory }}/") for a in generate["argv"] if a.endswith((".key", ".crt")))
    assert tasks["Look for the LDAPS key pair"]["register"] == "authentik_ldap_keypair"
    assert tasks["Generate the LDAPS key pair"]["when"] == "not authentik_ldap_keypair.stat.exists"
    for name in ("Keep the LDAPS key readable by the containers' user only", "Copy the LDAPS certificate to the workstation"):
        assert tasks[name]["when"] == "authentik_ldap_keypair.stat.exists or not ansible_check_mode", name
    modes = tasks["Keep the LDAPS key readable by the containers' user only"]["loop"]
    assert {m["name"]: m["mode"] for m in modes} == {"tls.key": "0400", "tls.crt": "0444"}
    assert tasks["Create the directory of the LDAPS key pair"]["ansible.builtin.file"]["mode"] == "0500"
    fetch = tasks["Copy the LDAPS certificate to the workstation"]["ansible.builtin.fetch"]
    assert fetch["src"].endswith("/ldap-tls/tls.crt") and fetch["flat"] is True, "the certificate only: the key never leaves the VM"
    assert defaults["authentik_ldap_certificate_copy"].endswith("/.local/authentik/openproject-ldap.crt")
    assert re.search(r"^OPENPROJECT_LDAP_CERTIFICATE \?= \.local/authentik/openproject-ldap\.crt$", (ROOT / "Makefile").read_text(), re.M)
    assert "ansible_facts.default_ipv4.address == authentik_ldap_address" in tasks["Check that the VM has the address the LDAPS certificate names"]["ansible.builtin.assert"]["that"]
    assert "services/authentik/blueprints/" in tasks["Copy the blueprints"]["ansible.builtin.copy"]["src"]
    assert "Remove a blueprint that left Git" in tasks, "the VM holds exactly the blueprints of the checkout"
    patroni = yaml.safe_load((ROOT / "ansible/roles/patroni_postgresql/defaults/main.yml").read_text())
    assert "192.168.0.54/31" in patroni["patroni_clients"]
    assert not (DIR / "values.yaml").exists() and not (DIR / "kustomization.yaml").exists(), "one deployment of Authentik, not two"


def access_database_and_make():
    docs = [d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d]
    assert {d["kind"] for d in docs} == {"Namespace", "Middleware", "Service", "EndpointSlice", "IngressRoute"}
    # Inside the cluster the old name of the Service now leads to the VM.
    (service,) = [d for d in docs if d["kind"] == "Service"]
    (endpoints,) = [d for d in docs if d["kind"] == "EndpointSlice"]
    assert service["metadata"]["name"] == "authentik-server" and "selector" not in service["spec"] and service["spec"]["ports"][0]["port"] == 80
    assert endpoints["metadata"]["labels"] == {"kubernetes.io/service-name": "authentik-server"}
    assert endpoints["endpoints"] == [{"addresses": ["192.168.0.54"]}] and endpoints["ports"][0]["port"] == 9000
    assert endpoints["ports"][0]["name"] == service["spec"]["ports"][0]["name"]
    (allow,) = [d for d in docs if d["kind"] == "Middleware"]
    assert allow["spec"]["ipAllowList"]["sourceRange"] == ["192.168.0.0/24", "10.42.0.0/16"], "the LAN, and the pods of the node that holds the shared address"
    # The name itself is served by the edge pair, for the LAN only.
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites[HOST] == "192.168.0.21"
    site = next(s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"] if s["name"] == "auth")
    assert site == {"name": "auth", "backend": "http://192.168.0.54:9000", "lan_only": True}
    application = yaml.safe_load((ROOT / "services/argocd/apps/authentik.yaml").read_text())
    assert application["spec"]["sources"] == [{"repoURL": "https://git.doku-lab.net/Homelab/homelab-iac.git", "targetRevision": "main",
                                               "path": "services/authentik", "directory": {"include": "access.yaml"}}], "no chart in the cluster any more"
    apps = {a["name"] for a in yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]}
    assert "authentik" in apps
    deploy = recipe("authentik-deploy")
    assert 'test "$(AUTHENTIK_DEPLOY_APPROVED)" = yes' in deploy and "kubectl" not in deploy, "nothing of the deployment needs the cluster"
    assert """-e 'authentik_clients="$(AUTHENTIK_CLIENTS)"'""" in deploy and "status --apply" in deploy
    assert "PG_APP_AUTHENTIK_PASSWORD" in deploy and "$(AUTHENTIK_SECRET_INPUTS)" in deploy, "a missing value is named before Ansible starts"
    assert 'test "$(AUTHENTIK_SECRETS_APPROVED)" = yes' in recipe("authentik-secrets")
    for target, variable in (("authentik-plan", "AUTHENTIK_ALLOCATION_REVIEWED"), ("authentik-apply", "AUTHENTIK_APPLY_APPROVED")):
        refused = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True)
        assert refused.returncode != 0 and variable in refused.stderr, target


def blueprints():
    """The role copies the whole directory; every application has a confidential client whose secret comes from the
    environment, exact https redirect addresses on our domain, and is open to named groups only."""
    files = sorted(DIR.glob("blueprints/*.yaml"))
    assert len(files) >= 13 and sorted(DIR.glob("blueprints/*")) == files, "nothing but blueprints in the directory the VM receives"
    clients, forward = set(make_var("AUTHENTIK_CLIENTS").split()), set(make_var("AUTHENTIK_FORWARD_AUTH").split())
    declared, protected, directory, names = set(), set(), set(), set()
    for file in files:
        text = file.read_text()
        assert not re.search(r"client_secret: (?!!Env SSO_[A-Z]+_CLIENT_SECRET$).*$", text, re.M), f"{file.name}: a client secret in Git"
        blueprint = yaml.load(text, Loader=BlueprintLoader)
        assert blueprint["version"] == 1 and blueprint["metadata"]["name"].startswith("Homelab - "), file.name
        assert blueprint["metadata"]["name"] not in names, "blueprint names are unique"
        names.add(blueprint["metadata"]["name"])
        entries = blueprint["entries"]
        assert not [e for e in entries if e.get("state") == "absent"], f"{file.name}: blueprints never delete"
        providers = [e for e in entries if e["model"] in ("authentik_providers_oauth2.oauth2provider", "authentik_providers_proxy.proxyprovider",
                                                          "authentik_providers_ldap.ldapprovider")]
        applications = [e for e in entries if e["model"] == "authentik_core.application"]
        if not applications:
            continue
        required = {e["attrs"]["identifiers"]["name"] for e in entries if e["model"] == "authentik_blueprints.metaapplyblueprint" and e["attrs"]["required"]}
        (provider,), (application,) = providers, applications
        if provider["model"] == "authentik_providers_ldap.ldapprovider":
            assert "Default - Provider invalidation flow" in required, f"{file.name}: must wait for Authentik's defaults"
        else:
            assert DEFAULTS <= required, f"{file.name}: must wait for Authentik's defaults"
        slug = application["identifiers"]["slug"]
        assert file.name == f"homelab-{slug}.yaml" and provider["identifiers"] == {"name": slug}
        attrs = provider["attrs"]
        assert application["attrs"]["provider"] == Tag("KeyOf", provider["id"])
        bindings = [e for e in entries if e["model"] == "authentik_policies.policybinding"]
        assert bindings and all(b["identifiers"]["target"] == Tag("KeyOf", application["id"]) and b["identifiers"]["group"].name == "KeyOf"
                                for b in bindings), f"{slug}: open to named groups only"
        if provider["model"] == "authentik_providers_ldap.ldapprovider":
            assert slug in LDAP_SIGN_IN, f"{slug}: an LDAP application is listed (and checked) in LDAP_SIGN_IN"
            directory.add(slug)
            continue
        if provider["model"] == "authentik_providers_proxy.proxyprovider":
            # Forward authentication: one name of our domain, checked by Traefik; no secret shared with the application.
            assert attrs["mode"] == "forward_single" and re.fullmatch(r"https://[a-z0-9-]+\.doku-lab\.net", attrs["external_host"]), slug
            assert "client_secret" not in attrs and "internal_host" not in attrs
            protected.add(slug.upper())
            continue
        assert attrs["client_type"] == "confidential" and attrs["client_id"] == slug
        assert attrs["client_secret"] == Tag("Env", f"SSO_{slug.upper()}_CLIENT_SECRET")
        assert attrs["signing_key"].name == "Find", "tokens are signed with a key pair, which every client can verify"
        assert attrs["grant_types"] == ["authorization_code", "refresh_token"], "no grant is allowed unless listed (2026.5+)"
        assert attrs["redirect_uris"], slug
        # Proxmox sends the browser's own address without a path: its five names and its five node addresses
        # (pve-compute joined the cluster on 2026-11-24; the realm is cluster-wide, so its name must be allowed too).
        allowed = {"proxmox": r"https://(pve-(management|core|infra|lab|compute)\.doku-lab\.net|192\.168\.0\.1[01246]:8006)",
                   "pbs": r"https://(pbs\.doku-lab\.net|192\.168\.0\.15:8007)"}.get(
            slug, rf"https://{slug}\.doku-lab\.net/[\w/.-]*")
        # The wiki generates the identifier in its callback address: one anchored pattern, this host and path only.
        patterns = {"wiki": r"^https://wiki\.doku-lab\.net/_api/auth/[0-9a-f-]{36}/callback$"}
        for redirect in attrs["redirect_uris"]:
            if redirect["matching_mode"] == "regex":
                assert redirect["url"] == patterns.get(slug), redirect
                continue
            assert redirect["matching_mode"] == "strict" and re.fullmatch(allowed, redirect["url"]), redirect
        declared.add(slug.upper())
    assert declared == clients, f"AUTHENTIK_CLIENTS in the Makefile and the blueprints disagree: {declared ^ clients}"
    assert protected == forward, f"AUTHENTIK_FORWARD_AUTH in the Makefile and the blueprints disagree: {protected ^ forward}"
    assert directory == set(LDAP_SIGN_IN), f"LDAP_SIGN_IN and the blueprints disagree: {directory ^ set(LDAP_SIGN_IN)}"
    # The embedded outpost serves exactly the forward-authentication providers, after their blueprints.
    outpost = yaml.load((DIR / "blueprints/homelab-outpost.yaml").read_text(), Loader=BlueprintLoader)
    (entry,) = [e for e in outpost["entries"] if e["model"] == "authentik_outposts.outpost"]
    assert entry["identifiers"] == {"managed": "goauthentik.io/outposts/embedded"} and set(entry["attrs"]) == {"providers"}, "no Kubernetes connection, no other setting"
    served = {p.value[1][1].upper() for p in entry["attrs"]["providers"]}
    assert all(p.name == "Find" and p.value[0] == "authentik_providers_proxy.proxyprovider" for p in entry["attrs"]["providers"]) and served == forward
    waits = {e["attrs"]["identifiers"]["name"] for e in outpost["entries"] if e["model"] == "authentik_blueprints.metaapplyblueprint" and e["attrs"]["required"]}
    assert waits == {n for n in names if n.split(" - ")[1].upper() in forward}, "the outpost waits for the blueprint of each provider it serves"
    access = yaml.load((DIR / "blueprints/homelab-access.yaml").read_text(), Loader=BlueprintLoader)
    groups = [e for e in access["entries"] if e["model"] == "authentik_core.group"]
    assert [g["identifiers"]["name"] for g in groups] == ["homelab-admins"] and groups[0]["attrs"]["is_superuser"] is False
    users = [e for e in access["entries"] if e["model"] == "authentik_core.user"]
    assert [u["identifiers"] for u in users] == [{"username": "akadmin"}], "people are managed in Authentik, not in Git"
    assert "password" not in str(users[0]["attrs"])


def clients():
    """Each application of AUTHENTIK_CLIENTS is configured on its own side with the same client name and the
    addresses of its own provider, reads its client secret from a Secret or the environment, and keeps a local
    administrator. A new client must be added here: that is the reminder to wire both sides."""
    make = (ROOT / "Makefile").read_text()

    argocd = yaml.safe_load((ROOT / "services/argocd/values.yaml").read_text())["configs"]
    oidc = yaml.safe_load(argocd["cm"]["oidc.config"])
    assert oidc["issuer"] == f"{ISSUER}/argocd/" and oidc["clientID"] == "argocd" and oidc["clientSecret"] == "$argocd-sso:clientSecret"
    assert "groups" not in oidc["requestedScopes"], "Authentik sends the groups with the profile scope"
    assert argocd["rbac"]["policy.default"] == "" and argocd["rbac"]["policy.csv"].strip() == "g, homelab-admins, role:admin"
    assert "admin.enabled" not in argocd["cm"], "the local administrator stays"
    deploy = recipe("argocd-deploy")
    assert "argocd-sso" in deploy and "app.kubernetes.io/part-of=argocd" in deploy and "SSO_ARGOCD_CLIENT_SECRET" in deploy

    # Grafana runs on the observability VM (ansible/roles/observability): its settings file, and the secret in a root-only file.
    vm_role = ROOT / "ansible/roles/observability"
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    rendered = env.from_string((vm_role / "templates/grafana.ini.j2").read_text()).render(**yaml.safe_load((vm_role / "defaults/main.yml").read_text()))
    grafana = configparser.RawConfigParser()
    grafana.read_string(rendered)
    oauth = grafana["auth.generic_oauth"]
    assert oauth["enabled"] == "true" and oauth["client_id"] == "grafana" and "client_secret" not in oauth
    assert (oauth["auth_url"], oauth["token_url"], oauth["api_url"]) == (f"{ISSUER}/authorize/", f"{ISSUER}/token/", f"{ISSUER}/userinfo/")
    assert oauth["role_attribute_path"] == "contains(groups[*], 'homelab-admins') && 'GrafanaAdmin'" and oauth["role_attribute_strict"] == "true"
    assert "oauth_auto_login" not in oauth and "disable_login_form" not in grafana["auth"], "the login form stays"
    passwords = next(t for t in yaml.safe_load((vm_role / "tasks/main.yml").read_text()) if t["name"] == "Write Grafana's passwords")
    assert "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET={{ observability_grafana_client_secret }}" in passwords["ansible.builtin.copy"]["content"]
    assert "SSO_GRAFANA_CLIENT_SECRET" in recipe("observability-configure") or "OBSERVABILITY_VM_SECRETS" in recipe("observability-configure")

    netbox = yaml.safe_load((ROOT / "services/netbox/values.yaml").read_text())
    assert netbox["remoteAuth"] == {"enabled": True, "backends": ["social_core.backends.open_id_connect.OpenIdConnectAuth"]}
    settings = netbox["extraConfig"][0]["values"]
    assert settings["SOCIAL_AUTH_OIDC_OIDC_ENDPOINT"] == f"{ISSUER}/netbox/" and settings["SOCIAL_AUTH_OIDC_KEY"] == "netbox"
    assert "SOCIAL_AUTH_OIDC_SECRET" not in str(netbox) and settings["SOCIAL_AUTH_PIPELINE"][-1] == "netbox.sso_pipeline.set_superuser"
    assert netbox["extraConfig"][1] == {"secret": {"secretName": "netbox-sso", "optional": True}}, "NetBox starts without single sign-on"
    assert "netbox-sso" in recipe("netbox-deploy") and "SOCIAL_AUTH_OIDC_SECRET" in recipe("netbox-deploy")

    spec = importlib.util.spec_from_file_location("windmill_admin", ROOT / "scripts/windmill-admin.py")
    windmill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(windmill)
    client = windmill.sso_client("synthetic")
    assert client["id"] == "windmill" and client["secret"] == "synthetic" and client["pkce"] is True
    assert client["login_config"]["token_url"] == f"{ISSUER}/token/" and "email" in client["login_config"]["scopes"]
    assert 'test "$(WINDMILL_SSO_APPROVED)" = yes' in recipe("windmill-sso")

    # Proxmox: one realm for the cluster, written over SSH; the secret travels on standard input, people and
    # groups come from Authentik, only homelab-admins gets rights, and nothing existing is changed.
    proxmox = recipe("proxmox-sso")
    settings = make_var("PROXMOX_SSO_SETTINGS")
    assert 'test "$(PROXMOX_SSO_APPROVED)" = yes' in proxmox and make_var("PROXMOX_SSO_ISSUER") == f"{ISSUER}/proxmox/"
    assert "--client-id proxmox" in settings and "--groups-claim groups" in settings and "--autocreate 1" in settings
    assert "--default" not in settings + proxmox, "the sign-in page keeps its default realm"
    assert "SSO_PROXMOX_CLIENT_SECRET" in proxmox and "IFS= read -r key" in proxmox and "--username-claim preferred_username" in proxmox
    assert proxmox.count("acl modify") == 1 and "--groups $(PROXMOX_SSO_GROUP) --roles Administrator" in proxmox
    assert make_var("PROXMOX_SSO_GROUP") == "homelab-admins-$(PROXMOX_SSO_REALM)"
    assert not re.search(r"pveum (user|realm) (delete|del)|passwd|root@pam", proxmox), "root@pam and the other accounts are untouched"

    # The wiki: configured through its API by scripts/wiki-admin.py, secret from the environment, local sign-in kept.
    spec = importlib.util.spec_from_file_location("wiki_admin", ROOT / "scripts/wiki-admin.py")
    wiki = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wiki)
    config = wiki.sso_config("synthetic")
    assert config["clientId"] == "wiki" and config["clientSecret"] == "synthetic" and config["issuer"] == f"{ISSUER}/wiki/"
    assert config["useDiscovery"] is True and "email" in config["scopes"]
    assert 'test "$(WIKI_CONFIGURE_APPROVED)" = yes' in recipe("wiki-configure")

    # Headlamp: its client comes from a Secret written by the deployment target; the API servers accept the
    # same issuer and client, and rights are a binding of the prefixed group (tests/headlamp.py renders the chart).
    headlamp = yaml.safe_load((ROOT / "services/headlamp/values.yaml").read_text())["config"]["oidc"]
    assert headlamp["secret"] == {"create": False} and headlamp["externalSecret"] == {"enabled": True, "name": "headlamp-oidc", "hasScopes": True}
    assert make_var("HEADLAMP_OIDC_ISSUER") == f"{ISSUER}/headlamp/"
    k3s = yaml.safe_load((ROOT / "ansible/roles/k3s/defaults/main.yml").read_text())
    assert (k3s["k3s_oidc_issuer"], k3s["k3s_oidc_client_id"]) == (f"{ISSUER}/headlamp/", "headlamp")
    bound = [d for d in yaml.safe_load_all((ROOT / "services/headlamp/access.yaml").read_text())
             if d["kind"] == "ClusterRoleBinding" and d["subjects"][0]["kind"] == "Group"]
    assert [b["subjects"][0]["name"] for b in bound] == [k3s["k3s_oidc_prefix"] + "homelab-admins"]
    assert "headlamp-admin-token" in (ROOT / "services/headlamp/access.yaml").read_text(), "the token login stays"

    # Proxmox Backup Server (TASK-066): realm written by the role pbs through its helper, the secret from the
    # environment, the username from preferred_username; root@pam stays, and no group claim exists to grant rights.
    pbs_role = ROOT / "ansible/roles/pbs"
    pbs = yaml.safe_load((pbs_role / "defaults/main.yml").read_text())
    assert pbs["pbs_oidc"]["issuer-url"] == f"{ISSUER}/pbs/" and pbs["pbs_oidc"]["client-id"] == "pbs"
    assert pbs["pbs_oidc"]["username-claim"] == "preferred_username" and "default" not in pbs["pbs_oidc"], "the sign-in page keeps its default realm"
    assert pbs["pbs_oidc_client_key"] == "{{ lookup('ansible.builtin.env', 'SSO_PBS_CLIENT_SECRET') }}"
    pbs_tasks = {t["name"]: t for t in yaml.safe_load((pbs_role / "tasks/main.yml").read_text())}
    assert pbs_tasks["Make the configuration match"]["no_log"] is True
    assert pbs_tasks["Make the configuration match"]["environment"] == {"PBS_OIDC_CLIENT_KEY": "{{ pbs_oidc_client_key }}"}
    assert "SSO_PBS_CLIENT_SECRET" in recipe("pbs-configure") and "@pam" not in (pbs_role / "templates/identities.yml.j2").read_text()

    # Penpot (#683): the chart's OIDC provider with Authentik's issuer, the client from the Secret penpot-oidc that
    # make penpot-secrets writes from the environment (client id penpot, secret SSO_PENPOT_CLIENT_SECRET); no role
    # check of Penpot's own (the blueprint's group binding decides); password sign-in stays for the local administrator.
    penpot = yaml.safe_load((ROOT / "services/penpot/values.yaml").read_text())["config"]
    oidc = penpot["providers"]["oidc"]
    assert oidc["enabled"] is True and oidc["baseURI"] == f"{ISSUER}/penpot/" and oidc["roles"] == "" and oidc["rolesAttribute"] == ""
    assert penpot["providers"]["existingSecret"] == "penpot-oidc" and penpot["providers"]["secretKeys"] == {
        "oidcClientIDKey": "client-id", "oidcClientSecretKey": "client-secret"}
    flags = penpot["flags"].split()
    assert {"enable-login-with-oidc", "enable-oidc-registration", "enable-login-with-password", "disable-registration"} <= set(flags), flags
    secrets = recipe("penpot-secrets")
    assert "SSO_PENPOT_CLIENT_SECRET" in secrets and "client-id=penpot" in secrets and "penpot-oidc" in secrets

    checked = {"ARGOCD", "GRAFANA", "HEADLAMP", "NETBOX", "PBS", "PENPOT", "PROXMOX", "WIKI", "WINDMILL"}
    assert set(make_var("AUTHENTIK_CLIENTS").split()) == checked, "add the new client's own side to this test"


def edge_forward_auth(name, host):
    """A forward-authentication name served by the edge proxy pair (`authentik: true` in ansible/vars/edge.yml): every
    router of the name asks Authentik's outpost on the VM, sending it the session cookie only (a request's own
    Authorization header, Garage's administrator token, never leaves for Authentik), and the name's sign-in paths go to
    that outpost, from the LAN only. The cookie-only rule is the one guard: Authentik's outpost submits any Bearer header
    it receives to Authentik's token introspection (checkAuth, 2026.8.5), whatever intercept_header_auth says."""
    import edge  # tests/edge.py: the role's own rendering
    sites = yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]
    (site,) = [s for s in sites if f"{s['name']}.doku-lab.net" == host]
    assert site.get("authentik") is True and site.get("lan_only") is True, f"{name}: forward authentication at the edge, LAN only"
    outpost = yaml.safe_load((ROOT / "ansible/roles/edge_proxy/defaults/main.yml").read_text())["edge_authentik_outpost"]
    assert outpost == "http://192.168.0.54:9000", "Authentik's VM (terraform/stacks/authentik), port 9000"
    routes = yaml.safe_load(edge.render("sites.yml.j2"))["http"]
    assert routes["middlewares"]["authentik"] == {"forwardAuth": {"address": f"{outpost}/outpost.goauthentik.io/auth/traefik",
                                                                  "trustForwardHeader": False, "authRequestHeaders": ["Cookie"]}}
    mine = {k: r for k, r in routes["routers"].items() if r["rule"].startswith(f"Host(`{host}`)")}
    sign_in = mine.pop(f"{site['name']}-outpost")
    assert sign_in["rule"] == f"Host(`{host}`) && PathPrefix(`/outpost.goauthentik.io/`)" and sign_in["priority"] >= 100000
    assert "lan-only" in sign_in["middlewares"] and routes["services"][sign_in["service"]]["loadBalancer"]["servers"] == [{"url": outpost}]
    assert mine and all({"lan-only", "authentik"} <= set(r["middlewares"]) for r in mine.values()), f"{name}: every route of {host} asks Authentik"
    # Open to homelab-admins only: the blueprint binds the application to that group and to nothing else.
    entries = yaml.load((DIR / f"blueprints/homelab-{name.lower()}.yaml").read_text(), Loader=BlueprintLoader)["entries"]
    ids = {e["id"]: e for e in entries if "id" in e}
    bound = [ids[b["identifiers"]["group"].value]["identifiers"]["name"] for b in entries if b["model"] == "authentik_policies.policybinding"]
    assert bound == ["homelab-admins"], f"{name}: bound to {bound}"


def forward_auth():
    """An application of AUTHENTIK_FORWARD_AUTH puts Authentik's check on every route of its name, and the sign-in
    paths of every name of the domain reach the embedded outpost, from the LAN only; served by the cluster's Traefik,
    or by the edge pair's (edge_forward_auth)."""
    edge_names = {s["name"] for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"] if s.get("authentik")}
    assert edge_names == {"garage"}, "a new edge name behind Authentik: add it to the list in this test"
    documents = [d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d]
    (route,) = [d for d in documents if d["kind"] == "IngressRoute"]
    (outpost,) = route["spec"]["routes"]
    assert outpost["match"] == "HostRegexp(`^[a-z0-9-]+\\.doku-lab\\.net$`) && PathPrefix(`/outpost.goauthentik.io/`)"
    assert outpost["middlewares"] == [{"name": "admin-lan"}] and outpost["services"] == [{"name": "authentik-server", "port": 80}]
    assert outpost["priority"] >= 1000, "wins over the application's own routes"
    for name in make_var("AUTHENTIK_FORWARD_AUTH").split():
        if name.lower() in edge_names:
            edge_forward_auth(name, f"{name.lower()}.doku-lab.net")
            continue
        service = ROOT / "services" / name.lower()
        objects = [d for d in yaml.safe_load_all((service / "access.yaml").read_text()) if d]
        (check,) = [d for d in objects if d["kind"] == "Middleware" and "forwardAuth" in d["spec"]]
        assert check["spec"]["forwardAuth"]["address"] == "http://authentik-server.authentik.svc.cluster.local/outpost.goauthentik.io/auth/traefik"
        blueprint = yaml.load((DIR / f"blueprints/homelab-{name.lower()}.yaml").read_text(), Loader=BlueprintLoader)
        (provider,) = [e for e in blueprint["entries"] if e["model"] == "authentik_providers_proxy.proxyprovider"]
        host = provider["attrs"]["external_host"].removeprefix("https://")
        routes = [r for d in objects if d["kind"] == "IngressRoute" for r in d["spec"]["routes"] if f"Host(`{host}`)" in r["match"]]
        assert routes and all({"name": check["metadata"]["name"]} in r["middlewares"] and {"name": "admin-lan"} in r["middlewares"]
                              for r in routes), f"{name}: every route of {host} asks Authentik"


# Web services that sign in with the Authentik identity over LDAP instead of OpenID Connect (exceptions to ADR-017),
# one reason each: a blueprint with an LDAP provider, not in AUTHENTIK_CLIENTS or AUTHENTIK_FORWARD_AUTH, no forward
# authentication or OpenID Connect on their side (their API is called with tokens), and their guide records the
# exception under the heading below. The local administrator and password sign-in of local accounts are kept.
LDAP_SIGN_IN = {
    "openproject": ("docs/guides/openproject.md", "services/openproject", "OPENPROJECT_SEED_LDAP_AUTHENTIK_",
                    "OpenID Connect and SAML are Enterprise features (Professional plan) of OpenProject 18, LDAP sign-in is "
                    "not: the operator's decision of 2026-12-09"),
}
LDAP_HEADING = "## Sign-in: the Authentik identity over LDAP (exception to ADR-017)"


def exceptions():
    """The exceptions of LDAP_SIGN_IN are what they say: Authentik reaches them over LDAP only."""
    wired = set((make_var("AUTHENTIK_CLIENTS") + " " + make_var("AUTHENTIK_FORWARD_AUTH")).split())
    for name, (guide, directory, prefix, reason) in LDAP_SIGN_IN.items():
        assert reason and name.upper() not in wired and (DIR / f"blueprints/homelab-{name}.yaml").exists(), name
        assert LDAP_HEADING in (ROOT / guide).read_text(), f"{guide}: the exception is recorded"
        assert not wired_to_authentik(ROOT / directory, ignore=prefix), f"{name}: no forward authentication, no client"
        ldap_blueprint(name)


def ldap_blueprint(name):
    """The LDAP side of an application: its own bind flow (the sign-in flows of people untouched), the code-based
    second factor kept, LDAPS with a key pair from files, a bind account with the search permission and nothing else,
    two groups (people; the bind account), an outpost deployed by the role with a token from the store."""
    blueprint = yaml.load((DIR / f"blueprints/homelab-{name}.yaml").read_text(), Loader=BlueprintLoader)
    entries = blueprint["entries"]
    by_model = {}
    for entry in entries:
        by_model.setdefault(entry["model"], []).append(entry)
    ids = {e["id"]: e for e in entries if "id" in e}
    (provider,) = by_model["authentik_providers_ldap.ldapprovider"]
    attrs = provider["attrs"]
    (flow,) = by_model["authentik_flows.flow"]
    assert attrs["authorization_flow"] == Tag("KeyOf", flow["id"]) and flow["identifiers"]["slug"] == f"{name}-ldap-bind", "a bind flow of its own"
    assert flow["attrs"]["designation"] == "authentication"
    # Only an outpost may run the bind flow (FlowAuthenticationRequirement.REQUIRE_OUTPOST at 2026.8.5): in a browser
    # it would be a password-only sign-in that skips a passkey and ends in a full session.
    assert flow["attrs"]["authentication"] == "require_outpost", "the bind flow is for the outpost only"
    assert not [e for e in entries if e["model"].startswith("authentik_flows.") and "default" in str(e["identifiers"])], "no default flow is changed"
    bound = sorted((b["attrs"]["order"], ids[b["identifiers"]["stage"].value]["model"]) for b in by_model["authentik_flows.flowstagebinding"])
    assert [m for _, m in bound] == ["authentik_stages_identification.identificationstage", "authentik_stages_authenticator_validate.authenticatorvalidatestage",
                                     "authentik_stages_user_login.userloginstage"]
    assert all(b["identifiers"]["target"] == Tag("KeyOf", flow["id"]) for b in by_model["authentik_flows.flowstagebinding"])
    (identification,) = by_model["authentik_stages_identification.identificationstage"]
    assert identification["attrs"]["password_stage"] == Tag("KeyOf", by_model["authentik_stages_password.passwordstage"][0]["id"])
    assert identification["attrs"]["user_fields"] == ["username"] and identification["attrs"]["pretend_user_exists"] is True
    (second,) = by_model["authentik_stages_authenticator_validate.authenticatorvalidatestage"]
    assert second["attrs"]["device_classes"] == ["totp", "static"] and second["attrs"]["not_configured_action"] == "skip"
    assert attrs["mfa_support"] is True, "a TOTP or static code after the password and a semicolon"
    assert (attrs["bind_mode"], attrs["search_mode"]) == ("direct", "direct") and attrs["base_dn"] == "dc=ldap,dc=doku-lab,dc=net"
    (keypair,) = by_model["authentik_crypto.certificatekeypair"]
    assert attrs["certificate"] == Tag("KeyOf", keypair["id"])
    assert (keypair["attrs"]["certificate_data"], keypair["attrs"]["key_data"]) == (Tag("File", "/ldap-tls/tls.crt"), Tag("File", "/ldap-tls/tls.key"))
    groups = {g["identifiers"]["name"]: g for g in by_model["authentik_core.group"]}
    assert set(groups) == {f"{name}-users", f"{name}-ldap-bind"} and not [g for g in groups.values() if g["attrs"]["is_superuser"]]
    bindings = sorted((b["attrs"]["order"], ids[b["identifiers"]["group"].value]["identifiers"]["name"]) for b in by_model["authentik_policies.policybinding"])
    assert bindings == [(0, f"{name}-users"), (1, f"{name}-ldap-bind")], "people of one group, and the bind account"
    (account,) = by_model["authentik_core.user"]
    assert account["identifiers"] == {"username": f"{name}-ldap-bind"} and account["attrs"]["type"] == "service_account", "a service account, not a person"
    assert account["attrs"]["password"] == Tag("Env", "LDAP_OPENPROJECT_BIND_PASSWORD") and account["attrs"]["groups"] == [Tag("KeyOf", "bind_group")]
    assert account["attrs"]["permissions"] == ["authentik_providers_ldap.search_full_directory"], "search, nothing else"
    assert "superuser" not in str(account["attrs"]) and "users" not in groups[f"{name}-users"]["attrs"], "Authentik owns who is in the group"
    (outpost,) = by_model["authentik_outposts.outpost"]
    assert outpost["attrs"]["type"] == "ldap" and outpost["attrs"]["service_connection"] is None, "deployed by the role, not by Authentik"
    assert outpost["attrs"]["providers"] == [Tag("KeyOf", provider["id"])]
    (token,) = by_model["authentik_core.token"]
    assert token["identifiers"]["identifier"] == Tag("Format", ["ak-outpost-%s-api", Tag("KeyOf", outpost["id"])]), "the outpost's own token"
    assert token["attrs"]["key"] == Tag("Env", "LDAP_OUTPOST_TOKEN") and token["attrs"]["intent"] == "api" and token["attrs"]["expiring"] is False
    assert f"Outpost {outpost['identifiers']['name']} Service-Account" in str(token["attrs"]["user"].value), "the user Authentik made for the outpost"
    secrets = {t.value for e in entries for t in walk_tags(e) if t.name == "Env"}
    assert secrets == set(make_var("AUTHENTIK_LDAP_SECRETS").split()), "every value from the environment is one the deployment checks"


def walk_tags(node):
    if isinstance(node, Tag):
        yield node
        node = node.value
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from walk_tags(child)


def wired_to_authentik(directory, ignore=None):
    """Whether any parsed manifest under directory names Authentik (a key or a value: a forwardAuth address, an
    issuer, a middleware); comments are not configuration. Keys starting with `ignore` (an LDAP connection) are left out."""
    configuration = [d for p in sorted(directory.rglob("*.y*ml")) for d in yaml.safe_load_all(p.read_text()) if d]
    text = yaml.safe_dump(configuration).lower()
    if ignore:
        text = text.replace(ignore.lower(), "")
    return "authentik" in text or "auth.doku-lab.net" in text  # by product name or by its host name alone


def tools():
    """ensure-secrets never replaces a value and gives up when the store cannot be read; the admin tool only reads
    and re-applies blueprints."""
    spec = importlib.util.spec_from_file_location("ensure_secrets", ROOT / "scripts/ensure-secrets.py")
    ensure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ensure)
    calls, stored = [], []

    class Result:
        def __init__(self, returncode, stdout="", stderr=""):
            self.returncode, self.stdout, self.stderr = returncode, stdout, stderr

    def fake_run(argv, **kwargs):
        calls.append(argv)
        if "run" in argv:
            return fake_run.read
        stored.append(kwargs["input"])
        return Result(0)

    ensure.subprocess.run = fake_run
    fake_run.read = Result(0, "KEPT\n")
    ensure.main(["/demo", "KEPT", "NEW_ONE"])
    (written,) = stored
    assert re.fullmatch(r"NEW_ONE=[0-9a-f]{64}\n", written), "only the missing key is written"
    fake_run.read = Result(2, "", "secrets: phase: no secrets at /demo")
    ensure.main(["/demo", "FIRST"])
    assert stored[-1].startswith("FIRST=") and len(stored) == 2
    # --mixed (OpenProject's password rules, TASK-092): upper, lower, digit, special, and the same 256 random bits.
    ensure.main(["--mixed", "/demo", "ADMIN"])
    assert re.fullmatch(r"ADMIN=Aa1-[0-9a-f]{64}\n", stored[-1]), "a password the default rules accept"
    del stored[-1]
    fake_run.read = Result(2, "", "secrets: phase failed (exit 1); its output is withheld")
    try:
        ensure.main(["/demo", "KEPT"])
        raise AssertionError("an unreadable store must stop the generation")
    except SystemExit as stop:
        assert stop.code == 2 and len(stored) == 2, "nothing written when existing values cannot be seen"
    # The end-to-end check covers every client, prints no credential and writes nothing but its own sign-in.
    spec = importlib.util.spec_from_file_location("sso_check", ROOT / "scripts/sso-check.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    assert {name.upper() for name in check.CHECKS} == set((make_var("AUTHENTIK_CLIENTS") + " " + make_var("AUTHENTIK_FORWARD_AUTH")).split()), "one sign-in check per application"
    text = (ROOT / "scripts/sso-check.py").read_text()
    assert "print(password" not in text and '"DELETE"' not in text and '"PUT"' not in text and '"PATCH"' not in text
    browser = check.Browser()
    try:
        browser.follow("https://auth.doku-lab.net/x", lambda u: False, limit=0)
        raise AssertionError("a redirect chain must end")
    except check.Stop:
        pass
    text = (ROOT / "scripts/authentik-admin.py").read_text()
    assert '"DELETE"' not in text and "print(token" not in text
    assert set(re.findall(r'call\("(\w+)"', text)) == {"GET", "POST"} and set(re.findall(r'call\("POST", f?"([^"]+)"', text)) == {"/managed/blueprints/{blueprint['pk']}/apply/"} and text.count('call("POST"') == 2, "the only write is re-applying a blueprint"


def main():
    # The guard is the module's: headless-vm carries prevent_destroy, headless-vm-disposable does not (WP #353).
    assert_protected_vm(ROOT / "terraform/stacks/authentik", "identity", "the VM holds the identity provider")
    role()
    access_database_and_make()
    blueprints()
    clients()
    forward_auth()
    exceptions()
    with tempfile.TemporaryDirectory() as tmp:  # the check reads configuration, not comments
        Path(tmp, "a.yaml").write_text("# no forward authentication through Authentik here\nkind: Middleware\nspec: {ipAllowList: {}}\n")
        assert not wired_to_authentik(Path(tmp))
        Path(tmp, "b.yaml").write_text("spec:\n  forwardAuth: {address: 'http://authentik-server.authentik/outpost.goauthentik.io'}\n")
        assert wired_to_authentik(Path(tmp))
        Path(tmp, "b.yaml").write_text("env:\n  OIDC_ISSUER: https://auth.doku-lab.net/application/o/x/\n")
        assert wired_to_authentik(Path(tmp)), "named by its host alone"
    tools()
    print("PASS: Authentik pinned on its own VM without a Docker socket, shared PostgreSQL over TLS, firewall, LAN-only edge "
          "route, blueprints with client secrets from the environment and group-restricted applications, six "
          "applications wired on both sides with their local administrator kept, forward authentication on every route of "
          "the applications without a login; OpenProject over LDAPS through the LDAP outpost (own bind flow, two groups, "
          "search-only bind account, token and password from the store, key pair from the VM, k3s nodes only)")


if __name__ == "__main__":
    main()
