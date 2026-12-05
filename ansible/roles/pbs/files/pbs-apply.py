#!/usr/bin/env python3
"""Make Proxmox Backup Server's configuration match a description (role pbs, TASK-066). Copied to the server and run
by Ansible as root; the description arrives as JSON on standard input, the answer leaves as JSON on standard output.

Objects: datastores, prune and verify jobs, users, API tokens, ACL entries, the OpenID Connect realm, webhook
notification targets and matchers. Each is created when missing and updated when a managed key differs; nothing is
ever removed, except a token whose secret the caller's store does not hold (`stored: false`, said explicitly for every
token), which is replaced. A token's secret is returned once, under `secrets`, and never printed otherwise.
Tokens come last, then the rights of the tokens: whatever fails before them generates no secret, and a failure after a
token was generated still returns its secret (the answer carries `secrets` whether it failed or not).
With "check": true nothing is changed and the actions are listed. Everything goes through proxmox-backup-manager
(no file is edited behind its back). Secret inputs come from the environment only: PBS_OIDC_CLIENT_KEY.
"""
import base64
import json
import os
import shutil
import subprocess
import sys

PBM = "proxmox-backup-manager"


class Failure(Exception):
    pass


def run(argv):
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise Failure(f"{' '.join(argv[:4])}…: {result.stderr.strip()[:300]}")
    return result.stdout


def b64(text):
    return base64.b64encode(text.encode()).decode()


def flags(options):
    """--key value pairs; a list repeats the flag; booleans as true/false; None is left out."""
    argv = []
    for key, value in options.items():
        for item in value if isinstance(value, list) else [value]:
            if item is None:
                continue
            argv += [f"--{key}", ("true" if item else "false") if isinstance(item, bool) else str(item)]
    return argv


def make_namespace(path):
    os.makedirs(path, mode=0o755, exist_ok=True)
    for part in (os.path.dirname(path), path):
        shutil.chown(part, "backup", "backup")


def normal(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, list):
        return sorted(str(v) for v in value)
    return str(value) if value is not None else None


def same_value(wanted, live):
    if isinstance(wanted, bool):  # the CLI shows booleans as true/false, 1/0 or leaves a default out
        return (str(live).lower() in ("true", "1")) == wanted if live is not None else not wanted
    return normal(live) == normal(wanted)


def differences(wanted, live):
    return {key: value for key, value in wanted.items() if not same_value(value, live.get(key))}


