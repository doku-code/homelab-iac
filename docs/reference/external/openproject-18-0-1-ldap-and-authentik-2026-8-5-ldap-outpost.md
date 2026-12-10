---
title: OpenProject 18.0.1 LDAP and Authentik 2026.8.5 LDAP outpost
description: OpenProject 18.0.1 CE LDAP sign-in (no Enterprise gate, env-seeded connection, TLS, mappings) against Authentik 2026.8.5's LDAP outpost (deployment, token, bind flow, search right)
published: true
tags:
- api-reference
- current
- reference
- external
- openproject
- authentik
- ldap
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-09T00:00:00.000Z'
---

# OpenProject 18.0.1 LDAP and Authentik 2026.8.5 LDAP outpost

> **ID:** REF-openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [4567a7df4127](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/4567a7df41276c9139d0a3e0721edc0198a9ac4d/docs/reference/external/openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost.md) · `docs/reference/external/openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/openproject-18-0-1-ldap-and-authentik-2026-8-5-ldap-outpost.md)
>
> **Related:** [OpenProject Community Edition](/docs/guides/openproject) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [OpenProject 18.0.1 Helm chart 15.0.0 external PostgreSQL Garage MCP](/docs/reference/external/openproject-18-0-1-helm-chart-15-0-0-external-postgresql-gar)

## Purpose

OpenProject signs people in with their Authentik username and password over LDAPS (work package #324, the operator's
decision of 2026-12-09), because OpenID Connect and SAML are Enterprise features. Used by
`services/openproject/values.yaml` (the connection), `services/authentik/blueprints/homelab-openproject.yaml` (the
provider side) and `ansible/roles/authentik` (the outpost). How it is run: [guide](/docs/guides/openproject).

Sources read on 2026-12-09 at the tagged sources (paths below are inside each repository at that tag). Labels:
\[verified: source\] read in the code or the publisher's documentation at the tag; \[inferred\]; \[unverified\].

## Endpoint or function

- OpenProject: the environment variables `OPENPROJECT_SEED_LDAP_<NAME>_<KEY>` read by `EnvData::LdapSeeder`, and the
  sign-in through `LdapAuthSource#authenticate` (below). \[verified: source\]
- Authentik: the LDAP outpost's LDAPS listener (container port 6636) and its bind and search, configured by the
  blueprint models `authentik_providers_ldap.ldapprovider`, `authentik_outposts.outpost`, `authentik_core.token`,
  `authentik_crypto.certificatekeypair`. \[verified: source\]

## Parameters

The seed keys are in the table under "Seeding the connection from the environment"; the provider's fields used are
`authorization_flow` (bind flow), `invalidation_flow`, `base_dn`, `certificate`, `bind_mode`/`search_mode`
(`direct`), `mfa_support` (`authentik/providers/ldap/models.py`).

## Request

