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
 * Every write, in this order: the configuration is read again from /conf/config.xml and must still be the one the
 * plan was made from (hash); the change is set in memory; the result must be a passive IDS (ids_violations) and, for
 * syslog-ng, listen on lo0 only; only then a copy of config.xml is taken (exclusive, mode 0600) and write_config runs.
 * Nothing here starts a service except the two start operations.
 *
 * Input: the driver replaces the INPUT placeholder below with base64 JSON. Output: one line
 * "SURICATA-PFSENSE-RESULT <json>" on standard output (anything else printed by pfSense's functions is ignored).
 * tests/suricata-pfsense.py runs this program under php-cli with stubs for pfSense's functions, replacing the two
 * marked blocks below.
 */
// BEGIN pfSense includes
require_once("config.inc");
require_once("functions.inc");
require_once("util.inc");
require_once("interfaces.inc");
require_once("filter.inc");
require_once("service-utils.inc");
require_once("pkg-utils.inc");
require_once("xmlparse.inc");
// END pfSense includes
global $g, $rebuild_rules;

$INPUT = json_decode(base64_decode('@@INPUT@@'), true);

// BEGIN paths
const BACKUP_DIR = '/root/suricata-pfsense';
const CONFIG_XML = '/conf/config.xml';
const SURICATA_INC = '/usr/local/pkg/suricata/suricata.inc';
const SYSLOGNG_INC = '/usr/local/pkg/syslog-ng.inc';
// END paths
const RESULT = 'SURICATA-PFSENSE-RESULT ';
const JSON_FLAGS = JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR;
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
	echo "\n" . RESULT . json_encode($result, JSON_FLAGS) . "\n";
	exit(empty($result['ok']) ? 1 : 0);
}

function sp_fail($message) {
	global $WRITTEN, $STOPPED;
	if ($WRITTEN !== null) {
		$message = "the configuration WAS written (copy " . BACKUP_DIR . "/{$WRITTEN}), then: {$message}";
	}
	// A rollback stops the running instances before its write (#789, review 1, minor 2): a failure after that says so.
	if (!empty($STOPPED)) {
		$message .= '; Suricata instances stopped before this failure, not started again: ' . implode(', ', $STOPPED);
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
	echo "\n" . RESULT . json_encode(array('ok' => false, 'written' => $WRITTEN, 'error' => "{$state}: {$why}"), JSON_FLAGS) . "\n";
});

function sp_after_write($step) {
	try {
		$step();
	} catch (Throwable $e) {
		sp_fail(get_class($e) . ': ' . $e->getMessage());
	}
}

function packages_present() {
	return file_exists(SURICATA_INC) && file_exists(SYSLOGNG_INC);
}

