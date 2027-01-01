---
title: 'ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M'
description: 'The operator''s procedure for the three P340 Tiny with Intel AMT, phases A to M: what is verified and what is still to validate on our hardware.'
published: true
tags:
- guide
- current
- proxmox
- bare-metal
- amt
- operator-procedure
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M

> **ID:** GUIDE-operator-procedure-p340-amt · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [67de3f7e743b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/67de3f7e743be06171779c541c014a270453f694/docs/guides/operator-procedure-p340-amt.md) · `docs/guides/operator-procedure-p340-amt.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/operator-procedure-p340-amt.md)
>
> **Related:** [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [Beelink mini PC (`pve-rack`, former `pve-infra`): operator procedure, phases A to M](/docs/guides/operator-procedure-pve-rack) · [Discovery and installation USB sticks: preparation on the Mac](/docs/guides/operator-media-preparation-mac)

Date: 2026-12-31. For `pve-k3s-01`, then `pve-k3s-02` and `pve-k3s-03`.

Status: no P340 has been connected to anything. Nothing here was tried on this hardware. This document authorizes no firmware change, AMT activation, power operation, disk wipe, installation or cluster join. Each needs your explicit authorization, each time.

How to read it:

- **\[S1\]** and so on point to the source list at the end.
- **(to validate on our hardware)** means: written from documents or from a virtual machine test, not yet seen on a P340.
- **open:** marks a question nobody has answered yet.
- **AMT**: remote management firmware that answers on the network even when the operating system is down. **ME**: the small processor that runs it. **MEBx**: the ME setup screen, reached with a keyboard at the machine.
- "The lead" is the coordinating agent session on `agent-compute-01`.

**To install now, use [Install Proxmox VE by hand from the official ISO](/docs/guides/operator-manual-proxmox-install)** (2027-01-01). Phases A and B below are still the checks to do
first. Storage (operator, 2027-01-01): one NVMe for Proxmox, ext4, never a mirror; a second NVMe is optional and is fitted
after the installation. Intel AMT (phases G to J) is not needed to install Proxmox and comes later.

## Overview

| Phase | What | Can you do it now? | Basis |
|---|---|---|---|
| A | Offline physical inspection | **Yes, now** | Lenovo documents; to validate on our hardware |
| B | BIOS and ME firmware assessment | **Yes, now** (look only) | Lenovo and Intel documents; to validate on our hardware |
| C | Bootable hardware discovery | **Yes, now** | Tested twice in a disposable VM; not yet from a physical USB stick |
| D | NetBox asset reconciliation | After engineering: two library versions are merged and being released (no credential needed, #1178) | Our tooling; not yet run for a physical machine |
| E | Network address reservation | After engineering: same as D | Intel documents for the address rules; to validate on our hardware |
| F | Phase credential preparation | After engineering: same as D | Intel and Lenovo documents for the password rules; to validate on our hardware |
| G | MEBx and AMT activation | Needs your authorization, after E and F | Intel documents and Lenovo guides for other machines; to validate on our hardware |
| H | Management network connection | Needs your authorization, after G | Lenovo and Intel documents; to validate on our hardware |
| I | TLS configuration and verification | Needs your authorization, after H | Intel documents; tool not chosen; to validate on our hardware |
| J | Remote management validation | Needs your authorization, after I | Intel documents; to validate on our hardware |
| K | Automated Proxmox installation | After engineering: no installer for a physical machine can be produced yet. Then needs your authorization | ISO generator tested in a VM; a complete installation succeeded in a disposable VM on 2026-12-31 (two refusals proven, 32 checks); not yet on hardware |
| L | Post-installation configuration | After engineering: not implemented for these machines | Nothing to verify yet |
| M | Optional cluster membership | Needs your authorization: separate operation, never automatic | Not covered by the sources |

**What to do today:** prepare the two discovery sticks ([the stick preparation on the Mac](/docs/guides/operator-media-preparation-mac)), then do A, B and C on the first P340. Stop there.

## Never do this

These erase or disable an AMT configuration, or erase a disk. No step below needs them.

| Where | Option | Effect |
|---|---|---|
| BIOS, Advanced > Intel(R) Manageability | **Intel(R) Manageability Reset** = Enabled | Resets AMT and the MEBx password \[S1\] |
| Same menu | **Intel(R) Manageability Control** = Disabled | Unprovisions AMT, then disables it \[S1\] |
| BIOS, Security > Hard Disk Password | **Security Erase HDD Data** | Do not open it \[S1\] |
| BIOS | **Load Optimal Defaults** | Effect on AMT not verified: avoid it |
| MEBx | **Unconfigure Network Access** | Returns AMT to unconfigured and clears settings \[S7, S9\] |
| MEBx | **Full Unprovision**, **Partial Unprovision** | Erases the AMT configuration \[S13\] |
| Motherboard | Clearing the CMOS or removing its battery | Returns the MEBx password to the factory default \[S47\] |
| AMT boot options | **Remote Secure Erase**, **Remote Platform Erase** | Erases the drive \[S14\] |

Leave the remote-screen consent setting (**User Consent > User Opt-in**) at its default.

---

## A. Offline physical inspection

**You can do this now.** Power off, power cord out, no network cable in any port. It stays that way until phase B.

1. Look for the machine type on the label. 30DE, 30DF, 30DG, 30DR or 30DS is a P340 Tiny. \[S1\] (to validate on our hardware)
2. Do not copy the serial number, UUID or MAC addresses. Phase C collects them. The label is only for comparing later.
3. Find the **onboard** RJ-45 port. It is the Intel I219-LM, the only built-in Ethernet port. \[S8\] This port carries AMT. Do not cable it yet. (to validate on our hardware)
4. Check whether a 25 GbE card is fitted. The cards are not all here yet. This card never carries AMT: AMT belongs to the network chip on the motherboard. \[S1, S4\]
5. If you open the machine, check the two M.2 slots, labelled SSD1 and SSD2. \[S12\] The machine takes up to two M.2 NVMe drives. \[S8\] (to validate on our hardware)
6. If it is open, check that at least one memory module is in slot 0. The ME needs it to run. \[S4\] (to validate on our hardware)
7. A vPro sticker is not proof of AMT. Phase B decides.

Report to the lead: 25 GbE card fitted or not, number of M.2 drives fitted, anything damaged or missing. No serial numbers.

If parts arrive later, repeat phase C after fitting them. An observation describes the machine as it was that day.

---

## B. BIOS and ME firmware assessment

**You can do this now.** Look only: change nothing, and leave without saving. Keep every network cable unplugged.

Connect a display to a port on the machine itself, a USB keyboard and power.

### BIOS identification and firmware version

1. Power on and press **F1** at the Lenovo logo. The key prompts are hidden by default, but the keys work. \[S1, S2\] (to validate on our hardware)
2. In **Main**, check the machine type against the list in A.1, and the processor: i5-10500. \[S1\] Intel lists it as vPro eligible. \[S10\] That alone does not prove AMT is present. \[S11\] (to validate on our hardware)
3. In **Main**, write down the **ME Firmware Version**. \[S1\] The discovery tool cannot read it. It does read the BIOS revision, so you need not copy that. (to validate on our hardware)
4. Compare the ME version with **14.1.80**. Older 14.1 versions have a flaw that lets an unauthenticated network attacker cause a denial of service. \[S3\] If yours is older, report it. Do not update now. (to validate on our hardware)
   - open: will the firmware be updated before AMT is activated? The checklist says to update first if Lenovo offers it. The runbook says it authorizes no firmware change.
   - open: has Lenovo published ME firmware 14.1.80 or later for the P340 Tiny? The download service refused automated access. Check the support page by hand.

### AMT capability

5. Open **Advanced > Intel(R) Manageability**. Write down the exact text of **Manageability Type**. \[S1\] (to validate on our hardware)

| What you see | Meaning | Next |
|---|---|---|
| The type names AMT | Full AMT | Continue |
| **Standard Manageability** | Power, boot control and redirection, but no KVM (remote screen) and no wireless \[S17\] | Tell the lead: this unit follows the non-AMT path |
| **Small Business Technology** | An older Intel product level \[S18\]; not expected here | Stop, tell the lead |
| No Manageability menu | Probably a non-vPro unit. Lenovo sold the P340 Tiny with and without vPro \[S8\] | Stop, tell the lead |

### Settings that AMT needs

6. Compare these values and note only the differences. Do not correct them now; that is phase G. (to validate on our hardware)

| Menu | Setting | Needed value |
|---|---|---|
| Advanced > Intel(R) Manageability | Intel(R) Manageability Control | Enabled (default) \[S1\] |
| Same | Press <Ctrl-P> to Enter MEBx | Enabled (default) \[S1\] |
| Same | USB Provisioning | Disabled (default) \[S1\] |
| Devices > Network Setup | Onboard Ethernet Controller | Enabled. Disabling it disables AMT \[S1\] |
| Power | Enhanced Power Saving Mode | Disabled. When enabled, AMT cannot be used \[S1\] |

7. In **Main > System Summary**, look at M.2 Drive 1, M.2 Drive 2 and SATA Drive 1. \[S1\] Phase C records the details. (to validate on our hardware)
8. Leave the BIOS without saving. Do not enter MEBx.

Report to the lead: the ME firmware version, the exact Manageability Type text, and any setting that differs.

---

## C. Bootable hardware discovery

**You can do this now.** It needs no network and no credentials. The collector only reads. In both VM test runs it wrote nothing to the target disks.

Prepare sticks A and B first: [the stick preparation on the Mac](/docs/guides/operator-media-preparation-mac).

1. Check that every network cable is unplugged.
2. Insert stick A (Debian live) and stick B (`DOKUSTICK`). Remove any other USB storage.
3. Power on and press **F12** at the logo. Choose stick A for this one start. \[S2\] (to validate on our hardware)
4. In the menu, choose the first entry, `Live system (amd64)`. Add no boot parameter. It logs in by itself. (to validate on our hardware)
5. At the shell, type exactly:

   ```sh
   sudo mount -o uid=$(id -u),gid=$(id -g) LABEL=DOKUSTICK /mnt
   sudo python3 -I -B /mnt/collector.py > /mnt/observation.json; echo collector exit $?
   sync; sudo umount /mnt
   sudo poweroff
   ```

   - Expect `collector exit 0`. With any other number, note the message and continue with the last two lines.
   - If `mount` fails, stop: do not run the second line. Without the stick, the result would be lost at power-off.
   - If the power-off asks you to remove the medium and press Enter, press Enter.
6. Remove both sticks. At the Mac, insert stick B and run:

   ```sh
   scp /Volumes/DOKUSTICK/observation.json ubuntu@192.168.0.30:repos/homelab-iac/.local/proxmox-install/pve-k3s-01/
   ```

   Use the name of the machine you just discovered: `pve-k3s-01`, `pve-k3s-02` or `pve-k3s-03`. `scp` overwrites without asking and does not check the name. If it says that the directory does not exist, see the media document.
7. Tell the lead that the file is there. The lead checks it with `make proxmox-install-check-observation PROXMOX_DEVICE=pve-k3s-01`.
8. After the lead confirms, delete the file from stick B. It holds serial numbers and MAC addresses.

Do one machine at a time. Every run writes the same file name on stick B.

Know this:

- On some machines, booting the stick changes the firmware's boot order. Check the order before phase K. (to validate on our hardware)
- The discovery reports whether an ME device is visible to Linux. It does not prove AMT and gives no AMT version. That is why B.3 and B.5 are read by hand.
- An installation plan is accepted for 7 days after the observation. Today's discovery serves the inventory and the early checks. **Expect to repeat phase C shortly before phase K.**
- open: will the P340 firmware start this Debian image if Secure Boot is on? If it refuses, stop and report the message. Do not change Secure Boot.
- open: which keyboard layout does the live system use? The sources do not say. Check `$`, `(`, `/` and `>` on screen before you press Enter.

---

## D. NetBox asset reconciliation

**After engineering:** needs two library versions that are merged and being released (no credential needed, #1178).

1. The tooling compares the observation with the planned NetBox device. It fills empty fields, reports conflicts and never deletes.
2. Compare the end of the serial number the lead shows you with the machine's label. A name or address does not prove which machine it is.
3. Decide on each conflict the lead reports.

You type no serial number, MAC address or UUID. The ME version and the Manageability Type come from your phase B report.

---

## E. Network address reservation

**After engineering:** same dependency as D.

Each P340 needs two addresses: one for Proxmox, one for AMT.

1. The lead reserves both in NetBox: free and outside the DHCP range.
2. Both must be static. Intel allows these combinations on wired Ethernet \[S6\] (to validate on our hardware):

   | Operating system | AMT | Result |
   |---|---|---|
   | Static | Static, own address | Valid. **Used here.** |
   | Static | Same static address | Valid, but needs an extra setting |
   | DHCP | DHCP | Valid, one shared address |
   | Static | DHCP | Invalid |
   | DHCP | Static | Not supported |

3. The lead chooses the AMT host name. With its own static address, AMT can have a name of its own, and may need a DNS record. \[S7\]
4. Before phase G, get these from the lead: AMT address, subnet mask, gateway, DNS server, host name, domain name.

No VLAN, router or switch change is part of this procedure.

- open: which card carries the Proxmox address, the onboard port or the 25 GbE card? The installer binds to one card by its MAC address.
- open: does AMT still answer when the system uses only the 25 GbE card and gives the onboard port no address? Intel does not describe this case. Test it on the first P340.

---

## F. Phase credential preparation

**After engineering:** same dependency as D.

1. The tooling creates the AMT password in Phase before phase G. You do not invent it.
2. At the machine, you read it from Phase. Never type it into a chat, a work package or a document.
   - open: what is the exact command to read it? The lead gives it when it exists.
3. The generated password must follow these rules. Neither list of forbidden characters is confirmed for AMT 14. (to validate on our hardware)
   - 8 to 32 characters. \[S19\]
   - At least one upper-case letter, one lower-case letter, one digit and one special character. \[S19\]
   - The underscore does not count as a special character. \[S20\]
   - No `:` `,` or `"` \[S20\], and no `<` `>` `&` or space \[S7\].
   - No characters that move between keyboard layouts. The layout MEBx uses is not documented.
4. At first setup, the MEBx password and the AMT network password are the same. Later, changing one does not change the other. \[S21\]
5. Optional, recommended by Intel: a BIOS supervisor password. Without one, a person at the machine may be able to provision AMT. \[S5\] If you want it, ask for it in Phase before phase G.
6. The Proxmox root password is separate. It also lives in Phase. Only its hash goes into the installer.

---

## G. MEBx and Intel AMT activation

**Needs your authorization.** Also needs phases E and F. Not validated on this hardware.

Finish AMT before installing the operating system. MEBx is only reachable at the machine.

- open: should the onboard port be cabled during activation? The runbook connects it before entering MEBx. Your phase order connects it in H. The sources do not say whether activation needs a link.

### BIOS settings

1. Press **F1** at the logo. \[S2\] Set the values in table B.6. \[S1\] (to validate on our hardware)
2. Optional: **Power > After Power Loss**. The default is Last State. Choose Power On if the machine must always restart after an outage. \[S1\] (to validate on our hardware)
3. Optional: in **Startup**, give the **Primary** and **Automatic** boot sequences the same order. The BIOS uses Automatic when "a communication device wakes the system up". \[S1\] An AMT power-on might count as that. (to validate on our hardware)
4. Leave **SOL Configuration > Console Type** at VT100+. \[S1\] (to validate on our hardware)
5. Press **F10** to save and exit.

### MEBx access

6. At the logo, press **Ctrl+P** several times. The prompt may not show. (to validate on our hardware)
   - Nothing happens: restart, press **F12** and look for "Intel Management Engine BIOS Extension". Lenovo documents this entry for the newer P3 Tiny only. \[S9\]
   - Still nothing: check **Press <Ctrl-P> to Enter MEBx** again. \[S1\]
   - **Startup > Fast Boot** is on by default. Turning it off may help you catch the key. \[S1\]
7. Choose **MEBx Login** and enter the factory password `admin`. It is a public default. \[S4, S7\] (to validate on our hardware)
   - **If `admin` is refused, stop.** Someone may have configured AMT already. \[S5\] Do not reset it. Tell the lead.
8. Enter the new password from Phase, twice. (to validate on our hardware)
   - If you are asked for the default password again, the new one broke a rule. MEBx may give no message. \[S9\]

### Configuration

The menu names come from Intel's guide \[S21\] and an older Lenovo guide \[S7\]. Wording and order can differ.

9. **Intel(R) AMT Configuration > Manageability Feature Selection** = Enabled. (to validate on our hardware)
10. **SOL/IDER/KVM** (or "Redirection features"): enable SOL (serial console), IDER (virtual media) and KVM (remote screen) if you want them. These switches cannot be turned on remotely later. \[S22, S23\] Leave **Legacy Redirection Mode** disabled. \[S7\] (to validate on our hardware)
11. **User Consent > User Opt-in**: do not change it. The default asks for a code for KVM only. \[S4\] A code appears on the machine's own screen, and someone there must read it out.
12. **Network Setup > Intel(R) ME Network Name Settings**: enter the host name and domain name. \[S4\] (to validate on our hardware)
13. **Network Setup > TCP/IP Settings > Wired LAN IPV4 Configuration**: **DHCP Mode** = Disabled, then enter address, subnet mask, gateway and DNS. \[S21\] This menu is not confirmed for AMT 14. (to validate on our hardware)
14. If the menu exists: **Power Control > Intel(R) ME ON in Host Sleep States** = **Desktop: ON in S0, ME Wake in S3, S4-5**. \[S7\] With "ON in S0" only, AMT stops answering when the machine is off. \[S24\] (to validate on our hardware)
15. **Activate Network Access**, then **Y**. On newer screens: **Network Access State** = **Network Active**. \[S7, S9\] This provisions AMT and opens it to the network. (to validate on our hardware)
    - The menu then shows "Unconfigure Network Access". Do not select it. \[S7\]
16. Exit and save. The machine restarts.

Manual setup gives **Admin Control Mode**, without buying a certificate. \[S4, S19\]

### Recovery from incomplete provisioning

Do not reset, unprovision or clear the CMOS in any of these cases.

| Situation | Do this |
|---|---|
| Stopped before the password change | Start again at step 6 (to validate on our hardware) |
| Asked for the default password again | The new password was refused. \[S9\] Ask the lead for one that follows the rules in F.3 |
| Password changed, network access not activated | Enter MEBx with the new password and continue at step 9 (to validate on our hardware) |
| Wrong address or name entered | Enter MEBx again and correct step 12 or 13 (to validate on our hardware) |
| AMT does not answer in phase H | See "If nothing answers" in phase H |
| MEBx password lost or refused | Stop. This always needs a person at the machine. Tell the lead |
| Power lost during setup | open: the sources do not describe the resulting state. Enter MEBx, look, and report before changing anything |

---

## H. Management network connection

**Needs your authorization**, together with G.

### Which port

| | Onboard RJ-45 | 25 GbE card |
|---|---|---|
| Chip | Intel I219-LM \[S8\] | The added card |
| Carries AMT | Yes \[S1, S4\] | Never |
| Use | AMT | The system, once the card is fitted and chosen in phase E |

1. Cable the **onboard** port to a normal port on the existing network. If only the 25 GbE card is cabled, AMT is unreachable. (to validate on our hardware)
2. Keep the machine on AC power. AMT needs power and a cabled port. \[S7, S22\]
3. Tell the lead. The lead runs the read-only checks from `agent-compute-01`, for this one address:

   ```bash
   for p in 16992 16993 16994 16995; do nc -zv -w 3 <amt-address> "$p"; done
   ```

   | Port | Use | Expected right after setup |
   |---|---|---|
   | 16992 | Web page and management, unencrypted | Open |
   | 16993 | The same over TLS | Closed until phase I |
   | 16994 | KVM, serial and media, unencrypted | Closed until enabled |
   | 16995 | The same over TLS | Closed until enabled |

   Port roles: \[S28, S34\]. (to validate on our hardware)
4. The lead reads the general settings and `CurrentControlMode`. Expect **2**, Admin. \[S37, S38\] Only `get` and `enumerate` are used. (to validate on our hardware)

**TLS is off at this point.** Someone who captures traffic on the same network may intercept or replay the login. \[S5\] Do phase I right after, and keep the unencrypted checks to a minimum.

### If nothing answers

1. Check AC power and the onboard cable.
2. Start the machine and check again. The ME naps when the machine is off, and its first reply can be slow. \[S24\]
3. Check the address in MEBx, and the BIOS values in table B.6.
4. If a system is installed, check that it uses its static address. A DHCP system with a static AMT is not supported. \[S6\]
5. Still nothing: report it. Do not unconfigure anything.

---

## I. TLS configuration and verification

**Needs your authorization.** MEBx has no TLS settings. \[S21\] Software does this over the network; you do nothing at the machine.

1. The lead sets the AMT clock first. Intel says enabling TLS afterwards fails if the network time was never set. \[S21\] (to validate on our hardware)
2. The lead prepares the certificate you chose. (to validate on our hardware)
   - Self-signed, created by AMT. Its name fields say "Unknown", so name checks fail. The controller must accept only its recorded fingerprint. \[S28\]
   - Signed by your own authority. AMT creates the key and the request. The private key never leaves AMT. \[S31\] Connect by name, not by address. \[S4\]
   - open: which of the two do you choose?
3. The lead enables TLS and refuses unencrypted connections. \[S32\] (to validate on our hardware)
4. The lead checks the certificate:

   ```bash
   openssl s_client -connect <amt-address>:16993 </dev/null 2>/dev/null \
     | openssl x509 -noout -fingerprint -sha256 -dates
   ```

   This only shows the certificate. The lead must compare the fingerprint with the recorded one, or check it against your authority.
5. The lead repeats the port check of H.3. Expect 16993 open and 16992 no longer usable. (to validate on our hardware)

- open: which tool configures TLS? The one named in the runbook, `rpc-go`, runs on the machine itself. \[S33\] At this point no operating system is installed. It was also never tested on a machine activated by hand.

---

## J. Remote management validation

**Needs your authorization for each test that changes something.** Use only a machine designated as unused: these tests start, stop and reboot it. Stay at the machine the first time.

### Read-only

1. The lead reads the general settings and firmware versions over TLS. (to validate on our hardware)
   - open: the exact commands over TLS. The runbook gives them for the unencrypted port 16992 only, and its power tool, `amtctrl`, cannot use TLS. \[S39\]

### KVM (remote screen)

2. An administrator enables KVM over the network. It stays off until then, even when MEBx allows it. \[S21\] The redirection ports are also closed by default. \[S21\] (to validate on our hardware)
3. Connect a display to the machine's own video output. KVM shows the processor's built-in graphics only. \[S9, S43\] (to validate on our hardware)
4. The lead opens a session. A code appears on the machine's screen. Read it to the lead. Without the code, no session starts. \[S4\] (to validate on our hardware)
5. Do not turn the display off during a session: it can drop. \[S23\]
6. Without any display, the sources disagree. Intel lists it as supported on AMT 14 \[S4\]; Lenovo says the screen is black \[S9\]. Keep an HDMI or DisplayPort dummy plug ready. (to validate on our hardware)
   - The consent code appears on the local screen. With the default setting, plan for a person and a display at the machine.
7. Do not use tools that need port 5900. It is no longer supported from firmware 14.1.70. \[S35\]

### Serial console (Serial-over-LAN)

8. It needs SOL enabled in MEBx (G.10) and the redirection ports opened. \[S21, S22\] (to validate on our hardware)
9. The lead opens a session and restarts the machine to see text output. (to validate on our hardware)
   - open: which settings make Proxmox show its boot loader, kernel and login on this port? The sources do not cover it.

### Remote power control

10. Close every KVM, serial and media session first. Power off and power cycle are refused while one is open. \[S41\]
11. Test in this order. (to validate on our hardware)

    | Action | Condition |
    |---|---|
    | Read the power state | None |
    | Power on | From sleep, hibernation or off \[S41\] |
    | Reset | Only while the machine is running \[S41\] |
    | Power off | Abrupt. Only with no system that matters |
    | Graceful shutdown | Needs Intel's LMS service in the operating system. \[S41\] Not verified on Linux: use the system's own shutdown |

12. Pull the power cord, plug it in again, and check whether AMT answers before the first start. The sources do not say. (to validate on our hardware)

### Boot-device selection

13. At the machine: **F12** at the logo, for one start. \[S2\]
14. Remotely: AMT offers hard drive, CD/DVD and PXE, for the next start only. \[S14, S42\] **A USB stick is not in Intel's list.** \[S14\] (to validate on our hardware)
15. To start a USB stick remotely, it would have to be first in the BIOS order. This procedure uses F12 instead.
16. Virtual media works for small rescue images. Lenovo calls a full installation over it "too slow and unstable". \[S9\] Phase K uses a USB stick.

---

## K. Automated Proxmox installation

**After engineering**, then **needs your authorization.** No ISO for a physical machine can be produced yet. A complete installation succeeded in a disposable VM on 2026-12-31; none on hardware yet.

### Before

1. Repeat phase C if the observation is older than 7 days or any part changed.
2. The lead prepares the plan. Read it: machine, target disk, excluded disks, existing data on the target, network, release.
3. If a drive holds data nobody recognises, stop and ask.
4. Authorize the plan by its digest. The authorization covers that digest only. Any change gives a new digest and needs a new authorization.
5. Write the installer stick for **this** machine: [the stick preparation on the Mac](/docs/guides/operator-media-preparation-mac).

- Proxmox release: 9.3-1, the settings' pin. The cluster runs 9.3.1 on all four nodes (read 2026-12-31), so the pin matches what a joining host needs. It is checked again before each installation.
- open: will the P340 firmware start the generated ISO if Secure Boot is on?

### At the machine

**This stick starts an automatic installation that erases the target disk. It asks nothing.**

6. Compare the name on the stick with the machine.
7. Remove every other USB storage device. Cable the network card chosen in phase E.
8. Insert the stick, power on, press **F12** and choose it. \[S2\] (to validate on our hardware)
9. Do not type anything. The machine powers off when it is finished. (to validate on our hardware)
10. Remove the stick **before** you power on again. Otherwise the installer could start again.
11. Power on. The login screen shows the SSH host key fingerprints. Read them to the lead, who compares them before the first connection. (to validate on our hardware)
12. Erase the stick once the lead accepts the installation.

### If it does not finish

- **The screen shows an error and the machine stays on.** Expected when the disk or the card does not match the plan. Photograph the error. Power off, remove the stick, tell the lead.
- **You do not know whether the disk was written.** Assume it was. Repeat phase C; the lead makes a new plan, which needs a new authorization.
- **AMT stops answering during the installation.** An installer that uses DHCP for a while is an unsupported mix with static AMT. Check again when the system has its static address. (to validate on our hardware)

---

## L. Post-installation configuration

**After engineering:** the Ansible configuration for these machines is not implemented.

What the installer's first start does by itself (written, not yet proven by a complete installation):

- It shows the host key fingerprints on the login screen.
- It writes a read-only report on the machine.
- It limits root's SSH login to keys. The password still works at the console and in the web interface.
- It joins no cluster and sends nothing.

1. The lead verifies the release, name, address, disks and SSH access.
2. The lead checks AMT again with the system running on its static address. (to validate on our hardware)
3. Start the machine once **without a keyboard**. On `pve-core`, a P350 Tiny, the boot loader waited forever for a key when none was attached, until a setting was changed by hand. Whether the P340 Tiny does the same is unknown. (to validate on our hardware)

---

## M. Optional cluster membership

**Needs your authorization.** Joining is a separate approved operation, never automatic. Nothing in phases A to L joins a cluster.

1. Finish A to L first, including the AMT checks. The first P340 validates the workflow for the other two.
2. The lead writes the join plan and its rollback on a decision work package. You decide there.

- open: the join procedure itself is not in the sources.

---

## Not verified

Carried over from the runbook, for what concerns the P340 Tiny.

About the unit:

1. Whether each unit was built with vPro. Only its BIOS screen can tell.
2. The exact words **Manageability Type** can show.
3. Whether the factory MEBx password is still the default.
4. Which M.2 slots are filled, and whether the 25 GbE card is present and seen.
5. The ME firmware version, and whether Lenovo offers 14.1.80 or later.

About the menus:

6. The MEBx screens of the P340 Tiny. The steps combine Intel's guide with Lenovo guides for a ThinkServer (2013) and a P3 Tiny (2024).
7. Whether F12 offers MEBx. The user guide does not mention AMT, MEBx or Ctrl+P.
8. Whether Lenovo's BIOS simulator matches this BIOS version, its menu names and its defaults.
9. Which keyboard layout MEBx uses.
10. Whether **Load Optimal Defaults** changes AMT settings, and how this model behaves after a CMOS reset.

About behaviour:

11. KVM with no display attached: Intel and Lenovo disagree. Intel is also silent on the resolution then used.
12. AMT when the system uses only the 25 GbE card, or uses DHCP during an installation.
13. The power settings offered on AMT 14, and AMT's behaviour just after a power outage.
14. Whether an AMT power-on uses the BIOS "Automatic" boot sequence.
15. Graceful shutdown on Linux or Proxmox.

Where Intel's current pages are silent and an older guide was used:

16. The forbidden password characters. \[S7, S20\]
17. A static address with manual setup. \[S6, S21\] Check on the first P340 that AMT answers on it.
18. The sleep states in which AMT stays reachable. \[S7, S24\]
19. Whether AMT shares the onboard port's MAC address, and DNS records for manual setup.
20. Rules for a self-signed certificate, and one-time boot choices. The AMT Guide was used. \[S14, S28\]

Where Intel's pages disagree:

21. Intel's Getting Started guide says manual setup ends in Admin Control Mode with consent on for KVM. \[S4\] A support article chooses "None" and first unconfigures network access. \[S46\] This procedure follows the first. It unconfigures nothing and leaves consent at the default.

About the tools:

22. The check commands in H and I were not run against an AMT machine.
23. `rpc-go` TLS setup on a machine activated by hand.
24. The discovery from a physical USB stick, and a complete automated installation.

## Sources

Copied from the runbook (read 2026-12-30); only those cited here. BIOS menus come from the data files behind Lenovo's public BIOS Simulator. Statements about our own tooling come from `docs/guides/proxmox-ve-automated-installation.md`, `docs/guides/proxmox-hosts.md` and `services/proxmox-install/settings.yaml` in homelab-iac.

- **S1** \[official\] Lenovo BIOS Simulator Center, "ThinkStation P340 Tiny (30DE,30DF,30DG,30DR,30DS)": https://download.lenovo.com/bsco/index.html
- **S2** \[official\] Lenovo, P340 Tiny User Guide, 5th edition: https://download.lenovo.com/pccbbs/thinkcentre_pdf/p340_tiny_ug_en.pdf . Hidden prompts: S1, "Option Keys Display".
- **S3** \[official\] Intel, INTEL-SA-01427: https://www.intel.com/content/www/us/en/security-center/advisory/intel-sa-01427.html
- **S4** \[official\] Intel, Getting Started with Intel Active Management Technology: https://www.intel.com/content/www/us/en/developer/articles/guide/getting-started-with-active-management-technology.html
- **S5** \[official\] Intel, Support Information for INTEL-SA-00709: https://www.intel.com/content/www/us/en/support/articles/000091553.html
- **S6** \[official\] Intel AMT Implementation and Reference Guide (below: "AMT Guide"), Configuring the Intel AMT IP Address: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/configuringtheintelamtipaddress.htm
- **S7** \[official, older: 2013, different machine\] Lenovo, Configuring and Using AMT on TS140 and TS440: https://download.lenovo.com/servers/thinkserver_config_amt_ts140_ts440_tr.pdf
- **S8** \[official\] Lenovo PSREF, ThinkStation P340 Tiny: https://psref.lenovo.com/syspool/Sys/PDF/ThinkStation/ThinkStation_P340_Tiny/ThinkStation_P340_Tiny_Spec.html
- **S9** \[official, different machine: P3 Tiny\] Lenovo ThinkStation Intel AMT guide v1.0: https://download.lenovo.com/pccbbs/thinkcentre_pdf/ts_intel_amt_v1.0.pdf
- **S10** \[official\] Intel, Core i5-10500 specifications: https://www.intel.com/content/www/us/en/products/sku/199277/intel-core-i510500-processor-12m-cache-up-to-4-50-ghz/specifications.html
- **S11** \[official\] Intel, How Do I Know If the Processor Is Eligible for vPro: https://www.intel.com/content/www/us/en/support/articles/000059876/processors.html
- **S12** \[official\] Lenovo, P340 Tiny Hardware Maintenance Manual: https://download.lenovo.com/pccbbs/thinkcentre_pdf/p340_tiny_hmm_en.pdf
- **S13** \[official\] AMT Guide, Restoring Intel AMT to Factory Mode: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/restoringintelamttofactorymode.htm
- **S14** \[official\] AMT Guide, Set SOL/Storage Redirection and other Boot Options: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/setsolstorageredirectionandotherbootoptions.htm
- **S17** \[official\] Intel, Differences Between Intel vPro AMT and Intel Standard Manageability: https://www.intel.com/content/www/us/en/support/articles/000090499/technologies/intel-active-management-technology-intel-amt.html
- **S18** \[official\] AMT Guide, Discovery, Detailed Description: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/detaileddescription181.htm
- **S19** \[official\] Intel AMT Developers Guide, Basic Concepts: https://www.intel.com/content/www/us/en/docs/active-management-technology/developer-guide/2021/intel-amt-basic-concepts.html
- **S20** \[official\] AMT Guide, Valid Usernames and Passwords: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/validusernamesandpasswords.htm
- **S21** \[official\] AMT Guide, Manual Setup and Configuration: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/manualsetupandconfigurationfromrelease60.htm
- **S22** \[official\] AMT Guide, Redirection, Detailed Description: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/detaileddescription6.htm
- **S23** \[official\] AMT Guide, KVM Configuration, Detailed Description: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/detaileddescription8.htm
- **S24** \[official\] AMT Guide, Power Packages, Detailed Description: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/detaileddescription7.htm
- **S28** \[official\] AMT Guide, Intel AMT and Security Considerations: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/intelamtandsecurityconsiderations1.htm
- **S31** \[official\] AMT Guide, Certificate Management, Detailed Description: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/detaileddescription161.htm
- **S32** \[official\] AMT Guide, class AMT_TLSSettingData: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/HTMLDocuments/WS-Management_Class_Reference/AMT_TLSSettingData.htm
- **S33** \[unofficial for Lenovo; the tool's own project\] rpc-go README and TLS command source: https://github.com/device-management-toolkit/rpc-go
- **S34** \[official\] Intel AMT Developers Guide, KVM: https://www.intel.com/content/www/us/en/docs/active-management-technology/developer-guide/2021/kvm.html
- **S35** \[official\] AMT Guide, Working with Port 5900: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/workingwithport5900.htm
- **S37** \[official\] AMT Guide, class AMT_GeneralSettings: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/HTMLDocuments/WS-Management_Class_Reference/AMT_GeneralSettings.htm
- **S38** \[official\] AMT Guide, class IPS_HostBasedSetupService: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/HTMLDocuments/WS-Management_Class_Reference/IPS_HostBasedSetupService.htm
- **S39** \[unofficial; the tool's own source\] `amt` Python package, `bin/amtctrl` and `amt/client.py`: https://github.com/sdague/amt
- **S41** \[official\] AMT Guide, Intel AMT Power State Transitions: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/intelamtpowerstatetransitions.htm
- **S42** \[official\] AMT Guide, Set or Disable Boot Configuration Settings for the Next Boot: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/setordisablebootconfigurationsettingsforthenextboot.htm
- **S43** \[official\] Intel, vPro manageability checklist, note 5: https://cdrdv2-public.intel.com/853899/vpro-manageability-checklistUpdatedversion.pdf
- **S46** \[official\] Intel, support article 000091667, activating Intel AMT without user consent: https://www.intel.com/content/www/us/en/support/articles/000091667/technologies/intel-active-management-technology-intel-amt.html
- **S47** \[official; read through a helper's report, not directly\] Intel, support article 000006328, Reset the Intel Endpoint Management Engine Password: https://www.intel.com/content/www/us/en/support/articles/000006328/technologies.html <!-- harness:allow-secret-pattern: the title of a source, not a secret -->
