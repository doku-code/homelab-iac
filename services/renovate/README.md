# Renovate

Renovate runs in k3s as a CronJob (TASK-054) and opens dependency update pull requests in the Forgejo
repositories listed in [`config.js`](config.js). It never merges: a person reviews and merges every pull request.
The repository behaviour (schedule, labels, limits, release age, no automerge) comes from the shared presets of
`doku-platform/renovate-config`; homelab-iac's own rules are in [`renovate.json`](../../renovate.json).

| File | What it holds |
|---|---|
| [`cronjob.yaml`](cronjob.yaml) | One run every four hours, `concurrencyPolicy: Forbid`, no retry, at most one hour, no Kubernetes token, non-root, image pinned by digest, cache on an `emptyDir` |
| [`config.js`](config.js) | Global configuration: Forgejo endpoint, bot identity, the explicit repository list, onboarding, host rules for Forgejo's PyPI and OCI registries |
| [`kustomization.yaml`](kustomization.yaml) | What the Argo CD application [`renovate`](../argocd/apps/renovate.yaml) applies |
| [`versions.py`](versions.py), [`components.json`](components.json) | The version metrics: the CronJob's last container turns Renovate's report into gauges ([Version metrics](#version-metrics)); the component list is written by `make docs-maps` |

Offline check: `make renovate-check` (`tests/renovate.py`); the version metrics: `tests/versions.py`.

## Token

The bot account `doku-renovate` (TASK-049) has one access token, kept only in the secret store at path
`/renovate` as `RENOVATE_TOKEN`. Scopes: `write:repository`, `read:user`, `write:issue`, `read:organization`,
`read:package`. `GITHUB_COM_TOKEN` at the same path is optional: a read-only github.com token that raises the
rate limit of release lookups (k3s, OpenTofu, Traefik) and fetches release notes.

`make renovate-secret RENOVATE_SECRET_APPROVED=yes` writes the Secret `renovate-token` in the namespace
`renovate` from the store; it prints only the object's name. The CronJob reads the Secret through `envFrom`,
and `config.js` passes the token to the host rules through `process.env`. Nothing secret is in Git.

First deployment: `make renovate-deploy RENOVATE_DEPLOY_APPROVED=yes` (writes the Secret, applies the Argo CD
application, waits until it is in sync). After a token rotation, run `make renovate-secret` again; the next run
uses it.

## Onboarding a repository

1. Give `doku-renovate` write access to the repository (team of its organization, or a collaborator).
2. Add the repository to `repositories` in [`config.js`](config.js) and to `REPOSITORIES` in
   `tests/renovate.py`; merge on main. Argo CD updates the ConfigMap; the next run picks it up.
3. Renovate opens an onboarding pull request with a `renovate.json` that extends
   `local>doku-platform/renovate-config#v1.3.0` (`:python-sdk#v1.3.0` for a Python SDK) (a tag: preset changes reach the repositories through a reviewed pull request). Add repository-specific rules there, or merge it as it is. Until it is
   merged, the repository gets no other pull request (`requireConfig: required`). Closing it unmerged leaves
   the repository alone.

## Running it once by hand

```sh
make renovate-run
kubectl --context doku-lab -n renovate logs -f job/<name printed above> -c renovate
kubectl --context doku-lab -n renovate logs job/<name printed above> -c versions    # after Renovate exited 0
```

`make renovate-run` (TASK-130) looks before the run: [`scripts/run-preflight.py`](../../scripts/run-preflight.py)
with the pod's memory request and its required anti-affinity read from [`cronjob.yaml`](cronjob.yaml) (1536Mi
today, never beside OpenProject's web pod). A run needs more than a gigabyte on one node; on 2026-12-08 a Job created
by hand while a k3s server was down and critical alerts were firing could not be placed well and failed. The target
refuses, and creates nothing, on a capacity alert (silenced or not: a silence hides the message, not the condition),
any other critical alert that no one silenced, a node not Ready, or no schedulable node with room that the
anti-affinity allows; then it refuses while another Renovate run is active (`concurrencyPolicy: Forbid` covers only
the CronJob's own scheduled runs, not a Job created by hand: two runs would work on the same branches at once). A Job
the CronJob created a moment earlier may not show as active yet: the window is seconds, and a second run would only
duplicate the work. There is no override: a refused run waits, or the operator decides. What the preflight reads:
[a memory-heavy run by hand](../../docs/guides/engineering-orchestration.md#a-memory-heavy-run-by-hand).

The logs are JSON (`LOG_FORMAT=json`), collected like every other pod's.

## Version metrics

One place per component for what Git deploys, what upstream offers, what is pending and what runs: the Grafana
dashboard **Software versions** (`https://grafana.doku-lab.net/d/versions`, written by
`scripts/grafana-dashboards.py`; the Renovate card of the Homepage opens it) and the alert group `software-lifecycle`
of [`alerts.yml`](../observability/alerts.yml) (TASK-131). No new service, no new credential, no registry polled:

- Renovate writes its run's report (`reportType: 'file'`, [`config.js`](config.js)) into a small `emptyDir` of its
  own (`report`, 64Mi). It is the CronJob's init container now; when it exits 0, the container `versions` (the pinned
  Python image, standard library only, read-only root, no token, no environment, no service-account token) reads the
  report and [`components.json`](components.json) and pushes about 600 series to the import API of VictoriaMetrics
  through the in-cluster name `victoria-metrics.monitoring.svc` (the VM's firewall admits the k3s nodes; the import
  API takes no credential: were one required, it would be a Secret mounted into that container alone). `versions`
  mounts only the ConfigMap and `report`, never Renovate's base directory (`work`: clones, whose Git configuration
  may hold the bot token, and the cache). Anything its script meets (a report it cannot read, a refused or cut push,
  a bug) is one JSON log line with the exception's type and exit 0, nothing pushed in part; `VersionMetricsStale`
  sees the missing push. What still fails the Job after Renovate succeeded lies outside the script: the Python image
  never pulled (the pod waits until the Job's one-hour deadline), `versions` killed for memory, the node lost. Those
  show as `RenovateRunStale` and on the Homepage card as Renovate's run; `kubectl -n renovate describe pod` says
  which container it was, and Renovate's pull requests are already done (no rerun to repair it). Memory: 20 MiB with
  the fixture report, 41 MiB with a 5 MB report, measured offline; the limit is 128Mi, and the container's last log
  line gives the real `report_bytes` and `peak_mib`.
- [`components.json`](components.json) is generated from [`coverage.yaml`](coverage.yaml) by `make docs-maps` (checked
  by `make docs-maps-check` and `tests/versions.py`): per component an id, its files and dependencies, the pin in Git,
  the chosen class, the application, a risk class (`platform-base` when a dependency is on `renovate.json`'s approval
  list, else `ordinary`) and, where the pin is the tag of an image written in a k3s manifest, that image with the kind
  of the object that holds it (`Deployment`, `CronJob`, `Helm values`, …).

| Column or state | Source | Not reported where |
|---|---|---|
| Desired (merged in Git) | the pin `coverage.yaml` locates, at the commit Argo CD synced into the ConfigMap | never |
| Latest upstream, update available | Renovate's report: the newest update it proposes after `renovate.json`'s rules, else the version it found current | Renovate looks nothing up (chosen classes, `github-token-required`) |
| Pull request open, awaiting approval, blocked | the report's branches: a pull request number; `needs-approval`; no pull request for another reason (release age, schedule, limits, error) | |
| Security | Renovate's `isVulnerabilityAlert` (OSV, PyPI only with preset v1.2.0) | images and charts: Renovate is not vulnerability management |
| Age of the pending update | the oldest `releaseTimestamp` among the pending updates (not the pull request's age: the report has none) | no release date (ghcr.io without a github.com token) |
| Class (coverage, intentionally pinned) | derived from this run's report as the coverage inventory does; the chosen class where Renovate does not read the pin | |
| Running | kube-state-metrics' `kube_pod_container_info` (its `image_spec`), for the components whose pin is an image tag of a Deployment, StatefulSet or DaemonSet (`components.json`: the image's kind) | charts, Helm values, binaries, hosts, TrueNAS; images of CronJobs (completed pods keep an old tag), Renovate itself among them (an init container: `kube_pod_init_container_info` is not collected): *not reported*, never the Git value |
| Drift | the running tag against the newest pin pushed, for those components (`VersionDrift` after a day). The tag only: a new digest under the same tag (a rebuilt image) is not seen | as Running |
| Synced by Argo CD, verified | not collected: Argo CD's metrics are not scraped (enabling them is a change of the Argo CD installation, `make argocd-deploy`), and no verification is recorded as a metric | everywhere |
| Run: last success, failures, suspended | kube-state-metrics' CronJob and Job series | |
| Run: problems, branches per result | the report (counts per repository, level and result) | |

Cardinality is bounded by the inventory: one info series per component (its versions as labels, the value the push
time, so the newest series of a component is the current one; its risk class is taken from that one too), one series
per component and state, one per image component (also valued with the push time: after a bump only the newest pin is
compared, so no false drift lingers for the 12 hours of the window); per repository counts by a closed set of levels and results. No label comes from a pull request title, a
message or a package description. Each sample is pushed once per run: every query looks back with
`last_over_time(…[12h])`.

Alerts, few and slow, none per release: `RenovateRunStale` (no completed run for two schedules), `RenovateSuspended`
(a day), `RenovateUnobserved`, `VersionMetricsStale` (runs complete, the push is missing, for 6 h), `VersionDrift`
(per component, a day), `VersionApprovalPending` (per risk class, a release older than 14 days still awaiting the
Dependency Dashboard's tick). The three slow ones repeat once a day.

What changes at the next run after the merge (Argo CD syncs the ConfigMap and the CronJob): the pod has an init
container `renovate` (the same container as before, plus `reportType`), then the container `versions`; `kubectl logs`
needs `-c renovate`; the Job succeeds or fails as Renovate does, except for the failures outside `versions`' script
above; the report stays on the `emptyDir` `report` and goes with the pod.

**Merging a pin change** (a Renovate pull request, or the lead's own branch for it): `components.json` holds the pins,
so it must be regenerated in the same change: `make docs-maps` (the coverage table of this guide moves with the pin
too). A ConfigMap with a stale pin makes `VersionDrift` fire falsely a day after the rollout, and CI
(`tests/versions.py`, `make docs-maps-check`) goes red. The lead's integration repairs it the same way as a stale
map: the merge gate runs `make docs-maps`, returns the difference as its generated-docs patch, and
`scripts/lead-integrate.sh` applies it because `components.json` is in docs-maps' `PAGES`, the list the gate reads
(`scripts/merge-gate-steps.py`, `generated_files`) to decide which files that patch may touch.

## Pins in Ansible defaults

Pins in `ansible/roles/*/defaults/main.yml` and `ansible/vars/*.yml` are updated only when they carry an
annotation on the line above:

```yaml
# renovate: datasource=github-releases depName=traefik/traefik extractVersion=^v(?<version>.+)$
edge_traefik_version: 3.7.20
```

Most of these pins have a `*_sha256` beside them. Renovate cannot compute it, and its pull requests get no CI
before merge. Nobody commits to Renovate's branch: the lead makes the same change on a branch of its own (the pin,
the publisher's checksum, the role's offline check `make <role>-check` or `tests/<role>.py`), integrates that one,
and Renovate closes its pull request at its next run. The pull request notes say so.

The same annotation reads two more forms (TASK-130): `# renovate: datasource=docker` alone above a YAML value that is
a whole image reference (`registry/name:tag`, the name is the depName), and, in the Makefile, an annotation with
`registryUrl=` above a `NAME := version` chart pin. A chart pinned both in an Argo CD application and in the Makefile
carries the application's chart name and repository, so both files move in the same branch (`tests/renovate.py`
checks they are equal).

## Coverage inventory

A successful run proves nothing about what Renovate does not read. The table below lists every deployed component,
where its version is pinned, the version that runs, what Renovate extracts, and a class with its reason. It is
generated, never typed: `make docs-maps` writes it with `scripts/renovate-coverage.py` from
[`coverage.yaml`](coverage.yaml) (the components) and [`coverage-facts.json`](coverage-facts.json) (three snapshots:
what Renovate extracts, the Dependency Dashboard, the images running in k3s), and `make docs-maps-check` and
`tests/renovate-coverage.py` fail when it is stale.

What fails CI is decided by the tree alone, offline: every Argo CD application, every version or image pin of the
Ansible defaults and vars, every TrueNAS app and VM, every requirements file, every literal `*_VERSION` of the
Makefile, and every file a manager reads a pinned image, chart, action or module from (kubernetes, argocd and
helm-values manifests, a kustomization with `helmCharts` or `newTag`, Compose files, Dockerfiles, each workflow `uses:`
action, a `.tf` module or provider from elsewhere; not under the directories the preset's `:ignoreModulesAndTests`
makes Renovate skip, such as `tests/` and `examples/`), and every image written literally into an Ansible template
(`*.yml.j2`, `*.yaml.j2`; no manager reads those) has an entry, and each entry's pattern still finds its pin. Nothing
depends on the snapshots' age or on git history: a pin that moved after the extraction (a merged Renovate pull
request, a pin moved by hand) leaves CI green, and its row shows "snapshot older than pin" instead of a class. The
table moves only with a pin, a row or a snapshot: it links each pin's file, not its line, and an unrelated change (a
Makefile variable, a workflow step) leaves it as it is (`tests/renovate-coverage.py` checks both). What the snapshots
alone can tell is checked when they are refreshed, and the refresh stops and lists it: an extracted dependency or a
running image without an entry, and an entry's dependency the fresh extraction does not have (a misspelt `dep:`, a
pin Renovate stopped reading). The refresh also prints how many of the files Renovate reads changed since the
snapshot it replaces.

