<?php
// Remote Buttons: the owner's side. FPP serves these at /api/plugin/fpp-remote-buttons/<endpoint>,
// inside its own web interface (reached exactly as FPP's own pages are). The pages guests open are
// a separate service (remote_buttons/serve.py) that only runs once the owner turns it on.
//
// Every reply is JSON with "ok". Secrets (link tokens, PIN hashes, Pushover keys) are made and kept
// here, in plugindata/, mode 0600; settings are checked by the same Python code the guest pages use.

function getEndpointsfppremotebuttons() {
    $eps = array(
        array('GET', 'state', 'fppremotebuttonsState'),
        // Not 'settings': FPP reserves /api/plugin/<repo>/settings/<name> and matches it first.
        array('POST', 'save', 'fppremotebuttonsSaveSettings'),
        array('POST', 'link-reset', 'fppremotebuttonsResetLink'),
        array('POST', 'pin', 'fppremotebuttonsSetPin'),
        array('POST', 'pushover', 'fppremotebuttonsSetPushover'),
        array('POST', 'pushover-test', 'fppremotebuttonsTestPushover'),
        array('POST', 'trigger', 'fppremotebuttonsTrigger'),
        array('POST', 'clip-volume', 'fppremotebuttonsClipVolume'),
        array('GET', 'bass', 'fppremotebuttonsBassStatus'),
        array('GET', 'now', 'fppremotebuttonsNow'),
        array('POST', 'bass-test', 'fppremotebuttonsBassTest'),
        array('POST', 'service', 'fppremotebuttonsSetService'),
        array('GET', 'activity', 'fppremotebuttonsActivity'),
        array('POST', 'activity-clear', 'fppremotebuttonsClearActivity'),
        array('POST', 'qr', 'fppremotebuttonsQr'),
        array('POST', 'dismiss', 'fppremotebuttonsDismiss'),
        array('POST', 'export', 'fppremotebuttonsExport'),
        array('POST', 'import', 'fppremotebuttonsImport'),
        array('GET', 'remote', 'fppremotebuttonsRemote'),
        array('POST', 'remote', 'fppremotebuttonsRemoteAction'),
        array('POST', 'restore', 'fppremotebuttonsRestore'),
    );
    $result = array();
    foreach ($eps as $ep) {
        // Every change goes through fppremotebuttonsPost, which checks the request came from the
        // plugin's own page before calling the endpoint's function.
        $callback = $ep[0] === 'GET' ? $ep[2] : 'fppremotebuttonsPost';
        array_push($result, array('method' => $ep[0], 'endpoint' => $ep[1], 'callback' => $callback));
    }
    return $result;
}

// Blocks cross-site request forgery: a web page elsewhere, opened by someone on the home network,
// can make their browser send a plain POST here, but it can't add a custom header without the
// browser first asking FPP (a CORS preflight), which FPP never allows. The plugin's page sends it.
define('FPPREMOTEBUTTONS_HEADER', 'X-Remote-Buttons');

function fppremotebuttonsPost() {
    $name = basename((string)parse_url(isset($_SERVER['REQUEST_URI']) ? $_SERVER['REQUEST_URI'] : '', PHP_URL_PATH));
    $eps = array(
        'save' => 'fppremotebuttonsSaveSettings', 'link-reset' => 'fppremotebuttonsResetLink',
        'pin' => 'fppremotebuttonsSetPin', 'pushover' => 'fppremotebuttonsSetPushover',
        'pushover-test' => 'fppremotebuttonsTestPushover', 'trigger' => 'fppremotebuttonsTrigger',
        'clip-volume' => 'fppremotebuttonsClipVolume',
        'bass-test' => 'fppremotebuttonsBassTest',
        'service' => 'fppremotebuttonsSetService', 'activity-clear' => 'fppremotebuttonsClearActivity',
        'qr' => 'fppremotebuttonsQr', 'dismiss' => 'fppremotebuttonsDismiss',
        'export' => 'fppremotebuttonsExport', 'import' => 'fppremotebuttonsImport',
        'remote' => 'fppremotebuttonsRemoteAction', 'restore' => 'fppremotebuttonsRestore',
    );
    if (!isset($eps[$name])) {
        http_response_code(404);
        return json(array('ok' => false, 'error' => 'Not found.'));
    }
    // Fetch Metadata: browsers say where a request came from, and pages can't change it. Only our own
    // page (same-origin) may change settings; "same-site" would include other ports on this host.
    // Requests without it (curl, older browsers) still need the header below.
    $from = isset($_SERVER['HTTP_SEC_FETCH_SITE']) ? $_SERVER['HTTP_SEC_FETCH_SITE'] : '';
    if ($from !== '' && $from !== 'same-origin' && $from !== 'none') {
        http_response_code(403);
        return json(array('ok' => false, 'error' => 'Refused: this request came from another site.'));
    }
    $key = 'HTTP_' . strtoupper(str_replace('-', '_', FPPREMOTEBUTTONS_HEADER));
    if (!isset($_SERVER[$key]) || $_SERVER[$key] !== '1') {
        http_response_code(403);
        return json(array('ok' => false, 'error' => 'Refused: this request did not come from the Remote Buttons page.'));
    }
    return call_user_func($eps[$name]);
}

define('FPPREMOTEBUTTONS_REPO', 'fpp-remote-buttons');

function fppremotebuttonsPath($name) {
    global $settings;
    $data = $settings['mediaDirectory'] . '/plugindata/' . FPPREMOTEBUTTONS_REPO;
    switch ($name) {
        case 'data': return $data;
        case 'plugin': return $settings['pluginDirectory'] . '/' . FPPREMOTEBUTTONS_REPO;
        case 'log': return $settings['logDirectory'] . '/plugin-' . FPPREMOTEBUTTONS_REPO . '.log';
        default: return $data . '/' . $name;
    }
}

function fppremotebuttonsLog($message) {
    // Never pass names, tokens or keys here (FPP plugin guidelines 1.3).
    @file_put_contents(fppremotebuttonsPath('log'), date('Y-m-d H:i:s') . " page: $message\n", FILE_APPEND | LOCK_EX);
}

function fppremotebuttonsReply($data) {
    return json($data);
}

function fppremotebuttonsBody() {
    $body = json_decode(file_get_contents('php://input'), true);
    return is_array($body) ? $body : array();
}

function fppremotebuttonsRead($name, $default) {
    $raw = @file_get_contents(fppremotebuttonsPath($name));
    $data = $raw === false ? null : json_decode($raw, true);
    return is_array($data) ? $data : $default;
}

// Writes text to a file in the data folder, private to fpp, replacing it in one step.
function fppremotebuttonsWriteRaw($name, $text) {
    $path = fppremotebuttonsPath($name);
    $tmp = $path . '.tmp';
    $old = umask(0077);
    $ok = file_put_contents($tmp, $text, LOCK_EX) !== false && chmod($tmp, 0600) && rename($tmp, $path);
    umask($old);
    return $ok;
}

