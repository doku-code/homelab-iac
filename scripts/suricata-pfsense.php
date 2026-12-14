<?php
/*
 * Runs on pfSense, sent on standard input to /usr/local/bin/php by scripts/suricata-pfsense.py (work package #588).
 * It never decides a value: the driver computes the package sections from services/suricata/suricata.yaml and sends
 * them whole. This side reads the sections, writes the given ones through pfSense's own configuration functions
 * (config_set_path, write_config with a description), and calls the functions the packages' pages call after Save
 * (sync_suricata_package_config, syslogng_resync), the package's rule updater, its start and stop functions.
 * Field mapping and sources: services/suricata/pfsense-fields.yaml. It writes nothing outside the five package paths
 * below, never a generated file, and never touches rules, NAT, interfaces, routing or the system log settings.
 *
 * Input: the driver replaces the INPUT placeholder below with base64 JSON. Output: one line
 * "SURICATA-PFSENSE-RESULT <json>" on standard output (anything else printed by pfSense's functions is ignored).
 */
require_once("config.inc");
require_once("functions.inc");
require_once("util.inc");
require_once("interfaces.inc");
require_once("filter.inc");
require_once("service-utils.inc");
require_once("pkg-utils.inc");
require_once("xmlparse.inc");
global $g, $rebuild_rules;

$INPUT = json_decode(base64_decode('@@INPUT@@'), true);

const RESULT = 'SURICATA-PFSENSE-RESULT ';
const BACKUP_DIR = '/root/suricata-pfsense';
const WRITABLE = array(
	'installedpackages/suricata/config/0',
	'installedpackages/suricata/passlist',
	'installedpackages/suricata/rule',
	'installedpackages/syslogng/config/0',
	'installedpackages/syslogngadvanced/config',
);
const SECTIONS = array('suricata', 'syslogng', 'syslogngadvanced');

function finish($result) {
	echo "\n" . RESULT . json_encode($result) . "\n";
	exit(empty($result['ok']) ? 1 : 0);
}

function fail($message) {
	finish(array('ok' => false, 'error' => $message));
}

function packages_loaded() {
	foreach (array('/usr/local/pkg/suricata/suricata.inc', '/usr/local/pkg/syslog-ng.inc') as $file) {
		if (!file_exists($file)) {
			fail("{$file} is missing: is the package installed?");
		}
		require_once($file);
	}
}

function sections() {
	$out = array();
	foreach (SECTIONS as $section) {
		$out[$section] = config_get_path("installedpackages/{$section}", array());
	}
	return $out;
}

function state_hash() {
	return hash('sha256', json_encode(sections()));
}

function require_unchanged($input) {
	if (state_hash() !== $input['hash']) {
		fail('the package configuration changed since it was read: run the plan again');
	}
}

function normalized($text) {
	return trim(preg_replace('/\s+/', ' ', $text));
}

