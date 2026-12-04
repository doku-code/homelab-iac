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

Offline check: `make renovate-check` (`tests/renovate.py`).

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
   `local>doku-platform/renovate-config#v1.1.0` (`:python-sdk#v1.1.0` for a Python SDK) (a tag: preset changes reach the repositories through a reviewed pull request). Add repository-specific rules there, or merge it as it is. Until it is
   merged, the repository gets no other pull request (`requireConfig: required`). Closing it unmerged leaves
   the repository alone.

## Running it once by hand

```sh
kubectl --context doku-lab -n renovate create job --from=cronjob/renovate renovate-manual-$(date +%s)
kubectl --context doku-lab -n renovate logs -f job/<name printed above>
```

The logs are JSON (`LOG_FORMAT=json`), collected like every other pod's.

`concurrencyPolicy: Forbid` only stops the CronJob from starting a scheduled run while one of its own runs is
active; it does not cover a Job created by hand. Before `create job --from=cronjob/renovate`, check that nothing
is running (`kubectl --context doku-lab -n renovate get jobs`: no job with 0/1 completions still active), or two
Renovate runs work on the same branches at once.

## Pins in Ansible defaults

Pins in `ansible/roles/*/defaults/main.yml` and `ansible/vars/*.yml` are updated only when they carry an
annotation on the line above:

```yaml
# renovate: datasource=github-releases depName=traefik/traefik extractVersion=^v(?<version>.+)$
edge_traefik_version: 3.7.20
```

Most of these pins have a `*_sha256` beside them. Renovate cannot compute it, and its pull requests get no CI
before merge: the reviewer adds the publisher's checksum to the same pull request and runs the role's offline
check (`make <role>-check` or `tests/<role>.py`) on the branch before merging. The pull request notes say so.