function fppremotebuttonsWrite($name, $data) {
    // Write a temporary file and rename it, so the guest service never reads half a file.
    $path = fppremotebuttonsPath($name);
    $tmp = $path . '.tmp';
    $json = json_encode($data, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    $old = umask(0077);
    $ok = file_put_contents($tmp, $json . "\n", LOCK_EX) !== false && chmod($tmp, 0600) && rename($tmp, $path);
    umask($old);
    return $ok;
}

function fppremotebuttonsTool($command, $input, $module = 'remote_buttons.tool', $args = array()) {
    // Array form: no shell, and the input (which may hold secrets) goes on stdin, never the command line.
    $python = defined('FPPREMOTEBUTTONS_PYTHON') ? FPPREMOTEBUTTONS_PYTHON : '/usr/bin/python3';   // tests override
    $proc = proc_open(array_merge(array($python, '-m', $module, $command), $args),
                      array(0 => array('pipe', 'r'), 1 => array('pipe', 'w'), 2 => array('pipe', 'w')),
                      $pipes, fppremotebuttonsPath('plugin'));
    if (!is_resource($proc)) {
        return null;
    }
    fwrite($pipes[0], $input);
    fclose($pipes[0]);
    $out = stream_get_contents($pipes[1]);
    $err = stream_get_contents($pipes[2]);
    fclose($pipes[1]);
    fclose($pipes[2]);
    if (proc_close($proc) !== 0 && $err !== '') {
        fppremotebuttonsLog("tool $command failed: " . substr(trim($err), -300));
    }
    return $out;
}

function fppremotebuttonsToken() {
    return rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
}

function fppremotebuttonsHashPin($pin) {
    // Same format as remote_buttons/pins.py: pbkdf2_sha256$rounds$salt$hash
    $salt = bin2hex(random_bytes(16));
    $rounds = 100000;
    return 'pbkdf2_sha256$' . $rounds . '$' . $salt . '$' . hash_pbkdf2('sha256', $pin, hex2bin($salt), $rounds, 64);
}

function fppremotebuttonsSetting($key, $default) {
    $value = ReadSettingFromFile($key, FPPREMOTEBUTTONS_REPO);
    return ($value === false || $value === null || $value === '') ? $default : $value;
}

// Whether alert keys are saved, and only their last 4 characters, so the owner can tell which.
function fppremotebuttonsPushoverSummary($secrets) {
    $keys = isset($secrets['pushover']) ? $secrets['pushover'] : array();
    if (empty($keys['user_key']) || empty($keys['api_token'])) {
        return false;
    }
    return array('user' => substr($keys['user_key'], -4), 'token' => substr($keys['api_token'], -4));
}

// GET state: everything the settings page shows.
function fppremotebuttonsState() {
    return fppremotebuttonsReply(fppremotebuttonsStateData());
}

// A fingerprint of the settings as saved. The settings page sends back the one it loaded, so a page
// opened before someone else saved (another tab, another person, an import) can't silently undo
// their changes with its older copy.
function fppremotebuttonsSettingsRev() {
    $raw = @file_get_contents(fppremotebuttonsPath('settings.json'));
    return $raw === false ? '' : sha1($raw);
}

function fppremotebuttonsStateData() {
    $settings = fppremotebuttonsRead('settings.json', null);
    $secrets = fppremotebuttonsRead('secrets.json', array());
    $tokens = isset($secrets['tokens']) ? $secrets['tokens'] : array();
    $pins = isset($secrets['pins']) ? $secrets['pins'] : array();
    $links = array();
    if ($settings && isset($settings['links'])) {
        foreach ($settings['links'] as $link) {
            $link['token'] = isset($tokens[$link['id']]) ? $tokens[$link['id']] : '';
            array_push($links, $link);
        }
    }
    $hasPin = array();
    foreach ($pins as $profile => $hash) {
        $hasPin[$profile] = true;
    }
    $active = trim((string)shell_exec('systemctl is-active fpp-remote-buttons.service 2>/dev/null'));
    $breaker = fppremotebuttonsRead('breaker.json', array());
    return array(
        'ok' => $settings !== null,
        'error' => $settings === null ? 'The settings file is missing or unreadable. Reinstall the plugin.' : null,
        'settings' => $settings,
        'rev' => fppremotebuttonsSettingsRev(),
        'links' => $links,
        'pins' => (object)$hasPin,
        'pushover' => fppremotebuttonsPushoverSummary($secrets),
        'enabled' => fppremotebuttonsSetting('RemoteButtonsEnabled', '0') === '1',
        'port' => intval(fppremotebuttonsSetting('RemoteButtonsPort', '8098')),
        'running' => $active === 'active',
        // The button page runs only while FPP does (its unit is part of fppd.service).
        'fppd' => trim((string)shell_exec('systemctl is-active fppd.service 2>/dev/null')) === 'active',
        // FPP's mode: the plugin is for the show's player. In Remote mode announcements play, but it can't
        // see them start, and pause and stop don't apply (the player runs the show).
        'fpp_mode' => isset($GLOBALS['settings']['fppMode']) ? (string)$GLOBALS['settings']['fppMode'] : 'player',
        'dismissed' => (object)fppremotebuttonsRead('ui.json', array()),
        // After a Reinstall or an FPP OS upgrade: waiting for "Turn back on" (scripts/apply.sh).
        'restore_pending' => file_exists(fppremotebuttonsPath('restore-pending')),
        // Cheap facts about remote access, so the page can pick its first tab without waiting
        // seconds for the full remote status (GET remote).
        'access' => fppremotebuttonsAccessMode(),
        'tripped' => !empty($breaker['tripped']),
    );
}

// The way in the owner chose ("home", "tailscale", "cloudflare" or "portforward"), from FPP's
// settings alone; before the first choice, whatever was turned on (as the page's accessMode does).
function fppremotebuttonsAccessMode() {
    $access = fppremotebuttonsSetting('RemoteButtonsAccess', '');
    if (in_array($access, array('home', 'tailscale', 'cloudflare', 'portforward'), true)) {
        return $access;
    }
    if (fppremotebuttonsSetting('RemoteButtonsCloudflare', '') === '1') {
        return 'cloudflare';
    }
    return fppremotebuttonsSetting('RemoteButtonsFunnel', '') === '1' ? 'tailscale' : 'home';
}

// POST dismiss {what}: hides one of the settings page's info boxes for good. Kept in ui.json, a
// file nothing watches, so it never wakes the apply service. Uninstall removes it with the rest.
// POST restore: "Turn back on" after a Reinstall or an FPP OS upgrade. apply.sh (root) then starts
// what the owner had on, reinstalling Tailscale (same identity) or cloudflared if the plugin had.
function fppremotebuttonsRestore() {
    @unlink(fppremotebuttonsPath('restore-pending'));
    WriteSettingToFile('RemoteButtonsRestore', (string)time(), FPPREMOTEBUTTONS_REPO);
    fppremotebuttonsLog('turned back on after a reinstall');
    return fppremotebuttonsState();
}

function fppremotebuttonsDismiss() {
    $body = fppremotebuttonsBody();
    $what = isset($body['what']) ? $body['what'] : '';
    if (!in_array($what, array('examples', 'profiles'), true)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Unknown box.'));
    }
    $ui = fppremotebuttonsRead('ui.json', array());
    $ui[$what] = true;
    return fppremotebuttonsReply(array('ok' => fppremotebuttonsWrite('ui.json', $ui)));
}

// POST save {settings}: buttons, profiles, links (without tokens), title, notice, hours.
function fppremotebuttonsSaveSettings() {
    $body = fppremotebuttonsBody();
    $new = isset($body['settings']) && is_array($body['settings']) ? $body['settings'] : null;
    if ($new === null) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'No settings were sent.'));
    }
    // One save at a time (the lock is released when this function returns), and never over settings
    // saved since this page loaded them. A save without "rev" (a script) isn't checked.
    $lock = @fopen(fppremotebuttonsPath('settings.lock'), 'c');
    if ($lock) {
        flock($lock, LOCK_EX);
    }
    if (isset($body['rev']) && (string)$body['rev'] !== fppremotebuttonsSettingsRev()) {
        return fppremotebuttonsReply(array('ok' => false, 'conflict' => true, 'error' =>
            'Not saved: these settings were changed somewhere else (another tab, another person, or an import) '
            . 'after this page loaded them. Reload the page to see them, then make your change again.'));
    }
    $secrets = fppremotebuttonsRead('secrets.json', array());
    $tokens = isset($secrets['tokens']) ? $secrets['tokens'] : array();
    $pins = isset($secrets['pins']) ? $secrets['pins'] : array();

    // Tokens and PINs are never taken from the browser: new links get a new token here.
    $keepTokens = array();
    $links = isset($new['links']) && is_array($new['links']) ? $new['links'] : array();
    foreach ($links as $i => $link) {
        unset($links[$i]['token']);
        $id = isset($link['id']) ? (string)$link['id'] : '';
        $keepTokens[$id] = isset($tokens[$id]) ? $tokens[$id] : fppremotebuttonsToken();
    }
    $new['links'] = array_values($links);
    $keepPins = array();
    $profiles = isset($new['profiles']) && is_array($new['profiles']) ? $new['profiles'] : array();
    foreach ($profiles as $i => $profile) {
        unset($profiles[$i]['pin']);
        $id = isset($profile['id']) ? (string)$profile['id'] : '';
        if (isset($pins[$id])) {
            $keepPins[$id] = $pins[$id];
        }
    }
    $new['profiles'] = array_values($profiles);
    $secrets['tokens'] = (object)$keepTokens;
    $secrets['pins'] = (object)$keepPins;
    $error = fppremotebuttonsStore($new, $secrets);
    if ($error !== null) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => $error));
    }
    fppremotebuttonsLog('settings saved');
    return fppremotebuttonsState();
}

