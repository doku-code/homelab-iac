---
id: GUIDE-operator-procedure-p340-amt
title: "ThinkStation P340 Tiny: BIOS, Intel AMT and remote power"
summary: "What to do at a P340 Tiny before its network installation, how Intel AMT starts it from far away, and what was seen to work."
type: guide
status: current
importance: 3
created: 2026-12-31
updated: 2027-01-02
last_verified: 2027-01-02
tags: [guide, proxmox, bare-metal, amt, operator-procedure]
related: [GUIDE-proxmox-ve-automated-installation, GUIDE-operator-procedure-pve-rack, GUIDE-operator-media-preparation-mac]
---

# ThinkStation P340 Tiny: BIOS, Intel AMT and remote power

For `pve-k3s-01`, `02` and `03`. This page covers what is special about this model. The installation itself is the same
as for every machine: [network provisioning](network-provisioning.md).

Everything below was done on the first P340 on 2027-01-02, except what is marked **not tried**. **AMT** is the remote
management inside the machine's own network chip: it answers even when the machine is off. **MEBx** is its setup screen.

## Once, at the machine

Connect a display, a keyboard and the **onboard** network port. AMT never uses the 25 GbE card.

1. **BIOS** (F1 at the logo):

   | Setting | Value | Why |
   |---|---|---|
   | Secure Boot | Off | the network boot files are not signed for it |
   | IPv4 network boot | On | the installation comes over the network |
   | Wake on LAN | **Primary** | with "Automatic" a remote wake starts from the network, not from the disk |
   | Enhanced Power Saving Mode | Off | AMT does not answer when it is on |
   | Intel Manageability Control, Ctrl-P to enter MEBx | On | both are the default |

2. **MEBx** (Ctrl+P at the logo, several times; the prompt may be hidden). The factory password is `admin`. If it is
   refused, stop: somebody configured AMT before.
   - Set the new password: the one prepared in Phase, under `/hosts/<machine>`, `AMT_PASSWORD`.
   - Network: DHCP off, then the machine's own AMT address, mask, gateway and DNS. NetBox reserves that address; it is
     not the address of Proxmox.
   - Activate network access. Leave **User Consent** as it is: the remote screen then needs a code shown at the machine.
3. Save and restart. Nothing else needs a person at the machine.

After an installation, the BIOS settings can also be read and changed from Linux, with no password while no BIOS
administrator password is set: `/sys/class/firmware-attributes/thinklmi/attributes/<name>/current_value`. A change
counts from the next start.

## From far away

| Action | Result |
|---|---|
| Read the power state, switch on, switch off | Works. Proxmox answers about 40 seconds after switching on |
| Start once from the network | Works: the boot choice is used one time, the next start is the disk again |
| Wake-on-LAN | Works, and starts Proxmox, with the setting above |
| Remote screen (KVM), serial console, remote media | **Not tried.** The machine reports that it supports them; the remote screen is off |

Switching off over AMT is like pulling the cord. Shut Proxmox down normally first.

With "start once from the network", a complete reinstallation needs nobody at the machine: the machine starts, waits for
its approval, clears the drives the plan names, installs, restarts and is checked. Measured: 4 minutes from the approval
to the checked system ([what starts by itself](network-provisioning.md#what-starts-by-itself)).

## Good to know

- **Without TLS, AMT's traffic is not encrypted:** it can be read and changed on the LAN, and a weak password can be
  guessed from a recorded login. Use it from the workstation only, never open it beyond the LAN. TLS is **not tried** yet.
- **Firmware:** the AMT firmware before 14.1.80 has a flaw that lets somebody on the network make it stop answering
  ([INTEL-SA-01427](https://www.intel.com/content/www/us/en/security-center/advisory/intel-sa-01427.html)). Compare the
  version in the BIOS, Main. Updating is a separate decision.
- **A drive with Windows:** the firmware may start it before Proxmox. Name it in the plan as a drive to clear
  ([the machine](network-provisioning.md#the-machine)).
- **The screen freezes when the installer starts** unless the kernel gets `i915.modeset=0`. Our boot menu adds it.

## Do not use

| Where | Option | What it does |
|---|---|---|
| BIOS, Intel Manageability | Manageability Reset; Manageability Control off | erases the AMT setup, or disables it |
| MEBx | Unconfigure Network Access; Full or Partial Unprovision | erases the AMT setup |
| Motherboard | clearing the CMOS, or removing its battery | AMT's password is the factory one again |
| AMT boot options | Remote Secure Erase, Remote Platform Erase | erases the drives |

## Sources

The BIOS menus, the MEBx rules and the options to avoid come from Lenovo and Intel; the rest was seen on the machine.

- [Lenovo BIOS Simulator, ThinkStation P340 Tiny](https://download.lenovo.com/bsco/index.html)
- [Lenovo, P340 Tiny hardware maintenance manual](https://download.lenovo.com/pccbbs/thinkcentre_pdf/p340_tiny_hmm_en.pdf)
- [Intel, getting started with AMT](https://www.intel.com/content/www/us/en/developer/articles/guide/getting-started-with-active-management-technology.html)
- [Intel, AMT manual setup](https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/manualsetupandconfigurationfromrelease60.htm)
- [Intel, boot options for the next start](https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/setordisablebootconfigurationsettingsforthenextboot.htm)
