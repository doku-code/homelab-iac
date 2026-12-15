<?php
/*
 * Runs on pfSense, sent on standard input to /usr/local/bin/php by scripts/suricata-pfsense.py (work package #588).
 * It never decides a value: the driver computes the package sections from services/suricata/suricata.yaml and sends
 * them whole. This side reads the sections, writes the given ones through pfSense's own configuration functions
 * (config_set_path, write_config with a description), and calls the functions the packages' pages call after Save
 * (sync_suricata_package_config, syslogng_resync), the package's rule updater, its start and stop functions.
 * Field mapping and sources: services/suricata/pfsense-fields.yaml. It writes nothing itself outside the five package
 * paths below, never a generated file, and never touches rules, NAT, interfaces, routing or the system log settings.
 * The packages' own functions write more (their cron jobs, their generated files, a pf reload by syslog-ng's resync):
 * the driver's plan names them.
 *
 * Every write: the configuration is read again from /conf/config.xml and must still be the one the plan was made
 * from (hash), a copy of config.xml is taken (mode 0600, exclusive), and the result must still be a passive IDS
 * (ids_violations) before write_config. Nothing here starts a service except the two start operations.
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
const BACKUP_NAME = '/^config-\d{8}T\d{12}Z\.xml$/';
const WRITABLE = array(
	'installedpackages/suricata/config/0',
	'installedpackages/suricata/passlist',
	'installedpackages/suricata/rule',
	'installedpackages/syslogng/config/0',
	'installedpackages/syslogngadvanced/config',
);
const SECTIONS = array('suricata', 'syslogng', 'syslogngadvanced');
const RULE_UPDATE_INTERVALS = array('never_up', '6h_up', '12h_up', '1d_up', '4d_up', '7d_up', '28d_up');

$FINISHED = false;
$WRITTEN = null;  // the copy taken before the last write_config, once that write happened

function sp_finish($result) {
	global $FINISHED, $WRITTEN;
	$FINISHED = true;
	if ($WRITTEN !== null) {
		$result['written'] = $WRITTEN;
	}
	echo "\n" . RESULT . json_encode($result) . "\n";
	exit(empty($result['ok']) ? 1 : 0);
}

function sp_fail($message) {
	global $WRITTEN;
	if ($WRITTEN !== null) {
		$message = "the configuration WAS written (copy " . BACKUP_DIR . "/{$WRITTEN}), then: {$message}";
	}
	sp_finish(array('ok' => false, 'error' => $message));
}

// A fatal error in a package function after write_config still reports that the write happened, and the copy.
register_shutdown_function(function () {
	global $FINISHED, $WRITTEN;
	if ($FINISHED) {
		return;
	}
	$last = error_get_last();
	$why = $last ? "{$last['message']} ({$last['file']}:{$last['line']})" : 'no error recorded';
	$state = ($WRITTEN !== null) ? "the configuration WAS written (copy " . BACKUP_DIR . "/{$WRITTEN}), then the program stopped"
		: 'the program stopped before writing anything';
	echo "\n" . RESULT . json_encode(array('ok' => false, 'written' => $WRITTEN, 'error' => "{$state}: {$why}")) . "\n";
});

function sp_after_write($step) {
	try {
		$step();
	} catch (Throwable $e) {
		sp_fail(get_class($e) . ': ' . $e->getMessage());
	}
}

function packages_present() {
	return file_exists('/usr/local/pkg/suricata/suricata.inc') && file_exists('/usr/local/pkg/syslog-ng.inc');
}

function packages_loaded() {
	foreach (array('/usr/local/pkg/suricata/suricata.inc', '/usr/local/pkg/syslog-ng.inc') as $file) {
		if (!file_exists($file)) {
			sp_fail("{$file} is missing: is the package installed?");
		}
		require_once($file);
	}
}

function sp_sections() {
	$out = array();
	foreach (SECTIONS as $section) {
		$out[$section] = config_get_path("installedpackages/{$section}", array());
	}
	return $out;
}

// Always computed after packages_loaded(), in read_state as in every write, so the two hashes compare like with like.
function state_hash() {
	return hash('sha256', json_encode(sp_sections()));
}

// Read /conf/config.xml again (no cache) and compare with the state the plan was made from: a Save in the web
// interface since the read is never overwritten. Called immediately before config_set_path.
function reread_unchanged($input) {
	config_read_file(false, false);
	if (state_hash() !== $input['hash']) {
		sp_fail('the package configuration changed since it was read: run the plan again');
	}
}

function ids_violations($rules) {
	$found = array();
	foreach ((is_array($rules) ? $rules : array()) as $rule) {
		if (!is_array($rule)) {
			continue;
		}
		$name = 'instance ' . ($rule['interface'] ?? '?') . ' (uuid ' . ($rule['uuid'] ?? '?') . ')';
		foreach (array('blockoffenders', 'blockoffenderskill', 'block_drops_only', 'ips_policy_enable') as $key) {
			if (($rule[$key] ?? '') == 'on') {
				$found[] = "{$name}: {$key}=on";
			}
		}
		if (($rule['ips_mode'] ?? '') == 'ips_mode_inline') {
			$found[] = "{$name}: ips_mode=ips_mode_inline";
		}
		foreach (array('drop_sid_file', 'reject_sid_file', 'modify_sid_file') as $key) {
			if (!in_array((string)($rule[$key] ?? ''), array('', 'none', 'None'), true)) {
				$found[] = "{$name}: {$key}={$rule[$key]}";
			}
		}
	}
	return $found;
}

// The last check before every write_config: the configuration as it would be written is a passive IDS.
function require_ids_only() {
	if ($found = ids_violations(config_get_path('installedpackages/suricata/rule', array()))) {
		sp_fail('refusing to write: Suricata is a passive IDS only, and this would block or drop: ' . implode('; ', $found));
	}
}

// syslog-ng listens on the loopback only (the YAML's lo0): a listener on LAN or WAN is never written.
function require_loopback_only() {
	$interfaces = (string)config_get_path('installedpackages/syslogng/config/0/interfaces', '');
	if ($interfaces !== 'lo0') {
		sp_fail("refusing to write: syslog-ng would listen on '{$interfaces}', only lo0 is approved");
	}
}

function cron_jobs() {
	$jobs = array();
	foreach (config_get_path('cron/item', array()) as $item) {
		if (is_array($item) && strpos($item['command'] ?? '', 'suricata') !== false) {
			$jobs[] = trim("{$item['minute']} {$item['hour']} {$item['mday']} {$item['month']} {$item['wday']} {$item['command']}");
		}
	}
	return $jobs;
}

function read_state($input) {
	if (packages_present()) {
		packages_loaded();
	}
	$state = array('ok' => true, 'sections' => sp_sections(), 'hash' => state_hash());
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
	$state['cron_jobs'] = cron_jobs();
	if (packages_present()) {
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
		$normal = ($text === false) ? '' : trim(preg_replace('/\s+/', ' ', $text));
		foreach ($input['anchors'][$name] ?? array() as $anchor) {
			if ($text === false || strpos($normal, $anchor['anchor']) === false) {
				$state['missing_anchors'][] = $anchor;
			}
		}
	}
	$state['backups'] = array_values(array_filter(array_map('basename', glob(BACKUP_DIR . '/config-*.xml') ?: array()),
		function ($name) { return preg_match(BACKUP_NAME, $name); }));
	sort($state['backups']);
	return $state;
}

function syslogng_check($writes) {
	// What the General and Advanced tabs run before saving: the package's validation, then its syntax test of the
	// whole object list as resync will write it (default objects rebuilt from the new settings).
	$general = $writes['installedpackages/syslogng/config/0'] ?? config_get_path('installedpackages/syslogng/config/0', array());
	$objects = $writes['installedpackages/syslogngadvanced/config'] ?? config_get_path('installedpackages/syslogngadvanced/config', array());
	if (($general['interfaces'] ?? '') !== 'lo0') {
		return array("syslog-ng would listen on '" . ($general['interfaces'] ?? '') . "', only lo0 is approved");
	}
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

// A copy of /conf/config.xml before every write: created exclusively, mode 0600, a name unique to the microsecond.
function take_backup() {
	if (!is_dir(BACKUP_DIR) && !mkdir(BACKUP_DIR, 0700, true)) {
		sp_fail('could not create ' . BACKUP_DIR);
	}
	$content = file_get_contents('/conf/config.xml');
	if ($content === false || $content === '') {
		sp_fail('could not read /conf/config.xml');
	}
	$mask = umask(0077);
	$handle = false;
	for ($try = 0; $try < 20 && $handle === false; $try++) {
		$now = microtime(true);
		$name = 'config-' . gmdate('Ymd\THis', (int)$now) . sprintf('%06d', min(999999, (int)(($now - floor($now)) * 1000000))) . 'Z.xml';
		$handle = @fopen(BACKUP_DIR . "/{$name}", 'x');
		if ($handle === false) {
			usleep(1000);
		}
	}
	umask($mask);
	if ($handle === false) {
		sp_fail('could not create a copy of /conf/config.xml in ' . BACKUP_DIR);
	}
	$complete = (fwrite($handle, $content) === strlen($content));
	fclose($handle);
	chmod(BACKUP_DIR . "/{$name}", 0600);
	if (!$complete) {
		sp_fail("the copy " . BACKUP_DIR . "/{$name} is incomplete; nothing was written");
	}
	return $name;
}

function sp_write($description, $backup) {
	global $WRITTEN;
	require_ids_only();
	write_config($description);
	$WRITTEN = $backup;
}

function op_apply($input) {
	packages_loaded();
	foreach (array_keys($input['writes']) as $path) {
		if (!in_array($path, WRITABLE, true)) {
			sp_fail("refusing to write {$path}: not one of the package paths this program may write");
		}
	}
	$syslog = array_intersect(array_keys($input['writes']), array('installedpackages/syslogng/config/0', 'installedpackages/syslogngadvanced/config'));
	if ($syslog && ($errors = syslogng_check($input['writes']))) {
		sp_fail(implode("\n", $errors));
	}
	reread_unchanged($input);
	$backup = take_backup();
	foreach ($input['writes'] as $path => $value) {
		config_set_path($path, $value);
	}
	if ($syslog) {
		require_loopback_only();
	}
	sp_write($input['description'], $backup);
	sp_after_write(function () use ($input, $syslog) {
		if (array_diff(array_keys($input['writes']), $syslog)) {
			sync_suricata_package_config();
		}
		if ($syslog) {
			syslogng_resync();
		}
	});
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
	sp_fail("no LAN instance with uuid {$uuid}");
}

function op_start_rules($input) {
	packages_loaded();
	if (!in_array($input['interval'], RULE_UPDATE_INTERVALS, true)) {
		sp_fail("{$input['interval']} is not an update interval of the Global Settings page");
	}
	reread_unchanged($input);
	$backup = take_backup();
	// Global Settings saved with the YAML's Update Interval: the sync installs the package's rule-update cron job.
	config_set_path('installedpackages/suricata/config/0/autoruleupdate', $input['interval']);
	sp_write($input['description'], $backup);
	sp_after_write(function () {
		sync_suricata_package_config();
	});
	// What Updates > Update runs (suricata_download_updates.php), in the foreground.
	$output = array();
	exec('/usr/local/bin/php -f /usr/local/pkg/suricata/suricata_check_for_rule_updates.php 2>&1', $output, $rc);
	$log = @file(SURICATA_RULES_UPD_LOGFILE, FILE_IGNORE_NEW_LINES) ?: array();
	$state = read_state($input);
	$state['ok'] = ($rc == 0);
	$state['exit'] = $rc;
	$state['log'] = array_slice($log, -30);
	$state['backup'] = $backup;
	if (!$state['ok']) {
		$state['error'] = "the rule download exited {$rc}";
	}
	return $state;
}

function op_start_suricata($input) {
	global $rebuild_rules;
	packages_loaded();
	reread_unchanged($input);
	$idx = lan_instance($input['uuid']);
	$backup = take_backup();
	// The instance's Enable box saved (suricata_interfaces_edit.php), then the start icon's sequence
	// (suricata_interfaces.php): rebuild the rules and suricata.yaml, then suricata_start().
	config_set_path("installedpackages/suricata/rule/{$idx}/enable", 'on');
	sp_write($input['description'], $backup);
	$cfg = config_get_path("installedpackages/suricata/rule/{$idx}");
	$real = get_real_interface($cfg['interface']);
	$already = ($real != '' && suricata_is_running($cfg['uuid'], $real));
	sp_after_write(function () use ($cfg, $real, $already) {
		global $rebuild_rules;
		$rebuild_rules = true;
		sync_suricata_package_config();
		$rebuild_rules = false;
		if (!$already) {
			suricata_start($cfg, $real);
		}
	});
	for ($i = 0; $i < 60 && !suricata_is_running($cfg['uuid'], $real); $i++) {
		sleep(1);
	}
	$state = read_state($input);
	$state['ok'] = suricata_is_running($cfg['uuid'], $real);
	$state['backup'] = $backup;
	$state['already_running'] = $already;
	if (!$state['ok']) {
		$state['error'] = "Suricata did not start on {$real} within 60 s: read /var/log/suricata/suricata_{$real}{$cfg['uuid']}/suricata.log";
	}
	return $state;
}

function op_start_syslog_ng($input) {
	packages_loaded();
	reread_unchanged($input);
	require_loopback_only();
	$backup = take_backup();
	// The General tab saved with Enable checked: pkg_edit.php stores the form, then calls syslogng_resync(), which
	// starts the service when it is enabled.
	config_set_path('installedpackages/syslogng/config/0/enable', 'on');
	sp_write($input['description'], $backup);
	sp_after_write(function () {
		syslogng_resync();
	});
	$state = read_state($input);
	$state['ok'] = $state['syslogng_running'];
	$state['backup'] = $backup;
	if (!$state['ok']) {
		$state['error'] = 'syslog-ng is not running after the resync: read its log (Status > System Logs > Packages)';
	}
	return $state;
}

function op_rollback($input) {
	packages_loaded();
	$name = $input['backup'];
	if (!preg_match(BACKUP_NAME, $name) || !is_file(BACKUP_DIR . "/{$name}")) {
		sp_fail("no copy {$name} in " . BACKUP_DIR);
	}
	$old = parse_xml_config(BACKUP_DIR . "/{$name}", function_exists('g_get') ? g_get('xml_rootobj') : $GLOBALS['g']['xml_rootobj']);
	if (!is_array($old)) {
		sp_fail("could not parse " . BACKUP_DIR . "/{$name}");
	}
	config_read_file(false, false);
	// Stop: what the stop icon does for each running instance.
	foreach (config_get_path('installedpackages/suricata/rule', array()) as $rule) {
		$real = get_real_interface($rule['interface']);
		if ($real != '' && suricata_is_running($rule['uuid'], $real)) {
			suricata_stop($rule, $real);
		}
	}
	$backup = take_backup();
	foreach (SECTIONS as $section) {
		if (isset($old['installedpackages'][$section])) {
			config_set_path("installedpackages/{$section}", $old['installedpackages'][$section]);
		} else {
			config_del_path("installedpackages/{$section}");
		}
	}
	// A rollback never starts anything, whatever the copy held: every instance disabled, syslog-ng's Enable cleared,
	// the scheduled rule download off.
	foreach (array_keys(config_get_path('installedpackages/suricata/rule', array())) as $idx) {
		config_set_path("installedpackages/suricata/rule/{$idx}/enable", 'off');
	}
	if (is_array(config_get_path('installedpackages/syslogng/config/0'))) {
		config_set_path('installedpackages/syslogng/config/0/enable', '');
	}
	if (is_array(config_get_path('installedpackages/suricata/config/0'))) {
		config_set_path('installedpackages/suricata/config/0/autoruleupdate', 'never_up');
	}
	sp_write($input['description'], $backup);
	sp_after_write(function () {
		sync_suricata_package_config();
		// sync returns before its cron calls when no instance is left (suricata.inc:928): remove the rule-update
		// job with the package's own function, as the sync does for never_up. The log-size job stays (reported).
		if (count(config_get_path('installedpackages/suricata/rule', array())) < 1) {
			suricata_rules_up_install_cron(false);
		}
		syslogng_resync();
	});
	$state = read_state($input);
	$state['restored_from'] = $name;
	$state['backup'] = $backup;
	return $state;
}

if (!is_array($INPUT) || !isset($INPUT['op'])) {
	sp_fail('no input');
}
switch ($INPUT['op']) {
	case 'read':
		sp_finish(read_state($INPUT));
	case 'apply':
		sp_finish(op_apply($INPUT));
	case 'start_rules':
		sp_finish(op_start_rules($INPUT));
	case 'start_suricata':
		sp_finish(op_start_suricata($INPUT));
	case 'start_syslog_ng':
		sp_finish(op_start_syslog_ng($INPUT));
	case 'rollback':
		sp_finish(op_rollback($INPUT));
	default:
		sp_fail("unknown operation {$INPUT['op']}");
}
