#!/usr/bin/env python3
"""Ingress certificates: render the pinned cert-manager chart and check issuer, certificate and Traefik store.

Needs `openssl`; the chart rendering needs `helm` and the chart download: without them (the merge gate's steps unit)
it prints SKIPPED and the other checks run (tests/chart_render.py). No cluster access.
"""
import re
import subprocess
from pathlib import Path

import yaml

import sys
sys.path.append(str(Path(__file__).resolve().parent))  # tests/chart_render.py
from chart_render import ChartUnavailable, template  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/ingress"


def make_var(name):
    match = re.search(rf"^{name} := (.+)$", (ROOT / "Makefile").read_text(), re.M)
    assert match, name
    return match.group(1).strip()


def main():
    version, repo = make_var("INGRESS_CERT_MANAGER_CHART"), make_var("INGRESS_CERT_MANAGER_REPO")
    assert re.fullmatch(r"v\d+\.\d+\.\d+", version), "the chart version is pinned"
    try:
        rendered([d for d in yaml.safe_load_all(template(
            ["cert-manager", "cert-manager", "--repo", repo, "--version", version, "--namespace", "cert-manager",
             "-f", str(DIR / "cert-manager.yaml")])) if d])
    except ChartUnavailable as reason:  # the issuer, certificate, store and guards below need no chart
        print(f"SKIPPED: the chart rendering ({reason}); run tests/ingress.py where helm and the chart download are")
    others()


def rendered(docs):
    deployments = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Deployment"}
    assert len(deployments) == 3, sorted(deployments)
    assert all(d["spec"]["replicas"] == 1 for d in deployments.values()), "single replicas for now"
    assert any(d["kind"] == "CustomResourceDefinition" for d in docs), "the chart installs its CRDs"
    args = deployments["cert-manager"]["spec"]["template"]["spec"]["containers"][0]["args"]
    assert "--dns01-recursive-nameservers-only" in args, "the LAN resolver rewrites doku-lab.net names"
    assert any(a.startswith("--dns01-recursive-nameservers=1.1.1.1:53") for a in args)
    assert not any(d["kind"] == "ServiceMonitor" for d in docs)


def others():
    issuer, certificate = yaml.safe_load_all((DIR / "certificates.yaml").read_text())
    acme = issuer["spec"]["acme"]
    assert issuer["kind"] == "ClusterIssuer" and acme["server"] == "https://acme-v02.api.letsencrypt.org/directory"
    (solver,) = acme["solvers"]
    assert solver["dns01"]["cloudflare"]["apiTokenSecretRef"] == {"name": "cloudflare-api-token", "key": "api-token"}
    assert solver["selector"]["dnsZones"] == ["doku-lab.net"] and "email" not in acme
    assert certificate["metadata"]["namespace"] == "kube-system", "next to Traefik's TLSStore"
    assert certificate["spec"]["dnsNames"] == ["*.doku-lab.net", "doku-lab.net"]
    assert certificate["spec"]["issuerRef"] == {"kind": "ClusterIssuer", "name": "letsencrypt"}

    store = yaml.safe_load((DIR / "tls-store.yaml").read_text())
    assert (store["metadata"]["name"], store["metadata"]["namespace"]) == ("default", "kube-system")
    assert store["spec"]["defaultCertificate"]["secretName"] == certificate["spec"]["secretName"]
    assert store["spec"]["certificates"] == [{"secretName": "ingress-default-tls"}], "sslip.io names keep their certificate"

    # The self-signed certificate the workstation trusts: a server certificate for the sslip.io names, not a CA.
    text = subprocess.run(["openssl", "x509", "-in", str(ROOT / "keys/k3s-ingress.crt"), "-noout", "-ext",
                           "subjectAltName,basicConstraints,extendedKeyUsage"], capture_output=True, text=True).stdout
    assert "DNS:*.192.168.0.40.sslip.io" in text and "CA:FALSE" in text and "TLS Web Server Authentication" in text

    # Nothing but certificates here: the names outside k3s and the public tunnel are on the edge pair (ADR-020).
    assert sorted(p.name for p in DIR.glob("*.yaml")) == ["cert-manager.yaml", "certificates.yaml", "tls-store.yaml"]
    assert "cloudflare-tunnel" not in (ROOT / "Makefile").read_text(), "the tunnel's token is not written into the cluster any more"
    for path in DIR.glob("*.yaml"):
        assert not any(d and d.get("kind") == "Secret" for d in yaml.safe_load_all(path.read_text())), path
    makefile = (ROOT / "Makefile").read_text()
    for guard in ("INGRESS_CERTS_DEPLOY_APPROVED", "INGRESS_TLS_DEPLOY_APPROVED", "--from-env-file=<(printf 'api-token=%s"):
        assert guard in makefile, guard
    print("PASS: cert-manager pinned with single replicas, DNS-01 through Cloudflare with the token from a Secret, "
          "wildcard as Traefik's default, sslip.io certificate kept, no secret in Git")


if __name__ == "__main__":
    main()
