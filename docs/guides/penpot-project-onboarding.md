---
title: Penpot project onboarding
description: 'How an independent project uses the shared Penpot over MCP: team, automation identity, key in its own Phase application, Claude Code entry, validation, rotation'
published: true
tags:
- guide
- current
- penpot
- mcp
- claude-code
- phase
- onboarding
editor: markdown
date: '2026-12-21T00:00:00.000Z'
dateCreated: '2026-12-21T00:00:00.000Z'
---

# Penpot project onboarding

> **ID:** GUIDE-penpot-project-onboarding · **Type:** guide · **Status:** current · **Updated:** 2026-12-21 · **Source:** Homelab/homelab-iac · commit [e7945b6e14f2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/e7945b6e14f2e851ac2c730e488257a1763fd241/docs/guides/penpot-project-onboarding.md) · `docs/guides/penpot-project-onboarding.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/penpot-project-onboarding.md)
>
> **Related:** [Penpot](/docs/guides/penpot) · [Penpot agent sessions](/docs/guides/penpot-agent-sessions) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)

This guide is for an **independent project** that wants its agents to work in the shared Penpot
(`https://penpot.doku-lab.net`, 2.20.0) through the official MCP server. It covers the project's own team, its own
automation identity, its own MCP key, and the Claude Code entry that uses that key. It names no existing project. In
the commands, `<project>` is the project's short name and `<application>` is its Phase application.

