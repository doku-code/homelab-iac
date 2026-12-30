#!/usr/bin/env python3
"""Writes the per-platform Grafana dashboards of services/observability/dashboards from the short descriptions
below, so that a panel is one line to add. The JSON files are committed, one subdirectory per Grafana folder
(FOLDERS); the observability role copies them to the VM and Grafana's file provider makes each subdirectory a folder.

  scripts/grafana-dashboards.py          rewrite the files
  scripts/grafana-dashboards.py --check  fail when a file differs from what this script writes (tests)

Hand-made dashboards (Overview/homelab-overview, Network/switch, Infrastructure/truenas, Infrastructure/proxmox-hosts,
Rack Display/rack-threat-map, whose map panel panels/build.py fills)
are not touched.
"""
import importlib.util
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "services/observability/dashboards"


# The daily backups the oldest-backup panels watch, as PBSBackupMissing selects them (services/observability/alerts.yml):
# not the restore test's or the k3s namespace, and not the excluded guests whose last copy is kept on purpose
# (`kept_copy` in services/pbs/backup-jobs.yaml; tests/pbs.py keeps the three equal).
DAILY_BACKUPS = 'namespace!~"doku-lab/(restore-test|k3s)",vm_id!~"100"'

def access_probes():
    """scripts/access-probes.py: the declared names (ansible/vars/dns.yml) the accessibility board describes."""
    spec = importlib.util.spec_from_file_location("access_probes", Path(__file__).with_name("access-probes.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
DS = {"type": "prometheus", "uid": "prometheus"}
GOOD_BAD = [("red", None), ("green", 1)]
BAD_GOOD = [("green", None), ("red", 1)]


class Board:
    def __init__(self, uid, title, tags, variables=()):
        self.uid, self.title, self.tags, self.variables = uid, title, tags, variables
        self.panels, self.y, self.x, self.row_height = [], 0, 0, 0

    def _place(self, w, h):
        if self.x + w > 24:
            self.x, self.y = 0, self.y + self.row_height
            self.row_height = 0
        position = {"h": h, "w": w, "x": self.x, "y": self.y}
        self.x, self.row_height = self.x + w, max(self.row_height, h)
        return position

    def row(self, title):
        self.y, self.x, self.row_height = self.y + self.row_height, 0, 0
        self.panels.append({"id": len(self.panels) + 1, "type": "row", "title": title, "collapsed": False, "panels": [],
                            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}})
        self.y += 1

    def stat(self, title, expr, unit="none", steps=None, w=4, legend="", description="", text="auto"):
        self.panels.append({
            "id": len(self.panels) + 1, "type": "stat", "title": title, "datasource": DS, "gridPos": self._place(w, 4), "description": description,
            "targets": [{"refId": "A", "expr": expr, "datasource": DS, "legendFormat": legend, "instant": True}],
            "fieldConfig": {"defaults": {"unit": unit, "color": {"mode": "thresholds"}, "thresholds": {
                "mode": "absolute", "steps": [{"color": c, "value": v} for c, v in (steps or [("green", None)])]}}, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "none", "textMode": text}})

    def graph(self, title, targets, unit="short", w=12, h=8, description="", maximum=None, stack=False):
        defaults = {"unit": unit, "custom": {"lineWidth": 1, "fillOpacity": 25 if stack else 8, "showPoints": "never",
                                             "stacking": {"mode": "normal" if stack else "none"}}}
        if maximum is not None:
            defaults.update({"min": 0, "max": maximum})
        self.panels.append({
            "id": len(self.panels) + 1, "type": "timeseries", "title": title, "datasource": DS, "gridPos": self._place(w, h), "description": description,
            "targets": [{"refId": chr(65 + i), "expr": expr, "datasource": DS, "legendFormat": legend} for i, (expr, legend) in enumerate(targets)],
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]}, "tooltip": {"mode": "multi", "sort": "desc"}}})

    def table(self, title, expr, unit="none", w=24, h=8, description="", steps=None, descending=False):
        self.panels.append({
            "id": len(self.panels) + 1, "type": "table", "title": title, "datasource": DS, "gridPos": self._place(w, h), "description": description,
            "targets": [{"refId": "A", "expr": expr, "datasource": DS, "instant": True, "format": "table"}],
            "transformations": [{"id": "organize", "options": {"excludeByName": {"Time": True, "__name__": True, "cluster": True, "instance": True}}}],
            "fieldConfig": {"defaults": {"unit": unit, "custom": {"cellOptions": {"type": "color-text"}}, "thresholds": {
                "mode": "absolute", "steps": [{"color": c, "value": v} for c, v in (steps or [("text", None)])]}}, "overrides": []},
            "options": {"showHeader": True, "sortBy": [{"displayName": "Value", "desc": descending}]}})

    def joined(self, title, targets, w=24, h=14, description="", overrides=(), renames=None, by="component", hide=()):
        """One row per value of the label `by` (component by default): instant queries in table format, joined on it."""
        refs = [chr(65 + i) for i in range(len(targets))]
        hidden = {"Time": True, "__name__": True, **{f"Time {i}": True for i in range(1, len(targets) + 1)}, **{name: True for name in hide}}
        self.panels.append({
            "id": len(self.panels) + 1, "type": "table", "title": title, "datasource": DS, "gridPos": self._place(w, h), "description": description,
            "targets": [{"refId": ref, "expr": expr, "datasource": DS, "instant": True, "format": "table"} for ref, expr in zip(refs, targets)],
            "transformations": [{"id": "joinByField", "options": {"byField": by, "mode": "outer"}},
                                {"id": "organize", "options": {"excludeByName": hidden, "renameByName": dict(renames or {})}}],
            "fieldConfig": {"defaults": {"custom": {"filterable": True}}, "overrides": [
                {"matcher": {"id": "byName", "options": name}, "properties": [{"id": key, "value": value} for key, value in props]}
                for name, props in overrides]},
            "options": {"showHeader": True, "sortBy": [{"displayName": by, "desc": False}]}})

    def text(self, title, content, w=24, h=5):
        self.panels.append({"id": len(self.panels) + 1, "type": "text", "title": title, "gridPos": self._place(w, h),
                            "options": {"mode": "markdown", "content": content}})

    def merged(self, title, columns, w=24, h=12, description=""):
        """One row per host: each column (name, expr, unit, value mappings) is an instant query joined on the labels
        they share; a host without a series in a column shows an empty cell, never a zero."""
        rename, exclude, overrides = {}, {"Time": True, "job": True, "__name__": True}, []
        for i, (name, _, unit, mappings, hidden) in enumerate(columns):
            field = f"Value #{chr(65 + i)}"
            if hidden:
                exclude[field] = True
                continue
            rename[field] = name
            properties = [{"id": "unit", "value": unit}]
            if mappings:
                properties.append({"id": "mappings", "value": [{"type": "value", "options": {
                    str(v): {"text": text, "color": color, "index": n} for n, (v, text, color) in enumerate(mappings)}}]})
                properties.append({"id": "custom.cellOptions", "value": {"type": "color-text"}})
            overrides.append({"matcher": {"id": "byName", "options": name}, "properties": properties})
        self.panels.append({
            "id": len(self.panels) + 1, "type": "table", "title": title, "datasource": DS, "gridPos": self._place(w, h), "description": description,
            "targets": [{"refId": chr(65 + i), "expr": expr, "datasource": DS, "instant": True, "format": "table"}
                        for i, (_, expr, _, _, _) in enumerate(columns)],
            "transformations": [{"id": "merge", "options": {}},
                                {"id": "organize", "options": {"excludeByName": exclude, "renameByName": rename}}],
            "fieldConfig": {"defaults": {"custom": {"cellOptions": {"type": "auto"}}, "noValue": ""}, "overrides": overrides},
            "options": {"showHeader": True, "sortBy": [{"displayName": "instance", "desc": False}]}})

    def json(self):
        variables = [{"name": name, "label": label, "type": "query", "datasource": DS, "query": {"query": query, "refId": name}, "definition": query,
                      "refresh": 2, "includeAll": True, "multi": True, "allValue": ".+", "current": {"selected": True, "text": "All", "value": "$__all"}, "sort": 1}
                     for name, label, query in self.variables]
        return {"uid": self.uid, "title": self.title, "tags": list(self.tags), "timezone": "browser", "schemaVersion": 39, "version": 1, "editable": True,
                "refresh": "1m", "time": {"from": "now-6h", "to": "now"}, "annotations": {"list": []}, "links": list(getattr(self, "links", [])),
                "templating": {"list": variables}, "panels": self.panels}