// Checks settings with the guest pages' own code, then writes them. Returns null, or why not.
function fppremotebuttonsStore($new, $secrets) {
    $check = json_decode((string)fppremotebuttonsTool('validate', json_encode(array('settings' => $new, 'secrets' => $secrets))), true);
    if (!is_array($check)) {
        return 'Could not check the settings. See the plugin log.';
    }
    if (!$check['ok']) {
        return $check['error'];
    }
    // Secrets first, so a new link's token exists before the guest service sees the link.
    if (!fppremotebuttonsWrite('secrets.json', $secrets) || !fppremotebuttonsWrite('settings.json', $new)) {
        return 'Could not save. Check that the plugin is installed correctly.';
    }
    fppremotebuttonsPausePlaylists($new);
    return null;
}

// Export and import: the plugin's own backup, because FPP's settings backup only takes
// config/plugin.<repo> and never plugindata/. By default the file holds no secrets: buttons,
// profiles, people (names and profiles) and page settings. With private=true it also holds
// people's link codes, PIN hashes, Pushover keys, and the Cloudflare tunnel and DNS tokens.
define('FPPREMOTEBUTTONS_EXPORT', 'fpp-remote-buttons-export');

// POST export {private}: the file's contents, for the browser to download.
function fppremotebuttonsExport() {
    $body = fppremotebuttonsBody();
    $private = !empty($body['private']);
    $settings = fppremotebuttonsRead('settings.json', null);
    if ($settings === null) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'The settings file is missing or unreadable.'));
    }
    $file = array('format' => FPPREMOTEBUTTONS_EXPORT, 'version' => 1, 'exported' => date('c'),
                  'private' => $private, 'settings' => $settings);
    if ($private) {
        $secrets = fppremotebuttonsRead('secrets.json', array());
        $keep = array();
        foreach (array('tokens', 'pins', 'pushover') as $k) {
            if (!empty($secrets[$k])) {
                $keep[$k] = $secrets[$k];
            }
        }
        $file['secrets'] = (object)$keep;
        $remote = array();
        $env = @file_get_contents(fppremotebuttonsPath('cloudflare/token.env'));
        if ($env && preg_match('/^TUNNEL_TOKEN=(\S+)$/m', $env, $m)) {
            $remote['cloudflare_token'] = $m[1];
        }
        $dns = fppremotebuttonsRead('portforward/dns.json', null);
        if (is_array($dns)) {
            $remote['dns'] = $dns;
        }
        $file['remote'] = (object)$remote;
    }
    fppremotebuttonsLog($private ? 'settings exported, with private keys and links' : 'settings exported');
    $name = 'remote-buttons-' . preg_replace('/[^A-Za-z0-9-]/', '', (string)gethostname()) . '-' . date('Y-m-d') .
            ($private ? '-PRIVATE' : '') . '.json';
    return fppremotebuttonsReply(array('ok' => true, 'file' => $file, 'name' => $name));
}

// POST import {file}: replaces buttons, profiles, people and page settings with the file's.
// Private items come from the file when it has them; otherwise what this player has for the same
// person or profile is kept (so importing onto the same player keeps links working), and anyone
// else gets a new link. Remote access is never turned on by an import.
function fppremotebuttonsImport() {
    $body = fppremotebuttonsBody();
    $file = isset($body['file']) && is_array($body['file']) ? $body['file'] : null;
    if ($file === null || !isset($file['format']) || $file['format'] !== FPPREMOTEBUTTONS_EXPORT) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'That isn\'t a Remote Buttons export file.'));
    }
    if (!isset($file['version']) || intval($file['version']) !== 1) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'That file is from a newer version of Remote Buttons. Update the plugin first.'));
    }
    $new = isset($file['settings']) && is_array($file['settings']) ? $file['settings'] : null;
    if ($new === null) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'The file has no settings in it.'));
    }
    $from = isset($file['secrets']) && is_array($file['secrets']) ? $file['secrets'] : array();
    $secrets = fppremotebuttonsRead('secrets.json', array());
    $tokens = isset($secrets['tokens']) ? $secrets['tokens'] : array();
    $pins = isset($secrets['pins']) ? $secrets['pins'] : array();
    $summary = array('people' => 0, 'kept' => 0, 'new' => 0, 'pins' => 0, 'pushover' => false,
                     'cloudflare' => false, 'dns' => false);

    $keepTokens = array();
    $links = isset($new['links']) && is_array($new['links']) ? $new['links'] : array();
    foreach ($links as $i => $link) {
        unset($links[$i]['token']);
        $id = isset($link['id']) ? (string)$link['id'] : '';
        $mine = isset($from['tokens'][$id]) ? (string)$from['tokens'][$id] : '';
        if (preg_match('/^[A-Za-z0-9_-]{32,100}$/', $mine)) {
            $keepTokens[$id] = $mine;
            $summary['kept']++;
        } else if (isset($tokens[$id])) {
            $keepTokens[$id] = $tokens[$id];
            $summary['kept']++;
        } else {
            $keepTokens[$id] = fppremotebuttonsToken();
            $summary['new']++;
        }
        $summary['people']++;
    }
    $new['links'] = array_values($links);
    $keepPins = array();
    $profiles = isset($new['profiles']) && is_array($new['profiles']) ? $new['profiles'] : array();
    foreach ($profiles as $i => $profile) {
        unset($profiles[$i]['pin']);
        $id = isset($profile['id']) ? (string)$profile['id'] : '';
        $hash = isset($from['pins'][$id]) ? (string)$from['pins'][$id] : '';
        if (preg_match('/^pbkdf2_sha256\$[0-9]{4,7}\$[0-9a-f]{32}\$[0-9a-f]{64}$/', $hash)) {
            $keepPins[$id] = $hash;
        } else if (isset($pins[$id])) {
            $keepPins[$id] = $pins[$id];
        }
    }
    $summary['pins'] = count($keepPins);
    $new['profiles'] = array_values($profiles);
    $secrets['tokens'] = (object)$keepTokens;
    $secrets['pins'] = (object)$keepPins;
    $po = isset($from['pushover']) && is_array($from['pushover']) ? $from['pushover'] : null;
    if ($po && isset($po['user_key'], $po['api_token']) && preg_match('/^[A-Za-z0-9]{20,40}$/', (string)$po['user_key'])
            && preg_match('/^[A-Za-z0-9]{20,40}$/', (string)$po['api_token'])) {
        $secrets['pushover'] = array('user_key' => (string)$po['user_key'], 'api_token' => (string)$po['api_token']);
        $summary['pushover'] = true;
    }

    $error = fppremotebuttonsStore($new, $secrets);
    if ($error !== null) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Nothing was imported: ' . $error));
    }

    // Remote access tokens: saved for the steps on the Remote access tab, never turned on here.
    $remote = isset($file['remote']) && is_array($file['remote']) ? $file['remote'] : array();
    $token = isset($remote['cloudflare_token']) ? fppremotebuttonsCloudflareToken($remote['cloudflare_token']) : null;
    if ($token !== null) {
        if (!is_dir(fppremotebuttonsPath('cloudflare'))) {
            @mkdir(fppremotebuttonsPath('cloudflare'), 0700, true);
        }
        $summary['cloudflare'] = fppremotebuttonsWriteRaw('cloudflare/token.env', "TUNNEL_TOKEN=$token\n");
        WriteSettingToFile('RemoteButtonsCloudflareToken', (string)time(), FPPREMOTEBUTTONS_REPO);
    }
    if (isset($remote['dns']) && is_array($remote['dns']) && fppremotebuttonsPortForwardDns($remote['dns']) === null) {
        $summary['dns'] = true;
        WriteSettingToFile('RemoteButtonsPFSetup', (string)time(), FPPREMOTEBUTTONS_REPO);
    }

    // Audio the buttons play that isn't on this player yet: the owner copies it into Music.
    global $settings;
    $missing = array();
    $walk = function ($node) use (&$walk, &$missing, $settings) {
        foreach ((array)$node as $k => $v) {
            if ($k === 'file' && is_string($v) && $v !== '' && strpos($v, '..') === false
                    && !is_file($settings['mediaDirectory'] . '/music/' . $v)) {
                $missing[$v] = true;
            } else if (is_array($v)) {
                $walk($v);
            }
        }
    };
    $walk(isset($new['buttons']) ? $new['buttons'] : array());
    $summary['missing_audio'] = array_keys($missing);
    fppremotebuttonsLog('settings imported: ' . $summary['people'] . ' people, ' . $summary['new'] . ' new links');
    $state = fppremotebuttonsStateData();
    $state['imported'] = $summary;
    return fppremotebuttonsReply($state);
}

