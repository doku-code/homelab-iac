"""doku_proxmox_bootstrap: a host-specific, unattended Proxmox VE installer from a validated deployment input.

Incubated in homelab-iac (#1107) behind a package-shaped seam: nothing here imports site code or names a site value;
the site passes its settings (pins, profiles) and its paths. Stages are separate functions, each idempotent:
deployment_input.load (input), plan.build (plan), iso.build (iso), installation_result.build (the result). Discovery,
NetBox and Phase come in, and the installation's result goes out, through their contracts (contracts.CONTRACTS: one
closed schema file each under schemas/), never through an import.
"""

__version__ = "0.1.0"


class Refused(Exception):
    """A refusal: the input, the plan or the artifact is not what may be installed. The message says why."""