def observability_platform():
    """#426: the platform's own metrics (infrastructure.alloy, "The observability platform's own metrics")."""
    b = Board("observability-platform", "Observability", ["observability", "infrastructure"])
    comp = 'job=~"victoria-metrics|vmalert|alertmanager|loki|grafana|alloy"'
    vm = 'job="integrations/unix",instance="infra-observability-01"'
    b.row("Health")
    b.stat("Components reporting", f"count(up{{{comp}}} == 1)", steps=[("red", None), ("yellow", 5), ("green", 6)],
           description="Of six: VictoriaMetrics, vmalert, Alertmanager, Loki, Grafana and the Alloy agent (ObservabilityComponentDown, ObservabilityComponentNotScraped).")
    b.stat("Components down", f"count(up{{{comp}}} == 0) or vector(0)", steps=BAD_GOOD)
    b.stat("Alloy components unhealthy", 'sum(alloy_component_controller_running_components{health_type!="healthy"}) or vector(0)', steps=BAD_GOOD,
           description="Components of the agent that run on this VM and are not healthy.")
    b.stat("Alerts firing", 'sum(alertmanager_alerts{state="active"}) or vector(0)', steps=[("green", None), ("yellow", 1)],
           description="Alertmanager's own count of active alerts, silenced and inhibited ones excluded.")
    b.stat("Rule evaluation errors (1 h)", "sum(increase_prometheus(vmalert_execution_errors_total[1h])) or vector(0)", steps=BAD_GOOD,
           description="vmalert: evaluations of the alert rules that returned an error in the last hour.")
    b.stat("Loki ruler failures (1 h)", 'sum(increase_prometheus({__name__=~"(cortex|loki)_prometheus_rule_evaluation_failures_total",job="loki"}[1h])) or vector(0)', steps=BAD_GOOD,
           description="The recording rules of the firewall metrics and the log alerts (ObservabilityLokiRulerFailing).")
    mem = f'process_resident_memory_bytes{{{comp}}} or alloy_resources_process_resident_memory_bytes{{job="alloy"}}'
    cpu = f'rate(process_cpu_seconds_total{{{comp}}}[5m]) or rate(alloy_resources_process_cpu_seconds_total{{job="alloy"}}[5m])'
    b.joined("Components", [f"up{{{comp}}}", mem, cpu],
             by="job", h=8, hide=("instance", "cluster"),
             renames={"Value #A": "Up", "Value #B": "Memory", "Value #C": "Processor (cores)"},
             overrides=[("Memory", [("unit", "bytes")]), ("Processor (cores)", [("unit", "none"), ("decimals", 3)]),
                        ("Up", [("mappings", [{"type": "value", "options": {"1": {"text": "up", "color": "green", "index": 0}, "0": {"text": "down", "color": "red", "index": 1}}}])])],
             description="Each component's own process: its CPU and resident memory (there is no per-container source on this VM; Alloy's own memory is read from its resources series). Series without a value are not collected.")
    b.row("Ingestion and growth")
    b.graph("Samples received per second", [(f'sum by (type) (rate(vm_rows_inserted_total{{job="victoria-metrics"}}[5m]))', "{{type}}")], "ops", w=8,
            description="Rows VictoriaMetrics accepts, per second; every series is sampled once a minute.")
    b.graph("Active series", [('max(vm_cache_entries{job="victoria-metrics",type="storage/hour_metric_ids"})', "active in the last hour")], w=8,
            description="Series that received a sample in the last hour (the hour's metric ids). ObservabilitySeriesJump compares it with the day before.")
    b.graph("New series per hour", [('increase_prometheus(vm_new_timeseries_created_total{job="victoria-metrics"}[1h])', "new")], w=8,
            description="Churn: series created in the hour (a pod or a label that changes makes a new series).")
    b.graph("Metrics storage", [('sum(vm_data_size_bytes{job="victoria-metrics"})', "data"), ('vm_free_disk_space_bytes{job="victoria-metrics"}', "free on the disk")], "bytes", w=8)
    b.stat("Metrics growth over a day", 'sum(vm_data_size_bytes{job="victoria-metrics"}) - sum(vm_data_size_bytes{job="victoria-metrics"} offset 1d)', "bytes", w=4,
           description="Size now minus size a day ago: negative after a merge or a retention cut.")
    b.stat("Logs per day", 'sum(increase_prometheus(loki_distributor_bytes_received_total{job="loki"}[1d]))', "bytes", w=4,
           description="Bytes received by Loki in the last 24 hours, before compression.")
    b.graph("Log lines per second", [('sum by (tenant) (rate(loki_distributor_lines_received_total{job="loki"}[5m]))', "{{tenant}}")], "ops", w=8)
    b.graph("Log volume", [('sum by (tenant) (rate(loki_distributor_bytes_received_total{job="loki"}[5m]))', "{{tenant}}")], "Bps", w=8,
            description="ObservabilityLogVolumeJump compares the hour's rate with the same hour a day before.")
    b.graph("Streams in memory", [('sum(loki_ingester_memory_streams{job="loki"})', "streams")], w=8)
    b.row("Query latency")
    b.graph("VictoriaMetrics queries", [('max by (quantile) (vm_request_duration_seconds{job="victoria-metrics",quantile="0.5"})', "p50"),
                                         ('max by (quantile) (vm_request_duration_seconds{job="victoria-metrics",quantile="0.97"})', "p97")], "s", w=8,
            description="The summary VictoriaMetrics keeps of its select requests (the largest of its paths): the median and the 97th percentile, the nearest it has to a p95.")
    b.graph("Loki queries", [('histogram_quantile(0.5, sum by (le) (rate(loki_request_duration_seconds_bucket{job="loki",route=~"loki_api_v1_query.*"}[5m])))', "p50"),
                              ('histogram_quantile(0.95, sum by (le) (rate(loki_request_duration_seconds_bucket{job="loki",route=~"loki_api_v1_query.*"}[5m])))', "p95")], "s", w=8)
    b.graph("Grafana panel queries", [('histogram_quantile(0.5, sum by (le) (rate(grafana_http_request_duration_seconds_bucket{job="grafana",handler="/api/ds/query"}[5m])))', "p50"),
                                       ('histogram_quantile(0.95, sum by (le) (rate(grafana_http_request_duration_seconds_bucket{job="grafana",handler="/api/ds/query"}[5m])))', "p95")], "s", w=8,
            description="What a person waits for after opening a dashboard: the data source query path of Grafana.")
    b.graph("Slow queries per hour", [('increase_prometheus(vm_slow_queries_total{job="victoria-metrics"}[1h])', "VictoriaMetrics, over its slow-query threshold")], w=8)
    b.graph("Concurrent queries", [('vm_concurrent_select_current{job="victoria-metrics"}', "running"),
                                    ('increase_prometheus(vm_concurrent_select_limit_reached_total{job="victoria-metrics"}[10m])', "refused (10 min)")], w=8)
    b.graph("Data source queries", [('sum by (plugin_id) (rate(grafana_plugin_request_total{job="grafana",endpoint="queryData"}[5m]))', "{{plugin_id}}")], "ops", w=8,
            description="Queries Grafana sends to each data source (the plugin path, endpoint queryData).")
    b.graph("Data source query errors", [('sum by (plugin_id, status) (rate(grafana_plugin_request_total{job="grafana",endpoint="queryData",status!="ok"}[5m]))', "{{plugin_id}} {{status}}")], "ops", w=8,
            description="Queries that ended in error or were cancelled (a closed dashboard cancels its running queries), per data source.")
    b.graph("Data source latency", [('histogram_quantile(0.5, sum by (le, plugin_id) (rate(grafana_plugin_request_duration_seconds_bucket{job="grafana",endpoint="queryData"}[5m])))', "{{plugin_id}} p50"),
                                     ('histogram_quantile(0.95, sum by (le, plugin_id) (rate(grafana_plugin_request_duration_seconds_bucket{job="grafana",endpoint="queryData"}[5m])))', "{{plugin_id}} p95")], "s", w=8)
    b.row("Dropped, rejected, failed")
    b.graph("Log lines Loki refuses", [('sum by (reason) (rate(loki_discarded_samples_total{job="loki"}[5m]))', "{{reason}}")], "ops", w=8,
            description="Rate limits, lines too old or too long, too many streams: by reason.")
    b.graph("Samples VictoriaMetrics ignores", [('sum by (reason) (rate(vm_rows_ignored_total{job="victoria-metrics"}[5m]))', "{{reason}}")], "ops", w=8)
    b.graph("Remote write failed or dropped", [('sum(rate(prometheus_remote_storage_samples_failed_total{job="alloy"}[5m]))', "agent failed"),
                                                ('sum(rate(prometheus_remote_storage_samples_dropped_total{job="alloy"}[5m]))', "agent dropped"),
                                                ('sum(rate(loki_ruler_wal_prometheus_remote_storage_samples_failed_total{job="loki"}[5m]))', "ruler failed"),
                                                ('sum(rate(loki_ruler_wal_prometheus_remote_storage_samples_dropped_total{job="loki"}[5m]))', "ruler dropped")], "ops", w=8,
            description="The agent's writes to VictoriaMetrics and the ruler's recording rules.")
    b.graph("Log lines the agent dropped", [('sum(rate(loki_write_dropped_entries_total{job="alloy"}[5m]))', "dropped by the push"),
                                             ('sum(rate(loki_process_dropped_lines_total{job="alloy"}[5m]))', "dropped by a stage")], "ops", w=8)
    b.graph("Alertmanager notifications", [('sum by (integration) (increase_prometheus(alertmanager_notifications_total{job="alertmanager"}[1h]))', "{{integration}} sent"),
                                            ('sum by (integration) (increase_prometheus(alertmanager_notifications_failed_total{job="alertmanager"}[1h]))', "{{integration}} failed")], w=8,
            description="Per hour. A failed one is a message that did not reach the channel.")
    b.graph("Rule evaluations missed", [('sum(increase_prometheus(vmalert_iteration_missed_total{job="vmalert"}[10m]))', "vmalert groups"),
                                         ('sum(increase_prometheus({__name__=~"(cortex|loki)_prometheus_rule_group_iterations_missed_total",job="loki"}[10m]))', "Loki ruler groups")], w=8)
    b.row("Queues and syslog")
    b.graph("Remote write queue", [('sum(prometheus_remote_storage_samples_pending{job="alloy"})', "agent pending"),
                                   ('sum(loki_ruler_wal_prometheus_remote_storage_samples_pending{job="loki"})', "ruler pending")], w=8,
            description="Samples waiting to be sent. A queue that grows is a receiver that does not keep up.")
    b.graph("Newest sample sent, age", [('time() - max(prometheus_remote_storage_queue_highest_sent_timestamp_seconds{job="alloy"})', "agent -> VictoriaMetrics")], "s", w=8)
    b.graph("Syslog listener", [('sum by (job) (rate({__name__=~"loki_source_syslog_.*entries_total",job="alloy"}[5m]))', "entries"),
                                 ('sum(rate({__name__=~"loki_source_syslog_.*parsing_errors_total",job="alloy"}[5m]))', "parsing errors")], "ops", w=8,
            description="The firewall's log lines arriving at the agent (firewall-log.alloy).")
    b.row("The VM")
    b.graph("Processor", [(f'100 * (1 - avg(rate(node_cpu_seconds_total{{{vm},mode="idle"}}[5m])))', "in use")], "percent", w=6, maximum=100)
    b.graph("Memory", [(f"100 * (1 - node_memory_MemAvailable_bytes{{{vm}}} / node_memory_MemTotal_bytes{{{vm}}})", "in use")], "percent", w=6, maximum=100,
            description="MemoryAvailableLow and MemoryAvailableCritical cover this VM like every other.")
    b.graph("Filesystems", [(f'100 * (1 - node_filesystem_avail_bytes{{{vm},fstype!=""}} / node_filesystem_size_bytes{{{vm},fstype!=""}})', "{{mountpoint}}")], "percent", w=6, maximum=100,
            description="DiskFillingUp and DiskAlmostFull cover this VM like every other.")
    b.graph("Network", [(f"sum(rate(node_network_receive_bytes_total{{{vm}}}[5m])) * 8", "received"), (f"sum(rate(node_network_transmit_bytes_total{{{vm}}}[5m])) * 8", "sent")], "bps", w=6)
    b.graph("Memory by component", [(mem, "{{job}}")], "bytes", w=12)
    b.graph("Processor by component", [(cpu, "{{job}}")], "none", w=12)
    return b


def probe(name):
    return f'{{job="integrations/blackbox/{name}"}}'


def pfsense():
    b = Board("pfsense", "Internet", ["network", "pfsense"])
    wan, lan, job = 'device="re0"', 'device="igc0"', 'job="pfsense"'
    b.row("Now")
    b.stat("Time to reach the Internet", f"max(probe_duration_seconds{{job=~\"integrations/blackbox/internet-.+\"}})", "s", [("green", None), ("yellow", 0.15), ("red", 0.5)],
           description="A TCP connection to two public servers, every 15 s. Above half a second, pages feel slow and calls break up: the line is saturated or the provider has trouble.")
    b.stat("Internet reachable", "min(probe_success{job=~\"integrations/blackbox/internet-.+\"})", steps=GOOD_BAD, text="value")
    b.stat("LAN DNS lookup", f"probe_duration_seconds{probe('dns-shared-address')}", "s", [("green", None), ("yellow", 0.1), ("red", 1)],
           description="A lookup on 192.168.0.20, the address every device asks.")
    b.stat("DNS servers answering", "sum(probe_success{job=~\"integrations/blackbox/dns-0.\"})", steps=[("red", None), ("yellow", 1), ("green", 2)],
           description="dns-01 and dns-02 share the address 192.168.0.20; one is enough.")
    b.stat("Upload now", f"rate(node_network_transmit_bytes_total{{{job},{wan}}}[2m]) * 8", "bps", [("green", None), ("yellow", 40e6), ("red", 45e6)],
           description="The line is 400/50 Mbit/s. pfSense limits the upload to 46 Mbit/s so that the queue forms where it can be sorted (FQ-CoDel).")
    b.stat("Download now", f"rate(node_network_receive_bytes_total{{{job},{wan}}}[2m]) * 8", "bps")
    b.row("Latency")
    b.graph("Round trip", [("probe_duration_seconds{job=~\"integrations/blackbox/(internet-.+|gateway-pfsense)\"}", "{{job}}")], "s", w=16,
            description="When the Internet lines rise and the pfSense line stays flat, the trouble is on the line, not in the house.")
    b.graph("DNS lookups", [("probe_duration_seconds{job=~\"integrations/blackbox/dns-.+\"}", "{{job}}")], "s", w=8)
    b.row("The line (WAN)")
    b.graph("Upload and download", [(f"rate(node_network_transmit_bytes_total{{{job},{wan}}}[2m]) * 8", "upload"),
                                    (f"rate(node_network_receive_bytes_total{{{job},{wan}}}[2m]) * 8", "download")], "bps", w=16)
    b.graph("WAN errors and drops", [(f"rate(node_network_receive_errs_total{{{job},{wan}}}[5m]) + rate(node_network_transmit_errs_total{{{job},{wan}}}[5m])", "errors"),
                                     (f"rate(node_network_receive_drop_total{{{job},{wan}}}[5m]) + rate(node_network_transmit_drop_total{{{job},{wan}}}[5m])", "drops")], "pps", w=8)
    b.row("pfSense")
    b.graph("Processor in use", [(f'100 * (1 - avg(rate(node_cpu_seconds_total{{{job},mode="idle"}}[5m])))', "pfSense")], "percent", w=8, maximum=100)
    b.graph("Load average", [(f"node_load1{{{job}}}", "1 min"), (f"node_load5{{{job}}}", "5 min")], w=8)
    b.graph("LAN port", [(f"rate(node_network_transmit_bytes_total{{{job},{lan}}}[2m]) * 8", "to the LAN"),
                         (f"rate(node_network_receive_bytes_total{{{job},{lan}}}[2m]) * 8", "from the LAN")], "bps", w=8)
    return b


def access_point():
    """The access point (TP-Link EAP720, #1044): SNMP v2c, its uplink, bridge and two radios by name, and its clients.
    The radios are named as the device names them: which band is which is not confirmed."""
    b = Board("access-point", "Access point", ["network", "access-point"])
    job = 'job="access-point"'
    radios = f'{job},ifDescr=~"wifi0|wifi1"'
    wrap = ("32-bit counters read once a minute: above about 570 Mbit/s averaged over a minute a counter wraps unseen and the "
            "rate reads low. The 2.5 Gbit/s uplink (eth0) can wrap in 14 s: its peaks are not to be trusted.")
    b.text("How to read this", "Interfaces by the access point's own names: **eth0** the 2.5 Gbit/s uplink to switch port 3, "
           "**br0** the bridge, **wifi0** and **wifi1** the two radios (by their traffic wifi0 looks like 2.4 GHz and wifi1 like "
           "the faster band; not confirmed). **Rates:** " + wrap + " The share of transmit errors is not affected (frame "
           "counters wrap far later). **Running since** counts from the start of the SNMP agent, not of the device.", h=4)
    b.row("Now")
    b.stat("Answering SNMP", f"max(up{{{job}}}) or vector(0)", steps=GOOD_BAD, text="value",
           description="Alert AccessPointSilent after 5 minutes without an answer.")
    b.stat("Clients connected", f"eapClientCount{{{job}}}", w=4, description="Wi-Fi clients, as the access point counts them.")
    b.stat("Uplink", f'ifOperStatus{{{job},ifDescr="eth0"}}', steps=[("red", None), ("green", 1), ("red", 2)], text="value",
           description="1: link up; 2: down.")
    b.stat("Uplink speed", f'ifSpeed{{{job},ifDescr="eth0"}}', "bps")
    b.stat("Transmit errors, 24 h", f"sum(increase(ifOutErrors{{{radios}}}[24h])) / sum(increase(ifOutUcastPkts{{{radios}}}[24h]))",
           "percentunit", [("green", None), ("yellow", 0.02), ("red", 0.05)],
           description="Frames the radios gave up on after their retries, of the unicast frames they sent. Until 2026-12-26: wifi0 1.1 %, wifi1 0.08 % over the device's life.")
    b.stat("Running since", f"sysUpTime{{{job}}} / 100", "s", description="Since the SNMP agent started, not the device.")
    b.row("Traffic")
    b.graph("Radios, sent and received", [(f"8 * rate(ifOutOctets{{{radios}}}[5m])", "{{ifDescr}} sent"),
                                          (f"8 * rate(ifInOctets{{{radios}}}[5m])", "{{ifDescr}} received")], "bps", w=12, description=wrap)
    b.graph("Uplink (eth0) and bridge (br0)", [(f'8 * rate(ifOutOctets{{{job},ifDescr=~"eth0|br0"}}[5m])', "{{ifDescr}} sent"),
                                               (f'8 * rate(ifInOctets{{{job},ifDescr=~"eth0|br0"}}[5m])', "{{ifDescr}} received")],
            "bps", w=12, description=wrap)
    b.graph("Clients connected", [(f"eapClientCount{{{job}}}", "clients")], w=8)
    b.graph("Radios, frames per second", [(f"rate(ifOutUcastPkts{{{radios}}}[5m])", "{{ifDescr}} sent"),
                                          (f"rate(ifInUcastPkts{{{radios}}}[5m])", "{{ifDescr}} received")], "pps", w=16)
    b.row("Errors")
    b.graph("Transmit errors, share of frames sent", [(f"increase(ifOutErrors{{{radios}}}[30m]) / increase(ifOutUcastPkts{{{radios}}}[30m])", "{{ifDescr}}")],
            "percentunit", w=12, description="Over 30 minutes, per radio. Alert AccessPointTransmitErrors above 5 % for 30 minutes, while the radio sends more than 5 frames a second.")
    b.graph("Receive errors and discards, 5 minutes", [(f"increase(ifInErrors{{{job}}}[5m])", "{{ifDescr}} receive errors"),
                                                       (f"increase(ifInDiscards{{{job}}}[5m]) + increase(ifOutDiscards{{{job}}}[5m])", "{{ifDescr}} discarded")],
            w=12)
    return b