// FPP's own HTTP API on this player (FPP plugin guidelines 3.4: FPP's data only through its API).
// Returns array(HTTP status, decoded JSON or null); status 0 if FPP didn't answer.
function fppremotebuttonsFpp($method, $path, $body = null) {
    $base = defined('FPPREMOTEBUTTONS_FPP_URL') ? FPPREMOTEBUTTONS_FPP_URL : 'http://127.0.0.1';   // tests override
    $http = array('method' => $method, 'timeout' => 10, 'ignore_errors' => true);
    if ($body !== null) {
        $http['header'] = "Content-Type: application/json\r\n";
        $http['content'] = json_encode($body);
    }
    $reply = @file_get_contents($base . $path, false, stream_context_create(array('http' => $http)));
    $status = 0;
    // PHP 8.4 added http_get_last_response_headers(); 8.5 deprecates the old variable by name, so
    // the fallback reads it without naming it (FPP plugin review, fpp-data #307).
    if (function_exists('http_get_last_response_headers')) {
        $headers = http_get_last_response_headers() ?: array();
    } else {
        $vars = get_defined_vars();
        $headers = isset($vars['http' . '_response_header']) ? $vars['http' . '_response_header'] : array();
    }
    foreach ($headers as $h) {
        if (preg_match('#^HTTP/\S+ (\d{3})#', $h, $m)) { $status = intval($m[1]); }
    }
    return array($status, $reply === false ? null : json_decode($reply, true));
}

// Pause buttons insert a dark playlist of N minutes. Make the ones this plugin names
// (fpp-remote-buttons_Pause_<minutes>; remote_buttons/migrate.py renames older ones) when missing, through FPP's playlist API; the owner's own
// playlists are never touched.
function fppremotebuttonsPausePlaylists($new) {
    foreach ((isset($new['buttons']) ? $new['buttons'] : array()) as $b) {
        $a = isset($b['action']) ? $b['action'] : array();
        if (!isset($a['type'], $a['playlist'], $a['minutes']) || $a['type'] !== 'pause') {
            continue;
        }
        $minutes = intval($a['minutes']);
        if ($a['playlist'] !== 'fpp-remote-buttons_Pause_' . $minutes || $minutes < 1 || $minutes > 720) {
            continue;
        }
        $name = rawurlencode($a['playlist']);
        list($code) = fppremotebuttonsFpp('GET', '/api/playlist/' . $name);
        if ($code !== 404) {
            continue;           // there already, or FPP didn't answer (tried again on the next save)
        }
        $seconds = $minutes * 60;
        $playlist = array(
            'name' => $a['playlist'], 'version' => 4, 'repeat' => 0, 'loopCount' => 0,
            'desc' => "Remote Buttons: $minutes dark minutes", 'random' => 0,
            'leadIn' => array(), 'leadOut' => array(),
            'mainPlaylist' => array(array('type' => 'pause', 'enabled' => 1, 'playOnce' => 0, 'duration' => $seconds)),
            'playlistInfo' => array('total_duration' => $seconds, 'total_items' => 1),
        );
        list($code) = fppremotebuttonsFpp('POST', '/api/playlist/' . $name, $playlist);
        fppremotebuttonsLog($code === 200 ? "created playlist {$a['playlist']}" : "could not create playlist {$a['playlist']} (HTTP $code)");
    }
}

// POST link-reset {id}: a new link for one person. The old one stops working.
function fppremotebuttonsResetLink() {
    $body = fppremotebuttonsBody();
    $id = isset($body['id']) ? (string)$body['id'] : '';
    $secrets = fppremotebuttonsRead('secrets.json', array());
    if ($id === '' || !isset($secrets['tokens'][$id])) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Save the person first.'));
    }
    $secrets['tokens'][$id] = fppremotebuttonsToken();
    if (!fppremotebuttonsWrite('secrets.json', $secrets)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Could not save.'));
    }
    fppremotebuttonsLog('a link was replaced');
    return fppremotebuttonsState();
}

// POST pin {profile, pin}: set a 4-digit PIN, or clear it with an empty pin.
function fppremotebuttonsSetPin() {
    $body = fppremotebuttonsBody();
    $profile = isset($body['profile']) ? (string)$body['profile'] : '';
    $pin = isset($body['pin']) ? (string)$body['pin'] : '';
    $settings = fppremotebuttonsRead('settings.json', array());
    $known = false;
    foreach ((isset($settings['profiles']) ? $settings['profiles'] : array()) as $p) {
        $known = $known || (isset($p['id']) && $p['id'] === $profile);
    }
    if (!$known) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Save the profile first.'));
    }
    if ($pin !== '' && !preg_match('/^[0-9]{4}$/', $pin)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'A PIN is 4 digits.'));
    }
    $secrets = fppremotebuttonsRead('secrets.json', array());
    $pins = isset($secrets['pins']) ? $secrets['pins'] : array();
    if ($pin === '') {
        unset($pins[$profile]);
    } else {
        $pins[$profile] = fppremotebuttonsHashPin($pin);
    }
    $secrets['pins'] = (object)$pins;
    if (!fppremotebuttonsWrite('secrets.json', $secrets)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Could not save.'));
    }
    fppremotebuttonsLog($pin === '' ? 'a PIN was removed' : 'a PIN was set');
    return fppremotebuttonsState();
}

