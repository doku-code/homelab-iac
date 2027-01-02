SHELL := /bin/bash
# openproject-wait's AFTER and STALLED_SEEN never reach a child's environment: Make expands an exported command-line
# variable when it builds one (any $(shell) or recipe), so a `$(...)` in them would run before the recipe refuses it.
unexport AFTER STALLED_SEEN
# FORGEJO_RESTORE_DATE and FORGEJO_RESTORE_COMPARE likewise (forgejo-restore-exercise reads them with $(value) and
# checks them here, in Make). The default comes first: unexport defines a variable it does not know, empty, and a later
# ?= would then keep that.
FORGEJO_RESTORE_COMPARE ?= yes
unexport FORGEJO_RESTORE_DATE FORGEJO_RESTORE_COMPARE
# Every plan digest likewise (#827): it reaches a recipe only through PLAN_SHA256_OF, checked first.
unexport $(filter %PLAN_SHA256,$(.VARIABLES))
# The deployment preflight's variables likewise (#1089): read with $(value), single-quoted, never exported; only the
# marker of a checked run is exported again, by the preflight itself.
unexport DEPLOY_REVISION DEPLOY_REVIEWED_IN DEPLOY_EXPECT DEPLOY_PREFLIGHT_CHECKED
# `make` without a target only lists the entrypoints: setup-controller recreates .venv (--clear) and must be asked for.
.DEFAULT_GOAL := help

# Guard: Make silently ignores a variable no recipe reads, so `make dns-configure DNS_ANSIBLE_ARGS=--check` once
# applied for real (2026-12-04). A variable named *_ARGS given on the command line (or *_ANSIBLE_ARGS, *_PLAN_ARGS
# in the environment; Ansible's own ANSIBLE_SSH_ARGS and the like are left alone) that this Makefile never reads
# is refused before any recipe runs. Targets with a pass-through read their own
# variable; where there is none, there is no dry run through this Makefile: use the target's plan, if it has one.
KNOWN_ARGS := $(shell grep -o '[$$]([A-Z0-9_]*_ARGS)' $(firstword $(MAKEFILE_LIST)) | tr -d '$$()' | sort -u)
$(foreach v,$(filter %_ARGS,$(.VARIABLES)),$(if $(or $(filter command%,$(origin $(v))),$(and $(filter environment%,$(origin $(v))),$(filter %_ANSIBLE_ARGS %_PLAN_ARGS,$(v)))),$(if $(filter $(v),$(KNOWN_ARGS)),,$(error $(v) is read by no target of this Makefile, so it would be ignored (a dry run that applies). Variables that are read: $(KNOWN_ARGS)))))

# Deployment preflight (#1089, scripts/deploy-preflight.py; guide: engineering-orchestration.md, "Deploying after an
# integration"): when a variable named *_APPROVED is yes, or holds a $ that could make it yes (command line,
# environment, --eval or another -f makefile read before this one), and this checkout holds the gate's records (.local/merge-gate: the lead's main checkout), the run stops
# here, before any recipe (plans and `make -n` included), unless HEAD is the integrated, gated and pushed main, or a
# revision pinned on purpose (DEPLOY_REVISION, DEPLOY_REVIEWED_IN); DEPLOY_EXPECT names what it must contain.
# Elsewhere (CI, the merge gate, a copy, a plain worktree) nothing happens. No switch turns it off: every name below is
# assigned with override (a command line or `make -e` cannot replace it), and a CURDIR not set by Make itself is
# refused. The variables are passed with $(value) (never expanded by Make) and single-quoted. A sub-make of a checked
# run is not checked again: DEPLOY_PREFLIGHT_CHECKED holds the commit and the Make process that checked it, valid only
# for that commit and inside that process.
# Approval variables that deploy nothing, each with its reason (the preflight does not run when only these are yes):
#   LEAD_CLEANUP_APPROVED  removes the lead's own worktrees, branches and caches; it must work after a failed integration
override DEPLOY_PREFLIGHT_EXEMPT := LEAD_CLEANUP_APPROVED
override deploy_preflight_approved := $(strip $(foreach v,$(filter-out $(DEPLOY_PREFLIGHT_EXEMPT),$(filter %_APPROVED,$(.VARIABLES))),$(if $(filter-out default automatic,$(origin $(v))),$(if $(or $(filter yes,$(value $(v))),$(findstring $$,$(value $(v)))),$(v)))))
ifneq ($(deploy_preflight_approved),)
ifneq ($(origin CURDIR),file)
$(error deploy-preflight: CURDIR was set from outside ($(origin CURDIR)), with $(deploy_preflight_approved): refused before any recipe)
endif
endif
ifneq ($(and $(deploy_preflight_approved),$(wildcard $(CURDIR)/.local/merge-gate)),)
override deploy_preflight_q = '$(subst ','\'',$(1))'
override deploy_preflight_out := $(shell python3 -I $(call deploy_preflight_q,$(CURDIR)/scripts/deploy-preflight.py) --repo=$(call deploy_preflight_q,$(CURDIR)) --goals=$(call deploy_preflight_q,$(or $(MAKECMDGOALS),$(.DEFAULT_GOAL))) --revision=$(call deploy_preflight_q,$(value DEPLOY_REVISION)) --reviewed-in=$(call deploy_preflight_q,$(value DEPLOY_REVIEWED_IN)) --expect=$(call deploy_preflight_q,$(value DEPLOY_EXPECT)) --checked=$(call deploy_preflight_q,$(value DEPLOY_PREFLIGHT_CHECKED)))
ifneq ($(firstword $(deploy_preflight_out)),PASS)
$(error deploy-preflight: refused before any recipe ($(deploy_preflight_approved)); the reason is above)
endif
override export DEPLOY_PREFLIGHT_CHECKED := $(wordlist 2,4,$(deploy_preflight_out))
endif

# ─────────────────────────────────────────────
# Controller
# ─────────────────────────────────────────────

VENV := .venv
# CI supplies an explicit standalone interpreter; local setup keeps its default.
CONTROLLER_PYTHON ?= python3
ANSIBLE := $(VENV)/bin/ansible-playbook
# Alertmanager on infra-observability-01, no credential (its firewall admits the workstation): one definition.
ALERTMANAGER_URL := http://192.168.0.55:9093
# The preflight before a memory-heavy manual run in k3s (TASK-130, scripts/run-preflight.py): refused on a critical or a
# capacity alert, a node not Ready, or no schedulable node with room; exit 1 refused, 2 unreadable. No override.
RUN_PREFLIGHT = $(VENV)/bin/python scripts/run-preflight.py --alertmanager "$(ALERTMANAGER_URL)"
INFISICAL_ENV ?= dev
INFISICAL_DOMAIN ?= https://secrets.doku-lab.net
INFISICAL_PROJECT_ID ?= $(shell python3 -c 'import json; print(json.load(open(".infisical.json"))["workspaceId"])')

define INFISICAL_RUN
	@set -euo pipefail; \
	: "$${INFISICAL_CLIENT_ID:?Set INFISICAL_CLIENT_ID in the runtime environment}"; \
	: "$${INFISICAL_CLIENT_SECRET:?Set INFISICAL_CLIENT_SECRET in the runtime environment}"; \
	token="$$(infisical login --silent --plain --domain "$(INFISICAL_DOMAIN)" \
		--method universal-auth \
		--client-id "$$INFISICAL_CLIENT_ID" \
		--client-secret "$$INFISICAL_CLIENT_SECRET")"; \
	infisical run --silent --domain "$(INFISICAL_DOMAIN)" \
		--token "$$token" \
		--projectId "$(INFISICAL_PROJECT_ID)" \
		--env "$(INFISICAL_ENV)" -- $(1)
endef

# Legacy roots must never reach the cluster doku-lab: pve-management .10, pve-core .11, pve-infra .12 and
# pve-lab .16 are fresh installs that reuse old names and addresses, and the old environment (.14) joined
# it as pve-compute on 2026-11-24. .12 stays guarded after pve-infra left the cluster (2026-12-30, #1115): the same
# machine comes back reinstalled. The guard fails closed (#821 review, scripts/legacy-endpoint-guard.py): a target
# passes only when the root's own terraform.tfvars(.json) names proxmox_endpoint as a literal IPv4 address outside
# the cluster and nothing else can decide it (no TF_VAR_proxmox_endpoint or TF_CLI_ARGS*, no *.auto.tfvars or
# *.tf.json, the provider's endpoint var.proxmox_endpoint, no cluster address in the root's *.tf files); a host name,
# a value it cannot read or any failure is a refusal. It cannot see what a secrets wrapper adds inside the recipe.
# The tfstate-*, runner-* and windmill targets (services/windmill/targets.mk) refuse outright after it.
# Plan digests the operator pastes (#827, review G1). Checked in Make, on the raw text ($(value), so a command-line
# value is never expanded either): only 64 lower-case hexadecimal digits pass. GNU Make expands a whole recipe before
# its first line runs, so the check is a shell line that names the variable, never its value, and stays in the
# recipe's order (approvals first); the value reaches the shell only through PLAN_SHA256_OF, empty unless valid,
# and never through the environment (unexported at the top).
#   $(call PLAN_SHA256_REQUIRED,VAR)    refuses unless VAR is a digest
#   $(call PLAN_SHA256_OF,VAR)          VAR's digest, or nothing
HEX_DIGITS := 0 1 2 3 4 5 6 7 8 9 a b c d e f
_hex_strip = $(if $(2),$(call _hex_strip,$(subst $(firstword $(2)),,$(1)),$(wordlist 2,16,$(2))),$(1))
_hex_split = $(if $(2),$(call _hex_split,$(subst $(firstword $(2)),$(firstword $(2)) ,$(1)),$(wordlist 2,16,$(2))),$(1))
IS_SHA256 = $(and $(filter 1,$(words $(1))),$(if $(call _hex_strip,$(1),$(HEX_DIGITS)),,yes),$(filter 64,$(words $(call _hex_split,$(1),$(HEX_DIGITS)))))
PLAN_SHA256_OF = $(if $(call IS_SHA256,$(value $(1))),$(value $(1)))
PLAN_SHA256_REQUIRED = @$(if $(call IS_SHA256,$(value $(1))),true,{ echo "Set $(1) to the 64 lower-case hexadecimal digits printed by the plan" >&2; exit 1; })

# The address of each node of the cluster doku-lab, for the hostkey targets (#827, review G2): one map, the same as
# ansible/inventories/proxmox-hosts.yml (tests/mgmt-control.py compares them). A guest on a node the map lacks is
# refused, and every row is read before the first host key is pinned, so nothing is called with an unknown address.
PVE_NODE_ADDRESSES := {"pve-management":"192.168.0.10","pve-core":"192.168.0.11","pve-compute":"192.168.0.14","pve-lab":"192.168.0.16"}
# $(call PIN_GUEST_HOSTKEYS,<root directory>,<jq path of the hosts>)
# Every root emits its group, its hosts an object, empty without guests: a missing group is a wrong path, refused.
define PIN_GUEST_HOSTKEYS
	@set -euo pipefail; \
	rows="$$($(TOFU) -chdir=$(1) output -json ansible_inventory | \
	  jq -r --argjson pve '$(PVE_NODE_ADDRESSES)' '($(2) // error("$(2): no such group in the output")) | to_entries[] | "\($$pve[.value.proxmox_node | tostring] // error("\(.key): unknown Proxmox node \(.value.proxmox_node | tostring)")) \(.value.vm_id) \(.value.ansible_host)"')"; \
	if [ -n "$$rows" ]; then printf '%s\n' "$$rows" | while read -r node vmid ip; do scripts/pin-guest-hostkey.sh "$$node" "$$vmid" "$$ip"; done; fi
endef

define LEGACY_ENDPOINT_GUARD
	@python3 -I scripts/legacy-endpoint-guard.py "$(1)"
endef
define RETIRED_ROOT
	@echo "$(1) records resources on the retired pve-compute host; its local state is stale and under review (docs/investigations/legacy-inventory.md). Live Terraform operations are refused." >&2; exit 1
endef

.PHONY: \
	setup-controller \
	collections \
	workstations-check \
	workstations-bootstrap \
	workstations-plan \
	workstations-apply \
	workstations-verify \
	guests-check \
	guests-inventory \
	guests-apply \
	runner-check \
	runner-live-check \
	runner-bootstrap-access \
	runner-plan \
	runner-import \
	runner-live-plan \
	runner-configure \
	runner-migration-plan \
	runner-migration-apply \
	runner-migration-bootstrap \
	runner-migration-configure

.PHONY: help install-hooks
help:
	@echo 'homelab-iac: name a target; `make` alone only prints this list. Common entrypoints:'
	@echo '  setup-controller   recreate .venv from scratch (--clear drops the agent tools; reinstall them with'
	@echo '                     .venv/bin/python -m pip install -r requirements-agents.txt), packages, collections'
	@echo '  collections        install the pinned, checksum-verified doku.infra collection'
	@echo '  install-hooks      install .githooks/pre-push: a push to main needs a merge-gate stamp'
	@echo '  docs-maps          regenerate the maps in docs/home.md and docs/hubs/ (docs-maps-check: verify)'
	@echo '  <name>-check       offline validation of a root, its role and Make guards (e.g. mgmt-check)'
	@echo 'Integrating a worker branch (lead only): scripts/lead-integrate.sh <ref> (runs scripts/merge-gate.sh).'
	@echo 'Review worktrees (lead only): make lead-worktree REF=<ref> [WP=<n>] [PURPOSE=review|candidate] (recorded, released by lead-cleanup).'
	@echo 'Cleaning up after it (lead only): make lead-cleanup (status and plan; LEAD_CLEANUP_VERBOSE=yes for the table;'
	@echo '  LEAD_CLEANUP_ARGS="--json" for the plan as JSON; branches: never with the worktrees, make lead-cleanup-apply'
	@echo '  LEAD_CLEANUP_APPROVED=yes LEAD_CLEANUP_ARGS="--delete-branches --name <branch>"; LEAD_CLEANUP_ARGS="workers" for the work area'"'"'s'
	@echo '  caches, LEAD_CLEANUP_ARGS="clones [--days 3] [--keep slug,...]" for finished worker clones); scripts/lead-cleanup.sh --help.'
	@echo 'Every target: grep -E "^[a-z0-9-]+:" Makefile'

install-hooks:
	scripts/install-hooks.sh

# The lead's by-products (TASK-121; worktree lifecycle: work package 590): the repository's secondary worktrees (status
# and plan: counts and sizes per class, failures, what is not examined; LEAD_CLEANUP_VERBOSE=yes adds the per-worktree
# table, LEAD_CLEANUP_ARGS="--json" prints the plan as JSON, LEAD_CLEANUP_ARGS="--days N" the retention delay) and
# the candidate branches (reported; deleted only by LEAD_CLEANUP_ARGS="--delete-branches --name <branch>"), or with
# LEAD_CLEANUP_ARGS="workers [--keep slug,...]" the workers' regenerable caches, or with
# LEAD_CLEANUP_ARGS="clones [--days N] [--keep slug,...]" whole worker clones that are finished, integrated, clean and
# older than N days (default 3), removed through agent-worker.sh remove (#585). lead-cleanup only prints.
# LEAD_CLEANUP_APPROVED=yes is typed on the command line, by anyone who can run make: it marks the step, it authorizes
# nobody.
# The arguments reach the shell single-quoted (each ' escaped) and are only split into words there (globbing off),
# never run as shell text: a branch name may hold $, ;, | or a backquote. A name that came from a worker: call the
# script directly, quoted.
LEAD_CLEANUP_QUOTED = '$(subst ','\'',$(LEAD_CLEANUP_ARGS))'
.PHONY: lead-cleanup lead-cleanup-apply local-layout
# Read-only: what is out of place in .local/ (docs/guides/local-folder.md).
local-layout:
	@$(VENV)/bin/python scripts/local-layout.py

LEAD_CLEANUP_VERBOSE_FLAG = $(if $(filter yes,$(LEAD_CLEANUP_VERBOSE)), --verbose)
lead-cleanup:
	@set -f; args=$(LEAD_CLEANUP_QUOTED); scripts/lead-cleanup.sh $$args$(LEAD_CLEANUP_VERBOSE_FLAG)

lead-cleanup-apply:
	@test "$(LEAD_CLEANUP_APPROVED)" = yes || (echo "Read make lead-cleanup first; then LEAD_CLEANUP_APPROVED=yes"; exit 1)
	@set -f; args=$(LEAD_CLEANUP_QUOTED); scripts/lead-cleanup.sh $$args --apply$(LEAD_CLEANUP_VERBOSE_FLAG)

# A review or preparation worktree of the lead's (work package 590), made and recorded by lead-integrate.sh prepare under
# the integration directory ($LEAD_WORKTREES_ROOT/<repository>, else .local/integrate/; never by hand): its path is printed; lead-cleanup releases it after the retention delay. REF, WP and
# PURPOSE reach the script single-quoted, as one word each.
.PHONY: lead-worktree
lead-worktree:
	@test -n "$(REF)" || (echo "lead-worktree needs REF=<ref> [WP=<n>] [PURPOSE=review|candidate]" >&2; exit 1)
	@scripts/lead-integrate.sh prepare '$(subst ','\'',$(REF))'$(if $(WP), --wp '$(subst ','\'',$(WP))')$(if $(PURPOSE), --purpose '$(subst ','\'',$(PURPOSE))')

setup-controller:
	"$(CONTROLLER_PYTHON)" -m venv --clear $(VENV)
	$(VENV)/bin/python -m pip install -r requirements-controller.txt
	$(VENV)/bin/python -m pip install --isolated --require-hashes --no-deps --only-binary :all: -r requirements-doku.txt
	$(MAKE) --no-print-directory third-party-collections
	$(MAKE) --no-print-directory collections

# The third-party collections come from galaxy.ansible.com at run time, in CI and in every merge gate run (each has a
# fresh HOME). A reset connection failed a gate on 2026-12-08 (TASK-119): the install is tried up to
# GALAXY_INSTALL_ATTEMPTS times, GALAXY_RETRY_PAUSE seconds apart; a rerun keeps what an attempt already installed.
# When every attempt failed, the same versions are installed once from the collections' own Git repositories at pinned
# commits (collections/git-sources.yml): Galaxy's outage of 2026-12-27 stopped every gate for hours.
GALAXY_INSTALL_ATTEMPTS ?= 3
GALAXY_RETRY_PAUSE ?= 15
.PHONY: third-party-collections
third-party-collections:
	@case "$(GALAXY_INSTALL_ATTEMPTS)" in ''|*[!0-9]*|0*) echo "third-party-collections: GALAXY_INSTALL_ATTEMPTS must be a whole number from 1 ('$(GALAXY_INSTALL_ATTEMPTS)')" >&2; exit 2;; esac; \
	attempt=1; until $(VENV)/bin/ansible-galaxy collection install -r collections/requirements.yml -p "$(THIRD_PARTY_COLLECTIONS_DIR)"; do \
		if [ "$$attempt" -ge "$(GALAXY_INSTALL_ATTEMPTS)" ]; then echo "third-party-collections: ansible-galaxy failed $$attempt times; from the pinned Git sources (collections/git-sources.yml)" >&2; \
			$(VENV)/bin/python scripts/galaxy-fallback.py > "$(VENV)/galaxy-fallback.yml" && $(VENV)/bin/ansible-galaxy collection install -r "$(VENV)/galaxy-fallback.yml" -p "$(THIRD_PARTY_COLLECTIONS_DIR)"; exit $$?; fi; \
		echo "third-party-collections: ansible-galaxy failed (attempt $$attempt of $(GALAXY_INSTALL_ATTEMPTS)); again in $(GALAXY_RETRY_PAUSE) s" >&2; \
		sleep "$(GALAXY_RETRY_PAUSE)"; attempt=$$((attempt + 1)); \
	done

# Third-party collections (collections/requirements.yml) stay in the user's default location, named explicitly:
# ansible.cfg searches ansible/collections first, which would otherwise be ansible-galaxy's default target, and
# that directory holds only DokuLab's checksum-verified releases (tests/collection-adoption.py).
THIRD_PARTY_COLLECTIONS_DIR := $(HOME)/.ansible/collections
# DokuLab's own collections (ansible/requirements.yml): each release asset is downloaded once into
# COLLECTIONS_CACHE, kept only if its SHA-256 equals `sha256`, then installed (always from the verified file,
# --force, so whatever else was installed there is replaced) into COLLECTIONS_DIR, which ansible.cfg's
# collections_path searches first; the installed FILES.json must equal `files_sha256` (ansible-galaxy checks
# every file against FILES.json while installing). Every live target that runs a playbook using doku.infra
# runs this target ($(COLLECTIONS_STEP)) after its approval gates; anything else installed there is refused. No credentials: the release assets are public. Dependencies
# come from the ansible package and collections/requirements.yml.
# The step every live target runs after its approval gates; the offline Make-guard tests replace it with a
# command that only records the call (tests/collection-adoption.py checks the default and every use).
COLLECTIONS_STEP ?= $(MAKE) --no-print-directory collections
COLLECTIONS_REQUIREMENTS := ansible/requirements.yml
COLLECTIONS_CACHE := .local/collections
COLLECTIONS_DIR := ansible/collections
collections:
	@set -euo pipefail; mkdir -p "$(COLLECTIONS_CACHE)"; \
	pins="$$($(VENV)/bin/python -c 'import sys, yaml; [print(c["name"], c["sha256"], c["files_sha256"]) for c in yaml.safe_load(open(sys.argv[1]))["collections"]]' "$(COLLECTIONS_REQUIREMENTS)")"; \
	while read -r url sha256 files_sha256 <&3; do \
		case "$$url" in https://*) ;; *) echo "$$url: only https release assets are allowed" >&2; exit 1;; esac; \
		[[ "$$sha256" =~ ^[0-9a-f]{64}$$ && "$$files_sha256" =~ ^[0-9a-f]{64}$$ ]] || { echo "$$url: sha256 or files_sha256 missing or malformed" >&2; exit 1; }; \
		asset="$${url##*/}"; namespace="$${asset%%-*}"; rest="$${asset#*-}"; name="$${rest%%-*}"; \
		file="$(COLLECTIONS_CACHE)/$$asset"; \
		if ! printf '%s  %s\n' "$$sha256" "$$file" | sha256sum --check --status >/dev/null 2>&1; then \
			curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 -o "$$file.part" "$$url" </dev/null; \
			printf '%s  %s\n' "$$sha256" "$$file.part" | sha256sum --check --status || \
				{ rm -f "$$file.part"; echo "$$url: SHA-256 differs from $(COLLECTIONS_REQUIREMENTS); refused" >&2; exit 1; }; \
			mv -f "$$file.part" "$$file"; \
		fi; \
		echo "verified $$file sha256:$$sha256"; \
		$(VENV)/bin/ansible-galaxy collection install --no-deps --force -p "$(COLLECTIONS_DIR)" "$$file" </dev/null; \
		printf '%s  %s\n' "$$files_sha256" "$(COLLECTIONS_DIR)/ansible_collections/$$namespace/$$name/FILES.json" | sha256sum --check --status || \
			{ echo "$$namespace.$$name: installed FILES.json differs from files_sha256 in $(COLLECTIONS_REQUIREMENTS)" >&2; exit 1; }; \
		echo "verified $$namespace.$$name FILES.json sha256:$$files_sha256"; \
		pinned="$${pinned:-} $$namespace/$$name"; \
	done 3<<<"$$pins"; \
	for dir in "$(COLLECTIONS_DIR)"/ansible_collections/*/*/; do \
		installed="$${dir%/}"; installed="$${installed#$(COLLECTIONS_DIR)/ansible_collections/}"; \
		case " $$pinned " in *" $$installed "*) ;; *) echo "$(COLLECTIONS_DIR): $$installed is not pinned in $(COLLECTIONS_REQUIREMENTS); remove it, only verified DokuLab releases belong there" >&2; exit 1;; esac; \
	done

TAILSCALE_DIR := terraform/stacks/pve-tailscale-routers
TAILSCALE_AUTH := $(VENV)/bin/python scripts/tailscale-proxmox.py
.PHONY: tailscale-check tailscale-plan tailscale-apply tailscale-configure
tailscale-check:
	$(VENV)/bin/python tests/tailscale-routers.py
	$(ANSIBLE) --syntax-check ansible/playbooks/configure-tailscale-routers.yml

tailscale-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(TAILSCALE_DIR))
	@test -f "$(TAILSCALE_DIR)/terraform.tfvars" || (echo "Supply the two approved allocations in private terraform.tfvars; see docs/archive/codex-2026/docs/tailscale-routers.md"; exit 1)
	rm -f "$(TAILSCALE_DIR)/tailscale.tfplan"
	terraform -chdir=$(TAILSCALE_DIR) fmt -check
	terraform -chdir=$(TAILSCALE_DIR) init -input=false -lockfile=readonly
	terraform -chdir=$(TAILSCALE_DIR) validate
	@$(TAILSCALE_AUTH) plan

tailscale-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(TAILSCALE_DIR))
	@test "$(TAILSCALE_APPLY_APPROVED)" = yes || (echo "Review the saved two-router plan; set TAILSCALE_APPLY_APPROVED=yes only after approval"; exit 1)
	@test -f "$(TAILSCALE_DIR)/tailscale.tfplan" || (echo "Missing reviewed tailscale.tfplan"; exit 1)
	@TAILSCALE_APPLY_APPROVED="$(TAILSCALE_APPLY_APPROVED)" $(TAILSCALE_AUTH) apply

tailscale-configure:
	@test "$(TAILSCALE_CONFIGURE_APPROVED)" = yes || (echo "Approve only the two new guests with TAILSCALE_CONFIGURE_APPROVED=yes"; exit 1)
	@set -euo pipefail; umask 077; work="$$(mktemp -d)"; inventory="$$work/inventory.json"; \
	trap 'rm -f "$$inventory"; rmdir "$$work"' EXIT; \
	terraform -chdir=$(TAILSCALE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True ANSIBLE_KEEP_REMOTE_FILES=False \
	$(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-tailscale-routers.yml \
	-e tailscale_configure_approved=true

# New isolated ownership; never invokes workstation host configuration.
CONTROLLER_DIR := terraform/stacks/pve-lab-controller
.PHONY: controller-check controller-plan controller-apply
controller-check:
	$(VENV)/bin/python tests/vm-profiles.py
	$(ANSIBLE) ansible/playbooks/configure-recovery-controller.yml --syntax-check -i ansible/inventories/homelab.yml

controller-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(CONTROLLER_DIR))
	@test "$(CONTROLLER_ALLOCATION_REVIEWED)" = yes || (echo "Review live VMID/IP, image, storage and network allocation first"; exit 1)
	@test -f "$(CONTROLLER_DIR)/terraform.tfvars" || (echo "Missing private reviewed profile"; exit 1)
	terraform -chdir=$(CONTROLLER_DIR) init -input=false -lockfile=readonly
	$(call INFISICAL_RUN,terraform -chdir=$(CONTROLLER_DIR) plan -input=false -out=controller.tfplan)

controller-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(CONTROLLER_DIR))
	@test "$(CONTROLLER_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required"; exit 1)
	@test -f "$(CONTROLLER_DIR)/controller.tfplan" || (echo "Missing reviewed saved plan"; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(CONTROLLER_DIR) apply -input=false controller.tfplan)

# Stage A has a separate local authority and no default live allocations.
STAGE_A_DIR := terraform/stacks/pve-lab-k3s
export STAGE_A_INPUT_SOURCE
STAGE_A_INPUTS = $(VENV)/bin/python scripts/stage-a-inputs.py $(if $(filter infisical,$(STAGE_A_INPUT_SOURCE)),--domain "$(INFISICAL_DOMAIN)" --environment "$(INFISICAL_ENV)" --project-id "$(INFISICAL_PROJECT_ID)")
.PHONY: stage-a-check stage-a-plan stage-a-apply stage-a-start stage-a-configure
stage-a-check:
	$(VENV)/bin/python tests/vm-profiles.py
	$(VENV)/bin/python tests/stage-a.py
	$(VENV)/bin/python tests/stage-a-inputs.py
	$(ANSIBLE) ansible/playbooks/configure-k3s-lab.yml --syntax-check -i ansible/inventories/homelab.yml
	$(ANSIBLE) ansible/playbooks/start-k3s-lab.yml --syntax-check -i ansible/inventories/homelab.yml

stage-a-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(STAGE_A_DIR))
	@test "$(STAGE_A_ALLOCATION_REVIEWED)" = yes || (echo "Review allocation, stopped workstations, local storage and host capacity first"; exit 1)
	rm -f "$(STAGE_A_DIR)/stage-a.tfplan"
	@test -f "$(STAGE_A_DIR)/terraform.tfvars" || (echo "Missing private reviewed Stage A inputs"; exit 1)
	@$(STAGE_A_INPUTS) check
	terraform -chdir=$(STAGE_A_DIR) init -input=false -lockfile=readonly
	@$(STAGE_A_INPUTS) plan || { rm -f "$(STAGE_A_DIR)/stage-a.tfplan"; exit 1; }
	shasum -a 256 "$(STAGE_A_DIR)/stage-a.tfplan"

stage-a-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(STAGE_A_DIR))
	@test "$(STAGE_A_APPLY_APPROVED)" = yes || (echo "Explicit exact-plan approval required"; exit 1)
	$(call PLAN_SHA256_REQUIRED,STAGE_A_PLAN_SHA256)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,STAGE_A_PLAN_SHA256)' '$(STAGE_A_DIR)/stage-a.tfplan' | shasum -a 256 -c
	@$(STAGE_A_INPUTS) apply
	rm -f "$(STAGE_A_DIR)/stage-a.tfplan"

stage-a-start:
	@test "$(STAGE_A_START_APPROVED)" = yes || (echo "Separate start and SSH trust approval required"; exit 1)
	@set -eu; umask 077; work="$$(mktemp -d)"; inventory="$$work/inventory.json"; trap 'rm -f "$$inventory"; rmdir "$$work"' EXIT; \
	  test -f "$(STAGE_A_DIR)/terraform.tfstate"; \
	  terraform -chdir=$(STAGE_A_DIR) output -json ansible_inventory > "$$inventory"; \
	  $(ANSIBLE) ansible/playbooks/start-k3s-lab.yml -i ansible/inventories/homelab.yml -i "$$inventory" -e stage_a_start_approved=true

stage-a-configure:
	@test "$(STAGE_A_CONFIGURE_APPROVED)" = yes || (echo "Separate guest OS convergence and SSH trust approval required"; exit 1)
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -eu; umask 077; work="$$(mktemp -d)"; inventory="$$work/inventory.json"; trap 'rm -f "$$inventory"; rmdir "$$work"' EXIT; \
	  test -f "$(STAGE_A_DIR)/terraform.tfstate"; \
	  terraform -chdir=$(STAGE_A_DIR) output -json ansible_inventory > "$$inventory"; \
	  $(ANSIBLE) ansible/playbooks/configure-k3s-lab.yml -i "$$inventory" -e stage_a_configure_approved=true --diff

# K3s uses applied Stage A inventory; no production credentials or Terraform writes.
export K3S_PRIVATE_DIR
.PHONY: k3s-check k3s-token-init k3s-install k3s-snapshot
k3s-check:
	$(VENV)/bin/python tests/k3s-bootstrap.py
	$(ANSIBLE) ansible/playbooks/bootstrap-k3s.yml --syntax-check -i ansible/inventories/homelab.yml
	$(ANSIBLE) ansible/playbooks/snapshot-k3s.yml --syntax-check -i ansible/inventories/homelab.yml

k3s-token-init:
	@test "$(K3S_TOKEN_APPROVED)" = yes || (echo "Separate lab-token generation approval required"; exit 1)
	@K3S_TOKEN_APPROVED=yes $(VENV)/bin/python scripts/k3s-lab.py token-init

k3s-install:
	@test "$(K3S_INSTALL_APPROVED)" = yes || (echo "Review K3s version, network/firewall and token procedure first"; exit 1)
	@K3S_TOKEN_APPROVED=yes $(VENV)/bin/python scripts/k3s-lab.py token-check
	@set -euo pipefail; umask 077; work="$$(mktemp -d)"; trap 'rm -f "$$work/inventory.json"; rmdir "$$work"' EXIT; \
	  test -f "$(STAGE_A_DIR)/terraform.tfstate"; \
	  terraform -chdir=$(STAGE_A_DIR) output -json ansible_inventory | $(VENV)/bin/python scripts/k3s-lab.py inventory > "$$work/inventory.json"; \
	  ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) ansible/playbooks/bootstrap-k3s.yml -i "$$work/inventory.json" -e k3s_install_approved=true

k3s-snapshot:
	@test "$(K3S_SNAPSHOT_APPROVED)" = yes || (echo "Separate snapshot and private recovery export approval required"; exit 1)
	@K3S_TOKEN_APPROVED=yes $(VENV)/bin/python scripts/k3s-lab.py token-check
	@set -euo pipefail; umask 077; work="$$(mktemp -d)"; trap 'rm -f "$$work/inventory.json"; rmdir "$$work"' EXIT; \
	  test -f "$(STAGE_A_DIR)/terraform.tfstate"; \
	  terraform -chdir=$(STAGE_A_DIR) output -json ansible_inventory | $(VENV)/bin/python scripts/k3s-lab.py inventory > "$$work/inventory.json"; \
	  ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) ansible/playbooks/snapshot-k3s.yml -i "$$work/inventory.json" -e k3s_snapshot_approved=true

.PHONY: flux-check flux-install
flux-check:
	$(VENV)/bin/python tests/flux-demo.py
	$(ANSIBLE) ansible/playbooks/bootstrap-flux.yml --syntax-check -i ansible/inventories/homelab.yml

flux-install:
	@test "$(FLUX_INSTALL_APPROVED)" = yes || (echo "Separate Stage A Flux/demo installation approval required"; exit 1)
	@set -euo pipefail; umask 077; work="$$(mktemp -d)"; trap 'rm -f "$$work/inventory.json"; rmdir "$$work"' EXIT; \
	  test -f "$(STAGE_A_DIR)/terraform.tfstate"; \
	  terraform -chdir=$(STAGE_A_DIR) output -json ansible_inventory | $(VENV)/bin/python scripts/k3s-lab.py inventory > "$$work/inventory.json"; \
	  ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) ansible/playbooks/bootstrap-flux.yml -i "$$work/inventory.json" -e flux_install_approved=true

.PHONY: homepage-check homepage-install
homepage-check:
	$(VENV)/bin/python tests/homepage.py
	$(ANSIBLE) ansible/playbooks/bootstrap-homepage.yml --syntax-check -i ansible/inventories/homelab.yml

homepage-install:
	@test "$(HOMEPAGE_INSTALL_APPROVED)" = yes || (echo "Explicit fresh Homepage installation approval required"; exit 1)
	@set -euo pipefail; umask 077; work="$$(mktemp -d)"; trap 'rm -f "$$work/inventory.json"; rmdir "$$work"' EXIT; \
	  test -f "$(STAGE_A_DIR)/terraform.tfstate"; \
	  terraform -chdir=$(STAGE_A_DIR) output -json ansible_inventory | $(VENV)/bin/python scripts/k3s-lab.py inventory > "$$work/inventory.json"; \
	  ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) ansible/playbooks/bootstrap-homepage.yml -i "$$work/inventory.json" -e homepage_install_approved=true

# PostgreSQL host bootstrap state stays local; apply only the reviewed saved plan.
TFSTATE_DIR := terraform/stacks/pve-core-tfstate
# Refused outright (#595): CT 300 at 192.168.0.30 was removed before 2026-11-24 and the slot is proposed for
# agent-compute-01. The endpoint guard alone passes when the private tfvars are missing, and the root's endpoint
# defaults to pve-core (.11), a node of the cluster: a plan would then create CT 300 at .30 there.
TFSTATE_REFUSED = @echo "$(TFSTATE_DIR): the tfstate container (CT 300, 192.168.0.30) was removed; its slot is proposed for agent-compute-01 (work package 595). This legacy root is refused." >&2; exit 1
TFSTATE_SSH_PUBLIC_KEY_FILE ?= $(HOME)/.ssh/id_ed25519.pub

.PHONY: tfstate-plan tfstate-apply
tfstate-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(TFSTATE_DIR))
	$(TFSTATE_REFUSED)
	@test -r "$(TFSTATE_SSH_PUBLIC_KEY_FILE)" || (echo "Missing controller public SSH key"; exit 1)
	rm -f "$(TFSTATE_DIR)/tfstate.tfplan"
	terraform -chdir=$(TFSTATE_DIR) fmt -check
	terraform -chdir=$(TFSTATE_DIR) init -input=false
	terraform -chdir=$(TFSTATE_DIR) validate
	$(call INFISICAL_RUN,env TF_VAR_management_ssh_public_key="$$(cat "$(TFSTATE_SSH_PUBLIC_KEY_FILE)")" terraform -chdir=$(TFSTATE_DIR) plan -input=false -out=tfstate.tfplan)

tfstate-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(TFSTATE_DIR))
	$(TFSTATE_REFUSED)
	@test -f "$(TFSTATE_DIR)/tfstate.tfplan" || (echo "Missing reviewed tfstate plan; run make tfstate-plan first"; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(TFSTATE_DIR) apply -input=false tfstate.tfplan)

# Garage has an isolated local bootstrap state, never a backend hosted by itself.
GARAGE_DIR := terraform/stacks/pve-core-garage
GARAGE_SSH_PUBLIC_KEY_FILE ?= $(HOME)/.ssh/id_ed25519.pub

.PHONY: garage-plan garage-apply
garage-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(GARAGE_DIR))
	@test -r "$(GARAGE_SSH_PUBLIC_KEY_FILE)" || (echo "Missing controller public SSH key"; exit 1)
	terraform -chdir=$(GARAGE_DIR) fmt -check
	terraform -chdir=$(GARAGE_DIR) init -input=false
	terraform -chdir=$(GARAGE_DIR) validate
	$(call INFISICAL_RUN,env TF_VAR_management_ssh_public_key="$$(cat "$(GARAGE_SSH_PUBLIC_KEY_FILE)")" terraform -chdir=$(GARAGE_DIR) plan -input=false -out=garage.tfplan)

garage-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(GARAGE_DIR))
	@test -f "$(GARAGE_DIR)/garage.tfplan" || (echo "Missing saved Garage plan; run make garage-plan and review it first"; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(GARAGE_DIR) apply -input=false garage.tfplan)


# ─────────────────────────────────────────────
# Workstations
# ─────────────────────────────────────────────

WS_DIR := terraform/stacks/pve-lab-workstations
WS_PLAN := /tmp/pve-lab-workstations.tfplan
WS_PLAYBOOK := ansible/playbooks/configure-workstation-host.yml
GUEST_PLAYBOOK := ansible/playbooks/configure-guests.yml
GUEST_STATIC_INVENTORY := ansible/inventories/homelab.yml
GUEST_DYNAMIC_INVENTORY := ansible/inventories/guests.proxmox.yml
GUEST_INVENTORIES := -i $(GUEST_STATIC_INVENTORY) -i $(GUEST_DYNAMIC_INVENTORY)

workstations-check:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) $(WS_PLAYBOOK) --check --diff


# ─────────────────────────────────────────────
# Guests
# ─────────────────────────────────────────────

guests-check:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) $(GUEST_PLAYBOOK) --syntax-check -i $(GUEST_STATIC_INVENTORY)

guests-inventory:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(VENV)/bin/ansible-inventory $(GUEST_INVENTORIES) --graph

guests-apply:
	@test -n "$(LIMIT)" || (echo "Set LIMIT, for example: make guests-apply LIMIT=dev"; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(ANSIBLE) $(GUEST_PLAYBOOK) $(GUEST_INVENTORIES) --limit "$(LIMIT)" --diff


# ─────────────────────────────────────────────
# Forgejo Runner
# ─────────────────────────────────────────────

RUNNER_DIR := terraform/stacks/pve-compute-forgejo-runner
MIGRATION_RUNNER_DIR := terraform/stacks/pve-compute-forgejo-runner-migration
RUNNER_PLAYBOOK := ansible/playbooks/configure-forgejo-runner.yml
RUNNER_INVENTORY := ansible/inventories/runner-migration.yml
MIGRATION_RUNNER_INVENTORY := ansible/inventories/runner-migration.yml
RUNNER_SSH_PRIVATE_KEY_FILE ?= $(HOME)/.ssh/id_ed25519
RUNNER_SSH_PUBLIC_KEY_FILE ?= $(RUNNER_SSH_PRIVATE_KEY_FILE).pub

runner-check:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) $(RUNNER_PLAYBOOK) --syntax-check -i $(RUNNER_INVENTORY)

runner-live-check:
	@test -n "$${INFISICAL_CLIENT_ID:-}" || (echo "Set INFISICAL_CLIENT_ID in the runtime environment"; exit 1)
	@test -n "$${INFISICAL_CLIENT_SECRET:-}" || (echo "Set INFISICAL_CLIENT_SECRET in the runtime environment"; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(ANSIBLE) $(RUNNER_PLAYBOOK) --check --diff --limit forgejo-runner-migration -i $(RUNNER_INVENTORY)

runner-bootstrap-access:
	@test -r "$(RUNNER_SSH_PUBLIC_KEY_FILE)" || (echo "Missing public key: $(RUNNER_SSH_PUBLIC_KEY_FILE)"; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) ansible/playbooks/bootstrap-forgejo-runner-access.yml \
		-i ansible/inventories/runner-bootstrap.yml \
		--limit forgejo-runner-bootstrap \
		-e runner_management_public_key_file="$(RUNNER_SSH_PUBLIC_KEY_FILE)"

runner-plan:
	terraform -chdir=$(RUNNER_DIR) fmt -check
	terraform -chdir=$(RUNNER_DIR) init -backend=false -input=false
	terraform -chdir=$(RUNNER_DIR) validate

runner-import:
	$(call RETIRED_ROOT,$(RUNNER_DIR))
	@test -f "$(RUNNER_DIR)/terraform.tfvars" || (echo "Create private $(RUNNER_DIR)/terraform.tfvars first"; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(RUNNER_DIR) import -input=false -var-file=terraform.tfvars proxmox_virtual_environment_container.forgejo_runner pve-compute/300)

runner-live-plan:
	$(call RETIRED_ROOT,$(RUNNER_DIR))
	@test -f "$(RUNNER_DIR)/terraform.tfvars" || (echo "Create private $(RUNNER_DIR)/terraform.tfvars first"; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(RUNNER_DIR) plan -input=false -var-file=terraform.tfvars)

runner-migration-plan:
	$(call RETIRED_ROOT,$(MIGRATION_RUNNER_DIR))
	@test -f "$(MIGRATION_RUNNER_DIR)/terraform.tfvars" || (echo "Create private $(MIGRATION_RUNNER_DIR)/terraform.tfvars first"; exit 1)
	terraform -chdir=$(MIGRATION_RUNNER_DIR) fmt -check
	$(call INFISICAL_RUN,terraform -chdir=$(MIGRATION_RUNNER_DIR) init -input=false)
	$(call INFISICAL_RUN,terraform -chdir=$(MIGRATION_RUNNER_DIR) validate)
	$(call INFISICAL_RUN,terraform -chdir=$(MIGRATION_RUNNER_DIR) plan -input=false -var-file=terraform.tfvars)

runner-migration-apply:
	$(call RETIRED_ROOT,$(MIGRATION_RUNNER_DIR))
	@test -f "$(MIGRATION_RUNNER_DIR)/terraform.tfvars" || (echo "Create private $(MIGRATION_RUNNER_DIR)/terraform.tfvars first"; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(MIGRATION_RUNNER_DIR) apply -input=false -auto-approve -var-file=terraform.tfvars)

runner-configure:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(ANSIBLE) $(RUNNER_PLAYBOOK) -i $(RUNNER_INVENTORY) --limit forgejo-runner-migration --diff

runner-migration-bootstrap:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(ANSIBLE) ansible/playbooks/bootstrap-forgejo-runner-migration.yml -i $(MIGRATION_RUNNER_INVENTORY) --limit forgejo-runner-migration --diff

runner-migration-configure:
	@test -n "$${INFISICAL_CLIENT_ID:-}" || (echo "Set INFISICAL_CLIENT_ID in the runtime environment"; exit 1)
	@test -n "$${INFISICAL_CLIENT_SECRET:-}" || (echo "Set INFISICAL_CLIENT_SECRET in the runtime environment"; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(ANSIBLE) ansible/playbooks/configure-forgejo-runner-migration.yml -i $(MIGRATION_RUNNER_INVENTORY) --limit forgejo-runner-migration --diff

workstations-bootstrap:
	@test "$(WORKSTATIONS_HEADLESS_APPROVED)" = yes || (echo "Review headless maintenance and stop affected VMs; set WORKSTATIONS_HEADLESS_APPROVED=yes"; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) $(WS_PLAYBOOK) --diff -e workstation_headless_approved=true

workstations-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(WS_DIR))
	rm -f $(WS_PLAN)
	$(call INFISICAL_RUN,terraform -chdir=$(WS_DIR) fmt)
	$(call INFISICAL_RUN,terraform -chdir=$(WS_DIR) validate)
	$(call INFISICAL_RUN,terraform -chdir=$(WS_DIR) plan -out=$(WS_PLAN))

workstations-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(WS_DIR))
	@test "$(WORKSTATIONS_HEADLESS_APPROVED)" = yes || (echo "Review workstation maintenance; set WORKSTATIONS_HEADLESS_APPROVED=yes"; exit 1)
	@test -f $(WS_PLAN) || \
		(echo "No saved workstation plan. Run 'make workstations-plan' first."; exit 1)
	$(call INFISICAL_RUN,terraform -chdir=$(WS_DIR) apply -parallelism=1 $(WS_PLAN))
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) $(WS_PLAYBOOK) --diff -e workstation_headless_approved=true
	rm -f $(WS_PLAN)

workstations-verify:
	$(call LEGACY_ENDPOINT_GUARD,$(WS_DIR))
	$(call INFISICAL_RUN,terraform -chdir=$(WS_DIR) plan)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(ANSIBLE) $(WS_PLAYBOOK) --check --diff


include services/windmill/targets.mk

# ─────────────────────────────────────────────
# Shared by every OpenTofu root applied from the operator workstation (the MGMT_ names come from the first one, the
# former workstation's, deleted 2026-12-29): the token guard, the credential source, the NetBox allocation check.
# CT301 never receives these credentials.
# ─────────────────────────────────────────────

TOFU ?= tofu
MGMT_ENDPOINT ?= https://192.168.0.10:8006/
MGMT_GUARD := $(VENV)/bin/python scripts/pve-auth-guard.py --
# Explicit credential source, no default and no fallback:
#   infisical: Universal Auth in the operator shell; secrets read from MGMT_INFISICAL_PATH only
#   env:       PROXMOX_VE_API_TOKEN already exported (e.g. decrypted from SOPS during recovery)
MGMT_INPUT_SOURCE ?=
MGMT_INFISICAL_PATH ?= /pve-management
define MGMT_REQUIRE_SOURCE
	@case "$(MGMT_INPUT_SOURCE)" in infisical|env) ;; *) echo "Set MGMT_INPUT_SOURCE=infisical or MGMT_INPUT_SOURCE=env (no default, no fallback)." >&2; exit 1;; esac
endef
ifeq ($(MGMT_INPUT_SOURCE),infisical)
define MGMT_RUN
	@set -euo pipefail; \
	: "$${INFISICAL_CLIENT_ID:?Set INFISICAL_CLIENT_ID in the runtime environment}"; \
	: "$${INFISICAL_CLIENT_SECRET:?Set INFISICAL_CLIENT_SECRET in the runtime environment}"; \
	token="$$(infisical login --silent --plain --domain "$(INFISICAL_DOMAIN)" \
		--method universal-auth \
		--client-id "$$INFISICAL_CLIENT_ID" \
		--client-secret "$$INFISICAL_CLIENT_SECRET")"; \
	infisical run --silent --domain "$(INFISICAL_DOMAIN)" \
		--token "$$token" \
		--projectId "$(INFISICAL_PROJECT_ID)" \
		--env "$(INFISICAL_ENV)" --path "$(MGMT_INFISICAL_PATH)" -- $(MGMT_GUARD) $(1)
endef
else
define MGMT_RUN
	@$(MGMT_GUARD) $(1)
endef
endif

.PHONY: mgmt-check mgmt-discover

# Offline only: the token guard, the discovery logic and the Make guards the roots share.
mgmt-check:
	$(VENV)/bin/python tests/mgmt-control.py

# After a root saved its plan: do the VMIDs and addresses it wants agree with NetBox (M013)? A VMID or an address
# NetBox gives to another machine stops the target before the plan's checksum is printed. NetBox is never
# needed: without the secret store, the token or an answer, the check says so and passes. The token is read
# from the environment, or fetched from the store path /netbox. NETBOX_ALLOCATION_CHECK=skip turns it off.
define NETBOX_ALLOCATION
@if [ "$(NETBOX_ALLOCATION_CHECK)" = skip ]; then echo "allocation check skipped (NETBOX_ALLOCATION_CHECK=skip)"; \
elif [ -n "$${NETBOX_READ_TOKEN:-}" ]; then $(VENV)/bin/python scripts/netbox-sync.py check-plan $(1) $(2); \
else scripts/secrets.py run /netbox -- $(VENV)/bin/python scripts/netbox-sync.py check-plan $(1) $(2) 2>/dev/null || { rc=$$?; \
  if [ $$rc -eq 3 ]; then scripts/secrets.py run /netbox -- $(VENV)/bin/python scripts/netbox-sync.py check-plan $(1) $(2); exit 3; fi; \
  echo "allocation check skipped: the secret store did not hand out the NetBox token"; }; fi
endef

# Read-only: GET requests with verified TLS. Pass datastores/bridge to check privileges, e.g.
# MGMT_DISCOVER_ARGS="--image-datastore local --disk-datastore local-lvm --bridge vmbr0"
mgmt-discover:
	$(MGMT_REQUIRE_SOURCE)
	$(call MGMT_RUN,$(VENV)/bin/python scripts/pve-discover.py --endpoint "$(MGMT_ENDPOINT)" --node pve-management $(MGMT_DISCOVER_ARGS))

# Unprivileged identity for delegated implementation agents (TASK-048): the agent_worker role, applied by
# agent-compute-configure. agent-worker-probe proves the isolation (negative-access tests as the worker).
.PHONY: agent-worker-check agent-worker-probe
agent-worker-check:
	bash -n scripts/agent-worker.sh
	$(VENV)/bin/python tests/agent-worker.py

agent-worker-probe:
	scripts/agent-worker.sh probe

# ─────────────────────────────────────────────
# Bootstrap deployment runner deploy-runner-01 (M003, ADR-014, OpenTofu)
# The VM root is applied from the operator workstation only, with the same token and gates as mgmt-*.
# terraform/stacks/ci-disposable is applied only BY the runner (homelab-deploy wrapper), never from here.
# ─────────────────────────────────────────────

DEPLOY_RUNNER_DIR := terraform/stacks/deploy-runner
DEPLOY_RUNNER_PLAN := deploy-runner.tfplan
DEPLOY_RUNNER_ROOTS := $(DEPLOY_RUNNER_DIR) terraform/stacks/ci-disposable
DEPLOY_RUNNER_CHECK_DATA := $(CURDIR)/.local/tofu-check
# A check target that initialises several roots downloads each provider once: a plugin cache of its own (one per
# target, so two targets the merge gate runs at the same time never share one; TASK-112).
TOFU_CHECK_CACHE = export TF_PLUGIN_CACHE_DIR="$(DEPLOY_RUNNER_CHECK_DATA)/plugin-cache/$(1)"; mkdir -p "$$TF_PLUGIN_CACHE_DIR"

.PHONY: deploy-runner-check deploy-runner-plan deploy-runner-apply deploy-runner-configure

# Offline only: no credentials, no backend, mocked provider.
deploy-runner-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,deploy-runner); for r in $(DEPLOY_RUNNER_ROOTS); do \
		d="$(DEPLOY_RUNNER_CHECK_DATA)/$$(basename "$$r")"; mkdir -p "$$d"; \
		$(TOFU) -chdir=$$r fmt -check -recursive; \
		TF_DATA_DIR="$$d" $(TOFU) -chdir=$$r init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
		TF_DATA_DIR="$$d" $(TOFU) -chdir=$$r validate -no-color >/dev/null; \
		TF_DATA_DIR="$$d" $(TOFU) -chdir=$$r test -no-color | tail -n 1; \
	done
	$(ANSIBLE) ansible/playbooks/configure-deploy-runner.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/deploy-runner.py

deploy-runner-plan:
	@test "$(DEPLOY_RUNNER_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(DEPLOY_RUNNER_DIR)/terraform.tfvars, then set DEPLOY_RUNNER_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(DEPLOY_RUNNER_DIR)/terraform.tfvars" || (echo "Create the private $(DEPLOY_RUNNER_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(DEPLOY_RUNNER_DIR)/terraform.tfstate" || test "$(DEPLOY_RUNNER_NEW_STATE)" = yes || (echo "No $(DEPLOY_RUNNER_DIR)/terraform.tfstate here. Only the first creation of deploy-runner-01 starts from an empty state (DEPLOY_RUNNER_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(DEPLOY_RUNNER_DIR)/$(DEPLOY_RUNNER_PLAN)" || mv -f "$(DEPLOY_RUNNER_DIR)/$(DEPLOY_RUNNER_PLAN)" "$(DEPLOY_RUNNER_DIR)/deploy-runner.previous.tfplan"
	$(TOFU) -chdir=$(DEPLOY_RUNNER_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(DEPLOY_RUNNER_DIR) plan -input=false -out=$(DEPLOY_RUNNER_PLAN))
	$(call NETBOX_ALLOCATION,deploy-runner,$(DEPLOY_RUNNER_PLAN))
	@shasum -a 256 "$(DEPLOY_RUNNER_DIR)/$(DEPLOY_RUNNER_PLAN)"

# Mutates the doku-lab cluster (deploy-runner-01 on pve-core): only with explicit approval of the exact saved plan.
deploy-runner-apply:
	@test "$(DEPLOY_RUNNER_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: DEPLOY_RUNNER_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,DEPLOY_RUNNER_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,DEPLOY_RUNNER_PLAN_SHA256)' '$(DEPLOY_RUNNER_DIR)/$(DEPLOY_RUNNER_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(DEPLOY_RUNNER_DIR) apply -input=false $(DEPLOY_RUNNER_PLAN))
	@mv -f "$(DEPLOY_RUNNER_DIR)/$(DEPLOY_RUNNER_PLAN)" "$(DEPLOY_RUNNER_DIR)/deploy-runner.applied.tfplan"
	@echo "State updated locally: $(DEPLOY_RUNNER_DIR)/terraform.tfstate (this workstation only, never in Git)"

# Configures deploy-runner-01. Secrets come from the environment only, e.g.
#   scripts/secrets.py run /deploy-runner -- make deploy-runner-configure DEPLOY_RUNNER_CONFIGURE_APPROVED=yes
deploy-runner-configure:
	@test "$(DEPLOY_RUNNER_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of deploy-runner-01 with DEPLOY_RUNNER_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in FORGEJO_RUNNER_UUID FORGEJO_RUNNER_TOKEN DEPLOY_PROXMOX_VE_API_TOKEN; do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /deploy-runner)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/deploy-runner-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(DEPLOY_RUNNER_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-deploy-runner.yml --diff

# ─────────────────────────────────────────────
# CI runner ci-runner-01 (TASK-033, OpenTofu, ADR-025): the trusted runner, for the private repositories
# and the publication process; no registration a fork pull request can reach. No infrastructure credentials ever
# reach it (ADR-008); deployments stay on deploy-runner-01.
# ─────────────────────────────────────────────
CI_RUNNER_DIR := terraform/stacks/ci-runner
CI_RUNNER_PLAN := ci-runner.tfplan
CI_RUNNER_SECRETS := REGISTRY_USERNAME REGISTRY_READ_TOKEN CEM_CONNECTION_UUID CEM_CONNECTION_TOKEN CUSTOM_THEME_CONNECTION_UUID CUSTOM_THEME_CONNECTION_TOKEN OSS_ARCHIVE_CONNECTION_UUID OSS_ARCHIVE_CONNECTION_TOKEN TRAME_CONNECTION_UUID TRAME_CONNECTION_TOKEN ANVIUM_CONNECTION_UUID ANVIUM_CONNECTION_TOKEN
# The publication process: off unless CI_RUNNER_PUBLISH=enabled (then its registration, store path /forgejo-runner/publish,
# is required too); a configure without it stops the process and removes its registration from the VM.
CI_RUNNER_PUBLISH ?= disabled
CI_RUNNER_INTERIM ?= yes
CI_RUNNER_PUBLISH_SECRETS := PUBLISH_HOMELAB_IAC_CONNECTION_UUID PUBLISH_HOMELAB_IAC_CONNECTION_TOKEN

.PHONY: ci-runner-check ci-runner-plan ci-runner-apply ci-runner-hostkeys ci-runner-configure ci-base-digest

# Offline only: no credentials, no backend, mocked provider. Both runner roots (ci-runner and ci-runner-pool; the
# pool root fetches its pinned doku-tofu-modules release anonymously at init), the playbook and the runner tests.
ci-runner-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,ci-runner); for r in $(CI_RUNNER_DIR) $(CI_RUNNER_POOL_DIR); do d="$(DEPLOY_RUNNER_CHECK_DATA)/$$(basename "$$r")"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$$r fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$$r init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$$r validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$$r test -no-color | tail -n 1; done
	$(ANSIBLE) ansible/playbooks/configure-ci-runner.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/ci-runner.py

ci-runner-plan:
	@test "$(CI_RUNNER_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(CI_RUNNER_DIR)/terraform.tfvars, then set CI_RUNNER_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(CI_RUNNER_DIR)/terraform.tfvars" || (echo "Create the private $(CI_RUNNER_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(CI_RUNNER_DIR)/terraform.tfstate" || test "$(CI_RUNNER_NEW_STATE)" = yes || (echo "No $(CI_RUNNER_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (CI_RUNNER_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(CI_RUNNER_DIR)/$(CI_RUNNER_PLAN)" || mv -f "$(CI_RUNNER_DIR)/$(CI_RUNNER_PLAN)" "$(CI_RUNNER_DIR)/ci-runner.previous.tfplan"
	$(TOFU) -chdir=$(CI_RUNNER_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(CI_RUNNER_DIR) plan -input=false -out=$(CI_RUNNER_PLAN))
	$(call NETBOX_ALLOCATION,ci-runner,$(CI_RUNNER_PLAN))
	@shasum -a 256 "$(CI_RUNNER_DIR)/$(CI_RUNNER_PLAN)"

# Mutates the doku-lab cluster (ci-runner-01): only with explicit approval of the exact saved plan.
ci-runner-apply:
	@test "$(CI_RUNNER_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: CI_RUNNER_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,CI_RUNNER_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,CI_RUNNER_PLAN_SHA256)' '$(CI_RUNNER_DIR)/$(CI_RUNNER_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(CI_RUNNER_DIR) apply -input=false $(CI_RUNNER_PLAN))
	@mv -f "$(CI_RUNNER_DIR)/$(CI_RUNNER_PLAN)" "$(CI_RUNNER_DIR)/ci-runner.applied.tfplan"
	@chmod 0600 "$(CI_RUNNER_DIR)/terraform.tfstate"
	@echo "State updated locally: $(CI_RUNNER_DIR)/terraform.tfstate (this workstation only, never in Git)"

ci-runner-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(CI_RUNNER_DIR),.all.children.ci_runner.hosts)

# Registrations and registry login come from the environment only. Run it only while Forgejo shows the runner idle:
# a restart gives running jobs 10 minutes (the first configure after TASK-078: none, the old unit cancels them).
#   scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/registry -- make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes
#   scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/publish /forgejo-runner/registry -- make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes CI_RUNNER_PUBLISH=enabled
# CI_RUNNER_ANSIBLE_ARGS adds arguments to ansible-playbook, e.g. --check (a dry run) or --limit.
# CI_RUNNER_INTERIM=yes (default while ci-runner-02 does not exist) keeps the public registrations on ci-runner-01:
# ansible/vars/ci-runner-01-interim.yml; a configure without it would remove them (it did on 2026-12-08).
ci-runner-configure:
	@test "$(CI_RUNNER_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of ci-runner-01 with CI_RUNNER_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@case "$(CI_RUNNER_PUBLISH)" in enabled|disabled) ;; *) echo "CI_RUNNER_PUBLISH is enabled or disabled (default)" >&2; exit 1;; esac
	@test "$(CI_RUNNER_INTERIM)" != yes || test "$(CI_RUNNER_PUBLISH)" != enabled || (echo "No publication beside the public registrations: CI_RUNNER_INTERIM=yes keeps them on ci-runner-01 (ansible/vars/ci-runner-01-interim.yml)" >&2; exit 1)
	@for v in $(CI_RUNNER_SECRETS) $(if $(filter enabled,$(CI_RUNNER_PUBLISH)),$(CI_RUNNER_PUBLISH_SECRETS)); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /forgejo-runner/connections, /forgejo-runner/registry$(if $(filter enabled,$(CI_RUNNER_PUBLISH)), and /forgejo-runner/publish))" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/ci-runner-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(CI_RUNNER_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-ci-runner.yml --diff \
	  $(if $(filter yes,$(CI_RUNNER_INTERIM)),-e @ansible/vars/ci-runner-01-interim.yml) \
	  -e ci_runner_publish_enabled=$(if $(filter enabled,$(CI_RUNNER_PUBLISH)),true,false) $(CI_RUNNER_ANSIBLE_ARGS)

# Read-only, anonymous: the digest of a published ci-base version, as the line ci_runner_ci_base_image takes
# (configure-ci-runner.yml). Refuses a version the registry does not hold.
#   make ci-base-digest CI_BASE_VERSION=1.1.0
ci-base-digest:
	@test -n "$(CI_BASE_VERSION)" || (echo "Set CI_BASE_VERSION=<published version>, e.g. 1.1.0" >&2; exit 1)
	@scripts/ci-base-digest.sh "$(CI_BASE_VERSION)"

# ─────────────────────────────────────────────
# SDK releases (TASK-113), and the engineering toolkit's (doku-platform/doku-engineering, TASK-110; SDK=doku-engineering):
# the repository table is the uploader's REPOSITORIES. The upload runs here, never on a runner. The SDK's release.yml (tag push) tests and builds
# without any credential and leaves the files as the run's artifact; this target checks them against `git archive` of
# the tag (scripts/sdk_release_check.py: the SDK's code is only read) and uploads them with hash-locked twine.
# Without the approval it is a plan (everything but the upload, anonymous reads only, no credential needed):
#   make sdk-release-upload SDK=doku-netbox-sdk TAG=v0.2.2
#   scripts/secrets.py run /forgejo-packages -- make sdk-release-upload SDK=doku-netbox-sdk TAG=v0.2.2 SDK_RELEASE_UPLOAD_APPROVED=yes
# Store path /forgejo-packages: PACKAGE_UPLOAD_USER and PACKAGE_UPLOAD_TOKEN (a token with write:package only).
SDK_RELEASE_CREDENTIAL := PACKAGE_UPLOAD_USER PACKAGE_UPLOAD_TOKEN
SDK_UPLOAD_VENV := .local/sdk-upload-venv

.PHONY: sdk-release-upload
sdk-release-upload:
	@case "$(SDK)" in doku-secrets-sdk|doku-netbox-sdk|doku-engineering) ;; *) echo "Set SDK=doku-secrets-sdk, doku-netbox-sdk or doku-engineering" >&2; exit 1;; esac
	@[[ "$(TAG)" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$$ ]] || { echo "Set TAG=vMAJOR.MINOR.PATCH" >&2; exit 1; }
	@case "$(SDK_RELEASE_UPLOAD_APPROVED)" in yes|"") ;; *) echo "SDK_RELEASE_UPLOAD_APPROVED is yes or unset (a plan)" >&2; exit 1;; esac
	@if [ "$(SDK_RELEASE_UPLOAD_APPROVED)" = yes ]; then \
	  for v in $(SDK_RELEASE_CREDENTIAL); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /forgejo-packages)" >&2; exit 1; }; done; \
	  lock="$$(sed -n 's/.*--python-version \([0-9]*\.[0-9]*\).*/\1/p' requirements-sdk-upload.txt | head -n 1)"; \
	  have="$$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"; \
	  test -n "$$lock" && test "$$lock" = "$$have" || { echo "requirements-sdk-upload.txt is locked for Python $$lock, python3 is $$have: regenerate it (docs/guides/ci-runners.md, SDK releases: first setup)" >&2; exit 1; }; \
	  python3 -m venv --clear "$(SDK_UPLOAD_VENV)"; \
	  "$(SDK_UPLOAD_VENV)/bin/python" -m pip install --quiet --isolated --require-hashes --only-binary :all: --no-deps -r requirements-sdk-upload.txt; \
	fi
	@SDK_RELEASE_UPLOAD_APPROVED="$(SDK_RELEASE_UPLOAD_APPROVED)" python3 -I scripts/sdk-release-upload.py --repository "$(SDK)" --tag "$(TAG)" \
	  $(if $(filter yes,$(SDK_RELEASE_UPLOAD_APPROVED)),--upload --twine "$(SDK_UPLOAD_VENV)/bin/twine")

# ─────────────────────────────────────────────
# CI metrics (TASK-112): scripts/ci-collector.py reads the Forgejo Actions runs of the repositories in
# services/forgejo/ci-collector/repositories.yaml (GET only, anonymous for public ones) and the merge gate's reports
# in .local/merge-gate, and pushes queue time, duration, conclusion and the runners' queues to VictoriaMetrics
# (dashboard "CI", alert CiCollectorNotRunning). A user timer runs it every 5 minutes on the orchestration host
# (agent-compute-01; docs/guides/agent-compute.md "User timers").
#   make ci-collector                  one collection now (CI_COLLECTOR_METRICS_URL=off: no push, state unchanged)
#   make ci-collector-baseline         median and p90 of the last 20 successful runs; warnings only, never fails
#   make ci-collector-install CI_COLLECTOR_INSTALL_APPROVED=yes
# ─────────────────────────────────────────────
.PHONY: ci-collector ci-collector-baseline ci-collector-install

ci-collector:
	@$(VENV)/bin/python scripts/ci-collector.py

ci-collector-baseline:
	@$(VENV)/bin/python scripts/ci-collector.py --baseline

# Installs and starts the timer for this user (units in services/forgejo/ci-collector/), and lets it run without an
# open session. `systemctl --user list-timers ci-collector.timer`; log: `journalctl --user -u ci-collector`.
ci-collector-install:
	@test "$(CI_COLLECTOR_INSTALL_APPROVED)" = yes || (echo "Approve the timer that pushes CI metrics every 5 minutes with CI_COLLECTOR_INSTALL_APPROVED=yes" >&2; exit 1)
	@test ! -e .local/ci-collector.env || test "$$(stat -c %a .local/ci-collector.env)" = 600 || (echo ".local/ci-collector.env holds a token: chmod 600 it first" >&2; exit 1)
	@install -d "$(HOME)/.config/systemd/user"
	@sed -e 's#@REPOSITORY@#$(CURDIR)#g' services/forgejo/ci-collector/ci-collector.service > "$(HOME)/.config/systemd/user/ci-collector.service.new"
	@install -m 0644 "$(HOME)/.config/systemd/user/ci-collector.service.new" "$(HOME)/.config/systemd/user/ci-collector.service" && rm -f "$(HOME)/.config/systemd/user/ci-collector.service.new"
	@install -m 0644 services/forgejo/ci-collector/ci-collector.timer "$(HOME)/.config/systemd/user/ci-collector.timer"
	@sudo loginctl enable-linger "$(USER)"
	@systemctl --user daemon-reload && systemctl --user enable --now ci-collector.timer
	@systemctl --user list-timers ci-collector.timer --no-pager | sed -n 1,2p

# ─────────────────────────────────────────────
# General-purpose CI runner pool (TASK-078, ADR-025, OpenTofu on doku-tofu-modules): ci-runner-02, more
# runners as entries of `runners` in the private terraform.tfvars. Same playbook as ci-runner-01: the public
# registrations, no publication label, no infrastructure credential. Order of a first deployment (docs/guides/ci-runners.md):
#   make ci-runner-pool-preflight CI_RUNNER_POOL_RUNNER=<node>:304:5120 MGMT_INPUT_SOURCE=…   (read-only; the operator picks the node)
#   make ci-runner-pool-plan CI_RUNNER_POOL_ALLOCATION_REVIEWED=yes CI_RUNNER_POOL_NEW_STATE=yes MGMT_INPUT_SOURCE=…
#   make ci-runner-pool-apply CI_RUNNER_POOL_APPLY_APPROVED=yes CI_RUNNER_POOL_PLAN_SHA256=<printed by the plan> MGMT_INPUT_SOURCE=…
#   make ci-runner-pool-hostkeys
#   scripts/secrets.py run /forgejo-runner/registry /forgejo-runner/ci-runner-02 -- make ci-runner-pool-configure CI_RUNNER_POOL_CONFIGURE_APPROVED=yes
# ─────────────────────────────────────────────
CI_RUNNER_POOL_DIR := terraform/stacks/ci-runner-pool
CI_RUNNER_POOL_PLAN := ci-runner-pool.tfplan
# ci-runner-02's registrations: store path /forgejo-runner/ci-runner-02 (a runner's own names start with its name).
CI_RUNNER_POOL_SECRETS := REGISTRY_USERNAME REGISTRY_READ_TOKEN CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID CI_RUNNER_02_HOMELAB_IAC_CONNECTION_TOKEN CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_UUID CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_TOKEN CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_UUID CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_TOKEN

.PHONY: ci-runner-pool-check ci-runner-pool-preflight ci-runner-pool-plan ci-runner-pool-apply ci-runner-pool-hostkeys ci-runner-pool-configure

# Offline: the one check of both runner roots, their playbook and tests.
ci-runner-pool-check: ci-runner-check

# Read-only (GET): does a proposed runner fit its node? CI_RUNNER_POOL_RUNNER=<node>:<vmid>:<memory MiB>; the plan
# target runs the same check on its saved plan. CI_RUNNER_POOL_EXCLUDE_STOPPED=<vmid>,… leaves out stopped guests the
# operator keeps stopped (printed as excluded; a running one is refused); give the plan the same list.
# Reserve: scripts/ci-runner-pool-preflight.py.
ci-runner-pool-preflight:
	@test -n "$(CI_RUNNER_POOL_RUNNER)" || (echo "Set CI_RUNNER_POOL_RUNNER=<node>:<vmid>:<memory MiB>, e.g. pve-core:304:5120" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	$(call MGMT_RUN,$(VENV)/bin/python scripts/ci-runner-pool-preflight.py $(foreach r,$(CI_RUNNER_POOL_RUNNER),--runner $(r)) --exclude-stopped "$(CI_RUNNER_POOL_EXCLUDE_STOPPED)")

ci-runner-pool-plan:
	@test "$(CI_RUNNER_POOL_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(CI_RUNNER_POOL_DIR)/terraform.tfvars (reserved in NetBox), then set CI_RUNNER_POOL_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(CI_RUNNER_POOL_DIR)/terraform.tfvars" || (echo "Create the private $(CI_RUNNER_POOL_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(CI_RUNNER_POOL_DIR)/terraform.tfstate" || test "$(CI_RUNNER_POOL_NEW_STATE)" = yes || (echo "No $(CI_RUNNER_POOL_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (CI_RUNNER_POOL_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(CI_RUNNER_POOL_DIR)/$(CI_RUNNER_POOL_PLAN)" || mv -f "$(CI_RUNNER_POOL_DIR)/$(CI_RUNNER_POOL_PLAN)" "$(CI_RUNNER_POOL_DIR)/ci-runner-pool.previous.tfplan"
	$(TOFU) -chdir=$(CI_RUNNER_POOL_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(CI_RUNNER_POOL_DIR) plan -input=false -out=$(CI_RUNNER_POOL_PLAN))
	$(call NETBOX_ALLOCATION,ci-runner-pool,$(CI_RUNNER_POOL_PLAN))
	@set -euo pipefail; umask 077; json="$(CURDIR)/.local/ci-runner-pool-plan.json"; mkdir -p "$(CURDIR)/.local"; \
	$(TOFU) -chdir=$(CI_RUNNER_POOL_DIR) show -json $(CI_RUNNER_POOL_PLAN) > "$$json"
	$(call MGMT_RUN,$(VENV)/bin/python scripts/ci-runner-pool-preflight.py --plan-json $(CURDIR)/.local/ci-runner-pool-plan.json --exclude-stopped "$(CI_RUNNER_POOL_EXCLUDE_STOPPED)") || \
	  { rm -f "$(CURDIR)/.local/ci-runner-pool-plan.json"; mv -f "$(CI_RUNNER_POOL_DIR)/$(CI_RUNNER_POOL_PLAN)" "$(CI_RUNNER_POOL_DIR)/ci-runner-pool.refused.tfplan"; exit 1; }
	@rm -f "$(CURDIR)/.local/ci-runner-pool-plan.json"
	@shasum -a 256 "$(CI_RUNNER_POOL_DIR)/$(CI_RUNNER_POOL_PLAN)"

# Mutates the doku-lab cluster (the pool runners): only with explicit approval of the exact saved plan.
ci-runner-pool-apply:
	@test "$(CI_RUNNER_POOL_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: CI_RUNNER_POOL_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,CI_RUNNER_POOL_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,CI_RUNNER_POOL_PLAN_SHA256)' '$(CI_RUNNER_POOL_DIR)/$(CI_RUNNER_POOL_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(CI_RUNNER_POOL_DIR) apply -input=false $(CI_RUNNER_POOL_PLAN))
	@mv -f "$(CI_RUNNER_POOL_DIR)/$(CI_RUNNER_POOL_PLAN)" "$(CI_RUNNER_POOL_DIR)/ci-runner-pool.applied.tfplan"
	@chmod 0600 "$(CI_RUNNER_POOL_DIR)/terraform.tfstate"
	@echo "State updated locally: $(CI_RUNNER_POOL_DIR)/terraform.tfstate (this workstation only, never in Git)"

ci-runner-pool-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(CI_RUNNER_POOL_DIR),.all.children.ci_runner.hosts)

# Registrations and registry login come from the environment only; run it while Forgejo shows the pool runners idle.
#   scripts/secrets.py run /forgejo-runner/registry /forgejo-runner/ci-runner-02 -- make ci-runner-pool-configure CI_RUNNER_POOL_CONFIGURE_APPROVED=yes
# CI_RUNNER_POOL_ANSIBLE_ARGS adds arguments to ansible-playbook, e.g. --check (a dry run) or --limit ci-runner-02.
ci-runner-pool-configure:
	@test "$(CI_RUNNER_POOL_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the pool runners with CI_RUNNER_POOL_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in $(CI_RUNNER_POOL_SECRETS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /forgejo-runner/registry and /forgejo-runner/ci-runner-02)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/ci-runner-pool-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(CI_RUNNER_POOL_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-ci-runner.yml --diff $(CI_RUNNER_POOL_ANSIBLE_ARGS)

# ─────────────────────────────────────────────
# The merge gate's validation guest (TASK-118, docs/guides/validation-guest.md, OpenTofu on doku-tofu-modules):
# validation-01, VM 305 at .35 on pve-compute, where the lead runs the gate's steps units over SSH. No credential on
# it, no Forgejo runner. Order of a first deployment:
#   make validation-guest-plan VALIDATION_GUEST_ALLOCATION_REVIEWED=yes VALIDATION_GUEST_NEW_STATE=yes VALIDATION_GUEST_AVAILABLE_MIB=<fresh read> [VALIDATION_GUEST_MEMORY_MIB=3500] [VALIDATION_GUEST_EXCLUDE_STOPPED=<vmid>,…] MGMT_INPUT_SOURCE=…
#   make validation-guest-apply VALIDATION_GUEST_APPLY_APPROVED=yes VALIDATION_GUEST_PLAN_SHA256=<printed by the plan> MGMT_INPUT_SOURCE=…
#   make validation-guest-hostkeys
#   make validation-guest-configure VALIDATION_GUEST_CONFIGURE_APPROVED=yes VALIDATION_GUEST_DRIVER_KEY=<.pub> VALIDATION_GUEST_ANSIBLE_ARGS=--check
#   make validation-guest-configure VALIDATION_GUEST_CONFIGURE_APPROVED=yes VALIDATION_GUEST_DRIVER_KEY=<.pub>
# ─────────────────────────────────────────────
VALIDATION_GUEST_DIR := terraform/stacks/validation-guest
VALIDATION_GUEST_PLAN := validation-guest.tfplan
# The guest's memory in MiB (at least 2560), the lead's choice from actual capacity (decision 528 on #311).
VALIDATION_GUEST_MEMORY_MIB ?= 3500
# The memory preflight (scripts/ci-runner-pool-preflight.py on the saved plan: every guest's configured maximum on
# pve-compute plus this one, against the node less 3 GiB) is always enforced: a refusal or a failure to read moves the
# plan aside and prints no checksum. VALIDATION_GUEST_EXCLUDE_STOPPED=<vmid>,… leaves out stopped guests the operator
# keeps stopped (the script refuses a running one, one that starts at boot or one under HA); the target prints the
# list, and the list with each guest's reason goes on the work package with the plan summary.
VALIDATION_GUEST_EXCLUDE_STOPPED ?=

.PHONY: validation-guest-check validation-guest-plan validation-guest-apply validation-guest-hostkeys validation-guest-configure

validation-guest-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,validation-guest); d="$(DEPLOY_RUNNER_CHECK_DATA)/validation-guest"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(VALIDATION_GUEST_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(VALIDATION_GUEST_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(VALIDATION_GUEST_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(VALIDATION_GUEST_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-validation-guest.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/validation-guest.py

validation-guest-plan:
	@test "$(VALIDATION_GUEST_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation (VM 305, 192.168.0.35, reserved in NetBox), then set VALIDATION_GUEST_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	@printf '%s' "$(VALIDATION_GUEST_AVAILABLE_MIB)" | grep -Eq '^[1-9][0-9]{2,4}$$' || (echo "Set VALIDATION_GUEST_AVAILABLE_MIB to pve-compute's MemAvailable in MiB, read just now (docs/guides/validation-guest.md)" >&2; exit 1)
	@printf '%s' "$(VALIDATION_GUEST_MEMORY_MIB)" | grep -Eq '^[1-9][0-9]{3,4}$$' || (echo "VALIDATION_GUEST_MEMORY_MIB is the guest's memory in MiB (at least 2560)" >&2; exit 1)
	@printf '%s\n' "$(VALIDATION_GUEST_EXCLUDE_STOPPED)" | grep -Eq '^([0-9]{3,4}(,[0-9]{3,4})*)?$$' || (echo "VALIDATION_GUEST_EXCLUDE_STOPPED is a comma-separated list of VMIDs" >&2; exit 1)
	@echo "memory_mib=$(VALIDATION_GUEST_MEMORY_MIB) available_mib=$(VALIDATION_GUEST_AVAILABLE_MIB) exclude_stopped=$(or $(VALIDATION_GUEST_EXCLUDE_STOPPED),none) (record them on the work package)"
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(VALIDATION_GUEST_DIR)/terraform.tfvars" || (echo "Create the private $(VALIDATION_GUEST_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(VALIDATION_GUEST_DIR)/terraform.tfstate" || test "$(VALIDATION_GUEST_NEW_STATE)" = yes || (echo "No $(VALIDATION_GUEST_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (VALIDATION_GUEST_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(VALIDATION_GUEST_DIR)/$(VALIDATION_GUEST_PLAN)" || mv -f "$(VALIDATION_GUEST_DIR)/$(VALIDATION_GUEST_PLAN)" "$(VALIDATION_GUEST_DIR)/validation-guest.previous.tfplan"
	$(TOFU) -chdir=$(VALIDATION_GUEST_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(VALIDATION_GUEST_DIR) plan -input=false -var available_mib=$(VALIDATION_GUEST_AVAILABLE_MIB) -var memory_mib=$(VALIDATION_GUEST_MEMORY_MIB) -out=$(VALIDATION_GUEST_PLAN))
	$(call NETBOX_ALLOCATION,validation-guest,$(VALIDATION_GUEST_PLAN))
	@set -euo pipefail; umask 077; json="$(CURDIR)/.local/validation-guest-plan.json"; mkdir -p "$(CURDIR)/.local"; \
	$(TOFU) -chdir=$(VALIDATION_GUEST_DIR) show -json $(VALIDATION_GUEST_PLAN) > "$$json"
	$(call MGMT_RUN,$(VENV)/bin/python scripts/ci-runner-pool-preflight.py --plan-json $(CURDIR)/.local/validation-guest-plan.json --exclude-stopped "$(VALIDATION_GUEST_EXCLUDE_STOPPED)") || \
	  { rm -f "$(CURDIR)/.local/validation-guest-plan.json"; mv -f "$(VALIDATION_GUEST_DIR)/$(VALIDATION_GUEST_PLAN)" "$(VALIDATION_GUEST_DIR)/validation-guest.refused.tfplan"; exit 1; }
	@rm -f "$(CURDIR)/.local/validation-guest-plan.json"
	@shasum -a 256 "$(VALIDATION_GUEST_DIR)/$(VALIDATION_GUEST_PLAN)"

# Mutates the doku-lab cluster (validation-01 on pve-compute): only with explicit approval of the exact saved plan.
validation-guest-apply:
	@test "$(VALIDATION_GUEST_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: VALIDATION_GUEST_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,VALIDATION_GUEST_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,VALIDATION_GUEST_PLAN_SHA256)' '$(VALIDATION_GUEST_DIR)/$(VALIDATION_GUEST_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(VALIDATION_GUEST_DIR) apply -input=false $(VALIDATION_GUEST_PLAN))
	@mv -f "$(VALIDATION_GUEST_DIR)/$(VALIDATION_GUEST_PLAN)" "$(VALIDATION_GUEST_DIR)/validation-guest.applied.tfplan"
	@chmod 0600 "$(VALIDATION_GUEST_DIR)/terraform.tfstate"
	@echo "State updated locally: $(VALIDATION_GUEST_DIR)/terraform.tfstate (this workstation only, never in Git)"

validation-guest-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(VALIDATION_GUEST_DIR),.all.children.validation_guest.hosts)

# No secret: the driving account's public key file (the lead keeps the private half in .local/). VALIDATION_GUEST_ANSIBLE_ARGS
# adds arguments to ansible-playbook, e.g. --check (a dry run). Do not run it while a gate runs on the guest (the provider
# mirror's prune).
validation-guest-configure:
	@test "$(VALIDATION_GUEST_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the validation guest with VALIDATION_GUEST_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -f "$(VALIDATION_GUEST_DRIVER_KEY)" || (echo "Set VALIDATION_GUEST_DRIVER_KEY to the driving account's public key file (ssh-ed25519 .pub)" >&2; exit 1)
	@case "$(VALIDATION_GUEST_DRIVER_KEY)" in *.pub) ;; *) echo "VALIDATION_GUEST_DRIVER_KEY must name the .pub file, never the private key" >&2; exit 1;; esac
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/validation-guest-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(VALIDATION_GUEST_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-validation-guest.yml --diff \
	  -e validation_guest_driver_key_file="$(abspath $(VALIDATION_GUEST_DRIVER_KEY))" $(VALIDATION_GUEST_ANSIBLE_ARGS)

# ─────────────────────────────────────────────
# The headless orchestration VM (#595, docs/guides/agent-compute.md, OpenTofu on doku-tofu-modules):
# agent-compute-01 on pve-compute, which replaced mgmt-control-01 as the place where the lead and the workers run.
# VM 300 at .30 is the proposal of terraform/stacks/agent-compute/variables.tf until the lead confirms it in NetBox.
# Order of a first deployment (each step is the lead's, after review; the operator approved creating it at 8 GiB):
#   make agent-compute-plan AGENT_COMPUTE_ALLOCATION_REVIEWED=yes AGENT_COMPUTE_NEW_STATE=yes AGENT_COMPUTE_AVAILABLE_MIB=<fresh read> [AGENT_COMPUTE_EXCLUDE_STOPPED=<vmid>,…] MGMT_INPUT_SOURCE=…
#   make agent-compute-apply AGENT_COMPUTE_APPLY_APPROVED=yes AGENT_COMPUTE_PLAN_SHA256=<printed by the plan> MGMT_INPUT_SOURCE=…
#   make agent-compute-hostkeys
#   make agent-compute-configure AGENT_COMPUTE_CONFIGURE_APPROVED=yes AGENT_COMPUTE_ANSIBLE_ARGS=--check
#   make agent-compute-configure AGENT_COMPUTE_CONFIGURE_APPROVED=yes
# ─────────────────────────────────────────────
AGENT_COMPUTE_DIR := terraform/stacks/agent-compute
AGENT_COMPUTE_PLAN := agent-compute.tfplan
# 8192 to start (operator, #595); 12288 or 16384 later, a new plan with the same preflight.
AGENT_COMPUTE_MEMORY_MIB ?= 8192
# The VM's memory while it runs, for a later raise (0 for the first creation): the root then counts only the increase.
AGENT_COMPUTE_RUNNING_MEMORY_MIB ?= 0
# The memory preflight (scripts/ci-runner-pool-preflight.py on the saved plan, as for validation-guest) is always
# enforced; AGENT_COMPUTE_EXCLUDE_STOPPED=<vmid>,… leaves out the stopped Windows VMs the operator keeps stopped.
AGENT_COMPUTE_EXCLUDE_STOPPED ?=

.PHONY: agent-compute-check agent-compute-plan agent-compute-apply agent-compute-hostkeys agent-compute-configure

agent-compute-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,agent-compute); d="$(DEPLOY_RUNNER_CHECK_DATA)/agent-compute"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(AGENT_COMPUTE_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(AGENT_COMPUTE_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(AGENT_COMPUTE_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-agent-compute.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/agent-compute.py
	$(VENV)/bin/python tests/agent-browser.py

agent-compute-plan:
	@test "$(AGENT_COMPUTE_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation (VM 300, 192.168.0.30, reserved in NetBox), then set AGENT_COMPUTE_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	@printf '%s' "$(AGENT_COMPUTE_AVAILABLE_MIB)" | grep -Eq '^[1-9][0-9]{2,4}$$' || (echo "Set AGENT_COMPUTE_AVAILABLE_MIB to pve-compute's MemAvailable in MiB, read just now (docs/guides/agent-compute.md)" >&2; exit 1)
	@printf '%s' "$(AGENT_COMPUTE_MEMORY_MIB)" | grep -Eq '^(8192|12288|16384)$$' || (echo "AGENT_COMPUTE_MEMORY_MIB is 8192, 12288 or 16384" >&2; exit 1)
	@printf '%s' "$(AGENT_COMPUTE_RUNNING_MEMORY_MIB)" | grep -Eq '^(0|8192|12288|16384)$$' || (echo "AGENT_COMPUTE_RUNNING_MEMORY_MIB is 0 or the running VM's 8192, 12288 or 16384" >&2; exit 1)
	@printf '%s\n' "$(AGENT_COMPUTE_EXCLUDE_STOPPED)" | grep -Eq '^([0-9]{3,4}(,[0-9]{3,4})*)?$$' || (echo "AGENT_COMPUTE_EXCLUDE_STOPPED is a comma-separated list of VMIDs" >&2; exit 1)
	@echo "memory_mib=$(AGENT_COMPUTE_MEMORY_MIB) running_memory_mib=$(AGENT_COMPUTE_RUNNING_MEMORY_MIB) available_mib=$(AGENT_COMPUTE_AVAILABLE_MIB) exclude_stopped=$(or $(AGENT_COMPUTE_EXCLUDE_STOPPED),none) (record them on the work package)"
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(AGENT_COMPUTE_DIR)/terraform.tfvars" || (echo "Create the private $(AGENT_COMPUTE_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(AGENT_COMPUTE_DIR)/terraform.tfstate" || test "$(AGENT_COMPUTE_NEW_STATE)" = yes || (echo "No $(AGENT_COMPUTE_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (AGENT_COMPUTE_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(AGENT_COMPUTE_DIR)/$(AGENT_COMPUTE_PLAN)" || mv -f "$(AGENT_COMPUTE_DIR)/$(AGENT_COMPUTE_PLAN)" "$(AGENT_COMPUTE_DIR)/agent-compute.previous.tfplan"
	$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) plan -input=false -var available_mib=$(AGENT_COMPUTE_AVAILABLE_MIB) -var memory_mib=$(AGENT_COMPUTE_MEMORY_MIB) -var running_memory_mib=$(AGENT_COMPUTE_RUNNING_MEMORY_MIB) -out=$(AGENT_COMPUTE_PLAN))
	$(call NETBOX_ALLOCATION,agent-compute,$(AGENT_COMPUTE_PLAN))
	@set -euo pipefail; umask 077; json="$(CURDIR)/.local/agent-compute-plan.json"; mkdir -p "$(CURDIR)/.local"; \
	$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) show -json $(AGENT_COMPUTE_PLAN) > "$$json"
	$(call MGMT_RUN,$(VENV)/bin/python scripts/ci-runner-pool-preflight.py --plan-json $(CURDIR)/.local/agent-compute-plan.json --exclude-stopped "$(AGENT_COMPUTE_EXCLUDE_STOPPED)") || \
	  { rm -f "$(CURDIR)/.local/agent-compute-plan.json"; mv -f "$(AGENT_COMPUTE_DIR)/$(AGENT_COMPUTE_PLAN)" "$(AGENT_COMPUTE_DIR)/agent-compute.refused.tfplan"; exit 1; }
	@rm -f "$(CURDIR)/.local/agent-compute-plan.json"
	@shasum -a 256 "$(AGENT_COMPUTE_DIR)/$(AGENT_COMPUTE_PLAN)"

# Mutates the doku-lab cluster (agent-compute-01 on pve-compute): only with explicit approval of the exact saved plan.
agent-compute-apply:
	@test "$(AGENT_COMPUTE_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: AGENT_COMPUTE_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,AGENT_COMPUTE_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,AGENT_COMPUTE_PLAN_SHA256)' '$(AGENT_COMPUTE_DIR)/$(AGENT_COMPUTE_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) apply -input=false $(AGENT_COMPUTE_PLAN))
	@mv -f "$(AGENT_COMPUTE_DIR)/$(AGENT_COMPUTE_PLAN)" "$(AGENT_COMPUTE_DIR)/agent-compute.applied.tfplan"
	@chmod 0600 "$(AGENT_COMPUTE_DIR)/terraform.tfstate"
	@echo "State updated locally: $(AGENT_COMPUTE_DIR)/terraform.tfstate (this workstation only, never in Git; it moves with the migration, docs/guides/agent-compute.md)"

agent-compute-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(AGENT_COMPUTE_DIR),.all.children.agent_compute.hosts)

# No secret: the play installs packages and pinned tools, creates the accounts and the layout. AGENT_COMPUTE_ANSIBLE_ARGS
# adds arguments to ansible-playbook, e.g. --check (a dry run) or --tags layout.
agent-compute-configure:
	@test "$(AGENT_COMPUTE_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of agent-compute-01 with AGENT_COMPUTE_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/agent-compute-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-agent-compute.yml --diff $(AGENT_COMPUTE_ANSIBLE_ARGS)

# ─────────────────────────────────────────────
# Penpot design sessions on agent-compute-01 (#696, docs/guides/penpot-agent-sessions.md): a supervised headless
# Chromium per registered project (ansible/vars/penpot-sessions.yml), started by a consumer's `penpot-session start`.
#   make penpot-sessions-check                      offline: the registry, the role, the units, the supervisor's logic
#   scripts/secrets.py run /penpot -- make penpot-sessions-configure PENPOT_SESSIONS_CONFIGURE_APPROVED=yes
#                                                   accounts, sockets, units, limits, and the credentials the registry
#                                                   names, from the environment (without them: the rest, and their names)
#   scripts/secrets.py run /penpot -- make penpot-session-validate PENPOT_SESSION_VALIDATE_APPROVED=yes \
#     PENPOT_SESSION_FILE_A=<id of mcp-poc-a> PENPOT_SESSION_FILE_B=<id of mcp-poc-b>
#                                                   the live validation, on the host, as a consumer of infra-validation
# ─────────────────────────────────────────────
PENPOT_SESSION_PROJECT ?= infra-validation
PENPOT_SESSION_FILE_A ?=
PENPOT_SESSION_FILE_B ?=
# PENPOT_SESSIONS_ANSIBLE_ARGS adds arguments to ansible-playbook, e.g. --check or --tags credentials.
PENPOT_SESSIONS_ANSIBLE_ARGS ?=
PENPOT_SESSION_UUID := ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$$

.PHONY: penpot-sessions-check penpot-sessions-configure penpot-session-validate

penpot-sessions-check:
	$(ANSIBLE) ansible/playbooks/configure-penpot-sessions.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/penpot-session.py

penpot-sessions-configure:
	@test "$(PENPOT_SESSIONS_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the Penpot design sessions on agent-compute-01 with PENPOT_SESSIONS_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/agent-compute-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-penpot-sessions.yml --diff $(PENPOT_SESSIONS_ANSIBLE_ARGS)

# On agent-compute-01, as a consumer of the session (the lead, for infra-validation), with the identity's MCP key in the
# environment (PENPOT_MCP_TEST_KEY, /penpot). Touches only the two disposable files: a scratch page it creates and removes.
penpot-session-validate:
	@test "$(PENPOT_SESSION_VALIDATE_APPROVED)" = yes || (echo "Approve the live validation of the Penpot design session with PENPOT_SESSION_VALIDATE_APPROVED=yes" >&2; exit 1)
	@printf '%s' "$(PENPOT_SESSION_FILE_A)" | grep -Eq '$(PENPOT_SESSION_UUID)' && printf '%s' "$(PENPOT_SESSION_FILE_B)" | grep -Eq '$(PENPOT_SESSION_UUID)' || \
	  (echo "Set PENPOT_SESSION_FILE_A and PENPOT_SESSION_FILE_B to the ids of the disposable files mcp-poc-a and mcp-poc-b" >&2; exit 1)
	$(VENV)/bin/python scripts/penpot-session-validate.py --project "$(PENPOT_SESSION_PROJECT)" --file-a "$(PENPOT_SESSION_FILE_A)" --file-b "$(PENPOT_SESSION_FILE_B)"

# ─────────────────────────────────────────────
# The rack display's kiosk VM (#465; docs/architecture/kiosk-display.md, runbook docs/guides/kiosk-vm.md, OpenTofu on
# doku-tofu-modules): infra-kiosk-01 on pve-lab, on its virtual display until the operator decides the host
# steps. Order of a first deployment:
#   make kiosk-plan KIOSK_ALLOCATION_REVIEWED=yes KIOSK_NEW_STATE=yes MGMT_INPUT_SOURCE=…
#   make kiosk-apply KIOSK_APPLY_APPROVED=yes KIOSK_PLAN_SHA256=<printed by the plan> MGMT_INPUT_SOURCE=…
#   make kiosk-hostkeys
#   (the kiosk role, #466, configures the guest)
# After the operator's decision on the host steps (its decision work package), the second stage:
#   make kiosk-mappings KIOSK_MAPPINGS_APPROVED=yes          cluster resource mappings, no change on a running guest
#   make kiosk-display-host KIOSK_DISPLAY_HOST_APPROVED=yes   pve-lab's hand-over files (KIOSK_DISPLAY_STATE=absent: inverse)
#   make kiosk-root-options KIOSK_ROOT_OPTIONS_APPROVED=yes   the VM's hookscript and ROM file, which only root@pam may set (VM stopped)
#   the rehearsal without a VM (runbook), then a plan of the root with started = false and display_mapping,
#   hook_script, touch_mappings and firmware set, firmware first (runbook, steps 5 and 6).
# ─────────────────────────────────────────────
KIOSK_DIR := terraform/stacks/kiosk
KIOSK_PLAN := kiosk.tfplan
# pve-lab's address for the kiosk mapping targets below; kiosk-hostkeys takes the node from PVE_NODE_ADDRESSES (#827).
KIOSK_HOST ?= 192.168.0.16
# The adapter's function 0 and its HDMI audio function, each by its full address, as two mappings (kiosk-display,
# kiosk-display-audio): a path without a function would pass every function of slot 64:00, the PSP and the USB4
# controllers included. The touch screen and the display's own HID (#464's findings): one USB mapping names one device
# per node, so they are two mappings.
KIOSK_GPU_DEVICE ?= 0000:64:00.0
KIOSK_AUDIO_DEVICE ?= 0000:64:00.1
KIOSK_TOUCH_ID ?= 27c0:0859
KIOSK_HID_ID ?= 1b1c:1d0d
KIOSK_DISPLAY_STATE ?= present

.PHONY: kiosk-check kiosk-plan kiosk-apply kiosk-hostkeys kiosk-mappings kiosk-mappings-remove kiosk-display-host kiosk-root-options

# Offline only: mocked provider, no backend, no credential; the host play is only syntax-checked, never run.
kiosk-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,kiosk); d="$(DEPLOY_RUNNER_CHECK_DATA)/kiosk"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(KIOSK_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(KIOSK_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(KIOSK_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(KIOSK_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-kiosk-display-host.yml --syntax-check -i ansible/inventories/proxmox-hosts.yml
	$(VENV)/bin/python tests/kiosk-vm.py

kiosk-plan:
	@test "$(KIOSK_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in terraform.tfvars (proposed VM 356, 192.168.0.56; free in NetBox), then set KIOSK_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(KIOSK_DIR)/terraform.tfvars" || (echo "Create the private $(KIOSK_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(KIOSK_DIR)/terraform.tfstate" || test "$(KIOSK_NEW_STATE)" = yes || (echo "No $(KIOSK_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (KIOSK_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(KIOSK_DIR)/$(KIOSK_PLAN)" || mv -f "$(KIOSK_DIR)/$(KIOSK_PLAN)" "$(KIOSK_DIR)/kiosk.previous.tfplan"
	$(TOFU) -chdir=$(KIOSK_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(KIOSK_DIR) plan -input=false -out=$(KIOSK_PLAN))
	$(call NETBOX_ALLOCATION,kiosk,$(KIOSK_PLAN))
	@shasum -a 256 "$(KIOSK_DIR)/$(KIOSK_PLAN)"

# Mutates the doku-lab cluster (infra-kiosk-01 on pve-lab): only with explicit approval of the exact saved plan.
kiosk-apply:
	@test "$(KIOSK_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: KIOSK_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,KIOSK_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,KIOSK_PLAN_SHA256)' '$(KIOSK_DIR)/$(KIOSK_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(KIOSK_DIR) apply -input=false $(KIOSK_PLAN))
	@mv -f "$(KIOSK_DIR)/$(KIOSK_PLAN)" "$(KIOSK_DIR)/kiosk.applied.tfplan"
	@chmod 0600 "$(KIOSK_DIR)/terraform.tfstate"
	@echo "State updated locally: $(KIOSK_DIR)/terraform.tfstate (this workstation only, never in Git)"

kiosk-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(KIOSK_DIR),.all.children.kiosk.hosts)

# Cluster configuration only (as mgmt-gpu-mapping does for igpu): declares the mappings and lets the token use them.
# Changes nothing on a running guest and nothing on pve-lab's drivers. Refuses an address that is not one function, a
# function that shares its IOMMU group, a USB device that is not plugged in, and an existing mapping whose path is not
# the one below (it never updates a mapping: a kiosk-display created for the whole slot is removed first, runbook).
kiosk-mappings:
	@test "$(KIOSK_MAPPINGS_APPROVED)" = yes || (echo "Approve the kiosk's resource mappings and their permission with KIOSK_MAPPINGS_APPROVED=yes" >&2; exit 1)
	@ssh -o BatchMode=yes root@$(KIOSK_HOST) 'set -eu; test "$$(hostname)" = pve-lab || { echo "not pve-lab" >&2; exit 1; }; \
	for m in "kiosk-display $(KIOSK_GPU_DEVICE) graphics-adapter" "kiosk-display-audio $(KIOSK_AUDIO_DEVICE) HDMI-audio-function"; do set -- $$m; \
	  echo "$$2" | grep -Eq "^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$$" || { echo "$$1: $$2 is not one function (domain:bus:slot.function)" >&2; exit 1; }; \
	  s=/sys/bus/pci/devices/$$2; test -e $$s || { echo "$$1: $$2 is not on pve-lab" >&2; exit 1; }; \
	  test "$$(ls $$s/iommu_group/devices | wc -l)" = 1 || { echo "$$2 shares its IOMMU group" >&2; exit 1; }; \
	  existing="$$(pvesh get /cluster/mapping/pci/$$1 --output-format json 2>/dev/null || true)"; \
	  if [ -n "$$existing" ]; then echo "$$existing" | grep -q "path=$$2[,\"]" || { echo "$$1 exists with another path (a whole-slot mapping?): remove it first (runbook, Reassigning the mappings)" >&2; exit 1; }; continue; fi; \
	  pvesh create /cluster/mapping/pci --id $$1 --description "pve-lab $$3 $$2, for the kiosk VM (#465)" \
	    --map "node=$$(hostname),path=$$2,id=$$(cut -c3- $$s/vendor):$$(cut -c3- $$s/device),subsystem-id=$$(cut -c3- $$s/subsystem_vendor):$$(cut -c3- $$s/subsystem_device),iommugroup=$$(basename "$$(readlink $$s/iommu_group)")"; \
	done; \
	for m in "kiosk-touch $(KIOSK_TOUCH_ID) touch-screen" "kiosk-hid $(KIOSK_HID_ID) display-controls"; do set -- $$m; \
	  lsusb -d $$2 >/dev/null || { echo "USB $$2 ($$1) is not plugged into pve-lab" >&2; exit 1; }; \
	  pvesh get /cluster/mapping/usb --output-format json | grep -q "\"id\":\"$$1\"" \
	    || pvesh create /cluster/mapping/usb --id $$1 --description "XENEON EDGE $$3 on pve-lab, for the kiosk VM (#465)" --map "node=$$(hostname),id=$$2"; \
	done; \
	for p in pci/kiosk-display pci/kiosk-display-audio usb/kiosk-touch usb/kiosk-hid; do pveum acl modify /mapping/$$p --users tofu@pve --tokens "tofu@pve!mgmt" --roles PVEMappingUser; done; \
	pvesh get /cluster/mapping/pci --output-format json; pvesh get /cluster/mapping/usb --output-format json'

# The inverse: only once no VM uses them (the root's second stage off, applied). Takes the token's permission off each
# mapping, then the mapping itself.
kiosk-mappings-remove:
	@test "$(KIOSK_MAPPINGS_APPROVED)" = yes || (echo "Approve removing the kiosk's resource mappings with KIOSK_MAPPINGS_APPROVED=yes" >&2; exit 1)
	@ssh -o BatchMode=yes root@$(KIOSK_HOST) 'set -eu; \
	if grep -lE "mapping=kiosk-(display|display-audio|touch|hid)(,|$$)" /etc/pve/nodes/*/qemu-server/*.conf; then echo "a VM still uses a kiosk mapping (above)" >&2; exit 1; fi; \
	for p in pci/kiosk-display pci/kiosk-display-audio usb/kiosk-touch usb/kiosk-hid; do \
	  pveum acl delete /mapping/$$p --users tofu@pve --tokens "tofu@pve!mgmt" --roles PVEMappingUser 2>/dev/null || true; \
	  if pvesh get /cluster/mapping/$$p >/dev/null 2>&1; then pvesh delete /cluster/mapping/$$p; fi; done'

# The two options of the VM that Proxmox lets only root@pam set ("only root can set 'hookscript' config", "only
# root@pam can set 'romfile' option"); the OpenTofu token cannot, and the root declares them. Written here, as root on
# pve-lab, exactly what the root declares (hook_script, the first hostpci's rom_file and the two mappings), so that the
# plan shows no change for them and the token applies the rest. Refuses a running VM and any other host. Again
# whenever the ROM or the hook change (runbook, step 6). The VMID is the root's own output.
kiosk-root-options:
	@test "$(KIOSK_ROOT_OPTIONS_APPROVED)" = yes || (echo "Approve setting the kiosk VM's hookscript and ROM file as root with KIOSK_ROOT_OPTIONS_APPROVED=yes (the VM stopped)" >&2; exit 1)
	@set -euo pipefail; vmid="$$($(TOFU) -chdir=$(KIOSK_DIR) output -json ansible_inventory | jq -r '.all.children.kiosk.hosts | to_entries[] | select(.value.proxmox_node == "pve-lab") | .value.vm_id')"; \
	echo "$$vmid" | grep -Eq '^[0-9]+$$' || { echo "no VM of the kiosk root on pve-lab in its output" >&2; exit 1; }; \
	ssh -o BatchMode=yes root@$(KIOSK_HOST) "set -eu; test \"\$$(hostname)\" = pve-lab || { echo 'not pve-lab' >&2; exit 1; }; \
	state=\$$(qm status $$vmid | sed 's/^status: //'); test \"\$$state\" = stopped || { echo \"VM $$vmid is \$$state: stop it first (qm shutdown $$vmid)\" >&2; exit 1; }; \
	qm set $$vmid --hookscript local:snippets/kiosk-display.sh; \
	qm set $$vmid --hostpci0 mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom --hostpci1 mapping=kiosk-display-audio,pcie=1; \
	qm config $$vmid"

# pve-lab's side of the hand-over (ansible/roles/pve_kiosk_display): only with the operator's decision; never run by a
# test or a default target. KIOSK_DISPLAY_STATE=absent is its inverse. KIOSK_DISPLAY_ANSIBLE_ARGS=--check is a dry run.
kiosk-display-host:
	@test "$(KIOSK_DISPLAY_HOST_APPROVED)" = yes || (echo "pve-lab's only console is at stake: approve with KIOSK_DISPLAY_HOST_APPROVED=yes after the operator's decision" >&2; exit 1)
	@case "$(KIOSK_DISPLAY_STATE)" in present|absent) ;; *) echo "KIOSK_DISPLAY_STATE is present or absent" >&2; exit 1;; esac
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i ansible/inventories/proxmox-hosts.yml ansible/playbooks/configure-kiosk-display-host.yml --diff \
	  -e kiosk_display_host_approved=true -e kiosk_display_state=$(KIOSK_DISPLAY_STATE) $(KIOSK_DISPLAY_ANSIBLE_ARGS)

# ─────────────────────────────────────────────
# Network boot for the physical Proxmox hosts (#1107; guide docs/guides/network-provisioning.md): infra-provisioning-01 on
# pve-core, TFTP and HTTP only. Order of a first deployment (the bucket and its two keys first: garage-buckets-apply):
#   make provisioning-plan PROVISIONING_ALLOCATION_REVIEWED=yes PROVISIONING_NEW_STATE=yes MGMT_INPUT_SOURCE=…
#   make provisioning-apply PROVISIONING_APPLY_APPROVED=yes PROVISIONING_PLAN_SHA256=<printed by the plan> MGMT_INPUT_SOURCE=…
#   make provisioning-hostkeys
#   scripts/secrets.py run /provisioning -- make provisioning-configure PROVISIONING_CONFIGURE_APPROVED=yes
#   scripts/secrets.py run /provisioning -- make provisioning-publish PROVISIONING_PUBLISH_APPROVED=yes; make provisioning-status
# ─────────────────────────────────────────────
PROVISIONING_DIR := terraform/stacks/provisioning
PROVISIONING_PLAN := provisioning.tfplan
# The official release prepared by doku_proxmox_bootstrap's release stage (guide), with its SHA256SUMS and release.json.
PROVISIONING_RELEASE_DIR ?= .local/proxmox-install/pxe/release
PROVISIONING_LIVE_DIR ?= .local/proxmox-install/pxe/live
PROVISIONING_LIVE_ISO ?= .local/proxmox-install/iso/debian-live-13.8.0-amd64-standard.iso
# The network installation's release (#1237): make provisioning-http-release, published by provisioning-publish.
PROVISIONING_HTTP_RELEASE_DIR ?= .local/proxmox-install/pxe/http/release
PROVISIONING_SERVER = debian@$$($(TOFU) -chdir=$(PROVISIONING_DIR) output -json addresses | jq -r '.[]')

.PHONY: provisioning-check provisioning-plan provisioning-apply provisioning-hostkeys provisioning-configure provisioning-live-release provisioning-publish provisioning-status provisioning-observations \
	provisioning-http-release provisioning-authorize provisioning-authorizations provisioning-revoke provisioning-finish \
	provisioning-waiting provisioning-cards provisioning-card \
	proxmox-install-root-password

provisioning-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,provisioning); d="$(DEPLOY_RUNNER_CHECK_DATA)/provisioning"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(PROVISIONING_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(PROVISIONING_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(PROVISIONING_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(PROVISIONING_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-provisioning.yml --syntax-check -i localhost,
	$(VENV)/bin/python tests/provisioning.py

provisioning-plan:
	@test "$(PROVISIONING_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in terraform.tfvars (VM 357, 192.168.0.57; free in NetBox), then set PROVISIONING_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(PROVISIONING_DIR)/terraform.tfvars" || (echo "Create the private $(PROVISIONING_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(PROVISIONING_DIR)/terraform.tfstate" || test "$(PROVISIONING_NEW_STATE)" = yes || (echo "No $(PROVISIONING_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (PROVISIONING_NEW_STATE=yes); otherwise copy the state from where it was applied" >&2; exit 1)
	@test ! -e "$(PROVISIONING_DIR)/$(PROVISIONING_PLAN)" || mv -f "$(PROVISIONING_DIR)/$(PROVISIONING_PLAN)" "$(PROVISIONING_DIR)/provisioning.previous.tfplan"
	$(TOFU) -chdir=$(PROVISIONING_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(PROVISIONING_DIR) plan -input=false -out=$(PROVISIONING_PLAN))
	$(call NETBOX_ALLOCATION,provisioning,$(PROVISIONING_PLAN))
	@shasum -a 256 "$(PROVISIONING_DIR)/$(PROVISIONING_PLAN)"

# Mutates the doku-lab cluster (infra-provisioning-01 on pve-core): only with explicit approval of the exact saved plan.
provisioning-apply:
	@test "$(PROVISIONING_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: PROVISIONING_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,PROVISIONING_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,PROVISIONING_PLAN_SHA256)' '$(PROVISIONING_DIR)/$(PROVISIONING_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(PROVISIONING_DIR) apply -input=false $(PROVISIONING_PLAN))
	@mv -f "$(PROVISIONING_DIR)/$(PROVISIONING_PLAN)" "$(PROVISIONING_DIR)/provisioning.applied.tfplan"
	@chmod 0600 "$(PROVISIONING_DIR)/terraform.tfstate"
	@echo "State updated locally: $(PROVISIONING_DIR)/terraform.tfstate (this workstation only, never in Git)"

provisioning-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(PROVISIONING_DIR),.all.children.provisioning.hosts)

provisioning-configure:
	@test "$(PROVISIONING_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the network boot VM with PROVISIONING_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${BOOT_IMAGES_READ_SECRET_ACCESS_KEY:-}" || { echo "Run through scripts/secrets.py run /provisioning -- make provisioning-configure ... (the bucket's read-only key)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/provisioning-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(PROVISIONING_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-provisioning.yml --diff $(PROVISIONING_ANSIBLE_ARGS)

# Copies the prepared official release into the catalogue, checked on both sides; a published release is never changed.
provisioning-publish:
	@test "$(PROVISIONING_PUBLISH_APPROVED)" = yes || (echo "Approve publishing the boot files to the catalogue with PROVISIONING_PUBLISH_APPROVED=yes" >&2; exit 1)
	@scripts/provisioning-publish.sh "$(PROVISIONING_RELEASE_DIR)"
	@scripts/provisioning-publish.sh "$(PROVISIONING_LIVE_DIR)"
	@if [ -e "$(PROVISIONING_HTTP_RELEASE_DIR)/release.json" ]; then scripts/provisioning-publish.sh "$(PROVISIONING_HTTP_RELEASE_DIR)"; fi

# The discovery's live system out of the pinned Debian image, for the network; reads and writes .local/ only.
provisioning-live-release:
	@PYTHON=$(VENV)/bin/python scripts/provisioning-live-release.sh "$(PROVISIONING_LIVE_ISO)" "$(PROVISIONING_LIVE_DIR)"

# Read-only: what a machine would fetch, over TFTP and HTTP, and that the checksums are those of the local releases.
provisioning-status:
	@address="$$($(TOFU) -chdir=$(PROVISIONING_DIR) output -json addresses | jq -r '.[]')"; \
	$(VENV)/bin/python scripts/provisioning-status.py --full "$$address" "$(PROVISIONING_RELEASE_DIR)" && \
	$(VENV)/bin/python scripts/provisioning-status.py --full --variable live "$$address" "$(PROVISIONING_LIVE_DIR)"

# The observations machines sent in discovery, to .local/ (private), each checked. Claims from the LAN, not facts.
provisioning-observations:
	@PYTHON=$(VENV)/bin/python scripts/provisioning-observations.sh \
	  "debian@$$($(TOFU) -chdir=$(PROVISIONING_DIR) output -json addresses | jq -r '.[]')" .local/proxmox-install/observations

# The network installation (#1237, brief 5611; guide docs/guides/network-provisioning.md). The release: the official
# installer in fetch mode http, pinned to the VM's certificate (read over SSH), no secret; published by
# provisioning-publish. PROXMOX_ISO_DOWNLOAD=yes fetches the official ISO when missing.
provisioning-http-release:
	$(VENV)/bin/python scripts/provisioning-network.py release --server "$(PROVISIONING_SERVER)"$(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)), --download)

# Opens one authorization on the VM: the plan the operator authorized (PROXMOX_PLAN_DIGEST, behind the ISO's gate), the
# device's observation (PROVISIONING_OBSERVATION, default its observation.json; at most 24 hours old, agreeing with the
# input), valid PROVISIONING_VALID_MINUTES (default 60). The menu then offers "Install Proxmox VE as authorized" to that
# machine; its answer is released once. The root password comes from the input's Phase reference (to check the plan):
#   scripts/secrets.py run <the input's secret path> -- make provisioning-authorize PROVISIONING_AUTHORIZE_APPROVED=yes PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<digest>
provisioning-authorize:
	@test "$(PROVISIONING_AUTHORIZE_APPROVED)" = yes || (echo "An authorization lets the machine erase its planned disk from the network menu: approve with PROVISIONING_AUTHORIZE_APPROVED=yes after the operator authorized the plan" >&2; exit 1)
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	@test -n "$(PROXMOX_PLAN_DIGEST)" || { echo "Set PROXMOX_PLAN_DIGEST=<the plan digest the operator authorized>" >&2; exit 1; }
	$(VENV)/bin/python scripts/provisioning-network.py authorize --server "$(PROVISIONING_SERVER)" --device "$(PROXMOX_DEVICE)" --authorized-digest "$(PROXMOX_PLAN_DIGEST)" --valid-minutes "$(or $(PROVISIONING_VALID_MINUTES),60)"$(if $(PROVISIONING_OBSERVATION), --observation "$(PROVISIONING_OBSERVATION)")

# Read-only: the authorizations on the VM and their state (open, expired, used, closed, revoked).
provisioning-authorizations:
	$(VENV)/bin/python scripts/provisioning-network.py authorizations --server "$(PROVISIONING_SERVER)"

provisioning-revoke:
	@test -n "$(PROVISIONING_AUTHORIZATION)" || { echo "Set PROVISIONING_AUTHORIZATION=<the authorization id>" >&2; exit 1; }
	$(VENV)/bin/python scripts/provisioning-network.py revoke --server "$(PROVISIONING_SERVER)" --authorization "$(PROVISIONING_AUTHORIZATION)"

# Read-only (#1304): the machines in discovery that wait for their approval (model, since when), and the card registry
# the menu reads (installed: leaves to its own disk by itself; hold: nothing starts by itself).
provisioning-waiting:
	$(VENV)/bin/python scripts/provisioning-network.py waiting --server "$(PROVISIONING_SERVER)"

provisioning-cards:
	$(VENV)/bin/python scripts/provisioning-network.py cards --server "$(PROVISIONING_SERVER)"

# One card in the registry on the VM, never in Git: installed (a machine installed here before #1304), hold (known, its
# old disk must not start: a retired machine) or forget (a new machine again: discovery starts by itself, then waits).
# None of them erases or starts an installation: only an authorization does.
provisioning-card:
	@test -n "$(PROVISIONING_CARD)" || { echo "Set PROVISIONING_CARD=<the card's address>" >&2; exit 1; }
	@test -n "$(PROVISIONING_CARD_CLASS)" || { echo "Set PROVISIONING_CARD_CLASS=installed|hold|forget" >&2; exit 1; }
	$(VENV)/bin/python scripts/provisioning-network.py card --server "$(PROVISIONING_SERVER)" --card "$(PROVISIONING_CARD)" --class "$(PROVISIONING_CARD_CLASS)"

# Right after provisioning-authorize, with the same device and authorization (#1237): waits for the installer's notice
# (PROVISIONING_FINISH_MINUTES, default 60), compares it with the approved input, reaches the new host with the notice's
# host keys only, checks it, sets its root password from its crypt made here (chpasswd -e), puts its disk first in the
# boot order (one restart), adds the verified keys to PROVISIONING_KNOWN_HOSTS, observes it and names the netbox-machine
# command; one result line. Run again after an interruption: no step twice. It needs nobody at the machine:
#   scripts/secrets.py run <the input's secret path> -- make provisioning-finish PROXMOX_DEVICE=<device> PROVISIONING_AUTHORIZATION=<id> PROVISIONING_KNOWN_HOSTS=<file>
provisioning-finish:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	@test -n "$(PROVISIONING_AUTHORIZATION)" || { echo "Set PROVISIONING_AUTHORIZATION=<the authorization id provisioning-authorize printed>" >&2; exit 1; }
	@test -n "$(PROVISIONING_KNOWN_HOSTS)" || { echo "Set PROVISIONING_KNOWN_HOSTS=<the known_hosts file the new host's verified keys are added to>" >&2; exit 1; }
	$(VENV)/bin/python scripts/provisioning-network.py finish --server "$(PROVISIONING_SERVER)" --device "$(PROXMOX_DEVICE)" --authorization "$(PROVISIONING_AUTHORIZATION)" --known-hosts "$(PROVISIONING_KNOWN_HOSTS)" --minutes "$(or $(PROVISIONING_FINISH_MINUTES),60)"

# The manual way, after a network installation, only once the operator saw it finish on that machine's own screen: SSH to the new host,
# pinned to the host keys of the installer's notice, sets its root password from the input's Phase reference (the answer
# carried a throw-away one). If the real machine was refused its answer, revoke instead: a notice can come from whoever
# took the answer on the LAN.
#   scripts/secrets.py run <the input's secret path> -- make proxmox-install-root-password PROXMOX_ROOT_PASSWORD_APPROVED=yes PROXMOX_DEVICE=<device> PROVISIONING_AUTHORIZATION=<id>
proxmox-install-root-password:
	@test "$(PROXMOX_ROOT_PASSWORD_APPROVED)" = yes || (echo "Setting a new host's root password needs PROXMOX_ROOT_PASSWORD_APPROVED=yes, the operator's statement that this machine's own screen showed the installation finishing (if the real machine was refused its answer: make provisioning-revoke, never this target)" >&2; exit 1)
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	@test -n "$(PROVISIONING_AUTHORIZATION)" || { echo "Set PROVISIONING_AUTHORIZATION=<the authorization id>" >&2; exit 1; }
	ANSIBLE_HOST_KEY_CHECKING=True $(VENV)/bin/python scripts/provisioning-network.py root-password --server "$(PROVISIONING_SERVER)" --device "$(PROXMOX_DEVICE)" --authorization "$(PROVISIONING_AUTHORIZATION)"

# Approval of a runner plan happens here, over SSH, never in a Forgejo job (whose logs are public and whose
# code any branch can change). Review shows the saved plan from the runner itself; approve writes the
# root-owned approval file the wrapper requires before `apply`.
DEPLOY_ROOT ?=
DEPLOY_RUNNER_SSH = ssh -o StrictHostKeyChecking=yes -o BatchMode=yes "debian@$$($(TOFU) -chdir=$(DEPLOY_RUNNER_DIR) output -raw address)"
define DEPLOY_ROOT_REQUIRED
	@printf '%s' "$(DEPLOY_ROOT)" | grep -Eq '^[a-z0-9][a-z0-9-]{0,62}$$' || (echo "Set DEPLOY_ROOT to a runner root, e.g. DEPLOY_ROOT=ci-disposable" >&2; exit 1)
endef

.PHONY: deploy-runner-review deploy-runner-approve
deploy-runner-review:
	$(DEPLOY_ROOT_REQUIRED)
	$(DEPLOY_RUNNER_SSH) sudo -n -u deploy /usr/local/sbin/homelab-deploy "$(DEPLOY_ROOT)" show

deploy-runner-approve:
	@test "$(DEPLOY_RUNNER_APPROVE)" = yes || (echo "Approve the reviewed plan explicitly: DEPLOY_RUNNER_APPROVE=yes" >&2; exit 1)
	$(DEPLOY_ROOT_REQUIRED)
	$(call PLAN_SHA256_REQUIRED,DEPLOY_PLAN_SHA256)
	printf '%s\n' '$(call PLAN_SHA256_OF,DEPLOY_PLAN_SHA256)' | $(DEPLOY_RUNNER_SSH) "sudo -n sh -c 'umask 022; cat > /etc/homelab-deploy/approvals/$(DEPLOY_ROOT).sha256'"
	@echo "Approved $(call PLAN_SHA256_OF,DEPLOY_PLAN_SHA256) for $(DEPLOY_ROOT); dispatch Deploy → apply with this SHA256."

# ─────────────────────────────────────────────
# Disposable Linux VM on pve-lab (TASK-058): one of the slots lab-disp-01..04 (VMID 901-904, 192.168.0.241-.244),
# claimed in NetBox, created, configured, verified and removed by scripts/disposable-vm.py, from the operator
# workstation only. Credentials from the secret store through doku-secrets, in the environment only; one state
# per lease in .local/disposable/<name>/. Destroying the workflow's own VM after its ownership guards pass is
# routine under ADR-021; guide: docs/guides/disposable-vm.md.
# ─────────────────────────────────────────────
DISPOSABLE_VM := $(VENV)/bin/python scripts/disposable-vm.py
# The pinned doku-secrets CLI with this repository's settings (doku-secrets.toml) and store selection, the same
# .local/secret-store file the operator's entry point reads (TASK-051).
DOKU_SECRETS ?= $(VENV)/bin/doku-secrets --config $(CURDIR)/doku-secrets.toml --store-file $(CURDIR)/.local/secret-store
DISPOSABLE_OWNER ?=
DISPOSABLE_NAME ?=
DISPOSABLE_SIZE ?= small
DISPOSABLE_TTL ?= 24h
DISPOSABLE_KEEP_ON_FAILURE ?=
# Operator input reaches the recipes only as quoted environment variables, checked whole by bash before use;
# make never expands these values into a command line.
export DISPOSABLE_OWNER DISPOSABLE_NAME DISPOSABLE_SIZE DISPOSABLE_TTL
DISPOSABLE_OWNER_RE := ^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$$

.PHONY: disposable-vm-check disposable-vm-up disposable-vm-down disposable-vm-list

# Offline only: plan-guard fixtures, fake Proxmox, Make guards; no credential, nothing contacted.
disposable-vm-check:
	$(VENV)/bin/python tests/disposable-vm.py
	$(ANSIBLE) --syntax-check -i ansible/inventories/homelab.yml ansible/playbooks/configure-disposable-vm.yml

disposable-vm-up:
	@test "$(DISPOSABLE_VM_APPROVED)" = yes || (echo "Creating a disposable VM on pve-lab needs DISPOSABLE_VM_APPROVED=yes" >&2; exit 1)
	@[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "Set DISPOSABLE_OWNER to who the VM is for (letters, digits, . _ @ -, at most 64)" >&2; exit 1; }
	@[[ "$$DISPOSABLE_SIZE" =~ ^(small|medium)$$ ]] || { echo "DISPOSABLE_SIZE is small or medium" >&2; exit 1; }
	@[[ "$$DISPOSABLE_TTL" =~ ^[1-9][0-9]{0,2}[hd]$$ ]] || { echo "DISPOSABLE_TTL is hours or days, e.g. 24h" >&2; exit 1; }
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(DOKU_SECRETS) run /pve-management /netbox -- $(DISPOSABLE_VM) up --owner "$$DISPOSABLE_OWNER" --size "$$DISPOSABLE_SIZE" --ttl "$$DISPOSABLE_TTL"$(if $(filter yes,$(DISPOSABLE_KEEP_ON_FAILURE)), --keep-on-failure)

disposable-vm-down:
	@test "$(DISPOSABLE_VM_APPROVED)" = yes || (echo "Destroying a disposable VM needs DISPOSABLE_VM_APPROVED=yes" >&2; exit 1)
	@[[ "$$DISPOSABLE_NAME" =~ ^lab-disp-0[1-4]$$ ]] || { echo "Set DISPOSABLE_NAME to one slot, lab-disp-01..04 (make disposable-vm-list)" >&2; exit 1; }
	@[[ -z "$$DISPOSABLE_OWNER" || "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "DISPOSABLE_OWNER: letters, digits, . _ @ -" >&2; exit 1; }
	$(DOKU_SECRETS) run /pve-management /netbox -- $(DISPOSABLE_VM) down --name "$$DISPOSABLE_NAME" $${DISPOSABLE_OWNER:+--owner "$$DISPOSABLE_OWNER"}

# Read-only: the leases NetBox holds and the lease directories on this workstation.
disposable-vm-list:
	$(DOKU_SECRETS) run /netbox -- $(DISPOSABLE_VM) list

# ─────────────────────────────────────────────
# k3s cluster on doku-lab (M004, ADR-011, OpenTofu + Ansible)
# VMs from terraform/stacks/k3s, applied from the operator workstation with the same token and gates as
# mgmt-*; k3s from ansible/playbooks/configure-k3s.yml with K3S_TOKEN from Infisical dev:/k3s.
# Rebuild one node from IaC: k3s-cluster-plan K3S_CLUSTER_REPLACE=<name>, apply, hostkeys, configure.
# ─────────────────────────────────────────────

K3S_CLUSTER_DIR := terraform/stacks/k3s
K3S_CLUSTER_PLAN := k3s.tfplan
K3S_CLUSTER_REPLACE ?=

.PHONY: k3s-cluster-check k3s-cluster-plan k3s-cluster-apply k3s-cluster-hostkeys k3s-cluster-configure

# Offline only: no credentials, no backend, mocked provider.
k3s-cluster-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/k3s"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(K3S_CLUSTER_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(K3S_CLUSTER_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(K3S_CLUSTER_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(K3S_CLUSTER_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-k3s.yml --syntax-check -i ansible/inventories/homelab.yml
	bash -n scripts/pin-guest-hostkey.sh
	$(VENV)/bin/python tests/k3s-cluster.py

k3s-cluster-plan:
	@test "$(K3S_CLUSTER_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(K3S_CLUSTER_DIR)/terraform.tfvars, then set K3S_CLUSTER_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	@test -z "$(K3S_CLUSTER_REPLACE)" || printf '%s' "$(K3S_CLUSTER_REPLACE)" | grep -Eq '^k3s-(server|agent)-[0-9]{2}$$' || (echo "K3S_CLUSTER_REPLACE must name one k3s VM, e.g. k3s-server-01" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(K3S_CLUSTER_DIR)/terraform.tfvars" || (echo "Create the private $(K3S_CLUSTER_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(K3S_CLUSTER_DIR)/terraform.tfstate" || test "$(K3S_CLUSTER_NEW_STATE)" = yes || (echo "No $(K3S_CLUSTER_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (K3S_CLUSTER_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(K3S_CLUSTER_DIR)/$(K3S_CLUSTER_PLAN)" || mv -f "$(K3S_CLUSTER_DIR)/$(K3S_CLUSTER_PLAN)" "$(K3S_CLUSTER_DIR)/k3s.previous.tfplan"
	$(TOFU) -chdir=$(K3S_CLUSTER_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(K3S_CLUSTER_DIR) plan -input=false -out=$(K3S_CLUSTER_PLAN) $(if $(K3S_CLUSTER_REPLACE),'-replace=module.node["$(K3S_CLUSTER_REPLACE)"].proxmox_virtual_environment_vm.this'))
	$(call NETBOX_ALLOCATION,k3s,$(K3S_CLUSTER_PLAN))
	@shasum -a 256 "$(K3S_CLUSTER_DIR)/$(K3S_CLUSTER_PLAN)"

# Mutates the doku-lab cluster (k3s VMs): only with explicit approval of the exact saved plan.
k3s-cluster-apply:
	@test "$(K3S_CLUSTER_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: K3S_CLUSTER_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,K3S_CLUSTER_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,K3S_CLUSTER_PLAN_SHA256)' '$(K3S_CLUSTER_DIR)/$(K3S_CLUSTER_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(K3S_CLUSTER_DIR) apply -input=false $(K3S_CLUSTER_PLAN))
	@mv -f "$(K3S_CLUSTER_DIR)/$(K3S_CLUSTER_PLAN)" "$(K3S_CLUSTER_DIR)/k3s.applied.tfplan"
	@chmod 0600 "$(K3S_CLUSTER_DIR)/terraform.tfstate"
	@echo "State updated locally: $(K3S_CLUSTER_DIR)/terraform.tfstate (this workstation only, never in Git)"

# Pins each k3s VM's SSH host key once the network and the VM's own disk agree (new or rebuilt VMs).
k3s-cluster-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(K3S_CLUSTER_DIR),.all.children.k3s_cluster.hosts)

# Configures k3s. The token comes from the environment only, e.g.
#   scripts/secrets.py run /k3s -- make k3s-cluster-configure K3S_CLUSTER_CONFIGURE_APPROVED=yes
# K3S_CLUSTER_FILES_ONLY=yes writes the files without starting, restarting or waiting for k3s: for a change every
# server must take at the same moment (the pod network), on servers the operator stopped and then reboots.
# K3S_ETCD_S3_SWITCH_APPROVED=yes approves the run that switches the etcd snapshot copy to Garage on or off (k3s_etcd_s3,
# #723): that run restarts every server in turn, and the role refuses it without this approval.
k3s-cluster-configure:
	@test "$(K3S_CLUSTER_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the k3s nodes with K3S_CLUSTER_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${K3S_TOKEN:-}" || { echo "Set K3S_TOKEN in the environment (store path /k3s)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/k3s-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(K3S_CLUSTER_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-k3s.yml --diff $(if $(filter yes,$(K3S_CLUSTER_FILES_ONLY)),-e k3s_files_only=true) $(if $(filter yes,$(K3S_ETCD_S3_SWITCH_APPROVED)),-e k3s_etcd_s3_switch_approved=true)

# Non-disruptive check of the etcd snapshots' copy to Garage (#723): one on-demand snapshot from ONE server to the
# bucket k3s-etcd-snapshots, the S3 options on the command line only (no configuration change, no restart), then that
# server's listing of the bucket must show it. The key from the environment only:
#   scripts/secrets.py run /k3s -- make k3s-etcd-snapshot-s3-check K3S_ETCD_S3_CHECK_APPROVED=yes K3S_ETCD_S3_SERVER=k3s-server-01
.PHONY: k3s-etcd-snapshot-s3-check
k3s-etcd-snapshot-s3-check:
	@test "$(K3S_ETCD_S3_CHECK_APPROVED)" = yes || (echo "Approve one on-demand etcd snapshot to Garage with K3S_ETCD_S3_CHECK_APPROVED=yes" >&2; exit 1)
	@[[ "$(K3S_ETCD_S3_SERVER)" =~ ^k3s-server-[0-9]{2}$$ ]] || { echo "Set K3S_ETCD_S3_SERVER to one k3s server, e.g. k3s-server-01" >&2; exit 1; }
	@test -n "$${K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID:-}" && test -n "$${K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY:-}" || { echo "Set K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID and K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY in the environment (store path /k3s, written by make garage-buckets-apply once the bucket and key are declared at the rollout)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/k3s-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(K3S_CLUSTER_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" --limit "$(K3S_ETCD_S3_SERVER)" ansible/playbooks/k3s-etcd-snapshot-s3-check.yml

# ─────────────────────────────────────────────
# Headlamp, the Kubernetes UI (M005, ADR-011). Official chart, pinned; deployed from the workstation with
# the doku-lab kubeconfig until Argo CD takes over (M009). The admin login token goes to the secret store.
# ─────────────────────────────────────────────

# renovate: datasource=helm depName=headlamp registryUrl=https://kubernetes-sigs.github.io/headlamp/
HEADLAMP_CHART_VERSION := 0.46.0
HEADLAMP_REPO := https://kubernetes-sigs.github.io/headlamp/
# The same issuer and client the API servers accept (ansible/roles/k3s/defaults/main.yml).
HEADLAMP_OIDC_ISSUER := https://auth.doku-lab.net/application/o/headlamp/
HEADLAMP_OIDC_SCOPES := openid,profile,email,offline_access

.PHONY: headlamp-check headlamp-deploy headlamp-token

# Offline: renders the pinned chart with our values and checks the access rules (needs the chart download).
headlamp-check:
	$(VENV)/bin/python tests/headlamp.py

# Writes the Secret Headlamp reads its Authentik client from (environment only, never printed), hands Headlamp
# to Argo CD and restarts it when the Secret changed.
#   scripts/secrets.py run /authentik -- make headlamp-deploy HEADLAMP_DEPLOY_APPROVED=yes
headlamp-deploy:
	@test "$(HEADLAMP_DEPLOY_APPROVED)" = yes || (echo "Approve the Headlamp deployment with HEADLAMP_DEPLOY_APPROVED=yes" >&2; exit 1)
	@test -n "$${SSO_HEADLAMP_CLIENT_SECRET:-}" || { echo "Set SSO_HEADLAMP_CLIENT_SECRET in the environment (store path /authentik; make authentik-secrets creates it)" >&2; exit 1; }
	@kubectl --context doku-lab create namespace headlamp --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; k="kubectl --context doku-lab -n headlamp"; \
	before="$$($$k get secret headlamp-oidc -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || true)"; \
	$$k create secret generic headlamp-oidc --dry-run=client -o yaml \
	  --from-env-file=<(printf 'OIDC_CLIENT_ID=headlamp\nOIDC_ISSUER_URL=%s\nOIDC_SCOPES=%s\nOIDC_CLIENT_SECRET=%s\n' "$(HEADLAMP_OIDC_ISSUER)" "$(HEADLAMP_OIDC_SCOPES)" "$$SSO_HEADLAMP_CLIENT_SECRET") \
	  | $$k apply -f - >/dev/null; echo "secret/headlamp-oidc applied"; \
	after="$$($$k get secret headlamp-oidc -o jsonpath='{.metadata.resourceVersion}')"; \
	if [ -n "$$before" ] && [ "$$before" != "$$after" ]; then $$k rollout restart deployment/headlamp; fi
	kubectl --context doku-lab apply -f services/argocd/apps/headlamp.yaml
	$(call ARGOCD_WAIT,headlamp)

# Copies the admin login token into the active secret store, path /headlamp (HEADLAMP_ADMIN_TOKEN), without
# printing it; scripts/secrets.py reads it back and compares.
headlamp-token:
	@set -euo pipefail; printf 'HEADLAMP_ADMIN_TOKEN=%s\n' "$$(kubectl --context doku-lab -n headlamp get secret headlamp-admin-token -o jsonpath='{.data.token}' | base64 -d)" \
	  | $(VENV)/bin/python scripts/secrets.py set /headlamp

# ─────────────────────────────────────────────
# Phase Console, the secret store (M008, ADR-004), on its own VM (ADR-020, TASK-043): mgmt-secrets-01, Docker
# Compose, database "phase" on the shared PostgreSQL (ADR-015), so that the store is up while the k3s cluster is
# repaired. It replaced the chart in k3s on 2026-12-02 with the same release, keys and database. The edge proxy
# pair serves https://phase.doku-lab.net (ansible/vars/edge.yml). Order of a first deployment:
#   make phase-plan PHASE_ALLOCATION_REVIEWED=yes PHASE_NEW_STATE=yes
#   make phase-apply PHASE_APPLY_APPROVED=yes PHASE_PLAN_SHA256=<printed by the plan>
#   make phase-hostkeys
#   scripts/secrets.py run /phase /postgresql -- make phase-configure PHASE_CONFIGURE_APPROVED=yes
# With the store down, the same four values come from the recovery bundle (scripts/secrets.py, ADR-004).
# ─────────────────────────────────────────────

PHASE_DIR := terraform/stacks/phase
PHASE_PLAN := phase.tfplan
PHASE_SECRET_INPUTS := PHASE_SECRET_KEY PHASE_SERVER_SECRET PHASE_REDIS_PASSWORD PG_APP_PHASE_PASSWORD

.PHONY: phase-check phase-vm-check phase-plan phase-apply phase-hostkeys phase-configure

# Offline: the VM's root, playbook and role, and scripts/secrets.py with fake stores and a throw-away age key.
phase-check: phase-vm-check
	$(VENV)/bin/python tests/secrets.py

# Offline, and what the validation workflow runs: the VM's root (mocked provider), its playbook and its role.
phase-vm-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/phase"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(PHASE_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(PHASE_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(PHASE_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(PHASE_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-phase.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/phase-vm.py

phase-plan:
	@test "$(PHASE_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(PHASE_DIR)/terraform.tfvars, then set PHASE_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(PHASE_DIR)/terraform.tfvars" || (echo "Create the private $(PHASE_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(PHASE_DIR)/terraform.tfstate" || test "$(PHASE_NEW_STATE)" = yes || (echo "No $(PHASE_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (PHASE_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(PHASE_DIR)/$(PHASE_PLAN)" || mv -f "$(PHASE_DIR)/$(PHASE_PLAN)" "$(PHASE_DIR)/phase.previous.tfplan"
	$(TOFU) -chdir=$(PHASE_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(PHASE_DIR) plan -input=false -out=$(PHASE_PLAN))
	$(call NETBOX_ALLOCATION,phase,$(PHASE_PLAN))
	@shasum -a 256 "$(PHASE_DIR)/$(PHASE_PLAN)"

# Mutates the doku-lab cluster (mgmt-secrets-01): only with explicit approval of the exact saved plan.
phase-apply:
	@test "$(PHASE_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: PHASE_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,PHASE_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,PHASE_PLAN_SHA256)' '$(PHASE_DIR)/$(PHASE_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(PHASE_DIR) apply -input=false $(PHASE_PLAN))
	@mv -f "$(PHASE_DIR)/$(PHASE_PLAN)" "$(PHASE_DIR)/phase.applied.tfplan"
	@chmod 0600 "$(PHASE_DIR)/terraform.tfstate"
	@echo "State updated locally: $(PHASE_DIR)/terraform.tfstate (this workstation only, never in Git)"

phase-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(PHASE_DIR),.all.children.phase.hosts)

# Installs Docker and the Compose project of Phase Console on the VM, with its firewall. The four bootstrap
# secrets come from the environment only (never printed, written root-only on the VM):
#   scripts/secrets.py run /phase /postgresql -- make phase-configure PHASE_CONFIGURE_APPROVED=yes
# PHASE_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check.
phase-configure:
	@test "$(PHASE_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the secret store's VM with PHASE_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in $(PHASE_SECRET_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /phase and /postgresql, or the recovery bundle)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/phase-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(PHASE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-phase.yml --diff $(PHASE_ANSIBLE_ARGS)

# ─────────────────────────────────────────────
# Ingress certificate: Traefik's default certificate for *.192.168.0.40.sslip.io (services/ingress).
# Certificate and key come from the environment only (store path /ingress), e.g.
#   scripts/secrets.py run /ingress -- make ingress-tls-deploy INGRESS_TLS_DEPLOY_APPROVED=yes
# The deployed certificate must be the one in keys/k3s-ingress.crt, which the workstation trusts.
# ─────────────────────────────────────────────

# renovate: datasource=helm depName=cert-manager registryUrl=https://charts.jetstack.io
INGRESS_CERT_MANAGER_CHART := v1.21.3
INGRESS_CERT_MANAGER_REPO := https://charts.jetstack.io

.PHONY: ingress-check ingress-certs-deploy ingress-tls-deploy

# Offline: renders the pinned cert-manager chart and checks issuer, certificate and store (needs the chart download).
ingress-check:
	$(VENV)/bin/python tests/ingress.py

# Writes the Cloudflare token, then hands cert-manager, the Let's Encrypt issuer (Cloudflare DNS-01), the
# *.doku-lab.net wildcard and Traefik's certificate store to Argo CD (services/argocd/apps/ingress.yaml).
#   scripts/secrets.py run /ingress -- make ingress-certs-deploy INGRESS_CERTS_DEPLOY_APPROVED=yes
ingress-certs-deploy:
	@test "$(INGRESS_CERTS_DEPLOY_APPROVED)" = yes || (echo "Approve cert-manager and the certificate issuer with INGRESS_CERTS_DEPLOY_APPROVED=yes" >&2; exit 1)
	@test -n "$${CLOUDFLARE_API_TOKEN:-}" || { echo "Set CLOUDFLARE_API_TOKEN in the environment (store path /ingress)" >&2; exit 1; }
	@kubectl --context doku-lab create namespace cert-manager --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; kubectl --context doku-lab -n cert-manager create secret generic cloudflare-api-token --dry-run=client -o yaml \
	  --from-env-file=<(printf 'api-token=%s\n' "$$CLOUDFLARE_API_TOKEN") | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/cloudflare-api-token applied"
	kubectl --context doku-lab apply -f services/argocd/apps/ingress.yaml
	$(call ARGOCD_WAIT,ingress)
	kubectl --context doku-lab -n kube-system wait certificate/doku-lab-wildcard --for=condition=Ready --timeout=600s

ingress-tls-deploy:
	@test "$(INGRESS_TLS_DEPLOY_APPROVED)" = yes || (echo "Approve the ingress certificate deployment with INGRESS_TLS_DEPLOY_APPROVED=yes" >&2; exit 1)
	@for v in INGRESS_TLS_CERT_B64 INGRESS_TLS_KEY_B64; do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /ingress)" >&2; exit 1; }; done
	@set -euo pipefail; diff -q <(printf '%s' "$$INGRESS_TLS_CERT_B64" | base64 -d | openssl x509 -outform der | sha256sum) <(openssl x509 -in keys/k3s-ingress.crt -outform der | sha256sum) >/dev/null \
	  || { echo "The certificate in the store is not keys/k3s-ingress.crt" >&2; exit 1; }
	@set -euo pipefail; kubectl --context doku-lab -n kube-system create secret tls ingress-default-tls --dry-run=client -o yaml \
	  --cert=<(printf '%s' "$$INGRESS_TLS_CERT_B64" | base64 -d) --key=<(printf '%s' "$$INGRESS_TLS_KEY_B64" | base64 -d) \
	  | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/ingress-default-tls applied"

# ─────────────────────────────────────────────
# Shared storage for k3s user data (M006, ADR-012): storage-01 on pve-core (NFS) + NFS CSI driver.
# Same gates as the other workstation roots. The VM holds data: prevent_destroy, no replace target.
# ─────────────────────────────────────────────

STORAGE_DIR := terraform/stacks/storage
STORAGE_PLAN := storage.tfplan
# renovate: datasource=helm depName=csi-driver-nfs registryUrl=https://raw.githubusercontent.com/kubernetes-csi/csi-driver-nfs/master/charts
STORAGE_CSI_CHART_VERSION := 4.13.6
STORAGE_CSI_REPO := https://raw.githubusercontent.com/kubernetes-csi/csi-driver-nfs/master/charts

.PHONY: storage-check storage-plan storage-apply storage-hostkeys storage-configure storage-csi-deploy

# Offline only: no credentials, no backend, mocked provider.
storage-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/storage"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(STORAGE_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(STORAGE_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(STORAGE_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(STORAGE_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-storage.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/storage.py

storage-plan:
	@test "$(STORAGE_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(STORAGE_DIR)/terraform.tfvars, then set STORAGE_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(STORAGE_DIR)/terraform.tfvars" || (echo "Create the private $(STORAGE_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(STORAGE_DIR)/terraform.tfstate" || test "$(STORAGE_NEW_STATE)" = yes || (echo "No $(STORAGE_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (STORAGE_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(STORAGE_DIR)/$(STORAGE_PLAN)" || mv -f "$(STORAGE_DIR)/$(STORAGE_PLAN)" "$(STORAGE_DIR)/storage.previous.tfplan"
	$(TOFU) -chdir=$(STORAGE_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(STORAGE_DIR) plan -input=false -out=$(STORAGE_PLAN))
	$(call NETBOX_ALLOCATION,storage,$(STORAGE_PLAN))
	@shasum -a 256 "$(STORAGE_DIR)/$(STORAGE_PLAN)"

# Mutates the doku-lab cluster (storage-01): only with explicit approval of the exact saved plan.
storage-apply:
	@test "$(STORAGE_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: STORAGE_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,STORAGE_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,STORAGE_PLAN_SHA256)' '$(STORAGE_DIR)/$(STORAGE_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(STORAGE_DIR) apply -input=false $(STORAGE_PLAN))
	@mv -f "$(STORAGE_DIR)/$(STORAGE_PLAN)" "$(STORAGE_DIR)/storage.applied.tfplan"
	@chmod 0600 "$(STORAGE_DIR)/terraform.tfstate"
	@echo "State updated locally: $(STORAGE_DIR)/terraform.tfstate (this workstation only, never in Git)"

storage-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(STORAGE_DIR),.all.children.storage.hosts)

storage-configure:
	@test "$(STORAGE_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of storage-01 with STORAGE_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/storage-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(STORAGE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-storage.yml --diff

# NFS CSI driver and the nvme-shared StorageClass, installed and kept in sync by Argo CD
# (services/argocd/apps/storage.yaml).
storage-csi-deploy:
	@test "$(STORAGE_CSI_DEPLOY_APPROVED)" = yes || (echo "Approve the CSI deployment with STORAGE_CSI_DEPLOY_APPROVED=yes" >&2; exit 1)
	kubectl --context doku-lab apply -f services/argocd/apps/storage.yaml
	$(call ARGOCD_WAIT,storage)

# The cluster's priority classes (TASK-115), installed and kept in sync by Argo CD (services/argocd/apps/scheduling.yaml).
# Before any application that names them: docs/guides/k3s-memory-and-eviction.md "Deployment checklist".
.PHONY: scheduling-deploy
scheduling-deploy:
	@test "$(SCHEDULING_DEPLOY_APPROVED)" = yes || (echo "Approve the priority classes with SCHEDULING_DEPLOY_APPROVED=yes" >&2; exit 1)
	kubectl --context doku-lab apply -f services/argocd/apps/scheduling.yaml
	$(call ARGOCD_WAIT,scheduling)

# ─────────────────────────────────────────────
# Shared PostgreSQL platform (M007, ADR-015): pg-01..03, one per Proxmox host, outside k3s. PostgreSQL 18
# under Patroni with etcd and a virtual IP (192.168.0.60). Same gates as the other workstation roots.
# The VMs hold data: prevent_destroy, no replace target.
# ─────────────────────────────────────────────

POSTGRESQL_DIR := terraform/stacks/postgresql
POSTGRESQL_PLAN := postgresql.tfplan

.PHONY: postgresql-check postgresql-plan postgresql-apply postgresql-hostkeys postgresql-configure postgresql-upgrade postgresql-status

# Offline only: no credentials, no backend, mocked provider.
postgresql-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/postgresql"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(POSTGRESQL_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(POSTGRESQL_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(POSTGRESQL_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(POSTGRESQL_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-postgresql.yml --syntax-check -i ansible/inventories/homelab.yml
	$(ANSIBLE) ansible/playbooks/upgrade-postgresql.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/postgresql.py

postgresql-plan:
	@test "$(POSTGRESQL_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(POSTGRESQL_DIR)/terraform.tfvars, then set POSTGRESQL_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(POSTGRESQL_DIR)/terraform.tfvars" || (echo "Create the private $(POSTGRESQL_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(POSTGRESQL_DIR)/terraform.tfstate" || test "$(POSTGRESQL_NEW_STATE)" = yes || (echo "No $(POSTGRESQL_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (POSTGRESQL_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(POSTGRESQL_DIR)/$(POSTGRESQL_PLAN)" || mv -f "$(POSTGRESQL_DIR)/$(POSTGRESQL_PLAN)" "$(POSTGRESQL_DIR)/postgresql.previous.tfplan"
	$(TOFU) -chdir=$(POSTGRESQL_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(POSTGRESQL_DIR) plan -input=false -out=$(POSTGRESQL_PLAN))
	$(call NETBOX_ALLOCATION,postgresql,$(POSTGRESQL_PLAN))
	@shasum -a 256 "$(POSTGRESQL_DIR)/$(POSTGRESQL_PLAN)"

# Mutates the doku-lab cluster (pg-01..03): only with explicit approval of the exact saved plan.
postgresql-apply:
	@test "$(POSTGRESQL_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: POSTGRESQL_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,POSTGRESQL_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,POSTGRESQL_PLAN_SHA256)' '$(POSTGRESQL_DIR)/$(POSTGRESQL_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(POSTGRESQL_DIR) apply -input=false $(POSTGRESQL_PLAN))
	@mv -f "$(POSTGRESQL_DIR)/$(POSTGRESQL_PLAN)" "$(POSTGRESQL_DIR)/postgresql.applied.tfplan"
	@chmod 0600 "$(POSTGRESQL_DIR)/terraform.tfstate"
	@echo "State updated locally: $(POSTGRESQL_DIR)/terraform.tfstate (this workstation only, never in Git)"

postgresql-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(POSTGRESQL_DIR),.all.children.postgresql.hosts)

# Configures etcd, Patroni, the virtual IP and the application databases. Credentials come from the
# environment only, e.g.
#   scripts/secrets.py run /postgresql -- make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes
# POSTGRESQL_CONFIGURE_ARGS passes extra arguments to ansible-playbook (the way back of an upgrade uses --limit).
postgresql-configure:
	@test "$(POSTGRESQL_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the PostgreSQL members with POSTGRESQL_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${PG_SUPERUSER_PASSWORD:-}" || { echo "Set PG_SUPERUSER_PASSWORD and the other PG_* credentials in the environment (secret store path /postgresql)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/postgresql-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(POSTGRESQL_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-postgresql.yml --diff $(POSTGRESQL_CONFIGURE_ARGS)

# Moves the cluster to the major version of the role (patroni_postgresql_version) from the one it runs,
# POSTGRESQL_UPGRADE_FROM. The applications have no database for some minutes. A full dump is taken first and
# copied to POSTGRESQL_BACKUP_DIR; the old data directories stay on the members (the way back, see the guide).
#   scripts/secrets.py run /postgresql -- make postgresql-upgrade POSTGRESQL_UPGRADE_FROM=17 POSTGRESQL_UPGRADE_APPROVED=yes
POSTGRESQL_UPGRADE_FROM ?=
POSTGRESQL_BACKUP_DIR ?= .local/postgresql-backups
postgresql-upgrade:
	@test "$(POSTGRESQL_UPGRADE_APPROVED)" = yes || (echo "A major upgrade stops the database of every application for some minutes: approve with POSTGRESQL_UPGRADE_APPROVED=yes" >&2; exit 1)
	@case "$(POSTGRESQL_UPGRADE_FROM)" in ''|*[!0-9]*) echo "Give the major version the cluster runs now: POSTGRESQL_UPGRADE_FROM=17" >&2; exit 1;; esac
	@test -n "$${PG_SUPERUSER_PASSWORD:-}" || { echo "Set PG_SUPERUSER_PASSWORD and the other PG_* credentials in the environment (secret store path /postgresql)" >&2; exit 1; }
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/postgresql-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory" "$(CURDIR)/$(POSTGRESQL_BACKUP_DIR)"; \
	$(TOFU) -chdir=$(POSTGRESQL_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/upgrade-postgresql.yml \
	  -e postgresql_upgrade_from=$(POSTGRESQL_UPGRADE_FROM) -e postgresql_upgrade_backup_dir="$(CURDIR)/$(POSTGRESQL_BACKUP_DIR)" $(POSTGRESQL_UPGRADE_ARGS)

# PostgreSQL native backups (TASK-070, docs/guides/postgresql-backups.md): pgBackRest on pg-01..03 into the Garage
# bucket doku-pg-backup, encrypted on the members. Every target that reaches the members uses the access of
# postgresql-configure (the OpenTofu inventory, SSH as the members' administrator, sudo): no root SSH, no new client.
.PHONY: postgresql-backup-check postgresql-backup-syntax-check postgresql-backup-secrets postgresql-backup-configure postgresql-restart-pending postgresql-backup-now postgresql-backup-expire postgresql-backup-size postgresql-backup-info postgresql-restore-drill
POSTGRESQL_BACKUP_SECRETS := DOKU_PG_BACKUP_ACCESS_KEY_ID DOKU_PG_BACKUP_SECRET_ACCESS_KEY PG_BACKUP_CIPHER_PASS
POSTGRESQL_DRILL_SECRETS := DOKU_PG_BACKUP_READ_ACCESS_KEY_ID DOKU_PG_BACKUP_READ_SECRET_ACCESS_KEY PG_BACKUP_CIPHER_PASS
# `scripts/secrets.py run /postgresql` exports the whole path (superuser and replication passwords, the write key): the
# drill's Ansible keeps only its three names, the shell's own variables and ANSIBLE_*; every other one is unset in the
# recipe's shell before ansible-playbook starts (no value ever appears on a command line).
POSTGRESQL_DRILL_KEEP_ENV := PATH HOME USER LOGNAME SHELL LANG LC_ALL LC_CTYPE TERM TMPDIR SSH_AUTH_SOCK
POSTGRESQL_DRILL_ENV_FILTER = keep=" $(POSTGRESQL_DRILL_KEEP_ENV) $(POSTGRESQL_DRILL_SECRETS) "; \
	for v in $$(compgen -e); do case "$$keep" in *" $$v "*) continue;; esac; case "$$v" in ANSIBLE_*) continue;; esac; \
	unset "$$v" 2>/dev/null || true; done
POSTGRESQL_INVENTORY = set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/postgresql-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(POSTGRESQL_DIR) output -json ansible_inventory > "$$inventory"

# Offline only: the role's templates and script, the alerts, the drill's guards, the playbooks' syntax. The
# validation runs the syntax checks and each part of the test (POSTGRESQL_BACKUP_PART) as steps of their own (TASK-112).
postgresql-backup-check: postgresql-backup-syntax-check
	$(VENV)/bin/python tests/postgresql-backup.py

postgresql-backup-syntax-check:
	$(ANSIBLE) ansible/playbooks/configure-postgresql-backup.yml --syntax-check -i ansible/inventories/homelab.yml
	$(ANSIBLE) ansible/playbooks/restart-postgresql-pending.yml --syntax-check -i ansible/inventories/homelab.yml
	$(ANSIBLE) ansible/playbooks/restore-drill-postgresql.yml --syntax-check -i ansible/inventories/homelab.yml
	$(ANSIBLE) ansible/playbooks/postgresql-backup-members.yml --syntax-check -i ansible/inventories/homelab.yml

# The repository's encryption passphrase, made once (never replaced, never printed): store path /postgresql, a
# bootstrap path of the recovery bundle. Export the bundle again afterwards (the guide's key custody).
postgresql-backup-secrets:
	@test "$(POSTGRESQL_BACKUP_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing backup passphrase with POSTGRESQL_BACKUP_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_BACKUP_CIPHER_PASS

# Installs and configures pgBackRest on the members, creates the stanza, schedules the backups while
# postgresql_wal_archive is "pgbackrest" (ansible/vars/postgresql-backup.yml). Restarts nothing.
#   scripts/secrets.py run /postgresql -- make postgresql-backup-configure POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes
# POSTGRESQL_BACKUP_CONFIGURE_ARGS=--check first (the commands that write to Garage are skipped in check mode).
postgresql-backup-configure:
	@test "$(POSTGRESQL_BACKUP_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of pgBackRest on the PostgreSQL members with POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in $(POSTGRESQL_BACKUP_SECRETS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /postgresql: make garage-buckets-apply writes the key, make postgresql-backup-secrets the passphrase)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@$(POSTGRESQL_INVENTORY); \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-postgresql-backup.yml --diff $(POSTGRESQL_BACKUP_CONFIGURE_ARGS)

# Restarts the members whose PostgreSQL waits for a restart (archive_mode after postgresql_wal_archive changed):
# standbys one at a time, then a controlled switchover to a restarted standby (applications connected to the primary
# lose their connections once). POSTGRESQL_PRIMARY_IN_PLACE=yes restarts the primary in place instead: the lesser
# path, a longer interruption. The operator's approval of the restart itself, not only of the backups.
postgresql-restart-pending:
	@test "$(POSTGRESQL_RESTART_APPROVED)" = yes || (echo "Restarting PostgreSQL interrupts every application: approve with POSTGRESQL_RESTART_APPROVED=yes" >&2; exit 1)
	@$(POSTGRESQL_INVENTORY); \
	POSTGRESQL_RESTART_APPROVED=yes POSTGRESQL_PRIMARY_IN_PLACE="$(POSTGRESQL_PRIMARY_IN_PLACE)" ANSIBLE_HOST_KEY_CHECKING=True \
	$(ANSIBLE) -i "$$inventory" ansible/playbooks/restart-postgresql-pending.yml

# The four targets below run ansible/playbooks/postgresql-backup-members.yml: a member that cannot be reached is passed
# over and named in one line at the end; they fail when no member answers or the work itself fails. The primary is
# the one the members that answer name alike (never the first in the inventory).
POSTGRESQL_BACKUP_MEMBERS = $(POSTGRESQL_INVENTORY); ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" \
	ansible/playbooks/postgresql-backup-members.yml

# One backup now (POSTGRESQL_BACKUP_TYPE=full|diff, default full), on the primary; waits for it (behind another run of
# the member up to LOCK_WAIT_SECONDS, 30 minutes) and always shows the unit's last lines.
POSTGRESQL_BACKUP_TYPE ?= full
postgresql-backup-now:
	@test "$(POSTGRESQL_BACKUP_NOW_APPROVED)" = yes || (echo "Approve a backup now (load on the primary, space in Garage) with POSTGRESQL_BACKUP_NOW_APPROVED=yes" >&2; exit 1)
	@case "$(POSTGRESQL_BACKUP_TYPE)" in full|diff) ;; *) echo "POSTGRESQL_BACKUP_TYPE is full or diff" >&2; exit 1;; esac
	@$(POSTGRESQL_BACKUP_MEMBERS) -e pg_action=now -e pg_backup_type=$(POSTGRESQL_BACKUP_TYPE)

# Read only, for the bucket's sizing (the guide's formula): on each member, the databases' total size in bytes, the
# WAL written since the statistics were reset, and the seconds since then.
# A full quota (docs/guides/postgresql-backups.md, "A full bucket"): raise the quota first; this deletes backups.
# POSTGRESQL_BACKUP_EXPIRE_KEEP full backups (1 or 2) stay, with their differentials and WAL; on the primary only.
POSTGRESQL_BACKUP_EXPIRE_KEEP ?=
postgresql-backup-expire:
	@test "$(POSTGRESQL_BACKUP_EXPIRE_APPROVED)" = yes || (echo "Expiring deletes backups from Garage; approve with POSTGRESQL_BACKUP_EXPIRE_APPROVED=yes" >&2; exit 1)
	@case "$(POSTGRESQL_BACKUP_EXPIRE_KEEP)" in 1|2) ;; *) echo "POSTGRESQL_BACKUP_EXPIRE_KEEP is 1 or 2 (full backups kept)" >&2; exit 1;; esac
	@$(POSTGRESQL_BACKUP_MEMBERS) -e pg_action=expire -e pg_expire_keep=$(POSTGRESQL_BACKUP_EXPIRE_KEEP)

postgresql-backup-size:
	@$(POSTGRESQL_BACKUP_MEMBERS) -e pg_action=size

# Read only: the repository as each member sees it (backups, WAL range, status).
postgresql-backup-info:
	@$(POSTGRESQL_BACKUP_MEMBERS) -e pg_action=info

# The restore drill into one disposable VM (make disposable-vm-up first; make disposable-vm-down after). Reads the
# newest backup and its marker on the primary, restores with the read-only key, checks, removes data and secrets.
#   scripts/secrets.py run /postgresql -- make postgresql-restore-drill POSTGRESQL_RESTORE_DRILL_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N
# POSTGRESQL_RESTORE_TARGET="2026-12-06 10:00:00+00" recovers to that time instead (point in time).
# POSTGRESQL_RESTORE_GARAGE=restored (make garage-restore-exercise, #720): the repository is the restored Garage on the
# VM and nothing else: no cluster inventory, no primary, the backup chosen from the restored repository.
# POSTGRESQL_RESTORE_DUMP_DATABASE and POSTGRESQL_RESTORE_DUMP_DEST (set by an application's restore exercise, e.g.
# penpot-restore-exercise): that database dumped from the restored copy to a .dump file under .local/.
POSTGRESQL_RESTORE_TARGET ?=
POSTGRESQL_RESTORE_DUMP_DATABASE ?=
POSTGRESQL_RESTORE_DUMP_DEST ?=
postgresql-restore-drill:
	@test "$(POSTGRESQL_RESTORE_DRILL_APPROVED)" = yes || (echo "Approve the restore drill into the disposable VM with POSTGRESQL_RESTORE_DRILL_APPROVED=yes" >&2; exit 1)
	@case "$(DISPOSABLE_NAME)" in lab-disp-0[1-4]) ;; *) echo "DISPOSABLE_NAME is the disposable VM to restore into: lab-disp-01..04 (make disposable-vm-up)" >&2; exit 1;; esac
	@case '$(POSTGRESQL_RESTORE_DUMP_DATABASE)$(POSTGRESQL_RESTORE_DUMP_DEST)' in *[!a-zA-Z0-9_./-]*) echo "POSTGRESQL_RESTORE_DUMP_DATABASE and _DEST: a database name and a path under .local/" >&2; exit 1;; esac
	@case '$(POSTGRESQL_RESTORE_TARGET)' in ''|[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]\ [0-9][0-9]:[0-9][0-9]:[0-9][0-9][+-][0-9][0-9]) ;; *) echo "POSTGRESQL_RESTORE_TARGET is empty or a time like 2026-12-06 10:00:00+00" >&2; exit 1;; esac
	@case '$(POSTGRESQL_RESTORE_GARAGE)' in ''|restored) ;; *) echo "POSTGRESQL_RESTORE_GARAGE is empty (the live Garage) or restored (make garage-restore-exercise's throwaway Garage on 127.0.0.1 of the VM)" >&2; exit 1;; esac
	@test -f ".local/disposable/$(DISPOSABLE_NAME)/inventory.json" || { echo "No .local/disposable/$(DISPOSABLE_NAME)/inventory.json: make disposable-vm-up first" >&2; exit 1; }
	@for v in $(POSTGRESQL_DRILL_SECRETS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /postgresql, or the recovery bundle for the key-recovery run)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(if $(filter restored,$(POSTGRESQL_RESTORE_GARAGE)),set -euo pipefail; umask 077; cluster=(),$(POSTGRESQL_INVENTORY); cluster=(-i "$$inventory")); \
	$(POSTGRESQL_DRILL_ENV_FILTER); \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) "$${cluster[@]}" -i ".local/disposable/$(DISPOSABLE_NAME)/inventory.json" \
	  ansible/playbooks/restore-drill-postgresql.yml -e '{"drill_target_time": "$(POSTGRESQL_RESTORE_TARGET)", "drill_dump_database": "$(POSTGRESQL_RESTORE_DUMP_DATABASE)", "drill_dump_dest": "$(POSTGRESQL_RESTORE_DUMP_DEST)"}' \
	  $(if $(filter restored,$(POSTGRESQL_RESTORE_GARAGE)),-e drill_repository=restored -e pgbackrest_s3_address=127.0.0.1 -e pgbackrest_s3_storage_host=http://127.0.0.1:3900)

# ─────────────────────────────────────────────
# Lean observability (TASK-020): Prometheus, Loki and Grafana on k3s, Alloy as the only collector (one in
# the cluster, one on every VM). Official charts, pinned; kept in sync by Argo CD.
# ─────────────────────────────────────────────

OBS_DIR := services/observability
# renovate: datasource=helm depName=kube-state-metrics registryUrl=https://prometheus-community.github.io/helm-charts
OBS_KSM_CHART := 9.1.1
# renovate: datasource=helm depName=alloy registryUrl=https://grafana.github.io/helm-charts
OBS_ALLOY_CHART := 1.16.0
OBS_PROMETHEUS_REPO := https://prometheus-community.github.io/helm-charts
OBS_GRAFANA_LABS_REPO := https://grafana.github.io/helm-charts
OBS_AGENT_ROOTS := k3s postgresql storage deploy-runner phase authentik observability

.PHONY: observability-check observability-vm-check observability-deploy observability-agents observability-agent-compute observability-hosts observability-plan observability-apply observability-hostkeys observability-configure

# Offline, and what the validation workflow runs: the VM's root (mocked provider) and its playbook.
observability-vm-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/observability"; mkdir -p "$$d"; \
	$(TOFU) -chdir=terraform/stacks/observability fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=terraform/stacks/observability init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=terraform/stacks/observability validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=terraform/stacks/observability test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-observability.yml --syntax-check -i ansible/inventories/homelab.yml

# Offline: the VM's root and role, the collectors' pinned charts with our values, the allow-lists of every
# collector against the dashboards and the alert rules (needs the chart downloads).
observability-check: observability-vm-check
	$(ANSIBLE) ansible/playbooks/configure-observability-agents.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/observability.py
	$(VENV)/bin/python tests/workstation-agent.py

# The cluster's collectors: writes the NAS's API key (environment only: store path /truenas), then hands the two
# charts, the Alloy configuration, the TrueNAS exporters and the Services that name the observability VM to Argo CD
# (services/argocd/apps/monitoring.yaml).
observability-deploy:
	@test "$(OBSERVABILITY_DEPLOY_APPROVED)" = yes || (echo "Approve the observability deployment with OBSERVABILITY_DEPLOY_APPROVED=yes" >&2; exit 1)
	@test -n "$${TRUENAS_API_KEY:-}" || { echo "Set TRUENAS_API_KEY in the environment (store path /truenas)" >&2; exit 1; }
	@kubectl --context doku-lab create namespace monitoring --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; k="kubectl --context doku-lab -n monitoring"; \
	$$k create secret generic truenas-api --dry-run=client -o yaml --from-file=api-key=<(printf '%s' "$$TRUENAS_API_KEY") | $$k apply -f - >/dev/null; \
	echo "secrets applied"
	kubectl --context doku-lab apply -f services/argocd/apps/monitoring.yaml
	$(call ARGOCD_WAIT,monitoring)

# infra-observability-01 (ADR-020, TASK-046): the VM of VictoriaMetrics, vmalert, Alertmanager, Loki and Grafana,
# outside k3s. Order of a first deployment:
#   make observability-plan OBSERVABILITY_ALLOCATION_REVIEWED=yes OBSERVABILITY_NEW_STATE=yes
#   make observability-apply OBSERVABILITY_APPLY_APPROVED=yes OBSERVABILITY_PLAN_SHA256=<printed by the plan>
#   make observability-hostkeys
#   scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
OBSERVABILITY_DIR := terraform/stacks/observability
OBSERVABILITY_PLAN := observability.tfplan
OBSERVABILITY_VM_SECRETS := GRAFANA_ADMIN_PASSWORD PG_APP_GRAFANA_PASSWORD SSO_GRAFANA_CLIENT_SECRET DISCORD_ALERT_WEBHOOK

observability-plan:
	@test "$(OBSERVABILITY_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(OBSERVABILITY_DIR)/terraform.tfvars, then set OBSERVABILITY_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(OBSERVABILITY_DIR)/terraform.tfvars" || (echo "Create the private $(OBSERVABILITY_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(OBSERVABILITY_DIR)/terraform.tfstate" || test "$(OBSERVABILITY_NEW_STATE)" = yes || (echo "No $(OBSERVABILITY_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (OBSERVABILITY_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(OBSERVABILITY_DIR)/$(OBSERVABILITY_PLAN)" || mv -f "$(OBSERVABILITY_DIR)/$(OBSERVABILITY_PLAN)" "$(OBSERVABILITY_DIR)/observability.previous.tfplan"
	$(TOFU) -chdir=$(OBSERVABILITY_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(OBSERVABILITY_DIR) plan -input=false -out=$(OBSERVABILITY_PLAN))
	$(call NETBOX_ALLOCATION,observability,$(OBSERVABILITY_PLAN))
	@shasum -a 256 "$(OBSERVABILITY_DIR)/$(OBSERVABILITY_PLAN)"

# Mutates the doku-lab cluster (infra-observability-01): only with explicit approval of the exact saved plan.
observability-apply:
	@test "$(OBSERVABILITY_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: OBSERVABILITY_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,OBSERVABILITY_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,OBSERVABILITY_PLAN_SHA256)' '$(OBSERVABILITY_DIR)/$(OBSERVABILITY_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(OBSERVABILITY_DIR) apply -input=false $(OBSERVABILITY_PLAN))
	@mv -f "$(OBSERVABILITY_DIR)/$(OBSERVABILITY_PLAN)" "$(OBSERVABILITY_DIR)/observability.applied.tfplan"
	@chmod 0600 "$(OBSERVABILITY_DIR)/terraform.tfstate"
	@echo "State updated locally: $(OBSERVABILITY_DIR)/terraform.tfstate (this workstation only, never in Git)"

observability-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(OBSERVABILITY_DIR),.all.children.observability.hosts)

# Installs Docker and the Compose project on the VM with the alert rules and the dashboards of this checkout
# (Grafana's passwords and the alerts' Discord webhook from the environment only, never printed, written
# root-only or for one service on the VM). Run again after a change of a rule, a dashboard or a setting.
#   scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
# It creates no identity: the rack display's service account and token are a separate step the operator approves
# (#467, docs/guides/rack-display.md); only then, with /kiosk among the store paths (the token is read from it and written
# to it when it has to be made):
#   scripts/secrets.py run / /monitoring /postgresql /authentik /kiosk -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes RACK_DISPLAY_IDENTITY_APPROVED=yes
# OBSERVABILITY_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check.
RACK_DISPLAY_IDENTITY_ARGS = $(if $(filter yes,$(RACK_DISPLAY_IDENTITY_APPROVED)),-e observability_rack_display_identity=true)
observability-configure:
	@test "$(OBSERVABILITY_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the observability VM with OBSERVABILITY_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in $(OBSERVABILITY_VM_SECRETS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /, /monitoring, /postgresql and /authentik)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/observability-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(OBSERVABILITY_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-observability.yml --diff $(RACK_DISPLAY_IDENTITY_ARGS) $(OBSERVABILITY_ANSIBLE_ARGS)

# Installs and configures Alloy on every VM of the listed roots (inventories from their OpenTofu outputs). On the
# observability VM it also runs services/observability/infrastructure.alloy, which asks the switch over SNMPv3 and
# the access point over SNMP v2c, so it runs with their sign-ins (and Garage's metrics token) in the environment:
#   scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes
# OBS_INVENTORY=netbox reads the same hosts from NetBox instead (ansible/inventories/netbox.yml, read-only
# token, no OpenTofu state needed): scripts/secrets.py run /netbox -- make observability-agents OBS_INVENTORY=netbox …
# OBS_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check.
# On the PostgreSQL members it also creates the read-only monitoring role, through the local socket.
observability-agents:
	@test "$(OBSERVABILITY_AGENTS_APPROVED)" = yes || (echo "Approve the agent configuration with OBSERVABILITY_AGENTS_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; mkdir -p "$(CURDIR)/.local"; args=(); \
	if [ "$(OBS_INVENTORY)" = netbox ]; then \
	  test -n "$${NETBOX_READ_TOKEN:-}" || { echo "Set NETBOX_READ_TOKEN in the environment (store path /netbox)" >&2; exit 1; }; \
	  export NETBOX_TOKEN="$$NETBOX_READ_TOKEN"; args=(-i ansible/inventories/netbox.yml); \
	else for root in $(OBS_AGENT_ROOTS); do inventory="$(CURDIR)/.local/$$root-inventory.json"; \
	  $(TOFU) -chdir=terraform/stacks/$$root output -json ansible_inventory > "$$inventory"; args+=(-i "$$inventory"); done; fi; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) "$${args[@]}" ansible/playbooks/configure-observability-agents.yml --diff $(OBS_ANSIBLE_ARGS)

# The same agent on agent-compute-01 (#595), with the workstation's filtering (alloy_agent_workstation) and the inventory
# of agent-compute-configure. The observability VM must admit its address first (docs/guides/agent-compute.md).
.PHONY: observability-agent-compute
observability-agent-compute:
	@test "$(OBSERVABILITY_AGENT_COMPUTE_APPROVED)" = yes || (echo "Approve the agent on agent-compute-01 with OBSERVABILITY_AGENT_COMPUTE_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/agent-compute-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(AGENT_COMPUTE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-observability-agents.yml --limit agent_compute --diff $(OBS_ANSIBLE_ARGS)

# The same agent on the four Proxmox hosts, with their hardware sensors (temperatures). Installs the pinned Alloy
# package and its configuration; restarts nothing else. OBS_HOSTS_LIMIT="pve-core" limits it to one host.
OBS_HOSTS_LIMIT ?= proxmox_hosts
observability-hosts:
	@test "$(OBSERVABILITY_HOSTS_APPROVED)" = yes || (echo "Approve the agent on the Proxmox hosts with OBSERVABILITY_HOSTS_APPROVED=yes" >&2; exit 1)
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i ansible/inventories/proxmox-hosts.yml ansible/playbooks/configure-observability-agents.yml --limit "$(OBS_HOSTS_LIMIT)" --diff $(OBS_ANSIBLE_ARGS)

# The internal DNS pair as the only resolvers (TASK-091, ADR-026) of the VMs whose root lists a public resolver beside
# it: one drop-in for the link's netplan-generated .network unit and `networkctl reload`, nothing else.
# Check mode first (RESOLVER_ANSIBLE_ARGS=--check), one guest first (RESOLVER_LIMIT=mgmt-secrets-01). Live
# checklist: docs/guides/name-resolution-on-guests.md.
RESOLVER_ROOTS := observability phase authentik
RESOLVER_LIMIT ?= all
RESOLVER_ANSIBLE_ARGS ?=
.PHONY: resolver-check resolver-configure
resolver-check:
	$(VENV)/bin/python tests/resolver.py

resolver-configure:
	@test "$(RESOLVER_CONFIGURE_APPROVED)" = yes || (echo "Approve the resolver routing with RESOLVER_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; mkdir -p "$(CURDIR)/.local"; args=(); \
	for root in $(RESOLVER_ROOTS); do inventory="$(CURDIR)/.local/$$root-inventory.json"; \
	  $(TOFU) -chdir=terraform/stacks/$$root output -json ansible_inventory > "$$inventory"; args+=(-i "$$inventory"); done; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) "$${args[@]}" ansible/playbooks/configure-resolver.yml --limit "$(RESOLVER_LIMIT)" --diff $(RESOLVER_ANSIBLE_ARGS)

# Read-only: members, roles, replication lag, and which member holds the virtual IP; a member that cannot be reached
# is named ("<member>: unreachable"); no member answering is said and fails.
postgresql-status:
	@set -euo pipefail; \
	$(TOFU) -chdir=$(POSTGRESQL_DIR) output -json ansible_inventory | \
	jq -r '.all.children.postgresql as $$g | $$g.hosts | to_entries[] | "\(.key) \(.value.ansible_user)@\(.value.ansible_host) \($$g.vars.patroni_virtual_ip)"' | \
	{ listed=no; while read -r name target vip; do \
	  if [ "$$listed" = no ] && ssh -n -o BatchMode=yes -o ConnectTimeout=5 "$$target" 'sudo -u postgres patronictl -c /etc/patroni/config.yml list' 2>/dev/null; then listed=yes; fi; \
	  ssh -n -o BatchMode=yes -o ConnectTimeout=5 "$$target" "ip -4 -o addr show | grep -q ' $$vip/' && echo 'virtual IP $$vip: $$name' || true" 2>/dev/null || echo "$$name: unreachable"; \
	done; [ "$$listed" = yes ] || { echo "no member answered patronictl list" >&2; exit 1; }; }

# ─────────────────────────────────────────────
# LAN DNS (TASK-022): dns-01 (pve-core) and its standby dns-02 (pve-lab) run AdGuard Home from the configuration in
# Git, outside k3s, and share the address 192.168.0.20 (keepalived).
# Same gates as the other workstation roots. The admin password hash comes from the store path /dns:
#   scripts/secrets.py run /dns -- make dns-configure DNS_CONFIGURE_APPROVED=yes
# DNS_SERVICE_ADDRESS=192.168.0.20 makes the VM answer on the LAN's DNS address as well (cutover: only
# after the old AdGuard container is stopped).
# ─────────────────────────────────────────────

DNS_DIR := terraform/stacks/dns
DNS_PLAN := dns.tfplan

.PHONY: dns-check dns-plan dns-apply dns-hostkeys dns-configure

# Offline only: no credentials, no backend, mocked provider.
dns-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/dns"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(DNS_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(DNS_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(DNS_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(DNS_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-dns.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/dns.py

dns-plan:
	@test "$(DNS_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(DNS_DIR)/terraform.tfvars, then set DNS_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(DNS_DIR)/terraform.tfvars" || (echo "Create the private $(DNS_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(DNS_DIR)/terraform.tfstate" || test "$(DNS_NEW_STATE)" = yes || (echo "No $(DNS_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (DNS_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(DNS_DIR)/$(DNS_PLAN)" || mv -f "$(DNS_DIR)/$(DNS_PLAN)" "$(DNS_DIR)/dns.previous.tfplan"
	$(TOFU) -chdir=$(DNS_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(DNS_DIR) plan -input=false -out=$(DNS_PLAN))
	$(call NETBOX_ALLOCATION,dns,$(DNS_PLAN))
	@shasum -a 256 "$(DNS_DIR)/$(DNS_PLAN)"

# Mutates the doku-lab cluster (dns-01, dns-02): only with explicit approval of the exact saved plan.
dns-apply:
	@test "$(DNS_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: DNS_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,DNS_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,DNS_PLAN_SHA256)' '$(DNS_DIR)/$(DNS_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(DNS_DIR) apply -input=false $(DNS_PLAN))
	@mv -f "$(DNS_DIR)/$(DNS_PLAN)" "$(DNS_DIR)/dns.applied.tfplan"
	@chmod 0600 "$(DNS_DIR)/terraform.tfstate"
	@echo "State updated locally: $(DNS_DIR)/terraform.tfstate (this workstation only, never in Git)"

dns-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(DNS_DIR),.all.children.dns.hosts)

dns-configure:
	@test "$(DNS_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the DNS VMs with DNS_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${ADGUARD_ADMIN_HASH:-}" || { echo "Set ADGUARD_ADMIN_HASH in the environment (store path /dns)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/dns-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(DNS_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-dns.yml --diff $(if $(DNS_SERVICE_ADDRESS),-e adguard_service_address=$(DNS_SERVICE_ADDRESS)) $(DNS_ANSIBLE_ARGS)

# Read-only: what dns-configure would change, in Ansible's check mode with diffs. Nothing is written and AdGuard
# Home is not restarted. Read it before every dns-configure. DNS_PLAN_ARGS adds arguments, e.g. --limit dns-02.
dns-configure-plan:
	@$(MAKE) --no-print-directory dns-configure DNS_CONFIGURE_APPROVED=yes DNS_ANSIBLE_ARGS="--check $(DNS_PLAN_ARGS)"

# ─────────────────────────────────────────────
# Container roots with containers moved by hand (edge, media; #1101). The provider looks for a container on the node
# its state names: after `pct migrate` it finds none and plans a create, a second container with the same VMID and
# address. Their plans therefore refuse a create of a container as they refuse a delete, unless the root starts from an
# empty state (<ROOT>_NEW_STATE=yes and no state file) or the container is named on purpose (<ROOT>_CREATE="<name> ...").
# Adopting a moved container (guides/proxmox-hosts.md, "A container moved by hand"): once its old node has left the
# cluster, the provider cannot refresh the entry that names it (HTTP 595, no route to host, #1101) and no plan runs.
# `make <root>-state-drop <ROOT>_DROP_NODE=<node>` lists every state entry that names that node (a dry run); with
# <ROOT>_STATE_DROP_APPROVED=yes and <ROOT>_STATE_DROP_COUNT=<the number listed> it keeps a copy of the state under
# .local/state-backups/ and drops exactly those entries, refused for a node still in PVE_NODE_ADDRESSES. Then one
# reviewed plan with <ROOT>_ADOPT="<name> ..." imports the running containers at the node and VMID their root declares,
# applied by its SHA256. The drop is a state operation: only on the operator's decision for it.
# ─────────────────────────────────────────────
comma := ,
empty :=
space := $(empty) $(empty)
CONTAINER_POLICY = --forbid-delete proxmox_virtual_environment_container$(if $(and $(filter yes,$($(1)_NEW_STATE)),$(if $(wildcard $($(1)_DIR)/terraform.tfstate),,first)),, --forbid-create proxmox_virtual_environment_container$(foreach n,$($(1)_CREATE), --allow-create '$(n)'))
CONTAINER_PLAN_OPTIONS = $(if $(strip $($(1)_ADOPT)), -var='adopt=[$(subst $(space),$(comma),$(foreach n,$(strip $($(1)_ADOPT)),"$(n)"))]')
# $(call CONTAINER_STATE_DROP,ROOT): the dry run, or with the approval and the count the drop (see above).
define CONTAINER_STATE_DROP
	@test -f "$($(1)_DIR)/terraform.tfstate" || (echo "No $($(1)_DIR)/terraform.tfstate here: nothing to drop" >&2; exit 1)
	@node='$($(1)_DROP_NODE)'; case "$$node" in pve-*) ;; *) echo "Name the node that left the cluster: $(1)_DROP_NODE=<node>" >&2; exit 1;; esac; \
	case '$(PVE_NODE_ADDRESSES)' in *"\"$$node\":"*) echo "$$node is a node of the cluster (PVE_NODE_ADDRESSES): its entries refresh, nothing to drop" >&2; exit 1;; esac
	$(TOFU) -chdir=$($(1)_DIR) init -input=false -lockfile=readonly
	@set -euo pipefail; umask 077; \
	found="$$($(TOFU) -chdir=$($(1)_DIR) show -json | $(VENV)/bin/python scripts/tofu-state-node.py - --node '$($(1)_DROP_NODE)')"; \
	count="$$(printf '%s' "$$found" | grep -c . || true)"; \
	test "$$count" -gt 0 || { echo "Nothing in $($(1)_DIR)/terraform.tfstate names $($(1)_DROP_NODE)" >&2; exit 1; }; \
	if [ "$($(1)_STATE_DROP_APPROVED)" != yes ]; then \
		echo "Dry run, nothing changed: $$count entries name $($(1)_DROP_NODE) (above). With the operator's decision: $(1)_STATE_DROP_APPROVED=yes $(1)_STATE_DROP_COUNT=$$count"; exit 0; fi; \
	test "$$count" = '$($(1)_STATE_DROP_COUNT)' || { echo "$$count entries name $($(1)_DROP_NODE), $(1)_STATE_DROP_COUNT says '$($(1)_STATE_DROP_COUNT)': run the dry run again and read it" >&2; exit 1; }; \
	backup="$(CURDIR)/.local/state-backups/$(notdir $($(1)_DIR))-$$(date -u +%Y%m%dT%H%M%SZ).tfstate"; \
	mkdir -p "$${backup%/*}"; cp -p "$($(1)_DIR)/terraform.tfstate" "$$backup"; \
	printf '%s\n' "$$found" | xargs -d '\n' $(TOFU) -chdir=$($(1)_DIR) state rm; \
	chmod 0600 "$($(1)_DIR)/terraform.tfstate"; \
	echo "Dropped $$count entries; the state before is $$backup. Next: the adoption plan with $(1)_ADOPT=\"<name> ...\""
endef

# ─────────────────────────────────────────────
# Edge proxy pair (ADR-020, TASK-042): infra-edge-01 and infra-edge-02, two containers on two nodes with one
# shared address (192.168.0.21, keepalived). They serve every name whose backend is outside k3s
# (ansible/vars/edge.yml), so those names answer while the cluster is down. Same gates as the other
# workstation roots. Order of a first deployment:
#   make edge-plan EDGE_ALLOCATION_REVIEWED=yes EDGE_NEW_STATE=yes
#   make edge-apply EDGE_APPLY_APPROVED=yes EDGE_PLAN_SHA256=<printed by the plan>
#   make edge-hostkeys
#   scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes
#   make edge-status
# A name moves to the edge when its answer in ansible/vars/dns.yml becomes the shared address.
# ─────────────────────────────────────────────

EDGE_DIR := terraform/stacks/edge
EDGE_PLAN := edge.tfplan

.PHONY: edge-check edge-plan edge-apply edge-state-drop edge-hostkeys edge-configure edge-status

# Offline only: no credentials, no backend, mocked provider.
edge-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/edge"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(EDGE_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(EDGE_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(EDGE_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(EDGE_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-edge.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/edge.py

edge-plan:
	@test "$(EDGE_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(EDGE_DIR)/terraform.tfvars, then set EDGE_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(EDGE_DIR)/terraform.tfvars" || (echo "Create the private $(EDGE_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(EDGE_DIR)/terraform.tfstate" || test "$(EDGE_NEW_STATE)" = yes || (echo "No $(EDGE_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (EDGE_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(EDGE_DIR)/$(EDGE_PLAN)" || mv -f "$(EDGE_DIR)/$(EDGE_PLAN)" "$(EDGE_DIR)/edge.previous.tfplan"
	$(TOFU) -chdir=$(EDGE_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(EDGE_DIR) plan -input=false$(call CONTAINER_PLAN_OPTIONS,EDGE) -out=$(EDGE_PLAN))
	@$(TOFU) -chdir=$(EDGE_DIR) show -json $(EDGE_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - $(call CONTAINER_POLICY,EDGE) || { rm -f "$(EDGE_DIR)/$(EDGE_PLAN)"; exit 1; }
	$(call NETBOX_ALLOCATION,edge,$(EDGE_PLAN))
	@shasum -a 256 "$(EDGE_DIR)/$(EDGE_PLAN)"

# Mutates the doku-lab cluster (the two edge containers): only with explicit approval of the exact saved plan.
edge-apply:
	@test "$(EDGE_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: EDGE_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,EDGE_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,EDGE_PLAN_SHA256)' '$(EDGE_DIR)/$(EDGE_PLAN)' | shasum -a 256 -c
	@$(TOFU) -chdir=$(EDGE_DIR) show -json $(EDGE_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - $(call CONTAINER_POLICY,EDGE)
	$(call MGMT_RUN,$(TOFU) -chdir=$(EDGE_DIR) apply -input=false $(EDGE_PLAN))
	@mv -f "$(EDGE_DIR)/$(EDGE_PLAN)" "$(EDGE_DIR)/edge.applied.tfplan"
	@chmod 0600 "$(EDGE_DIR)/terraform.tfstate"
	@echo "State updated locally: $(EDGE_DIR)/terraform.tfstate (this workstation only, never in Git)"

# The state entries that name a node gone from the cluster (infra-edge-01 on pve-infra, #1115): a dry run, or with
# EDGE_STATE_DROP_APPROVED=yes and EDGE_STATE_DROP_COUNT the drop (the operator's decision, #1118). Touches no guest.
edge-state-drop:
	$(call CONTAINER_STATE_DROP,EDGE)

edge-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(EDGE_DIR),.all.children.edge.hosts)

# Installs the proxy, its routes (ansible/vars/edge.yml), the firewall, keepalived and the public tunnel's
# connector, one container at a time. The two Cloudflare tokens (certificate, tunnel) come from the environment:
#   scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes
# EDGE_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check or --limit infra-edge-02.
edge-configure:
	@test "$(EDGE_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the edge containers with EDGE_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in CLOUDFLARE_API_TOKEN CLOUDFLARE_TUNNEL_TOKEN; do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /ingress)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/edge-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(EDGE_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-edge.yml --diff $(EDGE_ANSIBLE_ARGS)

# Read-only: which container holds the shared address, the proxy's version and the certificate each one serves.
edge-status:
	@$(TOFU) -chdir=$(EDGE_DIR) output -json ansible_inventory | $(VENV)/bin/python scripts/edge-status.py

# ─────────────────────────────────────────────
# Home Assistant OS (TASK-040): home-assistant-01 on pve-core, the home automation hub. An appliance:
# no cloud-init, no SSH user, no Ansible. Order of a first deployment:
#   make home-assistant-image HOME_ASSISTANT_IMAGE_APPROVED=yes      the pinned image on the media storage, checksum verified
#   scripts/secrets.py run /pve-management -- make home-assistant-plan MGMT_INPUT_SOURCE=env HOME_ASSISTANT_ALLOCATION_REVIEWED=yes HOME_ASSISTANT_NEW_STATE=yes
#   scripts/secrets.py run /pve-management -- make home-assistant-apply MGMT_INPUT_SOURCE=env HOME_ASSISTANT_APPLY_APPROVED=yes HOME_ASSISTANT_PLAN_SHA256=...
#   make home-assistant-network HOME_ASSISTANT_NETWORK_APPROVED=yes  the fixed address, set inside the guest
#   make home-assistant-status                                       read-only
# Configuration from Git (services/home-assistant/packages: lighting looks and automations), deployed and reloaded:
#   scripts/secrets.py run /home-assistant -- make home-assistant-config HOME_ASSISTANT_CONFIG_APPROVED=yes
#   scripts/secrets.py run /home-assistant -- make home-assistant-config-status   read-only
# The image version is used once, at creation: afterwards Home Assistant updates itself, and a new HAOS_VERSION
# never touches the running VM.
# ─────────────────────────────────────────────

HOME_ASSISTANT_DIR := terraform/stacks/home-assistant
HOME_ASSISTANT_PLAN := home-assistant.tfplan
HOME_ASSISTANT_NODE := 192.168.0.10
# Stable channel, generic x86-64 KVM image; the SHA256 is the digest GitHub publishes for the release asset
# haos_ova-$(HAOS_VERSION).qcow2.xz. Keep haos_version in terraform.tfvars equal to HAOS_VERSION.
HAOS_VERSION := 18.4
HAOS_SHA256 := 756ec485b1b153099ca53e88a5eebd63a801d56b791afe5c6d63ef94a35dc02d

.PHONY: home-assistant-check home-assistant-image home-assistant-plan home-assistant-apply home-assistant-network home-assistant-status home-assistant-config home-assistant-config-status

# Offline only: no credentials, no backend, mocked provider.
home-assistant-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/home-assistant"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(HOME_ASSISTANT_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(HOME_ASSISTANT_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(HOME_ASSISTANT_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(HOME_ASSISTANT_DIR) test -no-color | tail -n 1
	bash -n scripts/haos-image.sh
	bash -n scripts/haos-network.sh
	$(VENV)/bin/python -m py_compile scripts/home-assistant-config.py
	$(VENV)/bin/python tests/home-assistant.py

# Writes one file on pve-management (its import directory); nothing else changes.
home-assistant-image:
	@test "$(HOME_ASSISTANT_IMAGE_APPROVED)" = yes || (echo "Approve the download of Home Assistant OS $(HAOS_VERSION) to the shared media storage (through pve-management) with HOME_ASSISTANT_IMAGE_APPROVED=yes" >&2; exit 1)
	@scripts/haos-image.sh $(HOME_ASSISTANT_NODE) $(HAOS_VERSION) $(HAOS_SHA256)

home-assistant-plan:
	@test "$(HOME_ASSISTANT_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(HOME_ASSISTANT_DIR)/terraform.tfvars, then set HOME_ASSISTANT_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(HOME_ASSISTANT_DIR)/terraform.tfvars" || (echo "Create the private $(HOME_ASSISTANT_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@grep -Eq '^haos_version *= *"$(HAOS_VERSION)"' "$(HOME_ASSISTANT_DIR)/terraform.tfvars" || (echo "haos_version in terraform.tfvars is not HAOS_VERSION ($(HAOS_VERSION)): the checksum would be another release's" >&2; exit 1)
	@test -f "$(HOME_ASSISTANT_DIR)/terraform.tfstate" || test "$(HOME_ASSISTANT_NEW_STATE)" = yes || (echo "No $(HOME_ASSISTANT_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (HOME_ASSISTANT_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(HOME_ASSISTANT_DIR)/$(HOME_ASSISTANT_PLAN)" || mv -f "$(HOME_ASSISTANT_DIR)/$(HOME_ASSISTANT_PLAN)" "$(HOME_ASSISTANT_DIR)/home-assistant.previous.tfplan"
	$(TOFU) -chdir=$(HOME_ASSISTANT_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(HOME_ASSISTANT_DIR) plan -input=false -out=$(HOME_ASSISTANT_PLAN))
	$(call NETBOX_ALLOCATION,home-assistant,$(HOME_ASSISTANT_PLAN))
	@shasum -a 256 "$(HOME_ASSISTANT_DIR)/$(HOME_ASSISTANT_PLAN)"

# Mutates the doku-lab cluster (home-assistant-01 on pve-core): only with explicit approval of the exact saved plan.
home-assistant-apply:
	@test "$(HOME_ASSISTANT_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: HOME_ASSISTANT_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,HOME_ASSISTANT_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,HOME_ASSISTANT_PLAN_SHA256)' '$(HOME_ASSISTANT_DIR)/$(HOME_ASSISTANT_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(HOME_ASSISTANT_DIR) apply -input=false $(HOME_ASSISTANT_PLAN))
	@mv -f "$(HOME_ASSISTANT_DIR)/$(HOME_ASSISTANT_PLAN)" "$(HOME_ASSISTANT_DIR)/home-assistant.applied.tfplan"
	@chmod 0600 "$(HOME_ASSISTANT_DIR)/terraform.tfstate"
	@echo "State updated locally: $(HOME_ASSISTANT_DIR)/terraform.tfstate (this workstation only, never in Git)"

# Sets the VM's fixed address through the guest agent and Home Assistant's own network command. Idempotent.
home-assistant-network:
	@test "$(HOME_ASSISTANT_NETWORK_APPROVED)" = yes || (echo "Approve the fixed address of home-assistant-01 with HOME_ASSISTANT_NETWORK_APPROVED=yes" >&2; exit 1)
	@$(TOFU) -chdir=$(HOME_ASSISTANT_DIR) output -json network | scripts/haos-network.sh apply

home-assistant-status:
	@$(TOFU) -chdir=$(HOME_ASSISTANT_DIR) output -json network | scripts/haos-network.sh status

# Copies the packages into the VM and reloads them. HOME_ASSISTANT_RESTART_APPROVED=yes only for the first run, when
# configuration.yaml must start loading the packages (one restart of Home Assistant Core).
home-assistant-config:
	@test "$(HOME_ASSISTANT_CONFIG_APPROVED)" = yes || (echo "Approve the Home Assistant configuration push with HOME_ASSISTANT_CONFIG_APPROVED=yes" >&2; exit 1)
	@$(VENV)/bin/python scripts/home-assistant-config.py push $(if $(filter yes,$(HOME_ASSISTANT_RESTART_APPROVED)),--restart-approved)

home-assistant-config-status:
	@$(VENV)/bin/python scripts/home-assistant-config.py status

# ─────────────────────────────────────────────
# Shared installation media (TASK-067): the cluster-wide NFS storage `media` (TrueNAS backup-pool/media) and the one
# copy of every image the roots install from. Guide: docs/guides/proxmox-installation-media.md.
#   make pve-media-check                       offline: both roots and the module (fmt, validate, mocked tests), the
#                                              plan policy, the definition's decisions, the media audit
# Definition (controlled operation: written by root with pvesm, imported, then only compared):
#   make pve-media-storage-command             prints the one-time `pvesm add` (run as root on one node) and the checks
#   scripts/secrets.py run /pve-management -- make pve-media-storage-import MGMT_INPUT_SOURCE=env PVE_MEDIA_STORAGE_GRANT=temporary
#   scripts/secrets.py run /pve-management -- make pve-media-storage-plan MGMT_INPUT_SOURCE=env PVE_MEDIA_STORAGE_GRANT=temporary
#   (both need the temporary Datastore.Allocate on /storage/media of the guide, removed right after; never applied)
# Downloads (steady token: Datastore.Audit and Datastore.AllocateTemplate on /storage/media, Sys.AccessNetwork on the node):
#   scripts/secrets.py run /pve-management -- make pve-media-plan MGMT_INPUT_SOURCE=env [PVE_MEDIA_NEW_STATE=yes]
#   scripts/secrets.py run /pve-management -- make pve-media-apply MGMT_INPUT_SOURCE=env PVE_MEDIA_APPLY_APPROVED=yes PVE_MEDIA_PLAN_SHA256=...
# Read-only, steady token (Datastore.Audit), compares the definition too:
#   scripts/secrets.py run /pve-management -- make media-audit MGMT_INPUT_SOURCE=env [MEDIA_AUDIT_CHECKSUM=yes] [MEDIA_AUDIT_JSON=yes]
# ─────────────────────────────────────────────
PVE_MEDIA_DIR := terraform/stacks/pve-media
PVE_MEDIA_PLAN := pve-media.tfplan
PVE_MEDIA_STORAGE_DIR := terraform/stacks/pve-media-storage
PVE_MEDIA_STORAGE_PLAN := pve-media-storage.tfplan
MEDIA_DATASTORE_MODULE_DIR := terraform/modules/media-datastore
define PVE_MEDIA_STORAGE_REQUIRE_GRANT
	@test "$(PVE_MEDIA_STORAGE_GRANT)" = temporary || (echo "Controlled operation: grant the token Datastore.Allocate on /storage/media first (guide, Registration), remove it right after, and set PVE_MEDIA_STORAGE_GRANT=temporary" >&2; exit 1)
endef

.PHONY: pve-media-check pve-media-plan pve-media-apply pve-media-storage-command pve-media-storage-import pve-media-storage-plan media-audit

# Offline only: no credentials, no backend, mocked provider.
pve-media-check:
	@set -euo pipefail; $(call TOFU_CHECK_CACHE,pve-media); for dir in $(PVE_MEDIA_STORAGE_DIR) $(PVE_MEDIA_DIR) $(MEDIA_DATASTORE_MODULE_DIR); do \
	d="$(DEPLOY_RUNNER_CHECK_DATA)/$$(basename "$$dir")"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$$dir fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$$dir init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$$dir validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$$dir test -no-color | tail -n 1; done
	bash -n scripts/haos-image.sh
	$(VENV)/bin/python tests/pve-media.py
	$(VENV)/bin/python tests/media-audit.py

pve-media-plan:
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(PVE_MEDIA_DIR)/terraform.tfvars" || (echo "Create the private $(PVE_MEDIA_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(PVE_MEDIA_DIR)/terraform.tfstate" || test "$(PVE_MEDIA_NEW_STATE)" = yes || (echo "No $(PVE_MEDIA_DIR)/terraform.tfstate here. Only the first download starts from an empty state (PVE_MEDIA_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(PVE_MEDIA_DIR)/$(PVE_MEDIA_PLAN)" || mv -f "$(PVE_MEDIA_DIR)/$(PVE_MEDIA_PLAN)" "$(PVE_MEDIA_DIR)/pve-media.previous.tfplan"
	$(TOFU) -chdir=$(PVE_MEDIA_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(PVE_MEDIA_DIR) plan -input=false -out=$(PVE_MEDIA_PLAN))
	@$(TOFU) -chdir=$(PVE_MEDIA_DIR) show -json $(PVE_MEDIA_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - --forbid-delete proxmox_download_file || { rm -f "$(PVE_MEDIA_DIR)/$(PVE_MEDIA_PLAN)"; exit 1; }
	@shasum -a 256 "$(PVE_MEDIA_DIR)/$(PVE_MEDIA_PLAN)"

# Mutates the doku-lab cluster (files on media): only with explicit approval of the exact saved plan, after the policy.
pve-media-apply:
	@test "$(PVE_MEDIA_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: PVE_MEDIA_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,PVE_MEDIA_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,PVE_MEDIA_PLAN_SHA256)' '$(PVE_MEDIA_DIR)/$(PVE_MEDIA_PLAN)' | shasum -a 256 -c
	@$(TOFU) -chdir=$(PVE_MEDIA_DIR) show -json $(PVE_MEDIA_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - --forbid-delete proxmox_download_file
	$(call MGMT_RUN,$(TOFU) -chdir=$(PVE_MEDIA_DIR) apply -input=false $(PVE_MEDIA_PLAN))
	@mv -f "$(PVE_MEDIA_DIR)/$(PVE_MEDIA_PLAN)" "$(PVE_MEDIA_DIR)/pve-media.applied.tfplan"
	@chmod 0600 "$(PVE_MEDIA_DIR)/terraform.tfstate"
	@echo "State updated locally: $(PVE_MEDIA_DIR)/terraform.tfstate (this workstation only, never in Git)"

# Prints only: the one-time registration (as root, one node) and the read-only checks on the four nodes.
pve-media-storage-command:
	@$(VENV)/bin/python scripts/pve-media-storage.py command
	@$(VENV)/bin/python scripts/pve-media-storage.py verify

# Controlled operation, once: adopts the definition root wrote into a new local state. Writes nothing to the cluster.
pve-media-storage-import:
	$(PVE_MEDIA_STORAGE_REQUIRE_GRANT)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(PVE_MEDIA_STORAGE_DIR)/terraform.tfvars" || (echo "Create the private $(PVE_MEDIA_STORAGE_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test ! -f "$(PVE_MEDIA_STORAGE_DIR)/terraform.tfstate" || (echo "$(PVE_MEDIA_STORAGE_DIR)/terraform.tfstate exists: the definition is already imported; use make pve-media-storage-plan" >&2; exit 1)
	$(TOFU) -chdir=$(PVE_MEDIA_STORAGE_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(PVE_MEDIA_STORAGE_DIR) import -input=false proxmox_storage_nfs.media media)
	@chmod 0600 "$(PVE_MEDIA_STORAGE_DIR)/terraform.tfstate"

# Controlled operation: compares the imported definition with Git; refuses any change (the root is never applied).
pve-media-storage-plan:
	$(PVE_MEDIA_STORAGE_REQUIRE_GRANT)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(PVE_MEDIA_STORAGE_DIR)/terraform.tfstate" || (echo "No $(PVE_MEDIA_STORAGE_DIR)/terraform.tfstate: run make pve-media-storage-import first (the definition is never created by OpenTofu)" >&2; exit 1)
	$(TOFU) -chdir=$(PVE_MEDIA_STORAGE_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(PVE_MEDIA_STORAGE_DIR) plan -input=false -out=$(PVE_MEDIA_STORAGE_PLAN))
	@$(TOFU) -chdir=$(PVE_MEDIA_STORAGE_DIR) show -json $(PVE_MEDIA_STORAGE_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - --no-change
	@rm -f "$(PVE_MEDIA_STORAGE_DIR)/$(PVE_MEDIA_STORAGE_PLAN)"

# Read-only.
media-audit:
	$(MGMT_REQUIRE_SOURCE)
	$(call MGMT_RUN,$(VENV)/bin/python scripts/media-audit.py $(if $(filter yes,$(MEDIA_AUDIT_CHECKSUM)),--checksum) $(if $(filter yes,$(MEDIA_AUDIT_JSON)),--json))

# ─────────────────────────────────────────────
# TrueNAS (TASK-037): the NAS's apps as files in services/truenas/apps, compared with and applied to TrueNAS
# through its API by scripts/truenas-apps.py. The API key comes from the store path /truenas; an app whose file
# names another store path for its secrets (garage: /garage) needs that path too:
#   scripts/secrets.py run /truenas /garage -- make truenas-plan
#   scripts/secrets.py run /truenas /garage -- make truenas-apply TRUENAS_APPS_APPROVED=yes
# TRUENAS_APPS="qbit-vpn" limits either to the named apps. An app that changes is redeployed by TrueNAS. An app
# with a file that is not installed is installed only when TRUENAS_APPS_INSTALL names it too (TASK-068):
#   scripts/secrets.py run /truenas /garage -- make truenas-apply TRUENAS_APPS=garage TRUENAS_APPS_INSTALL=garage TRUENAS_APPS_APPROVED=yes
# Metrics, dashboard and alerts of the NAS belong to the observability targets.
# ─────────────────────────────────────────────

TRUENAS_APPS ?=
TRUENAS_APPS_INSTALL ?=

# Charcoal Titanium (TASK-039): the shared design tokens and the applications' theme adapters. `make theme` rewrites
# every generated copy from services/_shared/theme/tokens.json; the preview is the file
# services/_shared/theme/preview/index.html, opened in a browser. Deploying an adapter is its application's own target.
.PHONY: theme theme-check
theme:
	$(VENV)/bin/python scripts/theme.py

theme-check:
	$(VENV)/bin/python tests/theme.py

.PHONY: truenas-check truenas-plan truenas-apply

truenas-check:
	$(VENV)/bin/python tests/truenas.py

truenas-plan:
	@$(VENV)/bin/python scripts/truenas-apps.py plan $(TRUENAS_APPS); rc=$$?; test $$rc -eq 0 -o $$rc -eq 2

truenas-apply:
	@test "$(TRUENAS_APPS_APPROVED)" = yes || (echo "Read 'make truenas-plan' first, then approve with TRUENAS_APPS_APPROVED=yes" >&2; exit 1)
	@TRUENAS_APPS_APPROVED=yes TRUENAS_APPS_INSTALL="$(TRUENAS_APPS_INSTALL)" $(VENV)/bin/python scripts/truenas-apps.py apply $(TRUENAS_APPS)

# ─────────────────────────────────────────────
# Garage, the central S3 service (TASK-068, docs/guides/garage.md): the TrueNAS app above, then its layout, buckets
# and keys from services/garage/buckets.yaml through the admin API (scripts/garage-buckets.py; admin token in the
# store path /garage), and the S3 self-test with the two scoped keys of /garage-selftest. Not the legacy
# garage-plan/garage-apply above (the legacy root of CT209, deleted).
#   scripts/secrets.py run /garage -- make garage-buckets-plan
#   scripts/secrets.py run /garage -- make garage-buckets-apply GARAGE_APPLY_APPROVED=yes
#   scripts/secrets.py run /garage-selftest -- make garage-selftest
# apply writes each new key's secret to its store path (scripts/secrets.py set, stdin); it never deletes.
# ─────────────────────────────────────────────

.PHONY: garage-buckets-check garage-buckets-plan garage-buckets-apply garage-selftest

garage-buckets-check:
	$(VENV)/bin/python tests/garage.py

garage-buckets-plan:
	@$(VENV)/bin/python scripts/garage-buckets.py plan; rc=$$?; test $$rc -eq 0 -o $$rc -eq 2

garage-buckets-apply:
	@test "$(GARAGE_APPLY_APPROVED)" = yes || (echo "Read 'make garage-buckets-plan' first, then approve with GARAGE_APPLY_APPROVED=yes" >&2; exit 1)
	@GARAGE_APPLY_APPROVED=yes $(VENV)/bin/python scripts/garage-buckets.py apply

garage-selftest:
	$(VENV)/bin/python scripts/garage-selftest.py

# The restore exercise of Garage (#720; docs/guides/garage.md, "Restore exercise"): the replicated snapshot on
# backup-pool, never the live Garage, its datasets or the replica itself. In order:
#   1. scripts/garage-restore.py prepare: backup-pool/garage-restore (quota 2 GiB) and in it a clone of each of the
#      replica's three datasets at the newest garage-hourly snapshot (or GARAGE_RESTORE_SNAPSHOT), exported by NFS to
#      the disposable VM DISPOSABLE_NAME alone (make disposable-vm-up first, DISPOSABLE_SIZE=medium with the
#      PostgreSQL drill); what services/garage/buckets.yaml declares written beside them; nothing live is read
#      (GARAGE_RESTORE_COMPARE_LIVE=yes adds a comparison with the live Garage, store path /garage, reported apart);
#   2. ansible/playbooks/restore-exercise-garage.yml on the VM: Garage v2.6.0 from the clones (metadata from the live
#      database in the snapshot, or GARAGE_RESTORE_METADATA=snapshot: Garage's newest own metadata snapshot), every
#      port on 127.0.0.1, throwaway RPC secret and admin token, then the check (identity, layout, the declared buckets,
#      keys, grants and quotas; sampled objects by size and MD5; one RECOVERY line per kind of data);
#   3. with GARAGE_RESTORE_POSTGRESQL=yes (#718): postgresql-restore-drill into the same VM, its repository the
#      restored Garage (127.0.0.1:3900, the read-only key's restored copy) and nothing else (no cluster, no primary:
#      the backup chosen from the restored repository), recovered to the snapshot's time minus
#      GARAGE_RESTORE_PITR_MARGIN minutes: PostgreSQL as after the loss of fast-pool;
#   always, pass or fail: the throwaway Garage removed from the VM, the NFS shares and the clones removed (one by one,
#   only the exercise's: scripts/garage-restore.py cleanup), the inventory deleted; a failure exits 1 after that.
#   Leftovers of an earlier run are refused before the cleanup is armed (preflight): that refusal removes nothing.
#   Rehearsed: the restore path from the replica alone, nothing live read (the RECOVERY lines say what it showed).
#   scripts/secrets.py run /truenas /postgresql -- make garage-restore-exercise GARAGE_RESTORE_APPROVED=yes \
#     DISPOSABLE_NAME=lab-disp-0N [GARAGE_RESTORE_POSTGRESQL=yes] [GARAGE_RESTORE_COMPARE_LIVE=yes, with /garage]
GARAGE_RESTORE := $(VENV)/bin/python scripts/garage-restore.py
GARAGE_RESTORE_METADATA ?= live
GARAGE_RESTORE_POSTGRESQL ?=
GARAGE_RESTORE_SNAPSHOT ?=
GARAGE_RESTORE_PITR_MARGIN ?= 45
GARAGE_RESTORE_COMPARE_LIVE ?=
.PHONY: garage-restore-check garage-restore-exercise garage-restore-cleanup

garage-restore-check:
	$(VENV)/bin/python tests/garage-restore.py

garage-restore-exercise:
	@test "$(GARAGE_RESTORE_APPROVED)" = yes || (echo "Approve the restore exercise (clones of the replicated snapshot under backup-pool/garage-restore, exported to $(DISPOSABLE_NAME) only, a throwaway Garage there) with GARAGE_RESTORE_APPROVED=yes" >&2; exit 1)
	@case "$(DISPOSABLE_NAME)" in lab-disp-0[1-4]) ;; *) echo "DISPOSABLE_NAME is the disposable VM the throwaway Garage runs in: lab-disp-01..04 (make disposable-vm-up)" >&2; exit 1;; esac
	@case "$(GARAGE_RESTORE_METADATA)" in live|snapshot) ;; *) echo "GARAGE_RESTORE_METADATA is live (the database in the ZFS snapshot) or snapshot (Garage's own newest metadata snapshot)" >&2; exit 1;; esac
	@case "$(GARAGE_RESTORE_POSTGRESQL)" in ""|yes) ;; *) echo "GARAGE_RESTORE_POSTGRESQL is empty or yes (the PostgreSQL drill against the restored Garage, #718)" >&2; exit 1;; esac
	@case '$(GARAGE_RESTORE_SNAPSHOT)' in *[!a-z0-9_-]*) echo "GARAGE_RESTORE_SNAPSHOT is a snapshot name of the replica (garage-hourly-YYYY-MM-DD_HH-MM)" >&2; exit 1;; esac
	@case '$(GARAGE_RESTORE_PITR_MARGIN)' in [1-9]|[1-9][0-9]|[1-9][0-9][0-9]) ;; *) echo "GARAGE_RESTORE_PITR_MARGIN is minutes, 1 to 999" >&2; exit 1;; esac
	@test -f ".local/disposable/$(DISPOSABLE_NAME)/inventory.json" || { echo "No .local/disposable/$(DISPOSABLE_NAME)/inventory.json: make disposable-vm-up first" >&2; exit 1; }
	@case "$(GARAGE_RESTORE_COMPARE_LIVE)" in ""|yes) ;; *) echo "GARAGE_RESTORE_COMPARE_LIVE is empty (nothing live read) or yes (an extra comparison with the live Garage)" >&2; exit 1;; esac
	@for v in TRUENAS_API_KEY $(if $(GARAGE_RESTORE_COMPARE_LIVE),GARAGE_ADMIN_TOKEN) $(if $(GARAGE_RESTORE_POSTGRESQL),$(POSTGRESQL_DRILL_SECRETS)); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store path /truenas; /postgresql with GARAGE_RESTORE_POSTGRESQL=yes; /garage with GARAGE_RESTORE_COMPARE_LIVE=yes)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(GARAGE_RESTORE) preflight
	@set -euo pipefail; umask 077; dir="$(CURDIR)/.local/garage-restore"; mkdir -p "$$dir"; \
	  inv="$$dir/inventory-$$(date -u +%Y%m%dT%H%M%SZ).json"; n="$(DISPOSABLE_NAME)"; addr="192.168.0.24$${n: -1}"; start=$$(date +%s); \
	  vm() { ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i ".local/disposable/$(DISPOSABLE_NAME)/inventory.json" ansible/playbooks/restore-exercise-garage.yml "$$@"; }; \
	  cleanup() { rc=$$?; set +e; \
	    if [ -f "$$inv" ]; then vm -e garage_restore_stop=true >/dev/null && echo "garage-restore: the throwaway Garage is gone from $(DISPOSABLE_NAME)" \
	      || { echo "garage-restore: removing the throwaway Garage from $(DISPOSABLE_NAME) failed: make disposable-vm-down DISPOSABLE_NAME=$(DISPOSABLE_NAME)" >&2; rc=1; }; fi; \
	    if ! $(GARAGE_RESTORE) cleanup; then echo "garage-restore: not everything was removed (above): make garage-restore-cleanup GARAGE_RESTORE_APPROVED=yes" >&2; rc=1; fi; \
	    rm -f "$$inv"; echo "garage-restore: total $$(( $$(date +%s) - start )) s"; exit $$rc; }; \
	  trap cleanup EXIT; \
	  echo "garage-restore: 1/3 clones of the replicated snapshot, exported to $(DISPOSABLE_NAME) ($$addr) only"; \
	  GARAGE_RESTORE_SNAPSHOT='$(GARAGE_RESTORE_SNAPSHOT)' GARAGE_RESTORE_PITR_MARGIN='$(GARAGE_RESTORE_PITR_MARGIN)' GARAGE_RESTORE_COMPARE_LIVE='$(GARAGE_RESTORE_COMPARE_LIVE)' $(GARAGE_RESTORE) prepare "$$addr" "$$inv"; \
	  echo "garage-restore: 2/3 the throwaway Garage on $(DISPOSABLE_NAME) and its check"; \
	  vm -e garage_restore_inventory="$$inv" -e garage_restore_metadata=$(GARAGE_RESTORE_METADATA) -e garage_restore_keep=$(if $(GARAGE_RESTORE_POSTGRESQL),true,false); \
	  if [ "$(GARAGE_RESTORE_POSTGRESQL)" = yes ]; then \
	    target="$$($(VENV)/bin/python -c 'import json, sys; print(json.load(open(sys.argv[1]))["pitr_target"])' "$$inv")"; \
	    echo "garage-restore: 3/3 PostgreSQL from the restored Garage, recovered to $$target"; \
	    $(MAKE) --no-print-directory postgresql-restore-drill POSTGRESQL_RESTORE_DRILL_APPROVED=yes DISPOSABLE_NAME=$(DISPOSABLE_NAME) \
	      POSTGRESQL_RESTORE_TARGET="$$target" POSTGRESQL_RESTORE_GARAGE=restored; \
	  else echo "garage-restore: 3/3 skipped (GARAGE_RESTORE_POSTGRESQL=yes runs the PostgreSQL drill against the restored Garage)"; fi; \
	  echo "garage-restore: PASS (record the lines above, the snapshot and the times on the work package)"

# The way out when the exercise could not remove its clones or shares: the same removal, nothing else.
#   scripts/secrets.py run /truenas -- make garage-restore-cleanup GARAGE_RESTORE_APPROVED=yes
garage-restore-cleanup:
	@test "$(GARAGE_RESTORE_APPROVED)" = yes || (echo "Approve removing the exercise's clones and shares under backup-pool/garage-restore with GARAGE_RESTORE_APPROVED=yes" >&2; exit 1)
	@$(GARAGE_RESTORE) cleanup

# The replica's protection (docs/guides/garage.md, "Before a rollback" and "Recovery"): a ZFS user hold on every
# snapshot of backup-pool/backups/garage/fast-pool-garage and its children, or every hold removed. A held snapshot
# cannot be destroyed: the forced receive after a rollback or a deletion of the source's newest snapshots fails
# instead of destroying it, and retention skips it (TrueNASReplicaHeld after three days). Nothing else is written.
#   scripts/secrets.py run /truenas -- make garage-replica-hold GARAGE_REPLICA_APPROVED=yes
#   scripts/secrets.py run /truenas -- make garage-replica-release GARAGE_REPLICA_APPROVED=yes
# release removes every tag (pool.snapshot.release), the guard's on the newest copy included: the guard places it again
# at its next run, within 5 minutes, unless it is disabled (docs/guides/garage.md, "Before a rollback").
.PHONY: garage-replica-hold garage-replica-release
garage-replica-hold:
	@test "$(GARAGE_REPLICA_APPROVED)" = yes || (echo "Approve holding every snapshot of Garage's replica on backup-pool (they stop expiring until released) with GARAGE_REPLICA_APPROVED=yes" >&2; exit 1)
	@$(GARAGE_RESTORE) hold

garage-replica-release:
	@test "$(GARAGE_REPLICA_APPROVED)" = yes || (echo "Approve releasing every hold on Garage's replica, the guard's included (retention then deletes the expired snapshots at the next run) with GARAGE_REPLICA_APPROVED=yes" >&2; exit 1)
	@$(GARAGE_RESTORE) release

# What Forgejo's backup has to copy (#761): the datasets that hold Forgejo (sizes, snapshot counts), the app's
# containers and host mounts, the database dump's size; the repositories by owner, kind and visibility (count, Git
# size, releases) and each owner's LFS, attachment, package and artifact storage. Sizes and counts only, no private
# name; query calls and GET requests only. FORGEJO_TOKEN: a site administrator's token with read:admin,
# read:organization, read:repository and read:user, read from the store path /forgejo-backup (never typed, never
# printed). That token is a new credential: it exists only after the operator's decision (docs/guides/forgejo-backup.md,
# "Applying"). Without it, the TrueNAS part alone (FORGEJO_INVENTORY_PARTS=truenas) gives the sizes the quota needs.
#   scripts/secrets.py run /truenas -- make forgejo-inventory FORGEJO_INVENTORY_PARTS=truenas
#   scripts/secrets.py run /truenas /forgejo-backup -- make forgejo-inventory
.PHONY: forgejo-inventory forgejo-backup-check forgejo-restore-exercise forgejo-restore-cleanup forgejo-restore-survey
FORGEJO_INVENTORY_PARTS ?=
forgejo-inventory:
	@case "$(FORGEJO_INVENTORY_PARTS)" in ""|truenas|forgejo) ;; *) echo "FORGEJO_INVENTORY_PARTS is truenas, forgejo or empty (both)" >&2; exit 1;; esac
	@$(VENV)/bin/python scripts/forgejo-inventory.py $(FORGEJO_INVENTORY_PARTS)

forgejo-backup-check:
	$(VENV)/bin/python tests/forgejo-inventory.py
	$(VENV)/bin/python tests/forgejo-restore.py

# The restore exercise of Forgejo (#761; docs/guides/forgejo-backup.md, "Restore exercise"), from backup-pool alone:
#   1. scripts/forgejo-restore.py prepare: backup-pool/forgejo-restore (quota 4 GiB) and in it clones of one night's
#      copies (the replicas' forgejo-daily-D_00-30 of data and repositories, the dump's forgejo-dump-daily-D_00-45:
#      FORGEJO_RESTORE_DATE=YYYY-MM-DD or the newest night), exported by NFS to the disposable VM DISPOSABLE_NAME alone
#      (make disposable-vm-up DISPOSABLE_SIZE=medium first); the live app's images and mount table read, nothing else;
#   2. ansible/playbooks/restore-exercise-forgejo.yml on the VM: PostgreSQL from the dump and Forgejo from the copies,
#      the live app's images, on an internal Docker network (no route out), then the check (start, doctor, the local
#      administrator, a local sign-in, every repository read from Git, sampled clones with git fsck, LFS, release
#      assets, issue attachments, SSH host keys; RECOVERY lines);
#   3. scripts/forgejo-restore.py compare: the restored heads against the live Forgejo (FORGEJO_TOKEN, GET only);
#   always, pass or fail: the throwaway Forgejo removed from the VM, the NFS shares and clones removed (only the
#   exercise's: scripts/forgejo-restore.py cleanup), the inventories deleted; a failure exits 1 after that. The last
#   line is the outcome, printed only once the removal succeeded too.
#   FORGEJO_TOKEN (compare, read:repository) comes from the store path /forgejo-backup, as for make forgejo-inventory.
#   FORGEJO_RESTORE_COMPARE=no (#819; default yes): steps 1 and 2 and the removal without FORGEJO_TOKEN, step 3 not run;
#   the last line is then "PASS without comparison: … not a full pass", never PASS alone. Either way step 2 counts only
#   when its results file names the restored repositories and every RECOVERY line restored (forgejo-restore.py results). Both passes exit 0, a failure
#   non-zero (make: 2); the last line tells the two passes apart. Checked in Make (yes or no) like the night.
#   FORGEJO_RESTORE_DATE is read unexpanded ($(value)), checked in Make (YYYY-MM-DD, digits only) before any recipe
#   line runs, and only then written into the shell line; it never reaches a child's environment (unexport, top).
#   scripts/secrets.py run /truenas /forgejo-backup -- make forgejo-restore-exercise FORGEJO_RESTORE_APPROVED=yes \
#     DISPOSABLE_NAME=lab-disp-0N [FORGEJO_RESTORE_DATE=YYYY-MM-DD]
#   scripts/secrets.py run /truenas -- make forgejo-restore-exercise FORGEJO_RESTORE_APPROVED=yes \
#     DISPOSABLE_NAME=lab-disp-0N FORGEJO_RESTORE_COMPARE=no [FORGEJO_RESTORE_DATE=YYYY-MM-DD]
FORGEJO_RESTORE := $(VENV)/bin/python scripts/forgejo-restore.py
FORGEJO_RESTORE_DATE ?=
FORGEJO_DIGITS_TO_D = $(subst 0,d,$(subst 1,d,$(subst 2,d,$(subst 3,d,$(subst 4,d,$(subst 5,d,$(subst 6,d,$(subst 7,d,$(subst 8,d,$(subst 9,d,$(1)))))))))))
FORGEJO_RESTORE_NIGHT = $(value FORGEJO_RESTORE_DATE)
FORGEJO_RESTORE_NIGHT_BAD = $(and $(FORGEJO_RESTORE_NIGHT),$(or $(findstring d,$(FORGEJO_RESTORE_NIGHT)),$(word 2,$(FORGEJO_RESTORE_NIGHT)),$(filter-out dddd-dd-dd,$(call FORGEJO_DIGITS_TO_D,$(FORGEJO_RESTORE_NIGHT)))))
FORGEJO_RESTORE_COMPARE_VALUE = $(strip $(value FORGEJO_RESTORE_COMPARE))
FORGEJO_RESTORE_COMPARE_BAD = $(if $(filter yes no,$(FORGEJO_RESTORE_COMPARE_VALUE)),$(word 2,$(FORGEJO_RESTORE_COMPARE_VALUE)),bad)
forgejo-restore-exercise:
	$(if $(FORGEJO_RESTORE_NIGHT_BAD),$(error FORGEJO_RESTORE_DATE is a night, YYYY-MM-DD))
	$(if $(FORGEJO_RESTORE_COMPARE_BAD),$(error FORGEJO_RESTORE_COMPARE is yes (the default: the live comparison, FORGEJO_TOKEN required) or no (steps 1 and 2 only, never a full pass)))
	@test "$(FORGEJO_RESTORE_APPROVED)" = yes || (echo "Approve the restore exercise (clones of one night's copies under backup-pool/forgejo-restore, exported to $(DISPOSABLE_NAME) only, a throwaway Forgejo there) with FORGEJO_RESTORE_APPROVED=yes" >&2; exit 1)
	@case "$(DISPOSABLE_NAME)" in lab-disp-0[1-4]) ;; *) echo "DISPOSABLE_NAME is the disposable VM the throwaway Forgejo runs in: lab-disp-01..04 (make disposable-vm-up)" >&2; exit 1;; esac
	@test -f ".local/disposable/$(DISPOSABLE_NAME)/inventory.json" || { echo "No .local/disposable/$(DISPOSABLE_NAME)/inventory.json: make disposable-vm-up first" >&2; exit 1; }
	@for v in TRUENAS_API_KEY $(if $(filter no,$(FORGEJO_RESTORE_COMPARE_VALUE)),,FORGEJO_TOKEN); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /truenas, and /forgejo-backup for the comparison, through scripts/secrets.py run; FORGEJO_RESTORE_COMPARE=no runs without FORGEJO_TOKEN, never a full pass)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(FORGEJO_RESTORE) preflight
	@set -euo pipefail; umask 077; dir="$(CURDIR)/.local/forgejo-restore"; mkdir -p "$$dir"; stamp="$$(date -u +%Y%m%dT%H%M%SZ)"; \
	  inv="$$dir/inventory-$$stamp.json"; res="$$dir/results-$$stamp.json"; n="$(DISPOSABLE_NAME)"; addr="192.168.0.24$${n: -1}"; start=$$(date +%s); \
	  vm() { ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i ".local/disposable/$(DISPOSABLE_NAME)/inventory.json" ansible/playbooks/restore-exercise-forgejo.yml "$$@"; }; \
	  cleanup() { rc=$$?; set +e; \
	    if [ -f "$$inv" ]; then vm -e forgejo_restore_stop=true >/dev/null && echo "forgejo-restore: the throwaway Forgejo is gone from $(DISPOSABLE_NAME)" \
	      || { echo "forgejo-restore: removing the throwaway Forgejo from $(DISPOSABLE_NAME) failed: make disposable-vm-down DISPOSABLE_NAME=$(DISPOSABLE_NAME)" >&2; rc=1; }; fi; \
	    if ! $(FORGEJO_RESTORE) cleanup; then echo "forgejo-restore: not everything was removed (above): make forgejo-restore-cleanup FORGEJO_RESTORE_APPROVED=yes" >&2; rc=1; fi; \
	    rm -f "$$inv"; if [ "$$rc" = 0 ]; then rm -f "$$res"; elif [ -f "$$res" ]; then chmod 0600 "$$res"; \
	      echo "forgejo-restore: the failed run's results are kept in $$res (0600; ids, heads, counts and RECOVERY lines)"; fi; \
	    echo "forgejo-restore: total $$(( $$(date +%s) - start )) s"; \
	    if [ "$$rc" = 0 ] && [ -n "$$outcome" ]; then echo "forgejo-restore: $$outcome"; fi; exit $$rc; }; \
	  outcome=""; trap cleanup EXIT; \
	  echo "forgejo-restore: 1/3 clones of one night's copies, exported to $(DISPOSABLE_NAME) ($$addr) only"; \
	  FORGEJO_RESTORE_DATE='$(FORGEJO_RESTORE_NIGHT)' $(FORGEJO_RESTORE) prepare "$$addr" "$$inv"; \
	  echo "forgejo-restore: 2/3 the throwaway Forgejo on $(DISPOSABLE_NAME) and its check"; \
	  vm -e forgejo_restore_inventory="$$inv" -e forgejo_restore_results="$$res"; \
	  $(FORGEJO_RESTORE) results "$$res"; \
	  if [ "$(FORGEJO_RESTORE_COMPARE_VALUE)" = no ]; then \
	    echo "forgejo-restore: 3/3 NOT RUN: the restored heads were not compared with the live Forgejo (FORGEJO_RESTORE_COMPARE=no)"; \
	    outcome="PASS without comparison: steps 1 and 2 passed, step 3 (the live comparison) not run; not a full pass (record the lines above, the night and the times on the work package)"; \
	  else \
	    echo "forgejo-restore: 3/3 the restored heads against the live Forgejo (read-only)"; \
	    $(FORGEJO_RESTORE) compare "$$res"; \
	    outcome="PASS (record the lines above, the night and the times on the work package)"; \
	  fi

# The facts the exercise depends on, read only (#989; docs/guides/forgejo-backup.md, "Survey"): JSON with allow-listed
# keys on stdout, and the refusals prepare would raise. No approval: it writes nothing. The lead reads it and keeps it
# as .local/forgejo-restore/survey.json; prepare then notes every difference from it before it creates anything.
#   scripts/secrets.py run /truenas -- make forgejo-restore-survey
forgejo-restore-survey:
	@$(FORGEJO_RESTORE) survey

# The way out when the exercise could not remove its clones or shares: the same removal, nothing else.
#   scripts/secrets.py run /truenas -- make forgejo-restore-cleanup FORGEJO_RESTORE_APPROVED=yes
forgejo-restore-cleanup:
	@test "$(FORGEJO_RESTORE_APPROVED)" = yes || (echo "Approve removing the exercise's clones and shares under backup-pool/forgejo-restore with FORGEJO_RESTORE_APPROVED=yes" >&2; exit 1)
	@$(FORGEJO_RESTORE) cleanup

# The NAS's storage objects (TASK-065): datasets, zvols, quotas and NFS shares in services/truenas/storage.yaml,
# compared with and applied to TrueNAS by scripts/truenas-storage.py. Apply creates and updates only: it never
# deletes, never shrinks a zvol, never sets a quota below what is used, and leaves alone what the file does not name.
#   scripts/secrets.py run /truenas -- make truenas-storage-plan
#   scripts/secrets.py run /truenas -- make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes
.PHONY: truenas-storage-check truenas-storage-plan truenas-storage-apply

truenas-storage-check:
	$(VENV)/bin/python tests/truenas-storage.py

truenas-storage-plan:
	@$(VENV)/bin/python scripts/truenas-storage.py plan; rc=$$?; test $$rc -eq 0 -o $$rc -eq 2

truenas-storage-apply:
	@test "$(TRUENAS_STORAGE_APPROVED)" = yes || (echo "Read 'make truenas-storage-plan' first, then approve with TRUENAS_STORAGE_APPROVED=yes" >&2; exit 1)
	@TRUENAS_STORAGE_APPROVED=yes $(VENV)/bin/python scripts/truenas-storage.py apply

# The NAS's virtual machines as files (TASK-066): services/truenas/vms/<name>.yaml. Creates and updates, never
# deletes; a device marked attach: after-install (the PBS datastore disk) waits for TRUENAS_VMS_INSTALLED=yes.
#   scripts/secrets.py run /truenas -- make truenas-vms-plan [TRUENAS_VMS=pbs] [TRUENAS_VMS_INSTALLED=yes]
#   (/truenas also holds TRUENAS_VM_DISPLAY_PASSWORD_<VM>, the display password TrueNAS requires: make truenas-vms-secrets)
.PHONY: truenas-vms-check truenas-vms-secrets truenas-vms-plan truenas-vms-apply truenas-vms-start
# One display password per VM with a display device in its file or in its documented rollback: 32 hexadecimal
# characters (SPICE refuses over 60). The PBS VM has none since #753; its password stays in /truenas for the rollback
# (the PBS guide's "Console").
TRUENAS_VM_DISPLAY_PASSWORDS = TRUENAS_VM_DISPLAY_PASSWORD_PBS
# TRUENAS_VMS_ADOPT=yes takes over a VM of the same name that lacks the "Managed by scripts/truenas-vms.py" marker.
TRUENAS_VMS_FLAGS = $(if $(filter yes,$(TRUENAS_VMS_INSTALLED)),--installed) $(if $(filter yes,$(TRUENAS_VMS_ADOPT)),--adopt)

truenas-vms-check:
	$(VENV)/bin/python tests/truenas-vms.py

# Creates the display passwords /truenas does not hold yet; never replaces one, prints names only.
truenas-vms-secrets:
	@test "$(TRUENAS_VMS_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing VM display passwords with TRUENAS_VMS_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py --hex-chars 32 /truenas $(TRUENAS_VM_DISPLAY_PASSWORDS)

# Exit 0 nothing to do and 2 changes to apply are the plan's success; 1 (an error, a manual difference) and 3 (a VM
# not ready yet: libvirt) fail the target (make: "Error 1" / "Error 3").
truenas-vms-plan:
	@$(VENV)/bin/python scripts/truenas-vms.py plan $(TRUENAS_VMS) $(TRUENAS_VMS_FLAGS); rc=$$?; test $$rc -eq 0 -o $$rc -eq 2 || exit $$rc

truenas-vms-apply:
	@test "$(TRUENAS_VMS_APPROVED)" = yes || (echo "Read 'make truenas-vms-plan' first, then approve with TRUENAS_VMS_APPROVED=yes" >&2; exit 1)
	@TRUENAS_VMS_APPROVED=yes $(VENV)/bin/python scripts/truenas-vms.py apply $(TRUENAS_VMS) $(TRUENAS_VMS_FLAGS)

truenas-vms-start:
	@test "$(TRUENAS_VMS_APPROVED)" = yes || (echo "Starting a VM of the NAS needs TRUENAS_VMS_APPROVED=yes and TRUENAS_VMS=<name>" >&2; exit 1)
	@TRUENAS_VMS_APPROVED=yes $(VENV)/bin/python scripts/truenas-vms.py start $(TRUENAS_VMS)

# ─────────────────────────────────────────────
# Proxmox Backup Server on TrueNAS (TASK-066, ADR-024): the VM is services/truenas/vms/pbs.yaml, installed unattended
# from a prepared ISO, configured by Ansible as root with the key from the secret store (path /pbs). The cluster's
# storages and jobs (services/pbs/backup-jobs.yaml) are a controlled operation of the lead over the existing SSH access
# to pve-management (pvesm and pvesh only), planned read-only with the automation token. Backups are unencrypted for
# now, declared in backup-jobs.yaml (ADR-024 amendment, #1040); encrypted, the jobs wait until the key's recovery is
# verified. Guide and deployment checklist:
# docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md.
# ─────────────────────────────────────────────
PBS_HOST := 192.168.0.15
PBS_NEW_SECRETS := .local/pbs/new-secrets.env
# The server's root key, from PBS_ROOT_SSH_PRIVATE_KEY (store path /pbs, base64), in a file only this run reads.
define PBS_WITH_KEY
	@set -euo pipefail; umask 077; : "$${PBS_ROOT_SSH_PRIVATE_KEY:?run under scripts/secrets.py run /pbs -- make …}"; \
	key="$$(mktemp)"; trap 'rm -f "$$key"' EXIT; printf '%s' "$$PBS_ROOT_SSH_PRIVATE_KEY" | base64 -d > "$$key"; \
	export PBS_SSH_IDENTITY="$$key"; $(1)
endef
# The master private key for a key check or drill, never the original in .local/pbs/keys (the scripts refuse it):
# PBS_RECOVERY_FILE, the recovery bundle's PBS companion, decrypted with the bundle's age identity
# (DOKU_SECRETS_AGE_IDENTITY, else AGE_IDENTITY_FILE as scripts/secrets.py uses) into a directory in memory
# ($$XDG_RUNTIME_DIR) removed when the recipe ends, fails or is interrupted: recorded as source companion. Or
# PBS_MASTER_KEY_FILE, a copy rebuilt from the paper: recorded as paper, whatever else is set.
PBS_MASTER_SHELL = umask 077; \
	if [ -n "$(PBS_RECOVERY_FILE)" ]; then \
	  command -v age >/dev/null || { echo "Install age first" >&2; exit 1; }; \
	  identity="$${DOKU_SECRETS_AGE_IDENTITY:-$${AGE_IDENTITY_FILE:-}}"; \
	  test -n "$$identity" || { echo "Set DOKU_SECRETS_AGE_IDENTITY or AGE_IDENTITY_FILE to the age identity file of the recovery bundle" >&2; exit 1; }; \
	  dir="$$(mktemp -d "$${XDG_RUNTIME_DIR:-$${TMPDIR:-/tmp}}/pbs-master-XXXXXX")"; \
	  trap 'rm -rf "$$dir"; rm -f "$${key:-}"' EXIT; trap 'exit 130' INT TERM HUP; \
	  age -d -i "$$identity" "$(PBS_RECOVERY_FILE)" | tar -xf - -C "$$dir" keys/master-private.pem; \
	  export PBS_MASTER_KEY_FILE="$$dir/keys/master-private.pem" PBS_MASTER_SOURCE=companion; \
	else \
	  test -n "$(PBS_MASTER_KEY_FILE)" || { echo "Set PBS_RECOVERY_FILE (the bundle's PBS companion) or PBS_MASTER_KEY_FILE (rebuilt from the paper copy)" >&2; exit 1; }; \
	  export PBS_MASTER_KEY_FILE="$(PBS_MASTER_KEY_FILE)" PBS_MASTER_SOURCE=paper; \
	fi;

.PHONY: pbs-check pbs-secrets pbs-iso pbs-hostkey pbs-configure pbs-keys pbs-key-check pbs-forget-check pbs-key-sweep pbs-recovery-export pbs-capacity \
	pbs-proxmox-plan pbs-proxmox-plan-api pbs-proxmox-apply pbs-restore-test pbs-alert-check pbs-config-backup

# Offline: the files, the helper, the scripts on fakes, the playbook's syntax.
pbs-check:
	$(VENV)/bin/python tests/pbs.py
	$(VENV)/bin/python tests/truenas-vms.py
	$(ANSIBLE) --syntax-check -i ansible/inventories/pbs.yml ansible/playbooks/configure-pbs.yml

# Creates what /pbs does not hold yet (the root password; the root SSH key pair, private half base64); never
# replaces a value, never prints one.
pbs-secrets:
	@test "$(PBS_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing PBS secrets with PBS_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /pbs PBS_ROOT_PASSWORD
	@# /pbs is not empty now (the password): exit 10 from the inner shell means "no key", any other failure is the store's.
	@set -euo pipefail; umask 077; rc=0; \
	scripts/secrets.py run /pbs -- sh -c 'test -n "$${PBS_ROOT_SSH_PUBLIC_KEY:-}" || exit 10' || rc=$$?; \
	if [ "$$rc" -eq 0 ]; then echo "/pbs: the SSH key exists, kept"; \
	elif [ "$$rc" -ne 10 ]; then echo "/pbs could not be read (exit $$rc): nothing created" >&2; exit 1; else \
	  d="$$(mktemp -d)"; trap 'rm -rf "$$d"' EXIT; ssh-keygen -q -t ed25519 -N "" -C "root@pbs.doku-lab.net (homelab-iac)" -f "$$d/key"; \
	  { printf 'PBS_ROOT_SSH_PUBLIC_KEY=%s\n' "$$(cat "$$d/key.pub")"; printf 'PBS_ROOT_SSH_PRIVATE_KEY=%s\n' "$$(base64 -w0 "$$d/key")"; } \
	    | scripts/secrets.py set /pbs >/dev/null; echo "/pbs: SSH key pair created"; fi

# The unattended installation ISO in .local/pbs/ (official ISO checked, answer file rendered, assistant in a container).
#   scripts/secrets.py run /pbs -- make pbs-iso
pbs-iso:
	$(VENV)/bin/python scripts/pbs-iso.py $(if $(PBS_ISO_SOURCE),--source "$(PBS_ISO_SOURCE)")

# Pins the server's SSH host key after the operator compared it with the fingerprint on the VM's console.
pbs-hostkey:
	@set -euo pipefail; key="$$(ssh-keyscan -T 5 -t ed25519 $(PBS_HOST) 2>/dev/null | awk '$$2 == "ssh-ed25519"')"; \
	test -n "$$key" || { echo "no SSH host key from $(PBS_HOST)" >&2; exit 1; }; \
	printf '%s\n' "$$key" | ssh-keygen -lf -; \
	read -r -p "Same fingerprint as on the VM's console in TrueNAS? Type yes to pin it: " answer; test "$$answer" = yes; \
	ssh-keygen -R $(PBS_HOST) >/dev/null 2>&1 || true; printf '%s\n' "$$key" >> "$$HOME/.ssh/known_hosts"; echo "pinned"

#   scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes [PBS_ANSIBLE_ARGS=--check]
# New client token secrets come back in $(PBS_NEW_SECRETS) and go to the store (path /pbs), even when the playbook
# failed after generating them; the file is removed only once they are stored. Without SSO_PBS_CLIENT_SECRET
# (/authentik not loaded, e.g. while recovering the store) the sign-in realm is left alone and root@pam is the way in.
pbs-configure:
	@test "$(PBS_CONFIGURE_APPROVED)" = yes || (echo "Approve the configuration of Proxmox Backup Server with PBS_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${SSO_PBS_CLIENT_SECRET:-}" || echo "warning: SSO_PBS_CLIENT_SECRET is not set (store path /authentik): the sign-in realm is left alone" >&2
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	$(call PBS_WITH_KEY,rc=0; ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i ansible/inventories/pbs.yml --private-key "$$key" ansible/playbooks/configure-pbs.yml --diff $(PBS_ANSIBLE_ARGS) || rc=$$?; \
	  if [ -s "$(PBS_NEW_SECRETS)" ]; then \
	    scripts/secrets.py set /pbs < "$(PBS_NEW_SECRETS)" >/dev/null || { echo "the new token secrets could not be stored: they stay in $(PBS_NEW_SECRETS); store them with scripts/secrets.py set /pbs" >&2; exit 1; }; \
	    rm -f "$(PBS_NEW_SECRETS)"; echo "new token secrets stored under /pbs"; fi; exit $$rc)

# The client's encryption key and, once, the master key pair (scripts/pbs-keys.py, proxmox-backup-client in the pinned
# container; asks for the master passphrase). The key and the master public key go to /pbs; the master private key and
# its paper copy stay in .local/pbs/keys/ for pbs-recovery-export and the printer. Never replaces a key.
#   scripts/secrets.py run /pbs -- make pbs-keys PBS_KEYS_APPROVED=yes
pbs-keys:
	@test "$(PBS_KEYS_APPROVED)" = yes || (echo "Approve the creation of the missing PBS encryption keys with PBS_KEYS_APPROVED=yes" >&2; exit 1)
	@set -euo pipefail; umask 077; $(VENV)/bin/python scripts/pbs-keys.py create; \
	if [ -s .local/pbs/new-keys.env ]; then \
	  scripts/secrets.py set /pbs < .local/pbs/new-keys.env >/dev/null || { echo "the new keys could not be stored: they stay in .local/pbs/new-keys.env; store them with scripts/secrets.py set /pbs" >&2; exit 1; }; \
	  rm -f .local/pbs/new-keys.env; echo "new keys stored under /pbs"; fi

# Decrypts the restore test's newest backup's key with a recovery copy of the master key (PBS_MASTER_SHELL above),
# compares it with both storages' (fingerprint) and with the copy in the environment (key bytes): PBS_KEY_COPY=phase
# with the store phase selected, bundle with the store recovery selected (.local/secret-store; refused otherwise).
# Records the result for pbs-proxmox-apply. Reads only (pvesh get on pve-management, a restore from PBS).
#   scripts/secrets.py run /pbs -- make pbs-key-check PBS_KEY_COPY=phase PBS_RECOVERY_FILE=.local/recovery/pbs-recovery-….tar.age
#   scripts/secrets.py run /pbs -- make pbs-key-check PBS_KEY_COPY=phase PBS_MASTER_KEY_FILE=/media/usb/master-private.pem  (paper)
pbs-key-check:
	@[[ "$(PBS_KEY_COPY)" =~ ^(phase|bundle)$$ ]] || { echo "PBS_KEY_COPY is phase or bundle: which copy of the key the environment holds" >&2; exit 1; }
	@set -euo pipefail; $(PBS_MASTER_SHELL) \
	$(VENV)/bin/python scripts/pbs-keys.py check --copy "$(PBS_KEY_COPY)" --master-key "$$PBS_MASTER_KEY_FILE" --master-source "$$PBS_MASTER_SOURCE" \
	  $(if $(PBS_KEY_FROM),--from-storage "$(PBS_KEY_FROM)")

# The cluster's token cannot remove a backup: PBS must answer 403 to `snapshot forget` of the restore test's newest
# snapshot (scripts/pbs-keys.py forget-check, in the pinned container; pvesh get on pve-management, nothing as root).
#   scripts/secrets.py run /pbs -- make pbs-forget-check
pbs-forget-check:
	$(VENV)/bin/python scripts/pbs-keys.py forget-check

# Removes working directories with key material that a killed pbs-keys run left (its process gone).
pbs-key-sweep:
	$(VENV)/bin/python scripts/pbs-keys.py sweep

# The recovery bundle's PBS companion (ADR-024): the master key pair (private half passphrase-protected) and the newest
# configuration archive of pbs-config-backup, encrypted to the bundle's age recipients, next to the bundle. The
# encryption key and the other /pbs values are in the bundle itself (/pbs is a bootstrap path). Never in Git.
PBS_RECOVERY_DIR ?= .local/recovery
pbs-recovery-export:
	@command -v age >/dev/null || (echo "Install age first" >&2; exit 1)
	@test -f "$(AGE_RECIPIENTS_FILE)" || (echo "Set AGE_RECIPIENTS_FILE to the public age recipients file" >&2; exit 1)
	@set -euo pipefail; umask 077; test -f .local/pbs/keys/master-private.pem || { echo "no .local/pbs/keys/master-private.pem (make pbs-keys)" >&2; exit 1; }; \
	config="$$(ls -1t .local/pbs/config-*.tar.gz 2>/dev/null | head -n 1)"; test -n "$$config" || { echo "no configuration archive (make pbs-config-backup)" >&2; exit 1; }; \
	mkdir -p "$(PBS_RECOVERY_DIR)"; out="$(PBS_RECOVERY_DIR)/pbs-recovery-$$(date -u +%Y%m%dT%H%M%SZ).tar.age"; \
	tar -cf - -C .local/pbs keys/master-private.pem keys/master-public.pem "$$(basename "$$config")" | age -R "$(AGE_RECIPIENTS_FILE)" -o "$$out"; \
	sha256sum "$$out"; rm -f .local/pbs/config-*.tar.gz; \
	echo "configuration archives removed from .local/pbs (they are in the companion now)"; \
	echo "copy it off this machine with the bundle; print .local/pbs/keys/master-paperkey.txt (guide step 8), then delete it"

# The API endpoint of the read-only targets: store path /pve-management holds PROXMOX_VE_API_TOKEN but no endpoint, so
# pve-management's (MGMT_ENDPOINT) unless PROXMOX_VE_ENDPOINT is in the environment.
PBS_API_ENV = PROXMOX_VE_ENDPOINT="$${PROXMOX_VE_ENDPOINT:-$(MGMT_ENDPOINT)}"

# Read-only: the guests' allocated and used disk per node and per job, a first-backup estimate and the retention
# arithmetic against the datastore (automation token, VM.Audit; PBS_CAPACITY_SSH=<node> reads with pvesh as root
# instead). PBS_CAPACITY_JSON=<file> recomputes from a saved `--json` measurement without reading the cluster (keep it
# in .local/: it names guests and the sizes of some); PBS_CAPACITY_ARGS for the rest (--prune keep-daily=7,keep-weekly=3, --json, …).
#   scripts/secrets.py run /pve-management -- make pbs-capacity PBS_CAPACITY_ARGS=--json > .local/pbs/capacity.json
#   make pbs-capacity PBS_CAPACITY_JSON=.local/pbs/capacity.json PBS_CAPACITY_ARGS="--prune keep-daily=7,keep-weekly=2"
pbs-capacity:
	@$(PBS_API_ENV) $(VENV)/bin/python scripts/pbs-capacity.py $(if $(PBS_CAPACITY_SSH),--ssh "$(PBS_CAPACITY_SSH)") \
	  $(if $(PBS_CAPACITY_JSON),--from-json "$(PBS_CAPACITY_JSON)") $(PBS_CAPACITY_ARGS)

#   scripts/secrets.py run /pbs -- make pbs-proxmox-plan
pbs-proxmox-plan:
	$(call PBS_WITH_KEY,rc=0; PBS_PROXMOX_JOBS="$(PBS_PROXMOX_JOBS)" $(VENV)/bin/python scripts/pbs-proxmox.py plan || rc=$$?; test $$rc -eq 0 -o $$rc -eq 2)

# The same comparison with the automation token, nothing as root: needs Sys.Audit on / and Datastore.Audit on
# /storage/pbs and /storage/pbs-restore-test (it says which are missing).
#   scripts/secrets.py run /pve-management /pbs -- make pbs-proxmox-plan-api
pbs-proxmox-plan-api:
	@rc=0; $(PBS_API_ENV) $(VENV)/bin/python scripts/pbs-proxmox.py plan --api || rc=$$?; test $$rc -eq 0 -o $$rc -eq 2

# The lead's controlled operation (ADR-024): as root on pve-management over the existing SSH access, pvesm add/set
# (storages) and pvesh create/set /cluster/backup (jobs), nothing else. Encrypted, jobs wait for the key's recovery
# record. A job is created only with PBS_PROXMOX_JOBS=create; PBS_PROXMOX_JOBS=hold holds every job change of the run
# (the storages alone, for a first backup and restore); with neither, a job to create makes apply refuse.
#   scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes [PBS_PROXMOX_SET_PASSWORD=yes] [PBS_PROXMOX_JOBS=hold|create]
# PBS_PROXMOX_SET_PASSWORD=yes rewrites the token secret on both storages (after pbs-configure replaced the token).
# Values pbs-configure or pbs-keys could not store yet ($(PBS_NEW_SECRETS)) are newer than the store's: the script
# uses them, read as data.
pbs-proxmox-apply:
	@test "$(PBS_PROXMOX_APPROVED)" = yes || (echo "Read 'make pbs-proxmox-plan' first, then approve with PBS_PROXMOX_APPROVED=yes" >&2; exit 1)
	$(call PBS_WITH_KEY,env PBS_PROXMOX_APPROVED=yes PBS_PROXMOX_SET_PASSWORD="$(PBS_PROXMOX_SET_PASSWORD)" PBS_PROXMOX_JOBS="$(PBS_PROXMOX_JOBS)" $(VENV)/bin/python scripts/pbs-proxmox.py apply)

# Backs up a running disposable VM (make disposable-vm-up), verifies, recovers the key from that backup with the master
# key's recovery copy and restores through a temporary storage holding only that key (encrypted storage), as VMID 999
# on pve-lab, boots it, checks a marker, removes the copy and the temporary storage. Prints the JSON result.
#   scripts/secrets.py run /pbs -- make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=901 \
#     PBS_RECOVERY_FILE=.local/recovery/pbs-recovery-….tar.age   (or PBS_MASTER_KEY_FILE=<rebuilt from the paper copy>)
# Unencrypted storage (#1040): neither is needed, the copy is restored from the storage itself; given neither, the
# script refuses an encrypted storage (it asks for the master key's recovery copy).
pbs-restore-test:
	@test "$(PBS_RESTORE_TEST_APPROVED)" = yes || (echo "Approve the restore test (a copy of a disposable VM on pve-lab, removed afterwards) with PBS_RESTORE_TEST_APPROVED=yes" >&2; exit 1)
	@[[ "$(PBS_RESTORE_SOURCE)" =~ ^90[1-4]$$ ]] || { echo "PBS_RESTORE_SOURCE is the VMID of a running disposable VM, 901-904 (make disposable-vm-list)" >&2; exit 1; }
	$(call PBS_WITH_KEY,$(if $(PBS_RECOVERY_FILE)$(PBS_MASTER_KEY_FILE),$(PBS_MASTER_SHELL)) $(VENV)/bin/python scripts/pbs-restore-test.py --source $(PBS_RESTORE_SOURCE))

# Induced failures for the alert path (guide step 12, scripts/pbs-alert-check.py): a backup of a disposable VM locked
# on purpose fails (ProxmoxBackupFailed from pve-lab's journal through Loki's ruler), then the lock is removed and
# checked (a VM that already has a lock, or is not the disposable slot, is refused; a failed unlock prints the manual
# command and exits 3; a slot leased by another run is refused: the lease list comes from disposable-vm.py list with
# /netbox); and a test alert named like the datastore one, posted to Alertmanager on its own VM over SSH,
# proves the route to Discord. Root on pve-lab: pvesh get, qm set --lock backup, vzdump, qm unlock.
#   make pbs-alert-check PBS_ALERT_CHECK_APPROVED=yes PBS_RESTORE_SOURCE=901
# The VM's SSH login: a test alert is posted there, from the network Alertmanager only answers reads (#503).
PBS_ALERTMANAGER := debian@192.168.0.55
pbs-alert-check:
	@test "$(PBS_ALERT_CHECK_APPROVED)" = yes || (echo "Approve the induced failures (a locked disposable VM's backup, a test alert) with PBS_ALERT_CHECK_APPROVED=yes" >&2; exit 1)
	@[[ "$(PBS_RESTORE_SOURCE)" =~ ^90[1-4]$$ ]] || { echo "PBS_RESTORE_SOURCE is the VMID of a disposable VM on pve-lab, 901-904" >&2; exit 1; }
	@set -euo pipefail; listing="$$(mktemp)"; trap 'rm -f "$$listing"' EXIT; \
	$(DOKU_SECRETS) run /netbox -- $(DISPOSABLE_VM) list > "$$listing"; \
	$(VENV)/bin/python scripts/pbs-alert-check.py --source $(PBS_RESTORE_SOURCE) --alertmanager "$(PBS_ALERTMANAGER)" --leases "$$listing"

# Read-only: a copy of the server's configuration (/etc/proxmox-backup, secrets included) in .local/pbs/, for the
# recovery bundle's companion copy; older copies are removed (only the newest is kept; pbs-recovery-export removes it
# once it is in the companion). Nothing on the server changes.
#   scripts/secrets.py run /pbs -- make pbs-config-backup
pbs-config-backup:
	$(call PBS_WITH_KEY,mkdir -p .local/pbs; out=".local/pbs/config-$$(date -u +%Y%m%dT%H%M%SZ).tar.gz"; ssh -o BatchMode=yes -i "$$key" -o IdentitiesOnly=yes root@$(PBS_HOST) tar czf - -C / etc/proxmox-backup > "$$out"; sha256sum "$$out"; \
	  for old in .local/pbs/config-*.tar.gz; do [ "$$old" = "$$out" ] || rm -f "$$old"; done)

# ─────────────────────────────────────────────
# Proxmox VE automated installation (#1107)
# ─────────────────────────────────────────────

.PHONY: proxmox-install-live-discovery proxmox-install-validate-install proxmox-install-validate-single-stick \
	proxmox-install-validate-storage-protection proxmox-install-validate-single-media \
	proxmox-install-check proxmox-install-observe \
	proxmox-install-check-observation proxmox-install-check-input proxmox-install-plan proxmox-install-iso \
	proxmox-install-envelope proxmox-install-onsite-stick

# Proxmox VE automated installation (#1107; docs/guides/proxmox-ve-automated-installation.md). Offline: the package
# tools/doku_proxmox_bootstrap and the site's settings, wrapper and targets; the provisioning chain (#1152,
# docs/guides/provisioning-data-contracts.md).
proxmox-install-check:
	$(VENV)/bin/python tests/proxmox-install.py
	$(VENV)/bin/python tests/proxmox-install-validate.py
	$(VENV)/bin/python tests/provisioning-chain.py
	$(VENV)/bin/python tests/proxmox-install-onsite.py

# The hardware observation of a running system (the package's collector over root SSH: reads only; the login leaves the
# host's own journal and login records) into .local/proxmox-install/<device>/observation.json, with its summary (disks,
# identities, signatures, cards, whether it can be planned on) and the identity's end to compare with the label.
proxmox-install-observe:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	@test -n "$(PROXMOX_HOST)" || { echo "Set PROXMOX_HOST=<the running system's address>" >&2; exit 1; }
	$(VENV)/bin/python scripts/proxmox-install.py observe "$(PROXMOX_DEVICE)" --host "$(PROXMOX_HOST)"

# The device's observation checked and summarised (also one copied from a live system's stick).
proxmox-install-check-observation:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	$(VENV)/bin/python scripts/proxmox-install.py check-observation "$(PROXMOX_DEVICE)"

# The device's deployment input (.local/proxmox-install/<device>/deployment-input.json) checked; reads no secret.
proxmox-install-check-input:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	$(VENV)/bin/python scripts/proxmox-install.py check-input "$(PROXMOX_DEVICE)"

# The installation plan and its digest (plan.txt, plan.json); writes only the device's directory. The root password
# comes from the input's Phase reference:
#   scripts/secrets.py run <the input's secret path> -- make proxmox-install-plan PROXMOX_DEVICE=<device>
proxmox-install-plan:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	$(VENV)/bin/python scripts/proxmox-install.py plan "$(PROXMOX_DEVICE)"

# The installer ISO for the authorized plan (PROXMOX_PLAN_DIGEST: the digest the operator authorized on the decision
# work package; refused unless it is the digest of the saved plan and of the plan the inputs give now) and its sanitized
# manifest; the assistant runs in its pinned container. PROXMOX_ISO_DOWNLOAD=yes fetches the official ISO when missing.
#   scripts/secrets.py run <the input's secret path> -- make proxmox-install-iso PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<digest>
proxmox-install-iso:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	@test -n "$(PROXMOX_PLAN_DIGEST)" || { echo "Set PROXMOX_PLAN_DIGEST=<the plan digest the operator authorized>" >&2; exit 1; }
	$(VENV)/bin/python scripts/proxmox-install.py iso "$(PROXMOX_DEVICE)" --authorized-digest "$(PROXMOX_PLAN_DIGEST)" $(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)),--download)

# The authorization envelope for the console on the machine (#1235; private, .local/ only), behind the ISO's gate
# (PROXMOX_PLAN_DIGEST). PROXMOX_DECISION: where the operator's decision is recorded; PROXMOX_VALID_HOURS (default 24);
# PROXMOX_CANDIDATES: more candidate disks, each ID=FP,FP; PROXMOX_CARDS: more cards for the management address. An
# envelope that opens more than the plan prints MAY BE ERASED (or MAY CARRY THE MANAGEMENT ADDRESS) per choice and its
# digest, and writes nothing usable; PROXMOX_ENVELOPE_DIGEST, the digest the operator authorized, writes it. Only the
# operator gives either digest, at the terminal or on the decision work package.
#   scripts/secrets.py run <the input's secret path> -- make proxmox-install-envelope PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<digest> PROXMOX_DECISION='<work package and comment>' [PROXMOX_ENVELOPE_DIGEST=<digest>]
proxmox-install-envelope:
	@test -n "$(PROXMOX_DEVICE)" || { echo "Set PROXMOX_DEVICE=<the NetBox device name>" >&2; exit 1; }
	@test -n "$(PROXMOX_PLAN_DIGEST)" || { echo "Set PROXMOX_PLAN_DIGEST=<the plan digest the operator authorized>" >&2; exit 1; }
	@test -n "$(PROXMOX_DECISION)" || { echo "Set PROXMOX_DECISION=<where the operator's decision is recorded>" >&2; exit 1; }
	$(VENV)/bin/python scripts/proxmox-install.py envelope "$(PROXMOX_DEVICE)" --authorized-digest "$(PROXMOX_PLAN_DIGEST)" --decision "$(PROXMOX_DECISION)" --valid-hours "$(or $(PROXMOX_VALID_HOURS),24)" $(foreach c,$(PROXMOX_CANDIDATES),--candidate "$(c)") $(foreach m,$(PROXMOX_CARDS),--card "$(m)") $(if $(PROXMOX_ENVELOPE_DIGEST),--authorized-envelope-digest "$(PROXMOX_ENVELOPE_DIGEST)")

# The on-site stick for named hosts (#1236, on-site selection; scripts/proxmox-install-onsite.py): each host's intent
# from the repository and NetBox (read-only token), no hardware identity; the first run prints each host's on-site
# authorization (MAY BE ERASED: the one disk chosen on its console) and its digest and writes nothing usable; once the
# operator has authorized every digest, PROXMOX_ONSITE_DIGESTS='<device>=<digest> ...' makes the bundles (each crypt
# under the secret store's runner for /hosts/<device>) and one stick image in .local/proxmox-install/onsite/ (0600).
# PROXMOX_VALID_HOURS: 1 to 72, default 24. PROXMOX_COUNTRY, PROXMOX_TIMEZONE, PROXMOX_KEYBOARD: the installer's. One
# stick per set of machines; it erases nothing until the host name is typed on the machine's console.
#   make proxmox-install-onsite-stick PROXMOX_DEVICES="pve-k3s-01 pve-k3s-02 pve-k3s-03" PROXMOX_DECISION='<work package and comment>' PROXMOX_COUNTRY=.. PROXMOX_TIMEZONE=.. PROXMOX_KEYBOARD=.. [PROXMOX_ONSITE_DIGESTS='pve-k3s-01=<d> pve-k3s-02=<d> pve-k3s-03=<d>']
proxmox-install-onsite-stick:
	@test -n "$(PROXMOX_DEVICES)" || { echo "Set PROXMOX_DEVICES to the NetBox device names, separated by spaces" >&2; exit 1; }
	@test -n "$(PROXMOX_DECISION)" || { echo "Set PROXMOX_DECISION=<where the operator's decision is recorded>" >&2; exit 1; }
	@test -n "$(PROXMOX_COUNTRY)" && test -n "$(PROXMOX_TIMEZONE)" && test -n "$(PROXMOX_KEYBOARD)" || { echo "Set PROXMOX_COUNTRY, PROXMOX_TIMEZONE and PROXMOX_KEYBOARD (the installer's)" >&2; exit 1; }
	$(DOKU_SECRETS) run /netbox -- $(VENV)/bin/python scripts/proxmox-install-onsite.py $(PROXMOX_DEVICES) --decision "$(PROXMOX_DECISION)" --valid-hours "$(or $(PROXMOX_VALID_HOURS),24)" --country "$(PROXMOX_COUNTRY)" --timezone "$(PROXMOX_TIMEZONE)" --keyboard "$(PROXMOX_KEYBOARD)" $(foreach d,$(PROXMOX_ONSITE_DIGESTS),--authorized "$(d)")$(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)), --download)

# #1107 step 3, the live-stick discovery route on a disposable VM (comment 4769; scripts/proxmox-install-validate.py):
# a live-discovery slot of pve-lab boots the pinned Debian live image with a disk prepared as an old Proxmox VE disk
# and a stick carrying the collector; the old disk's SHA-256, read through the host with the VM stopped, must not
# change. The host is reached over root SSH as scripts/pin-guest-hostkey.sh reaches it; it downloads the image to
# media (checking its SHA-256) and the run removes it if it put it there. PROXMOX_EXTRA_PARAMETERS: kernel parameters
# to add (plain words); DISPOSABLE_KEEP_ON_FAILURE=yes keeps the VM and the image after a failure.
PROXMOX_EXTRA_PARAMETERS ?=
export PROXMOX_EXTRA_PARAMETERS
proxmox-install-live-discovery:
	@test "$(PROXMOX_VALIDATION_APPROVED)" = yes || (echo "A live-discovery run on a disposable VM of pve-lab needs PROXMOX_VALIDATION_APPROVED=yes" >&2; exit 1)
	@[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "Set DISPOSABLE_OWNER to who the run is for (letters, digits, . _ @ -, at most 64)" >&2; exit 1; }
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py live-discovery --owner "$$DISPOSABLE_OWNER" --extra-parameters "$$PROXMOX_EXTRA_PARAMETERS"$(if $(filter yes,$(DISPOSABLE_KEEP_ON_FAILURE)), --keep-on-failure)

# #1107 step 3, the installation proven on a disposable VM (comment 4727, decisions in 4779;
# scripts/proxmox-install-validate.py install): an installer slot of pve-lab, its real observation, the generator's
# stages (a throw-away root password in the process only), two negative installers that must write nothing, then the
# installation, its first boot, the installed system read with it off and checked over SSH with its pinned key. The
# generated installers go on pve-lab's `local` only and are removed at every end. Needs docker or podman (the assistant)
# and the official ISO in .local/proxmox-install/iso/ (PROXMOX_ISO_DOWNLOAD=yes fetches it). About an hour.
proxmox-install-validate-install:
	@test "$(PROXMOX_VALIDATION_APPROVED)" = yes || (echo "An installation run on a disposable VM of pve-lab needs PROXMOX_VALIDATION_APPROVED=yes" >&2; exit 1)
	@[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "Set DISPOSABLE_OWNER to who the run is for (letters, digits, . _ @ -, at most 64)" >&2; exit 1; }
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py install --owner "$$DISPOSABLE_OWNER"$(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)), --download)$(if $(filter yes,$(DISPOSABLE_KEEP_ON_FAILURE)), --keep-on-failure)

# The single stick proven on a disposable VM of pve-lab (#1236 increment 1; scripts/proxmox-install-validate.py
# single-stick): a `single-stick` slot (8 GiB), the stick images built here (the release, the CLI's stick with the run's
# plan, two controls without an answer), each attached as a USB disk by one fixed QEMU `args` line, the controls (a) to
# (d) on its console; the images on pve-lab's `local` one at a time, the `args` and the images removed at every end and
# the leftovers read after the destroy. Needs docker or podman, the cached official ISO and live image
# (PROXMOX_ISO_DOWNLOAD=yes fetches them). The stick images hold an answer: never published, removed at every end.
proxmox-install-validate-single-stick:
	@test "$(PROXMOX_VALIDATION_APPROVED)" = yes || (echo "A single-stick run on a disposable VM of pve-lab needs PROXMOX_VALIDATION_APPROVED=yes" >&2; exit 1)
	@[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "Set DISPOSABLE_OWNER to who the run is for (letters, digits, . _ @ -, at most 64)" >&2; exit 1; }
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py single-stick --owner "$$DISPOSABLE_OWNER"$(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)), --download)$(if $(filter yes,$(DISPOSABLE_KEEP_ON_FAILURE)), --keep-on-failure)

# The storage-protection cases on a disposable VM of pve-lab (#1236 increment 2; scripts/proxmox-install-validate.py
# storage-protection): one group of cases per run (PROXMOX_PROTECTION_GROUP: refusals, mirror, rpool-beside-ext4,
# pve-beside-zfs, nvme), one `storage-protection` VM (8 GiB) at a time; the foreign metadata made from its Debian
# system, the refusals at the input stage, the installations from the single stick, every other disk compared and its
# metadata listed before and after. The nvme group attaches two sparse NVMe images by fixed QEMU `args`, removed at
# every end. As the single-stick run: docker or podman, the cached ISO and live image, nothing of the sticks kept.
proxmox-install-validate-storage-protection:
	@test "$(PROXMOX_VALIDATION_APPROVED)" = yes || (echo "A storage-protection run on a disposable VM of pve-lab needs PROXMOX_VALIDATION_APPROVED=yes" >&2; exit 1)
	@[[ "$(PROXMOX_PROTECTION_GROUP)" =~ ^(refusals|mirror|rpool-beside-ext4|pve-beside-zfs|nvme)$$ ]] || { echo "Set PROXMOX_PROTECTION_GROUP to refusals, mirror, rpool-beside-ext4, pve-beside-zfs or nvme" >&2; exit 1; }
	@[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "Set DISPOSABLE_OWNER to who the run is for (letters, digits, . _ @ -, at most 64)" >&2; exit 1; }
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py storage-protection --group "$(PROXMOX_PROTECTION_GROUP)" --owner "$$DISPOSABLE_OWNER"$(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)), --download)$(if $(filter yes,$(DISPOSABLE_KEEP_ON_FAILURE)), --keep-on-failure)

# The single-media run on a disposable VM of pve-lab (#1236 increment 3; scripts/proxmox-install-validate.py
# single-media): the twelve points of #1236 on one `storage-protection` VM with one reusable stick, the console driven
# over the serial port as an operator would (PROXMOX_MEDIA_GROUP: ext4, the target changed among the envelope's
# candidates; mirror, the two-disk ZFS whose set the envelope fixes; onsite, an on-site selection's bundle, the target
# holding an existing installation chosen on the console, nothing preselected); the kept disks first, and for ext4 and
# mirror the refusals of a stale plan and an expired envelope. Same gates as the storage-protection runs.
proxmox-install-validate-single-media:
	@test "$(PROXMOX_VALIDATION_APPROVED)" = yes || (echo "A single-media run on a disposable VM of pve-lab needs PROXMOX_VALIDATION_APPROVED=yes" >&2; exit 1)
	@[[ "$(PROXMOX_MEDIA_GROUP)" =~ ^(ext4|mirror|onsite)$$ ]] || { echo "Set PROXMOX_MEDIA_GROUP to ext4, mirror or onsite" >&2; exit 1; }
	@[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]] || { echo "Set DISPOSABLE_OWNER to who the run is for (letters, digits, . _ @ -, at most 64)" >&2; exit 1; }
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py single-media --group "$(PROXMOX_MEDIA_GROUP)" --owner "$$DISPOSABLE_OWNER"$(if $(filter yes,$(PROXMOX_ISO_DOWNLOAD)), --download)$(if $(filter yes,$(DISPOSABLE_KEEP_ON_FAILURE)), --keep-on-failure)

# ─────────────────────────────────────────────
# Media services (TASK-036): one container per service, parked on pve-core (#1101), outside k3s (operator's choice): Jellyfin,
# Seerr, Radarr, Sonarr and Prowlarr; qBittorrent is the NAS's own. Databases on the shared PostgreSQL where the
# application supports it; Jellyfin reads the NAS's library, Radarr and Sonarr file
# into three of its directories and read the finished downloads; a test area on the node's own disk.
# Same gates as the other workstation roots. Guide: docs/guides/media-stack.md.
# ─────────────────────────────────────────────

MEDIA_DIR := terraform/stacks/media
MEDIA_PLAN := media.tfplan
# The node prepared for the media containers by scripts/pve-media-mounts.sh (the NAS mounts, the graphics device):
# none while the stack is parked on pve-core (#1101), whose guest pool holds the stopped containers but which has
# neither. Un-parking (guides/media-stack.md) sets it with the node the operator chooses.
MEDIA_NODE_ADDRESS :=
MEDIA_NAS := 192.168.0.13
MEDIA_QBIT_URL := http://192.168.0.13:8080
# Generated once, never printed: the applications' own administrator, their API keys, their database passwords.
MEDIA_SECRET_INPUTS := MEDIA_ADMIN_PASSWORD RADARR_API_KEY SONARR_API_KEY PROWLARR_API_KEY SEERR_API_KEY
MEDIA_DATABASES := SEERR RADARR SONARR PROWLARR
MEDIA_BACKUP_DIR ?= .local/media-backups
# Where the library's Movies, Series and Animes arrive in Radarr and Sonarr (scripts/pve-media-mounts.sh), the
# recycling bin outside the library (the test area), and the edge proxies in front of Jellyfin (infra-edge-01 and
# -02, terraform/stacks/edge).
MEDIA_LIBRARY := /media/library
MEDIA_RECYCLE_BIN := /data/media/recycle
MEDIA_EDGE_PROXIES := 192.168.0.72,192.168.0.73
MEDIA_HOSTS = $(TOFU) -chdir=$(MEDIA_DIR) output -json ansible_inventory | jq -r '.all.children.media.hosts | to_entries[] | "\(.key) \(.value.vm_id) \(.value.ansible_host)"'

.PHONY: media-check media-plan media-apply media-state-drop media-hostkeys media-mounts media-secrets media-configure media-connect media-status media-backup

# Offline only: no credentials, no backend, mocked provider.
media-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/media"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(MEDIA_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(MEDIA_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(MEDIA_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(MEDIA_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-media.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/media.py

media-plan:
	@test "$(MEDIA_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(MEDIA_DIR)/terraform.tfvars, then set MEDIA_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(MEDIA_DIR)/terraform.tfvars" || (echo "Create the private $(MEDIA_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(MEDIA_DIR)/terraform.tfstate" || test "$(MEDIA_NEW_STATE)" = yes || (echo "No $(MEDIA_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (MEDIA_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(MEDIA_DIR)/$(MEDIA_PLAN)" || mv -f "$(MEDIA_DIR)/$(MEDIA_PLAN)" "$(MEDIA_DIR)/media.previous.tfplan"
	$(TOFU) -chdir=$(MEDIA_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(MEDIA_DIR) plan -input=false$(call CONTAINER_PLAN_OPTIONS,MEDIA) -out=$(MEDIA_PLAN))
	@$(TOFU) -chdir=$(MEDIA_DIR) show -json $(MEDIA_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - $(call CONTAINER_POLICY,MEDIA) || { rm -f "$(MEDIA_DIR)/$(MEDIA_PLAN)"; exit 1; }
	$(call NETBOX_ALLOCATION,media,$(MEDIA_PLAN))
	@shasum -a 256 "$(MEDIA_DIR)/$(MEDIA_PLAN)"

# Mutates the doku-lab cluster (the parked media containers on pve-core): only with explicit approval of the exact saved plan.
media-apply:
	@test "$(MEDIA_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: MEDIA_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,MEDIA_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,MEDIA_PLAN_SHA256)' '$(MEDIA_DIR)/$(MEDIA_PLAN)' | shasum -a 256 -c
	@$(TOFU) -chdir=$(MEDIA_DIR) show -json $(MEDIA_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - $(call CONTAINER_POLICY,MEDIA)
	$(call MGMT_RUN,$(TOFU) -chdir=$(MEDIA_DIR) apply -input=false $(MEDIA_PLAN))
	@mv -f "$(MEDIA_DIR)/$(MEDIA_PLAN)" "$(MEDIA_DIR)/media.applied.tfplan"
	@chmod 0600 "$(MEDIA_DIR)/terraform.tfstate"
	@echo "State updated locally: $(MEDIA_DIR)/terraform.tfstate (this workstation only, never in Git)"

# The state entries that name a node gone from the cluster (the six parked containers on pve-infra, #1115): a dry run,
# or with MEDIA_STATE_DROP_APPROVED=yes and MEDIA_STATE_DROP_COUNT the drop (the operator's decision, #1118).
media-state-drop:
	$(call CONTAINER_STATE_DROP,MEDIA)

media-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(MEDIA_DIR),.all.children.media.hosts)

# What only root on the node may give the containers: the NAS's Plex library (read-only for Jellyfin; Movies
# read-write in Radarr, Series and Animes read-write in Sonarr), the finished downloads (read-only in Radarr and
# Sonarr at /downloads/complete), the test area with the recycling bin, and the node's graphics device for
# Jellyfin. Refuses when a share is not in the mode its table says. Idempotent; a container restarts only when its
# mounts change. Run after the first media-configure (it needs Jellyfin's groups) and before media-connect.
media-mounts:
	@test "$(MEDIA_MOUNTS_APPROVED)" = yes || (echo "Approve the mounts and the graphics device of the media containers with MEDIA_MOUNTS_APPROVED=yes" >&2; exit 1)
	@test -n "$(MEDIA_NODE_ADDRESS)" || (echo "media-mounts: no node is prepared for the media stack (MEDIA_NODE_ADDRESS is empty): it is parked (#1101). Un-parking: docs/guides/media-stack.md" >&2; exit 1)
	@parked="$$($(TOFU) -chdir=$(MEDIA_DIR) output -json parked 2>/dev/null || true)"; test "$$parked" = false || (echo "media-mounts: the media root does not say it is un-parked (output parked: $${parked:-none}): refused. Un-parking: docs/guides/media-stack.md" >&2; exit 1)
	@set -euo pipefail; id() { $(TOFU) -chdir=$(MEDIA_DIR) output -json ansible_inventory | jq -r ".all.children.media.hosts.$$1.vm_id"; }; \
	ssh -o BatchMode=yes root@$(MEDIA_NODE_ADDRESS) bash -s -- $(MEDIA_NAS) "$$(id jellyfin)" "$$(id radarr)" "$$(id sonarr)" < scripts/pve-media-mounts.sh

# Generates the values the store does not hold yet (never replaces one, never prints one).
media-secrets:
	@test "$(MEDIA_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing media secrets with MEDIA_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql $(foreach d,$(MEDIA_DATABASES),PG_APP_$(d)_PASSWORD)
	scripts/ensure-secrets.py /media $(MEDIA_SECRET_INPUTS)

# Installs each service in its container (Jellyfin from its repository, Radarr, Sonarr, Prowlarr and FlareSolverr
# from their release archives, Seerr built from its tagged source) with its firewall. Credentials come from the environment:
#   scripts/secrets.py run /media /postgresql -- make media-configure MEDIA_CONFIGURE_APPROVED=yes
# MEDIA_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check or --limit radarr.
media-configure:
	@test "$(MEDIA_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the media containers with MEDIA_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@for v in $(MEDIA_SECRET_INPUTS) $(foreach d,$(MEDIA_DATABASES),PG_APP_$(d)_PASSWORD); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /media and /postgresql; make media-secrets creates what is missing)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/media-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(MEDIA_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-media.yml --diff $(MEDIA_ANSIBLE_ARGS)

# Connects the applications to each other through their own APIs (scripts/media-connect.py): administrators,
# the library's folders and the settings that protect its files, the NAS's qBittorrent as download client,
# Jellyfin's libraries, hardware transcoding and known proxies, Seerr with Jellyfin, Radarr and
# Sonarr, FlareSolverr as Prowlarr's indexer proxy with its tag (#800). Writes only what is missing; adds or edits
# no indexer and adds no title. MEDIA_CONNECT_PLAN=yes instead of the approval: reads only and prints what the
# proxy step would write (its tag and proxy). The NAS's qBittorrent sign-in is read from the store path /homepage:
#   scripts/secrets.py run /media /homepage -- make media-connect MEDIA_CONNECT_APPROVED=yes
media-connect:
	@test "$(MEDIA_CONNECT_APPROVED)" = yes || test "$(MEDIA_CONNECT_PLAN)" = yes || (echo "Approve the connection of the media applications with MEDIA_CONNECT_APPROVED=yes (or MEDIA_CONNECT_PLAN=yes to read only)" >&2; exit 1)
	@for v in $(MEDIA_SECRET_INPUTS) HOMEPAGE_QBIT_USERNAME HOMEPAGE_QBIT_PASSWORD; do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /media and /homepage)" >&2; exit 1; }; done
	@set -euo pipefail; \
	MEDIA_ADDRESSES="$$($(TOFU) -chdir=$(MEDIA_DIR) output -json addresses)" MEDIA_ADMIN_USER=admin \
	RADARR_API_KEY="$${RADARR_API_KEY:0:32}" SONARR_API_KEY="$${SONARR_API_KEY:0:32}" PROWLARR_API_KEY="$${PROWLARR_API_KEY:0:32}" \
	MEDIA_TEST_MOVIES=/data/media/test-movies MEDIA_TEST_SERIES=/data/media/test-series MEDIA_NAS_LIBRARY=/media/plex MEDIA_GPU=yes \
	MEDIA_LIBRARY=$(MEDIA_LIBRARY) MEDIA_RECYCLE_BIN=$(MEDIA_RECYCLE_BIN) MEDIA_EDGE_PROXIES=$(MEDIA_EDGE_PROXIES) \
	MEDIA_NAS_LIBRARIES="$$($(VENV)/bin/python -c 'import json, yaml; print(json.dumps(yaml.safe_load(open("ansible/vars/media.yml"))["media_nas_libraries"]))')" \
	MEDIA_QBIT_URL=$(MEDIA_QBIT_URL) MEDIA_QBIT_USERNAME="$$HOMEPAGE_QBIT_USERNAME" MEDIA_QBIT_PASSWORD="$$HOMEPAGE_QBIT_PASSWORD" \
	MEDIA_URL=https://media.doku-lab.net MEDIA_JELLYFIN_URL=https://jellyfin.doku-lab.net \
	$(VENV)/bin/python scripts/media-connect.py $(if $(filter yes,$(MEDIA_CONNECT_PLAN)),--plan)

# Read-only: each container's service and health answer, its mounts, and the NAS shares on the node.
media-status:
	@$(MEDIA_HOSTS) | scripts/media-status.sh $(MEDIA_NODE_ADDRESS)

# One archive on this workstation (MEDIA_BACKUP_DIR, default .local/media-backups): Jellyfin's databases and
# configuration, and Seerr's settings (the applications' PostgreSQL databases are in the cluster's backups).
media-backup:
	@$(MEDIA_HOSTS) | scripts/media-backup.sh "$(MEDIA_BACKUP_DIR)"

# ─────────────────────────────────────────────
# Argo CD (M009, ADR-011): keeps the applications of services/argocd/apps in sync with the main branch on
# Forgejo. Argo CD itself is installed from the workstation: on a rebuilt cluster it is what deploys the rest.
# ─────────────────────────────────────────────

# renovate: datasource=helm depName=argo-cd registryUrl=https://argoproj.github.io/argo-helm
ARGOCD_CHART_VERSION := 10.18.1
ARGOCD_REPO := https://argoproj.github.io/argo-helm
ARGOCD_HELM_ARGS := argocd argo-cd --repo $(ARGOCD_REPO) --version $(ARGOCD_CHART_VERSION) --namespace argocd -f services/argocd/values.yaml
# Waits until the named application is in sync with Git and healthy.
ARGOCD_WAIT = kubectl --context doku-lab -n argocd wait --timeout=900s --for=jsonpath='{.status.sync.status}'=Synced application/$(1) && kubectl --context doku-lab -n argocd wait --timeout=900s --for=jsonpath='{.status.health.status}'=Healthy application/$(1)

.PHONY: argocd-check argocd-deploy argocd-access argocd-password

# Offline: renders the pinned chart with our values and checks route, project and applications (needs the chart download).
argocd-check:
	$(VENV)/bin/python tests/argocd.py

# Applies only services/argocd/access.yaml (the projects: which repositories and namespaces each may use, and Argo CD's
# route), without upgrading Argo CD: needed before an application that uses a new chart repository or namespace.
argocd-access:
	@test "$(ARGOCD_ACCESS_APPROVED)" = yes || (echo "Approve applying services/argocd/access.yaml with ARGOCD_ACCESS_APPROVED=yes" >&2; exit 1)
	kubectl --context doku-lab apply -f services/argocd/access.yaml

# Argo CD generates its own keys and the first admin password (see argocd-password). The only input is the
# client secret of the single sign-on (ADR-017), written as the Secret `argocd-sso` that oidc.config refers to:
#   scripts/secrets.py run /authentik -- make argocd-deploy ARGOCD_DEPLOY_APPROVED=yes
argocd-deploy:
	@test "$(ARGOCD_DEPLOY_APPROVED)" = yes || (echo "Approve the Argo CD deployment with ARGOCD_DEPLOY_APPROVED=yes" >&2; exit 1)
	@test -n "$${SSO_ARGOCD_CLIENT_SECRET:-}" || { echo "Set SSO_ARGOCD_CLIENT_SECRET in the environment (store path /authentik)" >&2; exit 1; }
	@kubectl --context doku-lab create namespace argocd --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; k="kubectl --context doku-lab -n argocd"; \
	$$k create secret generic argocd-sso --dry-run=client -o yaml --from-env-file=<(printf 'clientSecret=%s\n' "$$SSO_ARGOCD_CLIENT_SECRET") \
	  | kubectl label --local -f - app.kubernetes.io/part-of=argocd -o yaml | $$k apply -f - >/dev/null; echo "secret/argocd-sso applied"
	@# Argo CD runs in doku-high, a class Argo CD's application `scheduling` keeps: on a rebuilt cluster it does not exist
	@# yet, and no pod naming it could start. Created once here, never updated (Argo CD alone changes it afterwards).
	@kubectl --context doku-lab get priorityclass doku-high >/dev/null 2>&1 || kubectl --context doku-lab create -f services/scheduling/priority-classes.yaml
	helm upgrade --install $(ARGOCD_HELM_ARGS) --kube-context doku-lab --wait --timeout 10m
	kubectl --context doku-lab apply -f services/argocd/access.yaml

# Moves the generated admin password into the secret store (path /argocd, never printed) and removes the
# Kubernetes Secret that held it in clear, as the Argo CD documentation asks. Run once after the first deploy.
argocd-password:
	@test "$(ARGOCD_PASSWORD_APPROVED)" = yes || (echo "Approve storing the Argo CD admin password with ARGOCD_PASSWORD_APPROVED=yes" >&2; exit 1)
	@set -euo pipefail; k="kubectl --context doku-lab -n argocd"; \
	$$k get secret argocd-initial-admin-secret >/dev/null 2>&1 || { echo "argocd-initial-admin-secret is gone: the password is already in the secret store (path /argocd)"; exit 0; }; \
	printf 'ARGOCD_ADMIN_PASSWORD=%s\n' "$$($$k get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d)" | scripts/secrets.py set /argocd; \
	$$k delete secret argocd-initial-admin-secret

# ─────────────────────────────────────────────
# Vulnerability-Lookup (#543): CIRCL's vulnerability intelligence, on k3s (services/vulnerability-lookup), our image of
# the release, Kvrocks and Valkey of its own, database "vulnlookup" on the shared PostgreSQL. Kept in sync by Argo CD
# (services/argocd/apps/vulnerability-lookup.yaml). Guide: docs/guides/vulnerability-lookup.md.
# ─────────────────────────────────────────────

VULNLOOKUP_SECRET_INPUTS := VULNLOOKUP_SECRET_KEY VULNLOOKUP_PASSWORD_SALT VULNLOOKUP_ADMIN_PASSWORD PG_APP_VULNLOOKUP_PASSWORD

.PHONY: vulnerability-lookup-check vulnerability-lookup-secrets vulnerability-lookup-deploy

# Offline: manifests, configuration, image and their agreement (tests/vulnerability-lookup.py).
vulnerability-lookup-check:
	$(VENV)/bin/python tests/vulnerability-lookup.py

# Generates the values the store does not hold yet (never replaces one, never prints one).
vulnerability-lookup-secrets:
	@test "$(VULNLOOKUP_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing Vulnerability-Lookup secrets with VULNLOOKUP_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_APP_VULNLOOKUP_PASSWORD
	scripts/ensure-secrets.py /vulnerability-lookup VULNLOOKUP_SECRET_KEY VULNLOOKUP_PASSWORD_SALT VULNLOOKUP_ADMIN_PASSWORD

# Writes the Secret the pods read (environment only, never printed), then hands the service to Argo CD and waits until
# it is in sync and healthy. Refuses while the image is not pinned by digest (kustomization.yaml, after the image was
# published). The database and its role come first: `make postgresql-configure` with PG_APP_VULNLOOKUP_PASSWORD.
#   scripts/secrets.py run /vulnerability-lookup /postgresql -- make vulnerability-lookup-deploy VULNLOOKUP_DEPLOY_APPROVED=yes
vulnerability-lookup-deploy:
	@test "$(VULNLOOKUP_DEPLOY_APPROVED)" = yes || (echo "Approve the Vulnerability-Lookup deployment with VULNLOOKUP_DEPLOY_APPROVED=yes" >&2; exit 1)
	@grep -Eq '^    digest: sha256:[0-9a-f]{64}$$' services/vulnerability-lookup/kustomization.yaml || { echo "Pin the published image by digest in services/vulnerability-lookup/kustomization.yaml first (guide, The image)" >&2; exit 1; }
	@for v in $(VULNLOOKUP_SECRET_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /vulnerability-lookup and /postgresql; make vulnerability-lookup-secrets creates what is missing)" >&2; exit 1; }; done
	@kubectl --context doku-lab create namespace vulnerability-lookup --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; kubectl --context doku-lab -n vulnerability-lookup create secret generic vulnerability-lookup-secrets --dry-run=client -o yaml \
	  --from-env-file=<(printf 'VULNERABILITYLOOKUP_SECRET_KEY=%s\nVULNERABILITYLOOKUP_SECURITY_PASSWORD_SALT=%s\nVULNERABILITYLOOKUP_DB_PASSWORD=%s\nVL_ADMIN_PASSWORD=%s\n' \
	    "$$VULNLOOKUP_SECRET_KEY" "$$VULNLOOKUP_PASSWORD_SALT" "$$PG_APP_VULNLOOKUP_PASSWORD" "$$VULNLOOKUP_ADMIN_PASSWORD") \
	  | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/vulnerability-lookup-secrets applied"
	kubectl --context doku-lab apply -f services/argocd/apps/vulnerability-lookup.yaml
	$(call ARGOCD_WAIT,vulnerability-lookup)

# ─────────────────────────────────────────────
# Wiki.js (TASK-029): the wiki that shows this repository's documentation, on k3s (services/wiki), official
# chart, shared PostgreSQL. Installed and kept in sync by Argo CD (services/argocd/apps/wiki.yaml pins the
# chart). The wiki holds nothing of its own: its pages are pulled from the branch written by
# scripts/wiki-export.py, its settings are written by `make wiki-configure`.
# ─────────────────────────────────────────────

WIKI_SECRET_INPUTS := WIKI_ADMIN_PASSWORD PG_APP_WIKI_PASSWORD

.PHONY: wiki-check wiki-secrets wiki-deploy wiki-configure wiki-export wiki-publish wiki-sync wiki-status wiki-verify wiki-theme wiki-theme-apply wiki-markdown wiki-markdown-apply wiki-markdown-restore wiki-rerender wiki-rerender-apply wiki-browser-check

# Offline: renders the pinned chart with our values and checks route and wiring (needs the chart download).
wiki-check:
	$(VENV)/bin/python tests/wiki.py
	$(VENV)/bin/python tests/forgejo-external-wiki.py
	$(VENV)/bin/python tests/wiki-browser.py

# The documentation maps (docs/home.md, docs/hubs; TASK-035): their tables and diagrams are written from the
# files of the repository, nothing is read from a machine. Run docs-maps after changing what a map shows (an
# application, a Make target, a DNS answer, a decision, a task) and commit the result; `make wiki-check` fails
# when a map no longer says what the repository says. `make netbox-docs` runs it after the inventory page.
# The maps reach readers through the Wiki.js export (scripts/wiki-export.py); the Forgejo built-in wiki is no longer
# published (ADR-029).
.PHONY: docs-maps docs-maps-check
docs-maps:
	$(VENV)/bin/python scripts/docs-maps.py

docs-maps-check:
	$(VENV)/bin/python scripts/docs-maps.py --check

# The Wiki tab of each repository (TASK-111, ADR-029): services/forgejo/external-wiki.yaml through Forgejo's API.
# plan reads (anonymously when no token is set) and prints the differences, exit 2 when something would change;
# apply needs a token with administration of the repositories in FORGEJO_TOKEN (environment only, never printed),
# never deletes, refuses a repository whose built-in wiki holds a page nobody generated, and reads each change back.
#   make forgejo-external-wiki-plan
#   FORGEJO_TOKEN=... make forgejo-external-wiki-apply FORGEJO_EXTERNAL_WIKI_APPROVED=yes
.PHONY: forgejo-external-wiki-plan forgejo-external-wiki-apply
forgejo-external-wiki-plan:
	@$(VENV)/bin/python scripts/forgejo-external-wiki.py plan; rc=$$?; test $$rc -eq 0 -o $$rc -eq 2

forgejo-external-wiki-apply:
	@test "$(FORGEJO_EXTERNAL_WIKI_APPROVED)" = yes || (echo "Read 'make forgejo-external-wiki-plan' first, then approve with FORGEJO_EXTERNAL_WIKI_APPROVED=yes" >&2; exit 1)
	@test -n "$${FORGEJO_TOKEN:-}" || { echo "Set FORGEJO_TOKEN in the environment (a token with administration of the listed repositories)" >&2; exit 1; }
	FORGEJO_EXTERNAL_WIKI_APPROVED=yes $(VENV)/bin/python scripts/forgejo-external-wiki.py apply

# Generates the values the store does not hold yet (never replaces one, never prints one).
wiki-secrets:
	@test "$(WIKI_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing wiki secrets with WIKI_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_APP_WIKI_PASSWORD
	scripts/ensure-secrets.py /wiki WIKI_ADMIN_PASSWORD

# Writes the Secret the wiki needs (environment only, never printed), then hands the wiki to Argo CD and
# waits until it is in sync and healthy. The administrator's password is read at the first start only.
#   scripts/secrets.py run /wiki /postgresql -- make wiki-deploy WIKI_DEPLOY_APPROVED=yes
wiki-deploy:
	@test "$(WIKI_DEPLOY_APPROVED)" = yes || (echo "Approve the wiki deployment with WIKI_DEPLOY_APPROVED=yes" >&2; exit 1)
	@for v in $(WIKI_SECRET_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /wiki and /postgresql; make wiki-secrets creates what is missing)" >&2; exit 1; }; done
	@kubectl --context doku-lab create namespace wiki --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; kubectl --context doku-lab -n wiki create secret generic wiki-secrets --dry-run=client -o yaml \
	  --from-env-file=<(printf 'admin-password=%s\ndb-password=%s\n' "$$WIKI_ADMIN_PASSWORD" "$$PG_APP_WIKI_PASSWORD") \
	  | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/wiki-secrets applied"
	kubectl --context doku-lab apply -f services/argocd/apps/wiki.yaml
	$(call ARGOCD_WAIT,wiki)

# ─────────────────────────────────────────────
# Renovate (TASK-054): a CronJob in k3s that opens dependency update pull requests in the repositories listed in
# services/renovate/config.js and never merges. Presets: doku-platform/renovate-config. Guide:
# services/renovate/README.md.
# ─────────────────────────────────────────────

.PHONY: renovate-check renovate-secret renovate-deploy renovate-run

# Offline: renders services/renovate and checks the CronJob, the global configuration and renovate.json.
renovate-check:
	$(VENV)/bin/python tests/renovate.py
	$(VENV)/bin/python tests/renovate-coverage.py

# The coverage inventory's snapshots (services/renovate/README.md, "Coverage inventory"), then the table. The lead runs
# it weekly and after every new service, on a branch of its own; never for a Renovate pull request (no check depends
# on the snapshots' age, and nobody commits to Renovate's branches). It runs the CronJob's image by digest with docker
# (or podman): a read-only root, an empty HOME on a tmpfs, a copy of the tracked files read-only, one output directory,
# no credential, no socket, the default network. Nothing of the cluster: the image list is handed over as a file.
#   RENOVATE_PRESET     required: default.json of doku-platform/renovate-config at the tag renovate.json extends
#   RENOVATE_DASHBOARD  optional: the Dependency Dashboard issue's body, saved to a file
#   RENOVATE_LIVE       optional: namespace<TAB>image<TAB>imageID of every container, read from the cluster by the lead
#   RENOVATE_ENGINE     optional: docker (default) or podman
.PHONY: renovate-coverage-refresh
renovate-coverage-refresh:
	@test -n "$(RENOVATE_PRESET)" || { echo "Set RENOVATE_PRESET to the shared preset's default.json at the tag renovate.json extends" >&2; exit 1; }
	$(VENV)/bin/python scripts/renovate-coverage.py --dry-run "$(RENOVATE_PRESET)" --engine "$(or $(RENOVATE_ENGINE),docker)" \
	  $(if $(RENOVATE_DASHBOARD),--dashboard "$(RENOVATE_DASHBOARD)") $(if $(RENOVATE_LIVE),--live "$(RENOVATE_LIVE)") \
	  --as-of "$$(date -u +%Y-%m-%dT%H:%MZ)"
	$(MAKE) docs-maps
	$(VENV)/bin/python tests/renovate-coverage.py

# One run now, by hand (TASK-130): the preflight first, with the CronJob's own memory request and required
# anti-affinity (read from cronjob.yaml), then no other Renovate run active (concurrencyPolicy does not cover a Job
# created by hand), then the Job from the CronJob. One shell line: make -i or -k cannot reach the create after a
# refusal. Refused (preflight exit 1 or 2, or a run active): nothing is created; wait, or the operator decides.
renovate-run:
	@set -euo pipefail; $(RUN_PREFLIGHT) --cronjob services/renovate/cronjob.yaml; \
	  k="kubectl --context doku-lab -n renovate"; \
	  active="$$($$k get jobs -o jsonpath='{range .items[?(@.status.active)]}{.metadata.name}{" "}{end}')"; \
	  [ -z "$$active" ] || { echo "a Renovate run is active ($$active): wait for it to end" >&2; exit 1; }; \
	  name="renovate-manual-$$(date +%s)"; $$k create job --from=cronjob/renovate "$$name"; \
	  echo "follow it: $$k logs -f job/$$name -c renovate   (then -c versions)"

# Writes the Secret renovate-token from the store (store path /renovate: RENOVATE_TOKEN, the token of the bot
# doku-renovate; GITHUB_COM_TOKEN optional, read-only). Nothing is printed but the object's name.
renovate-secret:
	@test "$(RENOVATE_SECRET_APPROVED)" = yes || (echo "Approve writing the Renovate token Secret with RENOVATE_SECRET_APPROVED=yes" >&2; exit 1)
	@kubectl --context doku-lab create namespace renovate --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@scripts/secrets.py run /renovate -- bash -c 'set -euo pipefail; \
	  test -n "$${RENOVATE_TOKEN:-}" || { echo "RENOVATE_TOKEN is missing at store path /renovate" >&2; exit 1; }; \
	  kubectl --context doku-lab -n renovate create secret generic renovate-token --dry-run=client -o yaml \
	    --from-env-file=<(printf "RENOVATE_TOKEN=%s\n" "$$RENOVATE_TOKEN"; if [ -n "$${GITHUB_COM_TOKEN:-}" ]; then printf "GITHUB_COM_TOKEN=%s\n" "$$GITHUB_COM_TOKEN"; fi) \
	    | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/renovate-token applied"'

# Writes the Secret (store path /renovate), then hands Renovate to Argo CD and waits until it is in sync. The
# first run follows the schedule; to start one at once, see services/renovate/README.md.
renovate-deploy:
	@test "$(RENOVATE_DEPLOY_APPROVED)" = yes || (echo "Approve the Renovate deployment with RENOVATE_DEPLOY_APPROVED=yes" >&2; exit 1)
	@$(MAKE) --no-print-directory renovate-secret RENOVATE_SECRET_APPROVED=yes
	kubectl --context doku-lab apply -f services/argocd/apps/renovate.yaml
	kubectl --context doku-lab -n argocd wait --timeout=900s --for=jsonpath='{.status.sync.status}'=Synced application/renovate

# ─────────────────────────────────────────────
# Vaultwarden, the password manager (TASK-032), in its own container outside k3s (ADR-020, TASK-044):
# mgmt-vault-01, the publisher's pinned image under Podman, vault in the shared PostgreSQL. The edge proxy pair
# serves https://vault.doku-lab.net (ansible/vars/edge.yml). Order of a first deployment:
#   make vaultwarden-plan VAULTWARDEN_ALLOCATION_REVIEWED=yes VAULTWARDEN_NEW_STATE=yes
#   make vaultwarden-apply VAULTWARDEN_APPLY_APPROVED=yes VAULTWARDEN_PLAN_SHA256=<printed by the plan>
#   make vaultwarden-hostkeys
#   scripts/secrets.py run /postgresql -- make vaultwarden-configure VAULTWARDEN_CONFIGURE_APPROVED=yes
# ─────────────────────────────────────────────

VAULTWARDEN_DIR := terraform/stacks/vaultwarden
VAULTWARDEN_PLAN := vaultwarden.tfplan

.PHONY: vaultwarden-check vaultwarden-secrets vaultwarden-plan vaultwarden-apply vaultwarden-hostkeys vaultwarden-configure

# Offline only: no credentials, no backend, mocked provider.
vaultwarden-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/vaultwarden"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(VAULTWARDEN_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(VAULTWARDEN_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(VAULTWARDEN_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(VAULTWARDEN_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-vaultwarden.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/vaultwarden.py

# Creates the database password when it is missing (never shown, never replaced).
vaultwarden-secrets:
	@test "$(VAULTWARDEN_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing Vaultwarden secret with VAULTWARDEN_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_APP_VAULTWARDEN_PASSWORD

vaultwarden-plan:
	@test "$(VAULTWARDEN_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(VAULTWARDEN_DIR)/terraform.tfvars, then set VAULTWARDEN_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(VAULTWARDEN_DIR)/terraform.tfvars" || (echo "Create the private $(VAULTWARDEN_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(VAULTWARDEN_DIR)/terraform.tfstate" || test "$(VAULTWARDEN_NEW_STATE)" = yes || (echo "No $(VAULTWARDEN_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (VAULTWARDEN_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(VAULTWARDEN_DIR)/$(VAULTWARDEN_PLAN)" || mv -f "$(VAULTWARDEN_DIR)/$(VAULTWARDEN_PLAN)" "$(VAULTWARDEN_DIR)/vaultwarden.previous.tfplan"
	$(TOFU) -chdir=$(VAULTWARDEN_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(VAULTWARDEN_DIR) plan -input=false -out=$(VAULTWARDEN_PLAN))
	@$(TOFU) -chdir=$(VAULTWARDEN_DIR) show -json $(VAULTWARDEN_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - --forbid-delete proxmox_virtual_environment_container || { rm -f "$(VAULTWARDEN_DIR)/$(VAULTWARDEN_PLAN)"; exit 1; }
	$(call NETBOX_ALLOCATION,vaultwarden,$(VAULTWARDEN_PLAN))
	@shasum -a 256 "$(VAULTWARDEN_DIR)/$(VAULTWARDEN_PLAN)"

# Mutates the doku-lab cluster (mgmt-vault-01): only with explicit approval of the exact saved plan.
vaultwarden-apply:
	@test "$(VAULTWARDEN_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: VAULTWARDEN_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,VAULTWARDEN_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,VAULTWARDEN_PLAN_SHA256)' '$(VAULTWARDEN_DIR)/$(VAULTWARDEN_PLAN)' | shasum -a 256 -c
	@$(TOFU) -chdir=$(VAULTWARDEN_DIR) show -json $(VAULTWARDEN_PLAN) | $(VENV)/bin/python scripts/tofu-plan-policy.py - --forbid-delete proxmox_virtual_environment_container
	$(call MGMT_RUN,$(TOFU) -chdir=$(VAULTWARDEN_DIR) apply -input=false $(VAULTWARDEN_PLAN))
	@mv -f "$(VAULTWARDEN_DIR)/$(VAULTWARDEN_PLAN)" "$(VAULTWARDEN_DIR)/vaultwarden.applied.tfplan"
	@chmod 0600 "$(VAULTWARDEN_DIR)/terraform.tfstate"
	@echo "State updated locally: $(VAULTWARDEN_DIR)/terraform.tfstate (this workstation only, never in Git)"

vaultwarden-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(VAULTWARDEN_DIR),.all.children.vaultwarden.hosts)

# Installs Podman and the service with its firewall. The database password comes from the environment only
# (never printed, written root-only in the container):
#   scripts/secrets.py run /postgresql -- make vaultwarden-configure VAULTWARDEN_CONFIGURE_APPROVED=yes
# VAULTWARDEN_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check.
vaultwarden-configure:
	@test "$(VAULTWARDEN_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the password manager's container with VAULTWARDEN_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${PG_APP_VAULTWARDEN_PASSWORD:-}" || { echo "Set PG_APP_VAULTWARDEN_PASSWORD in the environment (store path /postgresql; make vaultwarden-secrets creates it)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/vaultwarden-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(VAULTWARDEN_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-vaultwarden.yml --diff $(VAULTWARDEN_ANSIBLE_ARGS)

# Site name, Git storage, sign-in through Authentik and the theme, written through the wiki's API as its local
# administrator; then one pull of the whole tree. Changes only what differs.
#   scripts/secrets.py run /wiki /authentik -- make wiki-configure WIKI_CONFIGURE_APPROVED=yes
wiki-configure:
	@test "$(WIKI_CONFIGURE_APPROVED)" = yes || (echo "Approve the configuration of the wiki with WIKI_CONFIGURE_APPROVED=yes" >&2; exit 1)
	$(VENV)/bin/python scripts/wiki-admin.py configure

# The documentation as the wiki's page tree: wiki-export writes it to WIKI_EXPORT_DIR to look at it,
# wiki-publish pushes it to the branch `wiki` of WIKI_REMOTE (CI does this on every change of main:
# .forgejo/workflows/harness-wiki-publish.yml), wiki-sync makes the wiki pull now.
WIKI_EXPORT_DIR ?= .local/wiki-export
WIKI_REMOTE ?= https://git.doku-lab.net/Homelab/homelab-iac.git

wiki-export:
	$(VENV)/bin/python scripts/wiki-export.py --out $(WIKI_EXPORT_DIR)

wiki-publish:
	@test "$(WIKI_PUBLISH_APPROVED)" = yes || (echo "Approve the push to the branch wiki of $(WIKI_REMOTE) with WIKI_PUBLISH_APPROVED=yes (only from a commit on its main: any other is refused)" >&2; exit 1)
	$(VENV)/bin/python scripts/wiki-export.py --publish $(WIKI_REMOTE)

#   scripts/secrets.py run /wiki -- make wiki-sync
wiki-sync:
	$(VENV)/bin/python scripts/wiki-admin.py sync

wiki-status:
	$(VENV)/bin/python scripts/wiki-admin.py status

# The site's theme (TASK-129, docs/guides/wiki.md "Theme"): Charcoal Titanium from the shared tokens and
# services/wiki/theme.css. wiki-theme only reads and prints what would change; wiki-theme-apply writes what differs and
# reads it back (make wiki-configure does the same as one of its steps).
#   scripts/secrets.py run /wiki -- make wiki-theme
#   scripts/secrets.py run /wiki -- make wiki-theme-apply WIKI_THEME_APPROVED=yes
wiki-theme:
	$(VENV)/bin/python scripts/wiki-admin.py theme

wiki-theme-apply:
	@test "$(WIKI_THEME_APPROVED)" = yes || (echo "Approve the update of the wiki's theme with WIKI_THEME_APPROVED=yes" >&2; exit 1)
	$(VENV)/bin/python scripts/wiki-admin.py theme --apply

# The site's Markdown options (TASK-111, docs/guides/wiki.md "Markdown options"): MARKDOWN in scripts/wiki-admin.py,
# so that the wiki reads the repository's Markdown as Forgejo does (a single newline is a space). wiki-markdown only
# reads and prints what would change; wiki-markdown-apply saves the site's editors to .local/wiki-editors-*.json, sends
# them whole with the options changed and reads them back (wiki-configure does it too); wiki-markdown-restore puts such a
# file back (a plan; with WIKI_MARKDOWN_APPROVED=yes, applied). The stored renders keep the options they were made
# with: wiki-rerender counts the export's pages, wiki-rerender-apply queues a render of each (WIKI_RERENDER_FLAGS=--all:
# every page of the wiki); wiki-status shows when no job runs any more, then wiki-verify.
#   scripts/secrets.py run /wiki -- make wiki-markdown
#   scripts/secrets.py run /wiki -- make wiki-markdown-apply WIKI_MARKDOWN_APPROVED=yes
#   scripts/secrets.py run /wiki -- make wiki-markdown-restore WIKI_MARKDOWN_BACKUP=.local/wiki-editors-<time>.json [WIKI_MARKDOWN_APPROVED=yes]
#   scripts/secrets.py run /wiki -- make wiki-rerender-apply WIKI_RERENDER_APPROVED=yes
wiki-markdown:
	$(VENV)/bin/python scripts/wiki-admin.py markdown

wiki-markdown-apply:
	@test "$(WIKI_MARKDOWN_APPROVED)" = yes || (echo "Approve the update of the wiki's Markdown options with WIKI_MARKDOWN_APPROVED=yes" >&2; exit 1)
	$(VENV)/bin/python scripts/wiki-admin.py markdown --apply

wiki-markdown-restore:
	@test -n "$(WIKI_MARKDOWN_BACKUP)" || (echo "Name the copy to put back with WIKI_MARKDOWN_BACKUP=.local/wiki-editors-<time>.json" >&2; exit 1)
	$(VENV)/bin/python scripts/wiki-admin.py markdown --restore "$(WIKI_MARKDOWN_BACKUP)" $(if $(filter yes,$(WIKI_MARKDOWN_APPROVED)),--apply)

wiki-rerender:
	$(VENV)/bin/python scripts/wiki-admin.py rerender $(WIKI_RERENDER_FLAGS)

wiki-rerender-apply:
	@test "$(WIKI_RERENDER_APPROVED)" = yes || (echo "Approve a new render of the export's pages with WIKI_RERENDER_APPROVED=yes" >&2; exit 1)
	$(VENV)/bin/python scripts/wiki-admin.py rerender --apply $(WIKI_RERENDER_FLAGS)

# Read-only (TASK-111, TASK-129; docs/guides/wiki.md "In a browser"): a headless Firefox of its own reads the pages,
# the side menu's addresses and the sign-in as a reader's browser shows them. Exit 1 on a failure, 2 when it cannot run
# (no password, no geckodriver, port 4477 taken); facts and screenshots in .local/wiki-browser/.
#   scripts/secrets.py run /wiki -- make wiki-browser-check [WIKI_BROWSER_PAGES="docs/guides/openproject …"]
wiki-browser-check:
	$(VENV)/bin/python scripts/wiki-browser-check.py $(WIKI_BROWSER_PAGES)

# Read-only (TASK-111): every page of the export on the branch `wiki` against the page the wiki holds: present, nothing
# more, title, stored source, stored render (headings, table cells, code, links) and rendering defects. Exit 1 on any
# difference; WIKI_VERIFY_FLAGS=--json writes the details to .local/wiki-verify.json.
#   scripts/secrets.py run /wiki -- make wiki-verify
wiki-verify:
	$(VENV)/bin/python scripts/wiki-admin.py verify $(WIKI_VERIFY_FLAGS)

# ─────────────────────────────────────────────
# OpenProject structure as code (TASK-094, docs/guides/openproject-structure.md): services/openproject/structure.yaml
# through API v3 (projects, users, memberships, versions, labels, saved queries). The token is the lead's
# administrator API token, OPENPROJECT_ADMIN_TOKEN in the secret store at /openproject; never an argument. Statuses,
# types, roles, workflows and custom fields are entered by `make openproject-admin-apply` below (the human-readable
# statement and fallback: `make openproject-structure-checklist`); the plan verifies what the API can read and refuses
# to go on while it differs. Never deletes; a foreign object with one of our names is reported and stops apply.
# ─────────────────────────────────────────────

OPENPROJECT_URL ?= https://openproject.doku-lab.net
OPENPROJECT_STRUCTURE_REPORT := .local/openproject/structure-plan.json
OPENPROJECT_STRUCTURE = env OPENPROJECT_URL=$(OPENPROJECT_URL) $(VENV)/bin/python scripts/openproject-structure.py

.PHONY: openproject-structure-check openproject-structure-plan openproject-structure-apply openproject-structure-checklist

# Offline: the structure file against the registry and tasks/, the client and plan/apply against a fake API object.
# The administration steps (statuses, types, custom fields, roles, workflows): no connection, no credential.
openproject-structure-checklist:
	@$(VENV)/bin/python scripts/openproject-structure.py checklist

openproject-structure-check:
	$(VENV)/bin/python tests/openproject-structure.py

# Read-only: what apply would create, the verification of the administration steps, boards and manual steps; also as JSON (the ids the
# migration reuses: custom field keys, projects, versions).
openproject-structure-plan:
	@mkdir -p $(dir $(OPENPROJECT_STRUCTURE_REPORT))
	$(DOKU_SECRETS) run /openproject -- $(OPENPROJECT_STRUCTURE) plan --json $(OPENPROJECT_STRUCTURE_REPORT) \
	  $(if $(OPENPROJECT_PREFIX),--prefix $(OPENPROJECT_PREFIX))

openproject-structure-apply:
	@test "$(OPENPROJECT_STRUCTURE_APPROVED)" = yes || (echo "Writing the structure to OpenProject needs OPENPROJECT_STRUCTURE_APPROVED=yes (look at openproject-structure-plan first)" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject -- $(OPENPROJECT_STRUCTURE) apply $(if $(OPENPROJECT_PREFIX),--prefix $(OPENPROJECT_PREFIX))

# The administration checklist as a tool (TASK-094, docs/guides/openproject-structure.md "Administration"): signs in to
# the web interface of OpenProject 18.0.1 as the instance administrator (OPENPROJECT_ADMIN_PASSWORD at /openproject,
# OPENPROJECT_ADMIN_LOGIN if not "admin") and submits the administration forms as a browser does; API v3 for reading,
# boards, memberships and the demonstration projects. Plan reads only (exit 0 nothing to do, 2 changes, 1 problem or
# DIFFERENT); apply writes what is missing, reads back each write, and stores the API tokens it mints through
# scripts/secrets.py set. OPENPROJECT_ADMIN_CORRECT="roles workflows": correct those DIFFERENT classes (guide table).
# OPENPROJECT_DEBUG_DIR=.local/openproject/debug: keep a failed page's HTML, every value blanked (mode 600).
OPENPROJECT_ADMIN = env OPENPROJECT_URL=$(OPENPROJECT_URL) $(VENV)/bin/python scripts/openproject-admin.py
OPENPROJECT_ADMIN_FLAGS = $(if $(OPENPROJECT_PREFIX),--prefix $(OPENPROJECT_PREFIX)) \
  $(foreach c,$(OPENPROJECT_ADMIN_CORRECT),--correct $(c)) $(if $(OPENPROJECT_DEBUG_DIR),--debug-dir $(OPENPROJECT_DEBUG_DIR))

.PHONY: openproject-admin-check openproject-admin-plan openproject-admin-apply openproject-admin-demo-plan openproject-admin-demo-apply \
  openproject-admin-scratch-archive-plan openproject-admin-scratch-archive-apply

openproject-admin-check:
	$(VENV)/bin/python tests/openproject-admin.py

openproject-admin-plan:
	$(DOKU_SECRETS) run /openproject -- $(OPENPROJECT_ADMIN) plan $(OPENPROJECT_ADMIN_FLAGS)

openproject-admin-apply:
	@test "$(OPENPROJECT_ADMIN_APPROVED)" = yes || (echo "Changing OpenProject's administration needs OPENPROJECT_ADMIN_APPROVED=yes (look at openproject-admin-plan first)" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject -- env OPENPROJECT_ADMIN_APPROVED=$(OPENPROJECT_ADMIN_APPROVED) $(OPENPROJECT_ADMIN) apply $(OPENPROJECT_ADMIN_FLAGS)

# The seeded demonstration projects (docs/guides/openproject.md, live checklist step 6): demo-project and
# your-scrum-project, by exact identifier, once every DokuLab project exists; anything else is reported and kept.
openproject-admin-demo-plan:
	$(DOKU_SECRETS) run /openproject -- $(OPENPROJECT_ADMIN) demo-plan

openproject-admin-demo-apply:
	@test "$(OPENPROJECT_DEMO_REMOVAL_APPROVED)" = yes || (echo "Deleting the demonstration projects needs OPENPROJECT_DEMO_REMOVAL_APPROVED=yes (look at openproject-admin-demo-plan first)" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject -- env OPENPROJECT_DEMO_REMOVAL_APPROVED=$(OPENPROJECT_DEMO_REMOVAL_APPROVED) $(OPENPROJECT_ADMIN) demo-apply

# The scratch hierarchy out of the lead's queries before the cutover (TASK-097, docs/guides/openproject-cutover-runbook.md
# "Before the freeze"): archived, reversible, nothing deleted; OPENPROJECT_PREFIX=scratch- required.
openproject-admin-scratch-archive-plan:
	@[[ "$(OPENPROJECT_PREFIX)" =~ ^[a-z][a-z0-9]{0,15}-$$ ]] || { echo "Only a scratch hierarchy is archived: OPENPROJECT_PREFIX=scratch-" >&2; exit 1; }
	$(DOKU_SECRETS) run /openproject -- $(OPENPROJECT_ADMIN) scratch-archive-plan --prefix $(OPENPROJECT_PREFIX)

openproject-admin-scratch-archive-apply:
	@test "$(OPENPROJECT_SCRATCH_ARCHIVE_APPROVED)" = yes || (echo "Archiving the scratch hierarchy needs OPENPROJECT_SCRATCH_ARCHIVE_APPROVED=yes (look at openproject-admin-scratch-archive-plan first)" >&2; exit 1)
	@[[ "$(OPENPROJECT_PREFIX)" =~ ^[a-z][a-z0-9]{0,15}-$$ ]] || { echo "Only a scratch hierarchy is archived: OPENPROJECT_PREFIX=scratch-" >&2; exit 1; }
	$(DOKU_SECRETS) run /openproject -- env OPENPROJECT_SCRATCH_ARCHIVE_APPROVED=$(OPENPROJECT_SCRATCH_ARCHIVE_APPROVED) $(OPENPROJECT_ADMIN) scratch-archive-apply --prefix $(OPENPROJECT_PREFIX)

# OPENPROJECT_PREFIX=scratch-: the scratch hierarchy (make openproject-structure-apply with the same prefix first).
OPENPROJECT_PREFIX ?=

# The permission table (docs/guides/openproject-structure.md "Permission checks"), as the three non-administrator
# role accounts: OPENPROJECT_LEAD_TOKEN at /openproject-lead, OPENPROJECT_WORKER_TOKEN and OPENPROJECT_READER_TOKEN
# at /openproject-checks. It writes three scratch work packages in homelab-iac (the administrator deletes them).
.PHONY: openproject-structure-checks
openproject-structure-checks:
	$(DOKU_SECRETS) run /openproject-lead /openproject-checks -- $(OPENPROJECT_STRUCTURE) checks

# gfm() against OpenProject's renderer (docs/guides/openproject-migration.md, scratch run step 1b): in the scratch
# hierarchy only (OPENPROJECT_PREFIX=scratch-, after openproject-structure-apply with it), as the lead
# (OPENPROJECT_LEAD_TOKEN at /openproject-lead, refused if an administrator). Writes one work package in the scratch
# sandbox project, one description per entry of tests/fixtures/openproject/text-corpus.yaml; deletes nothing.
# The OpenProject version the text check's dump names: the pinned image tag (services/openproject/values.yaml), since
# API v3 shows coreVersion to administrators only. OPENPROJECT_TEXT_DUMP: a new file under .local/ (refused elsewhere).
OPENPROJECT_PINNED_VERSION := $(shell sed -n '/^image:/,/^[^ ]/s/^  tag: "\([0-9][0-9.]*\)[-@].*/\1/p' services/openproject/values.yaml | head -1)

.PHONY: openproject-text-check
openproject-text-check:
	@test "$(OPENPROJECT_TEXT_CHECK_APPROVED)" = yes || (echo "Writing the text corpus to the scratch project needs OPENPROJECT_TEXT_CHECK_APPROVED=yes" >&2; exit 1)
	@[[ "$(OPENPROJECT_PREFIX)" =~ ^[a-z][a-z0-9]{0,15}-$$ ]] || { echo "The text check runs only in the scratch hierarchy: OPENPROJECT_PREFIX=scratch-" >&2; exit 1; }
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) text-check --prefix $(OPENPROJECT_PREFIX)$(if $(OPENPROJECT_TEXT_DUMP), --dump '$(OPENPROJECT_TEXT_DUMP)' --openproject-version '$(OPENPROJECT_PINNED_VERSION)')

# The lead's ready-work selection (docs/guides/engineering-orchestration.md): the saved query "Dependency-ready work"
# and each candidate's blocking relations, as the lead (OPENPROJECT_LEAD_TOKEN at /openproject-lead, refused if an
# administrator); read-only. OPENPROJECT_PREFIX=scratch- reads the scratch hierarchy's query; OPENPROJECT_READY_JSON:
# a new file under .local/.
.PHONY: openproject-ready
openproject-ready:
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) ready$(if $(OPENPROJECT_PREFIX), --prefix '$(OPENPROJECT_PREFIX)')$(if $(OPENPROJECT_READY_JSON), --json '$(OPENPROJECT_READY_JSON)')

# The lead's cycle on OpenProject (TASK-096, docs/guides/engineering-orchestration.md "The cycle on OpenProject"), as
# the lead (OPENPROJECT_LEAD_TOKEN at /openproject-lead; an administrator is refused). openproject-cycle only reads
# (ready work, active assignments, unread notifications, the reconciliation); openproject-ack marks the named
# notifications read; openproject-assign and openproject-release change one work package (compare-and-set) and write
# one comment line. Exit 3: OpenProject did not answer; exit 4: stopped after a write (the line says what to run).
# OPENPROJECT_PREFIX=scratch- works on the scratch hierarchy. WP, SESSION, REPO, BRANCH, STATUS and IDS are typed by the
# lead, never pasted from a work package or a report: Make expands them before Python refuses anything outside its
# strict patterns.
OPENPROJECT_CYCLE_PREFIX = $(if $(OPENPROJECT_PREFIX), --prefix '$(OPENPROJECT_PREFIX)')
.PHONY: openproject-cycle openproject-ack openproject-assign openproject-release
# Its last line (work package 590): the worktrees' count, read-only, lock-free and bounded (LEAD_CLEANUP_COUNT_SECONDS,
# default 60; scripts/lead-cleanup.sh --count:
# releasable, kept with reason, unclassified, failed removals; "integration running, not counted" while a gate runs);
# nothing is applied. The cycle's own exit status is kept.
openproject-cycle:
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) cycle$(OPENPROJECT_CYCLE_PREFIX); rc=$$?; \
	  scripts/lead-cleanup.sh --count || echo "lead-cleanup: worktrees: not counted (exit $$?)"; exit $$rc
openproject-ack:
	@test -n "$(IDS)" || (echo "openproject-ack needs IDS=\"<notification id> ...\" (from make openproject-cycle)" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) ack --ids '$(IDS)'$(OPENPROJECT_CYCLE_PREFIX)
openproject-assign:
	@test -n "$(WP)" || (echo "openproject-assign needs WP=<id> [SESSION=<slug> [REPO=<repository>] [BRANCH=<branch>]]; without SESSION: the project agents" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) assign --wp '$(WP)'$(if $(SESSION), --session '$(SESSION)')$(if $(REPO), --repo '$(REPO)')$(if $(BRANCH), --branch '$(BRANCH)')$(OPENPROJECT_CYCLE_PREFIX)
openproject-release:
	@test -n "$(WP)" && test -n "$(STATUS)" || (echo "openproject-release needs WP=<id> [SESSION=<slug>] STATUS=<status, e.g. Ready>; without SESSION: a project-agent assignment" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) release --wp '$(WP)'$(if $(SESSION), --session '$(SESSION)') --status '$(STATUS)'$(OPENPROJECT_CYCLE_PREFIX)

# The lead's own notification settings (structure.yaml lead_notifications) through my_preferences, with the lead's
# token: plan, then apply with OPENPROJECT_NOTIFICATIONS_APPROVED=yes; read back; idempotent.
.PHONY: openproject-notifications-plan openproject-notifications-apply
openproject-notifications-plan:
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) notifications
openproject-notifications-apply:
	@test "$(OPENPROJECT_NOTIFICATIONS_APPROVED)" = yes || (echo "Writing the lead's notification settings needs OPENPROJECT_NOTIFICATIONS_APPROVED=yes (look at openproject-notifications-plan first)" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) notifications --apply

# The dispatcher (work package #322, docs/guides/engineering-orchestration.md "The dispatcher"), as the lead: finds
# actionable work of the project-agent pool and, with --apply, starts or resumes one agent per project
# (services/openproject/agents.yaml) and wakes the orchestrator. openproject-dispatch plans and starts nothing;
# openproject-dispatch-apply acts once; openproject-dispatch-timer is what the timer runs (acts only when agents.yaml
# says apply: true); openproject-dispatch-status reads only the state file and the sessions (no token).
# `systemctl --user list-timers openproject-dispatch.timer`; log: `journalctl --user -u openproject-dispatch`; off:
# `systemctl --user stop openproject-dispatch.timer`.
# agent-worker-reap (#688): the lead's own reap; stops the worker sessions idle past the grace (GRACE=<minutes>, else
# the launcher's default), never one of a worker whose repository has a work package in Implementation (the claims,
# read with the lead's token; an unreadable claim stops nothing).
.PHONY: openproject-dispatch openproject-dispatch-apply openproject-dispatch-timer openproject-dispatch-status \
  openproject-dispatch-install openproject-dispatch-check agent-worker-reap
openproject-dispatch:
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) dispatch$(OPENPROJECT_CYCLE_PREFIX)
openproject-dispatch-apply:
	@test "$(OPENPROJECT_DISPATCH_APPROVED)" = yes || (echo "Starting project agents and waking the orchestrator needs OPENPROJECT_DISPATCH_APPROVED=yes (look at make openproject-dispatch first)" >&2; exit 1)
	$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) dispatch --apply$(OPENPROJECT_CYCLE_PREFIX)
openproject-dispatch-timer:
	@$(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) dispatch --timer
openproject-dispatch-status:
	@$(VENV)/bin/python scripts/openproject-structure.py dispatch --status$(OPENPROJECT_CYCLE_PREFIX)
openproject-dispatch-check:
	$(VENV)/bin/python tests/openproject-dispatch.py
agent-worker-reap:
	@printf '%s' "$(GRACE)" | grep -Eqx '[0-9]{0,5}' || (echo "GRACE takes a number of minutes" >&2; exit 1)
	@claims=$$($(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) dispatch --claims) && \
	  scripts/agent-worker.sh reap --claimed "$$claims"$(if $(GRACE), --grace $(GRACE))
# The interactive lead's wait (#363), run as its background task: one poll every OPENPROJECT_WAIT_SECONDS, each a new
# process with a fresh token read, no model; ends (exit 0) when an operator wrote on a work package or the pool account
# moved one to Review or Blocked, printing ids and kinds only. OpenProject not answering (3) is polled again; any other
# code ends the loop. AFTER=<notification id> ignores the notifications up to it (kept unread on purpose);
# STALLED_SEEN=<work package id>:<lockVersion>[,...] skips deferred stalled states already handled, until their
# lockVersion changes. Both: from the command line only (never the environment), read with $(value) (a `$` is refused,
# never expanded by Make), digits (and `:` `,`) only, refused by Make before any shell sees them.
OPENPROJECT_WAIT_SECONDS ?= 180
OPENPROJECT_COMMA := ,
OPENPROJECT_WAIT_AFTER = $(if $(filter command line,$(origin AFTER)),$(value AFTER))
OPENPROJECT_WAIT_SEEN = $(if $(filter command line,$(origin STALLED_SEEN)),$(value STALLED_SEEN))
OPENPROJECT_WAIT_DIGITLESS = $(subst 0,,$(subst 1,,$(subst 2,,$(subst 3,,$(subst 4,,$(subst 5,,$(subst 6,,$(subst 7,,$(subst 8,,$(subst 9,,$(OPENPROJECT_WAIT_AFTER)))))))))))
OPENPROJECT_WAIT_SEEN_REST = $(subst :,,$(subst $(OPENPROJECT_COMMA),,$(subst 0,,$(subst 1,,$(subst 2,,$(subst 3,,$(subst 4,,$(subst 5,,$(subst 6,,$(subst 7,,$(subst 8,,$(subst 9,,$(OPENPROJECT_WAIT_SEEN)))))))))))))
.PHONY: openproject-wait
openproject-wait:
	$(foreach v,AFTER STALLED_SEEN,$(if $(filter environment%,$(origin $(v))),$(error $(v) is taken from the command line only: make openproject-wait $(v)=...)))
	$(if $(filter command line,$(origin AFTER)),$(if $(or $(OPENPROJECT_WAIT_DIGITLESS),$(filter-out 1,$(words $(OPENPROJECT_WAIT_AFTER)))),$(error AFTER must be a notification id, digits only)))
	$(if $(filter command line,$(origin STALLED_SEEN)),$(if $(or $(OPENPROJECT_WAIT_SEEN_REST),$(filter-out 1,$(words $(OPENPROJECT_WAIT_SEEN)))),$(error STALLED_SEEN must be <work package id>:<lockVersion>[$(OPENPROJECT_COMMA)...]$(OPENPROJECT_COMMA) digits only)))
	@while :; do \
	  $(DOKU_SECRETS) run /openproject-lead -- $(OPENPROJECT_STRUCTURE) wait$(if $(OPENPROJECT_WAIT_AFTER), --after $(OPENPROJECT_WAIT_AFTER))$(if $(OPENPROJECT_WAIT_SEEN), --stalled-seen $(OPENPROJECT_WAIT_SEEN))$(OPENPROJECT_CYCLE_PREFIX); \
	  rc=$$?; case $$rc in 0) exit 0;; 3|5) sleep $(OPENPROJECT_WAIT_SECONDS);; *) exit $$rc;; esac; \
	done
# Installs and starts the timer for this user (units in services/openproject/dispatch/), on the pattern of
# netbox-autosync-install; it runs without an open session (linger). On the orchestration host only; it stays off until
# the launcher's checks are tested (the operator, 2026-12-20; docs/guides/agent-compute.md "User timers").
openproject-dispatch-install:
	@test "$(OPENPROJECT_DISPATCH_TIMER_APPROVED)" = yes || (echo "Approve the dispatcher timer on this host (the orchestration host only) with OPENPROJECT_DISPATCH_TIMER_APPROVED=yes" >&2; exit 1)
	@install -d "$(HOME)/.config/systemd/user"
	@command -v phase >/dev/null && command -v claude >/dev/null || (echo "phase and claude must be on PATH when installing" >&2; exit 1)
	@sed -e 's#@REPOSITORY@#$(CURDIR)#g' -e "s#@PATH@#$$(dirname "$$(command -v phase)"):$$(dirname "$$(command -v claude)"):/usr/local/bin:/usr/bin:/bin#" services/openproject/dispatch/openproject-dispatch.service > "$(HOME)/.config/systemd/user/openproject-dispatch.service.new"
	@install -m 0644 "$(HOME)/.config/systemd/user/openproject-dispatch.service.new" "$(HOME)/.config/systemd/user/openproject-dispatch.service" && rm -f "$(HOME)/.config/systemd/user/openproject-dispatch.service.new"
	@install -m 0644 services/openproject/dispatch/openproject-dispatch.timer "$(HOME)/.config/systemd/user/openproject-dispatch.timer"
	@sudo loginctl enable-linger "$(USER)"
	@systemctl --user daemon-reload && systemctl --user enable --now openproject-dispatch.timer
	@systemctl --user list-timers openproject-dispatch.timer --no-pager | sed -n 1,2p

# The orchestrator's Remote Control session after a reboot (#642; docs/guides/agent-compute.md "The orchestrator's
# session"): installs the user unit (services/lead-session/) for this user, on the pattern of netbox-autosync-install,
# and does NOT enable or start it: `systemctl --user enable lead-session.service` (start at boot) and
# `systemctl --user start lead-session.service` are the operator's to say. `make lead-session-status` only reads.
.PHONY: lead-session-install lead-session-status lead-session-check
lead-session-install:
	@test "$(LEAD_SESSION_APPROVED)" = yes || (echo "Approve the unit that starts the orchestrator's session with LEAD_SESSION_APPROVED=yes (it is installed, not enabled)" >&2; exit 1)
	@install -d "$(HOME)/.config/systemd/user"
	@command -v claude >/dev/null && command -v tmux >/dev/null || (echo "claude and tmux must be on PATH when installing" >&2; exit 1)
	@$(VENV)/bin/python scripts/claude_rc.py lead-session-check "$(CURDIR)"
	@sed -e 's#@REPOSITORY@#$(CURDIR)#g' -e "s#@PATH@#$$(dirname "$$(command -v claude)"):/usr/local/bin:/usr/bin:/bin#" services/lead-session/lead-session.service > "$(HOME)/.config/systemd/user/lead-session.service"
	@systemctl --user daemon-reload
	@systemctl --user is-enabled lead-session.service || true
lead-session-status:
	@$(VENV)/bin/python scripts/lead-session.py status
lead-session-check:
	$(VENV)/bin/python tests/lead-session.py

# Claude Code Remote Control servers under systemd, one instance per project (#697; docs/guides/claude-rc.md): installs
# the template claude-rc@.service, its failure unit claude-rc-failed@.service and ~/.config/claude-rc/<PROJECT>.env
# (rendered from services/claude-rc/<PROJECT>.env when the repository has one, else the file already there, checked)
# for this user, and does NOT enable or start anything: `systemctl --user enable --now claude-rc@<PROJECT>` is the
# operator's. Refused while lead-session.service (the tmux path) is enabled for the same directory; lead-session-install
# is refused while an instance is enabled for its checkout. `make claude-rc-status [PROJECT=…]` only reads.
.PHONY: claude-rc-install claude-rc-status claude-rc-check
claude-rc-install:
	@test "$(CLAUDE_RC_APPROVED)" = yes || (echo "Approve the Remote Control unit with CLAUDE_RC_APPROVED=yes (it is installed, not enabled)" >&2; exit 1)
	@[[ "$(PROJECT)" =~ ^[a-z0-9][a-z0-9-]{0,31}$$ ]] || { echo "PROJECT=<project>: lowercase letters, digits and -, at most 32" >&2; exit 1; }
	@g="$$(git rev-parse --path-format=absolute --git-dir 2>/dev/null)" && c="$$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" && test -n "$$g" && test "$$g" = "$$c" || { echo "claude-rc-install runs from the main checkout, not a worktree or a copy outside git: the template points every instance at the checkout it is installed from" >&2; exit 1; }
	@install -d -m 0700 "$(HOME)/.config/claude-rc" && install -d "$(HOME)/.config/systemd/user"
	@if [ -f services/claude-rc/$(PROJECT).env ]; then sed -e 's#@REPOSITORY@#$(CURDIR)#g' services/claude-rc/$(PROJECT).env > "$(HOME)/.config/claude-rc/$(PROJECT).env.new"; \
	elif [ -f "$(HOME)/.config/claude-rc/$(PROJECT).env" ]; then cp "$(HOME)/.config/claude-rc/$(PROJECT).env" "$(HOME)/.config/claude-rc/$(PROJECT).env.new"; \
	else echo "No services/claude-rc/$(PROJECT).env: copy services/claude-rc/example.env.example to $(HOME)/.config/claude-rc/$(PROJECT).env and adjust it" >&2; exit 1; fi
	@$(VENV)/bin/python scripts/claude_rc.py install-check $(PROJECT) "$(HOME)/.config/claude-rc/$(PROJECT).env.new" || { rm -f "$(HOME)/.config/claude-rc/$(PROJECT).env.new"; exit 1; }
	@install -m 0600 "$(HOME)/.config/claude-rc/$(PROJECT).env.new" "$(HOME)/.config/claude-rc/$(PROJECT).env" && rm -f "$(HOME)/.config/claude-rc/$(PROJECT).env.new"
	@for u in claude-rc@.service claude-rc-failed@.service claude-rc-check.service claude-rc-check.timer claude-rc.slice; do sed -e 's#@REPOSITORY@#$(CURDIR)#g' services/claude-rc/$$u > "$(HOME)/.config/systemd/user/$$u.new" && install -m 0644 "$(HOME)/.config/systemd/user/$$u.new" "$(HOME)/.config/systemd/user/$$u" && rm -f "$(HOME)/.config/systemd/user/$$u.new" || exit 1; done
	@install -d "$(HOME)/.config/systemd/user/claude-rc@$(PROJECT).service.d" && $(VENV)/bin/python scripts/claude_rc.py limits $(PROJECT) > "$(HOME)/.config/systemd/user/claude-rc@$(PROJECT).service.d/limits.conf"
	@systemctl --user daemon-reload
	@systemctl --user is-enabled claude-rc@$(PROJECT).service || true
	@echo "Installed, not enabled. A directory never opened with claude must be trusted once: run claude there by hand."
claude-rc-status:
	@$(VENV)/bin/python scripts/claude_rc.py status $(PROJECT)
claude-rc-check:
	$(VENV)/bin/python tests/claude-rc.py

# The durable export of the work packages (TASK-097; it replaced Plane's export at the cutover), read-only:
# the hierarchy's projects, versions, every work package with its fields, relations, comments and attachments'
# digests, to .local/openproject-export/openproject-export-<UTC>.json and .md. As the lead (OPENPROJECT_LEAD_TOKEN at
# /openproject-lead), or OPENPROJECT_EXPORT_ROLE=reader (OPENPROJECT_READER_TOKEN at /openproject-checks); never the
# administrator's token (refused). A run that cannot read a collection whole writes nothing (exit 1).
OPENPROJECT_EXPORT_ROLE ?= lead
OPENPROJECT_EXPORT_STORE = $(if $(filter reader,$(OPENPROJECT_EXPORT_ROLE)),/openproject-checks,/openproject-lead)
.PHONY: openproject-export openproject-export-check
openproject-export-check:
	$(VENV)/bin/python tests/openproject-export.py

openproject-export:
	@[[ "$(OPENPROJECT_EXPORT_ROLE)" =~ ^(lead|reader)$$ ]] || { echo "OPENPROJECT_EXPORT_ROLE is lead or reader" >&2; exit 1; }
	$(DOKU_SECRETS) run $(OPENPROJECT_EXPORT_STORE) -- env OPENPROJECT_URL=$(OPENPROJECT_URL) $(VENV)/bin/python scripts/openproject-export.py --as $(OPENPROJECT_EXPORT_ROLE)$(OPENPROJECT_CYCLE_PREFIX)

# ─────────────────────────────────────────────
# OpenProject Community Edition (TASK-092): project and work management on k3s (services/openproject), official chart
# `openproject`, shared PostgreSQL, attachments on Garage, the chart's memcached. Installed and kept in sync by Argo CD
# (services/argocd/apps/openproject.yaml pins the chart). People sign in with their Authentik username and password
# over LDAPS (OpenID Connect and SAML are Enterprise features: exception to ADR-017, docs/guides/openproject.md); the
# local administrator and the service accounts stay local. Order of a first installation (the guide's
# "Deployment"): openproject-check, openproject-secrets-init, postgresql-configure, garage-buckets-apply, dns-configure,
# argocd-access, openproject-deploy; then homepage-deploy, observability-agents (probe), observability-configure (alerts).
# ─────────────────────────────────────────────

# renovate: datasource=helm depName=openproject registryUrl=https://charts.openproject.org
OPENPROJECT_CHART_VERSION := 15.0.0
OPENPROJECT_REPO := https://charts.openproject.org
# Store paths: /openproject (secret key base, administrator's password, the Garage key written by garage-buckets-apply),
# /postgresql (the database role's password) and /authentik (the LDAP bind account's password, make authentik-secrets).
OPENPROJECT_SECRET_INPUTS := OPENPROJECT_SECRET_KEY_BASE OPENPROJECT_ADMIN_PASSWORD PG_APP_OPENPROJECT_PASSWORD \
  OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY LDAP_OPENPROJECT_BIND_PASSWORD
# The LDAP outpost's certificate, which OpenProject verifies: copied here by make authentik-deploy (public, not in Git).
OPENPROJECT_LDAP_CERTIFICATE ?= .local/authentik/openproject-ldap.crt

.PHONY: openproject-check openproject-render openproject-secrets-init openproject-secrets openproject-deploy openproject-status

# Offline: checks pins, values, route, secrets wiring and the Make targets; renders the pinned chart where helm and
# the chart download are available (a SKIPPED line otherwise); runs openproject-secrets against a stand-in kubectl.
openproject-check:
	$(VENV)/bin/python tests/openproject.py

# Rewrites tests/fixtures/openproject/rendered.yaml: the pinned chart rendered by helm with services/openproject/values.yaml
# (downloads the chart, reaches no cluster). Run after changing the values or the chart pin, then commit the result.
openproject-render:
	$(VENV)/bin/python tests/openproject.py --write-fixture

# Generates the values the store does not hold yet (never replaces one, never prints one). The administrator's
# password follows OpenProject's default rules (upper, lower, digit, special: --mixed). The Garage key is not
# generated here: garage-buckets-apply creates it and writes it to /openproject.
openproject-secrets-init:
	@test "$(OPENPROJECT_SECRETS_INIT_APPROVED)" = yes || (echo "Approve the creation of the missing OpenProject secrets with OPENPROJECT_SECRETS_INIT_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_APP_OPENPROJECT_PASSWORD
	scripts/ensure-secrets.py /openproject OPENPROJECT_SECRET_KEY_BASE
	scripts/ensure-secrets.py --mixed /openproject OPENPROJECT_ADMIN_PASSWORD

# Writes the four Secrets services/openproject/values.yaml names, from the environment only; values never on a command
# line or in the output (printf is a shell builtin; kubectl reads them from a file descriptor). Only the names are printed.
# openproject-seed-admin also carries the LDAP connection's bind password and the certificate OpenProject verifies the
# LDAP outpost against (OPENPROJECT_SEED_LDAP_AUTHENTIK_*; the rest of the connection is in values.yaml).
#   scripts/secrets.py run /openproject /postgresql /authentik -- make openproject-secrets OPENPROJECT_SECRETS_APPROVED=yes
openproject-secrets:
	@test "$(OPENPROJECT_SECRETS_APPROVED)" = yes || (echo "Approve writing the OpenProject Secrets with OPENPROJECT_SECRETS_APPROVED=yes" >&2; exit 1)
	@for v in $(OPENPROJECT_SECRET_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /openproject, /postgresql and /authentik; make openproject-secrets-init, garage-buckets-apply and authentik-secrets create them)" >&2; exit 1; }; done
	@safe='^[A-Za-z0-9._~-]+$$'; for v in $(OPENPROJECT_SECRET_INPUTS); do \
	  [[ "$${!v}" =~ $$safe ]] || { echo "$$v: letters, digits and . _ ~ - only (the generators write such values)" >&2; exit 1; }; done
	@grep -qs -- '-----BEGIN CERTIFICATE-----' "$(OPENPROJECT_LDAP_CERTIFICATE)" || { echo "No LDAP certificate at $(OPENPROJECT_LDAP_CERTIFICATE): make authentik-deploy copies it from the identity VM" >&2; exit 1; }
	@kubectl --context doku-lab create namespace openproject --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; k="kubectl --context doku-lab -n openproject"; \
	  $$k create secret generic openproject-secret-key-base --dry-run=client -o yaml \
	    --from-env-file=<(printf 'secret-key-base=%s\n' "$$OPENPROJECT_SECRET_KEY_BASE") | $$k apply -f - >/dev/null; \
	  $$k create secret generic openproject-database --dry-run=client -o yaml \
	    --from-env-file=<(printf 'password=%s\n' "$$PG_APP_OPENPROJECT_PASSWORD") | $$k apply -f - >/dev/null; \
	  $$k create secret generic openproject-s3-credentials --dry-run=client -o yaml \
	    --from-env-file=<(printf 'OPENPROJECT_FOG_CREDENTIALS_AWS__ACCESS__KEY__ID=%s\nOPENPROJECT_FOG_CREDENTIALS_AWS__SECRET__ACCESS__KEY=%s\n' \
	      "$$OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID" "$$OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY") | $$k apply -f - >/dev/null; \
	  $$k create secret generic openproject-seed-admin --dry-run=client -o yaml \
	    --from-file=OPENPROJECT_SEED_ADMIN_USER_PASSWORD=<(printf '%s' "$$OPENPROJECT_ADMIN_PASSWORD") \
	    --from-file=OPENPROJECT_SEED_LDAP_AUTHENTIK_BINDPASSWORD=<(printf '%s' "$$LDAP_OPENPROJECT_BIND_PASSWORD") \
	    --from-file=OPENPROJECT_SEED_LDAP_AUTHENTIK_TLS__CERTIFICATE="$(OPENPROJECT_LDAP_CERTIFICATE)" | $$k apply -f - >/dev/null; \
	  echo "secrets openproject-secret-key-base openproject-database openproject-s3-credentials openproject-seed-admin applied"

# Writes the Secrets, then hands OpenProject to Argo CD and waits until it is in sync and healthy (the first sync runs
# the migrations and the seed: several minutes). The database with its extensions (make postgresql-configure) and the
# bucket with its key (make garage-buckets-apply) must exist first, and Argo CD's project must allow the chart
# repository and the namespace (make argocd-access): the target refuses otherwise, before writing anything.
#   scripts/secrets.py run /openproject /postgresql /authentik -- make openproject-deploy OPENPROJECT_DEPLOY_APPROVED=yes
# (/authentik and the certificate copy since the LDAP sign-in, #324: openproject-secrets refuses without them)
openproject-deploy:
	@test "$(OPENPROJECT_DEPLOY_APPROVED)" = yes || (echo "Approve the OpenProject deployment with OPENPROJECT_DEPLOY_APPROVED=yes" >&2; exit 1)
	@set -euo pipefail; p="kubectl --context doku-lab -n argocd get appproject platform -o jsonpath"; \
	  repos=" $$($$p='{.spec.sourceRepos[*]}') "; spaces=" $$($$p='{.spec.destinations[*].namespace}') "; \
	  [[ "$$repos" == *" $(OPENPROJECT_REPO) "* && "$$spaces" == *" openproject "* ]] || { \
	    echo "Argo CD's project platform does not allow $(OPENPROJECT_REPO) and the namespace openproject yet: make argocd-access ARGOCD_ACCESS_APPROVED=yes first" >&2; exit 1; }
	@set -euo pipefail; $(RUN_PREFLIGHT) --values services/openproject/values.yaml --key resources.requests.memory; \
	  $(MAKE) --no-print-directory openproject-secrets OPENPROJECT_SECRETS_APPROVED=yes; \
	  echo "kubectl --context doku-lab apply -f services/argocd/apps/openproject.yaml"; \
	  kubectl --context doku-lab apply -f services/argocd/apps/openproject.yaml; \
	  $(call ARGOCD_WAIT,openproject)

# Read-only: Argo CD's view, the workloads and their resource use, the health check, and /mcp refusing a call without
# a token (expected: HTTP 401). No credential is read.
openproject-status:
	@kubectl --context doku-lab -n argocd get application openproject -o jsonpath='{"application openproject: "}{.status.sync.status}{" "}{.status.health.status}{"\n"}'
	@kubectl --context doku-lab -n openproject get deployments,jobs,pods
	@kubectl --context doku-lab -n openproject top pods || echo "(no resource metrics: metrics-server unavailable)"
	@curl -sS --max-time 15 -o /dev/null -w 'health check: HTTP %{http_code}\n' $(OPENPROJECT_URL)/health_checks/default
	@curl -sS --max-time 15 -o /dev/null -w '/mcp without a token: HTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' \
	  --data '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' $(OPENPROJECT_URL)/mcp

# ─────────────────────────────────────────────
# Penpot (#683): the shared design platform on k3s (services/penpot), official chart, shared PostgreSQL, assets on
# Garage, a Valkey of its own (TASK-072), sign-in through Authentik's OpenID Connect with a local administrator.
# Installed and kept in sync by Argo CD (services/argocd/apps/penpot.yaml pins the chart). Order of a first
# installation: docs/guides/penpot.md, "Deployment runbook" (penpot-render and penpot-check before the merge, then
# penpot-secrets-init, postgresql-configure, garage-buckets-apply, authentik-secrets and authentik-deploy,
# dns-configure, argocd-access, penpot-compat, penpot-deploy, penpot-admin, observability-agents,
# observability-configure).
# ─────────────────────────────────────────────

# renovate: datasource=helm depName=penpot registryUrl=https://helm.penpot.app
PENPOT_CHART_VERSION := 1.17.0
PENPOT_REPO := https://helm.penpot.app
PENPOT_URL ?= https://penpot.doku-lab.net
# Store paths: /penpot (secret key, Valkey password, local administrator's password; the Garage keys penpot-assets and
# penpot-assets-read written by garage-buckets-apply), /postgresql (the database role's password) and /authentik (the
# OIDC client secret, make authentik-secrets).
PENPOT_SECRET_INPUTS := PENPOT_SECRET_KEY PENPOT_VALKEY_PASSWORD PG_APP_PENPOT_PASSWORD \
  PENPOT_ASSETS_ACCESS_KEY_ID PENPOT_ASSETS_SECRET_ACCESS_KEY SSO_PENPOT_CLIENT_SECRET \
  PENPOT_ASSETS_READ_ACCESS_KEY_ID PENPOT_ASSETS_READ_SECRET_ACCESS_KEY
# The compatibility check's disposable database and role (penpot-compat): never penpot.
PENPOT_COMPAT_DATABASE ?= penpot_compat
# The local administrator (penpot-admin). Its address must be one no Authentik account holds: Penpot matches an OIDC
# sign-in to an existing profile by its e-mail (app.auth.oidc, 2.20.0), so an Authentik account with that address
# would sign in as the administrator. Its password is PENPOT_ADMIN_PASSWORD (/penpot).
PENPOT_ADMIN_EMAIL ?=
PENPOT_ADMIN_NAME ?= Penpot administrator
PENPOT_ADMIN_ACTION ?= create
PENPOT_ONEOFF := $(VENV)/bin/python scripts/penpot-oneoff.py
# The restore exercise (#685, penpot-restore-exercise): its throwaway names, checked by scripts/penpot-restore.py guard
# (never penpot, penpot-assets or the namespace penpot), the assets' source (bucket: a read-only copy of the live bucket
# taken now; copy: the copy on backup-pool, services/penpot/assets-backup.yaml), an optional recovery point for the
# assets copy (UTC YYYY-MM-DDTHHMMSSZ: what was removed since then comes back too), the local port of the port-forward,
# an optional point in time for the database (empty: the newest backup), and PENPOT_RESTORE_HOLD=yes to keep everything
# until Enter is pressed, for the browser checks.
PENPOT_RESTORE_DATABASE ?= penpot_restore
PENPOT_RESTORE_NAMESPACE ?= penpot-restore
PENPOT_RESTORE_BUCKET ?= penpot-restore
PENPOT_RESTORE_ASSETS_FROM ?= copy
PENPOT_RESTORE_ASSETS_POINT ?=
PENPOT_RESTORE_PORT ?= 9001
PENPOT_RESTORE_TARGET ?=
PENPOT_RESTORE_HOLD ?=
PENPOT_RESTORE := $(VENV)/bin/python scripts/penpot-restore.py
# From the store: /penpot (the live secret key, the read-only key penpot-assets-read), /garage (the admin token, for the
# throwaway bucket and key), /postgresql (the drill's read-only key and passphrase); the test identity's address and
# password from wherever the lead keeps them.
PENPOT_RESTORE_INPUTS := PENPOT_SECRET_KEY PENPOT_ASSETS_READ_ACCESS_KEY_ID PENPOT_ASSETS_READ_SECRET_ACCESS_KEY GARAGE_ADMIN_TOKEN \
  PENPOT_RESTORE_TEST_EMAIL PENPOT_RESTORE_TEST_PASSWORD $(POSTGRESQL_DRILL_SECRETS)
# The persistence check (#758, scripts/penpot-persistence-check.py): bounded saves on the live instance, in a team and a
# file it creates and deletes, as the test identity (PENPOT_RESTORE_TEST_EMAIL, PENPOT_RESTORE_TEST_PASSWORD), through a
# port-forward to the backend's Service (its API and /metrics) on a local port kubectl chooses and holds
# (scripts/penpot-persistence-forward.sh); what it created is recorded in the state file.
PENPOT_PERSISTENCE_STATE := .local/penpot-persistence/state.json

.PHONY: penpot-check penpot-render penpot-secrets-init penpot-secrets penpot-compat penpot-compat-drop penpot-deploy penpot-admin penpot-status penpot-restore-exercise penpot-restore-cleanup penpot-assets-copy-init penpot-persistence-check penpot-persistence-cleanup

# Offline: pins, values, route, Secrets wiring, network policies, the one-off manifests and the Make targets; checks
# the committed rendering of the chart (tests/fixtures/penpot/rendered.yaml), and renders the pinned chart again where
# helm and the chart download are available (it must then equal the fixture).
penpot-check:
	$(VENV)/bin/python tests/penpot.py
	$(VENV)/bin/python tests/penpot-persistence.py

# Rewrites tests/fixtures/penpot/rendered.yaml: the pinned chart rendered by helm with services/penpot/values.yaml
# (downloads the chart, reaches no cluster). Run after changing the values or the chart pin, then commit the result
# with that change: the validation checks the committed file.
penpot-render:
	$(VENV)/bin/python tests/penpot.py --write-fixture

# Generates the values the store does not hold yet (never replaces one, never prints one). The secret key has 512 bits
# (128 hexadecimal characters), as Penpot recommends. The Garage key is not generated here: garage-buckets-apply
# creates it and writes it to /penpot; the OIDC client secret is authentik-secrets'.
penpot-secrets-init:
	@test "$(PENPOT_SECRETS_INIT_APPROVED)" = yes || (echo "Approve the creation of the missing Penpot secrets with PENPOT_SECRETS_INIT_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_APP_PENPOT_PASSWORD
	scripts/ensure-secrets.py --hex-chars 128 /penpot PENPOT_SECRET_KEY
	scripts/ensure-secrets.py /penpot PENPOT_VALKEY_PASSWORD
	scripts/ensure-secrets.py --mixed /penpot PENPOT_ADMIN_PASSWORD

# Writes the six Secrets services/penpot/values.yaml, access.yaml and assets-backup.yaml name (penpot-assets-read: the
# read-only key of the assets copy, #685), in the namespace penpot, from the
# environment only; values never on a command line or in the output (printf is a shell builtin; kubectl reads them
# from a file descriptor). Only the names are printed.
#   scripts/secrets.py run /penpot /postgresql /authentik -- make penpot-secrets PENPOT_SECRETS_APPROVED=yes
penpot-secrets:
	@test "$(PENPOT_SECRETS_APPROVED)" = yes || (echo "Approve writing the Penpot Secrets with PENPOT_SECRETS_APPROVED=yes" >&2; exit 1)
	@for v in $(PENPOT_SECRET_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /penpot, /postgresql and /authentik; make penpot-secrets-init, garage-buckets-apply and authentik-secrets create them)" >&2; exit 1; }; done
	@safe='^[A-Za-z0-9._~-]+$$'; for v in $(PENPOT_SECRET_INPUTS); do \
	  [[ "$${!v}" =~ $$safe ]] || { echo "$$v: letters, digits and . _ ~ - only (the generators write such values)" >&2; exit 1; }; done
	@kubectl --context doku-lab create namespace penpot --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; k="kubectl --context doku-lab -n penpot"; \
	  $$k create secret generic penpot-secrets --dry-run=client -o yaml \
	    --from-env-file=<(printf 'secret-key=%s\n' "$$PENPOT_SECRET_KEY") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-database --dry-run=client -o yaml \
	    --from-env-file=<(printf 'uri=postgresql://192.168.0.60:5432/penpot?sslmode=require\nusername=penpot\npassword=%s\n' "$$PG_APP_PENPOT_PASSWORD") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-valkey --dry-run=client -o yaml \
	    --from-env-file=<(printf 'password=%s\nuri=redis://:%s@penpot-valkey:6379/0\n' "$$PENPOT_VALKEY_PASSWORD" "$$PENPOT_VALKEY_PASSWORD") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-s3 --dry-run=client -o yaml \
	    --from-env-file=<(printf 'access-key-id=%s\nsecret-access-key=%s\n' "$$PENPOT_ASSETS_ACCESS_KEY_ID" "$$PENPOT_ASSETS_SECRET_ACCESS_KEY") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-oidc --dry-run=client -o yaml \
	    --from-env-file=<(printf 'client-id=penpot\nclient-secret=%s\n' "$$SSO_PENPOT_CLIENT_SECRET") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-assets-read --dry-run=client -o yaml \
	    --from-env-file=<(printf 'access-key-id=%s\nsecret-access-key=%s\n' "$$PENPOT_ASSETS_READ_ACCESS_KEY_ID" "$$PENPOT_ASSETS_READ_SECRET_ACCESS_KEY") | $$k apply -f - >/dev/null; \
	  echo "secrets penpot-secrets penpot-database penpot-valkey penpot-s3 penpot-oidc penpot-assets-read applied in penpot"

# The operator's condition before the first sync (#695): Penpot 2.20.0's migrations and start-up against the shared
# PostgreSQL 18 and against Valkey 9.1, on disposable resources only (runbook step 8). In order:
#   1. the disposable role and database penpot_compat on the primary (ansible/playbooks/penpot-scratch-database.yml),
#      with a throwaway password generated here and never stored;
#   2. the namespace penpot-compat with three Secrets of throwaway values (secret key, database, Valkey: no Garage key,
#      no OIDC client), its own Valkey and the backend Deployment the chart renders, as a one-off
#      (scripts/penpot-oneoff.py compat);
#   3. waits for both, prints the Valkey version and its connected clients and the backend's log lines about
#      migrations, the database and Valkey;
#   4. always, pass or fail: the backend's log saved to .local/penpot-compat/, the namespace removed, then the
#      database and the role dropped. A failure exits 1 after that cleanup.
# Needs no secret from the store: the database is reached through the members' local socket (the access of
# postgresql-configure), every value in the cluster is generated for this run. The database penpot is never touched.
#   make penpot-compat PENPOT_COMPAT_APPROVED=yes
penpot-compat:
	@test "$(PENPOT_COMPAT_APPROVED)" = yes || (echo "Approve the compatibility check (disposable database $(PENPOT_COMPAT_DATABASE), namespace penpot-compat) with PENPOT_COMPAT_APPROVED=yes" >&2; exit 1)
	@test "$(PENPOT_COMPAT_DATABASE)" = penpot_compat || { echo "PENPOT_COMPAT_DATABASE must be penpot_compat: the check never runs on the database penpot or any other" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(POSTGRESQL_INVENTORY); set -euo pipefail; \
	  manifests="$$(mktemp)"; logs="$(CURDIR)/.local/penpot-compat/backend-$$(date -u +%Y%m%dT%H%M%SZ).log"; mkdir -p "$(CURDIR)/.local/penpot-compat"; \
	  k="kubectl --context doku-lab -n penpot-compat"; \
	  database() { ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/penpot-scratch-database.yml -e penpot_scratch_name=$(PENPOT_COMPAT_DATABASE) -e penpot_scratch_action=$$1; }; \
	  cleanup() { rc=$$?; set +e; \
	    $$k logs deployment/penpot-compat-backend --tail=-1 > "$$logs" 2>&1 && echo "penpot-compat: the backend's log is in $$logs"; \
	    if kubectl --context doku-lab delete namespace penpot-compat --ignore-not-found --wait=true --timeout=300s >/dev/null; then \
	      echo "penpot-compat: namespace penpot-compat removed"; \
	    else echo "penpot-compat: removing the namespace penpot-compat failed or timed out: check it with kubectl --context doku-lab get namespace penpot-compat and delete it" >&2; rc=1; fi; \
	    if out="$$(database drop 2>&1)"; then echo "penpot-compat: database and role $(PENPOT_COMPAT_DATABASE) dropped"; \
	    else printf '%s\n' "$$out" >&2; echo "penpot-compat: dropping the database $(PENPOT_COMPAT_DATABASE) failed (Ansible's output above): run make penpot-compat-drop PENPOT_COMPAT_APPROVED=yes" >&2; rc=1; fi; \
	    rm -f "$$manifests"; exit $$rc; }; \
	  helm template penpot penpot --repo $(PENPOT_REPO) --version $(PENPOT_CHART_VERSION) -n penpot -f services/penpot/values.yaml \
	    --show-only templates/backend-deployment.yml | $(PENPOT_ONEOFF) compat > "$$manifests"; \
	  gen() { $(VENV)/bin/python -c 'import secrets; print(secrets.token_hex(32))'; }; \
	  PENPOT_SCRATCH_DB_PASSWORD="$$(gen)"; export PENPOT_SCRATCH_DB_PASSWORD; key="$$(gen)$$(gen)"; valkey="$$(gen)"; \
	  trap cleanup EXIT; \
	  database create; \
	  kubectl --context doku-lab create namespace penpot-compat --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null; \
	  $$k create secret generic penpot-secrets --dry-run=client -o yaml \
	    --from-env-file=<(printf 'secret-key=%s\n' "$$key") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-database --dry-run=client -o yaml \
	    --from-env-file=<(printf 'uri=postgresql://192.168.0.60:5432/$(PENPOT_COMPAT_DATABASE)?sslmode=require\nusername=$(PENPOT_COMPAT_DATABASE)\npassword=%s\n' "$$PENPOT_SCRATCH_DB_PASSWORD") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-valkey --dry-run=client -o yaml \
	    --from-env-file=<(printf 'password=%s\nuri=redis://:%s@penpot-valkey:6379/0\n' "$$valkey" "$$valkey") | $$k apply -f - >/dev/null; \
	  echo "secrets penpot-secrets penpot-database penpot-valkey applied in penpot-compat (throwaway values)"; \
	  kubectl --context doku-lab apply -f "$$manifests"; \
	  if ! $$k rollout status deployment/penpot-valkey --timeout=180s || ! $$k rollout status deployment/penpot-compat-backend --timeout=600s; then \
	    echo "penpot-compat: FAIL, the backend did not become ready (its log is saved, then the namespace is removed: no restart loop stays on the shared PostgreSQL)" >&2; exit 1; fi; \
	  $$k exec deployment/penpot-valkey -- sh -c 'export REDISCLI_AUTH="$$VALKEY_PASSWORD" VALKEYCLI_AUTH="$$VALKEY_PASSWORD"; valkey-cli info server | grep -E "^valkey_version:"; valkey-cli info clients | grep -E "^connected_clients:"'; \
	  $$k logs deployment/penpot-compat-backend | grep -Ei 'migrat|postgres|redis|valkey|error' | tail -n 40 || true; \
	  echo "penpot-compat: PASS, the backend started and is ready on PostgreSQL and Valkey (lines above); record the result on #683"

# The way out when penpot-compat could not drop its database (the members unreachable at that moment): drops the
# database and the role penpot_compat, nothing else.
penpot-compat-drop:
	@test "$(PENPOT_COMPAT_APPROVED)" = yes || (echo "Approve dropping the disposable database penpot_compat with PENPOT_COMPAT_APPROVED=yes" >&2; exit 1)
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(POSTGRESQL_INVENTORY); ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/penpot-scratch-database.yml -e penpot_scratch_name=penpot_compat -e penpot_scratch_action=drop

# The restore exercise (#685; docs/guides/penpot.md, "Backup and recovery"): Penpot's database from pgBackRest and its
# assets from the live bucket's read-only copy, restored into throwaway resources only, a throwaway Penpot pointed at
# both, the synthetic file checked. In order, each step timed:
#   1. the restore drill (postgresql-restore-drill, into the disposable VM DISPOSABLE_NAME: make disposable-vm-up first,
#      disposable-vm-down after) restores the newest backup, or PENPOT_RESTORE_TARGET, and dumps the database penpot
#      from that restored copy to .local/penpot-restore/; nothing is read from the live database;
#   2. the role and database penpot_restore on the primary, the dump loaded into it, the synthetic file inventoried
#      (ansible/playbooks/penpot-scratch-database.yml);
#   3. the throwaway bucket and key penpot-restore (scripts/penpot-restore.py bucket-create), the namespace
#      penpot-restore with its Secrets (the live secret key from the store, the throwaway database, Valkey and bucket),
#      the assets copied into the bucket by the Job of services/penpot/restore-copy.yaml (source: the live bucket, read
#      with the read-only key penpot-assets-read);
#   4. the restored Penpot (backend, frontend, Valkey; scripts/penpot-restore.py manifests) until ready;
#   5. a port-forward to its frontend on localhost:PENPOT_RESTORE_PORT and the API checks of the synthetic file
#      (scripts/penpot-restore.py check, against .local/penpot-restore/expect.json); with PENPOT_RESTORE_HOLD=yes it
#      then waits for Enter, for the browser checks of the guide;
#   always, pass or fail: the logs saved to .local/penpot-restore/, the namespace and the volume penpot-restore-copy
#   removed, the bucket emptied and removed with its key, the database and role dropped, the dump and the inventory
#   deleted; a failure exits 1 after that.
# Never writes to the database penpot, the bucket penpot-assets or the namespace penpot: refused by name before
# anything runs, and the read-only key cannot write the live bucket.
#   scripts/secrets.py run /postgresql /penpot /garage -- make penpot-restore-exercise PENPOT_RESTORE_APPROVED=yes \
#     DISPOSABLE_NAME=lab-disp-0N   (PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD in the environment)
penpot-restore-exercise:
	@test "$(PENPOT_RESTORE_APPROVED)" = yes || (echo "Approve the restore exercise (throwaway database $(PENPOT_RESTORE_DATABASE), namespace $(PENPOT_RESTORE_NAMESPACE), bucket $(PENPOT_RESTORE_BUCKET)) with PENPOT_RESTORE_APPROVED=yes" >&2; exit 1)
	@$(PENPOT_RESTORE) guard "$(PENPOT_RESTORE_DATABASE)" "$(PENPOT_RESTORE_NAMESPACE)" "$(PENPOT_RESTORE_BUCKET)"
	@case "$(PENPOT_RESTORE_ASSETS_FROM)" in bucket|copy) ;; *) echo "PENPOT_RESTORE_ASSETS_FROM is copy (the copy on backup-pool) or bucket (a read-only copy of the live bucket)" >&2; exit 1;; esac
	@case "$(PENPOT_RESTORE_ASSETS_POINT)" in "") ;; [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) test "$(PENPOT_RESTORE_ASSETS_FROM)" = copy || { echo "PENPOT_RESTORE_ASSETS_POINT is for PENPOT_RESTORE_ASSETS_FROM=copy only" >&2; exit 1; };; *) echo "PENPOT_RESTORE_ASSETS_POINT is empty or UTC YYYY-MM-DDTHHMMSSZ" >&2; exit 1;; esac
	@case "$(DISPOSABLE_NAME)" in lab-disp-0[1-4]) ;; *) echo "DISPOSABLE_NAME is the disposable VM the drill restores into: lab-disp-01..04 (make disposable-vm-up)" >&2; exit 1;; esac
	@case "$(PENPOT_RESTORE_PORT)" in [1-9][0-9][0-9][0-9]|[1-5][0-9][0-9][0-9][0-9]) ;; *) echo "PENPOT_RESTORE_PORT is a local port from 1000 to 59999" >&2; exit 1;; esac
	@test -f .local/penpot-restore/expect.json || { echo "Write .local/penpot-restore/expect.json first: the synthetic file's team, name, pages and images (docs/guides/penpot.md)" >&2; exit 1; }
	@for v in $(PENPOT_RESTORE_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /postgresql, /penpot and /garage; the test identity's address and password)" >&2; exit 1; }; done
	@safe='^[A-Za-z0-9._~-]+$$'; for v in PENPOT_SECRET_KEY PENPOT_ASSETS_READ_ACCESS_KEY_ID PENPOT_ASSETS_READ_SECRET_ACCESS_KEY; do \
	  [[ "$${!v}" =~ $$safe ]] || { echo "$$v: letters, digits and . _ ~ - only (the generators write such values)" >&2; exit 1; }; done
	@pv="$$(kubectl --context doku-lab get persistentvolume penpot-restore-copy --ignore-not-found -o name)" || { echo "penpot-restore: the cluster's volumes cannot be read" >&2; exit 1; }; \
	  test -z "$$pv" || { echo "penpot-restore: the volume penpot-restore-copy is left from an earlier run (it keeps its old claim, the new one would stay Pending): make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(POSTGRESQL_INVENTORY); \
	  dir="$(CURDIR)/.local/penpot-restore"; run="$$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$$dir"; \
	  dump="$$dir/penpot-$$run.dump"; facts="$$dir/inventory-$$run.json"; vars="$$dir/vars-$$run.json"; keyfile="$$dir/key-$$run.env"; logs="$$dir/logs-$$run"; \
	  ns="$(PENPOT_RESTORE_NAMESPACE)"; k="kubectl --context doku-lab -n $$ns"; pf=""; start=$$(date +%s); last=$$start; times=""; \
	  mark() { now=$$(date +%s); times="$$times$$1 $$((now - last)) s, "; echo "penpot-restore: $$1 took $$((now - last)) s"; last=$$now; }; \
	  database() { action=$$1; shift; ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/penpot-scratch-database.yml \
	    -e penpot_scratch_name=$(PENPOT_RESTORE_DATABASE) -e penpot_scratch_action=$$action "$$@"; }; \
	  cleanup() { rc=$$?; set +e; \
	    if [ -n "$$pf" ]; then kill "$$pf" 2>/dev/null; fi; \
	    mkdir -p "$$logs"; for w in deployment/penpot-backend deployment/penpot-frontend job/penpot-restore-copy; do \
	      $$k logs "$$w" --tail=-1 > "$$logs/$${w#*/}.log" 2>&1; done; echo "penpot-restore: logs in $$logs"; \
	    if kubectl --context doku-lab delete namespace "$$ns" --ignore-not-found --wait=true --timeout=300s >/dev/null; then echo "penpot-restore: namespace $$ns removed"; \
	    else echo "penpot-restore: removing the namespace $$ns failed or timed out: make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes" >&2; rc=1; fi; \
	    if kubectl --context doku-lab delete persistentvolume penpot-restore-copy --ignore-not-found --wait=true --timeout=120s >/dev/null; then echo "penpot-restore: volume penpot-restore-copy removed"; \
	    else echo "penpot-restore: removing the volume penpot-restore-copy failed: make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes" >&2; rc=1; fi; \
	    if ! $(PENPOT_RESTORE) bucket-delete; then echo "penpot-restore: removing the bucket $(PENPOT_RESTORE_BUCKET) failed: make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes" >&2; rc=1; fi; \
	    if out="$$(database drop 2>&1)"; then echo "penpot-restore: database and role $(PENPOT_RESTORE_DATABASE) dropped"; \
	    else printf '%s\n' "$$out" >&2; echo "penpot-restore: dropping the database $(PENPOT_RESTORE_DATABASE) failed (Ansible's output above): make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes" >&2; rc=1; fi; \
	    rm -f "$$dump" "$$facts" "$$vars" "$$keyfile"; \
	    echo "penpot-restore: $${times}total $$(( $$(date +%s) - start )) s"; exit $$rc; }; \
	  trap cleanup EXIT; \
	  echo "penpot-restore: 1/5 the database penpot from pgBackRest, restored into $(DISPOSABLE_NAME) and dumped from there"; \
	  $(MAKE) --no-print-directory postgresql-restore-drill POSTGRESQL_RESTORE_DRILL_APPROVED=yes DISPOSABLE_NAME=$(DISPOSABLE_NAME) \
	    POSTGRESQL_RESTORE_TARGET='$(PENPOT_RESTORE_TARGET)' POSTGRESQL_RESTORE_DUMP_DATABASE=penpot POSTGRESQL_RESTORE_DUMP_DEST="$$dump"; \
	  mark "database restored from pgBackRest and dumped"; \
	  echo "penpot-restore: 2/5 the dump into the throwaway database $(PENPOT_RESTORE_DATABASE)"; \
	  gen() { $(VENV)/bin/python -c 'import secrets; print(secrets.token_hex(32))'; }; \
	  PENPOT_SCRATCH_DB_PASSWORD="$$(gen)"; export PENPOT_SCRATCH_DB_PASSWORD; valkey="$$(gen)"; \
	  $(VENV)/bin/python -c 'import json, sys; e = json.load(open(sys.argv[1])); json.dump({"penpot_scratch_dump": sys.argv[2], "penpot_scratch_inventory": sys.argv[3], "penpot_scratch_file": e["file"]}, open(sys.argv[4], "w"))' \
	    .local/penpot-restore/expect.json "$$dump" "$$facts" "$$vars"; \
	  database create; \
	  database load -e "@$$vars"; \
	  mark "dump loaded into $(PENPOT_RESTORE_DATABASE)"; \
	  echo "penpot-restore: 3/5 the throwaway bucket, the namespace $$ns and the assets copied into the bucket"; \
	  $(PENPOT_RESTORE) bucket-create "$$keyfile"; \
	  kubectl --context doku-lab create namespace "$$ns" --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null; \
	  $$k create secret generic penpot-secrets --dry-run=client -o yaml \
	    --from-env-file=<(printf 'secret-key=%s\n' "$$PENPOT_SECRET_KEY") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-database --dry-run=client -o yaml \
	    --from-env-file=<(printf 'uri=postgresql://192.168.0.60:5432/$(PENPOT_RESTORE_DATABASE)?sslmode=require\nusername=$(PENPOT_RESTORE_DATABASE)\npassword=%s\n' "$$PENPOT_SCRATCH_DB_PASSWORD") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-valkey --dry-run=client -o yaml \
	    --from-env-file=<(printf 'password=%s\nuri=redis://:%s@penpot-valkey:6379/0\n' "$$valkey" "$$valkey") | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-s3 --dry-run=client -o yaml --from-env-file="$$keyfile" | $$k apply -f - >/dev/null; \
	  $$k create secret generic penpot-restore-source --dry-run=client -o yaml \
	    --from-env-file=<(printf 'access-key-id=%s\nsecret-access-key=%s\n' "$$PENPOT_ASSETS_READ_ACCESS_KEY_ID" "$$PENPOT_ASSETS_READ_SECRET_ACCESS_KEY") | $$k apply -f - >/dev/null; \
	  echo "secrets penpot-secrets penpot-database penpot-valkey penpot-s3 penpot-restore-source applied in $$ns"; \
	  copy="$$($(PENPOT_RESTORE) copy-job $(PENPOT_RESTORE_ASSETS_FROM) "$$facts" $(PENPOT_RESTORE_ASSETS_POINT))" || { \
	    echo "penpot-restore: FAIL, the copy Job was refused (the reason above)" >&2; exit 1; }; \
	  printf '%s\n' "$$copy" | kubectl --context doku-lab apply -f -; \
	  if ! $$k wait job/penpot-restore-copy --for=condition=Complete --timeout=1800s; then \
	    echo "penpot-restore: FAIL, the assets copy did not complete (its log is saved)" >&2; exit 1; fi; \
	  $$k logs job/penpot-restore-copy --tail=20 || true; \
	  mark "assets copied into $(PENPOT_RESTORE_BUCKET)"; \
	  echo "penpot-restore: 4/5 the restored Penpot"; \
	  $(PENPOT_RESTORE) manifests "http://localhost:$(PENPOT_RESTORE_PORT)" | kubectl --context doku-lab apply -f -; \
	  if ! $$k rollout status deployment/penpot-valkey --timeout=180s || ! $$k rollout status deployment/penpot-backend --timeout=600s \
	    || ! $$k rollout status deployment/penpot-frontend --timeout=300s; then \
	    echo "penpot-restore: FAIL, the restored Penpot did not become ready (its logs are saved)" >&2; exit 1; fi; \
	  mark "restored Penpot ready"; \
	  echo "penpot-restore: 5/5 the synthetic file through the API, at http://localhost:$(PENPOT_RESTORE_PORT)"; \
	  $$k port-forward service/penpot-frontend $(PENPOT_RESTORE_PORT):8080 >/dev/null 2>&1 & pf=$$!; \
	  for i in $$(seq 1 30); do curl -sS --max-time 2 -o /dev/null "http://localhost:$(PENPOT_RESTORE_PORT)/" 2>/dev/null && break; sleep 1; done; \
	  $(PENPOT_RESTORE) check "http://localhost:$(PENPOT_RESTORE_PORT)" "$$facts" .local/penpot-restore/expect.json; \
	  mark "API checks"; \
	  if [ "$(PENPOT_RESTORE_HOLD)" = yes ]; then \
	    echo "penpot-restore: the browser checks now, at http://localhost:$(PENPOT_RESTORE_PORT) (docs/guides/penpot.md); press Enter to remove everything"; \
	    read -r _ < /dev/tty; mark "browser checks"; fi; \
	  echo "penpot-restore: PASS, the synthetic file restored from the backups opens with its pages and images (lines above); record the times on #685"

# The marker of Penpot's assets copy (#685), once, after the NAS apply created the dataset and Argo CD bound the claim
# penpot-assets-copy (docs/guides/penpot.md, "Putting the copy in place"): the one-off Job of
# services/penpot/assets-copy-init.yaml mounts the claim and writes .penpot-assets-copy only when the mounted
# filesystem's size is the dataset's quota (the child dataset is mounted, not the parent's directory) and the directory
# is empty; already there: nothing written. The Job is removed at the end, pass or fail. Reaches the cluster.
#   make penpot-assets-copy-init PENPOT_ASSETS_COPY_INIT_APPROVED=yes
penpot-assets-copy-init:
	@test "$(PENPOT_ASSETS_COPY_INIT_APPROVED)" = yes || (echo "Approve writing the marker of Penpot's assets copy (one-off Job penpot-assets-copy-init in penpot) with PENPOT_ASSETS_COPY_INIT_APPROVED=yes" >&2; exit 1)
	@set -uo pipefail; k="kubectl --context doku-lab -n penpot"; \
	  phase="$$($$k get persistentvolumeclaim penpot-assets-copy -o jsonpath='{.status.phase}')" || exit 1; \
	  test "$$phase" = Bound || { echo "The claim penpot-assets-copy is $${phase:-absent}, not Bound: the NAS apply and the Argo CD applications storage and penpot first" >&2; exit 1; }; \
	  $$k delete job penpot-assets-copy-init --ignore-not-found --wait=true >/dev/null || exit 1; \
	  $$k apply -f services/penpot/assets-copy-init.yaml >/dev/null || exit 1; \
	  rc=1; for i in $$(seq 1 150); do \
	    s="$$($$k get job penpot-assets-copy-init -o jsonpath='{.status.succeeded}/{.status.failed}')"; \
	    case "$$s" in 1/*) rc=0; break;; */1) break;; esac; sleep 2; done; \
	  $$k logs job/penpot-assets-copy-init --tail=20 || true; \
	  $$k delete job penpot-assets-copy-init --ignore-not-found >/dev/null; \
	  if [ $$rc -eq 0 ]; then echo "penpot-assets-copy-init: the marker is in place (the Job's log above)"; \
	  else echo "penpot-assets-copy-init: FAIL, no marker written (a REFUSED line above says why; no line: the pod did not start within 5 minutes)" >&2; fi; \
	  exit $$rc

# The way out when penpot-restore-exercise could not remove what it created (a cluster, Garage or the members
# unreachable at that moment): the namespace penpot-restore, the volume penpot-restore-copy (the copy's export, read
# only; deleting it removes nothing on the NAS), the throwaway bucket and key, the database and role penpot_restore;
# what is already gone is skipped. Nothing else.
#   scripts/secrets.py run /garage -- make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes
penpot-restore-cleanup:
	@test "$(PENPOT_RESTORE_APPROVED)" = yes || (echo "Approve removing the restore exercise's throwaway resources with PENPOT_RESTORE_APPROVED=yes" >&2; exit 1)
	@$(PENPOT_RESTORE) guard "$(PENPOT_RESTORE_DATABASE)" "$(PENPOT_RESTORE_NAMESPACE)" "$(PENPOT_RESTORE_BUCKET)"
	@test -n "$${GARAGE_ADMIN_TOKEN:-}" || { echo "Set GARAGE_ADMIN_TOKEN in the environment (store path /garage)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(POSTGRESQL_INVENTORY); rc=0; \
	  kubectl --context doku-lab delete namespace "$(PENPOT_RESTORE_NAMESPACE)" --ignore-not-found --wait=true --timeout=300s || rc=1; \
	  kubectl --context doku-lab delete persistentvolume penpot-restore-copy --ignore-not-found --wait=true --timeout=120s || rc=1; \
	  $(PENPOT_RESTORE) bucket-delete || rc=1; \
	  ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/penpot-scratch-database.yml \
	    -e penpot_scratch_name=$(PENPOT_RESTORE_DATABASE) -e penpot_scratch_action=drop || rc=1; \
	  exit $$rc

# The persistence check (#758): bounded saves through update-file in a team and file of its own, with the backend's heap
# (jcmd GC.heap_info, GC.run, VM.flags), working set and node memory around each step; a table of counts and sizes. It
# writes to the live database (its own team and file, deleted at the end) and requests a full collection in the
# backend around each step (eight times): run it at a quiet time. docs/guides/penpot.md, "Persistence check".
# The test identity: PENPOT_MCP_TEST_EMAIL and PENPOT_MCP_TEST_PASSWORD (/penpot), or the restore exercise's
# PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD.
#   scripts/secrets.py run /penpot -- make penpot-persistence-check PENPOT_PERSISTENCE_APPROVED=yes
penpot-persistence-check:
	@test "$(PENPOT_PERSISTENCE_APPROVED)" = yes || (echo "Approve the persistence check (a team and file of its own on the live Penpot, deleted at the end; a full collection in the backend around each step) with PENPOT_PERSISTENCE_APPROVED=yes" >&2; exit 1)
	@{ test -n "$${PENPOT_MCP_TEST_EMAIL:-}" -a -n "$${PENPOT_MCP_TEST_PASSWORD:-}"; } || { test -n "$${PENPOT_RESTORE_TEST_EMAIL:-}" -a -n "$${PENPOT_RESTORE_TEST_PASSWORD:-}"; } || { echo "Set PENPOT_MCP_TEST_EMAIL and PENPOT_MCP_TEST_PASSWORD (the test identity, /penpot: scripts/secrets.py run /penpot -- make ...), or PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD" >&2; exit 1; }
	@if [ ! -x "$(VENV)/bin/python" ]; then $(MAKE) setup-controller; fi
	@mkdir -p .local/penpot-persistence
	@scripts/penpot-persistence-forward.sh $(VENV)/bin/python run $(PENPOT_PERSISTENCE_STATE)

# Deletes the team and file a run recorded in the state file and could not delete itself; nothing else.
penpot-persistence-cleanup:
	@test "$(PENPOT_PERSISTENCE_APPROVED)" = yes || (echo "Approve deleting the persistence check's leftovers with PENPOT_PERSISTENCE_APPROVED=yes" >&2; exit 1)
	@test -f $(PENPOT_PERSISTENCE_STATE) || { echo "No state file $(PENPOT_PERSISTENCE_STATE): a team named persistence-check without one is deleted by hand" >&2; exit 1; }
	@scripts/penpot-persistence-forward.sh $(VENV)/bin/python cleanup $(PENPOT_PERSISTENCE_STATE)

# Writes the Secrets, then hands Penpot to Argo CD and waits until it is in sync and healthy. Refuses before writing
# anything unless Argo CD's project allows the chart repository and the namespace (make argocd-access). Run only after
# penpot-compat passed and its result is recorded on #683 (the operator's condition). The first sync runs every
# migration on the empty database penpot.
#   scripts/secrets.py run /penpot /postgresql /authentik -- make penpot-deploy PENPOT_DEPLOY_APPROVED=yes
penpot-deploy:
	@test "$(PENPOT_DEPLOY_APPROVED)" = yes || (echo "Approve the Penpot deployment with PENPOT_DEPLOY_APPROVED=yes" >&2; exit 1)
	@set -euo pipefail; p="kubectl --context doku-lab -n argocd get appproject platform -o jsonpath"; \
	  repos=" $$($$p='{.spec.sourceRepos[*]}') "; spaces=" $$($$p='{.spec.destinations[*].namespace}') "; \
	  [[ "$$repos" == *" $(PENPOT_REPO) "* && "$$spaces" == *" penpot "* ]] || { \
	    echo "Argo CD's project platform does not allow $(PENPOT_REPO) and the namespace penpot yet: make argocd-access ARGOCD_ACCESS_APPROVED=yes first" >&2; exit 1; }
	@set -euo pipefail; $(RUN_PREFLIGHT) --values services/penpot/values.yaml --key backend.resources.requests.memory; \
	  $(MAKE) --no-print-directory penpot-secrets PENPOT_SECRETS_APPROVED=yes; \
	  echo "kubectl --context doku-lab apply -f services/argocd/apps/penpot.yaml"; \
	  kubectl --context doku-lab apply -f services/argocd/apps/penpot.yaml; \
	  $(call ARGOCD_WAIT,penpot)

# The local administrator (ADR-017): a one-off pod with the backend's own environment and the REPL manage.py needs
# (scripts/penpot-oneoff.py admin: enable-prepl-server, bound to localhost inside that pod), removed afterwards.
# PENPOT_ADMIN_ACTION=create makes the profile, =reset sets the password of an existing one again (the way back for a
# locked-out administrator; no mail exists). The password goes to manage.py on its standard input, never on a command
# line. PENPOT_ADMIN_EMAIL: an address no Authentik account holds (see the variable); it is not printed, so the
# output can be recorded on the work package.
#   scripts/secrets.py run /penpot -- make penpot-admin PENPOT_ADMIN_APPROVED=yes PENPOT_ADMIN_EMAIL=<address>
penpot-admin:
	@test "$(PENPOT_ADMIN_APPROVED)" = yes || (echo "Approve the local administrator's $(PENPOT_ADMIN_ACTION) with PENPOT_ADMIN_APPROVED=yes" >&2; exit 1)
	@test -n "$(PENPOT_ADMIN_EMAIL)" || { echo "Set PENPOT_ADMIN_EMAIL=<an address no Authentik account holds>" >&2; exit 1; }
	@test -n "$${PENPOT_ADMIN_PASSWORD:-}" || { echo "Set PENPOT_ADMIN_PASSWORD in the environment (store path /penpot, make penpot-secrets-init)" >&2; exit 1; }
	@case "$(PENPOT_ADMIN_ACTION)" in create|reset) ;; *) echo "PENPOT_ADMIN_ACTION must be create or reset" >&2; exit 1;; esac
	@set -euo pipefail; k="kubectl --context doku-lab -n penpot"; \
	  case "$(PENPOT_ADMIN_ACTION)" in create) action=(create-profile --skip-tutorial --skip-walkthrough -n "$(PENPOT_ADMIN_NAME)");; *) action=(update-profile);; esac; \
	  trap '$$k delete pod penpot-admin-once --ignore-not-found --wait=false >/dev/null' EXIT; \
	  $$k get deployment penpot-backend -o json | $(PENPOT_ONEOFF) admin | $$k apply -f -; \
	  $$k wait pod/penpot-admin-once --for=condition=Ready --timeout=600s; \
	  $$k exec -i penpot-admin-once -- python3 manage.py "$${action[@]}" -e "$(PENPOT_ADMIN_EMAIL)" < <(printf '%s\n' "$$PENPOT_ADMIN_PASSWORD") >/dev/null; \
	  echo "penpot-admin: $(PENPOT_ADMIN_ACTION) done for the local administrator; the one-off pod is removed"

# Read-only: Argo CD's view, the workloads and their resource use, the sign-in page and the backend's readiness through
# the route. No credential is read.
penpot-status:
	@kubectl --context doku-lab -n argocd get application penpot -o jsonpath='{"application penpot: "}{.status.sync.status}{" "}{.status.health.status}{"\n"}'
	@kubectl --context doku-lab -n penpot get deployments,pods
	@kubectl --context doku-lab -n penpot top pods || echo "(no resource metrics: metrics-server unavailable)"
	@curl -sS --max-time 15 -o /dev/null -w 'sign-in page: HTTP %{http_code}\n' $(PENPOT_URL)/
	@curl -sS --max-time 15 -o /dev/null -w 'backend readiness (/readyz through the route): HTTP %{http_code}\n' $(PENPOT_URL)/readyz

# ─────────────────────────────────────────────
# NetBox (M013, ADR-016): inventory and IPAM on k3s (services/netbox), official chart, shared PostgreSQL.
# Installed and kept in sync by Argo CD (services/argocd/apps/netbox.yaml pins the chart). Nothing below is
# needed to build or rebuild the platform: every root keeps its own variables and inventory, NetBox is
# populated from them.
# ─────────────────────────────────────────────

NETBOX_SECRET_INPUTS := NETBOX_SECRET_KEY NETBOX_API_TOKEN_PEPPER NETBOX_SUPERUSER_PASSWORD NETBOX_VALKEY_PASSWORD PG_APP_NETBOX_PASSWORD SSO_NETBOX_CLIENT_SECRET
NETBOX_SYNC := $(VENV)/bin/python scripts/netbox-sync.py

.PHONY: netbox-autosync netbox-autosync-install topology-model-print
.PHONY: netbox-check netbox-deploy netbox-identities netbox-discover netbox-discover-hardware netbox-discover-tailscale netbox-plan netbox-apply netbox-repurpose netbox-machine netbox-prune netbox-inventory netbox-export netbox-docs

# Offline: renders the pinned chart with our values (needs the chart download) and runs the inventory
# reconciliation against an in-memory NetBox.
netbox-check:
	$(VENV)/bin/python tests/netbox.py

# Writes the Secret NetBox needs, then hands NetBox to Argo CD and waits until it is in sync and healthy. The
# values come from the environment only and go straight into the Kubernetes Secrets (never printed).
# api_token stays empty: the image creates no token for the superuser; `make netbox-identities` provisions
# short-lived ones from the password when it needs them.
#   scripts/secrets.py run /netbox /postgresql /authentik -- make netbox-deploy NETBOX_DEPLOY_APPROVED=yes
netbox-deploy:
	@test "$(NETBOX_DEPLOY_APPROVED)" = yes || (echo "Approve the NetBox deployment with NETBOX_DEPLOY_APPROVED=yes" >&2; exit 1)
	@for v in $(NETBOX_SECRET_INPUTS); do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /netbox, /postgresql and /authentik)" >&2; exit 1; }; done
	@kubectl --context doku-lab create namespace netbox --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; kubectl --context doku-lab -n netbox create secret generic netbox-secrets --dry-run=client -o yaml \
	  --from-env-file=<(printf 'secret_key=%s\napi_token_peppers={"1":"%s"}\nemail_password=\nusername=admin\nemail=admin@doku-lab.net\npassword=%s\napi_token=\nvalkey_password=%s\ndb_password=%s\n' \
	    "$$NETBOX_SECRET_KEY" "$$NETBOX_API_TOKEN_PEPPER" "$$NETBOX_SUPERUSER_PASSWORD" "$$NETBOX_VALKEY_PASSWORD" "$$PG_APP_NETBOX_PASSWORD") \
	  | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/netbox-secrets applied"
	@set -euo pipefail; kubectl --context doku-lab -n netbox create secret generic netbox-sso --dry-run=client -o yaml \
	  --from-file=oidc.yaml=<(printf 'SOCIAL_AUTH_OIDC_SECRET: "%s"\n' "$$SSO_NETBOX_CLIENT_SECRET") \
	  | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/netbox-sso applied"
	kubectl --context doku-lab apply -f services/argocd/apps/netbox.yaml
	$(call ARGOCD_WAIT,netbox)

# Service accounts for automation, created with a 10-minute superuser token provisioned from the password: "inventory-sync" may write the
# inventory, "automation-read" may only read it. Their API tokens go into the secret store (path /netbox).
#   scripts/secrets.py run /netbox -- make netbox-identities NETBOX_IDENTITIES_APPROVED=yes
netbox-identities:
	@test "$(NETBOX_IDENTITIES_APPROVED)" = yes || (echo "Approve the creation of the NetBox service accounts with NETBOX_IDENTITIES_APPROVED=yes" >&2; exit 1)
	$(NETBOX_SYNC) identities

# Read-only snapshot of one Proxmox environment into .local/netbox/ (GET requests only):
#   scripts/secrets.py run /pve-management -- make netbox-discover NETBOX_SOURCE=doku-lab
#   scripts/secrets.py run / -- make netbox-discover NETBOX_SOURCE=legacy
netbox-discover:
	@test -n "$(NETBOX_SOURCE)" || (echo "Set NETBOX_SOURCE to a source of services/netbox/inventory.yaml (doku-lab or legacy)" >&2; exit 1)
	$(NETBOX_SYNC) discover $(NETBOX_SOURCE)

# Hardware facts of the Proxmox hosts of doku-lab into .local/netbox/ (scripts/host-facts.py over root SSH: reads,
# listens for the switch's announcement, installs and leaves nothing; never the old host). One device or all:
#   make netbox-discover-hardware [NETBOX_DEVICES="pve-core pve-lab"]
netbox-discover-hardware:
	$(NETBOX_SYNC) discover-hardware $(NETBOX_DEVICES)

# What the members of a tunnel say about themselves (inventory.yaml: `tunnels`), into .local/netbox/tailscale.json:
# `tailscale status` of the container itself, without the other members of the tailnet, through root SSH on its
# Proxmox node. Reads only; needs a fresh `make netbox-discover NETBOX_SOURCE=doku-lab`.
netbox-discover-tailscale:
	$(NETBOX_SYNC) discover-tailscale

# What the reconciliation would change in NetBox, and what needs a human decision. Writes nothing in NetBox: saves the
# plan to NETBOX_PLAN (mode 0600) and prints its digest, which netbox-apply is given (ADR-034, #1104).
#   scripts/secrets.py run /netbox -- make netbox-plan
NETBOX_PLAN ?= .local/netbox/plan.json
netbox-plan:
	$(NETBOX_SYNC) plan --output "$(NETBOX_PLAN)"

# Applies the saved plan as it was reviewed, nothing recomputed: refused if the file is another plan than the digest
# names, was changed, is older than its snapshots allow, or touches objects that changed in NetBox since.
#   scripts/secrets.py run /netbox -- make netbox-apply NETBOX_APPLY_APPROVED=yes NETBOX_PLAN_DIGEST=sha256:<from netbox-plan>
netbox-apply:
	@test "$(NETBOX_APPLY_APPROVED)" = yes || (echo "Read 'make netbox-plan' first, then approve the inventory write with NETBOX_APPLY_APPROVED=yes" >&2; exit 1)
	@[[ "$(NETBOX_PLAN_DIGEST)" =~ ^sha256:[0-9a-f]{64}$$ ]] || (echo "Give the digest 'make netbox-plan' printed: NETBOX_PLAN_DIGEST=sha256:<hex>" >&2; exit 1)
	$(NETBOX_SYNC) apply --plan "$(NETBOX_PLAN)" --digest "$(NETBOX_PLAN_DIGEST)"
	$(NETBOX_SYNC) icons

# The lifecycle's repurpose of a renamed device (`renamed_from` in inventory.yaml; ADR-034, #1104): the device that holds
# the identity of the machine's hardware observation (the collector's doku.hardware-observation/1, never a name) gets
# the entry's name and role and the state `planned`: the same device object, its history kept. Reads NetBox only; saves
# the plan (mode 0600) and prints its digest, which netbox-apply is given with NETBOX_PLAN set to that file.
#   scripts/secrets.py run /netbox -- make netbox-repurpose NETBOX_DEVICE=pve-rack NETBOX_OBSERVATION=<file>
NETBOX_REPURPOSE_PLAN ?= .local/netbox/repurpose-$(NETBOX_DEVICE).json
netbox-repurpose:
	@test -n "$(NETBOX_DEVICE)" && test -n "$(NETBOX_OBSERVATION)" || (echo "Name the renamed device and its observation: NETBOX_DEVICE=<name> NETBOX_OBSERVATION=<file>" >&2; exit 1)
	$(NETBOX_SYNC) repurpose "$(NETBOX_DEVICE)" --observation "$(NETBOX_OBSERVATION)" --output "$(NETBOX_REPURPOSE_PLAN)"

# What a discovered machine fills in on its NetBox device: serial number, UUID, firmware, fingerprint, parts (ADR-034,
# #1296); only what is empty. Without NETBOX_DEVICE: declares those fields and moves the UUIDs out of the JSON. Reads
# NetBox only; saves the plan, which netbox-apply is given with NETBOX_PLAN set to that file.
#   scripts/secrets.py run /netbox -- make netbox-machine [NETBOX_DEVICE=pve-k3s-01 NETBOX_OBSERVATION=<file>]
NETBOX_MACHINE_PLAN ?= .local/netbox/machine-$(or $(NETBOX_DEVICE),fields).json
netbox-machine:
	@test -z "$(NETBOX_DEVICE)" || test -n "$(NETBOX_OBSERVATION)" || (echo "Name the machine's observation: NETBOX_OBSERVATION=<file>" >&2; exit 1)
	$(NETBOX_SYNC) machine $(if $(NETBOX_DEVICE),"$(NETBOX_DEVICE)" --observation "$(NETBOX_OBSERVATION)") --output "$(NETBOX_MACHINE_PLAN)"

# NetBox follows the live state by itself: reads the cluster (GET requests only) and the hosts' own hardware and
# switch port (root SSH, read-only), and writes what changed: the same reconciliation, planned and applied in one run
# without a review (`sync`; never deletes, never overwrites what a person entered, and never writes the fields the
# lifecycle owns of a device marked `lifecycle: true`, ADR-034). Run by the timer below,
# every 15 minutes, on the orchestration host: the roots' states and the secret store session are only there.
#   scripts/secrets.py run /pve-management /netbox -- make netbox-autosync NETBOX_AUTOSYNC_APPROVED=yes
netbox-autosync:
	@test "$(NETBOX_AUTOSYNC_APPROVED)" = yes || (echo "Approve the unattended inventory write with NETBOX_AUTOSYNC_APPROVED=yes" >&2; exit 1)
	@$(NETBOX_SYNC) discover doku-lab
	@$(NETBOX_SYNC) discover-hardware >/dev/null || echo "hardware facts not refreshed (a host did not answer); the last ones are used" >&2
	@$(NETBOX_SYNC) sync
	@$(VENV)/bin/python scripts/topology-model.py push || echo "topology model not published this run (reason above); the last one stays" >&2

# The topology model as the inventory job pushes it (scripts/topology-model.py; docs/architecture/topology-in-grafana.md):
# reads NetBox with the read-only token, the Git declarations and the job's own observations; prints the counts by
# kind and confidence, and with TOPOLOGY_SERIES=--series every series. Pushes nothing.
#   scripts/secrets.py run /netbox -- make topology-model-print [TOPOLOGY_SERIES=--series]
topology-model-print:
	$(VENV)/bin/python scripts/topology-model.py print $(TOPOLOGY_SERIES)

# Installs and starts the timer for this user (units in services/netbox/autosync/), and lets it run without an
# open session. On the orchestration host only, and on one host at a time (it writes NetBox; docs/guides/agent-compute.md
# "User timers"). `systemctl --user list-timers netbox-autosync.timer`; log: `journalctl --user -u netbox-autosync`.
netbox-autosync-install:
	@test "$(NETBOX_AUTOSYNC_APPROVED)" = yes || (echo "Approve the unattended inventory write with NETBOX_AUTOSYNC_APPROVED=yes" >&2; exit 1)
	@install -d "$(HOME)/.config/systemd/user"
	@command -v phase >/dev/null && command -v tofu >/dev/null || (echo "phase and tofu must be on PATH when installing" >&2; exit 1)
	@sed -e 's#@REPOSITORY@#$(CURDIR)#g' -e "s#@PATH@#$$(dirname "$$(command -v phase)"):$$(dirname "$$(command -v tofu)"):/usr/local/bin:/usr/bin:/bin#" services/netbox/autosync/netbox-autosync.service > "$(HOME)/.config/systemd/user/netbox-autosync.service.new"
	@install -m 0644 "$(HOME)/.config/systemd/user/netbox-autosync.service.new" "$(HOME)/.config/systemd/user/netbox-autosync.service" && rm -f "$(HOME)/.config/systemd/user/netbox-autosync.service.new"
	@install -m 0644 services/netbox/autosync/netbox-autosync.timer "$(HOME)/.config/systemd/user/netbox-autosync.timer"
	@sudo loginctl enable-linger "$(USER)"
	@systemctl --user daemon-reload && systemctl --user enable --now netbox-autosync.timer
	@systemctl --user list-timers netbox-autosync.timer --no-pager | sed -n 1,2p

# Removes the records services/netbox/inventory.yaml lists under `retired` (records an earlier version of that
# file created and that are wrong), with a ten-minute superuser token. Nothing else is ever deleted.
#   scripts/secrets.py run /netbox -- make netbox-prune NETBOX_PRUNE_APPROVED=yes
netbox-prune:
	@test "$(NETBOX_PRUNE_APPROVED)" = yes || (echo "Read the 'retired' lines of 'make netbox-plan' first, then approve their removal with NETBOX_PRUNE_APPROVED=yes" >&2; exit 1)
	$(NETBOX_SYNC) prune

# The whole inventory as sorted YAML files, one per kind, for a history in Git (read-only token):
#   scripts/secrets.py run /netbox -- make netbox-export NETBOX_EXPORT_DIR=/path/to/a/private/checkout
netbox-export:
	@test -n "$(NETBOX_EXPORT_DIR)" || (echo "Set NETBOX_EXPORT_DIR to the directory to write (a checkout of the private history repository)" >&2; exit 1)
	$(NETBOX_SYNC) export "$(NETBOX_EXPORT_DIR)"

# The page of the documentation that shows the inventory (and with it the wiki), rewritten from NetBox with the
# read-only token: no serial number, no hardware address, no name of a personal machine. Commit the result.
#   scripts/secrets.py run /netbox -- make netbox-docs
NETBOX_DOCS_PAGE := docs/reference/infrastructure-inventory.md
netbox-docs:
	$(NETBOX_SYNC) document $(NETBOX_DOCS_PAGE)
	$(VENV)/bin/python scripts/docs-maps.py

# The Ansible inventory as NetBox serves it (read-only token):
#   scripts/secrets.py run /netbox -- make netbox-inventory
netbox-inventory:
	@test -n "$${NETBOX_READ_TOKEN:-}" || { echo "Set NETBOX_READ_TOKEN in the environment (store path /netbox)" >&2; exit 1; }
	NETBOX_TOKEN="$$NETBOX_READ_TOKEN" $(VENV)/bin/ansible-inventory -i ansible/inventories/netbox.yml --graph

# Operating-system patch state per host, read-only (TASK-132, docs/guides/operating-system-patching.md): simulated apt,
# file times; nothing installed, written or restarted on a host. Hosts from NetBox (read-only token), the Proxmox nodes
# and the PBS VM; OS_PATCHING_INVENTORY replaces that list. Writes $(OS_PATCHING_DIR)/report.json and metrics.prom;
# OS_PATCHING_PUSH=yes also sends the metrics to VictoriaMetrics' import API (scripts/job_metrics.py).
#   scripts/secrets.py run /netbox -- make os-patching-report [OS_PATCHING_PUSH=yes] [OS_PATCHING_ARGS='--limit <host>:localhost']
# A limit names localhost too: the report is written by a play on the controller, which a limit without it skips
# ("No report written").
# A host that fails or is unreachable (the stopped PBS VM) makes ansible-playbook exit non-zero: the metrics of the
# hosts that answered are still written (and pushed), then the target fails with ansible's exit code. The previous
# report is removed first, so metrics never come from an old one; no report (every host failed) means no metrics.
# An inventory source that cannot be parsed (NetBox down, a wrong token) is fatal, not a warning that would drop every
# VM from the run (ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED; docs/reference/external/ansible-core-2-21-inventory-*).
# A report with no host collected, or, when netbox.yml is a source, none of a class NetBox supplies, is no report:
# scripts/os-patching.py metrics exits 3 and writes neither the run's freshness nor any host as missing.
# os-patching-check: offline, the inventory's classes, the guide's table and the playbook's syntax.
OS_PATCHING_INVENTORY ?= -i ansible/inventories/netbox.yml -i ansible/inventories/proxmox-hosts.yml -i ansible/inventories/pbs.yml
OS_PATCHING_DIR ?= $(CURDIR)/.local/os-patching
.PHONY: os-patching-report os-patching-report-install os-patching-check
os-patching-report:
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@set -euo pipefail; umask 077; \
	if [ -n "$${NETBOX_READ_TOKEN:-}" ]; then export NETBOX_TOKEN="$$NETBOX_READ_TOKEN"; \
	else case "$(OS_PATCHING_INVENTORY)" in *netbox.yml*) echo "Set NETBOX_READ_TOKEN in the environment (store path /netbox)" >&2; exit 1;; esac; fi; \
	rm -f "$(OS_PATCHING_DIR)/report.json" "$(OS_PATCHING_DIR)/metrics.prom"; rc=0; mrc=0; \
	ANSIBLE_HOST_KEY_CHECKING=True ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=True $(ANSIBLE) $(OS_PATCHING_INVENTORY) ansible/playbooks/report-os-patching.yml \
	  -e os_patching_report_dir="$(OS_PATCHING_DIR)" $(OS_PATCHING_ARGS) || rc=$$?; \
	if [ -f "$(OS_PATCHING_DIR)/report.json" ]; then \
	  $(VENV)/bin/python scripts/os-patching.py metrics "$(OS_PATCHING_DIR)/report.json" --out "$(OS_PATCHING_DIR)/metrics.prom" $(if $(filter yes,$(OS_PATCHING_PUSH)),--push,) || mrc=$$?; \
	else echo "No report written: no metrics" >&2; mrc=1; fi; \
	if [ "$(OS_PATCHING_PARTIAL_OK)" = yes ]; then \
	  if [ "$$mrc" -ne 0 ]; then exit "$$mrc"; fi; \
	  case "$$rc" in 0) ;; 2|4) echo "Partial report: ansible-playbook exited $$rc (a host failed or did not answer; see not_collected)" >&2;; *) exit "$$rc";; esac; \
	  exit 0; \
	fi; \
	if [ "$$rc" -ne 0 ]; then exit "$$rc"; fi; exit "$$mrc"

# The report once a day, unattended (TASK-132, open item 2 of the guide): a user timer on the orchestration host
# (agent-compute-01), on the pattern of netbox-autosync. The unit reads the read-only NetBox token from the secret store when it runs
# (scripts/secrets.py run /netbox); no credential is in a unit file or in Git. It pushes the metrics
# (OS_PATCHING_PUSH=yes) and runs with OS_PATCHING_PARTIAL_OK=yes: a host that failed or did not answer
# (ansible-playbook exit 2 or 4) is a partial report, not a failed unit. The unit fails when no report was written,
# when an inventory source could not be parsed, when no host (or none from NetBox) was collected, when the push
# failed, or on any other ansible-playbook exit code. Its freshness is its own push
# (homelab_os_patch_report_timestamp_seconds; alert OsPatchReportStale), not job-success-metric.py, whose
# AutomationJobStale wants a success every 30 minutes.
# `systemctl --user list-timers os-patching-report.timer`; log: `journalctl --user -u os-patching-report`.
#   make os-patching-report-install OS_PATCHING_TIMER_APPROVED=yes
os-patching-report-install:
	@test "$(OS_PATCHING_TIMER_APPROVED)" = yes || (echo "Approve the daily report timer on this host (the orchestration host only) with OS_PATCHING_TIMER_APPROVED=yes" >&2; exit 1)
	@install -d "$(HOME)/.config/systemd/user"
	@command -v phase >/dev/null || (echo "phase must be on PATH when installing" >&2; exit 1)
	@sed -e 's#@REPOSITORY@#$(CURDIR)#g' -e "s#@PATH@#$$(dirname "$$(command -v phase)"):/usr/local/bin:/usr/bin:/bin#" services/os-patching/os-patching-report.service > "$(HOME)/.config/systemd/user/os-patching-report.service.new"
	@install -m 0644 "$(HOME)/.config/systemd/user/os-patching-report.service.new" "$(HOME)/.config/systemd/user/os-patching-report.service" && rm -f "$(HOME)/.config/systemd/user/os-patching-report.service.new"
	@install -m 0644 services/os-patching/os-patching-report.timer "$(HOME)/.config/systemd/user/os-patching-report.timer"
	@sudo loginctl enable-linger "$(USER)"
	@systemctl --user daemon-reload && systemctl --user enable --now os-patching-report.timer
	@systemctl --user list-timers os-patching-report.timer --no-pager | sed -n 1,2p

os-patching-check:
	$(ANSIBLE) ansible/playbooks/report-os-patching.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/os-patching.py

# ─────────────────────────────────────────────
# Windmill on k3s (M009, ADR-005): forms, schedules and flows that read their data from NetBox (ADR-016).
# Official chart, kept in sync by Argo CD (services/argocd/apps/windmill.yaml), database "windmill" on the
# shared PostgreSQL. The targets of services/windmill/targets.mk belong to the retired Compose deployment.
# ─────────────────────────────────────────────

# renovate: datasource=helm depName=windmill registryUrl=https://windmill-labs.github.io/windmill-helm-charts/
WINDMILL_K3S_CHART_VERSION := 4.0.324
WINDMILL_K3S_REPO := https://windmill-labs.github.io/windmill-helm-charts/
WINDMILL_ADMIN := $(VENV)/bin/python scripts/windmill-admin.py

.PHONY: windmill-k3s-check windmill-deploy windmill-bootstrap windmill-sso windmill-push

# Offline: renders the pinned chart with our values (needs the chart download) and checks the scripts of windmill/.
windmill-k3s-check:
	$(VENV)/bin/python tests/windmill-k3s.py
	$(VENV)/bin/python tests/windmill-netbox.py

# Writes the database connection string (environment only, never printed), then hands Windmill to Argo CD.
#   scripts/secrets.py run /postgresql -- make windmill-deploy WINDMILL_DEPLOY_APPROVED=yes
windmill-deploy:
	@test "$(WINDMILL_DEPLOY_APPROVED)" = yes || (echo "Approve the Windmill deployment with WINDMILL_DEPLOY_APPROVED=yes" >&2; exit 1)
	@test -n "$${PG_APP_WINDMILL_PASSWORD:-}" || { echo "Set PG_APP_WINDMILL_PASSWORD in the environment (store path /postgresql)" >&2; exit 1; }
	@kubectl --context doku-lab create namespace windmill --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; kubectl --context doku-lab -n windmill create secret generic windmill-secrets --dry-run=client -o yaml \
	  --from-env-file=<(printf 'url=postgres://windmill:%s@192.168.0.60:5432/windmill?sslmode=require\n' "$$PG_APP_WINDMILL_PASSWORD") \
	  | kubectl --context doku-lab apply -f - >/dev/null; echo "secret/windmill-secrets applied"
	kubectl --context doku-lab apply -f services/argocd/apps/windmill.yaml
	$(call ARGOCD_WAIT,windmill)

# Once after the first deployment: replaces the built-in administrator password, creates the workspace and the
# automation token (stored at /windmill, never printed) and gives the workspace its read-only NetBox access.
#   scripts/secrets.py run /windmill /netbox -- make windmill-bootstrap WINDMILL_BOOTSTRAP_APPROVED=yes
windmill-bootstrap:
	@test "$(WINDMILL_BOOTSTRAP_APPROVED)" = yes || (echo "Approve the Windmill bootstrap with WINDMILL_BOOTSTRAP_APPROVED=yes" >&2; exit 1)
	$(WINDMILL_ADMIN) bootstrap

# Sign-in through Authentik (ADR-017): Windmill keeps this setting in its database, so it is written through
# the API. WINDMILL_SSO_ADMINS lists the e-mail addresses of the Authentik accounts that administer Windmill.
# Personal addresses stay out of Git: the key WINDMILL_SSO_ADMINS at /windmill in the secret store, when it
# exists, replaces the default below (the list is complete, not added to it).
#   scripts/secrets.py run /windmill /authentik -- make windmill-sso WINDMILL_SSO_APPROVED=yes
WINDMILL_SSO_ADMINS ?= admin@doku-lab.net
windmill-sso:
	@test "$(WINDMILL_SSO_APPROVED)" = yes || (echo "Approve the Windmill sign-in configuration with WINDMILL_SSO_APPROVED=yes" >&2; exit 1)
	$(WINDMILL_ADMIN) sso $(WINDMILL_SSO_ADMINS)

# Publishes the scripts of windmill/ to the workspace (creates or updates; never deletes).
#   scripts/secrets.py run /windmill -- make windmill-push
windmill-push:
	$(WINDMILL_ADMIN) push

# ─────────────────────────────────────────────
# Authentik (M014, ADR-017): single sign-on for the web interfaces. Runs outside k3s on its own VM infra-identity-01
# (ADR-020; this root, Docker Compose through `make authentik-deploy`), database "authentik" on the shared PostgreSQL;
# Argo CD keeps only what the cluster needs from it (services/argocd/apps/authentik.yaml: the Service naming the VM and
# the sign-in paths). Applications, groups
# and access rules are the blueprints of services/authentik/blueprints. Every application keeps its local
# administrator: nothing needs Authentik to be rebuilt or repaired.
# ─────────────────────────────────────────────

AUTHENTIK_DIR := terraform/stacks/authentik
AUTHENTIK_PLAN := authentik.tfplan
# One OIDC client secret per application that signs in through Authentik: SSO_<NAME>_CLIENT_SECRET.
AUTHENTIK_CLIENTS := ARGOCD GRAFANA HEADLAMP NETBOX PBS PENPOT PROXMOX WIKI WINDMILL
# Applications without a login of their own, protected by forward authentication at Traefik (in k3s, or the edge
# pair for GARAGE: `authentik: true` in ansible/vars/edge.yml; no secret to share).
AUTHENTIK_FORWARD_AUTH := GARAGE HOMEPAGE HUBBLE MEDIA VULNERABILITY-LOOKUP
# OpenProject signs in over LDAP instead (an Enterprise licence would be needed for OpenID Connect): the LDAP bind
# account's password and the LDAP outpost's token (services/authentik/blueprints/homelab-openproject.yaml).
AUTHENTIK_LDAP_SECRETS := LDAP_OPENPROJECT_BIND_PASSWORD LDAP_OUTPOST_TOKEN
AUTHENTIK_SECRET_INPUTS := AUTHENTIK_SECRET_KEY AUTHENTIK_BOOTSTRAP_PASSWORD AUTHENTIK_BOOTSTRAP_TOKEN $(AUTHENTIK_LDAP_SECRETS) $(foreach c,$(AUTHENTIK_CLIENTS),SSO_$(c)_CLIENT_SECRET)
AUTHENTIK_ADMIN := $(VENV)/bin/python scripts/authentik-admin.py

.PHONY: authentik-check authentik-secrets authentik-plan authentik-apply authentik-hostkeys authentik-deploy authentik-status sso-check proxmox-sso

# Offline: the VM's root (mocked provider), its playbook and role, the blueprints and the client wiring.
authentik-check:
	@set -euo pipefail; d="$(DEPLOY_RUNNER_CHECK_DATA)/authentik"; mkdir -p "$$d"; \
	$(TOFU) -chdir=$(AUTHENTIK_DIR) fmt -check -recursive; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(AUTHENTIK_DIR) init -backend=false -input=false -lockfile=readonly -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(AUTHENTIK_DIR) validate -no-color >/dev/null; \
	TF_DATA_DIR="$$d" $(TOFU) -chdir=$(AUTHENTIK_DIR) test -no-color | tail -n 1
	$(ANSIBLE) ansible/playbooks/configure-authentik.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/authentik.py

# Generates the values the store does not hold yet (never replaces one, never prints one). Run again after
# adding a name to AUTHENTIK_CLIENTS.
authentik-secrets:
	@test "$(AUTHENTIK_SECRETS_APPROVED)" = yes || (echo "Approve the creation of the missing Authentik secrets with AUTHENTIK_SECRETS_APPROVED=yes" >&2; exit 1)
	scripts/ensure-secrets.py /postgresql PG_APP_AUTHENTIK_PASSWORD
	scripts/ensure-secrets.py /authentik $(AUTHENTIK_SECRET_INPUTS)

authentik-plan:
	@test "$(AUTHENTIK_ALLOCATION_REVIEWED)" = yes || (echo "Confirm the allocation in $(AUTHENTIK_DIR)/terraform.tfvars, then set AUTHENTIK_ALLOCATION_REVIEWED=yes" >&2; exit 1)
	$(MGMT_REQUIRE_SOURCE)
	@test -f "$(AUTHENTIK_DIR)/terraform.tfvars" || (echo "Create the private $(AUTHENTIK_DIR)/terraform.tfvars from terraform.tfvars.example" >&2; exit 1)
	@test -f "$(AUTHENTIK_DIR)/terraform.tfstate" || test "$(AUTHENTIK_NEW_STATE)" = yes || (echo "No $(AUTHENTIK_DIR)/terraform.tfstate here. Only the first creation starts from an empty state (AUTHENTIK_NEW_STATE=yes); otherwise copy the state from the workstation that holds it." >&2; exit 1)
	@test ! -e "$(AUTHENTIK_DIR)/$(AUTHENTIK_PLAN)" || mv -f "$(AUTHENTIK_DIR)/$(AUTHENTIK_PLAN)" "$(AUTHENTIK_DIR)/authentik.previous.tfplan"
	$(TOFU) -chdir=$(AUTHENTIK_DIR) init -input=false -lockfile=readonly
	$(call MGMT_RUN,$(TOFU) -chdir=$(AUTHENTIK_DIR) plan -input=false -out=$(AUTHENTIK_PLAN))
	$(call NETBOX_ALLOCATION,authentik,$(AUTHENTIK_PLAN))
	@shasum -a 256 "$(AUTHENTIK_DIR)/$(AUTHENTIK_PLAN)"

# Mutates the doku-lab cluster (infra-identity-01): only with explicit approval of the exact saved plan.
authentik-apply:
	@test "$(AUTHENTIK_APPLY_APPROVED)" = yes || (echo "Explicit approval of the exact saved plan required: AUTHENTIK_APPLY_APPROVED=yes" >&2; exit 1)
	$(call PLAN_SHA256_REQUIRED,AUTHENTIK_PLAN_SHA256)
	$(MGMT_REQUIRE_SOURCE)
	@printf '%s  %s\n' '$(call PLAN_SHA256_OF,AUTHENTIK_PLAN_SHA256)' '$(AUTHENTIK_DIR)/$(AUTHENTIK_PLAN)' | shasum -a 256 -c
	$(call MGMT_RUN,$(TOFU) -chdir=$(AUTHENTIK_DIR) apply -input=false $(AUTHENTIK_PLAN))
	@mv -f "$(AUTHENTIK_DIR)/$(AUTHENTIK_PLAN)" "$(AUTHENTIK_DIR)/authentik.applied.tfplan"
	@chmod 0600 "$(AUTHENTIK_DIR)/terraform.tfstate"
	@echo "State updated locally: $(AUTHENTIK_DIR)/terraform.tfstate (this workstation only, never in Git)"

authentik-hostkeys:
	$(call PIN_GUEST_HOSTKEYS,$(AUTHENTIK_DIR),.all.children.authentik.hosts)

# Installs Docker and the Compose project of Authentik on its VM with the blueprints of this checkout (settings
# and client secrets from the environment only, never printed, written root-only on the VM), then waits until
# every blueprint is applied. Run again after a change of a blueprint or of a secret.
#   scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes
# AUTHENTIK_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check.
authentik-deploy:
	@test "$(AUTHENTIK_DEPLOY_APPROVED)" = yes || (echo "Approve the Authentik deployment with AUTHENTIK_DEPLOY_APPROVED=yes" >&2; exit 1)
	@for v in $(AUTHENTIK_SECRET_INPUTS) PG_APP_AUTHENTIK_PASSWORD; do test -n "$${!v:-}" || { echo "Set $$v in the environment (store paths /authentik and /postgresql; make authentik-secrets creates what is missing)" >&2; exit 1; }; done
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(CURDIR)/.local/inventory/authentik-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	$(TOFU) -chdir=$(AUTHENTIK_DIR) output -json ansible_inventory > "$$inventory"; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-authentik.yml --diff -e 'authentik_clients="$(AUTHENTIK_CLIENTS)"' $(AUTHENTIK_ANSIBLE_ARGS)
	AUTHENTIK_EXPECTED_BLUEPRINTS=$(words $(wildcard services/authentik/blueprints/*.yaml)) $(AUTHENTIK_ADMIN) status --apply

# Blueprints, applications and who may open them, as Authentik reports them (read-only).
#   scripts/secrets.py run /authentik -- make authentik-status
authentik-status:
	$(AUTHENTIK_ADMIN) status

# Signs in to every application through Authentik as a browser would, with Authentik's first administrator, and
# prints what each application then says about the person. Works while that account has the store's password
# and no second factor.
#   scripts/secrets.py run /authentik -- make sso-check
sso-check:
	$(VENV)/bin/python scripts/sso-check.py $(SSO_APPLICATIONS)

# Sign-in to the Proxmox hosts through Authentik: the OpenID realm "authentik" of the doku-lab cluster (one
# setting for every node), written as root over SSH because no API token may change realms. People and their
# groups are created at first sign-in, named <name>@authentik and <group>-authentik; the members of
# homelab-admins are Administrator. The default realm, root@pam, the other users and the API tokens are
# untouched: Proxmox stays reachable without Authentik. The client secret is read from the environment and
# sent on standard input, never printed. Run again after a change of the secret or of the settings below.
#   scripts/secrets.py run /authentik -- make proxmox-sso PROXMOX_SSO_APPROVED=yes
PROXMOX_SSO_HOST ?= 192.168.0.10
PROXMOX_SSO_REALM := authentik
PROXMOX_SSO_ISSUER := https://auth.doku-lab.net/application/o/proxmox/
PROXMOX_SSO_GROUP := homelab-admins-$(PROXMOX_SSO_REALM)
PROXMOX_SSO_SETTINGS := --issuer-url $(PROXMOX_SSO_ISSUER) --client-id proxmox --autocreate 1 --groups-claim groups --groups-autocreate 1 --groups-overwrite 1 --scopes "email profile" --comment "Authentik"

proxmox-sso:
	@test "$(PROXMOX_SSO_APPROVED)" = yes || (echo "Approve the Authentik sign-in realm of the Proxmox cluster with PROXMOX_SSO_APPROVED=yes" >&2; exit 1)
	@test -n "$${SSO_PROXMOX_CLIENT_SECRET:-}" || { echo "Set SSO_PROXMOX_CLIENT_SECRET in the environment (store path /authentik; make authentik-secrets creates it)" >&2; exit 1; }
	@printf '%s\n' "$$SSO_PROXMOX_CLIENT_SECRET" | ssh -o BatchMode=yes root@$(PROXMOX_SSO_HOST) 'set -eu; IFS= read -r key; \
	if pveum realm list --output-format json | grep -q "\"realm\":\"$(PROXMOX_SSO_REALM)\""; then \
	  pveum realm modify $(PROXMOX_SSO_REALM) $(PROXMOX_SSO_SETTINGS) --client-key "$$key"; \
	else \
	  pveum realm add $(PROXMOX_SSO_REALM) --type openid --username-claim preferred_username $(PROXMOX_SSO_SETTINGS) --client-key "$$key"; \
	fi; \
	pveum group list --output-format json | grep -q "\"groupid\":\"$(PROXMOX_SSO_GROUP)\"" || pveum group add $(PROXMOX_SSO_GROUP) --comment "Members of homelab-admins in Authentik"; \
	pveum acl modify / --groups $(PROXMOX_SSO_GROUP) --roles Administrator; \
	pveum realm list --output-format json | grep -o "\"realm\":\"[a-z]*\"" | tr "\n" " "; echo'

# ─────────────────────────────────────────────
# Homepage, the dashboard (TASK-027): on k3s under Argo CD, behind Authentik (forward authentication at
# Traefik, ADR-017). services/homepage holds the page, its cards and the widget data API. Outside Git:
# credentials (store path /homepage, each one optional), personal links and the background images.
# ─────────────────────────────────────────────
HOMEPAGE_PVE_HOST ?= 192.168.0.10

.PHONY: homepage-k3s-check homepage-pve-token homepage-pbs-token homepage-pbs-token-check homepage-jellyfin-key homepage-deploy

# Offline: renders the manifests and checks cards, widgets, route, sign-in and the widget API on canned data.
homepage-k3s-check:
	$(VENV)/bin/python tests/homepage-k3s.py

# Read-only access to the doku-lab cluster for the node cards: user homepage@pve with the built-in role
# PVEAuditor on /, one API token, written to the store (HOMEPAGE_PVE_TOKEN at /homepage) without being printed.
# Does nothing when the store already holds one.
homepage-pve-token:
	@test "$(HOMEPAGE_PVE_TOKEN_APPROVED)" = yes || (echo "Approve the read-only Proxmox token of the dashboard with HOMEPAGE_PVE_TOKEN_APPROVED=yes" >&2; exit 1)
	@set -euo pipefail; \
	if scripts/secrets.py run /homepage -- bash -c 'test -n "$${HOMEPAGE_PVE_TOKEN:-}"' 2>/dev/null; then echo "HOMEPAGE_PVE_TOKEN is already in the store: nothing created"; exit 0; fi; \
	ssh -o BatchMode=yes root@$(HOMEPAGE_PVE_HOST) 'set -e; pveum user list --output-format json | grep -q "\"homepage@pve\"" || pveum user add homepage@pve --comment "Dashboard, read-only (homelab-iac TASK-027)"; pveum acl modify / --users homepage@pve --roles PVEAuditor; pveum user token add homepage@pve metrics --privsep 0 --comment "Widget API of the dashboard" --output-format json' \
	  | $(VENV)/bin/python -c 'import json, sys; t = json.load(sys.stdin); print("HOMEPAGE_PVE_TOKEN=%s=%s" % (t["full-tokenid"], t["value"]))' \
	  | scripts/secrets.py set /homepage

# The dashboard's read-only token on Proxmox Backup Server for the PBS card's widget (TASK-127), its secret written to
# the store (HOMEPAGE_PBS_TOKEN at /homepage) without being printed. The role pbs (make pbs-configure) creates the user
# homepage@pbs with its three audit rights and leaves the token's description on the server; every run of this target
# hands that description to the server's helper, which (re)creates the user, grants the user and the token their rights
# again and corrects their propagate flag. The token itself:
#   - /homepage holds its secret: kept (stored: true). A token missing on the server (rebuilt) is generated anew and
#     its new secret replaces the store's useless one; a token that exists is never rotated.
#   - /homepage holds none: generated when the server has no such token; when it has one, refused (another store
#     selected, a key removed by hand: the working token is not deleted) unless HOMEPAGE_PBS_TOKEN_ROTATE=yes. The
#     user is looked up first (user list) and its tokens only when it exists; any failure to read either refuses.
#   - HOMEPAGE_PBS_TOKEN_ROTATE=yes: replaced (stored: false), the new secret stored.
# Only HOMEPAGE_PBS_TOKEN is ever written, and only a value of a PBS token secret's shape (a lowercase UUID: assumed,
# unconfirmed on PBS 4.x, recorded in the PBS 4.2 reference under docs/reference/external); a refused value is reported
# by length and character classes, never by content. The description is refused unless it names exactly this user and
# token. Refuses when /homepage cannot be read. A failed run says what it
# stored and exits 1; run it again (it repairs).
#   scripts/secrets.py run /pbs -- make homepage-pbs-token HOMEPAGE_PBS_TOKEN_APPROVED=yes [HOMEPAGE_PBS_TOKEN_ROTATE=yes]
PBS_DASHBOARD_DESCRIPTION := /etc/pbs-apply/dashboard-token.json
PBS_DASHBOARD_USER := homepage@pbs
PBS_DASHBOARD_TOKEN_NAME := dashboard
PBS_DASHBOARD_TOKENID := $(PBS_DASHBOARD_USER)!$(PBS_DASHBOARD_TOKEN_NAME)
# The description on stdin, its one token marked stored or not (PBS_TOKEN_STORED=true|false) on stdout; refused unless
# it is this user's and this token's only (a changed store_as or another identity would write elsewhere or grant others).
PBS_DESCRIPTION_PY = import json, os, sys; \
	description = json.load(sys.stdin); \
	tokens = description.get("tokens", []); \
	len(tokens) == 1 or sys.exit("the description on the server names %d tokens, not one: role pbs applied? make pbs-configure" % len(tokens)); \
	expected = {"userid": "$(PBS_DASHBOARD_USER)", "name": "$(PBS_DASHBOARD_TOKEN_NAME)", "store_as": "HOMEPAGE_PBS_TOKEN"}; \
	all(tokens[0].get(k) == v for k, v in expected.items()) or sys.exit("the description on the server is not that of the dashboard token (%s): refused" % sorted(expected.items())); \
	{u.get("userid") for u in description.get("users", [])} <= {"$(PBS_DASHBOARD_USER)"} or sys.exit("the description on the server names other users: refused"); \
	{a.get("auth_id") for a in description.get("acls", [])} <= {"$(PBS_DASHBOARD_USER)", "$(PBS_DASHBOARD_TOKENID)"} or sys.exit("the description on the server grants other identities: refused"); \
	set(description) <= {"users", "tokens", "acls"} or sys.exit("the description on the server describes more than the dashboard identity: refused"); \
	tokens[0]["stored"] = {"true": True, "false": False}[os.environ["PBS_TOKEN_STORED"]]; \
	print(json.dumps(description))
# The helper's JSON answer on stdin: its actions to stderr; on stdout one line HOMEPAGE_PBS_TOKEN=<secret> for the store,
# only that key and only a UUID-shaped value (a PBS token secret); anything else is reported (names only) and refused.
# Exit 1 when the helper failed, did not answer or answered anything else.
PBS_ANSWER_PY = import json, re, sys; \
	text = sys.stdin.read(); \
	answer = json.loads(text) if text.strip().startswith("{") else sys.exit("no answer from the server (role pbs applied? make pbs-configure)"); \
	[print(action, file=sys.stderr) for action in answer.get("actions", [])]; \
	secrets = answer.get("secrets", {}); \
	value = secrets.get("HOMEPAGE_PBS_TOKEN"); \
	good = isinstance(value, str) and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value) is not None; \
	good and print("HOMEPAGE_PBS_TOKEN=" + value); \
	refused = sorted(set(secrets) - ({"HOMEPAGE_PBS_TOKEN"} if good else set())); \
	classes = {"a-f": "abcdef", "g-z": "ghijklmnopqrstuvwxyz", "A-Z": "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "0-9": "0123456789", "-": "-", "whitespace": " \t\r\n"}; \
	shape = lambda v: "length %d; %s" % (len(v), " ".join("%s:%d" % (n, sum(c in chars for c in v)) for n, chars in classes.items()) + " other:%d" % sum(not any(c in chars for chars in classes.values()) for c in v)) if isinstance(v, str) else "not a string"; \
	[print("refused, not stored: %s (%s)" % (name, shape(secrets[name])), file=sys.stderr) for name in refused]; \
	refused and print("only HOMEPAGE_PBS_TOKEN shaped like a lowercase UUID is stored; that shape is an assumption not yet confirmed on PBS 4.x (docs/reference/external: the PBS 4.2 reference). The token on PBS now has no stored secret (an audit token nobody holds). Run this target once more with HOMEPAGE_PBS_TOKEN_ROTATE=yes; refused a second time the same way: the shape check is wrong: do not rotate again; correct PBS_ANSWER_PY from the length and classes above and record them in that reference", file=sys.stderr); \
	sys.exit("the server failed: %s" % answer.get("msg") if answer.get("failed") else (1 if refused else 0))
PBS_SSH = ssh -o BatchMode=yes -i "$$key" -o IdentitiesOnly=yes root@$(PBS_HOST)
# A JSON list of objects on stdin (proxmox-backup-manager ... --output-format json): exit 10 when one has PBS_LIST_KEY
# equal to PBS_LIST_WANT, 0 when none has, 1 on anything else (empty, not JSON, not a list of objects).
PBS_LISTED_PY = import json, os, sys; \
	items = json.loads(sys.stdin.read()); \
	isinstance(items, list) and all(isinstance(i, dict) for i in items) or sys.exit("not a list of objects"); \
	sys.exit(10 if any(i.get(os.environ["PBS_LIST_KEY"]) == os.environ["PBS_LIST_WANT"] for i in items) else 0)
homepage-pbs-token:
	@test "$(HOMEPAGE_PBS_TOKEN_APPROVED)" = yes || (echo "Approve the dashboard's read-only token on Proxmox Backup Server with HOMEPAGE_PBS_TOKEN_APPROVED=yes" >&2; exit 1)
	$(call PBS_WITH_KEY,rc=0; scripts/secrets.py run /homepage -- sh -c 'test -z "$${HOMEPAGE_PBS_TOKEN:-}" || exit 10' || rc=$$?; \
	  if [ "$$rc" -eq 10 ]; then stored=true; elif [ "$$rc" -eq 0 ]; then stored=false; else echo "/homepage could not be read (exit $$rc): nothing done" >&2; exit 1; fi; \
	  if [ "$(HOMEPAGE_PBS_TOKEN_ROTATE)" = yes ]; then stored=false; echo "HOMEPAGE_PBS_TOKEN_ROTATE=yes: the token is replaced"; \
	  elif [ "$$stored" = true ]; then echo "HOMEPAGE_PBS_TOKEN is in the store: the token is not rotated; the user and the rights are checked"; \
	  else urc=0; $(PBS_SSH) 'proxmox-backup-manager user list --output-format json' \
	    | PBS_LIST_KEY=userid PBS_LIST_WANT='$(PBS_DASHBOARD_USER)' $(VENV)/bin/python -c '$(PBS_LISTED_PY)' || urc=$$?; \
	    trc=0; if [ "$$urc" -eq 10 ]; then $(PBS_SSH) 'proxmox-backup-manager user list-tokens $(PBS_DASHBOARD_USER) --output-format json' \
	      | PBS_LIST_KEY=tokenid PBS_LIST_WANT='$(PBS_DASHBOARD_TOKENID)' $(VENV)/bin/python -c '$(PBS_LISTED_PY)' || trc=$$?; \
	    elif [ "$$urc" -ne 0 ]; then echo "the server's users could not be read (exit $$urc): nothing done" >&2; exit 1; fi; \
	    if [ "$$trc" -eq 10 ]; then echo "$(PBS_DASHBOARD_TOKENID) exists on $(PBS_HOST) but /homepage holds no secret for it: nothing done. Check the selected store (.local/secret-store) and the key; if the secret is really lost run again with HOMEPAGE_PBS_TOKEN_ROTATE=yes (then make homepage-deploy)" >&2; exit 1; \
	    elif [ "$$trc" -ne 0 ]; then echo "the tokens of $(PBS_DASHBOARD_USER) could not be read (exit $$trc): nothing done" >&2; exit 1; fi; fi; \
	  description="$$($(PBS_SSH) 'cat $(PBS_DASHBOARD_DESCRIPTION)' | PBS_TOKEN_STORED=$$stored $(VENV)/bin/python -c '$(PBS_DESCRIPTION_PY)')" \
	    || { echo "no usable description at $(PBS_DASHBOARD_DESCRIPTION) on $(PBS_HOST): nothing done (role pbs applied? make pbs-configure)" >&2; exit 1; }; \
	  answer="$$(printf '%s' "$$description" | $(PBS_SSH) /usr/local/sbin/pbs-apply)" || true; \
	  prc=0; lines="$$(printf '%s' "$$answer" | $(VENV)/bin/python -c '$(PBS_ANSWER_PY)')" || prc=$$?; unset answer; \
	  if [ -n "$$lines" ]; then printf '%s\n' "$$lines" | scripts/secrets.py set /homepage >/dev/null \
	    || { echo "the new token's secret could not be stored: the token on PBS is useless. Run this target again with HOMEPAGE_PBS_TOKEN_ROTATE=yes (without it the run refuses or keeps the useless token)" >&2; exit 1; }; \
	    echo "a new HOMEPAGE_PBS_TOKEN is stored under /homepage"; fi; \
	  if [ "$$prc" -ne 0 ]; then echo "the run failed (above): run this target again; with the secret stored it repairs the user and the rights without rotating the token" >&2; exit $$prc; fi; \
	  if [ -n "$$lines" ]; then echo "next: make homepage-deploy (the dashboard reads the new token at its start)"; else echo "token kept; user and rights as described"; fi)

# What the dashboard's token can read beyond the widget's three paths (TASK-127 review): the HTTP status of each, with
# the token from the store's /homepage in the environment, never on a command line or printed (curl reads the header on
# stdin). 200 on nodes/localhost/report means the token reads PBS's system report (hosts, network, datastore, user and
# ACL configuration): record it in TASK-127; the operator decides whether that is acceptable. For the report it also
# says, without printing the body, how often the body names "client-key" and whether it holds the sign-in realm's
# client key itself: SSO_PBS_CLIENT_SECRET (store path /authentik) reaches grep as a pattern file on a descriptor, never
# on a command line. TLS is not verified (-k), as the widget's own requests are not (the certificate is self-signed).
#   scripts/secrets.py run /homepage /authentik -- make homepage-pbs-token-check
PBS_TOKEN_CHECK_PATHS := status/datastore-usage nodes/localhost/status nodes/localhost/tasks nodes/localhost/rrd?timeframe=hour&cf=AVERAGE nodes/localhost/report
homepage-pbs-token-check:
	@set -eu; : "$${HOMEPAGE_PBS_TOKEN:?run under scripts/secrets.py run /homepage -- make …}"; \
	for path in $(foreach p,$(PBS_TOKEN_CHECK_PATHS),'$(p)'); do \
	  body="$$(printf 'Authorization: PBSAPIToken=$(PBS_DASHBOARD_TOKENID):%s\n' "$$HOMEPAGE_PBS_TOKEN" \
	    | curl -q -sk -w '\n%{http_code}' --max-time 30 -H @- "https://$(PBS_HOST):8007/api2/json/$$path" || true)"; \
	  code="$${body##*$$'\n'}"; body="$${body%$$'\n'*}"; [ -n "$$code" ] || code=000; \
	  if [ "$$path" != nodes/localhost/report ]; then printf '%s %s\n' "$$code" "$$path"; continue; fi; \
	  named="$$(printf '%s' "$$body" | grep -o client-key | wc -l | tr -d ' ')"; \
	  if [ -z "$${SSO_PBS_CLIENT_SECRET:-}" ]; then key="not compared (SSO_PBS_CLIENT_SECRET not set: add /authentik)"; \
	  elif printf '%s' "$$body" | grep -qF -f <(printf '%s\n' "$$SSO_PBS_CLIENT_SECRET"); then key="PRESENT"; else key="absent"; fi; \
	  printf '%s %s (body not shown): "client-key" named %s times; the realm'"'"'s client key: %s\n' "$$code" "$$path" "$$named" "$$key"; \
	  unset body; done

# The dashboard's API key in Jellyfin for the Jellyfin card (streams, library figures), written to the store
# (HOMEPAGE_JELLYFIN_API_KEY at /homepage) without being printed. Does nothing when the store already holds one.
#   scripts/secrets.py run /media -- make homepage-jellyfin-key HOMEPAGE_JELLYFIN_KEY_APPROVED=yes
homepage-jellyfin-key:
	@test "$(HOMEPAGE_JELLYFIN_KEY_APPROVED)" = yes || (echo "Approve the dashboard's API key in Jellyfin with HOMEPAGE_JELLYFIN_KEY_APPROVED=yes" >&2; exit 1)
	@set -euo pipefail; \
	if scripts/secrets.py run /homepage -- bash -c 'test -n "$${HOMEPAGE_JELLYFIN_API_KEY:-}"' 2>/dev/null; then echo "HOMEPAGE_JELLYFIN_API_KEY is already in the store: nothing created"; exit 0; fi; \
	MEDIA_ADMIN_USER=admin $(VENV)/bin/python scripts/homepage-jellyfin-key.py | scripts/secrets.py set /homepage

# Writes the three Secrets of the dashboard from the environment (never printed), hands it to Argo CD and
# restarts it when a Secret changed. Every value is optional; a widget without its credential says so on the
# page. Read from the environment:
#   HOMEPAGE_PVE_TOKEN (make homepage-pve-token); PVE_EXPORTER_USER, _TOKEN_NAME, _TOKEN_VALUE (old host, path /);
#   HOMEPAGE_PBS_TOKEN (make homepage-pbs-token): Secret homepage-widgets, read by Homepage itself, not the widget API;
#   HOMEPAGE_PLEX_TOKEN, HOMEPAGE_QBIT_USERNAME, HOMEPAGE_QBIT_PASSWORD, HOMEPAGE_JELLYFIN_API_KEY (make homepage-jellyfin-key);
#   HOMEPAGE_PERSONAL_SERVICES_B64, HOMEPAGE_PERSONAL_WIDGETS_B64: base64 of the YAML added to services.yaml
#   and widgets.yaml (links and location that do not belong in a public repository).
#   scripts/secrets.py run / /homepage -- make homepage-deploy HOMEPAGE_DEPLOY_APPROVED=yes
homepage-deploy:
	@test "$(HOMEPAGE_DEPLOY_APPROVED)" = yes || (echo "Approve the dashboard deployment with HOMEPAGE_DEPLOY_APPROVED=yes" >&2; exit 1)
	@kubectl --context doku-lab create namespace homepage --dry-run=client -o yaml | kubectl --context doku-lab apply -f - >/dev/null
	@set -euo pipefail; k="kubectl --context doku-lab -n homepage"; \
	version() { $$k get secret homepage-metrics homepage-widgets homepage-personal -o jsonpath='{.items[*].metadata.resourceVersion}' 2>/dev/null || true; }; \
	before="$$(version)"; legacy=""; \
	if [ -n "$${PVE_EXPORTER_TOKEN_VALUE:-}" ]; then legacy="$${PVE_EXPORTER_USER}!$${PVE_EXPORTER_TOKEN_NAME}=$${PVE_EXPORTER_TOKEN_VALUE}"; fi; \
	$$k create secret generic homepage-metrics --dry-run=client -o yaml \
	  --from-env-file=<(printf 'PVE_TOKEN=%s\nPVE_LEGACY_TOKEN=%s\nPLEX_TOKEN=%s\nQBIT_USERNAME=%s\nQBIT_PASSWORD=%s\nJELLYFIN_API_KEY=%s\n' \
	    "$${HOMEPAGE_PVE_TOKEN:-}" "$$legacy" "$${HOMEPAGE_PLEX_TOKEN:-}" "$${HOMEPAGE_QBIT_USERNAME:-}" "$${HOMEPAGE_QBIT_PASSWORD:-}" "$${HOMEPAGE_JELLYFIN_API_KEY:-}") \
	  | $$k apply -f - >/dev/null; echo "secret/homepage-metrics applied"; \
	$$k create secret generic homepage-widgets --dry-run=client -o yaml \
	  --from-env-file=<(printf 'PBS_TOKEN=%s\n' "$${HOMEPAGE_PBS_TOKEN:-}") \
	  | $$k apply -f - >/dev/null; echo "secret/homepage-widgets applied"; \
	$$k create secret generic homepage-personal --dry-run=client -o yaml \
	  --from-file=services.yaml=<(printf '%s' "$${HOMEPAGE_PERSONAL_SERVICES_B64:-}" | base64 -d) \
	  --from-file=widgets.yaml=<(printf '%s' "$${HOMEPAGE_PERSONAL_WIDGETS_B64:-}" | base64 -d) \
	  | $$k apply -f - >/dev/null; echo "secret/homepage-personal applied"; \
	kubectl --context doku-lab apply -f services/argocd/apps/homepage.yaml; \
	if [ -n "$$before" ] && [ "$$before" != "$$(version)" ] && $$k get deployment homepage >/dev/null 2>&1; then $$k rollout restart deployment/homepage; fi
	$(call ARGOCD_WAIT,homepage)
	kubectl --context doku-lab -n homepage rollout status deployment/homepage --timeout=300s

# ─────────────────────────────────────────────
# The rack display's kiosk (work package #466, parent #464; docs/guides/rack-display-kiosk.md): Cage and Chromium on
# a minimal Debian 13 guest, a Grafana playlist through a loopback proxy that holds the kiosk's read-only token. The
# guest and its inventory come from the kiosk VM's root (work package #465): KIOSK_DIR's ansible_inventory output, or
# KIOSK_INVENTORY, an inventory file with the group `kiosk`. The token comes from the environment only (never
# printed, written root-only on the guest):
#   scripts/secrets.py run /kiosk -- make kiosk-configure KIOSK_CONFIGURE_APPROVED=yes
# KIOSK_ANSIBLE_ARGS passes extra arguments to ansible-playbook, e.g. --check.
# ─────────────────────────────────────────────

KIOSK_INVENTORY ?=

.PHONY: kiosk-role-check kiosk-configure

# Offline only: the playbook's syntax and the role's rendered units, flags, policies and supervision (kiosk-check is the
# VM root's, #465).
kiosk-role-check:
	$(ANSIBLE) ansible/playbooks/configure-kiosk.yml --syntax-check -i ansible/inventories/homelab.yml
	$(VENV)/bin/python tests/kiosk.py

kiosk-configure:
	@test "$(KIOSK_CONFIGURE_APPROVED)" = yes || (echo "Approve configuration of the rack display's kiosk with KIOSK_CONFIGURE_APPROVED=yes" >&2; exit 1)
	@test -n "$${GRAFANA_KIOSK_TOKEN:-}" || { echo "Set GRAFANA_KIOSK_TOKEN in the environment (store path /kiosk: scripts/secrets.py run /kiosk -- make kiosk-configure ...)" >&2; exit 1; }
	@if [ ! -x "$(ANSIBLE)" ]; then $(MAKE) setup-controller; fi
	@$(COLLECTIONS_STEP) # the verified doku.infra release, reinstalled from its checked file
	@set -euo pipefail; umask 077; inventory="$(KIOSK_INVENTORY)"; \
	if [ -z "$$inventory" ]; then \
	  inventory="$(CURDIR)/.local/inventory/kiosk-inventory.json"; mkdir -p "$(CURDIR)/.local/inventory"; \
	  test -d "$(KIOSK_DIR)" || { echo "No $(KIOSK_DIR): give KIOSK_INVENTORY=<inventory with the group kiosk>" >&2; exit 1; }; \
	  $(TOFU) -chdir=$(KIOSK_DIR) output -json ansible_inventory > "$$inventory"; \
	fi; \
	ANSIBLE_HOST_KEY_CHECKING=True $(ANSIBLE) -i "$$inventory" ansible/playbooks/configure-kiosk.yml --diff $(KIOSK_ANSIBLE_ARGS)

# Suricata and syslog-ng on pfSense from the terminal (#588, ADR-033): services/suricata/suricata.yaml entered through
# the packages' own configuration functions, over the existing SSH access to pfSense (admin@192.168.0.1; no credential
# here). The plan prints what would change, what the packages' functions change beside it (cron jobs, a pf reload with
# no rule added) and its digest, and writes nothing; it refuses (exit 1) anything outside a passive IDS on LAN,
# syslog-ng beyond its loopback listener and its three pinned objects, other package versions, a YAML key with no known field
# (services/suricata/pfsense-fields.yaml). apply takes the digest of the plan read (SURICATA_PFSENSE_PLAN) and leaves
# the instance, syslog-ng and the scheduled rule download off; the start steps are separate:
#   make suricata-pfsense-start STEP=rules|suricata|syslog-ng SURICATA_PFSENSE_PLAN=<its start digest> SURICATA_PFSENSE_APPROVED=yes
# Every write copies /conf/config.xml on pfSense first (/root/suricata-pfsense, kept until removed by hand). rollback
# without approval shows (redacted) what it would restore from the oldest copy (SURICATA_PFSENSE_BACKUP=config-<UTC>.xml
# for another) and its digest; with SURICATA_PFSENSE_PLAN=<that digest> SURICATA_PFSENSE_APPROVED=yes it stops the
# instances, restores the three package sections and leaves everything off. It reads neither the YAML nor the mapping.
# The manual path in the web interface: docs/guides/suricata-ids-activation.md.
.PHONY: suricata-pfsense-plan suricata-pfsense-apply suricata-pfsense-start suricata-pfsense-rollback

suricata-pfsense-plan:
	@rc=0; $(VENV)/bin/python scripts/suricata-pfsense.py plan || rc=$$?; test $$rc -eq 0 -o $$rc -eq 2

suricata-pfsense-apply:
	@test "$(SURICATA_PFSENSE_APPROVED)" = yes || (echo "Read 'make suricata-pfsense-plan' first, then approve with SURICATA_PFSENSE_APPROVED=yes" >&2; exit 1)
	@test -n "$(SURICATA_PFSENSE_PLAN)" || (echo "Name the plan you read: SURICATA_PFSENSE_PLAN=<the digest make suricata-pfsense-plan printed>" >&2; exit 1)
	SURICATA_PFSENSE_APPROVED=yes SURICATA_PFSENSE_PLAN="$(SURICATA_PFSENSE_PLAN)" $(VENV)/bin/python scripts/suricata-pfsense.py apply

suricata-pfsense-start:
	@test "$(SURICATA_PFSENSE_APPROVED)" = yes || (echo "Approve the start step with SURICATA_PFSENSE_APPROVED=yes" >&2; exit 1)
	@test -n "$(STEP)" || (echo "Name the step: STEP=rules, then STEP=suricata, then STEP=syslog-ng" >&2; exit 1)
	@test -n "$(SURICATA_PFSENSE_PLAN)" || (echo "Name the step you read: SURICATA_PFSENSE_PLAN=<the start digest make suricata-pfsense-plan printed for it>" >&2; exit 1)
	SURICATA_PFSENSE_APPROVED=yes SURICATA_PFSENSE_PLAN="$(SURICATA_PFSENSE_PLAN)" $(VENV)/bin/python scripts/suricata-pfsense.py start "$(STEP)"

suricata-pfsense-rollback:
	@test "$(SURICATA_PFSENSE_APPROVED)" != yes -o -n "$(SURICATA_PFSENSE_PLAN)" || (echo "Name the rollback you read: SURICATA_PFSENSE_PLAN=<the digest make suricata-pfsense-rollback printed>" >&2; exit 1)
	@rc=0; SURICATA_PFSENSE_APPROVED="$(SURICATA_PFSENSE_APPROVED)" SURICATA_PFSENSE_PLAN="$(SURICATA_PFSENSE_PLAN)" $(VENV)/bin/python scripts/suricata-pfsense.py rollback $(if $(SURICATA_PFSENSE_BACKUP),--backup "$(SURICATA_PFSENSE_BACKUP)") || rc=$$?; test $$rc -eq 0 -o $$rc -eq 2