def postgresql():
    b = Board("postgresql", "PostgreSQL", ["postgresql", "patroni"])
    b.row("Cluster")
    b.stat("Members running", "sum(patroni_postgres_running)", steps=[("red", None), ("yellow", 2), ("green", 3)])
    b.stat("Leader", "patroni_primary == 1", legend="{{name}}", text="name", steps=[("green", None)])
    b.stat("Standbys streaming", "sum(patroni_postgres_streaming)", steps=[("red", None), ("yellow", 1), ("green", 2)])
    b.stat("Version", "max(patroni_postgres_server_version)", description="180007 reads 18.7.")
    b.stat("Connections in use", "100 * sum(pg_stat_database_numbackends * on(instance) group_left() (patroni_primary == 1)) / max(pg_settings_max_connections)", "percent",
           [("green", None), ("yellow", 70), ("red", 90)])
    b.stat("Longest open transaction", "max(pg_stat_activity_max_tx_duration)", "s", [("green", None), ("yellow", 300), ("red", 3600)])
    b.row("Replication")
    b.graph("Standby lag", [("clamp_min(scalar(max(patroni_xlog_location and on(name) (patroni_primary == 1))) - (patroni_xlog_replayed_location and on(name) (patroni_primary == 0)), 0)", "{{name}}")], "bytes",
            description="Bytes the leader has written and the standby has not replayed yet.")
    b.graph("Timeline", [("patroni_postgres_timeline", "{{name}}")], description="A step up is a failover or a promotion.")
    b.row("Leader activity")
    leader = "* on(instance) group_left() (patroni_primary == 1)"
    b.graph("Connections per database", [(f"pg_stat_database_numbackends{{datname!~\"template.*|\"}} {leader}", "{{datname}}")], stack=True)
    b.graph("Transactions per second", [(f"rate(pg_stat_database_xact_commit{{datname!~\"template.*|\"}}[5m]) {leader}", "{{datname}}")], "ops", stack=True)
    b.graph("Rollbacks and deadlocks", [(f"rate(pg_stat_database_xact_rollback{{datname!~\"template.*|\"}}[5m]) {leader} > 0", "{{datname}} rollbacks/s"),
                                        (f"increase(pg_stat_database_deadlocks[1h]) {leader} > 0", "{{datname}} deadlocks in 1 h")])
    b.graph("Reads answered from memory", [(f"100 * rate(pg_stat_database_blks_hit{{datname!~\"template.*|\"}}[10m]) / (rate(pg_stat_database_blks_hit{{datname!~\"template.*|\"}}[10m]) + rate(pg_stat_database_blks_read{{datname!~\"template.*|\"}}[10m]) > 0) {leader}", "{{datname}}")],
            "percent", maximum=100, description="Share of block reads found in PostgreSQL's cache. Low for long means the memory is too small for that database.")
    b.row("Size")
    b.graph("Size per database", [(f"pg_database_size_bytes{{datname!~\"template.*\"}} {leader}", "{{datname}}")], "bytes", w=16, stack=True)
    b.graph("Data disk in use", [('100 * (1 - node_filesystem_avail_bytes{instance=~"pg-.+",mountpoint="/var/lib/postgresql"} / node_filesystem_size_bytes{instance=~"pg-.+",mountpoint="/var/lib/postgresql"})', "{{instance}}")],
            "percent", w=8, maximum=100)
    return b


# Memory terms (#717), the same on every board: allocated, observed use (cache excluded), estimated available, cache,
# pressure. Container series select container!="": the pod-level cgroup series (container="") holds the same memory
# again, and summing both inflated a namespace (Penpot read 2991 MiB for 1827).
MEMORY_TERMS = ("**Allocated**: memory set aside, not necessarily used (pods: their requests; Proxmox: a guest's configured memory). "
                "**Observed use**: what the processes hold, cache that can be dropped excluded (nodes: MemTotal - MemAvailable; containers: "
                "their working set). **Estimated available**: what the kernel could hand out without swapping (MemAvailable). "
                "**Cache**: page cache and buffers, mostly reclaimable, so neither used nor free. **Pressure**: share of time tasks "
                "waited for memory (PSI some); above a few percent the other figures stop being comfortable, whatever they say. "
                "Drill-down: the cluster here, a node below and on Virtual machines (guest), Proxmox hosts (host), then namespace and pod.")
K3S_NODES = 'job="integrations/unix",instance=~"k3s-.+"'
REQUESTED = ('sum(max by (namespace, pod, container) (kube_pod_container_resource_requests{resource="memory"}) * on (namespace, pod) '
             'group_left () max by (namespace, pod) (kube_pod_status_phase{phase=~"Pending|Running"} == 1))')
# What KubernetesMemoryNotN1 compares with the capacity: the requests, plus the working set of containers that request
# nothing (tests/observability.py checks it is the rule's left side, character for character).
UNREQUESTED = ('(sum(container_memory_working_set_bytes{container!~"|POD"} unless on (namespace, pod, container) '
               'kube_pod_container_resource_requests{resource="memory"}) or vector(0))')
N1_NEED = f"{REQUESTED} + {UNREQUESTED}"
N1_CAPACITY = 'sum(kube_node_status_allocatable{resource="memory"}) - max(kube_node_status_allocatable{resource="memory"})'
POD_USE = 'sum(container_memory_working_set_bytes{container!=""})'


def kubernetes():
    b = Board("kubernetes", "Kubernetes", ["kubernetes", "k3s"], [("namespace", "Namespace", "label_values(kube_pod_info, namespace)")])
    b.links = [{"title": "Virtual machines (a node as a guest)", "type": "link", "url": "/d/virtual-machines"},
               {"title": "Proxmox hosts", "type": "link", "url": "/d/proxmox-hosts"}]
    ns = 'namespace=~"$namespace"'
    ctr = f'{ns},container!=""'  # containers only: the pod-level series would count each container twice
    b.row("Cluster")
    b.stat("Nodes ready", 'sum(kube_node_status_condition{condition="Ready",status="true"})', steps=[("red", None), ("yellow", 2), ("green", 3)])
    b.stat("Pods running", f'sum(kube_pod_status_phase{{phase="Running",{ns}}})')
    b.stat("Pods not running", f'sum(kube_pod_status_phase{{phase=~"Pending|Failed|Unknown",{ns}}}) or vector(0)', steps=BAD_GOOD)
    b.stat("Deployments short of replicas", f"count(kube_deployment_status_replicas_available{{{ns}}} < kube_deployment_spec_replicas{{{ns}}}) or vector(0)", steps=BAD_GOOD)
    b.stat("Restarts in 24 h", f"sum(increase(kube_pod_container_status_restarts_total{{{ns}}}[24h]))", steps=[("green", None), ("yellow", 5), ("red", 20)])
    b.stat("OOM kills, 24 h", f"sum(increase(container_oom_events_total{{{ctr}}}[24h])) or vector(0)", steps=BAD_GOOD,
           description="The kernel's kills in the containers' cgroups as cAdvisor counts them. A child process's kill is expected to count (it restarts "
                       "nothing), not yet observed here; a main process's kill restarts the container and its counter (Restarts). Alert: ContainerOomKilled.")
    b.row("Memory: the cluster (all namespaces)")
    b.text("Terms", MEMORY_TERMS, h=5)
    b.stat("Allocatable", 'sum(kube_node_status_allocatable{resource="memory"})', "bytes",
           description="What the nodes offer pods: their memory minus what k3s reserves (nothing is reserved here, so the OS and k3s count as free).")
    b.stat("Allocated (requests)", REQUESTED, "bytes",
           description="Memory the Pending and Running pods request: what the scheduler places by. KubernetesMemoryNotN1 adds the working set of "
                       "containers that request nothing before it compares with the nodes left after losing the largest (the graph below shows that sum).")
    b.stat("Observed use (pods)", POD_USE, "bytes",
           description="The containers' working set: memory in use, cache that can be dropped excluded. KubernetesMemoryNotN1ByUse compares it with the nodes left after losing the largest.")
    b.stat("Estimated available (nodes)", f"sum(node_memory_MemAvailable_bytes{{{K3S_NODES}}})", "bytes",
           description="MemAvailable of the k3s nodes together: what their kernels could hand out without swapping.")
    b.stat("Cache (nodes)", f"sum(node_memory_Cached_bytes{{{K3S_NODES}}}) + sum(node_memory_Buffers_bytes{{{K3S_NODES}}})", "bytes",
           description="Page cache and buffers of the k3s nodes: mostly reclaimable, counted neither as used nor as free.")
    b.stat("Pressure (worst node)", f"max(rate(node_pressure_memory_waiting_seconds_total{{{K3S_NODES}}}[5m]))", "percentunit",
           [("green", None), ("yellow", 0.05), ("red", 0.10)], description="PSI memory some of the most stalled k3s node. MemoryStalling above 10 %.")
    b.graph("One node lost: what must fit", [(N1_CAPACITY, "allocatable without the largest node"),
                                            (N1_NEED, "requests, plus the use of containers that request none"),
                                            (POD_USE, "observed use (pods)")], "bytes", w=24,
            description="Above the first line, the pods would not fit on the nodes left after losing the largest one: by requests (KubernetesMemoryNotN1), by observed use (KubernetesMemoryNotN1ByUse).")
    b.row("Memory: per node")
    b.graph("Node observed use", [(f"node_memory_MemTotal_bytes{{{K3S_NODES}}} - node_memory_MemAvailable_bytes{{{K3S_NODES}}}", "{{instance}}")], "bytes", w=8,
            description="MemTotal - MemAvailable: the OS, k3s and the pods, cache excluded.")
    b.graph("Node cache", [(f"node_memory_Cached_bytes{{{K3S_NODES}}} + node_memory_Buffers_bytes{{{K3S_NODES}}}", "{{instance}}")], "bytes", w=8)
    b.graph("Node estimated available", [(f"node_memory_MemAvailable_bytes{{{K3S_NODES}}}", "{{instance}}")], "bytes", w=8,
            description="MemoryAvailableLow under 15 % of the node's memory for 10 minutes, MemoryAvailableCritical under 10 %.")
    b.graph("Pods' observed use against allocatable", [('sum by (node) (container_memory_working_set_bytes{container!=""})', "{{node}} pods"),
                                                       ('kube_node_status_allocatable{resource="memory"}', "{{node}} allocatable")], "bytes",
            description="The containers' working set on each node beside what the node offers pods.")
    b.graph("Node memory pressure", [(f"rate(node_pressure_memory_waiting_seconds_total{{{K3S_NODES}}}[5m])", "{{instance}}")], "percentunit", maximum=1,
            description="PSI memory some. MemoryStalling above 10 %, MemoryThrashing above 30 %; ContainerMemoryNearLimit reads it above 10 %.")
    b.row("What uses the cluster")
    b.graph("Processor per namespace", [(f'sum by (namespace) (rate(container_cpu_usage_seconds_total{{{ctr}}}[5m]))', "{{namespace}}")], "cores", stack=True,
            description="Cores in use. The three nodes have their own dashboard (Virtual machines).")
    b.graph("Observed memory use per namespace", [(f"sum by (namespace) (container_memory_working_set_bytes{{{ctr}}})", "{{namespace}}")], "bytes", stack=True,
            description="The containers' working set, cache that can be dropped excluded; the pod-level series is left out so nothing counts twice.")
    b.graph("Processor, top 10 pods", [(f"topk(10, sum by (namespace, pod) (rate(container_cpu_usage_seconds_total{{{ctr}}}[5m])))", "{{namespace}}/{{pod}}")], "cores")
    b.graph("Observed memory use, top 10 pods", [(f"topk(10, sum by (namespace, pod) (container_memory_working_set_bytes{{{ctr}}}))", "{{namespace}}/{{pod}}")], "bytes",
            description="The working set of each pod's containers together.")
    b.graph("Containers nearest their memory limit",
            [(f'topk(10, max by (namespace, pod, container) (container_memory_working_set_bytes{{{ctr}}}) / on (namespace, pod, container) '
              f'max by (namespace, pod, container) (kube_pod_container_resource_limits{{resource="memory",{ns}}}))', "{{namespace}}/{{pod}} {{container}}")],
            "percentunit", w=24,
            description="Working set over the memory limit (not clipped: above 100 % the working set's file cache exceeds the limit). At the limit the kernel "
                        "reclaims the container's cache, then kills a process (ContainerOomKilled); ContainerMemoryNearLimit above 90 % while the node's "
                        "pressure is over 10 %.")
    b.row("Trouble")
    b.graph("Restarts per hour", [(f"sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total{{{ns}}}[1h])) > 0", "{{namespace}}/{{pod}}")])
    b.graph("Containers waiting, by reason", [(f"sum by (namespace, pod, reason) (kube_pod_container_status_waiting_reason{{{ns}}}) > 0", "{{namespace}}/{{pod}} {{reason}}")],
            description="ImagePullBackOff, CrashLoopBackOff and the like. Empty is good.")
    b.graph("Processor throttled", [(f"topk(10, sum by (namespace, pod) (rate(container_cpu_cfs_throttled_periods_total{{{ctr}}}[5m])))", "{{namespace}}/{{pod}}")], "ops",
            description="Periods per second in which a container wanted more processor than its limit allows.")
    b.graph("Pods per node", [("kubelet_running_pods", "{{instance}}")])
    b.row("Penpot backend (#758): JVM heap, container memory, saves")
    pp, heap = 'job="penpot"', 'job="penpot",area="heap"'
    b.graph("Penpot heap", [(f"jvm_memory_bytes_used{{{heap}}}", "used"), (f"jvm_memory_bytes_committed{{{heap}}}", "committed"),
                            (f"jvm_memory_bytes_max{{{heap}}}", "maximum (-Xmx)"),
                            (f"sum(jvm_memory_pool_collection_used_bytes{{{pp}}})", "after each pool's last collection")], "bytes", w=8,
            description="The JVM's heap inside the backend container. Used near the maximum after collections is the failure of #754: "
                        "OutOfMemoryError, saves answering 500 (PenpotHeapAfterGCHigh, PenpotBackendOutOfMemory).")
    b.graph("Penpot non-heap and container", [(f'jvm_memory_bytes_used{{{pp},area="nonheap"}}', "non-heap used"),
                                              ('max(container_memory_working_set_bytes{namespace="penpot",container!="",container="penpot-backend"})', "container working set"),
                                              ('max(kube_pod_container_resource_limits{namespace="penpot",container="penpot-backend",resource="memory"})', "container limit")],
            "bytes", w=8, description="The container holds the heap plus metaspace, threads and buffers; at its limit the kernel kills it "
                                      "(PenpotBackendNearMemoryLimit; the restart: PodContainerRestarted, ContainerOomKilled): a different failure from a full heap.")
    b.graph("Penpot collection time", [(f"sum by (gc) (rate(jvm_gc_collection_seconds_sum{{{pp}}}[5m]))", "{{gc}}")], "percentunit", w=8,
            description="Share of time the JVM spends collecting, per collector. Rising with a heap near its maximum: the heap is too small for the work.")
    b.graph("Penpot save time (average)", [(f'rate(penpot_rpc_main_timing_sum{{{pp},name="update-file"}}[5m]) / rate(penpot_rpc_main_timing_count{{{pp},name="update-file"}}[5m])',
                                            "update-file")], "ms", w=12,
            description="update-file's average time over 5 minutes, from the backend's RPC timing (count and sum only are collected).")
    b.graph("Penpot saves and errors", [(f'60 * rate(penpot_rpc_main_timing_count{{{pp},name="update-file"}}[5m])', "saves per minute"),
                                        (f"60 * rate(penpot_rpc_update_file_changes_total{{{pp}}}[5m])", "changes per minute"),
                                        (f"60 * rate(penpot_http_connector_errors_total{{{pp}}}[5m])", "handler errors per minute")], w=12,
            description="Penpot records no HTTP status per method: a failed save is in the logs (PenpotBackendUnexpectedError, PenpotSaveFailed).")
    b.row("Volumes")
    b.graph("Volumes in use", [(f"100 * kubelet_volume_stats_used_bytes{{{ns}}} / kubelet_volume_stats_capacity_bytes{{{ns}}}", "{{namespace}}/{{persistentvolumeclaim}}")],
            "percent", w=16, maximum=100)
    b.stat("Volume claims not bound", f'sum(kube_persistentvolumeclaim_status_phase{{phase!="Bound",{ns}}}) or vector(0)', steps=BAD_GOOD, w=8)
    return b