// POST pushover {user_key, api_token} or {clear: true}
function fppremotebuttonsSetPushover() {
    $body = fppremotebuttonsBody();
    $secrets = fppremotebuttonsRead('secrets.json', array());
    if (!empty($body['clear'])) {
        unset($secrets['pushover']);
    } else {
        $user = trim(isset($body['user_key']) ? (string)$body['user_key'] : '');
        $token = trim(isset($body['api_token']) ? (string)$body['api_token'] : '');
        if (!preg_match('/^[A-Za-z0-9]{20,40}$/', $user) || !preg_match('/^[A-Za-z0-9]{20,40}$/', $token)) {
            return fppremotebuttonsReply(array('ok' => false, 'error' => 'Those don\'t look like Pushover keys (letters and numbers, about 30 long).'));
        }
        $secrets['pushover'] = array('user_key' => $user, 'api_token' => $token);
    }
    if (!fppremotebuttonsWrite('secrets.json', $secrets)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Could not save.'));
    }
    fppremotebuttonsLog(!empty($body['clear']) ? 'alerts turned off' : 'alert keys saved');
    return fppremotebuttonsState();
}

// POST pushover-test: sends one test alert with the saved keys.
function fppremotebuttonsTestPushover() {
    $secrets = fppremotebuttonsRead('secrets.json', array());
    $keys = isset($secrets['pushover']) ? $secrets['pushover'] : array();
    $result = json_decode((string)fppremotebuttonsTool('test-alert', json_encode((object)$keys)), true);
    return fppremotebuttonsReply(is_array($result) ? $result : array('ok' => false, 'error' => 'Could not send. See the plugin log.'));
}

// POST trigger {id}: the owner's test press from the Buttons tab. The button page's own service
// runs it, exactly as a person's press would (its hours, wait and caps aside), and logs it as
// "Owner (test)". The service only accepts it from this player, with the key it writes at start.
function fppremotebuttonsTrigger() {
    $body = fppremotebuttonsBody();
    $id = isset($body['id']) ? (string)$body['id'] : '';
    if (!preg_match('/^[A-Za-z0-9_-]{1,64}$/', $id)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Unknown button.'));
    }
    $off = array('ok' => false, 'error' => 'Remote Buttons is off. Turn it on (Status tab) to test buttons.');
    if (fppremotebuttonsSetting('RemoteButtonsEnabled', '0') !== '1') {
        return fppremotebuttonsReply($off);
    }
    $key = @file_get_contents(fppremotebuttonsPath('data') . '/owner.key');
    if ($key === false || trim($key) === '') {
        return fppremotebuttonsReply($off);
    }
    $port = intval(fppremotebuttonsSetting('RemoteButtonsPort', '8098'));
    // From the button editor: an announcement at the volume slider's level, before it is saved.
    $send = '{}';
    if (isset($body['volume']) && is_int($body['volume']) && $body['volume'] >= 0 && $body['volume'] <= 100) {
        $send = json_encode(array('volume' => $body['volume']));
    }
    $ctx = stream_context_create(array('http' => array(
        'method' => 'POST', 'timeout' => 60, 'ignore_errors' => true, 'content' => $send,
        'header' => "X-Remote-Buttons-Owner: " . trim($key) . "\r\nContent-Type: application/json\r\n" .
                    "Content-Length: " . strlen($send) . "\r\n")));
    $reply = @file_get_contents('http://127.0.0.1:' . $port . '/rb-owner/trigger/' . rawurlencode($id), false, $ctx);
    $result = $reply === false ? null : json_decode($reply, true);
    if (!is_array($result) || !isset($result['message'])) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'The button page didn\'t answer. It may still be starting; try again in a moment.'));
    }
    fppremotebuttonsLog('owner tested button ' . $id . ': ' . (isset($result['result']) ? $result['result'] : 'error'));
    return fppremotebuttonsReply(array('ok' => !empty($result['ok']), 'message' => $result['message'],
                                       'error' => empty($result['ok']) ? $result['message'] : null));
}

// GET bass: whether FPP's EQ is set up for bass reduction (remote_buttons/bass.py readiness), for the
// button editor, the setup guide and the Status checklist. Read through FPP's API by the Python tool.
function fppremotebuttonsBassStatus() {
    $settings = fppremotebuttonsRead('settings.json', array());
    $fpp = isset($settings['fpp']) && is_array($settings['fpp']) ? $settings['fpp'] : array('url' => 'http://127.0.0.1');
    $out = fppremotebuttonsTool('bass-status', json_encode(array('fpp' => $fpp)));
    $result = $out === null ? null : json_decode($out, true);
    if (!is_array($result)) {
        $result = array('ok' => true, 'ready' => false, 'steps' => (object)array(), 'cards' => array(),
                        'reason' => 'Couldn\'t check FPP\'s audio settings.', 'strengths' => (object)array());
    }
    return fppremotebuttonsReply($result);
}

// GET now: what the Buttons tab's buttons should show right now, as on the phone, from the running
// button page: {bass, resume} (see /rb-owner/now in web.py); both null when it's off.
function fppremotebuttonsNow() {
    $none = array('ok' => true, 'bass' => null, 'resume' => null);
    if (fppremotebuttonsSetting('RemoteButtonsEnabled', '0') !== '1') {
        return fppremotebuttonsReply($none);
    }
    $key = @file_get_contents(fppremotebuttonsPath('data') . '/owner.key');
    if ($key === false || trim($key) === '') {
        return fppremotebuttonsReply($none);
    }
    $ctx = stream_context_create(array('http' => array(
        'method' => 'GET', 'timeout' => 5, 'ignore_errors' => true,
        'header' => "X-Remote-Buttons-Owner: " . trim($key) . "\r\n")));
    $port = intval(fppremotebuttonsSetting('RemoteButtonsPort', '8098'));
    $reply = @file_get_contents('http://127.0.0.1:' . $port . '/rb-owner/now', false, $ctx);
    $result = $reply === false ? null : json_decode($reply, true);
    if (!is_array($result)) {
        return fppremotebuttonsReply($none);
    }
    return fppremotebuttonsReply(array('ok' => true,
        'bass' => isset($result['bass']) && is_array($result['bass']) ? $result['bass'] : null,
        'resume' => isset($result['resume']) && is_array($result['resume']) ? $result['resume'] : null));
}

// POST bass-test {strength}: the button editor's Test, through the running button page, which turns the
// bass down for a few seconds and then back to normal by itself. {restore: true}: the Buttons tab's
// "Restore normal bass", which ends whatever reduction is on.
function fppremotebuttonsBassTest() {
    $body = fppremotebuttonsBody();
    $restore = !empty($body['restore']);
    $strength = isset($body['strength']) ? (string)$body['strength'] : '';
    if (!$restore && !in_array($strength, array('light', 'medium', 'strong'), true)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Choose a strength.'));
    }
    $off = array('ok' => false, 'error' => 'Remote Buttons is off. Turn it on (Status tab) to test.');
    if (fppremotebuttonsSetting('RemoteButtonsEnabled', '0') !== '1') {
        return fppremotebuttonsReply($off);
    }
    $key = @file_get_contents(fppremotebuttonsPath('data') . '/owner.key');
    if ($key === false || trim($key) === '') {
        return fppremotebuttonsReply($off);
    }
    $send = json_encode($restore ? array('restore' => true) : array('strength' => $strength));
    $ctx = stream_context_create(array('http' => array(
        'method' => 'POST', 'timeout' => 20, 'ignore_errors' => true, 'content' => $send,
        'header' => "X-Remote-Buttons-Owner: " . trim($key) . "\r\nContent-Type: application/json\r\n" .
                    "Content-Length: " . strlen($send) . "\r\n")));
    $port = intval(fppremotebuttonsSetting('RemoteButtonsPort', '8098'));
    $reply = @file_get_contents('http://127.0.0.1:' . $port . '/rb-owner/bass', false, $ctx);
    $result = $reply === false ? null : json_decode($reply, true);
    if (!is_array($result) || !isset($result['message'])) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'The button page didn\'t answer. It may still be starting; try again in a moment.'));
    }
    return fppremotebuttonsReply(array('ok' => !empty($result['ok']), 'message' => $result['message'],
                                       'error' => empty($result['ok']) ? $result['message'] : null));
}

