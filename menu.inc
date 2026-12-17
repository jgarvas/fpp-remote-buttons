<?php
// One entry, under Content Setup (FPP plugin guidelines 9.1: at most one entry per menu area).
$menuEntries = array(
    array('text' => 'Remote Buttons', 'type' => 'content', 'page' => 'content.php', 'wrap' => 1),
);

foreach ($menuEntries as $entry) {
    if ($entry['type'] != $menu) {
        continue;
    }
    printf("<li><a href='plugin.php?plugin=%s&page=%s'>%s</a></li>\n",
        htmlspecialchars($plugin, ENT_QUOTES), $entry['page'], $entry['text']);
}
?>