What stays open: the check is per file, so a second image added to a file that already has an entry (a second
container in a manifest) shows only at the next refresh, as an extracted dependency without an entry; an image
written into a file no pattern names (a manifest outside `services/`, where the kubernetes manager does not look, a
shell script, a template with another extension, a literal image in a role's tasks or a playbook) is found by no
check.

**Who refreshes, when:** the lead, weekly as a step of its loop and after every new service, on a branch of its own.
A Renovate pull request needs no refresh, and nobody commits to Renovate's branches (Renovate stops updating a branch
someone else has committed to).

```sh
make renovate-coverage-refresh \
  RENOVATE_PRESET=<doku-platform/renovate-config checkout at the tag renovate.json extends>/default.json \
  [RENOVATE_DASHBOARD=<the Dependency Dashboard issue's body, saved to a file>] \
  [RENOVATE_LIVE=<namespace<TAB>image<TAB>imageID per container, init containers included>] [RENOVATE_ENGINE=podman]
# the image list: the namespace on every line (a nested jsonpath range loses it; a line without one is refused,
# --live-omit-unnamespaced leaves such lines out and lists them above the table instead), for example:
kubectl --context doku-lab get pods -A -o go-template='{{range .items}}{{$ns := .metadata.namespace}}{{range .status.containerStatuses}}{{$ns}}{{"\t"}}{{.image}}{{"\t"}}{{.imageID}}{{"\n"}}{{end}}{{range .status.initContainerStatuses}}{{$ns}}{{"\t"}}{{.image}}{{"\t"}}{{.imageID}}{{"\n"}}{{end}}{{end}}' > images.tsv
```