How Penpot itself runs (deployment, sign-in, invitations without mail, lost access) is in the
[Penpot guide](/docs/guides/penpot). Running Penpot without anyone at the browser is a separate piece of work: see
[Unattended operation](#unattended-operation).

## How the MCP integration works (2.20.0)

Read this first: it explains most of the limits below.

- **A browser tab does the work.** The MCP server at `https://penpot.doku-lab.net/mcp/stream` (Streamable HTTP) has
  no access to Penpot's data. Each tool call is forwarded over a WebSocket (`/mcp/ws`) to the Penpot plugin running in
  a browser tab. The plugin runs the call there as the profile signed in to that tab. Without a connected tab, no tool
  can touch a design.
- **The key is the boundary.** Each Penpot profile has one MCP key. The plugin presents the key of the profile signed
  in to its tab. The server pairs a client with a plugin connection that presented the same key. It does **not** check
  the key with Penpot's backend.
- **A key has the profile's full power.** The plugin can do everything the profile may do, including creating,
  moving and trashing that profile's teams, projects and files. Projects are kept apart by **profile and team
  membership**, not by the key. Treat a key like the profile's password.
- **One key, many sessions.** Each tab connected under a key is a *session* with its own id. That id changes on
  every page load. With two sessions under one key, a tool call must name its `sessionId`.

The four tools in our remote setup are `execute_code` (JavaScript run in the tab with the Plugin API), `high_level_overview`,
`penpot_api_info` and `export_shape` (PNG or SVG returned inline). `import_image` is not offered (no file access in
remote mode); `execute_code` can import an image by URL or bytes instead.

## 1. A Penpot team for the project

The project's **owner** is a person with a Penpot profile: they sign in once with *OpenID*, after the operator has
added them to `penpot-users` in Authentik (see the Penpot guide: [A new person](/docs/guides/penpot#a-new-person)).

1. The owner creates a **team** for the project, named after the project. Penpot makes the creator the team's owner.
2. The project's files and projects live in that team, under the owner's account. The owner keeps ownership. The
   automation identity (next step) is a **member**, never the owner, so removing it never removes a file.
3. People who design with the project are invited to that team by their address after their first sign-in (see the
   Penpot guide: [Invitations](/docs/guides/penpot#invitations)). Give them the *editor* role, or *viewer* for review only.

## 2. The project's automation identity

The agents act as a dedicated Penpot profile, never as a person and never as the local administrator.

1. **The lead creates the profile** with a password. The same target creates the local administrator: it creates any
   password profile, and the password comes from the environment variable `PENPOT_ADMIN_PASSWORD` despite its name:

   ```sh
   PENPOT_ADMIN_PASSWORD=<the identity's password, from the project's Phase application> \
     make penpot-admin PENPOT_ADMIN_APPROVED=yes PENPOT_ADMIN_ACTION=create \
       PENPOT_ADMIN_NAME="<project> automation" PENPOT_ADMIN_EMAIL=<address>
   ```

   Run it with the password injected by the store, never typed on a command line that the shell keeps. The address
   is one that **no Authentik account holds**, now or later. Penpot matches an OpenID sign-in to a profile by its
   address, so an Authentik account with the same address could sign in as the identity (see the Penpot guide:
   [The administrator's address](/docs/guides/penpot#the-administrators-address)). The address is not a secret, but it is
   written neither to a repository nor to OpenProject.
2. **The password goes into the project's own Phase application** (step 4), next to the key. The identity is not in
   Authentik and signs in with *address and password*.
3. **The owner invites the identity to the project's team only**, as *editor* (*Team settings → Invitations*, by its
   address). The profile exists, so the invitation takes effect at once, with no mail. Invite it to nothing else. Its
   own default team stays empty.

## 3. The MCP key

Signed in as the identity:

1. Open *Settings → Integrations*, turn MCP on, and create the key. Choose an **expiry** (for example 60 days) and
   put the date in the project's calendar.
2. Copy the value straight into the project's Phase application (next step), and nowhere else.

Things to know:

- **One key per profile.** Creating a key deletes the profile's earlier ones. Every client of that identity then
  needs the new value.
- **Prefer a key created in the interface.** It expires when you chose. A key handed out by the MCP OAuth flow
  (`/api/mcp/oauth`) has **no expiry**.
- **Revoking.** *Regenerate* (the old key stops at once), delete the key, or turn MCP off for the profile.

## 4. Storing the key in the project's Phase application

The key and the identity's password are the project's credentials and belong to the **project's own** Phase
application, never to a shared path of this program and never in a repository.

- Suggested variable names: `PENPOT_MCP_KEY` (the key) and `PENPOT_AUTOMATION_PASSWORD` (the identity's password).
- Reading them takes a **Phase service account scoped to that application only**. Its token is the one credential the
  project's agent session holds. It goes to the session from the environment (`PHASE_SERVICE_TOKEN` for the Phase
  CLI), not from a file under source control.
- Agents of this program's other repositories, and the program's worker sessions, never get either value: workers hold
  no credential except their OpenProject token.

## 5. The Claude Code client entry

Configure the server **in the project's repository** (project scope: `.mcp.json` at its root), never in a user's or
the machine's global configuration: the opt-in is per repository. The key is referenced, not written:

```json
{
  "mcpServers": {
    "penpot": {
      "type": "http",
      "url": "https://penpot.doku-lab.net/mcp/stream",
      "headers": { "Authorization": "Bearer ${PENPOT_MCP_KEY}" }
    }
  }
}
```

- Claude Code expands `${PENPOT_MCP_KEY}` from its environment when it connects, so the file holds no secret and can
  be committed.
- Start the session with the key in its environment, for example
  `phase run --app <application> --env <environment> -- claude`. Do not export the key in a shell profile.
- The same entry from the command line, with single quotes so that the shell does not expand the variable:
  `claude mcp add --scope project --transport http penpot https://penpot.doku-lab.net/mcp/stream --header 'Authorization: Bearer ${PENPOT_MCP_KEY}'`.
  With double quotes the shell would write the key's value into `.mcp.json`.
- Claude Code asks once whether to trust a project-scoped server. Accept it in the project's own session.
- Check: `claude mcp list` shows `penpot` as connected, and `/mcp` in a session lists its four tools.

## 6. Activating the plugin in a tab

Someone opens a browser **signed in as the identity** (step 2), then:

1. Open the project's file in the workspace.
2. In the main menu choose **MCP server → Connect**. The plugin connects to `/mcp/ws` with the profile's key.
3. If more than one tab of the identity is connected, take this tab's id from **MCP server → Copy session ID** and
   give it to the agent that works in this file.

*Connect* is **never remembered**. It must be done again after every page load, browser restart or tab reopening, and
each time the session id is new. The browser must stay open while the agent works. Use a browser profile kept for the
identity, not a person's own profile, so that the person's cookies and the identity's never mix.

## 7. Validation in five levels

Run them in order. Each level assumes the previous one passed.

| Level | What | How | Expected |
|---|---|---|---|
| 1 | Server reachable | `curl -s -o /dev/null -w '%{http_code}\n' https://penpot.doku-lab.net/mcp/stream`, then the same for `/mcp/ws` | `401` for `/mcp/stream` (with a `WWW-Authenticate` header pointing to the resource metadata), `426` for `/mcp/ws` (it wants a WebSocket). Both verified on 2.20.0 |
| 2 | Authentication | the Claude Code session of step 5: `claude mcp list`, then `/mcp` | `penpot` connected, four tools listed. Before *Connect*, a tool call answers `No Penpot sessions are connected…`: the key is accepted, but no tab serves it |
| 3 | Plugin connected | ask the agent to run `execute_code` with `return { user: penpot.currentUser.name, file: penpot.currentFile.name }` | the identity's name and the file opened in step 6 |
| 4 | Design manipulation | ask the agent to create a board with a rectangle and a text on a scratch page, read them back, change the colour, export the board with `export_shape`, then delete the scratch page | each step answers within seconds. The exported image shows the change, and the change is visible in the tab |
| 5 | Unattended manipulation | the same as level 4 with nobody at the browser: a design session's `start` and `connect` instead of step 6 ([Unattended operation](#unattended-operation)) | built (#696); `scripts/penpot-session-validate.py` runs it with the test identity, not measured yet |

Levels 1 to 4 were observed on 2.20.0 with a test identity, disposable files and a scripted MCP client over
Streamable HTTP (#696). The Claude Code commands of levels 2 to 4 are the documented equivalents and were not run for
this guide.

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| `No Penpot sessions are connected…` | no tab of this key is connected: *Connect* not clicked, the tab reloaded or closed, the browser stopped | open the file, **MCP server → Connect** again, give the new session id to the agent |
| `Multiple Penpot sessions are connected…` with a list | two tabs (or browsers) of the same identity are connected, and the call named no session | pass `sessionId` explicitly, taken from *Copy session ID* of the intended tab. With a single session the id is optional, which is the unsafe case: pass it always, so that a second tab opened later never receives the call |
| a long call fails after about two minutes | the tool limit is 120 s per call | split the work into smaller calls (one board or one component at a time) |
| two agents get each other's results or variables | they share one tab: the plugin runs every call of a tab in one shared context (upstream issue 13896) | **one agent per tab**. A second agent opens its own tab, and so gets its own session id |
| a write is refused on another page | writes apply only to the active page | the agent opens the page first (`penpot.openPage`) |
| the workspace turns read-only | saves failed (network, server) | reopen the file, then *Connect* again |
| the server refuses the client although a key is configured | the variable not set in the session (`401`, as with no key), or a wrong or regenerated key (the exact answer to a wrong key is not verified) | check the session's environment without printing the value (`test -n "$PENPOT_MCP_KEY"`), regenerate if in doubt (rotation below) |
| calls stop after a server restart | the plugin reconnects by itself (from 1 s up to 30 s between attempts) and keeps its session id | wait half a minute. If it does not come back, reload, *Connect*, new session id |

## Recovery

- **Tab or browser closed**: what was saved stays (the plugin waits for each call's changes to be saved before it
  answers). Reopen the file,
  *Connect*, hand out the new session id. A call that was running when the tab closed fails with `The plugin
  connection closed before the task finished`, and the agent must check what was applied before it repeats anything.
- **Sign-in expired**: a browser sign-in lasts 168 hours without use and 720 hours at most. Sign in again as the
  identity with its password from the project's Phase application.
- **Key lost or exposed**: regenerate it (below). The old one stops at once.
- **Identity locked out** (password lost): the lead sets it again with `make penpot-admin … PENPOT_ADMIN_ACTION=reset`,
  the same way as for the administrator (see the Penpot guide: [Lost access](/docs/guides/penpot#lost-access)), with the
  password from the project's application.
- **Files**: they belong to the owner's team. Removing or recreating the identity does not touch them.

## Rotation and revocation

- **Rotate** before the key expires, or at once if it may have leaked: signed in as the identity, *Settings →
  Integrations → Regenerate*. Store the new value in the project's Phase application, then restart the project's
  agent sessions so they read it.
- **Revoke** an identity: delete its key or turn MCP off, then remove it from the project's team. Disabling the
  profile itself is the lead's step.
- **Revoke one project's access entirely**: as above, and delete the Phase service account that reads the
  application.

## Unattended operation

A **design session** keeps the tab without a person: a supervised headless Chromium on agent-compute-01, signed in as
the project's identity, one tab per file, connected and checked before an agent gets its session id
([Penpot agent sessions](/docs/guides/penpot-agent-sessions), #696). What changes for the project:

1. The lead registers the project (`ansible/vars/penpot-sessions.yml`: the key, the project agent's Unix account as
   consumer, the store path and names of the identity's address, password and key) and stores the credentials for the
   session's unit. The project's agent never receives the password.
2. The agent replaces [step 6](#6-activating-the-plugin-in-a-tab) by `penpot-session start <project> <file-id>`, then
   `penpot-session connect <project> <file-id>`: the first line is the session id to pass as `sessionId` on every call.
   It keeps its client entry of [step 5](#5-the-claude-code-client-entry) and its key from its own store.
3. It releases the tab when done (`penpot-session release … --lease <L>`). A reload of the tab ends the lease and the
   session id: `connect` again.

Until the lead has registered the project and run the live validation, an agent uses Penpot only while someone keeps a
tab connected as in step 6.

## What this setup does not give

- No service identity: the identity is an ordinary profile, with everything a profile may do in its teams.
- No check of the key by the backend: anyone who holds the key and can reach the server pairs with that identity's
  connected tabs.
- No isolation between two agents in one tab, and no queueing: one agent per tab.
- No headless, browser-independent mode in 2.20.0 (upstream issue 12760 is open).
