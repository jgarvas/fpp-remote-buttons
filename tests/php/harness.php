<?php
// Runs api.php's endpoints outside FPP, with FPP's helpers stubbed. Used by tests/test_api_php.py.
// usage: php harness.php <media dir> <plugin dir> <python> <endpoint callback> [json body]
[$_, $media, $pluginDir, $python, $callback] = $argv;
$GLOBALS['TEST_BODY'] = $argv[5] ?? '';
foreach (json_decode($argv[6] ?? '{}', true) ?: array() as $k => $v) { $_SERVER[$k] = $v; }   // request headers, URI
define('FPPREMOTEBUTTONS_PYTHON', $python);
if (getenv('TEST_FPP_URL')) { define('FPPREMOTEBUTTONS_FPP_URL', getenv('TEST_FPP_URL')); }
$settings = array('mediaDirectory' => $media, 'pluginDirectory' => dirname($pluginDir),
                  'logDirectory' => "$media/logs", 'configDirectory' => "$media/config");
if (getenv('TEST_FPP_MODE')) { $settings['fppMode'] = getenv('TEST_FPP_MODE'); }

function json($data) { return json_encode($data); }
function ReadSettingFromFile($key, $plugin) {
    global $settings;
    $ini = @file("{$settings['configDirectory']}/plugin.$plugin", FILE_IGNORE_NEW_LINES);
    foreach ($ini ?: array() as $line) {
        if (preg_match('/^(\w+)\s*=\s*"?(.*?)"?\s*$/', $line, $m) && $m[1] === $key) return $m[2];
    }
    return false;
}
function WriteSettingToFile($key, $value, $plugin) {
    global $settings;
    $file = "{$settings['configDirectory']}/plugin.$plugin";
    $lines = array();
    foreach (@file($file, FILE_IGNORE_NEW_LINES) ?: array() as $line) {
        if (!preg_match('/^' . $key . '\s*=/', $line)) $lines[] = $line;
    }
    $lines[] = "$key = \"$value\"";
    file_put_contents($file, implode("\n", $lines) . "\n");
}
// php://input can't be faked on the CLI; api.php reads it through file_get_contents.
stream_wrapper_unregister('php');
class FakeInput {
    public $context; private $done = false;
    function stream_open($path, $mode, $options, &$opened) { return true; }
    function stream_read($n) { if ($this->done) return ''; $this->done = true; return $GLOBALS['TEST_BODY']; }
    function stream_eof() { return $this->done; }
    function stream_stat() { return array(); }
}
stream_wrapper_register('php', 'FakeInput');
require $pluginDir . '/api.php';
$out = $callback();
stream_wrapper_restore('php');
echo $out;