A sign-in is two simple binds and one search over LDAPS: bind as the service account, search
`(&(cn=<login>)(memberOf=cn=openproject-users,ou=groups,<base>))` under `ou=users,<base>`, bind as the found DN with
the typed password (OpenProject's side, below).

## Response

The user entry the outpost returns (attributes under "Directory the LDAP outpost serves"); a refused bind is
`invalidCredentials` (wrong password or flow failure) or `insufficientAccessRights` (application policy refuses).

## Usage example

`services/openproject/values.yaml` (`OPENPROJECT_SEED_LDAP_AUTHENTIK_*`) and
`services/authentik/blueprints/homelab-openproject.yaml` are the project's whole use.

## OpenProject 18.0.1

### Is LDAP sign-in an Enterprise feature?

No. \[verified: source\]

- The sign-in path has no Enterprise check: `User.try_authentication_and_create_user` (`app/models/user.rb`) calls
  `LdapAuthSource.authenticate` for every connection with `onthefly_register`; it is refused only when the password
  login policy is `none` (`Users::PasswordLogin`, `app/models/users/password_login.rb`; the default is `all`).
  `LdapAuthSource` (`app/models/ldap_auth_source.rb`), `Ldap::BaseService` / `PostLoginSyncService`
  (`app/services/ldap/`) and `LdapAuthSourcesController` contain no `EnterpriseToken` or `allows_to?` call.
- What is gated is the **group synchronisation** module: `LdapGroups::SynchronizationJob` returns unless
  `EnterpriseToken.allows_to?(:ldap_groups)` (`modules/ldap_groups/app/workers/ldap_groups/synchronization_job.rb:31`),
  its controllers use `guard_enterprise_feature(:ldap_groups, …)`, and the menu entry carries
  `enterprise_feature: "ldap_groups"`. The env seeder calls that job; without a token it does nothing. We configure no
  group filter.

### Seeding the connection from the environment

`Setting.seed_ldap` (`config/constants/settings/definition.rb`: `format: :hash`, `string_values: true`, not writable)
is read from `OPENPROJECT_SEED_LDAP_<NAME>_<KEY>`. In the key part a single underscore separates path segments and a
double underscore is a literal underscore; segments are lower-cased (`hash_path`, same file). `EnvData::LdapSeeder`
(`app/seeders/env_data/ldap_seeder.rb`) runs in the seeder at **every** seed (`RootSeeder#seed_env_data`), creates or
updates the `LdapAuthSource` named `<name>`, and refuses unknown keys. Its keys and what they set:

| Variable suffix | Attribute | Notes |
|---|---|---|
| `HOST`, `PORT` | `host`, `port` | |
| `SECURITY` | `tls_mode` | `plain_ldap`, `simple_tls` (LDAPS), `start_tls` |
| `TLS__VERIFY` | `verify_peer` | default true |
| `TLS__CERTIFICATE` | `tls_certificate_string` | PEM, one or several certificates, added to the system store |
| `SYNC__USERS` | `onthefly_register` | **creates the account at the first sign-in**; default false |
| `FILTER` | `filter_string` | RFC 2254, ANDed with `(<login attribute>=<login>)` |
| `BASEDN`, `BINDUSER`, `BINDPASSWORD` | `base_dn`, `account`, `account_password` | the password is stored encrypted |
| `LOGIN__MAPPING`, `FIRSTNAME__MAPPING`, `LASTNAME__MAPPING`, `MAIL__MAPPING` | `attr_*` | at most 30 characters each |
| `ADMIN__MAPPING` | `attr_admin` | **exists**: the attribute's first value is cast with ActiveRecord's boolean type (`"TRUE"` true, `"FALSE"` false; missing → false) |
| `GROUPFILTER_<name>_*` | group filters | Enterprise (above); not used |

A connection seeded this way is read-only in the interface (`prevent_editing_when_seeded`). Removing the variables does
not delete it.

**Missing values** (`app/seeders/env_data/ldap_seeder.rb`): the seeder runs when any `OPENPROJECT_SEED_LDAP_*` variable
is set (`applicable?`: `Setting.seed_ldap.present?`); `upsert_settings` copies each value as given, a missing one as
`nil` (`account_password = options["bindpassword"]`, `tls_certificate_string = options["tls_certificate"].presence`),
then `save!`. The model requires only `host`, `port` and `attr_login` (`app/models/ldap_auth_source.rb`, `validates ...
presence: true`). So variables without the Secret's two keys create a connection without bind password and
certificate (it fails closed at TLS verification), and the Secret's two keys without the inline variables make `save!`
raise and the seeder fail. \[verified: source\]

**Deleting the connection**: `LdapAuthSourcesController#destroy` deletes it only `if @ldap_auth_source.users.empty?`,
otherwise warns `notice_wont_delete_auth_source`; deletion is not blocked for a seeded connection (only `update` is).
\[verified: source\]

**Periodic synchronisation**: `Ldap::SynchronizationJob` runs daily at 23:30 (`config/initializers/cronjobs.rb`) unless
`ldap_users_disable_sync_job`; for every account of each connection `Ldap::SynchronizeUsersService` repeats the search
and updates names, mail and `admin` of the accounts it finds. Accounts it does not find are locked (and found locked
ones re-activated) only with `ldap_users_sync_status` (`OPENPROJECT_LDAP__USERS__SYNC__STATUS`), default `false`
(`config/constants/settings/definition.rb`). A locked account's API tokens are refused ("The user account is
locked", `lib_static/open_project/authentication/strategies/warden/user_api_token.rb`). \[verified: source\]

### What a sign-in does

`LdapAuthSource#authenticate` (`app/models/ldap_auth_source.rb`): bind with `BINDUSER`/`BINDPASSWORD`, search `BASEDN`
for `(&(<login attr>=<login>)<filter>)`, then bind as the found DN with the typed password; on success
`Ldap::PostLoginSyncService` creates the user (`Users::CreateService` as the system user, which may set `admin`) or
updates names, mail and `admin` from the mapped attributes at every sign-in. `onthefly_user` returns nothing when any
user with that login exists, and the user model requires a unique mail and non-blank first and last names
(`app/models/user.rb`), so a clash or a blank name makes the creation fail ("could not be created" in the log).
\[verified: source\]

**TLS** with `TLS__VERIFY=true`: `verify_mode: VERIFY_PEER` and a store of the system paths plus `TLS__CERTIFICATE`;
net-ldap 0.21.0 (`Gemfile.lock`) applies these with `SSLContext#set_params` and sets the socket's `hostname`
(`lib/net/ldap/connection.rb`, `wrap_with_ssl`), and Ruby's `set_params` defaults include `verify_hostname: true`, so
the certificate must name the host OpenProject connects to (an IP SAN for an address). \[verified: source\] for the
OpenProject and net-ldap code; Ruby's default \[verified: Ruby openssl documentation\], not exercised live \[unverified\].

## Authentik 2026.8.5

### Directory the LDAP outpost serves

Users are `cn=<username>,ou=users,<base DN>`, groups `cn=<name>,ou=groups,<base DN>`, lower-cased
(`internal/outpost/ldap/utils.go`, `refresh.go`). A user entry (`internal/outpost/ldap/entries.go`) carries `cn`,
`sAMAccountName` (username), `uid`, `name`, `displayName` and `sn` (all three the full name), `mail`, `memberOf`,
`ak-active` and `ak-superuser` (`TRUE`/`FALSE`), POSIX attributes, and the user's own attributes, which win over these
defaults (`utils.MustHaveAttribute` only adds a missing name). **There is no given-name attribute** unless the user
carries one. `memberOf` equality filters are passed to the API (`utils/utils_user.go`). \[verified: source\]

### Deployment without a Docker socket, and its token

The publisher's "Manual Outpost deployment in Docker Compose"
(`website/docs/add-secure-apps/outposts/manual-deploy-docker-compose.mdx`): image `ghcr.io/goauthentik/ldap:<tag>`
matching the server, ports 3389 (LDAP) and 6636 (LDAPS), environment `AUTHENTIK_HOST`, `AUTHENTIK_INSECURE`,
`AUTHENTIK_TOKEN` (`internal/config/struct.go`; the entrypoint refuses to start without host or token). The image runs
as user 1000 and has its own `HEALTHCHECK` (`/ldap healthcheck`, a local request; `lifecycle/container/ldap.Dockerfile`).
An outpost without a service connection is not deployed by Authentik. \[verified: source\]

The token: when an outpost is created, `outpost_post_save` (`authentik/outposts/signals.py`) creates its service
account (`internal_service_account`, name `Outpost <name> Service-Account`) and an API token with identifier
`ak-outpost-<pk>-api` and a random key, not expiring (`Outpost.token`, `authentik/outposts/models.py`). In a blueprint
the token serializer accepts `key` (`authentik/core/api/tokens.py`, blueprint context only) and requires `user` and
`intent`, so a blueprint entry identified by that identifier can set the key from `!Env`; `!Format` with `!KeyOf` of
the outpost gives the identifier (`authentik/blueprints/v1/common.py`). \[verified: source\]; that the outpost then
connects with the store's value \[unverified until deployed\].

### LDAPS certificate

The outpost serves the provider's `certificate` key pair (`internal/outpost/ldap/ldap_tls.go`; with one provider its
key pair, else a generated default). A blueprint can create a `certificatekeypair` whose data come from files with
`!File` (read by the worker that applies blueprints). \[verified: source\]