def machines():
    # The guests with an agent, and those this VM scrapes because they push nothing: the CI runners and the validation
    # guest (infrastructure.alloy; no disk series for them). The Proxmox hosts have their own dashboard.
    jobs = 'job=~"integrations/unix|ci-runners|validation-guest"'
    b = Board("virtual-machines", "Virtual machines", ["vm", "hosts"], [("host", "Machine", f'label_values(node_uname_info{{{jobs},instance!~"pve-.+"}}, instance)')])
    host = f'{jobs},instance=~"$host",instance!~"pve-.+"'
    b.row("Now")
    b.stat("Machines reporting", f"count(node_uname_info{{{host}}})")
    b.stat("Fullest disk", f'max(100 * (1 - node_filesystem_avail_bytes{{{host},fstype!=""}} / node_filesystem_size_bytes{{{host},fstype!=""}}))', "percent",
           [("green", None), ("yellow", 80), ("red", 90)])
    b.stat("Highest observed memory use", f"max(100 * (1 - node_memory_MemAvailable_bytes{{{host}}} / node_memory_MemTotal_bytes{{{host}}}))", "percent",
           [("green", None), ("yellow", 85), ("red", 95)],
           description="Observed use: MemTotal - MemAvailable, cache excluded. Proxmox shows a VM without ballooning near 100 % once it has touched its memory: "
                       "that is the host's commitment, not the guest's use.")
    b.stat("Highest processor use", f'max(100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{{host},mode="idle"}}[5m]))))', "percent", [("green", None), ("yellow", 80), ("red", 95)])
    b.stat("Highest load (1 min)", f"max(node_load1{{{host}}})", steps=[("green", None), ("yellow", 4), ("red", 8)])
    b.stat("Read-only filesystems", f"sum(node_filesystem_readonly{{{host},fstype=~\"ext4|xfs|btrfs\"}}) or vector(0)", steps=BAD_GOOD)
    b.row("Processor and memory")
    b.graph("Processor in use", [(f'100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{{host},mode="idle"}}[5m])))', "{{instance}}")], "percent", maximum=100)
    b.graph("Observed memory use", [(f"100 * (1 - node_memory_MemAvailable_bytes{{{host}}} / node_memory_MemTotal_bytes{{{host}}})", "{{instance}}")], "percent", maximum=100,
            description="MemTotal - MemAvailable, of MemTotal: cache excluded. Misleads inside a container (LXC) and on ZFS, whose ARC counts as used "
                        "(TrueNAS has its own dashboard, with the ARC counted as reclaimable).")
    b.graph("Load average (1 min)", [(f"node_load1{{{host}}}", "{{instance}}")])
    b.graph("Processor steal", [(f'100 * avg by (instance) (rate(node_cpu_seconds_total{{{host},mode="steal"}}[5m]))', "{{instance}}")], "percent",
            description="Time the VM wanted the processor and the Proxmox host gave it to another guest.")
    b.graph("Memory cache", [(f"node_memory_Cached_bytes{{{host}}} + node_memory_Buffers_bytes{{{host}}}", "{{instance}}")], "bytes",
            description="Page cache and buffers: mostly reclaimable, counted neither as used nor as free.")
    b.graph("Memory pressure", [(f"rate(node_pressure_memory_waiting_seconds_total{{{host}}}[5m])", "{{instance}}")], "percentunit", maximum=1,
            description="PSI memory some: share of time tasks waited for memory. MemoryStalling above 10 %, MemoryThrashing above 30 %.")
    b.row("Disks")
    b.graph("Filesystems in use", [(f'100 * (1 - node_filesystem_avail_bytes{{{host},fstype!=""}} / node_filesystem_size_bytes{{{host},fstype!=""}})', "{{instance}} {{mountpoint}}")], "percent", maximum=100)
    b.graph("Disk busy", [(f"100 * rate(node_disk_io_time_seconds_total{{{host}}}[5m])", "{{instance}} {{device}}")], "percent", maximum=100)
    b.graph("Read and written", [(f"sum by (instance) (rate(node_disk_read_bytes_total{{{host}}}[5m]))", "{{instance}} read"),
                                 (f"sum by (instance) (rate(node_disk_written_bytes_total{{{host}}}[5m]))", "{{instance}} written")], "Bps")
    b.graph("Disk pressure", [(f"rate(node_pressure_io_waiting_seconds_total{{{host}}}[5m])", "{{instance}}")], "percentunit",
            description="Share of time tasks waited for the disk (PSI io some).")
    b.row("Network")
    b.graph("Received", [(f"sum by (instance) (rate(node_network_receive_bytes_total{{{host}}}[5m])) * 8", "{{instance}}")], "bps")
    b.graph("Sent", [(f"sum by (instance) (rate(node_network_transmit_bytes_total{{{host}}}[5m])) * 8", "{{instance}}")], "bps")
    # The operator's workstation (TASK-120), agent-compute-01 since 2026-12-20 (#829): the lead, the workers and the merge
    # gate share its CPUs; what the alerts CpuPressureHigh, CpuSaturated, SwapFilling and SwapNearlyFull read, whatever the
    # Machine selection above.
    ws = 'job="integrations/unix",instance="agent-compute-01"'
    b.row("Workstation (agent-compute-01)")
    b.graph("CPU pressure", [(f"rate(node_pressure_cpu_waiting_seconds_total{{{ws}}}[5m])", "cpu")], "percentunit", w=6, maximum=1,
            description="PSI cpu some. CpuPressureHigh above 60 % for 30 minutes, CpuSaturated above 90 % for 15.")
    b.graph("Memory pressure", [(f"rate(node_pressure_memory_waiting_seconds_total{{{ws}}}[5m])", "memory")], "percentunit", w=6, maximum=1,
            description="PSI memory some. MemoryStalling above 10 %, MemoryThrashing above 30 %.")
    b.graph("Swap in use", [(f"100 * (node_memory_SwapTotal_bytes{{{ws}}} - node_memory_SwapFree_bytes{{{ws}}}) / node_memory_SwapTotal_bytes{{{ws}}}", "swap")],
            "percent", w=6, maximum=100, description="SwapFilling above 75 % for 30 minutes, SwapNearlyFull above 95 % for 10.")
    b.graph("Load per CPU", [(f'node_load1{{{ws}}} / on (instance) count by (instance) (node_cpu_seconds_total{{{ws},mode="idle"}})', "load / CPU")], w=6,
            description="Above 1: more runnable (or disk-waiting) tasks than CPUs. 2026-12-07 (then mgmt-control-01): load above 20 on 12 CPUs.")
    # The projects' Penpot design sessions on agent-compute-01 (#762): penpot-session-metrics, one series per session
    # key; a stopped session (idle, or never started) shows 0 and fires nothing.
    ps = 'job="integrations/unix",instance="agent-compute-01"'
    b.row("Penpot design sessions (agent-compute-01)")
    b.stat("Sessions running", f"sum(penpot_session_unit_active{{{ps}}}) or vector(0)", w=4,
           description="Units active out of those registered; one at a time host-wide (max_concurrent_sessions). Stopped when idle: healthy.")
    b.stat("Failed or stuck", f"sum(penpot_session_unit_failed{{{ps}}}) + sum(penpot_session_start_limit_hit{{{ps}}}) or vector(0)", steps=BAD_GOOD, w=4,
           description="Units failed or at their start limit (PenpotSessionUnitFailed, PenpotSessionRestartLoop).")
    b.stat("Credentials missing", f"sum(3 - penpot_session_credentials_present{{{ps}}}) or vector(0)", steps=BAD_GOOD, w=4,
           description="Credential files absent, all sessions together (PenpotSessionCredentialsMissing): the socket stays closed.")
    b.stat("Last tab ready", f"time() - max(penpot_session_last_ready_timestamp_seconds{{{ps}}})", "s", w=4,
           description="Since a tab last became ready, any session.")
    b.stat("Reader", f"time() - penpot_session_metrics_timestamp_seconds{{{ps}}}", "s", [("green", None), ("yellow", 180), ("red", 600)], w=4,
           description="Age of penpot-session-metrics' file (PenpotSessionMetricsStale above 10 minutes).")
    b.stat("Leases held", f"sum(penpot_session_leases{{{ps}}}) or vector(0)", w=4)
    b.graph("Tabs and leases", [(f"penpot_session_tabs{{{ps}}}", "{{session}} tabs"), (f"penpot_session_leases{{{ps}}}", "{{session}} leases"),
                                (f"penpot_session_viewer_open{{{ps}}}", "{{session}} viewer")], w=8)
    b.graph("Memory of each session", [(f"penpot_session_memory_bytes{{{ps}}}", "{{session}}"), (f"penpot_session_memory_max_bytes{{{ps}}}", "{{session}} MemoryMax")],
            "bytes", w=8, description="The unit's cgroup. PenpotSessionMemoryNearLimit above 90 % of MemoryMax for 10 minutes.")
    b.graph("Processor of each session", [(f"rate(penpot_session_cpu_seconds_total{{{ps}}}[5m])", "{{session}}")], "percentunit", w=8,
            description="CPUs used (1 = one CPU); the unit's CPUQuota is 200 %.")
    b.graph("Failures", [(f"sum by (session, step) (increase_prometheus(penpot_session_readiness_failures_total{{{ps}}}[30m]))", "{{session}} readiness {{step}}"),
                         (f"increase_prometheus(penpot_session_signin_refused_total{{{ps}}}[30m])", "{{session}} sign-in refused"),
                         (f"increase_prometheus(penpot_session_repair_failures_total{{{ps}}}[30m])", "{{session}} reconnect failed"),
                         (f"increase_prometheus(penpot_session_browser_lost_total{{{ps}}}[30m])", "{{session}} browser lost"),
                         (f"increase_prometheus(penpot_session_unit_restarts_total{{{ps}}}[30m])", "{{session}} unit restarted")], w=12,
            description="Over 30 minutes. PenpotSessionReadinessFailing at 3 readiness failures, PenpotSessionSignInRefused at the first refusal.")
    b.graph("Memory of the host's slices", [(f"penpot_session_host_slice_memory_bytes{{{ps}}}", "{{slice}}"),
                                            (f"penpot_session_host_slice_swap_bytes{{{ps}}}", "{{slice}} swap")], "bytes", w=12,
            description="Top-level slices: the sessions, the workers (dokulab.slice), the lead and other accounts (user.slice), the system. "
                        "The figures behind the concurrency recommendation (docs/guides/penpot-agent-sessions.md).")
    return b


