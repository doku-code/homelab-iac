"""doku_proxmox_bootstrap: a host-specific, unattended Proxmox VE installer from a validated deployment input.

Incubated in homelab-iac (#1107) behind a package-shaped seam: nothing here imports site code or names a site value;
the site passes its settings (pins, profiles) and its paths. Stages are separate functions, each idempotent:
deployment_input.load (input), plan.build (plan), iso.build (iso). Discovery, NetBox and Phase come in through their
contracts (doku.hardware-observation/1, doku.deployment-input/1), never through an import.
"""

__version__ = "0.1.0"


class Refused(Exception):
    """A refusal: the input, the plan or the artifact is not what may be installed. The message says why."""