// POST clip-volume {volume}: the button editor's volume slider, moved while its test plays. Changes
// the playing announcement's level (slot 2, where the plugin plays them) at once. Only while slot 2
// is playing: FPP would otherwise keep the level for that slot's next stream.
define('FPPREMOTEBUTTONS_CLIP_SLOT', 2);
function fppremotebuttonsClipVolume() {
    $body = fppremotebuttonsBody();
    $volume = isset($body['volume']) ? $body['volume'] : null;
    if (!is_int($volume) || $volume < 0 || $volume > 100) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'The volume is a number from 0 to 100.'));
    }
    list($code, $status) = fppremotebuttonsFpp('GET', '/api/fppd/status');
    $playing = false;
    if ($code === 200 && is_array($status) && isset($status['streamSlots']) && is_array($status['streamSlots'])) {
        foreach ($status['streamSlots'] as $slot) {
            if (is_array($slot) && isset($slot['slot'], $slot['status']) && intval($slot['slot']) === FPPREMOTEBUTTONS_CLIP_SLOT
                    && $slot['status'] === 'playing') {
                $playing = true;
            }
        }
    }
    if (!$playing) {
        return fppremotebuttonsReply(array('ok' => true, 'live' => false));
    }
    list($code) = fppremotebuttonsFpp('POST', '/api/command', array('command' => 'Set Slot Volume',
        'args' => array((string)FPPREMOTEBUTTONS_CLIP_SLOT, (string)$volume)));
    return fppremotebuttonsReply(array('ok' => $code === 200, 'live' => $code === 200));
}

// POST service {enabled, port}: turns the button page on or off. A watcher applies it as root.
function fppremotebuttonsSetService() {
    $body = fppremotebuttonsBody();
    $port = isset($body['port']) ? intval($body['port']) : 8098;
    if ($port <= 1024 || $port > 65535) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'The port is a number from 1025 to 65535.'));
    }
    if ($port == 4200 || ($port >= 32320 && $port <= 32329)) {   // FPP's web terminal and fppd (apply.sh refuses them too)
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'That port belongs to FPP. Choose another, such as 8098.'));
    }
    WriteSettingToFile('RemoteButtonsPort', (string)$port, FPPREMOTEBUTTONS_REPO);
    WriteSettingToFile('RemoteButtonsEnabled', empty($body['enabled']) ? '0' : '1', FPPREMOTEBUTTONS_REPO);
    fppremotebuttonsLog('button page turned ' . (empty($body['enabled']) ? 'off' : 'on'));
    sleep(2);   // give the watcher a moment, so the reply shows the new state
    return fppremotebuttonsState();
}

// GET activity: the press log, newest first.
function fppremotebuttonsActivity() {
    $lines = @file(fppremotebuttonsPath('audit.log'), FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
    $entries = array();
    foreach (array_reverse($lines ? array_slice($lines, -500) : array()) as $line) {
        $entry = json_decode($line, true);
        if (is_array($entry)) {
            array_push($entries, $entry);
        }
    }
    return fppremotebuttonsReply(array('ok' => true, 'entries' => $entries));
}

// POST activity-clear: deletes the whole press log.
function fppremotebuttonsClearActivity() {
    $path = fppremotebuttonsPath('audit.log');
    $ok = !file_exists($path) || file_put_contents($path, '', LOCK_EX) !== false;
    fppremotebuttonsLog('press log deleted');
    return fppremotebuttonsReply(array('ok' => $ok));
}

// POST qr {text}: a QR code (SVG) for a link.
function fppremotebuttonsQr() {
    $body = fppremotebuttonsBody();
    $text = isset($body['text']) ? (string)$body['text'] : '';
    if ($text === '' || strlen($text) > 500) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Nothing to encode.'));
    }
    $svg = fppremotebuttonsTool('qr', $text);
    return fppremotebuttonsReply(array('ok' => strpos((string)$svg, '<svg') !== false, 'svg' => $svg));
}
// GET remote: Tailscale's state for the Remote access tab (read as fpp; nothing is changed).
function fppremotebuttonsRemote() {
    $port = intval(fppremotebuttonsSetting('RemoteButtonsPort', '8098'));
    $outside = fppremotebuttonsPfPort();
    $data = fppremotebuttonsPath('data');
    // The three ways in, checked in one Python process: Python's start-up was most of the time, and a
    // single-core player can't run three at once (review item 23).
    $all = json_decode((string)fppremotebuttonsTool('status', '', 'remote_buttons.remotestatus',
                                                   array($data, (string)$port, (string)$outside)), true);
    $outs = array();
    foreach (array('ts', 'cf', 'pf') as $k) {
        $outs[$k] = (is_array($all) && isset($all[$k])) ? json_encode($all[$k]) : null;
    }
    $status = json_decode((string)$outs['ts'], true);
    if (!is_array($status)) {
        return fppremotebuttonsReply(array('ok' => false, 'error' => 'Could not read Tailscale\'s state. See the plugin log.'));
    }
    $status['ok'] = true;
    $cf = json_decode((string)$outs['cf'], true);
    $status['cloudflare'] = is_array($cf) ? $cf : array('installed' => false, 'error' => 'Could not read the Cloudflare tunnel\'s state. See the plugin log.');
    $pf = json_decode((string)$outs['pf'], true);
    $status['portforward'] = is_array($pf) ? $pf : array('configured' => false, 'error' => 'Could not read the port forwarding state. See the plugin log.');
    $status['portforward']['port'] = $outside;
    // After the owner changes the port: until the new one is reached from the internet, the page says
    // to change the router rule (and that everyone's link changed).
    $changed = fppremotebuttonsRead('portforward/port-changed.json', null);
    $status['portforward']['port_changed'] = is_array($changed) ? $changed : null;
    $status['portforward']['lan_ip'] = fppremotebuttonsLanIp();
    $status['want'] = array(
        'install' => fppremotebuttonsSetting('RemoteButtonsTailscaleInstall', '0') !== '0',
        'funnel' => fppremotebuttonsSetting('RemoteButtonsFunnel', '') === '1',
        'cf_install' => fppremotebuttonsSetting('RemoteButtonsCloudflareInstall', '0') !== '0',
        'cloudflare' => fppremotebuttonsSetting('RemoteButtonsCloudflare', '') === '1',
        'portforward' => fppremotebuttonsSetting('RemoteButtonsPF', '') === '1',
        // The way in chosen on the Remote access tab: "home", "tailscale", "cloudflare" or "portforward" ("" before the first choice).
        'access' => fppremotebuttonsSetting('RemoteButtonsAccess', ''),
        // Review item 26: "closed" = the button page answers only the tunnel (with Tailscale or Cloudflare chosen).
        'home' => fppremotebuttonsSetting('RemoteButtonsHomeNetwork', 'open') === 'closed' ? 'closed' : 'open',
    );
    return fppremotebuttonsReply($status);
}