def services():
    b = Board("service-health", "Service health", ["services", "probes"])
    web = 'instance="prometheus.exporter.blackbox.web"'
    b.row("Now")
    b.stat("Services answering", f"sum(probe_success{{{web}}})")
    b.stat("Services not answering", f"count(probe_success{{{web}}} == 0) or vector(0)", steps=BAD_GOOD)
    b.stat("Slowest answer", f"max(probe_duration_seconds{{{web}}})", "s", [("green", None), ("yellow", 2), ("red", 5)])
    b.stat("Availability, 24 h", f"100 * avg(avg_over_time(probe_success{{{web}}}[24h]))", "percent", [("red", None), ("yellow", 99), ("green", 99.9)], w=6)
    b.stat("Availability, 7 days", f"100 * avg(avg_over_time(probe_success{{{web}}}[7d]))", "percent", [("red", None), ("yellow", 99), ("green", 99.9)], w=6)
    b.row("Each service")
    b.table("Answering now", f'label_replace(probe_success{{{web}}}, "service", "$1", "job", "integrations/blackbox/(.+)")', h=12, w=8,
            steps=[("red", None), ("green", 1)], description="1 answering, 0 not, worst first. Each service is asked once a minute where it answers itself: inside the cluster, or at its own address. What is reached by name is on the Accessibility board (TASK-104).")
    b.table("7 days", f'label_replace(100 * avg_over_time(probe_success{{{web}}}[7d]), "service", "$1", "job", "integrations/blackbox/(.+)")', "percent", h=12, w=8,
            steps=[("red", None), ("yellow", 99), ("green", 99.9)], description="Availability over 7 days, worst first.")
    b.table("Answer time", f'label_replace(probe_duration_seconds{{{web}}}, "service", "$1", "job", "integrations/blackbox/(.+)")', "s", h=12, w=8,
            steps=[("green", None), ("yellow", 2), ("red", 5)])
    b.row("Over time")
    b.graph("Not answering", [(f'label_replace(probe_success{{{web}}} == 0, "service", "$1", "job", "integrations/blackbox/(.+)") + 1', "{{service}}")], w=24, h=7,
            description="A line appears only while a service does not answer.")
    b.graph("Answer time", [(f'label_replace(probe_duration_seconds{{{web}}}, "service", "$1", "job", "integrations/blackbox/(.+)")', "{{service}}")], "s", w=24, h=9)
    return b


def backups():
    """Backups (TASK-127): Proxmox Backup Server as its exporter reports it (job pbs) and PostgreSQL's pgBackRest. What
    no metric holds is said where it would be: job results (the exporter has none) and the restore drill (recorded
    only in the workstation's .local/pbs/key-copies-verified.json)."""
    b = Board("backups", "Backups", ["backups", "pbs", "pgbackrest"])
    pbs = 'job="pbs"'
    b.row("Proxmox Backup Server")
    b.stat("Exporter up", f"max(pbs_up{{{pbs}}}) or vector(0)", steps=GOOD_BAD,
           description="0: the server, its API or the exporter does not answer (PBSDown after 10 minutes).")
    b.stat("Datastore in use", f"100 * pbs_used{{{pbs}}} / pbs_size{{{pbs}}}", "percent", [("green", None), ("yellow", 80), ("red", 90)], legend="{{datastore}}")
    # A missing series is "No data", never a green 0: 0 only when the series exist and none is 0.
    b.stat("Guests not verified ok", f"count(pbs_snapshot_vm_last_verify{{{pbs}}} == 0) or 0 * count(pbs_snapshot_vm_last_verify{{{pbs}}})", steps=BAD_GOOD,
           description="Newest backups not (yet) verified ok. Between a backup and the 06:00 verify job this is normal; PBSBackupNotVerified after 26 h. No data: no series (exporter down, no backup yet).")
    b.stat("Oldest last backup", f"max(time() - pbs_snapshot_vm_last_timestamp{{{pbs},{DAILY_BACKUPS}}})", "s",
           [("green", None), ("yellow", 93600), ("red", 129600)], description="Daily guests only: the guest whose last backup is oldest (PBSBackupMissing after 36 h). The copies kept of excluded guests (VM 100) are left out, as in the rule.")
    b.stat("CPU", f"100 * pbs_host_cpu_usage{{{pbs}}}", "percent", [("green", None), ("yellow", 80), ("red", 95)])
    b.stat("Memory", f"100 * pbs_host_memory_used{{{pbs}}} / pbs_host_memory_total{{{pbs}}}", "percent", [("green", None), ("yellow", 80), ("red", 90)],
           description="Used is total minus available, as PBS reads it.")
    b.table("Last backup per guest",
            f"time() - pbs_snapshot_vm_last_timestamp{{{pbs}}}", "s", h=10, w=16, descending=True,
            steps=[("green", None), ("yellow", 93600), ("red", 129600)], description="Age of each guest's newest backup, oldest first. The weekly k3s servers and VM 100's kept copy (excluded since #1040) age here on purpose.")
    b.table("Verified", f"pbs_snapshot_vm_last_verify{{{pbs}}}", h=10, w=8, steps=[("red", None), ("green", 1)],
            description="Newest backup verified ok (1) or not, or not yet (0).")
    b.graph("Datastore", [(f"pbs_used{{{pbs}}}", "used {{datastore}}"), (f"pbs_size{{{pbs}}}", "size {{datastore}}")], "bytes", w=12,
            description="Garbage collection (Sundays 05:30) is the drop; prune alone frees nothing.")
    b.graph("Server", [(f"100 * pbs_host_cpu_usage{{{pbs}}}", "CPU"), (f"100 * pbs_host_memory_used{{{pbs}}} / pbs_host_memory_total{{{pbs}}}", "memory"),
                       (f"100 * pbs_host_disk_used{{{pbs}}} / pbs_host_disk_total{{{pbs}}}", "system disk")], "percent", w=12, maximum=100)
    b.row("PostgreSQL (pgBackRest)")
    b.stat("Last backup", "time() - max(pgbackrest_backup_last_completed_timestamp_seconds)", "s",
           [("green", None), ("yellow", 93600), ("red", 129600)], w=6, description="The last full or incremental backup.")
    b.stat("Repository readable", "max(pgbackrest_info_success) or vector(0)", steps=GOOD_BAD, w=6)
    b.stat("Checksum errors", "max(pgbackrest_backup_error_count)", steps=BAD_GOOD, w=6, description="In the last backup. No data: no series from the members.")
    b.stat("WAL segments behind", "max(pgbackrest_archive_repository_behind_segments)", steps=BAD_GOOD, w=6, description="No data: no series from the members.")
    # #722: failures per hour, not pg_stat_archiver's cumulative count (it only grows until the statistics reset).
    b.graph("WAL archive failures per hour", [("max(increase(pgbackrest_archive_failed_count[1h]))", "failed pushes")], w=12,
            description="Failed archive pushes on the primary in the past hour; a push retried and accepted later still counts. "
                        "PostgreSQLWALArchiveRetrying over 6 hours.")
    b.stat("WAL segments waiting", "max(pgbackrest_archive_ready_segments)", steps=[("green", None), ("yellow", 4), ("red", 64)], w=6,
           description="Segments on the primary not yet archived (.ready files): PostgreSQLWALArchiveWaiting at 4 for 10 minutes.")
    b.stat("WAL segments missing", "max(pgbackrest_archive_missing_segments)", steps=BAD_GOOD, w=6,
           description="Missing from the repository's listing on any timeline since the oldest backup started (PostgreSQLWALSegmentsMissing). "
                       "No data: the primary lists nothing (no backup yet, or the listing failed: PostgreSQLWALArchiveUnlisted).")
    return b


def ci():
    """CI (TASK-112): what scripts/ci-collector.py pushes (one sample per finished run or job, at its end, so the
    *_over_time functions give exact percentiles and counts per window) and the merge gate's own push."""
    b = Board("ci", "CI", ["ci", "forgejo"],
              [("repository", "Repository", "label_values(homelab_ci_collector_repository_ok, repository)")])
    r = 'repository=~"$repository"'
    b.row("Now")
    b.stat("Jobs waiting", "sum(last_over_time(homelab_ci_runner_jobs_waiting[10m]))", steps=[("green", None), ("yellow", 1), ("red", 4)],
           description="Jobs in status waiting (not blocked on their needs) of the collected repositories only, at the collector's last run "
                       "(every 5 minutes). Another repository's jobs on a shared label are not counted.")
    b.stat("Jobs running", "sum(last_over_time(homelab_ci_runner_jobs_running[10m]))")
    b.stat("Failed runs, 24 h", f'sum(count_over_time(homelab_ci_run_conclusion{{conclusion="failure",{r}}}[24h])) or vector(0)',
           steps=[("green", None), ("yellow", 1), ("red", 5)])
    b.stat("Failure rate, 7 days", f'100 * (sum(count_over_time(homelab_ci_run_conclusion{{conclusion="failure",{r}}}[7d])) or vector(0)) / '
           f'sum(count_over_time(homelab_ci_run_conclusion{{conclusion=~"success|failure",{r}}}[7d]))', "percent",
           [("green", None), ("yellow", 10), ("red", 25)], description="Failed among the runs that succeeded or failed; cancelled and skipped runs are left out.")
    b.stat("Merge gate, last run", 'max(last_over_time(homelab_merge_gate_duration_seconds{job="merge-gate"}[7d]))', "s",
           [("green", None), ("yellow", 600), ("red", 900)], description="scripts/merge-gate-report.py's push when an integration ends.")
    b.stat("Collector last ran", "time() - max(last_over_time(homelab_ci_collector_last_run_timestamp_seconds[7d]))", "s",
           [("green", None), ("yellow", 900), ("red", 1800)], description="Over 30 minutes: CiCollectorNotRunning (make ci-collector-install).")
    b.row("Queue time")
    b.graph("Queue time, p90", [(f"quantile_over_time(0.9, homelab_ci_run_queue_seconds{{{r}}}[6h])", "{{repository}} {{workflow}}")], "s",
            w=24, description="Per workflow, 6 h windows: from a run's creation to its start, first attempts only. A job's own wait is not shown: Forgejo does not "
            "say when a job began to wait; the waiting gauges under Runners show the queue.")
    b.row("Durations")
    b.graph("Duration, median",
            [(f'quantile_over_time(0.5, homelab_ci_run_duration_seconds{{conclusion="success",{r}}}[1d])', "{{repository}} {{workflow}}")], "s",
            description="Successful runs per workflow, 1 day windows.")
    b.graph("Duration, p90",
            [(f'quantile_over_time(0.9, homelab_ci_run_duration_seconds{{conclusion="success",{r}}}[1d])', "{{repository}} {{workflow}}")], "s",
            description="Successful runs per workflow, 1 day windows.")
    b.table("Slowest jobs, p90", f'topk(15, quantile_over_time(0.9, homelab_ci_job_duration_seconds{{conclusion="success",{r}}}[7d]))', "s",
            steps=[("text", None), ("yellow", 300), ("red", 900)], description="Successful jobs over 7 days.")
    b.row("Failures")
    b.graph("Failure rate",
            [(f'100 * (sum by (repository, workflow) (count_over_time(homelab_ci_run_conclusion{{conclusion="failure",{r}}}[1d])) or '
              f'0 * sum by (repository, workflow) (count_over_time(homelab_ci_run_conclusion{{{r}}}[1d]))) / '
              f'sum by (repository, workflow) (count_over_time(homelab_ci_run_conclusion{{conclusion=~"success|failure",{r}}}[1d]))', "{{repository}} {{workflow}}")],
            "percent", maximum=100, description="Per workflow, 1 day windows.")
    b.graph("Runs per day", [(f"sum by (conclusion) (count_over_time(homelab_ci_run_conclusion{{{r}}}[1d]))", "{{conclusion}}")], stack=True, description="Finished runs, by conclusion.")
    b.table("Failed jobs, 7 days", f'sum by (repository, workflow, job) (count_over_time(homelab_ci_job_conclusion{{conclusion="failure",{r}}}[7d])) > 0',
            steps=[("text", None), ("yellow", 1), ("red", 3)])
    b.row("Runners")
    b.graph("Jobs running per label", [("last_over_time(homelab_ci_runner_jobs_running[10m])", "{{runner}}")], stack=True, w=8)
    b.graph("Jobs waiting per label", [("last_over_time(homelab_ci_runner_jobs_waiting[10m])", "{{runner}}")], stack=True, w=8)
    b.graph("Saturation", [("100 * avg_over_time((last_over_time(homelab_ci_runner_jobs_waiting[10m]) > bool 0)[1h:5m])", "{{runner}}")], "percent", w=8, maximum=100,
            description="Share of the collector's samples in each hour with at least one job waiting on that label: every runner of the label was busy.")
    b.row("Merge gate")
    b.graph("Gate duration", [('homelab_merge_gate_duration_seconds{job="merge-gate"}', "{{result}}")], "s", w=8)
    b.graph("Slowest gate steps", [('topk(10, max_over_time(homelab_ci_gate_step_seconds{conclusion="success"}[1d]))', "{{workflow}}: {{job}}")], "s", w=16,
            description="The ten slowest, 1 day windows, from the gate's reports in .local/merge-gate; job is the step's name.")
    b.table("Gate steps", 'sort_desc(last_over_time(homelab_ci_gate_step_seconds[7d]))', "s", h=10,
            steps=[("text", None), ("yellow", 120), ("red", 300)], description="Each step's latest duration within 7 days, slowest first.")
    # TASK-118: each gate unit's resources as the lead read them (the manager's CPU time and memory peak, the kernel's
    # throttling and process peak) and the budget the gate inside derived; one sample per unit at its end, so each
    # graph shows the last value of a day.
    b.row("Gate budget")
    b.graph("CPU time", [("last_over_time(homelab_ci_gate_unit_cpu_seconds[1d])", "{{job}}")], "s", w=8,
            description="Per unit, the last of a day. The service manager's CPU time of the unit (systemd-run's summary). Above the unit's wall time times its CPUs: "
                        "not possible; close to it: the quota was the limit.")
    b.graph("Throttled periods", [("100 * last_over_time(homelab_ci_gate_unit_throttled_ratio[1d])", "{{job}}")],
            "percent", w=8, maximum=100,
            description="Per unit, the last of a day: periods throttled by the CPU quota, cpu.stat nr_throttled / nr_periods of the unit's cgroup, read by the lead while it ran. Above 25 % the report "
                        "warns: the budget (CPUQuota of the merge-gate-* drop-in), not the candidate, set the pace.")
    b.graph("Process peak", [("last_over_time(homelab_ci_gate_unit_pids_peak[1d])", "{{job}} processes")],
            "short", w=8, description="Per unit, the last of a day: pids.peak of the unit's cgroup (processes and threads; the unit's TasksMax is 4096).")
    b.graph("Memory peak", [("last_over_time(homelab_ci_gate_unit_memory_peak_bytes[1d])", "{{job}}")], "bytes", w=8,
            description="Per unit, the last of a day: the service manager's memory peak of the unit (MemoryHigh 4G and MemoryMax 5G for the steps unit).")
    b.graph("Bound in force", [
        ("last_over_time(homelab_ci_gate_unit_cpus[1d])", "{{job}} CPUs"), ("last_over_time(homelab_ci_gate_unit_jobs[1d])", "{{job}} jobs"),
        ("last_over_time(homelab_ci_gate_unit_test_jobs[1d])", "{{job}} TEST_JOBS")], "short", w=8,
        description="CPUs granted, concurrent steps, workers per step: scripts/merge-gate-steps.py --cpu-budget on the unit's cgroup: CPUs from its cpu.max (else the processors), "
                    "jobs at most 4 (MERGE_GATE_JOBS by hand), TEST_JOBS = CPUs / jobs, at least 1.")
    b.graph("Throttled CPU time", [("last_over_time(homelab_ci_gate_unit_throttled_seconds[1d])", "{{job}}")], "s", w=8,
            description="Per unit, the last of a day: cpu.stat throttled_usec, summed over the CPUs the unit's processes waited on, so it can exceed the wall time.")
    # The windows of the regression warnings in services/observability/alerts.yml (CiGateStepSlower, CiWorkflowSlower,
    # CiQueueSlower): the median of the last day against the median of the 14 days before it.
    b.row("Regressions")

    def windows(series):
        return f"quantile_over_time(0.5, {series}[1d])", f"quantile_over_time(0.5, {series}[14d] offset 1d)"

    gate_recent, gate_base = windows('homelab_ci_gate_step_seconds{conclusion="success"}')
    b.graph("Gate steps against 14 days",
            [(f"{gate_recent} and topk(8, {gate_base})", "{{job}}: last day"), (f"topk(8, {gate_base})", "{{job}}: 14 days before")], "s", w=24, h=9,
            description="The eight slowest: the median of the last day against the 14 days before. CiGateStepSlower warns when a step's last day is 1.5 times and 60 s above its 14 days before, with at least 5 "
                        "and 10 successful runs, for 6 hours. One slow run moves neither median.")
    run_recent, run_base = windows(f'homelab_ci_run_duration_seconds{{conclusion="success",{r}}}')
    b.graph("Runs against 14 days",
            [(f"{run_recent} and topk(8, {run_base})", "{{repository}} {{workflow}}: last day"),
             (f"topk(8, {run_base})", "{{repository}} {{workflow}}: 14 days before")], "s",
            description="Successful runs: the median of the last day against the 14 days before. CiWorkflowSlower: 1.5 times and 120 s above, at least 5 and 10 successful runs, for 6 hours.")
    queue_recent, queue_base = windows(f"homelab_ci_run_queue_seconds{{{r}}}")
    b.graph("Queue time against 14 days",
            [(queue_recent, "{{repository}} {{workflow}}: last day"), (queue_base, "{{repository}} {{workflow}}: 14 days before")], "s",
            description="The median of the last day against the 14 days before. CiQueueSlower: twice and 120 s above, at least 5 and 10 runs (first attempts), for 6 hours.")
    b.table("Gate step ratio",
            f'sort_desc({gate_recent} / {gate_base} and count_over_time(homelab_ci_gate_step_seconds{{conclusion="success"}}[1d]) >= 5 '
            f'and count_over_time(homelab_ci_gate_step_seconds{{conclusion="success"}}[14d] offset 1d) >= 10)', "none", h=8,
            steps=[("text", None), ("yellow", 1.5)], descending=True,
            description="The last day's median divided by the 14 days before's, enough runs in both; most regressed first. 1.5 is the warning's ratio; it also needs 60 s more and 6 hours.")
    return b


