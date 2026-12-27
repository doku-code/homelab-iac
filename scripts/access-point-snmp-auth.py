#!/usr/bin/env python3
"""Prints the snmp_exporter sign-in for the access point (its `auths` section, SNMP v2c) from the environment, as JSON,
which is also YAML. The alloy_agent role writes it to /etc/alloy-snmp/access-point.yml on the observability VM (make
observability-agents, #1044); nothing is written on the workstation or shown. The community comes from the secret
store, path /access-point, key SNMP_COMMUNITY."""
import json
import os
import sys

community = os.environ.get("SNMP_COMMUNITY", "")
if not community:
    sys.exit("access-point-snmp-auth: set SNMP_COMMUNITY in the environment (store path /access-point)")
if any(c in community for c in "\r\n"):
    sys.exit("access-point-snmp-auth: SNMP_COMMUNITY is one line")
print(json.dumps({"auths": {"access_point_v2c": {"version": 2, "community": community}}}))