function read_state($input) {
	$state = array('ok' => true, 'sections' => sections(), 'hash' => state_hash());
	$state['pfsense'] = trim(@file_get_contents('/etc/version'));
	$names = array('pfSense-pkg-suricata', 'pfSense-pkg-syslog-ng', 'suricata', 'syslog-ng');
	$lines = array();
	exec('/usr/sbin/pkg query ' . escapeshellarg('%n %v') . ' ' . implode(' ', array_map('escapeshellarg', $names)) . ' 2>/dev/null', $lines);
	$state['packages'] = array();
	foreach ($lines as $line) {
		$parts = explode(' ', trim($line), 2);
		if (count($parts) == 2) {
			$state['packages'][$parts[0]] = $parts[1];
		}
	}
	$state['config_packages'] = array();
	foreach (config_get_path('installedpackages/package', array()) as $package) {
		if (in_array($package['name'], array('suricata', 'syslog-ng'))) {
			$state['config_packages'][$package['name']] = $package['version'];
		}
	}
	$state['interfaces'] = array('lan' => get_real_interface('lan'));
	$state['instances'] = array();
	$state['et_open_rule_files'] = 0;
	$state['syslogng_running'] = false;
	if (file_exists('/usr/local/pkg/suricata/suricata.inc') && file_exists('/usr/local/pkg/syslog-ng.inc')) {
		packages_loaded();
		foreach (config_get_path('installedpackages/suricata/rule', array()) as $rule) {
			$real = get_real_interface($rule['interface']);
			$state['instances'][] = array('uuid' => $rule['uuid'], 'interface' => $rule['interface'], 'real' => $real,
				'running' => ($real != '' && suricata_is_running($rule['uuid'], $real)));
		}
		$state['et_open_rule_files'] = count(glob(SURICATA_RULES_DIR . ET_OPEN_FILE_PREFIX . '*.rules'));
		$state['syslogng_running'] = (bool)is_service_running('syslog-ng');
	}
	// The mapping's source lines, looked up in the installed files (whitespace collapsed on both sides).
	$state['files'] = array();
	$state['missing_anchors'] = array();
	foreach ($input['files'] as $name => $path) {
		$text = @file_get_contents($path);
		$state['files'][$name] = ($text === false) ? null : hash('sha256', $text);
		$normal = ($text === false) ? '' : normalized($text);
		foreach ($input['anchors'][$name] ?? array() as $anchor) {
			if ($text === false || strpos($normal, $anchor['anchor']) === false) {
				$state['missing_anchors'][] = $anchor;
			}
		}
	}
	$state['backups'] = array_map('basename', glob(BACKUP_DIR . '/config-*.xml') ?: array());
	sort($state['backups']);
	return $state;
}

function syslogng_check($writes) {
	// What the General and Advanced tabs run before saving: the package's validation, then its syntax test of the
	// whole object list as resync will write it (default objects rebuilt from the new settings).
	$general = $writes['installedpackages/syslogng/config/0'] ?? config_get_path('installedpackages/syslogng/config/0', array());
	$objects = $writes['installedpackages/syslogngadvanced/config'] ?? config_get_path('installedpackages/syslogngadvanced/config', array());
	$errors = array();
	$post = $general;
	$post['interfaces'] = explode(',', $general['interfaces']);
	syslogng_validate_general($post, $errors);
	$objects = syslogng_merge_objects($objects, syslogng_build_default_objects($general));
	if ($syntax = syslogng_test_object_syntax($objects)) {
		$errors[] = "syslog-ng syntax test failed: {$syntax}";
	}
	return $errors;
}

function take_backup() {
	if (!is_dir(BACKUP_DIR)) {
		mkdir(BACKUP_DIR, 0700, true);
	}
	$name = 'config-' . gmdate('Ymd\THis\Z') . '.xml';
	$path = BACKUP_DIR . "/{$name}";
	if (!copy('/conf/config.xml', $path) || filesize($path) != filesize('/conf/config.xml')) {
		fail("could not copy /conf/config.xml to {$path}");
	}
	chmod($path, 0600);
	return $name;
}

function op_apply($input) {
	packages_loaded();
	require_unchanged($input);
	foreach (array_keys($input['writes']) as $path) {
		if (!in_array($path, WRITABLE, true)) {
			fail("refusing to write {$path}: not one of the package paths this program may write");
		}
	}
	$syslog = array_intersect(array_keys($input['writes']), array('installedpackages/syslogng/config/0', 'installedpackages/syslogngadvanced/config'));
	if ($syslog && ($errors = syslogng_check($input['writes']))) {
		fail(implode("\n", $errors));
	}
	$backup = take_backup();
	foreach ($input['writes'] as $path => $value) {
		config_set_path($path, $value);
	}
	write_config($input['description']);
	if (array_diff(array_keys($input['writes']), $syslog)) {
		sync_suricata_package_config();
	}
	if ($syslog) {
		syslogng_resync();
	}
	$state = read_state($input);
	$state['backup'] = $backup;
	return $state;
}

function lan_instance($uuid) {
	foreach (config_get_path('installedpackages/suricata/rule', array()) as $idx => $rule) {
		if ($rule['uuid'] == $uuid && $rule['interface'] == 'lan') {
			return $idx;
		}
	}
	fail("no LAN instance with uuid {$uuid}");
}