def versions():
    """Software versions (TASK-131): per component, what Git deploys, what Renovate's last run found upstream and
    pending, and what runs; the run's own state. The component series are pushed by the Renovate CronJob's last
    container (services/renovate/versions.py) once per run, so every query looks back with last_over_time (12 h: two
    schedules and a margin); the running tag is kube-state-metrics' kube_pod_container_info, only for the components whose
    pin is an image tag in a k3s manifest (homelab_renovate_component_image). Everything else is "not reported"."""
    b = Board("versions", "Versions", ["renovate", "versions", "lifecycle"])
    b.links = [{"title": "Renovate's pull requests (Forgejo)", "type": "link", "url": "https://git.doku-lab.net/doku-renovate", "targetBlank": True},
               {"title": "Coverage inventory", "type": "link", "url": "https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/renovate/README.md",
                "targetBlank": True}]
    cron = 'namespace="renovate", cronjob="renovate"'
    window = "[12h]"
    info = f"last_over_time(homelab_renovate_component_info{window})"
    current = f"({info} == on(component) group_left max by (component) ({info}))"
    # One risk per component even after a risk change: the newest info series' (as `current` selects it).
    risk = f"on(component) group_left(risk) (0 * max by (component, risk) ({current}))"

    def state(name):
        return f'last_over_time(homelab_renovate_component_state{{state="{name}"}}{window})'

    image = 'label_replace(kube_pod_container_info, "repository", "$1", "image_spec", "([^@]+):[^:/@]+(@sha256:[0-9a-f]+)?")'
    running = f'label_replace({image}, "running", "$1", "image_spec", "[^@]+:([^:/@]+)(@sha256:[0-9a-f]+)?")'
    # The newest image series of each component (its value is the push time): the pin before a bump does not linger.
    images = f"last_over_time(homelab_renovate_component_image{window})"
    expected = f"max by (component, namespace, repository, version) ({images} == on(component) group_left max by (component) ({images}))"
    drift = (f'{expected} unless on(namespace, repository, version) label_replace({image}, "version", "$1", "image_spec", '
             f'"[^@]+:([^:/@]+)(@sha256:[0-9a-f]+)?") and on(namespace, repository) {image}')
    released = f"last_over_time(homelab_renovate_component_update_released_timestamp_seconds{window})"
    b.text("How to read this", "Six states, kept apart. **Detected upstream** and **pull request open** come from Renovate's last run "
           "(its report, pushed by the CronJob's last container: no registry is polled for this page). **Merged in Git** is the pin "
           "of `services/renovate/coverage.yaml` at the commit Argo CD synced (`desired`). **Running** is the tag kube-state-metrics "
           "reports, only where the pin is an image tag of a Deployment, StatefulSet or DaemonSet (a CronJob's completed pods keep old "
           "tags; Renovate itself runs as an init container, not collected); elsewhere it reads *not reported*, never the Git value. "
           "Drift compares the tag only: a new digest under the same tag is not seen. "
           "**Synced by Argo CD** and **verified** are not reported: Argo CD's metrics are not collected and no verification is "
           "recorded as a metric. *security* is Renovate's vulnerability flag (PyPI only, OSV): Renovate is not vulnerability "
           "management. Age: since the oldest pending release, not since the pull request.", h=5)
    b.row("Renovate's run")
    b.stat("Last completed run", f"time() - kube_cronjob_status_last_successful_time{{{cron}}}", "s",
           [("green", None), ("yellow", 18000), ("red", 28800)], description="Every four hours; RenovateRunStale after two schedules (8 h).")
    b.stat("Suspended", f"max(kube_cronjob_spec_suspend{{{cron}}})", steps=BAD_GOOD, description="1: suspended; RenovateSuspended after a day.")
    b.stat("Failed runs kept", 'sum(kube_job_status_failed{namespace="renovate"}) or vector(0)', steps=[("green", None), ("yellow", 1), ("red", 3)],
           description="Failed Jobs still in the history (at most three, a week each).")
    b.stat("Version metrics pushed", "time() - max(last_over_time(homelab_renovate_report_timestamp_seconds[7d]))", "s",
           [("green", None), ("yellow", 18000), ("red", 28800)], description="The last push of the CronJob's container versions (VersionMetricsStale).")
    b.stat("Problems in the last run", f'sum(last_over_time(homelab_renovate_repository_problems{{level=~"error|fatal"}}{window})) or vector(0)',
           steps=[("green", None), ("yellow", 1)], description="Errors Renovate recorded in its report, all repositories (logs -c renovate).")
    b.stat("Awaiting approval", f'sum(last_over_time(homelab_renovate_repository_branches{{result="needs-approval"}}{window}))',
           description="All repositories: updates held for a tick on the Dependency Dashboard.")
    b.row("Components")
    b.stat("Components per class", f"count by (class) ({current})", legend="{{class}}", w=12,
           description="The class of the coverage inventory, derived from this run's report (services/renovate/README.md).")
    b.stat("Components per state", f"sum by (state) (last_over_time(homelab_renovate_component_state{window}))", legend="{{state}}", w=12)
    b.stat("Oldest pending update, per risk class", f"max by (risk) ((time() - {released}) + {risk} and on(component) ({state('update_available')} == 1))", "s",
           [("green", None), ("yellow", 604800), ("red", 1209600)], legend="{{risk}}", w=12,
           description="Since the release of the oldest update Renovate proposes, per risk class (platform-base: renovate.json's approval list). "
                       "No release date (ghcr.io without a github.com token): not counted.")
    b.stat("Running tag differs from Git", f"count({drift}) or vector(0)", steps=[("green", None), ("yellow", 1)], w=12,
           description="Now, among the components whose running tag is reported; VersionDrift after a day.")
    b.joined("Each component", [
        current,
        f"max by (component, running) ({running} * on(namespace, repository) group_left(component) max by (namespace, repository, component) "
        f"({expected}))",
        f"max by (component) ({state('update_available')})", f"max by (component) ({state('pr_open')})",
        f"max by (component) ({state('needs_approval')})", f"max by (component) ({state('blocked')})", f"max by (component) ({state('security')})",
        f"max by (component) (time() - {released}) and on(component) (max by (component) ({state('update_available')}) == 1)",
        f"max by (component) ({drift})"], h=20,
        description="desired: the pin in Git; latest: the newest version Renovate proposes, else the one it found current; running: the tag "
                    "a container runs (not reported where nothing reports it). 1 = yes in the state columns.",
        renames={"Value #C": "update available", "Value #D": "pull request open", "Value #E": "awaiting approval", "Value #F": "blocked",
                 "Value #G": "security", "Value #H": "age of oldest pending", "Value #I": "drift"},
        overrides=[("running", [("noValue", "not reported")]), ("Value #A", [("custom.hidden", True)]), ("Value #B", [("custom.hidden", True)]),
                   ("age of oldest pending", [("unit", "s")])])
    b.row("Over time")
    b.graph("Components per state",
            [(f'sum by (state) (last_over_time(homelab_renovate_component_state{{state=~"update_available|pr_open|needs_approval|blocked"}}{window}))', "{{state}}")],
            w=12, description="Update available, pull request open, awaiting approval, blocked.")
    b.graph("Branches per result", [(f"sum by (result) (last_over_time(homelab_renovate_repository_branches{window})) > 0", "{{result}}")], w=12,
            description="All repositories.")
    return b


def os_patching():
    """Operating-system patching (TASK-132): what the daily report pushes (scripts/os-patching.py metrics), one sample
    per host and measure a day. A host's current value is the last sample of 60 hours (one missed day, the timer's
    delay and a margin, as the rules). Its values are shown only when its last report collected it: a host that
    stopped answering reads "not collected" with its value cells empty, never its old values and never 0."""
    b = Board("os-patching", "OS patching", ["os-patching", "hosts"],
              [("class", "Class", 'label_values(homelab_os_patch_host_collected{job="os-patching"}, class)')])
    s = 'job="os-patching",class=~"$class"'

    def last(measure):
        return f"last_over_time(homelab_os_patch_{measure}{{{s}}}[60h])"

    def current(expr):
        return f"({expr}) and on (instance) {last('host_collected')} == 1"

    def age(measure):
        return current(f"time() - {last(measure)}")

    b.row("Report")
    b.stat("Last full report", 'time() - max(last_over_time(homelab_os_patch_report_timestamp_seconds{job="os-patching"}[7d]))', "s",
           [("green", None), ("yellow", 93600), ("red", 129600)],
           description="Once a day (os-patching-report.timer on the workstation). Over 36 hours: OsPatchReportStale. Empty: no report in 7 days.")
    b.stat("Hosts collected", 'last_over_time(homelab_os_patch_report_hosts{job="os-patching",state="collected"}[7d])')
    b.stat("Expected, not collected", 'last_over_time(homelab_os_patch_report_hosts{job="os-patching",state="not_collected_expected"}[7d])',
           steps=[("green", None), ("yellow", 1)],
           description="Hosts whose class expects a report and that gave none (down, unreachable, probe failed). For three days: OsPatchHostNotCollected.")
    b.stat("Left out by design", 'last_over_time(homelab_os_patch_report_hosts{job="os-patching",state="not_collected_by_design"}[7d])',
           description="Classes with collected: false in services/os-patching/inventory.yaml (no apt, LXC containers, disposable and desktop guests).")
    b.stat("Reboot needed", f"count({current(last('reboot_required'))} and {last('reboot_required')} == 1) or vector(0)",
           steps=[("green", None), ("yellow", 1)],
           description="Among the hosts collected at their last report. More than 14 days: OsPatchRebootPendingLong, one alert per class.")
    b.stat("Security pending", f"count({current(last('security_upgrades_pending'))} and {last('security_upgrades_pending')} > 0) or vector(0)",
           steps=[("green", None), ("yellow", 1)],
           description="Pending a week apart on a host without automatic updates: OsPatchSecurityPendingWithoutAutomaticUpdates.")
    b.row("Per host")
    yes_no = [(1, "yes", "green"), (0, "no", "red")]
    reboot_for = (f"(time() - {last('reboot_required_since_timestamp_seconds')}) and on (instance) {last('reboot_required')} == 1 "
                  f"and on (instance) {last('host_collected')} == 1")
    b.merged("Hosts", [
        ("Collected", last("host_collected"), "none", [(1, "yes", "green"), (0, "not collected", "red")], False),
        ("OS", current(last("os_info")), "none", [], True),
        ("Pending", current(last("upgrades_pending")), "none", [], False),
        ("Security pending", current(last("security_upgrades_pending")), "none", [], False),
        ("Reboot required", current(last("reboot_required")), "none", [(1, "yes", "orange"), (0, "no", "green")], False),
        ("Reboot pending for", reboot_for, "s", [], False),
        ("Kernel", current(last("kernel_info")), "none", [], True),
        ("Automatic updates", current(last("unattended_upgrades_enabled")), "none", yes_no, False),
        ("Last upgrade", age("last_upgrade_timestamp_seconds"), "s", [], False),
        ("Last collected", 'time() - last_over_time(homelab_os_patch_collected_timestamp_seconds{' + s + '}[7d])', "s", [], False),
    ], h=16, description="The last report of each host. OS and kernel are labels of their info series (running: the kernel booted; newest: the newest installed). "
                         "Values are shown only for a host collected at its last report (within 60 hours). A host whose class expects "
                         "a report and that gave none reads \"not collected\": its value cells are empty, except Last collected, which "
                         "says when it last answered (within 7 days). Reboot pending for is empty when no reboot is required. "
                         "Ages are seconds since the time the host gave.")
    b.row("Over time")
    b.graph("Upgrades pending", [(f"max_over_time(homelab_os_patch_upgrades_pending{{{s}}}[1d])", "{{instance}}")], w=12)
    b.graph("Security upgrades pending", [(f"max_over_time(homelab_os_patch_security_upgrades_pending{{{s}}}[1d])", "{{instance}}")], w=12)
    b.graph("Reboot needed, per class", [(f"count by (class) (max_over_time(homelab_os_patch_reboot_required{{{s}}}[1d]) == 1)", "{{class}}")],
            w=12, stack=True)
    b.graph("Collected, per report", [('max_over_time(homelab_os_patch_report_hosts{job="os-patching"}[1d])', "{{state}}")], w=12, stack=True)
    return b