The target runs the CronJob's own image, by the digest in [`cronjob.yaml`](cronjob.yaml), with `docker run --rm`
(or podman): a read-only root filesystem, an empty `HOME` on a tmpfs, the caller's uid, every capability dropped, a
copy of the tracked files only (`git ls-files`, never an untracked file) mounted read-only with the preset's content in
place of `local>doku-platform/renovate-config` (`--platform=local` cannot fetch it), one writable output directory for
the report, no credential, no socket and no other mount, the default bridge network for the public registries.
Renovate runs lookup-only; its report becomes the extraction, then `make docs-maps` and the test run.

What that exposes (review of TASK-130, round 3): no credential travels (the engine's registry login serves the pull
only and never reaches the container), and the code is the CronJob's, pinned by digest. The default bridge reaches the
LAN (Proxmox, Forgejo, NetBox, the k3s API, pfSense) as the CronJob already does (the renovate namespace has no
NetworkPolicy), and also the workstation's own ports through the bridge's gateway (any service bound to 0.0.0.0). The
real exposure is the docker group membership of the account that runs it: root-equivalent, and older than this
target. `RENOVATE_ENGINE=podman`, rootless, as an unprivileged account, is the cleaner option. The temporary copy holds
only tracked (public) files; it is removed on an error, and stays in the temporary directory only if the process is
killed.

Where the local dry run and the dashboard of 2026-12-08 differ ("On the dashboard"): the dashboard lists only
dependencies it looks up, so every skipped one is absent from it (disabled, `github-token-required`, `invalid-value`),
the pins annotated by TASK-130 and the Makefile chart pins are new, and the netbox.netbox entry carried the comment in
its name. Where the dashboard's main is behind this tree, it shows older values (the node image `22-bookworm`, the
graphite exporter without a version).