// A Cloudflare tunnel token from what the owner pasted: the token alone, or Cloudflare's whole
// "cloudflared service install <token>" command. It is base64 JSON with an account (a), tunnel id (t)
// and secret (s). Returns the token, or null if there isn't a valid one.
function fppremotebuttonsCloudflareToken($text) {
    if (!preg_match('/eyJ[A-Za-z0-9+\/_=-]{40,}/', (string)$text, $m) || strlen($m[0]) > 4000) {
        return null;
    }
    $raw = $m[0];
    foreach (array($raw, strtr($raw, '-_', '+/')) as $b64) {
        $info = json_decode((string)base64_decode($b64 . str_repeat('=', (4 - strlen($b64) % 4) % 4), true), true);
        if (is_array($info) && !empty($info['a']) && !empty($info['t']) && !empty($info['s'])
                && is_string($info['t']) && preg_match('/^[0-9a-f-]{36}$/i', $info['t'])) {
            return $raw;
        }
    }
    return null;
}

// POST remote {action}: asks the root watcher (scripts/apply.sh) to install Tailscale or
// cloudflared, start a Tailscale login, turn the plugin's Funnel entry or Cloudflare tunnel on or
// off, or records the chosen way in. Only these values, nothing else. One way in at a time:
// choosing one turns the other's public address off, so links have one address.
// This player's address on the home network, for the router's port forwarding rule.
function fppremotebuttonsLanIp() {
    $ip = isset($_SERVER['SERVER_ADDR']) ? $_SERVER['SERVER_ADDR'] : '';
    if (filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) && !preg_match('/^127\./', $ip)) {
        return $ip;
    }
    foreach (preg_split('/\s+/', trim((string)@shell_exec('hostname -I 2>/dev/null'))) as $candidate) {
        if (filter_var($candidate, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) && !preg_match('/^(127|169\.254|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\./', $candidate)) {
            return $candidate;
        }
    }
    return null;
}

// Port forwarding uses one port, outside on the router and inside on this player (the router rule
// forwards it to the same number). Setups from before it could be changed keep 8443
// (scripts/fpp_install.sh saves it for them); a new setup gets a random one (fppremotebuttonsPfNewPort).
function fppremotebuttonsPfPort() {
    $port = intval(fppremotebuttonsSetting('RemoteButtonsPFPort', '8443'));
    return ($port > 1024 && $port <= 65535) ? $port : 8443;
}
// TCP ports something on this player already listens on.
function fppremotebuttonsPortsInUse() {
    $ports = array();
    foreach (explode("\n", (string)shell_exec('ss -Hltn 2>/dev/null')) as $line) {
        $cols = preg_split('/\s+/', trim($line));
        if (count($cols) >= 4 && preg_match('/:(\d+)$/', $cols[3], $m)) {
            $ports[intval($m[1])] = true;
        }
    }
    return $ports;
}
// Why a port can't be the port forwarding port, or null. $current: the port in use now (ours).
function fppremotebuttonsPfPortProblem($port, $current) {
    if ($port < 1025 || $port > 65535) {
        return 'Choose a port from 1025 to 65535.';
    }
    if ($port === intval(fppremotebuttonsSetting('RemoteButtonsPort', '8098'))) {
        return 'That is the button page\'s home network port. Choose another.';
    }
    if ($port >= 32320 && $port <= 32330) {
        return 'FPP uses ports 32320 to 32330. Choose another.';
    }
    $inUse = fppremotebuttonsPortsInUse();
    if ($port !== $current && isset($inUse[$port])) {
        return "Something on this player already uses port $port. Choose another.";
    }
    return null;
}
// A random free port for a new setup: 8443 is the first port scanners try for HTTPS after 443.
function fppremotebuttonsPfNewPort() {
    for ($i = 0; $i < 50; $i++) {
        $port = random_int(20000, 60000);
        if (fppremotebuttonsPfPortProblem($port, 0) === null) {
            return $port;
        }
    }
    return 8443;
}

// Port forwarding's name and token, from the settings page. DuckDNS: the subdomain (a full
// "x.duckdns.org" is accepted) and the account token. Cloudflare: the full hostname and an API token.
function fppremotebuttonsPortForwardDns($body) {
    $provider = isset($body['provider']) ? (string)$body['provider'] : '';
    $name = strtolower(trim(isset($body['name']) ? (string)$body['name'] : ''));
    $token = trim(isset($body['token']) ? (string)$body['token'] : '');
    if ($provider === 'duckdns') {
        $name = preg_replace('/\.duckdns\.org\.?$/', '', preg_replace('#^https?://#', '', $name));
        if (!preg_match('/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/', $name)) {
            return 'Enter your DuckDNS subdomain, e.g. myshow (for myshow.duckdns.org).';
        }
        if (!preg_match('/^[0-9a-f-]{36}$/', $token)) {
            return 'Paste the token shown at the top of duckdns.org after you sign in.';
        }
    } else if ($provider === 'cloudflare') {
        $name = rtrim(preg_replace('#^https?://#', '', $name), '/.');
        if (!preg_match('/^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/', $name)) {
            return 'Enter the full name for the button page, e.g. lights.example.com.';
        }
        if (!preg_match('/^[A-Za-z0-9_-]{30,100}$/', $token)) {
            return 'Paste the Cloudflare API token (made from the "Edit zone DNS" template).';
        }
    } else {
        return 'Choose DuckDNS or Cloudflare.';
    }
    // DuckDNS can't say who set a name's address, and the plugin clears it whenever the port is
    // closed. A name that already points somewhere, and that this player hasn't used, may serve
    // something else (a camera, Home Assistant): the owner confirms first.
    if ($provider === 'duckdns' && empty($body['confirmed'])) {
        $used = false;
        foreach (array('portforward/dns.json', 'portforward/dns.live') as $f) {
            $old = fppremotebuttonsRead($f, null);
            if (is_array($old) && ($old['provider'] ?? '') === 'duckdns' && ($old['name'] ?? '') === $name) {
                $used = true;
            }
        }
        $host = $name . '.duckdns.org';
        $test = getenv('REMOTE_BUTTONS_TEST_DNS');      // tests: the address the name "has" ('' for none)
        if ($used) {
            $found = array();
        } else if ($test !== false) {
            $found = $test === '' ? array() : array(array('ip' => $test));
        } else {
            $found = @dns_get_record($host, DNS_A);
        }
        if (is_array($found) && count($found) > 0) {
            return array('confirm' => "$host already points at an address (" . $found[0]['ip'] . "). If anything else uses this " .
                "name, like a camera or Home Assistant, it stops working whenever the port is closed, because Remote Buttons then " .
                "clears the name. Use it for Remote Buttons anyway?");
        }
    }
    $dir = fppremotebuttonsPath('portforward');
    if (!is_dir($dir)) {
        @mkdir($dir, 0700, true);
    }
    $json = json_encode(array('provider' => $provider, 'name' => $name, 'token' => $token), JSON_UNESCAPED_SLASHES);
    return fppremotebuttonsWriteRaw('portforward/dns.json', $json . "\n") ? null : 'Could not save. See the plugin log.';
}