def accessibility():
    """Accessibility (TASK-104): each name as a person or a machine meets it, from the access probes that
    scripts/access-probes.py writes from ansible/vars/dns.yml. One row per probe (a name, or one of its machine paths),
    named after its job; the DNS answer joins on the name. Retired and not-operational names are listed, never probed;
    parked names are listed, their DNS answer probed (#1101)."""
    declared = access_probes().declarations()
    b = Board("accessibility", "Accessibility", ["accessibility", "probes", "services"])
    b.links = [{"title": "The declaration (ansible/vars/dns.yml)", "type": "link", "targetBlank": True,
                "url": "https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/vars/dns.yml"},
               {"title": "Tracing a failed request", "type": "link", "targetBlank": True,
                "url": "https://wiki.doku-lab.net/docs/guides/tracing-a-failed-request"}]
    http, dns = 'check="http"', 'check="dns"'

    def named(expr, prefix="access"):
        return f'label_replace({expr}, "name", "$1", "job", "integrations/blackbox/{prefix}-(.+)")'

    skipped = "; ".join(f"`{n['host']}` ({n['access']}: {n['reason']})" for n in declared if n["access"] not in ("page", "sign-in", "refusal", "parked"))
    parked = "; ".join(f"`{n['host']}` ({n['reason']})" for n in declared if n["access"] == "parked") or "none"
    b.text("How to read this", "Every name of `ansible/vars/dns.yml` declares what a person or a machine meets there; the observability VM "
           "asks each one every minute through the LAN's DNS and the name's front door, the certificate verified. **page**: a page, "
           "never Authentik's sign-in; **sign-in**: someone not signed in ends on Authentik's sign-in page; **refusal**: a machine "
           "endpoint that refuses an anonymous request, never a redirect; **machine**: a path machines use answers itself (2xx, 401, "
           "403), never a redirect. A healthy pod is not this evidence. Not probed and not presented as in service: " + skipped + ". "
           "**parked** (the backend stopped on purpose, its DNS answer still asked): " + parked + ".", h=5)
    b.row("Now")
    # As declared over both kinds: the share of HTTP and DNS probes as declared, red below all of them, and red at
    # 0 of 0 (no series is not a healthy platform: the share is then 0, never empty).
    both = 'check=~"http|dns"'
    b.stat("As declared", f"(sum(probe_success{{{both}}}) / count(probe_success{{{both}}})) or vector(0)", "percentunit",
           GOOD_BAD, description="Probes as declared out of all probes, HTTP and DNS. Green only when every probe is as declared.")
    b.stat("Not as declared", f"count(probe_success{{{http}}} == 0) or vector(0)", steps=BAD_GOOD, description="AccessNotAsDeclared after 5 minutes.")
    b.stat("DNS not as declared", f"count(probe_success{{{dns}}} == 0) or vector(0)", steps=BAD_GOOD,
           description="The LAN's shared DNS address asked for each name; AccessDnsAnswerChanged after 10 minutes.")
    b.stat("Certificate end", f"min(probe_ssl_earliest_cert_expiry{{{http}}}) - time()", "s",
           [("red", None), ("yellow", 14 * 86400), ("green", 21 * 86400)], description="The earliest one. AccessCertificateExpiring under 14 days.")
    b.stat("Slowest answer", f"max(probe_duration_seconds{{{http}}})", "s", [("green", None), ("yellow", 2), ("red", 3)])
    b.stat("Front doors", 'probe_success{job=~"integrations/blackbox/(edge-shared-address|cluster-ingress)"}', steps=GOOD_BAD, legend="{{job}}",
           description="The edge pair's address (EdgeDown) and k3s's ingress (ClusterIngressDown): a door down holds the alerts of its names.")
    b.row("Each name")
    mapping = [("mappings", [{"type": "value", "options": {"1": {"text": "as declared", "color": "green", "index": 0},
                                                           "0": {"text": "not as declared", "color": "red", "index": 1}}}]),
               ("custom.cellOptions", {"type": "color-text"})]
    b.joined("Each name", [
        named(f"probe_success{{{http}}}"),
        f"max by (name) ({named(f'probe_http_status_code{{{http}}}')})",
        f"max by (name) ({named(f'probe_http_redirects{{{http}}}')})",
        f"max by (name) ({named(f'probe_duration_seconds{{{http}}}')})",
        f"max by (name) ({named(f'(probe_ssl_earliest_cert_expiry{{{http}}} - time()) / 86400')})",
        f"max by (name) ({named(f'probe_success{{{dns}}}', 'dns')})",
        f"max by (name) ({named(f'avg_over_time(probe_success{{{http}}}[7d])')})"], h=22, by="name",
        hide=("instance", "job", "check", "cluster"),
        description="One row per name and machine path. as declared: the probe passed its module now. status: the last HTTP status (0: no answer, TLS, or a redirect loop). "
                    "DNS: the LAN's answer is exactly the declared one (the name's row only).",
        renames={"Value #A": "now", "Value #B": "status", "Value #C": "redirects", "Value #D": "answer time", "Value #E": "certificate, days", "Value #F": "DNS",
                 "Value #G": "7 days"},
        overrides=[("now", mapping), ("DNS", mapping), ("answer time", [("unit", "s")]), ("certificate, days", [("decimals", 0)]),
                   ("7 days", [("unit", "percentunit")])])
    b.row("Over time")
    b.graph("Not as declared", [(f'{named(f"probe_success{{{http}}} == 0")} + 1', "{{name}}")], w=12,
            description="A line appears only while a probe is not as declared.")
    b.graph("Answer time", [(named(f"probe_duration_seconds{{{http}}}"), "{{name}}")], "s", w=12)
    return b


# ---- Rack Display (work package #467): five pages for a 2560 x 720 screen read from a distance ----
# One screen in kiosk mode, no scrolling: two rows of panels, ROW_A rows of large values with their sparkline and ROW_B
# rows of compact charts, 18 grid rows in all (18 * 30 px and 17 gaps of 8 px = 676 px of the 720). The same heights,
# thresholds and look on the five pages. Colour: green, amber, red only for state; a line chart gives each of its (at
# most five) lines one tone of a muted palette and a legend; bars are neutral until a threshold says otherwise. A value
# with no data is never green: it reads "none yet" in neutral grey. Numbers are whole, a time keeps Grafana's own
# precision (15 ms, 1.2 s). Every query is one the other dashboards or the recording rules already use.
ROW_A, ROW_B = 7, 11
AMBER = "orange"
NEUTRAL = "#8a929b"
PALETTE = ["#8fb996", "#d9b36c", "#c9826f", "#a894c4", "#6fb3b8"]  # sage, sand, clay, lilac, teal: distinct, none saturated
RANKS = 5


class Rack(Board):
    def __init__(self, uid, title):
        super().__init__(uid, title, ["rack-display"])
        self.cursor = {0: 0, ROW_A: 0}

    def _at(self, y, w, h):
        x = self.cursor[y]
        self.cursor[y] = x + w
        assert self.cursor[y] <= 24, (self.title, "a row is 24 columns")
        return {"h": h, "w": w, "x": x, "y": y}

    def tile(self, title, expr, unit="none", steps=None, w=4, decimals=0, mappings=None, description="", absent=None):
        """A large value with a sparkline; the colour is the state its thresholds give. A query that can have no data
        (no series yet) reads "none yet" in neutral grey: the empty result becomes -1, mapped to that text."""
        steps = list(steps or [("green", None)])
        mappings = list(mappings or [])
        if absent is None:
            absent = "vector(0)" not in expr
        if absent:
            expr = f"max({expr}) or vector(-1)"
            steps = [(NEUTRAL, None), (steps[0][0], 0)] + steps[1:]
            mappings = [{"type": "range", "options": {"from": -1, "to": -1, "result": {"text": "none yet", "color": NEUTRAL, "index": 0}}}] + mappings
        defaults = {"unit": unit, "color": {"mode": "thresholds"}, "mappings": mappings,
                    "thresholds": {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in steps]}}
        if decimals is not None:
            defaults["decimals"] = decimals
        self.panels.append({
            "id": len(self.panels) + 1, "type": "stat", "title": title, "datasource": DS, "gridPos": self._at(0, w, ROW_A), "description": description,
            "targets": [{"refId": "A", "expr": expr, "datasource": DS, "legendFormat": "", "range": True, "instant": False}],
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area", "textMode": "value",
                        "justifyMode": "center", "orientation": "auto", "text": {"titleSize": 22, "valueSize": 64}}})

    def chart(self, title, targets, unit="short", w=8, maximum=None, decimals=None, description=""):
        """A compact line chart. Every query is one line (at most five), its own tone of the palette by query, and always
        a legend: the lines are told apart by tone and by name, never by guessing."""
        assert len(targets) <= len(PALETTE), title
        defaults = {"unit": unit, "color": {"mode": "fixed", "fixedColor": NEUTRAL},
                    "custom": {"lineWidth": 2, "fillOpacity": 0, "showPoints": "never", "axisBorderShow": False, "stacking": {"mode": "none"}}}
        if maximum is not None:
            defaults.update({"min": 0, "max": maximum})
        if decimals is not None:
            defaults["decimals"] = decimals
        refs = [chr(65 + i) for i in range(len(targets))]
        self.panels.append({
            "id": len(self.panels) + 1, "type": "timeseries", "title": title, "datasource": DS, "gridPos": self._at(ROW_A, w, ROW_B), "description": description,
            "targets": [{"refId": ref, "expr": expr, "datasource": DS, "legendFormat": name, "range": True, "instant": False}
                        for ref, (expr, name) in zip(refs, targets)],
            "fieldConfig": {"defaults": defaults, "overrides": [
                {"matcher": {"id": "byFrameRefID", "options": ref}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": PALETTE[i]}}]}
                for i, ref in enumerate(refs)]},
            "options": {"legend": {"showLegend": True, "displayMode": "list", "placement": "bottom", "calcs": []}, "tooltip": {"mode": "multi", "sort": "desc"}}})

    def ranked(self, title, expr, name, unit="short", maximum=None, decimals=None, description=""):
        """The five largest series of `expr` over the whole range, chosen once (MetricsQL topk_avg: by each series' mean
        over the range), one query per rank so each line is one series with its own tone, never two lines for one name."""
        queries = [(f"topk_avg(1, {expr})", name)]
        queries += [(f"(topk_avg({n}, {expr}) unless topk_avg({n - 1}, {expr}))", name) for n in range(2, RANKS + 1)]
        self.chart(title, queries, unit, maximum=maximum, decimals=decimals, description=description)

    def bars(self, title, expr, name, unit="none", steps=None, w=8, maximum=None, description=""):
        """Ranked bars, one per series, named by the legend format. Neutral until a threshold says otherwise."""
        defaults = {"unit": unit, "min": 0, "decimals": 0, "color": {"mode": "thresholds"}, "noValue": "none yet",
                    "thresholds": {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in [(NEUTRAL, None)] + list(steps or [])]}}
        if maximum is not None:
            defaults["max"] = maximum
        self.panels.append({
            "id": len(self.panels) + 1, "type": "bargauge", "title": title, "datasource": DS, "gridPos": self._at(ROW_A, w, ROW_B), "description": description,
            "targets": [{"refId": "A", "expr": expr, "datasource": DS, "legendFormat": name, "instant": True, "range": False}],
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "orientation": "horizontal", "displayMode": "basic", "valueMode": "text",
                        "showUnfilled": True, "namePlacement": "top", "sizing": "auto", "minVizHeight": 16, "maxVizHeight": 36,
                        "text": {"titleSize": 18, "valueSize": 22}}})

    def services(self, title, expr, description=""):
        """Ranked bars of destination ports named by their usual service ("Telnet · 23"): Security Operations' own panel,
        its mapping and transformations as they are (one source), in this page's frame and bar colours."""
        source = json.loads((OUT / "Security" / "security-operations.json").read_text())
        panel = json.loads(json.dumps(next(p for p in source["panels"] if p["title"] == "Targeted services (1 h)")))
        panel.pop("timeFrom", None), panel.pop("hideTimeOverride", None)
        panel["targets"][0]["expr"] = expr
        defaults = panel["fieldConfig"]["defaults"]
        defaults.update({"color": {"mode": "thresholds"}, "thresholds": {"mode": "absolute", "steps": [{"color": NEUTRAL, "value": None}]},
                         "noValue": "none yet"})
        panel["options"]["text"] = {"titleSize": 18, "valueSize": 22}
        panel["options"]["maxVizHeight"] = 36
        panel.update({"id": len(self.panels) + 1, "title": title, "description": description, "gridPos": self._at(ROW_A, 8, ROW_B)})
        self.panels.append(panel)

    def json(self):
        board = super().json()
        board.update({"refresh": "1m", "time": {"from": "now-1h", "to": "now"}, "timepicker": {"hidden": True}, "editable": False})
        return board