function packages_loaded() {
	foreach (array(SURICATA_INC, SYSLOGNG_INC) as $file) {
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
	return hash('sha256', (string)json_encode(sp_sections(), JSON_FLAGS));
}

// Read /conf/config.xml again (no cache) and compare with the state the plan was made from: a Save in the web
// interface since the read is never overwritten. config_read_file() replaces the global configuration
// (config.lib.inc:1327 sets the parsed file at the empty path, :1182 and :1195; util.inc:4746 assigns the root).
function reread_unchanged($input) {
	config_read_file(false, false);
	if (state_hash() !== $input['hash']) {
		sp_fail('the package configuration changed since it was read: run the plan again');
	}
}

function rule_list($rules) {
	if (!is_array($rules)) {
		return array();
	}
	return isset($rules['uuid']) ? array($rules) : $rules;
}

function ids_violations($rules) {
	$found = array();
	foreach (rule_list($rules) as $rule) {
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

function backup_names() {
	$names = array_values(array_filter(array_map('basename', glob(BACKUP_DIR . '/config-*.xml') ?: array()),
		function ($name) { return preg_match(BACKUP_NAME, $name); }));
	sort($names);
	return $names;
}

function read_state($input) {
	if (packages_present()) {
		packages_loaded();
	}
	$state = array('ok' => true, 'sections' => sp_sections(), 'hash' => state_hash());
	$state['pfsense'] = trim((string)@file_get_contents('/etc/version'));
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
		foreach (rule_list(config_get_path('installedpackages/suricata/rule', array())) as $rule) {
			$real = get_real_interface($rule['interface']);
			$state['instances'][] = array('uuid' => $rule['uuid'], 'interface' => $rule['interface'], 'real' => $real,
				'enabled' => (($rule['enable'] ?? '') == 'on'), 'running' => ($real != '' && suricata_is_running($rule['uuid'], $real)));
		}
		$state['et_open_rule_files'] = count(glob(SURICATA_RULES_DIR . ET_OPEN_FILE_PREFIX . '*.rules') ?: array());
		$state['syslogng_running'] = (bool)is_service_running('syslog-ng');
	}
	// The mapping's source lines, looked up in the installed files (whitespace collapsed on both sides).
	$state['files'] = array();
	$state['missing_anchors'] = array();
	foreach ($input['files'] ?? array() as $name => $path) {
		$text = @file_get_contents($path);
		$state['files'][$name] = ($text === false) ? null : hash('sha256', $text);
		$normal = ($text === false) ? '' : trim(preg_replace('/\s+/', ' ', $text));
		foreach ($input['anchors'][$name] ?? array() as $anchor) {
			if ($text === false || strpos($normal, $anchor['anchor']) === false) {
				$state['missing_anchors'][] = $anchor;
			}
		}
	}
	$state['backups'] = backup_names();
	$state['backups_bytes'] = array_sum(array_map(function ($name) { return (int)@filesize(BACKUP_DIR . "/{$name}"); }, $state['backups']));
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

// The copies' directory: a real directory, owned by the user running this, closed to everyone else.
function backup_dir_ready() {
	if (!file_exists(BACKUP_DIR) && !mkdir(BACKUP_DIR, 0700, true)) {
		sp_fail('could not create ' . BACKUP_DIR);
	}
	clearstatcache();
	if (is_link(BACKUP_DIR) || !is_dir(BACKUP_DIR)) {
		sp_fail(BACKUP_DIR . ' is not a directory: nothing was written');
	}
	$mode = fileperms(BACKUP_DIR) & 0777;
	if ($mode & 0077) {
		sp_fail(sprintf('%s has mode %o, open to others (chmod 700 it): nothing was written', BACKUP_DIR, $mode));
	}
	if (function_exists('posix_geteuid') && fileowner(BACKUP_DIR) !== posix_geteuid()) {
		sp_fail(BACKUP_DIR . ' belongs to another user: nothing was written');
	}
}

// A copy of /conf/config.xml right before write_config: created exclusively, mode 0600, a name unique to the
// microsecond. config_set_path changes only memory, so the file is still the configuration before this write.
function take_backup() {
	backup_dir_ready();
	$content = file_get_contents(CONFIG_XML);
	if ($content === false || $content === '') {
		sp_fail('could not read ' . CONFIG_XML);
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
		sp_fail('could not create a copy of ' . CONFIG_XML . ' in ' . BACKUP_DIR);
	}
	$complete = (fwrite($handle, $content) === strlen($content));
	fclose($handle);
	chmod(BACKUP_DIR . "/{$name}", 0600);
	if (!$complete) {
		sp_fail("the copy " . BACKUP_DIR . "/{$name} is incomplete; nothing was written");
	}
	return $name;
}

// The one place that writes: the guard, then the copy, then write_config. Returns the copy's name.
function sp_write($description) {
	global $WRITTEN;
	require_ids_only();
	$backup = take_backup();
	write_config($description);
	$WRITTEN = $backup;
	return $backup;
}

function op_apply($input) {
	packages_loaded();
	foreach (array_keys($input['writes']) as $path) {
		if (!in_array($path, WRITABLE, true)) {
			sp_fail("refusing to write {$path}: not one of the package paths this program may write");
		}
	}
	$syslog = array_values(array_intersect(array_keys($input['writes']), array('installedpackages/syslogng/config/0', 'installedpackages/syslogngadvanced/config')));
	if ($syslog && ($errors = syslogng_check($input['writes']))) {
		sp_fail(implode("\n", $errors));
	}
	reread_unchanged($input);
	foreach ($input['writes'] as $path => $value) {
		config_set_path($path, $value);
	}
	if ($syslog) {
		require_loopback_only();
	}
	$backup = sp_write($input['description']);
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
	foreach (rule_list(config_get_path('installedpackages/suricata/rule', array())) as $idx => $rule) {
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
	// Global Settings saved with the YAML's Update Interval: the sync installs the package's rule-update cron job.
	config_set_path('installedpackages/suricata/config/0/autoruleupdate', $input['interval']);
	$backup = sp_write($input['description']);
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
	packages_loaded();
	reread_unchanged($input);
	$idx = lan_instance($input['uuid']);
	// The instance's Enable box saved (suricata_interfaces_edit.php), then the start icon's sequence
	// (suricata_interfaces.php): rebuild the rules and suricata.yaml, then suricata_start().
	config_set_path("installedpackages/suricata/rule/{$idx}/enable", 'on');
	$backup = sp_write($input['description']);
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
	// The General tab saved with Enable checked: pkg_edit.php stores the form, then calls syslogng_resync(), which
	// starts the service when it is enabled.
	config_set_path('installedpackages/syslogng/config/0/enable', 'on');
	$backup = sp_write($input['description']);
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

// The three package sections a rollback to this copy writes: the copy's, with every instance disabled, syslog-ng's
// Enable cleared and the scheduled rule download off, whatever the copy held. A rollback never starts anything.
function rollback_target($name) {
	if (!is_string($name) || !preg_match(BACKUP_NAME, $name) || !is_file(BACKUP_DIR . "/{$name}")) {
		sp_fail("no copy {$name} in " . BACKUP_DIR);
	}
	$old = parse_xml_config(BACKUP_DIR . "/{$name}", function_exists('g_get') ? g_get('xml_rootobj') : $GLOBALS['g']['xml_rootobj']);
	if (!is_array($old)) {
		sp_fail("could not parse " . BACKUP_DIR . "/{$name}");
	}
	$target = array();
	foreach (SECTIONS as $section) {
		$target[$section] = $old['installedpackages'][$section] ?? null;
	}
	if (is_array($target['suricata']) && isset($target['suricata']['rule'])) {
		$rules = rule_list($target['suricata']['rule']);
		foreach (array_keys($rules) as $idx) {
			if (is_array($rules[$idx])) {
				$rules[$idx]['enable'] = 'off';
			}
		}
		$target['suricata']['rule'] = $rules;
	}
	if (is_array($target['syslogng']['config'][0] ?? null)) {
		$target['syslogng']['config'][0]['enable'] = '';
	}
	if (is_array($target['suricata']['config'][0] ?? null)) {
		$target['suricata']['config'][0]['autoruleupdate'] = 'never_up';
	}
	return $target;
}

// What a rollback would write, read only: the driver shows it redacted, with a digest the rollback must be given.
// With no copy named, the oldest: the configuration before this program's first write.
function op_rollback_preview($input) {
	packages_loaded();
	$backups = backup_names();
	$name = $input['backup'] ?? ($backups[0] ?? null);
	if ($name === null) {
		sp_fail('no copy taken by this program in ' . BACKUP_DIR);
	}
	$target = rollback_target($name);
	return array('ok' => true, 'backup' => $name, 'backups' => $backups, 'sections' => sp_sections(),
		'target' => $target, 'hash' => state_hash(), 'violations' => ids_violations($target['suricata']['rule'] ?? array()));
}

function op_rollback($input) {
	packages_loaded();
	$target = rollback_target($input['backup']);
	if ($found = ids_violations($target['suricata']['rule'] ?? array())) {
		sp_fail('refusing to roll back to a copy that blocks or drops: ' . implode('; ', $found));
	}
	reread_unchanged($input);
	// The copies' directory checked before anything is stopped: a refusal there stops nothing (#789, review 1, minor 2).
	backup_dir_ready();
	// Stop: what the stop icon does for each running instance; each one named in a later failure (sp_fail).
	global $STOPPED;
	foreach (rule_list(config_get_path('installedpackages/suricata/rule', array())) as $rule) {
		$real = get_real_interface($rule['interface']);
		if ($real != '' && suricata_is_running($rule['uuid'], $real)) {
			suricata_stop($rule, $real);
			$STOPPED[] = "{$rule['uuid']} ({$real})";
		}
	}
	foreach (SECTIONS as $section) {
		if ($target[$section] !== null) {
			config_set_path("installedpackages/{$section}", $target[$section]);
		} else {
			config_del_path("installedpackages/{$section}");
		}
	}
	$backup = sp_write($input['description']);
	sp_after_write(function () {
		sync_suricata_package_config();
		// sync returns before its cron calls when no instance is left (suricata.inc:928): remove the rule-update
		// job with the package's own function, as the sync does for never_up. The log-size job stays (reported).
		if (count(rule_list(config_get_path('installedpackages/suricata/rule', array()))) < 1) {
			suricata_rules_up_install_cron(false);
		}
		syslogng_resync();
	});
	$state = read_state($input);
	$state['restored_from'] = $input['backup'];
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
	case 'rollback_preview':
		sp_finish(op_rollback_preview($INPUT));
	case 'rollback':
		sp_finish(op_rollback($INPUT));
	default:
		sp_fail("unknown operation {$INPUT['op']}");
}