<!-- map:renovate-coverage:start -->
111 components: automatically tracked 5, tracked with a constraint 3, pending update 22, intentionally pinned 11, not supported by Renovate 4, missing coverage 34, unknown 1, snapshot older than pin 31. Extraction: local dry run of Renovate 45.14.1 (platform local, lookup only, doku-platform/renovate-config#v1.1.0 inlined, no token), 2026-12-08T03:22Z, tree 6f058292136e. Dashboard: 2026-12-08T01:07Z (issue 2). Live: 2026-12-08T03:36Z.

| Component | Runs on | Pinned at | Pinned | Live | Extracted by (manager / datasource) | On the dashboard | Class | Reason |
|---|---|---|---|---|---|---|---|---|
| Argo CD (chart argo-cd; server, repo server, controller, Redis) | k3s (argocd) | [Makefile](../../Makefile) | `10.18.1` | argocd v3.6.1, redis 8.6.4-alpine | regex / helm | not listed | pending update | installed by `make argocd-deploy`, not by itself: merging moves nothing; the lead runs the target after the merge (operator approval: the control plane); proposed: 10.20.4 (minor) |
| k3s (binary; with it CoreDNS, Traefik, metrics-server, local-path, ServiceLB) | k3s servers | [ansible/roles/k3s/defaults/main.yml](../../ansible/roles/k3s/defaults/main.yml) | `v1.35.8+k3s1` | klipper-lb v0.4.17, local-path-provisioner v0.0.37, mirrored-coredns-coredns 1.14.6, mirrored-library-traefik 3.7.8, mirrored-metrics-server v0.9.0 | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)). the bundled components move with the binary; `k3s_sha256` beside it |
| Cilium (pod network, Hubble) | k3s (kube-system) | [ansible/roles/k3s/defaults/main.yml](../../ansible/roles/k3s/defaults/main.yml) | `1.20.5` | cilium sha256:aa72499f075a, operator-generic sha256:c6e7de6665aa, cilium-envoy sha256:bdef13043eba, hubble-relay sha256:d0b3f5b944ad, hubble-ui sha256:049a80a03585, hubble-ui-backend sha256:83b3fc763f3d | regex / helm | not listed | tracked with a constraint | handed to k3s's Helm controller by the role (`make k3s-cluster-configure`), not by Argo CD: merging moves nothing, the lead runs the role (operator approval: the pod network) |
| kube-vip (the cluster's shared address) | k3s (kube-system) | [ansible/roles/k3s/defaults/main.yml](../../ansible/roles/k3s/defaults/main.yml) | `v1.3.2` | kube-vip v1.3.2 | regex / docker | not listed | tracked with a constraint | a static pod written by the role; merging moves nothing, the lead runs the role |
| cert-manager | k3s (cert-manager) | [services/argocd/apps/ingress.yaml](../argocd/apps/ingress.yaml) | `v1.21.3` | cert-manager-controller v1.21.3, cert-manager-cainjector v1.21.3, cert-manager-webhook v1.21.3 | argocd / helm; regex / helm | listed | automatically tracked | images from the chart; the Makefile pin moves in the same branch |
| csi-driver-nfs (NFS volumes, snapshots) | k3s (kube-system) | [services/argocd/apps/storage.yaml](../argocd/apps/storage.yaml) | `4.13.6` | nfsplugin v4.13.6, csi-provisioner v6.3.0, csi-resizer v2.2.1, csi-snapshotter v8.6.0, snapshot-controller v8.6.0, csi-node-driver-registrar v2.17.0, livenessprobe v2.19.0 | argocd / helm; regex / helm | listed | automatically tracked | images from the chart; the Makefile pin moves in the same branch |
| Headlamp | k3s (headlamp) | [services/argocd/apps/headlamp.yaml](../argocd/apps/headlamp.yaml) | `0.46.0` | headlamp v0.46.0 | argocd / helm; regex / helm | listed | automatically tracked | image from the chart; the Makefile pin moves in the same branch |
| kube-state-metrics | k3s (monitoring) | [services/argocd/apps/monitoring.yaml](../argocd/apps/monitoring.yaml) | `9.1.1` | kube-state-metrics v2.20.0 | argocd / helm; regex / helm | listed | snapshot older than pin | the extraction saw 9.1.0; refresh it (`make renovate-coverage-refresh`) |
| Alloy (cluster collector) | k3s (monitoring) | [services/argocd/apps/monitoring.yaml](../argocd/apps/monitoring.yaml) | `1.16.0` | alloy v1.22.0, prometheus-config-reloader sha256:a1897c67478b | argocd / helm; regex / helm | listed | automatically tracked | images from the chart; the Makefile pin moves in the same branch |
| TrueNAS exporter (graphite-exporter) | k3s (monitoring) | [services/observability/truenas.yaml](../observability/truenas.yaml) | `v0.17.0@sha256:c1a266f63a84fd11048ab6ad1552a4c497b14522d02823925247698e41eeac2b` | graphite-exporter v0.17.0 | kubernetes / docker | listed | snapshot older than pin | the extraction saw v0.17.0; refresh it (`make renovate-coverage-refresh`) |
| TrueNAS exporter (Python mapping script) | k3s (monitoring) | [services/observability/truenas.yaml](../observability/truenas.yaml) | `3.13.18-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e` | python 3.13.18-alpine3.24 | kubernetes / docker | listed | snapshot older than pin | the extraction saw 3.13.18-alpine3.24; refresh it (`make renovate-coverage-refresh`) |
| Homepage | k3s (homepage) | [services/homepage/deployment.yaml](../homepage/deployment.yaml) | `v2.8.0@sha256:019d8f063a7299e7c1c51ee4a70b692291809af3244894fbec2c2ac7d1f71b18` | homepage v2.8.0 | kubernetes / docker | listed | snapshot older than pin | the extraction saw v2.8.0; refresh it (`make renovate-coverage-refresh`) |
| Homepage (Python sidecars) | k3s (homepage) | [services/homepage/deployment.yaml](../homepage/deployment.yaml) | `3.13.18-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e` |  | kubernetes / docker | listed | snapshot older than pin | the extraction saw 3.13.18-alpine3.24; refresh it (`make renovate-coverage-refresh`) |
| NetBox (chart) | k3s (netbox) | [services/argocd/apps/netbox.yaml](../argocd/apps/netbox.yaml) | `8.3.107` | busybox 1.38.0, kubectl v1.36.2 | argocd / docker | listed | pending update | proposed: 8.4.4 (minor) |
| NetBox (image) | k3s (netbox) | [services/netbox/values.yaml](../netbox/values.yaml) | `v4.7.5` | netbox v4.7.5 | helm-values / docker | listed | pending update | proposed: v4.7.6 (patch) |
| NetBox cache (Valkey) | k3s (netbox) | [services/netbox/access.yaml](../netbox/access.yaml) | `9.1.3-alpine@sha256:bf09d58e96d6b4524a15396b65b242bbe18beebbcc15a04d8ee75ddac62fae0b` | valkey 9.1.3-alpine | kubernetes / docker | listed | snapshot older than pin | the extraction saw 9.1.3-alpine; refresh it (`make renovate-coverage-refresh`) |
| Vulnerability-Lookup (our image of CIRCL's release) | k3s (vulnerability-lookup) | [services/vulnerability-lookup/kustomization.yaml](../vulnerability-lookup/kustomization.yaml) | `7.3.0` |  | none | not listed | snapshot older than pin | git.doku-lab.net/doku-code/vulnerability-lookup is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Vulnerability-Lookup (release archive, Poetry) | k3s (vulnerability-lookup) | [services/vulnerability-lookup/image/Dockerfile](../vulnerability-lookup/image/Dockerfile) | `7.3.0` |  | none | — | missing coverage | build arguments with their sha256 beside them (as TASK-134): no manager reads the Dockerfile's ARG pins, and an update moves the version and the checksum together, then needs the image published and its digest pinned; the same holds for POETRY_VERSION of this file. Releases: github.com/vulnerability-lookup/vulnerability-lookup |
| Vulnerability-Lookup image (node, python bases) | CI | [services/vulnerability-lookup/image/Dockerfile](../vulnerability-lookup/image/Dockerfile) | `3.14.11-slim-trixie` |  | none | not listed | snapshot older than pin | docker.io/library/node, docker.io/library/python is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Vulnerability-Lookup store (Kvrocks) | k3s (vulnerability-lookup) | [services/vulnerability-lookup/access.yaml](../vulnerability-lookup/access.yaml) | `2.17.0@sha256:a1e99b3653fb900d5a17b80a9487f74079edc6d5e9b70e3103c01cbfc0d5146a` |  | none | not listed | snapshot older than pin | docker.io/apache/kvrocks is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Vulnerability-Lookup cache (Valkey) | k3s (vulnerability-lookup) | [services/vulnerability-lookup/access.yaml](../vulnerability-lookup/access.yaml) | `9.1.3-alpine@sha256:bf09d58e96d6b4524a15396b65b242bbe18beebbcc15a04d8ee75ddac62fae0b` |  | none | not listed | snapshot older than pin | docker.io/valkey/valkey is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| OpenProject (chart) | k3s (openproject) | [services/argocd/apps/openproject.yaml](../argocd/apps/openproject.yaml) | `15.0.0` |  | argocd / helm; regex / helm | listed | pending update | proposed: 15.0.1 (patch) |
| OpenProject (image) | k3s (openproject) | [services/openproject/values.yaml](../openproject/values.yaml) | `18.0.1-slim` | openproject sha256:8dc8ce665d08 | helm-values / docker | listed | automatically tracked |  |
| OpenProject seeder (PostgreSQL client, pg_isready) | k3s (openproject) | [services/openproject/values.yaml](../openproject/values.yaml) | `18.7-alpine` |  | helm-values / docker | listed | tracked with a constraint | the client of the shared cluster's major (patroni_postgresql_version); majors are switched off for it |
| OpenProject cache (memcached) | k3s (openproject) | [services/openproject/values.yaml](../openproject/values.yaml) | `1.6.45-alpine` | memcached sha256:084fb554292d | helm-values / docker | listed | pending update | proposed: 1.6.46-alpine (patch) |
| Penpot (chart) | k3s (penpot) | [services/argocd/apps/penpot.yaml](../argocd/apps/penpot.yaml) | `1.17.0` |  | none | not listed | snapshot older than pin | penpot is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot backend (image) | k3s (penpot) | [services/penpot/values.yaml](../penpot/values.yaml) | `2.20.0` |  | none | not listed | snapshot older than pin | docker.io/penpotapp/backend is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot frontend (image) | k3s (penpot) | [services/penpot/values.yaml](../penpot/values.yaml) | `2.20.0` |  | none | not listed | snapshot older than pin | docker.io/penpotapp/frontend is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot exporter (image) | k3s (penpot) | [services/penpot/values.yaml](../penpot/values.yaml) | `2.20.0` |  | none | not listed | snapshot older than pin | docker.io/penpotapp/exporter is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot MCP server (image) | k3s (penpot) | [services/penpot/values.yaml](../penpot/values.yaml) | `2.20.0` |  | none | not listed | snapshot older than pin | docker.io/penpotapp/mcp is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot admin console (image) | k3s (penpot) | [services/penpot/values.yaml](../penpot/values.yaml) | `2.20.0` |  | none | not listed | snapshot older than pin | docker.io/penpotapp/admin-console is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot coordination (Valkey) | k3s (penpot) | [services/penpot/access.yaml](../penpot/access.yaml) | `9.1.3-alpine@sha256:bf09d58e96d6b4524a15396b65b242bbe18beebbcc15a04d8ee75ddac62fae0b` |  | none | not listed | snapshot older than pin | docker.io/valkey/valkey is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot restore exercise, assets copy (rclone) | k3s (penpot-restore, only during make penpot-restore-exercise) | [services/penpot/restore-copy.yaml](../penpot/restore-copy.yaml) | `1.76.1` |  | none | not listed | snapshot older than pin | docker.io/rclone/rclone is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot assets copy, its marker's one-off Job (rclone) | k3s (penpot, only during make penpot-assets-copy-init) | [services/penpot/assets-copy-init.yaml](../penpot/assets-copy-init.yaml) | `1.76.1` |  | none | not listed | snapshot older than pin | docker.io/rclone/rclone is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Penpot assets copy and its check (rclone) | k3s (penpot, CronJobs penpot-assets-copy and penpot-assets-verify) | [services/penpot/assets-backup.yaml](../penpot/assets-backup.yaml) | `1.76.1` |  | none | not listed | snapshot older than pin | docker.io/rclone/rclone is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Wiki.js (chart) | k3s (wiki) | [services/argocd/apps/wiki.yaml](../argocd/apps/wiki.yaml) | `3.8.1` |  | argocd / docker | listed | snapshot older than pin | the extraction saw 3.5.0; refresh it (`make renovate-coverage-refresh`) |
| Wiki.js (image) | k3s (wiki) | [services/wiki/values.yaml](../wiki/values.yaml) | `3.8.1` | wiki sha256:3de0495234db | helm-values / docker (disabled); regex / docker | not listed | snapshot older than pin | the extraction saw 3.5.0; refresh it (`make renovate-coverage-refresh`) |
| Windmill | k3s (windmill) | [services/argocd/apps/windmill.yaml](../argocd/apps/windmill.yaml) | `4.0.324` | windmill 1.876.1 | argocd / helm; regex / helm | listed | pending update | proposed: 4.0.347 (patch) |
| Renovate | k3s (renovate) | [services/renovate/cronjob.yaml](cronjob.yaml) | `45.14.1` | renovate sha256:31c4c39e7074 | kubernetes / docker | listed | pending update | proposed: 45.20.3 (minor) |
| Renovate version metrics (Python) | k3s (renovate) | [services/renovate/cronjob.yaml](cronjob.yaml) | `3.13.18-alpine3.24` |  | none | not listed | snapshot older than pin | docker.io/library/python is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Descheduler (return to the preferred node) | k3s (kube-system) | [services/scheduling/descheduler.yaml](../scheduling/descheduler.yaml) | `v0.37.0` |  | none | not listed | snapshot older than pin | registry.k8s.io/descheduler/descheduler is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Descheduler gate (Python) | k3s (kube-system) | [services/scheduling/descheduler.yaml](../scheduling/descheduler.yaml) | `3.13.18-alpine3.24` |  | none | not listed | snapshot older than pin | docker.io/library/python is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Release age of ghcr.io images (status renovate/stability-days) | k3s (renovate) | [services/renovate/cronjob.yaml](cronjob.yaml) | `45.14.1` |  | none | — | missing coverage | Renovate (the version pinned here) found no release date for ghcr.io images without a github.com token, so it left the Wiki.js pull request's status renovate/stability-days pending although the release was more than three days old. The three days of minimumReleaseAge are then not checked by Renovate: the lead verifies the release date on the upstream release list (docs/guides/engineering-orchestration.md, Renovate pull requests). Not closed: the read-only GITHUB_COM_TOKEN of the renovate-token Secret (optional) is what Renovate lacked; that it closes the gap is not verified |
| Authentik | VM identity (Compose) | [ansible/roles/authentik/defaults/main.yml](../../ansible/roles/authentik/defaults/main.yml) | `2026.8.5` |  | regex / docker | listed | pending update | applied by `make authentik-deploy` (operator approval: authentication); merging moves nothing; proposed: 2026.11.0 (minor) |
| Phase Console (backend, frontend) | VM phase (Compose) | [ansible/roles/phase_console/defaults/main.yml](../../ansible/roles/phase_console/defaults/main.yml) | `v2.79.0` |  | regex / docker | not listed | pending update | both images share the tag; review the password-policy rewrite in compose.yml.j2 with every version (the role's comment); applied by `make phase-configure`; proposed: v2.82.0 (minor) |
| Phase Console (Redis) | VM phase (Compose) | [ansible/roles/phase_console/defaults/main.yml](../../ansible/roles/phase_console/defaults/main.yml) | `alpine3.19` |  | none | — | missing coverage | a floating tag (`alpine3.19`: whatever Redis release is newest on that Alpine): no version to propose. Not closed: pinning it needs the release that runs on the VM, which no facts file gives |
| Vaultwarden | VM vaultwarden (Podman) | [ansible/roles/vaultwarden/defaults/main.yml](../../ansible/roles/vaultwarden/defaults/main.yml) | `1.37.5` |  | regex / docker | not listed | snapshot older than pin | the extraction saw 1.37.2; refresh it (`make renovate-coverage-refresh`) |
| Observability VM (VictoriaMetrics) | VM observability (Compose) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `v1.157.0` |  | regex / docker | not listed | pending update | applied by `make observability-configure`; merging moves nothing; proposed: v1.158.0 (minor) |
| Observability VM (vmalert) | VM observability (Compose) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `v1.157.0` |  | regex / docker | not listed | pending update | applied by `make observability-configure`; merging moves nothing; proposed: v1.158.0 (minor) |
| Observability VM (Alertmanager) | VM observability (Compose) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `v0.35.1` |  | regex / docker | not listed | snapshot older than pin | the extraction saw v0.35.0; refresh it (`make renovate-coverage-refresh`) |
| Observability VM (Loki) | VM observability (Compose) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `3.6.11` |  | regex / docker | not listed | pending update | applied by `make observability-configure`; merging moves nothing; proposed: 3.7.11 (minor) |
| Observability VM (Traefik, the filter in front of Loki, Alertmanager and vmalert) | VM observability (Compose) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `v3.7.20` |  | none | not listed | snapshot older than pin | docker.io/library/traefik is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Observability VM (Grafana) | VM observability (Compose) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `13.3.1` |  | regex / docker | not listed | pending update | applied by `make observability-configure`; merging moves nothing; proposed: 13.3.2 (patch) |
| Business Charts (Grafana panel plugin of the live map) | VM observability (Compose, Grafana plugin) | [ansible/roles/observability/defaults/main.yml](../../ansible/roles/observability/defaults/main.yml) | `7.3.0` |  | none | not listed | snapshot older than pin | grafana/business-charts is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| Alloy agent (every guest) | VMs and LXCs (apt) | [ansible/roles/alloy_agent/defaults/main.yml](../../ansible/roles/alloy_agent/defaults/main.yml) | `1.22.0-1` |  | none | — | intentionally pinned | a Debian package from Grafana's apt repository; apt pins move with OS patching (TASK-132), not Renovate |
| PostgreSQL (Patroni cluster doku-pg), major version | VMs postgresql (apt) | [ansible/roles/patroni_postgresql/defaults/main.yml](../../ansible/roles/patroni_postgresql/defaults/main.yml) | `18` |  | none | — | intentionally pinned | a major version: the cluster moves by the major upgrade procedure (docs/guides/postgresql-major-version-upgrade-*), never by a pull request; minor releases come with OS patching (TASK-132) |
| pgBackRest | VMs postgresql (apt) | [ansible/roles/pgbackrest/defaults/main.yml](../../ansible/roles/pgbackrest/defaults/main.yml) | `2.60.1-1.pgdg13+1` |  | none | — | intentionally pinned | a Debian package from PGDG; apt pins move with OS patching (TASK-132) |
| AdGuard Home | VMs dns (binary) | [ansible/roles/adguard_home/defaults/main.yml](../../ansible/roles/adguard_home/defaults/main.yml) | `v0.107.79` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)). `adguard_sha256` and `adguard_schema_version` beside it |
| Edge proxy (Traefik) | LXCs edge (binary) | [ansible/roles/edge_proxy/defaults/main.yml](../../ansible/roles/edge_proxy/defaults/main.yml) | `3.7.20` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| Edge proxy (cloudflared) | LXCs edge (binary) | [ansible/roles/edge_proxy/defaults/main.yml](../../ansible/roles/edge_proxy/defaults/main.yml) | `2026.11.2` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| Forgejo runner (CI runner) | VM ci-runner | [ansible/vars/forgejo-runner.yml](../../ansible/vars/forgejo-runner.yml) | `13.0.0` |  | regex / forgejo-releases | listed | pending update | the CI and deployment runners move together (tests/deploy-runner.py); proposed: 13.3.0 (minor) |
| Forgejo runner (deployment runner) | VM deploy-runner | [ansible/roles/deploy_runner/defaults/main.yml](../../ansible/roles/deploy_runner/defaults/main.yml) | `13.0.0` |  | regex / forgejo-releases | listed | pending update | the CI and deployment runners move together (tests/deploy-runner.py); proposed: 13.3.0 (minor) |
| OpenTofu (deployment runner) | VM deploy-runner | [ansible/roles/deploy_runner/defaults/main.yml](../../ansible/roles/deploy_runner/defaults/main.yml) | `1.13.9` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| OpenTofu (orchestration VM) | agent-compute-01 | [ansible/roles/agent_compute/defaults/main.yml](../../ansible/roles/agent_compute/defaults/main.yml) | `1.13.9` |  | none | — | missing coverage | pinned with its download URL and sha256, the same as the merge gate's tools (agent_worker, tests/agent-compute.py compares them). Not closed: an update moves the version, the URL and the checksum together, as for the gate's tools |
| SOPS (orchestration VM) | agent-compute-01 | [ansible/roles/agent_compute/defaults/main.yml](../../ansible/roles/agent_compute/defaults/main.yml) | `3.13.3` |  | none | — | missing coverage | pinned with its download URL and sha256. Not closed: an update moves the version, the URL and the checksum together |
| Shared tools through mise (orchestration VM; Node shown, with Python, Go, uv, Terraform, kubectl, Helm, Infisical CLI, Phase CLI) | agent-compute-01 | [ansible/roles/agent_compute/defaults/main.yml](../../ansible/roles/agent_compute/defaults/main.yml) | `26.15.0` |  | none | — | missing coverage | exact releases in a mise catalog inside an Ansible variable, a form no manager reads |
| Playwright MCP server and its Chromium (orchestration VM) | agent-compute-01 | [ansible/roles/agent_compute/files/playwright-mcp/package.json](../../ansible/roles/agent_compute/files/playwright-mcp/package.json) | `0.0.88` |  | none | — | missing coverage | an npm package.json with its lock file inside a role's files, outside the paths Renovate's npm manager is given. Not closed: an update is tested with scripts/agent-browser-check.py on the host before it merges |
| CI runner images (labels homelab-iac, forgejo-theme) | VM ci-runner | [ansible/vars/forgejo-runner-ct301.yml](../../ansible/vars/forgejo-runner-ct301.yml) | `1.0.0` |  | none | — | missing coverage | our image (publish-ci-base.yml) in a runner label, `name:docker://image:tag`, a form no manager reads. Not closed: a fourth form of the annotated manager, with the Forgejo registry's token (config.js host rules) |
| CI runner image (label cem) | VM ci-runner | [ansible/vars/forgejo-runner-ct301.yml](../../ansible/vars/forgejo-runner-ct301.yml) | `1.0.3` |  | none | — | missing coverage | the image of another repository in a runner label, as the row above |
| Proxmox Backup Server, major version | VM pbs (TrueNAS) | [ansible/roles/pbs/defaults/main.yml](../../ansible/roles/pbs/defaults/main.yml) | `4` |  | none | — | intentionally pinned | the release series of the apt repository; package updates are OS patching (TASK-132) |
| PBS exporter | VM pbs (TrueNAS) | [ansible/roles/pbs/defaults/main.yml](../../ansible/roles/pbs/defaults/main.yml) | `0.11.0` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| Tailscale subnet routers | LXCs ts-router-01/02 (apt) | [ansible/roles/tailscale_subnet_router/defaults/main.yml](../../ansible/roles/tailscale_subnet_router/defaults/main.yml) | `1.102.4` |  | none | — | intentionally pinned | a Debian package of Tailscale's apt repository; OS patching (TASK-132) |
| Jellyfin | LXC media (apt) | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `12.4+deb13` |  | none | — | intentionally pinned | a Debian package of Jellyfin's apt repository; OS patching (TASK-132) |
| Seerr | LXC media | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `v3.5.2` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)). `media_checksums` beside it |
| Node.js (for Seerr) | LXC media | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `22.23.5` |  | regex / node-version | not listed | pending update | the runtime Seerr supports; a major only with Seerr's release notes; proposed: 26.14.0 (major) |
| Radarr | LXC media | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `7.0.3.10918` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| Sonarr | LXC media | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `4.0.20.3014` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| Prowlarr | LXC media | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `3.1.0.5799` |  | regex / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
| FlareSolverr | LXC media | [ansible/vars/media.yml](../../ansible/vars/media.yml) | `3.5.2` |  | none | not listed | snapshot older than pin | FlareSolverr/FlareSolverr is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| gitleaks | CI, merge gate | [ansible/roles/agent_worker/defaults/main.yml](../../ansible/roles/agent_worker/defaults/main.yml) | `8.30.1` |  | none | — | missing coverage | a CI tool pinned three times, with its download URL and sha256: the `env` of .forgejo/workflows/validate.yml, TOOLS of scripts/merge-gate-steps.py and this role (tests/merge-gate.py compares them). Not closed: an update moves the version, the URL and the checksum in three files at once, more than a value Renovate replaces; one source for the three (a pins file the others read) would make it one annotated pin |
| docker-compose | CI, merge gate | [ansible/roles/agent_worker/defaults/main.yml](../../ansible/roles/agent_worker/defaults/main.yml) | `2.39.4` |  | none | — | missing coverage | a CI tool pinned three times, with its download URL and sha256: the `env` of .forgejo/workflows/validate.yml, TOOLS of scripts/merge-gate-steps.py and this role (tests/merge-gate.py compares them). Not closed: an update moves the version, the URL and the checksum in three files at once, more than a value Renovate replaces; one source for the three (a pins file the others read) would make it one annotated pin |
| Terraform (legacy roots' validation) | CI, merge gate | [ansible/roles/agent_worker/defaults/main.yml](../../ansible/roles/agent_worker/defaults/main.yml) | `1.16.1` |  | none | — | missing coverage | a CI tool pinned three times, with its download URL and sha256: the `env` of .forgejo/workflows/validate.yml, TOOLS of scripts/merge-gate-steps.py and this role (tests/merge-gate.py compares them). Not closed: an update moves the version, the URL and the checksum in three files at once, more than a value Renovate replaces; one source for the three (a pins file the others read) would make it one annotated pin |
| OpenTofu (CI) | CI, merge gate | [ansible/roles/agent_worker/defaults/main.yml](../../ansible/roles/agent_worker/defaults/main.yml) | `1.13.9` |  | none | — | missing coverage | a CI tool pinned three times, with its download URL and sha256: the `env` of .forgejo/workflows/validate.yml, TOOLS of scripts/merge-gate-steps.py and this role (tests/merge-gate.py compares them). Not closed: an update moves the version, the URL and the checksum in three files at once, more than a value Renovate replaces; one source for the three (a pins file the others read) would make it one annotated pin |
| kubectl (CI, kustomize) | CI, merge gate | [ansible/roles/agent_worker/defaults/main.yml](../../ansible/roles/agent_worker/defaults/main.yml) | `1.35.8` |  | none | — | missing coverage | a CI tool pinned three times, with its download URL and sha256: the `env` of .forgejo/workflows/validate.yml, TOOLS of scripts/merge-gate-steps.py and this role (tests/merge-gate.py compares them). Not closed: an update moves the version, the URL and the checksum in three files at once, more than a value Renovate replaces; one source for the three (a pins file the others read) would make it one annotated pin |
| Python of the controller (CI) | CI, merge gate | [ansible/roles/agent_worker/defaults/main.yml](../../ansible/roles/agent_worker/defaults/main.yml) | `3.14.0` |  | none | — | missing coverage | a CI tool pinned three times, with its download URL and sha256: the `env` of .forgejo/workflows/validate.yml, TOOLS of scripts/merge-gate-steps.py and this role (tests/merge-gate.py compares them). Not closed: an update moves the version, the URL and the checksum in three files at once, more than a value Renovate replaces; one source for the three (a pins file the others read) would make it one annotated pin |
| Guest images (Debian cloud image, Debian LXC template) of the OpenTofu roots | every VM and LXC | [terraform/stacks/k3s/tests/k3s.tftest.hcl](../../terraform/stacks/k3s/tests/k3s.tftest.hcl) | `20261116-2664` |  | none | — | not supported by Renovate | the image a root uses is in its private tfvars (only `.example` in Git), and a running guest keeps the image it was created from: the OS moves by OS patching (TASK-132), a new image only for new guests |
| Home Assistant OS | VM home-assistant | [Makefile](../../Makefile) | `18.4` |  | none | — | missing coverage | the version that runs is in the root's private tfvars, this pin only downloads the image. Not closed: HAOS updates itself from its own interface; the pin is the installation media's |
| bpg/proxmox provider (5 OpenTofu roots) | workstation (OpenTofu) | [terraform/stacks/ci-disposable/versions.tf](../../terraform/stacks/ci-disposable/versions.tf) | `0.112.0` |  | terraform / terraform-provider | listed | pending update | one pull request for every root (group "bpg/proxmox provider"); a plan of each root before apply (operator approval for a replace); proposed: 0.125.1 (minor) |
| doku-tofu-modules (headless-vm, lxc-container; authentik, ci-runner, ci-runner-pool, deploy-runner, disposable-vm, dns, edge, k3s, media, observability, phase, postgresql, storage, validation-guest, vaultwarden, kiosk, agent-compute, provisioning) and its provider | workstation (OpenTofu) | [terraform/stacks/deploy-runner/main.tf](../../terraform/stacks/deploy-runner/main.tf) | `v1.6.0` |  | terraform / git-tags (invalid-value); terraform / terraform-provider; terraform / terraform-provider (disabled) | listed | missing coverage | the module is pinned by commit (`?ref=<sha> # vX.Y.Z`), which Renovate's terraform manager refuses (invalid-value); the provider moves with the module. Since #820 a regex manager in renovate.json reads the tag as the version and the commit as its digest (git-tags), one branch for every root; the class changes when a dry run shows it (not run since). tests/collection-adoption.py checks each pinned commit against its tag (MODULE_RELEASES) and one release across the roots, so a module update is completed by hand (the new tag's commit) before it merges |
| Legacy Terraform roots (10), the example root and the local modules | guests that are gone | [terraform/stacks/pve-core-garage/versions.tf](../../terraform/stacks/pve-core-garage/versions.tf) | `0.112.0` |  | terraform / terraform-provider (disabled); terraform / terraform-provider (unspecified-version) | not listed | intentionally pinned | the guests are gone: never init or apply them (AGENTS.md). The local modules take the provider of the root that uses them; headless-vm moves to doku-tofu-modules (TASK-057). The example root (terraform/examples/cloud-image-vm) is validated in CI only and disabled with them in renovate.json |
| Garage (S3) | TrueNAS app (catalog) | [services/truenas/apps/garage.yaml](../truenas/apps/garage.yaml) | `1.3.0` |  | none | — | not supported by Renovate | a TrueNAS catalog app version: no Renovate datasource reads the catalog; scripts/truenas-apps.py plans the upgrade against the schema copy in services/truenas/schemas |
| Plex | TrueNAS app (catalog) | [services/truenas/apps/plex.yaml](../truenas/apps/plex.yaml) | `1.3.25` |  | none | — | not supported by Renovate | a TrueNAS catalog app version, as Garage |
| qBittorrent behind Gluetun | TrueNAS app (custom) | [services/truenas/apps/qbit-vpn.yaml](../truenas/apps/qbit-vpn.yaml) | `sha256:c2ee4191762f` |  | none | — | missing coverage | both images are pinned by digest alone, without a tag: Renovate cannot tell which release to follow. Not closed: adding the tag the digest belongs to is a deployment change on the NAS (scripts/truenas-apps.py), outside this task |
| PBS installer assistant (Debian container that prepares the ISO) | operator workstation (docker run, scripts/pbs-iso.py) | [services/pbs/pbs.yaml](../pbs/pbs.yaml) | `13-slim` |  | none | — | missing coverage | tag and digest in a plain YAML file: the kubernetes manager reads only manifests with apiVersion and kind, and the annotated regex form takes a tag without a digest. Not closed: a form with a digest group is a new regex manager for one image used once per PBS installation; found by the manifest check of round 2 |
| Proxmox VE installer assistant (Debian container that prepares the ISO) | operator workstation (docker run, scripts/proxmox-install.py) | [services/proxmox-install/settings.yaml](../proxmox-install/settings.yaml) | `13-slim` |  | none | — | missing coverage | the same image, tag and digest as the PBS installer's row above (tests/proxmox-install.py requires them equal), in a plain YAML file the kubernetes manager does not read; closed together with that row |
| iPXE (UEFI network boot loader) | infra-provisioning-01 (TFTP) | [ansible/roles/provisioning/defaults/main.yml](../../ansible/roles/provisioning/defaults/main.yml) | `v2.0.0` |  | none | — | missing coverage | a release archive pinned by version and SHA-256 in an Ansible role; no manager reads the pair, and a new loader is tried on a disposable VM first. Releases are rare (v2.0.0, 2026-03) |
| Proxmox Backup Server VM | TrueNAS VM | [services/truenas/vms/pbs.yaml](../truenas/vms/pbs.yaml) | `pbs` |  | none | — | not supported by Renovate | a VM definition with no version; PBS itself is the apt row above |
| Forgejo, and the theme checked against its variables | TrueNAS app (operator) | [services/forgejo/README.md](../forgejo/README.md) | `17.0.1` |  | none | — | unknown | Forgejo is installed and updated in TrueNAS by the operator; its version is not in Git, so nothing says when the theme's 17.0.1 variables (`make theme-check`) go stale |
| Ansible (controller) | workstation, CI | [requirements-controller.txt](../../requirements-controller.txt) | `14.4.0` |  | pip_requirements / pypi | listed | pending update | a major with the collections' support matrix; `make setup-controller` after the merge; proposed: ==14.7.0 (minor), ==15.1.0 (major) |
| Python packages of the controller (paramiko, pytz) | workstation, CI | [requirements-controller.txt](../../requirements-controller.txt) | `4.0.0` |  | pip_requirements / pypi | listed | pending update | proposed: ==5.1.0 (major) |
| Infisical SDK and collection | workstation (until Phase replaces it) | [requirements-controller.txt](../../requirements-controller.txt) | `1.0.16` |  | ansible-galaxy / galaxy-collection (disabled); pip_requirements / pypi (disabled) | not listed | intentionally pinned | being replaced by Phase (ADR-004) |
| Ansible collections (third party) | workstation, CI | [collections/requirements.yml](../../collections/requirements.yml) | `5.3.0` |  | ansible-galaxy / galaxy-collection | listed | pending update | proposed: 1.21.2 (minor), 2.1.0 (minor), 3.9.2 (minor), 5.4.1 (minor) |
| doku-infra collection (ours) | workstation, CI | [ansible/requirements.yml](../../ansible/requirements.yml) | `0.3.0` |  | none | not listed | snapshot older than pin | https://git.doku-lab.net/doku-automation/doku-ansible-collection/releases/download/v0.3.0/doku-infra-0.3.0.tar.gz is not in the extraction snapshot yet; refresh it (`make renovate-coverage-refresh`) |
| DokuLab SDKs (doku-secrets, doku-netbox) | workstation, Windmill | [requirements-doku.txt](../../requirements-doku.txt) | `0.3.0` |  | pip_requirements / pypi (disabled) | not listed | intentionally pinned | bumped by hand: each by its release wheel's URL and hash (doku-secrets from 0.3.0, doku-netbox from 0.5.0, #1104; TASK-051, tests/doku-packages.py) |
| twine (SDK release upload) | workstation | [requirements-sdk-upload.txt](../../requirements-sdk-upload.txt) | `7.0.0` |  | none | — | missing coverage | a hash-locked file whose name the pip_requirements manager does not match (`requirements-sdk-upload.txt`). Not closed: the hashes are regenerated with uv for the workstation's Python (docs/guides/ci-runners.md), which a Renovate update could not do |
| Agent harness (vendored) | workstation, CI | [tools/agent-harness/pyproject.toml](../../tools/agent-harness/pyproject.toml) | `>=6.0` |  | poetry / pypi (disabled) | not listed | intentionally pinned | vendored from its upstream repository; its dependencies change there (tools/agent-harness/README.md) |
| CI base image (node, publish-ci-base.yml) | CI | [services/ci-images/base/Dockerfile](../ci-images/base/Dockerfile) | `22.23.5-bookworm` |  | dockerfile / docker; github-actions / docker | listed | pending update | tag and digest; a major (Node 26) changes every CI job's runtime; proposed: 26.14.0-bookworm (major) |
| CI base image (Debian packages) | CI | [services/ci-images/base/Dockerfile](../ci-images/base/Dockerfile) | `bookworm` |  | none | — | intentionally pinned | unversioned apt packages of the base image's Debian release (python3, age and the rest of its install line); they move with the base image's digest |
| CI base image (helm) | CI | [services/ci-images/base/Dockerfile](../ci-images/base/Dockerfile) | `4.3.2` |  | none | — | missing coverage | a build argument with its sha256 beside it (TASK-134): no manager reads the Dockerfile's ARG pins, and an update moves the version and the checksum together, then needs a new ci-base version published and its digest put into the runners' configuration; the same holds for the gitleaks ARG pins of this file |
| actions/checkout | CI | [.forgejo/workflows/validate.yml](../../.forgejo/workflows/validate.yml) | `v6.0.0` |  | github-actions / forgejo-tags | listed | pending update | proposed: v6.1.0 (minor), v7.0.1 (major) |
| Flux (Stage A demonstration) | pve-lab Stage A (legacy) | [gitops/stage-a/bootstrap/gotk-components.yaml](../../gitops/stage-a/bootstrap/gotk-components.yaml) | `v2.9.5` |  | flux / github-releases (github-token-required) | not listed | missing coverage | no github.com token in the live run: Renovate skips every GitHub releases lookup (`GITHUB_COM_TOKEN` at `/renovate`, [Token](#token)) |
<!-- map:renovate-coverage:end -->