UP_DOWN = [{"type": "value", "options": {"1": {"text": "Up", "index": 1}, "0": {"text": "Down", "index": 2}}}]
STATE = lambda low, high: [("green", None), (AMBER, low), ("red", high)]  # noqa: E731
FULL = STATE(80, 90)
BAD_IF_ANY = [("green", None), ("red", 1)]
NODE = 'job="integrations/unix"'
PVE = 'instance=~"pve-.+"'
PVE_NODES = 4  # pve-management, pve-core, pve-lab, pve-compute (AGENTS.md, "Cluster doku-lab"; pve-infra left, #1115)
CPU = f'100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{{NODE},mode="idle"}}[5m])))'
MEMORY = f'100 * (1 - node_memory_MemAvailable_bytes{{{NODE}}} / node_memory_MemTotal_bytes{{{NODE}}})'
PROCESSOR_TEMPERATURE = 'node_hwmon_temp_celsius * on(chip, instance) group_left(chip_name) node_hwmon_chip_names{chip_name=~"coretemp|k10temp"}'
NVME_TEMPERATURE = 'node_hwmon_temp_celsius * on(chip, instance) group_left(chip_name) node_hwmon_chip_names{chip_name="nvme"}'
WEB = 'instance="prometheus.exporter.blackbox.web"'
BLOCKED_IN = 'pfsense:firewall_events:count1m{zone="wan", direction="in", action=~"block|reject"}'
POOL = 'truenas_dataset_used_bytes{job="truenas",dataset!~".+/.+"}'
POOL_FREE = 'truenas_dataset_available_bytes{job="truenas",dataset!~".+/.+"}'
CRITICAL = 'count(ALERTS{alertstate="firing",severity="critical"}) or vector(0)'
NOT_ANSWERING = f"count(probe_success{{{WEB}}} == 0) or vector(0)"
WAN = 'job="pfsense",device="re0"'
# storage-01's exported filesystems: the data disk mounted under /srv (the NFS export of the k3s volumes), no tmpfs or overlay.
SHARED = f'node_filesystem_avail_bytes{{{NODE},instance="storage-01",mountpoint=~"/srv.*",fstype!~"tmpfs|overlay|squashfs|ramfs"}}'
SHARED_SIZE = SHARED.replace("avail", "size")
SHARED_USE = f"100 * (1 - {SHARED} / {SHARED_SIZE})"
# ifSpeed: this switch gives a 1 Gbit/s port in bit/s (1000000000) and a 10 Gbit/s port in Mbit/s (10000, read live), so a
# value of 1000000 or less is Mbit/s and is multiplied; a port reporting 0 (no link) is left out, and so is one reporting the
# 32-bit ceiling 4294967295, whose speed is unknown.
SPEED = ('(((ifSpeed{job="switch"} > 1000000) < 4294967295) or (1000000 * ((ifSpeed{job="switch"} > 0) <= 1000000)))')
CORES = 'scalar(sum(kube_node_status_allocatable{resource="cpu"}))'


def rack_infrastructure():
    b = Rack("rack-infrastructure", "Infrastructure Overview")
    b.tile("Critical alerts", CRITICAL, steps=BAD_IF_ANY)
    b.tile("Proxmox nodes up", f"count(node_uname_info{{{NODE},{PVE}}})", f"suffix: of {PVE_NODES}", [("red", None), (AMBER, PVE_NODES - 1), ("green", PVE_NODES)],
           description="Nodes whose agent answers, of the nodes of the cluster.")
    b.tile("Guests silent", f"count(count_over_time(node_uname_info{{{NODE},instance!~\"pve-.+\"}}[1d])) - count(node_uname_info{{{NODE},instance!~\"pve-.+\"}})",
           steps=[("green", None), ("red", 1)], absent=False, description="Virtual machines and containers seen in the last day whose agent no longer answers.")
    b.tile("Busiest processor", f"max({CPU})", "percent", STATE(70, 90))
    b.tile("Fullest memory", f"max({MEMORY})", "percent", FULL)
    b.tile("Fullest disk", f'max(100 * (1 - node_filesystem_avail_bytes{{{NODE},fstype!=""}} / node_filesystem_size_bytes{{{NODE},fstype!=""}}))',
           "percent", FULL)
    b.ranked("Processor", CPU, "{{instance}}", "percent", maximum=100)
    b.ranked("Memory", MEMORY, "{{instance}}", "percent", maximum=100)
    b.ranked("Processor temperature", f"max by (instance) ({PROCESSOR_TEMPERATURE})", "{{instance}}", "celsius")
    return b


def rack_kubernetes():
    b = Rack("rack-kubernetes", "Kubernetes and Applications")
    b.tile("Nodes not ready", 'count(kube_node_status_condition{condition="Ready",status="true"} == 0) or vector(0)', steps=BAD_IF_ANY)
    b.tile("Pods not running", 'sum(kube_pod_status_phase{phase=~"Pending|Failed|Unknown"}) or vector(0)', steps=BAD_IF_ANY)
    b.tile("Short of replicas", "count(kube_deployment_status_replicas_available < kube_deployment_spec_replicas) or vector(0)", steps=BAD_IF_ANY)
    b.tile("Restarts, 24 h", "sum(increase(kube_pod_container_status_restarts_total[24h]))", steps=STATE(5, 20))
    b.tile("Services not answering", NOT_ANSWERING, steps=BAD_IF_ANY)
    b.tile("Availability, 24 h", f"100 * avg(avg_over_time(probe_success{{{WEB}}}[24h]))", "percent", [("red", None), (AMBER, 99), ("green", 99.9)])
    b.ranked("Processor by namespace", f'clamp_max(sum by (namespace) (rate(container_cpu_usage_seconds_total{{container!=""}}[5m])), {CORES})',
             "{{namespace}}", "suffix: cores", description="Cores in use, never above the cluster's own.")
    b.ranked("Memory by namespace", 'sum by (namespace) (container_memory_working_set_bytes{container!=""})', "{{namespace}}", "bytes")
    b.bars("Slowest answers", f'label_replace(topk(6, probe_duration_seconds{{{WEB}}}), "service", "$1", "job", "integrations/blackbox/(.+)")',
           "{{service}}", "s", [(AMBER, 1), ("red", 3)])
    return b


def rack_network():
    b = Rack("rack-network", "Network")
    b.tile("Internet", 'min(probe_success{job=~"integrations/blackbox/internet-.+"})', steps=[("red", None), ("green", 1)], mappings=UP_DOWN)
    b.tile("Time to reach it", 'max(probe_duration_seconds{job=~"integrations/blackbox/internet-.+"})', "s", [("green", None), (AMBER, 0.15), ("red", 0.5)], decimals=None)
    b.tile("DNS servers answering", 'sum(probe_success{job=~"integrations/blackbox/dns-0."})', "suffix: of 2", [("red", None), (AMBER, 1), ("green", 2)])
    b.tile("Download now", f"rate(node_network_receive_bytes_total{{{WAN}}}[2m]) * 8", "bps")
    b.tile("Upload now", f"rate(node_network_transmit_bytes_total{{{WAN}}}[2m]) * 8", "bps")
    b.tile("Busiest switch port", f'clamp_max(max(100 * 8 * rate(ifInOctets{{job="switch"}}[5m]) / on(ifIndex) {SPEED}), 100)', "percent",
           STATE(60, 85), description="Received on its busiest port, of the port's speed (the switch gives 10 Gbit/s ports in Mbit/s, read as such). A port with no link, or at the 32-bit speed ceiling, is left out.")
    b.chart("Internet traffic", [(f"rate(node_network_receive_bytes_total{{{WAN}}}[2m]) * 8", "Download"),
                                 (f"rate(node_network_transmit_bytes_total{{{WAN}}}[2m]) * 8", "Upload")], "bps")
    b.chart("Round trip", [('1000 * probe_duration_seconds{job="integrations/blackbox/gateway-pfsense"}', "pfSense"),
                           ('1000 * probe_duration_seconds{job="integrations/blackbox/internet-cloudflare"}', "Cloudflare"),
                           ('1000 * probe_duration_seconds{job="integrations/blackbox/internet-quad9"}', "Quad9")], "ms")
    b.bars("Busiest switch ports", f'topk(6, clamp_max(100 * 8 * rate(ifInOctets{{job="switch"}}[5m]) / on(ifIndex) {SPEED}, 100))',
           "port {{ifIndex}}", "percent", [(AMBER, 60), ("red", 85)], maximum=100,
           description="Received, of each port's speed (10 Gbit/s ports are read in Mbit/s as the switch gives them). A port with no link is left out.")
    return b


def rack_storage():
    b = Rack("rack-storage", "Storage and Power")
    b.tile("TrueNAS", 'max(truenas_exporter_up{job="truenas"})', steps=[("red", None), ("green", 1)], mappings=UP_DOWN)
    b.tile("Pools not healthy", 'count(truenas_pool_healthy{job="truenas"} == 0) or vector(0)', steps=BAD_IF_ANY)
    b.tile("Fullest pool", f"max(100 * {POOL} / ({POOL} + {POOL_FREE}))", "percent", FULL)
    b.tile("Shared storage", f"max({SHARED_USE})", "percent", FULL,
           description="The fullest filesystem storage-01 exports to the cluster (its data disk under /srv).")
    b.tile("Hottest NVMe", f"max({NVME_TEMPERATURE})", "celsius", [("green", None), (AMBER, 60), ("red", 75)])
    b.tile("Replication lag", "max(pg_replication_lag_seconds)", "s", [("green", None), (AMBER, 30), ("red", 300)], decimals=None,
           description="The database's streaming replication; it is the only replication with a series.")
    b.bars("Pool space", f'100 * {POOL} / ({POOL} + {POOL_FREE})', "{{dataset}}", "percent", [(AMBER, 80), ("red", 90)], maximum=100)
    b.bars("Shared storage", SHARED_USE, "{{mountpoint}}", "percent", [(AMBER, 80), ("red", 90)], maximum=100,
           description="Each filesystem storage-01 exports to the cluster (the k3s volumes' NFS share).")
    b.ranked("NVMe temperature", f"max by (instance) ({NVME_TEMPERATURE})", "{{instance}}", "celsius")
    return b


def rack_security():
    b = Rack("rack-security", "Security and Operations")
    b.tile("Critical alerts", CRITICAL, steps=BAD_IF_ANY)
    b.tile("Oldest backup", f'max(time() - pbs_snapshot_vm_last_timestamp{{job="pbs",{DAILY_BACKUPS}}})', "s",
           [("green", None), (AMBER, 93600), ("red", 172800)], description="The guest backed up longest ago; none yet while the backup server has no backup.")
    b.tile("Database backup", "time() - max(pgbackrest_backup_last_completed_timestamp_seconds)", "s", [("green", None), (AMBER, 93600), ("red", 172800)])
    b.tile("CI jobs waiting", "sum(last_over_time(homelab_ci_runner_jobs_waiting[10m]))", steps=[("green", None), (AMBER, 1), ("red", 5)],
           description="Jobs queued for a runner: above zero for long, the runners are busy or gone.")
    b.tile("Automation failing", "count(max by (job) (last_over_time(homelab_job_consecutive_failures[1h])) >= 3) or vector(0)", steps=BAD_IF_ANY,
           description="Scheduled jobs (deployments, syncs, publications) that failed their last three runs.")
    b.tile("Blocked inbound per min", f"sum(sum_over_time({BLOCKED_IN}[10m])) / 10 or vector(0)", "none")
    b.chart("Blocked inbound per minute", [(f"sum({BLOCKED_IN})", "Blocked")], "none")
    b.bars("Source countries, 1 h", "sort_desc(topk(6, sum by (src_country) (sum_over_time(pfsense:firewall_blocked_inbound:country:count1m[1h]))))",
           "{{src_country}}")
    b.services("Targeted services, 1 h", "sort_desc(topk(6, sum by (dst_port) (last_over_time(pfsense:firewall_blocked_inbound:port:count1h[3m]))))")
    return b


BOARDS = {"pfsense.json": pfsense, "access-point.json": access_point, "postgresql.json": postgresql, "kubernetes.json": kubernetes, "virtual-machines.json": machines, "service-health.json": services, "ci.json": ci,
          "backups.json": backups, "versions.json": versions, "os-patching.json": os_patching, "accessibility.json": accessibility,
          "observability-platform.json": observability_platform,
          "rack-infrastructure.json": rack_infrastructure, "rack-kubernetes.json": rack_kubernetes, "rack-network.json": rack_network,
          "rack-storage.json": rack_storage, "rack-security.json": rack_security}
# The Grafana folder of every dashboard, hand-made ones included: its subdirectory of services/observability/dashboards
# (the file provider's foldersFromFilesStructure). A dashboard's uid never changes with its folder.
FOLDERS = {"Overview": ["homelab-overview.json"],
           "Network": ["pfsense.json", "switch.json", "access-point.json"],
           "Infrastructure": ["proxmox-hosts.json", "virtual-machines.json", "kubernetes.json", "postgresql.json", "truenas.json", "observability-platform.json"],
           "Applications": ["service-health.json", "accessibility.json"],
           "Engineering": ["ci.json", "versions.json"],
           "Maintenance": ["backups.json", "os-patching.json"],
           "Security": ["security-operations.json", "firewall-analytics.json"],
           "Topology": ["topology-overview.json", "topology-l2.json", "topology-l3.json", "topology-workloads.json",
                        "topology-applications.json"],
           "Rack Display": ["rack-infrastructure.json", "rack-kubernetes.json", "rack-network.json", "rack-storage.json", "rack-security.json",
                         "rack-threat-map.json"]}
FOLDER = {name: folder for folder, names in FOLDERS.items() for name in names}


def main():
    stale = []
    for name, build in BOARDS.items():
        text = json.dumps(build().json(), indent=2) + "\n"
        path = OUT / FOLDER[name] / name
        if "--check" in sys.argv:
            if not path.exists() or path.read_text() != text:
                stale.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            print(f"written: {path.relative_to(OUT.parents[2])} ({len(build().panels)} panels)")
    if stale:
        sys.exit(f"stale dashboards, run scripts/grafana-dashboards.py: {', '.join(stale)}")


if __name__ == "__main__":
    main()