### Bind flow and a second factor

A bind runs the provider's `authorization_flow` (the "bind flow") through the outpost's flow executor, then checks the
application's policies (`OutpostsLdapAccessCheck`) and records whether the account may search
(`internal/outpost/ldap/bind/direct/bind.go`). With `mfa_support` true, a password `secret;123456` is split at the last
semicolon: `secret` answers the password stage and `123456` the authenticator-validation stage (TOTP or a static code);
without a semicolon only the password is sent (`internal/outpost/flow/solvers_mfa.go`). WebAuthn or push cannot be
answered over LDAP. An authenticator-validation stage with `not_configured_action: skip` lets an account without a
device of the listed classes through. So an account with only WebAuthn passes this bind flow with its password; an
account with TOTP must append the code; a password containing `;` breaks when `mfa_support` is on. \[verified: source\]

### Search permission

The bind account needs the permission `search_full_directory`, on the provider object or globally
(`authentik_providers_ldap.search_full_directory`): `authentik/providers/ldap/api.py` checks both. Without it a bound
account sees only itself. A blueprint may set a user's `password` and `permissions` (`authentik/core/api/users.py`,
blueprint context only). Users of type `service_account` are not refused by the identification or password stage
(no check of the type there). \[verified: source\]

### Bind flow only for the outpost

