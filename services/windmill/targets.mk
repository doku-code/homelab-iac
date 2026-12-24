WINDMILL_DIR := terraform/stacks/pve-core-windmill
# Every target in this file is refused outright (#821; the live k3s targets windmill-deploy, -bootstrap, -sso,
# -push and -k3s-check are elsewhere and not refused): the root described the Windmill CT on pve-core (.11), which is gone; Windmill runs in k3s
# (TASK-025). Its endpoint defaults to pve-core, and windmill-configure.sh reaches pve-core as root over SSH and acts
# on whatever CT carries the root's ctid and the name windmill. The bodies stay below the refusal until the legacy
# decision deletes them (docs/investigations/tooling-inventory-of-scripts-repetition-and-extraction-candi.md).
WINDMILL_REFUSED = @echo "$(WINDMILL_DIR): the Windmill CT on pve-core it described is gone; Windmill runs in k3s. This legacy root and its scripts are refused (work package 821)." >&2; exit 1
.PHONY: windmill-plan windmill-apply windmill-configure windmill-address windmill-access
windmill-plan:
	$(call LEGACY_ENDPOINT_GUARD,$(WINDMILL_DIR))
	$(WINDMILL_REFUSED)
	terraform -chdir=$(WINDMILL_DIR) init -input=false -lockfile=readonly
	terraform -chdir=$(WINDMILL_DIR) validate
	$(VENV)/bin/python scripts/windmill-plan.py plan

windmill-apply:
	$(call LEGACY_ENDPOINT_GUARD,$(WINDMILL_DIR))
	$(WINDMILL_REFUSED)
	$(VENV)/bin/python scripts/windmill-plan.py apply

windmill-configure:
	$(WINDMILL_REFUSED)
	@test "$(WINDMILL_CONFIGURE_APPROVED)" = yes || (echo "Approve convergence of the dedicated CT"; exit 1)
	WINDMILL_CONFIGURE_APPROVED=yes bash scripts/windmill-configure.sh

windmill-address:
	$(WINDMILL_REFUSED)
	@bash scripts/windmill-configure.sh address

windmill-access:
	$(WINDMILL_REFUSED)
	@bash scripts/windmill-configure.sh access