function op_start_rules($input) {
	packages_loaded();
	// What Updates > Update runs (suricata_download_updates.php), in the foreground.
	$output = array();
	exec('/usr/local/bin/php -f /usr/local/pkg/suricata/suricata_check_for_rule_updates.php 2>&1', $output, $rc);
	$log = @file(SURICATA_RULES_UPD_LOGFILE, FILE_IGNORE_NEW_LINES) ?: array();
	$state = read_state($input);
	$state['ok'] = ($rc == 0);
	$state['exit'] = $rc;
	$state['log'] = array_slice($log, -30);
	return $state;
}

function op_start_suricata($input) {
	global $rebuild_rules;
	packages_loaded();
	require_unchanged($input);
	$idx = lan_instance($input['uuid']);
	// The instance's Enable box saved (suricata_interfaces_edit.php), then the start icon's sequence
	// (suricata_interfaces.php): rebuild the rules and suricata.yaml, then suricata_start().
	config_set_path("installedpackages/suricata/rule/{$idx}/enable", 'on');
	write_config($input['description']);
	$cfg = config_get_path("installedpackages/suricata/rule/{$idx}");
	$real = get_real_interface($cfg['interface']);
	$rebuild_rules = true;
	sync_suricata_package_config();
	$rebuild_rules = false;
	suricata_start($cfg, $real);
	for ($i = 0; $i < 60 && !suricata_is_running($cfg['uuid'], $real); $i++) {
		sleep(1);
	}
	$state = read_state($input);
	$state['ok'] = suricata_is_running($cfg['uuid'], $real);
	if (!$state['ok']) {
		$state['error'] = "Suricata did not start on {$real} within 60 s: read /var/log/suricata/suricata_{$real}{$cfg['uuid']}/suricata.log";
	}
	return $state;
}

function op_start_syslog_ng($input) {
	packages_loaded();
	require_unchanged($input);
	// The General tab saved with Enable checked: pkg_edit.php stores the form, then calls syslogng_resync(), which
	// starts the service when it is enabled.
	config_set_path('installedpackages/syslogng/config/0/enable', 'on');
	write_config($input['description']);
	syslogng_resync();
	$state = read_state($input);
	$state['ok'] = $state['syslogng_running'];
	if (!$state['ok']) {
		$state['error'] = 'syslog-ng is not running after the resync: read its log (Status > System Logs > Packages)';
	}
	return $state;
}

function op_rollback($input) {
	packages_loaded();
	$name = $input['backup'];
	if (!preg_match('/^config-\d{8}T\d{6}Z\.xml$/', $name) || !is_file(BACKUP_DIR . "/{$name}")) {
		fail("no backup {$name} in " . BACKUP_DIR);
	}
	$old = parse_xml_config(BACKUP_DIR . "/{$name}", function_exists('g_get') ? g_get('xml_rootobj') : $GLOBALS['g']['xml_rootobj']);
	if (!is_array($old)) {
		fail("could not parse " . BACKUP_DIR . "/{$name}");
	}
	// Stop: what the stop icon does for each running instance.
	foreach (config_get_path('installedpackages/suricata/rule', array()) as $rule) {
		$real = get_real_interface($rule['interface']);
		if ($real != '' && suricata_is_running($rule['uuid'], $real)) {
			suricata_stop($rule, $real);
		}
	}
	foreach (SECTIONS as $section) {
		if (isset($old['installedpackages'][$section])) {
			config_set_path("installedpackages/{$section}", $old['installedpackages'][$section]);
		} else {
			config_del_path("installedpackages/{$section}");
		}
	}
	write_config($input['description']);
	sync_suricata_package_config();
	syslogng_resync();
	$state = read_state($input);
	$state['restored_from'] = $name;
	return $state;
}

if (!is_array($INPUT) || !isset($INPUT['op'])) {
	fail('no input');
}
switch ($INPUT['op']) {
	case 'read':
		finish(read_state($INPUT));
	case 'apply':
		finish(op_apply($INPUT));
	case 'start_rules':
		finish(op_start_rules($INPUT));
	case 'start_suricata':
		finish(op_start_suricata($INPUT));
	case 'start_syslog_ng':
		finish(op_start_syslog_ng($INPUT));
	case 'rollback':
		finish(op_rollback($INPUT));
	default:
		fail("unknown operation {$INPUT['op']}");
}