class Server:
    def __init__(self, runner=run, ismount=os.path.ismount, environ=os.environ, isdir=os.path.isdir, mkdir=None):
        self.run, self.ismount, self.environ, self.isdir = runner, ismount, environ, isdir
        self.mkdir = mkdir or make_namespace
        self.actions, self.secrets, self.check = [], {}, False

    def read(self, *args):
        return json.loads(self.run([PBM, *args, "--output-format", "json"]) or "null") or []

    def change(self, description, argv, secret_out=None):
        self.actions.append(description)
        if self.check:
            return None
        out = self.run(argv)
        return out if secret_out else None

    # ── datastores and jobs ─────────────────────────────────────────────
    def datastores(self, wanted):
        live = {d["name"]: d for d in self.read("datastore", "list")}
        for store in wanted:
            options = {k: v for k, v in store.items() if k not in ("name", "path", "namespaces")}
            if not self.ismount(store["path"]) and self.check:
                self.actions.append(f"create datastore {store['name']} on {store['path']} (once its disk is mounted)")
                continue
            if not self.ismount(store["path"]):
                raise Failure(f"datastore {store['name']}: {store['path']} is not a mounted filesystem; refused")
            if store["name"] not in live:
                # A reinstalled server finds its chunks on the surviving disk: the datastore is taken over, not emptied.
                reuse = self.isdir(os.path.join(store["path"], ".chunks"))
                self.change(f"create datastore {store['name']} on {store['path']}" + (" (existing chunks reused)" if reuse else ""),
                            [PBM, "datastore", "create", store["name"], store["path"], *flags(options),
                             *(["--reuse-datastore", "true"] if reuse else [])])
                continue
            config = self.read("datastore", "show", store["name"])
            if config.get("path") != store["path"]:
                raise Failure(f"datastore {store['name']} is at {config.get('path')}, not {store['path']}; refused")
            changed = differences(options, config)
            if changed:
                self.change(f"update datastore {store['name']}: {', '.join(sorted(changed))}",
                            [PBM, "datastore", "update", store["name"], *flags(changed)])
        for store in wanted:
            for namespace in store.get("namespaces", []):
                # A namespace is a directory ns/<name> of the datastore, owned by the backup user (PBS's own layout);
                # proxmox-backup-manager has no command for it and the jobs that name it need it to exist.
                path = os.path.join(store["path"], "ns", namespace)
                if not self.isdir(path):
                    self.actions.append(f"create namespace {namespace} in {store['name']}")
                    if not self.check:
                        self.mkdir(path)

    def jobs(self, kind, wanted):
        live = {j["id"]: j for j in self.read(kind, "list")}
        for job in wanted:
            options = {k: v for k, v in job.items() if k != "id"}
            if job["id"] not in live:
                self.change(f"create {kind} {job['id']}", [PBM, kind, "create", job["id"], *flags(options)])
                continue
            changed = differences(options, live[job["id"]])
            if changed:
                self.change(f"update {kind} {job['id']}: {', '.join(sorted(changed))}",
                            [PBM, kind, "update", job["id"], *flags(changed)])

    # ── identities ──────────────────────────────────────────────────────
    def users(self, wanted):
        live = {u["userid"]: u for u in self.read("user", "list")}
        for user in wanted:
            if user["userid"].endswith("@pam"):
                raise Failure(f"{user['userid']}: system accounts are not managed here")
            options = {k: v for k, v in user.items() if k != "userid"}
            if user["userid"] not in live:
                self.change(f"create user {user['userid']}", [PBM, "user", "create", user["userid"], *flags(options)])
            elif differences(options, live[user["userid"]]):
                self.change(f"update user {user['userid']}", [PBM, "user", "update", user["userid"], *flags(options)])

    def tokens(self, wanted):
        users = {u["userid"] for u in self.read("user", "list")}
        for token in wanted:
            userid, name = token["userid"], token["name"]
            tokenid = f"{userid}!{name}"
            if not isinstance(token.get("stored"), bool) or not token.get("store_as"):
                raise Failure(f"token {tokenid}: the caller must say where its secret goes (store_as) and whether the "
                              "store holds it (stored: true or false)")
            # A user that does not exist yet (check mode) has no token to list.
            exists = userid in users and any(t.get("tokenid") == tokenid for t in self.read("user", "list-tokens", userid))
            if exists and token["stored"]:
                continue
            if exists:
                # PBS shows a token's secret only when it is generated: the store's copy is the only one. Without it,
                # the token is useless; a new secret replaces it (its rights are granted again below).
                self.change(f"delete token {tokenid} (the secret store holds no secret for it; replaced)",
                            [PBM, "user", "delete-token", userid, name])
            answer = self.change(f"generate token {tokenid}",
                                 [PBM, "user", "generate-token", userid, name, "--comment", token.get("comment", ""),
                                  "--output-format", "json"], secret_out=True)
            if answer is not None:
                self.keep_secret(tokenid, token["store_as"], answer)

    def keep_secret(self, tokenid, name, output):
        """The secret from generate-token's answer. An answer of another shape is kept whole (under <name>_UNPARSED,
        for the store) before the run fails: PBS never shows that secret again."""
        try:
            value = json.loads(output).get("value")
        except (ValueError, AttributeError):
            value = None
        if not value:
            self.secrets[f"{name}_UNPARSED"] = output.strip()
            raise Failure(f"generate-token {tokenid}: the answer has no 'value'; kept whole as {name}_UNPARSED for the "
                          "secret store: take the secret from it by hand")
        self.secrets[name] = value

    def acls(self, wanted):
        live = {(a["path"], a["roleid"], a["ugid"]) for a in self.read("acl", "list")}
        for entry in wanted:
            if (entry["path"], entry["role"], entry["auth_id"]) not in live:
                self.change(f"grant {entry['role']} on {entry['path']} to {entry['auth_id']}",
                            [PBM, "acl", "update", entry["path"], entry["role"], "--auth-id", entry["auth_id"]])

    def openid(self, wanted):
        live = {r["realm"]: r for r in self.read("openid", "list")}
        for realm in wanted:
            options = {k: v for k, v in realm.items() if k not in ("realm", "rotate-client-key")}
            if realm["realm"] not in live or realm.get("rotate-client-key"):
                key = self.environ.get("PBS_OIDC_CLIENT_KEY")
                if not key:
                    raise Failure("PBS_OIDC_CLIENT_KEY is not set (store path /authentik, SSO_PBS_CLIENT_SECRET)")
            if realm["realm"] not in live:
                self.change(f"create OpenID realm {realm['realm']}",
                            [PBM, "openid", "create", realm["realm"], *flags(options), "--client-key", key])
                continue
            changed = differences(options, live[realm["realm"]])
            if realm.get("rotate-client-key"):
                self.change(f"update OpenID realm {realm['realm']}: client key",
                            [PBM, "openid", "update", realm["realm"], "--client-key", key])
            if changed:
                self.change(f"update OpenID realm {realm['realm']}: {', '.join(sorted(changed))}",
                            [PBM, "openid", "update", realm["realm"], *flags(changed)])

    # ── notifications ───────────────────────────────────────────────────
    def webhooks(self, wanted):
        live = {e["name"]: e for e in self.read("notification", "endpoint", "webhook", "list")}
        for hook in wanted:
            options = {"url": hook["url"], "method": hook.get("method", "post"), "comment": hook.get("comment", ""),
                       "header": [f"name={h['name']},value={b64(h['value'])}" for h in hook.get("header", [])],
                       "body": b64(hook["body"])}
            if hook["name"] not in live:
                self.change(f"create webhook target {hook['name']}",
                            [PBM, "notification", "endpoint", "webhook", "create", hook["name"], *flags(options)])
                continue
            present = dict(live[hook["name"]])
            present["header"] = [f"name={h['name']},value={h['value']}" if isinstance(h, dict) else h for h in present.get("header", [])]
            changed = differences(options, present)
            if changed:
                self.change(f"update webhook target {hook['name']}: {', '.join(sorted(changed))}",
                            [PBM, "notification", "endpoint", "webhook", "update", hook["name"], *flags(changed)])

    def matchers(self, wanted):
        live = {m["name"]: m for m in self.read("notification", "matcher", "list")}
        for matcher in wanted:
            options = {k: v for k, v in matcher.items() if k != "name"}
            if matcher["name"] not in live:
                self.change(f"create matcher {matcher['name']}",
                            [PBM, "notification", "matcher", "create", matcher["name"], *flags(options)])
                continue
            changed = differences(options, live[matcher["name"]])
            if changed:
                self.change(f"update matcher {matcher['name']}: {', '.join(sorted(changed))}",
                            [PBM, "notification", "matcher", "update", matcher["name"], *flags(changed)])

    def apply(self, description):
        self.check = bool(description.get("check"))
        acls = description.get("acls", [])
        self.datastores(description.get("datastores", []))
        self.jobs("prune-job", description.get("prune_jobs", []))
        self.jobs("verify-job", description.get("verify_jobs", []))
        self.users(description.get("users", []))
        self.acls([a for a in acls if "!" not in a["auth_id"]])
        self.openid(description.get("openid", []))
        self.webhooks(description.get("webhooks", []))
        self.matchers(description.get("matchers", []))
        # Last: what generates a secret, then what needs the token to exist (its rights).
        self.tokens(description.get("tokens", []))
        self.acls([a for a in acls if "!" in a["auth_id"]])
        return self.answer()

    def answer(self, error=None):
        answer = {"changed": bool(self.actions) and not self.check, "actions": self.actions, "secrets": self.secrets}
        if error is not None:
            answer.update(failed=True, msg=error)
        return answer


def main():
    server = Server()
    try:
        description = json.load(sys.stdin)
        answer = server.apply(description)
    except Failure as error:
        answer = server.answer(str(error))
    except Exception as error:  # noqa: BLE001 - an unexpected answer of the CLI must not lose a generated secret
        answer = server.answer(f"{type(error).__name__}: {error}")
    print(json.dumps(answer))
    return 1 if answer.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