function fppremotebuttonsRemoteAction() {
    $body = fppremotebuttonsBody();
    $action = isset($body['action']) ? (string)$body['action'] : '';
    switch ($action) {
        case 'install':
            WriteSettingToFile('RemoteButtonsTailscaleInstall', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'connect':
            WriteSettingToFile('RemoteButtonsTailscaleConnect', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'ts-disconnect':
            WriteSettingToFile('RemoteButtonsTailscaleDisconnect', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'ts-use-buttons':   // a Tailscale the plugin installed: connected only while Remote Buttons needs it
            WriteSettingToFile('RemoteButtonsTailscaleUse', 'buttons', FPPREMOTEBUTTONS_REPO);
            break;
        case 'ts-use-remote':    // ...or also used to reach this player: always left connected
            WriteSettingToFile('RemoteButtonsTailscaleUse', 'remote', FPPREMOTEBUTTONS_REPO);
            break;
        case 'ts-fpp-block':
            WriteSettingToFile('RemoteButtonsTailnetFPP', 'block', FPPREMOTEBUTTONS_REPO);
            break;
        case 'ts-fpp-allow':
            WriteSettingToFile('RemoteButtonsTailnetFPP', 'allow', FPPREMOTEBUTTONS_REPO);
            break;
        case 'funnel-on':
            // The owner's click also resets the safety switch, including a "stay off" second trip.
            fppremotebuttonsWrite('breaker.json', array('tripped' => false, 'trips' => array()));
            WriteSettingToFile('RemoteButtonsFunnel', '1', FPPREMOTEBUTTONS_REPO);
            break;
        case 'funnel-off':
            WriteSettingToFile('RemoteButtonsFunnel', '0', FPPREMOTEBUTTONS_REPO);
            break;
        case 'pf-retest':        // Test again: forget the last visit from the internet, so the test page answers
            @unlink(fppremotebuttonsPath('data') . '/portforward/last-visit');
            break;
        case 'home-close':       // only takes effect with a tunnel chosen (apply.sh and serve.py check)
            WriteSettingToFile('RemoteButtonsHomeNetwork', 'closed', FPPREMOTEBUTTONS_REPO);
            break;
        case 'home-open':
            WriteSettingToFile('RemoteButtonsHomeNetwork', 'open', FPPREMOTEBUTTONS_REPO);
            break;
        case 'use-home':
            // Home network only: turn the public address off. Tailscale and cloudflared stay installed (and signed in).
            WriteSettingToFile('RemoteButtonsAccess', 'home', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsFunnel', '0', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsCloudflare', '0', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsPF', '0', FPPREMOTEBUTTONS_REPO);
            break;
        case 'use-tailscale':
            // Only shows the Tailscale steps; nothing is installed or published until those buttons are clicked.
            WriteSettingToFile('RemoteButtonsAccess', 'tailscale', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsCloudflare', '0', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsPF', '0', FPPREMOTEBUTTONS_REPO);
            break;
        case 'use-cloudflare':
            WriteSettingToFile('RemoteButtonsAccess', 'cloudflare', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsFunnel', '0', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsPF', '0', FPPREMOTEBUTTONS_REPO);
            break;
        case 'use-portforward':
            WriteSettingToFile('RemoteButtonsAccess', 'portforward', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsFunnel', '0', FPPREMOTEBUTTONS_REPO);
            WriteSettingToFile('RemoteButtonsCloudflare', '0', FPPREMOTEBUTTONS_REPO);
            break;
        case 'pf-dns':
            $error = fppremotebuttonsPortForwardDns($body);
            if (is_array($error)) {          // the page asks the owner, then sends it again with confirmed
                return fppremotebuttonsReply(array('ok' => false, 'confirm' => $error['confirm']));
            }
            if ($error !== null) {
                return fppremotebuttonsReply(array('ok' => false, 'error' => $error));
            }
            if (fppremotebuttonsSetting('RemoteButtonsPFPort', '') === '') {      // a new setup: its own port
                WriteSettingToFile('RemoteButtonsPFPort', (string)fppremotebuttonsPfNewPort(), FPPREMOTEBUTTONS_REPO);
            }
            WriteSettingToFile('RemoteButtonsPFSetup', (string)time(), FPPREMOTEBUTTONS_REPO);    // check it now
            break;
        case 'pf-check':
            WriteSettingToFile('RemoteButtonsPFSetup', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'pf-forget':
            WriteSettingToFile('RemoteButtonsPF', '0', FPPREMOTEBUTTONS_REPO);
            @unlink(fppremotebuttonsPath('portforward/dns.json'));
            WriteSettingToFile('RemoteButtonsPFSetup', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'pf-port':
            // Changes everyone's link and the router rule: the page confirms first, then says so.
            $port = isset($body['port']) ? intval($body['port']) : 0;
            $current = fppremotebuttonsPfPort();
            $problem = fppremotebuttonsPfPortProblem($port, $current);
            if ($problem !== null) {
                return fppremotebuttonsReply(array('ok' => false, 'error' => $problem));
            }
            if ($port !== $current) {
                if (!is_dir(fppremotebuttonsPath('portforward'))) {
                    @mkdir(fppremotebuttonsPath('portforward'), 0700, true);
                }
                WriteSettingToFile('RemoteButtonsPFPort', (string)$port, FPPREMOTEBUTTONS_REPO);
                fppremotebuttonsWrite('portforward/port-changed.json', array('port' => $port, 'from' => $current, 'at' => time()));
                @unlink(fppremotebuttonsPath('data') . '/portforward/last-visit');   // the test page answers again
            }
            break;
        case 'pf-on':
            // The owner's click also resets the safety switch, as for the tunnels.
            fppremotebuttonsWrite('breaker.json', array('tripped' => false, 'trips' => array()));
            WriteSettingToFile('RemoteButtonsPF', '1', FPPREMOTEBUTTONS_REPO);
            break;
        case 'pf-off':
            WriteSettingToFile('RemoteButtonsPF', '0', FPPREMOTEBUTTONS_REPO);
            break;
        case 'ts-update':        // apply.sh updates it once per click, only a copy the plugin installed
            WriteSettingToFile('RemoteButtonsTailscaleUpdate', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'cf-update':
            WriteSettingToFile('RemoteButtonsCloudflareUpdate', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'cf-install':
            WriteSettingToFile('RemoteButtonsCloudflareInstall', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'cf-token':
            $token = fppremotebuttonsCloudflareToken(isset($body['token']) ? $body['token'] : '');
            if ($token === null) {
                return fppremotebuttonsReply(array('ok' => false, 'error' =>
                    'That doesn\'t look like a Cloudflare tunnel token. Copy the command (or the long code starting with "eyJ") from your tunnel\'s setup page in Cloudflare.'));
            }
            $dir = fppremotebuttonsPath('cloudflare');
            if (!is_dir($dir)) {
                @mkdir($dir, 0700, true);
            }
            // Read by systemd (EnvironmentFile) for the tunnel service; never sent back to the browser.
            if (!fppremotebuttonsWriteRaw('cloudflare/token.env', "TUNNEL_TOKEN=$token\n")) {
                return fppremotebuttonsReply(array('ok' => false, 'error' => 'Could not save the token. See the plugin log.'));
            }
            WriteSettingToFile('RemoteButtonsCloudflareToken', (string)time(), FPPREMOTEBUTTONS_REPO);   // restarts a running tunnel
            break;
        case 'cf-forget':
            WriteSettingToFile('RemoteButtonsCloudflare', '0', FPPREMOTEBUTTONS_REPO);
            @unlink(fppremotebuttonsPath('cloudflare/token.env'));
            WriteSettingToFile('RemoteButtonsCloudflareToken', (string)time(), FPPREMOTEBUTTONS_REPO);
            break;
        case 'cf-on':
            // The owner's click also resets the safety switch, as for Funnel.
            fppremotebuttonsWrite('breaker.json', array('tripped' => false, 'trips' => array()));
            WriteSettingToFile('RemoteButtonsCloudflare', '1', FPPREMOTEBUTTONS_REPO);
            break;
        case 'cf-off':
            WriteSettingToFile('RemoteButtonsCloudflare', '0', FPPREMOTEBUTTONS_REPO);
            break;
        default:
            return fppremotebuttonsReply(array('ok' => false, 'error' => 'Unknown action.'));
    }
    fppremotebuttonsLog("remote access: $action");
    if (!defined('FPPREMOTEBUTTONS_PYTHON')) {
        sleep(2);   // give the watcher a moment, so the reply shows the change starting
    }
    return fppremotebuttonsRemote();
}
?>