`FlowAuthenticationRequirement` (`authentik/flows/models.py`) has `none`, `require_authenticated`,
`require_unauthenticated`, `require_superuser`, `require_redirect`, `require_outpost`, `require_token`. With
`require_outpost` the planner (`authentik/flows/planner.py`, `_check_authentication`) raises
`FlowNonApplicableException` unless the request has an outpost user; `ClientIPMiddleware._get_outpost_override_ip`
(`authentik/root/middleware.py`) sets one only for a request carrying both `X-authentik-remote-ip` and
`X-authentik-outpost-token` whose API token belongs to an `internal_service_account`. The LDAP outpost's flow executor
sends both (`internal/outpost/flow/executor.go`). A browser therefore cannot run such a flow. \[verified: source\]

### Logs of the outpost

Each bind is logged at `info` as `Bind request` with fields `bindDN`, `client` (the connection's remote address),
`requestId` and `took-ms` (`internal/outpost/ldap/bind/request.go`, `internal/outpost/ldap/bind.go`); the password is
not a field. \[verified: source\]

## Known limitations

- Not a redirect: the password is typed into OpenProject and checked against Authentik over LDAPS.
- Authentik's own browser sign-in policies (e.g. WebAuthn) do not apply to the LDAP path; only the bind flow does.
- Removing the seed variables leaves the connection in OpenProject's database, and it cannot be deleted while
  accounts use it.
- The certificate-key pair's private key is stored in Authentik's database (the outpost fetches it from the API).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-09 | read the tagged sources (OpenProject v18.0.1, Authentik version/2026.8.5, net-ldap 0.21.0 gem) | as stated above |
| 2026-12-09 | read again for review round 1: flow authentication requirement, outpost recognition, seeder with missing values, connection deletion, periodic synchronisation, API tokens of locked accounts, outpost bind log | as stated above |
| 2026-12-09 | live bind, LDAPS handshake, token adoption, first sign-in | not verified (no live access; the guide's live order checks each) |
