<?php
// Remote Buttons: the owner's settings page (Content Setup > Remote Buttons).
// All behavior is in assets/remote-buttons.js, loaded at the end of this page.
//
// Not in js/ and css/: FPP loads those folders by itself, but with no version in the address,
// and tells browsers to keep them for a year. After an update, browsers would then keep running
// the old script until a hard reload. Loading them here with the file's change time attached
// means every update is fetched fresh.
function rbAsset($file) {
    $mtime = @filemtime(__DIR__ . '/assets/' . $file);
    return '/plugin.php?plugin=fpp-remote-buttons&amp;file=assets/' . $file . '&amp;nopage=1&amp;v=' . intval($mtime);
}

// FPP's own help icon next to a setting, with the explanation in a tooltip on hover (or keyboard
// focus), as FPP's settings pages do. The word joiner (U+2060) keeps it on the line of the label's
// last word, so it never wraps onto a line by itself. Same markup as info() in remote-buttons.js.
function rbInfo($id, $text) {
    $t = htmlspecialchars($text, ENT_QUOTES);
    echo "&#8288;<span class='rb-info' tabindex='0' role='img' aria-label='About this setting: $t' data-bs-toggle='tooltip' "
        . "data-bs-placement='auto' data-bs-title='$t'><img src='/images/redesign/help-icon.svg' class='icon-help' alt=''></span>";
}
?>
<link rel="stylesheet" type="text/css" href="<?php echo rbAsset('remote-buttons.css'); ?>">
<div id="rb" class="container-fluid px-0 rb">
  <div class="d-flex flex-wrap align-items-center gap-2 mb-2">
    <h2 class="me-auto mb-0">Remote Buttons</h2>
    <span id="rb-dirty" class="text-warning small" hidden>Unsaved changes</span>
    <button type="button" id="rb-save" class="buttons btn-success" disabled>Save changes</button>
  </div>
  <div id="rb-error" class="alert alert-danger" role="alert" hidden></div>

  <ul class="nav nav-tabs" role="tablist">
    <li class="nav-item"><button class="nav-link active" data-bs-toggle="tab" data-bs-target="#rb-tab-page" type="button">Status</button></li>
    <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#rb-tab-buttons" type="button">Buttons</button></li>
    <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#rb-tab-people" type="button">People &amp; links</button></li>
    <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#rb-tab-remote" type="button">Remote access</button></li>
    <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#rb-tab-activity" type="button">Activity</button></li>
    <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#rb-tab-alerts" type="button">Alerts</button></li>
<?php if (isset($uiLevel) && intval($uiLevel) >= 1) { /* FPP's Advanced level (or its temporary unlock) */ ?>
    <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#rb-tab-advanced" type="button"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>Advanced</button></li>
<?php } ?>
  </ul>

  <div class="tab-content border border-top-0 rounded-bottom p-3 mb-3">

    <div class="tab-pane fade show active" id="rb-tab-page" role="tabpanel">
      <!-- The flex layout is on an inner div: Bootstrap's d-flex (!important) would override "hidden". -->
      <div id="rb-restore" class="alert alert-warning" hidden><div class="d-flex flex-wrap align-items-center gap-3">
        <div class="flex-grow-1"><b>Remote Buttons was reinstalled, or FPP was upgraded.</b> Your buttons, people, links and
          settings are all kept. The button page and remote access stay off until you turn them back on. If your way in is Tailscale
          Funnel or a Cloudflare tunnel and the plugin had installed it, this reinstalls just that one (Tailscale with the same address), so
          everyone's links keep working.</div>
        <button type="button" id="rb-restore-btn" class="buttons btn-primary">Turn back on</button>
      </div></div>
      <!-- What's happening after Turn back on or the switch, step by step, until it's done (startup in the JS). -->
      <div id="rb-progress" class="alert mb-3" role="status" aria-live="polite" hidden></div>
      <div class="card mb-4"><div class="card-body">
        <div class="d-flex flex-wrap align-items-center gap-3 mb-2">
          <div class="form-check form-switch fs-5 mb-0">
            <input class="form-check-input" type="checkbox" role="switch" id="rb-enabled">
            <label class="form-check-label fs-5 fw-semibold" for="rb-enabled">Remote Buttons is <span id="rb-onoff">…</span></label>
          </div>
          <span id="rb-status" class="badge text-bg-secondary">…</span>
        </div>
        <p class="mb-0">When Remote Buttons is on, people added on the People &amp; links tab can open their buttons from your home
          network—and, if configured, through one of the options on the Remote access tab. FPP's own pages are never shown to them.
          Turning it off stops the button page everywhere, including on the internet.</p>
      </div></div>

      <h5>Checklist</h5>
      <ul id="rb-checklist" class="list-group mb-4"></ul>

      <h5>Button page settings</h5>
      <div class="row g-3">
        <div class="col-md-6"><label class="form-label" for="rb-title">Page title<?php rbInfo('rb-title', "The heading at the top of everyone's button page, e.g. the name of your show."); ?></label>
          <input type="text" class="form-control rb-field" id="rb-title" maxlength="60"></div>
        <div class="col-md-6"><label class="form-label" for="rb-days">Keep the activity log for (days)<?php rbInfo('rb-days', "How long the activity log keeps each entry: who opened their page, pressed a button or tried a PIN, when, and their device's internet address. It is kept on this player, and anyone who can open FPP can read it. Older entries are deleted automatically. 1 to 365 days, 30 by default."); ?></label>
          <input type="number" class="form-control rb-field" id="rb-days" min="1" max="365"></div>
        <div class="col-12"><label class="form-label" for="rb-notice">Notice at the bottom of the page<?php rbInfo('rb-notice', "A short line of small print under the buttons."); ?></label>
          <input type="text" class="form-control rb-field" id="rb-notice" maxlength="200"></div>
        <div class="col-12">
          <div class="form-check mb-2"><input class="form-check-input rb-field" type="checkbox" id="rb-hours-on">
            <label class="form-check-label" for="rb-hours-on">Only allow announcements and pause between these times</label>
           <?php rbInfo('rb-hours', "Outside these hours, announcement and pause buttons tell people the times they work. Stop, resume and other buttons work at any time."); ?></div>
          <div class="row g-3 ms-1">
            <div class="col-auto"><label class="form-label small mb-1" for="rb-hours-start">From</label>
              <input type="time" class="form-control rb-field rb-time" id="rb-hours-start"></div>
            <div class="col-auto"><label class="form-label small mb-1" for="rb-hours-end">Until</label>
              <input type="time" class="form-control rb-field rb-time" id="rb-hours-end"></div>
          </div></div>
      </div>
    </div>

    <div class="tab-pane fade" id="rb-tab-buttons" role="tabpanel">
      <div id="rb-examples" class="rb-examples d-flex flex-wrap gap-3 align-items-center mb-3" role="note" hidden>
        <div class="me-auto rb-examples-text">
          <strong>These buttons and clips are examples.</strong>
          They show how the plugin works. Change any of them, delete them, or add your own.
          The sample announcements are generic: for your show, record your own clips and upload them in
          <strong>Content Setup &gt; File Manager &gt; Audio</strong>, then choose them in a button.
        </div>
        <button type="button" id="rb-examples-dismiss" class="buttons btn-outline-info text-nowrap rb-dismiss" data-what="examples">Got it, don't show again</button>
      </div>
      <div class="d-flex flex-wrap gap-2 mb-2">
        <p class="text-body-secondary mb-0 me-auto">Each button does one thing. Choose who can see which buttons in the profile section on the People &amp; links tab.</p>
        <div class="d-flex gap-2 align-self-start">
<?php
// "Copy from Big Buttons" only when that plugin is installed on this player.
$rbPlugins = isset($settings['pluginDirectory']) ? $settings['pluginDirectory'] : (isset($pluginDirectory) ? $pluginDirectory : '');
if ($rbPlugins !== '' && is_dir($rbPlugins . '/fpp-BigButtons')) { ?>
          <button type="button" id="rb-bb-open" class="buttons btn-outline-secondary text-nowrap"
                  title="Copy buttons you already made in the Big Buttons plugin">Copy from Big Buttons</button>
<?php } ?>
          <button type="button" id="rb-add-button" class="buttons btn-outline-success text-nowrap">Add a button</button>
        </div>
      </div>
      <div class="row g-4">
      <div class="col-lg-7">
      <div id="rb-resume-now" class="alert alert-success d-flex flex-wrap align-items-center gap-2 py-2" role="status" hidden></div>
      <div id="rb-bass-now" class="alert alert-info d-flex flex-wrap align-items-center gap-2 py-2" role="status" hidden></div>
      <ul id="rb-button-list" class="list-group mb-3"></ul>
      </div>
      <div class="col-lg-5">
        <div class="rb-preview-side">
          <div class="d-flex align-items-center gap-2 mb-2">
            <label class="form-label mb-0 text-nowrap" for="rb-preview-profile">Phone preview for</label>
            <select class="form-select form-select-sm" id="rb-preview-profile"></select>
           <?php rbInfo('rb-preview', "How the button page looks on the phone of someone with this profile, using your saved and unsaved changes. Tap a button here to edit it; nothing is pressed."); ?>
          </div>
          <div class="rb-phone"><div class="rb-phone-screen" id="rb-preview"></div></div>
        </div>
      </div>
      </div>
    </div>

    <div class="tab-pane fade" id="rb-tab-people" role="tabpanel">
      <h5>People</h5>
      <div class="alert alert-warning">Anyone who has a person's link can press their buttons, with no password. Share links like house keys. You can replace or remove a link at any time.</div>
      <div class="d-flex flex-wrap gap-2 align-items-end mb-3">
        <div><label class="form-label" for="rb-new-name">Name</label>
          <input type="text" class="form-control" id="rb-new-name" maxlength="40" placeholder="e.g. Pat next door"></div>
        <div><label class="form-label" for="rb-new-profile">Profile</label>
          <select class="form-select" id="rb-new-profile"></select></div>
        <button type="button" id="rb-add-link" class="buttons btn-outline-success">Add person</button>
      </div>
      <div class="table-responsive mb-4"><table class="table align-middle rb-people">
        <thead><tr><th>Name</th><th>Profile</th><th title="No alerts for this person's presses">Quiet</th><th>Link</th><th></th></tr></thead>
        <tbody id="rb-links"></tbody>
      </table></div>

      <hr class="my-4">
      <h5>Profiles</h5>
      <p class="text-body-secondary">Profiles define which group of buttons and other settings apply to a group of users. The profiles below get
        assigned to users above. This allows the owner to see buttons others may not be entitled to see or use.</p>
      <div id="rb-profile-examples" class="rb-examples d-flex flex-wrap gap-3 align-items-center mb-3" role="note" hidden>
        <div class="me-auto rb-examples-text">
          <strong>These profiles are examples.</strong>
          They show how profiles work with the sample buttons. Change them, rename them or delete them,
          but keep at least one: people get their buttons through a profile, so without one nobody can be given any buttons.
        </div>
        <button type="button" class="buttons btn-outline-info text-nowrap rb-dismiss" data-what="profiles">Got it, don't show again</button>
      </div>
      <div id="rb-profiles" class="row g-3 mb-2"></div>
      <button type="button" id="rb-add-profile" class="buttons btn-outline-success">Add a profile</button>
    </div>

    <div class="tab-pane fade" id="rb-tab-remote" role="tabpanel">
      <div class="alert alert-warning" role="group" aria-labelledby="rb-risk-title">
        <h5 class="alert-heading" id="rb-risk-title">Warning: Exposes This FPP to the Internet</h5>
        <p>Enabling these settings creates a path from the internet to this Falcon Player, allowing any device on the internet to reach it.</p>
        <p>Access is protected by long, randomized URLs that are hard to guess—but anyone who obtains a link can use it, so remind
          your users to keep theirs private. While Remote Buttons runs on its own TCP port and never exposes the FPP web interface, remote
          access always carries inherent security risks. By enabling this feature, you accept those risks.</p>
        <div class="form-check">
          <input class="form-check-input rb-risk" type="radio" name="rb-risk" id="rb-risk-home" value="home">
          <label class="form-check-label fw-semibold" for="rb-risk-home">Keep the button page on my home network only</label>
        </div>
        <div class="form-check">
          <input class="form-check-input rb-risk" type="radio" name="rb-risk" id="rb-risk-internet" value="internet">
          <label class="form-check-label fw-semibold" for="rb-risk-internet">I understand the risks. Allow access from the internet.</label>
        </div>
      </div>

      <div id="rb-internet-options" hidden>
        <div id="rb-mode-prompt" class="alert alert-info" hidden><b>Next: choose how people reach their buttons.</b>
          Click <b>Tailscale Funnel</b> (no domain needed), <b>Cloudflare Tunnel</b> (if you have a domain on Cloudflare) or
          <b>Port forwarding</b> (if you can change your router's settings) below to start setting it up.</div>
        <p>Choose how people reach their buttons from the internet:</p>
        <div class="row g-2 mb-3" role="radiogroup" aria-label="Way in from the internet">
        <div class="col-md-6 col-lg-4 position-relative">
          <input type="radio" class="btn-check rb-mode" name="rb-mode" id="rb-mode-tailscale" value="tailscale" autocomplete="off">
          <label class="btn btn-outline-primary w-100 h-100 text-start p-3 rb-mode-card" for="rb-mode-tailscale">
            <span class="d-block fw-semibold mb-1">Tailscale Funnel <span class="badge text-bg-success ms-1">Recommended</span></span>
            <span class="d-block small">Links work from anywhere. Needs a free Tailscale account; no domain to buy.</span>
            <span class="d-block small mt-2 opacity-75 rb-mode-note">No router changes</span>
          </label>
          <button type="button" class="btn btn-sm rb-topo-btn" data-bs-toggle="modal" data-bs-target="#rb-topology">How it connects</button>
        </div>
        <div class="col-md-6 col-lg-4 position-relative">
          <input type="radio" class="btn-check rb-mode" name="rb-mode" id="rb-mode-cloudflare" value="cloudflare" autocomplete="off">
          <label class="btn btn-outline-primary w-100 h-100 text-start p-3 rb-mode-card" for="rb-mode-cloudflare">
            <span class="d-block fw-semibold mb-1">Cloudflare Tunnel <span class="badge text-bg-info ms-1">Your own domain</span></span>
            <span class="d-block small">Links on your own domain, e.g. lights.example.com. Needs a free Cloudflare account and a domain that uses Cloudflare.</span>
            <span class="d-block small mt-2 opacity-75 rb-mode-note">No router changes</span>
          </label>
          <button type="button" class="btn btn-sm rb-topo-btn" data-bs-toggle="modal" data-bs-target="#rb-topology-cf">How it connects</button>
        </div>
        <div class="col-md-6 col-lg-4 position-relative">
          <input type="radio" class="btn-check rb-mode" name="rb-mode" id="rb-mode-portforward" value="portforward" autocomplete="off">
          <label class="btn btn-outline-primary w-100 h-100 text-start p-3 rb-mode-card" for="rb-mode-portforward">
            <span class="d-block fw-semibold mb-1">Port forwarding <span class="badge text-bg-secondary ms-1">Advanced configuration</span></span>
            <span class="d-block small">Open one port on your router; a free DuckDNS name (or your own domain) points at your home. No tunnel service in between.</span>
            <span class="d-block small mt-2 opacity-75 rb-mode-note">You set up your router. Won't work if your internet provider blocks incoming connections.</span>
          </label>
          <button type="button" class="btn btn-sm rb-topo-btn" data-bs-toggle="modal" data-bs-target="#rb-topology-pf">How it connects</button>
        </div>
        </div>
      </div>
      <div id="rb-remote-warn" class="alert alert-warning" hidden><b>Remote Buttons is off</b> (Status tab), so nothing is reachable, from home or from the internet.
        Your choices here are kept and take effect when you turn it back on.</div>

      <!-- Tailscale still connected while another way in (or none) is chosen: the owner may disconnect it. -->
      <div id="rb-ts-elsewhere" class="mb-3" hidden></div>
      <div id="rb-home-net" class="mb-3" hidden></div>

      <div class="rb-access" data-mode="home" hidden>
        <div class="card"><div class="card-body">
          <h5 class="card-title">Home network only</h5>
          <p class="mb-0">People can use their links while they're on your home network, for example at your house. Nothing is published
            on the internet. <span id="rb-home-note"></span></p>
        </div></div>
      </div>

      <div class="rb-access" data-mode="tailscale" hidden>
        <div id="rb-ts" class="card mb-3"><div class="card-body">
          <h5 class="card-title">Tailscale Funnel <span id="rb-ts-badge" class="badge text-bg-secondary">…</span></h5>
          <ol id="rb-ts-steps" class="list-group list-group-numbered mb-0"></ol>
          <div id="rb-ts-extra"></div>
        </div></div>
        <details class="border rounded p-3">
          <summary class="fw-semibold">What does this change on my player?</summary>
          <ul class="mt-2 mb-0">
            <li>If Tailscale isn't installed, <b>Install Tailscale</b> adds Tailscale's package source (pkgs.tailscale.com), limited to the
              <code>tailscale</code> package only, and installs it, with log upload to Tailscale turned off. Its service, <code>tailscaled</code>,
              then starts at every boot and keeps running while FPP is stopped, until you uninstall the plugin, which removes it again (only if
              the plugin installed it). A Tailscale you installed yourself is used as it is, and left in place.</li>
            <li><b>Sign in</b> joins this player to your Tailscale account (your "tailnet"). You approve it from a link or QR code. When the plugin
              installed Tailscale, your other tailnet devices can't open FPP's pages on this player; they can still reach it by SSH and ping, so
              you can manage it. A Tailscale you installed yourself is left as it is until you choose on this tab. <b>Lock this player down</b>
              (after signing in) goes further, in Tailscale's own access policy.</li>
            <li>The plugin keeps a copy of this player's Tailscale identity in its data folder, readable only by root, so a Reinstall or an FPP OS
              upgrade brings back the same device and address. Uninstalling deletes it.</li>
            <li><b>Make public</b> adds one Funnel entry that forwards https://<i>your-player</i>.ts.net to the button page and nothing else.
              Anything else you set up in Tailscale is left alone.</li>
            <li>Choosing <b>Home network only</b> later turns that Funnel entry off. Tailscale stays installed and signed in.</li>
            <li>When the plugin installed Tailscale, it connects only while Remote Buttons needs it: it disconnects (staying signed in)
              whenever Remote Buttons is off, another way in is chosen or FPP is stopped. If you also use Tailscale to reach this player,
              choose <b>Also to reach this player remotely</b> after signing in, and it stays connected. A Tailscale you installed yourself is never disconnected.</li>
            <li>Public addresses are found by internet scanners within minutes. They see "Not found": each person's link is a long random code,
              and addresses that keep guessing are blocked for a while.</li>
          </ul>
        </details>
      </div>

      <div class="rb-access" data-mode="cloudflare" hidden>
        <div id="rb-cf" class="card mb-3"><div class="card-body">
          <h5 class="card-title">Cloudflare Tunnel <span id="rb-cf-badge" class="badge text-bg-secondary">…</span></h5>
          <ol id="rb-cf-steps" class="list-group list-group-numbered mb-0"></ol>
        </div></div>
        <details class="border rounded p-3">
          <summary class="fw-semibold">What does this change on my player?</summary>
          <ul class="mt-2 mb-0">
            <li>If cloudflared isn't installed, <b>Install cloudflared</b> adds Cloudflare's package source (pkg.cloudflare.com), limited to the
              <code>cloudflared</code> package only, and installs it. Uninstalling this plugin removes it again, but only if the plugin installed it.</li>
            <li>The tunnel itself is yours: you create it in your Cloudflare account and paste its token here. The token stays on this player,
              readable only by FPP's user, and is deleted when you uninstall the plugin. The tunnel stays in your Cloudflare account until you delete it there.</li>
            <li><b>Connect the tunnel</b> runs it as its own locked-down service. It connects out to Cloudflare; nothing is opened on your router.
              While it's on, it runs whenever FPP does, and stops when FPP stops.</li>
            <li><b>Your Cloudflare account decides what the tunnel publishes.</b> Anyone who can sign in to it could add a route to FPP's own pages,
              SSH or your home network, and FPP's UI password wouldn't help, because the tunnel runs on this player. Remote Buttons checks the routes
              every 30 seconds and stops the tunnel, with an alert, if it publishes anything but the button page. Use two-factor sign-in on your
              Cloudflare account.</li>
            <li><b>The tunnel is blocked from your home network's addresses.</b> Private network routes (Cloudflare WARP) can't be seen from this
              player, so the tunnel runs with every home network address blocked: it reaches the button page and Cloudflare, and no other device
              in your home by its home network address. A device that also has a public IPv6 address could still be reached through a route
              you add yourself in your Cloudflare account. This needs systemd-resolved, which FPP's own OS images run; this tab says so if the block isn't in place.</li>
            <li>After a Reinstall or an FPP OS upgrade, <b>Turn back on</b> (Status tab) reinstalls cloudflared, if the plugin had installed it
              and Cloudflare is still your way in, and reconnects with the token you saved. If you chose another way in, it comes back
              when you choose Cloudflare again.</li>
            <li>Which address leads where is set in Cloudflare (the tunnel's public hostname). This page shows those routes and warns you if the
              tunnel publishes anything other than the button page, such as FPP's own pages.</li>
            <li>Choosing <b>Home network only</b> or Tailscale later stops the tunnel. cloudflared stays installed and the token is kept.</li>
            <li>Public addresses are found by internet scanners within minutes. They see "Not found": each person's link is a long random code,
              and addresses that keep guessing are blocked for a while.</li>
          </ul>
        </details>
      </div>

      <div class="rb-access" data-mode="portforward" hidden>
        <div id="rb-pf" class="card mb-3"><div class="card-body">
          <h5 class="card-title">Port forwarding <span id="rb-pf-badge" class="badge text-bg-secondary">…</span></h5>
          <!-- One line saying what's happening or what to do next (renderPortForward). -->
          <div id="rb-pf-next" class="alert py-2 mb-2" role="status" aria-live="polite" hidden></div>
          <ol id="rb-pf-steps" class="list-group list-group-numbered mb-0"></ol>
        </div></div>
        <details class="border rounded p-3">
          <summary class="fw-semibold">What does this change on my player?</summary>
          <ul class="mt-2 mb-0">
            <li>Every 5 minutes, this player tells DuckDNS (or Cloudflare's DNS, for your own domain) your home's current internet address,
              so the name keeps working when your provider changes it. The token you paste stays on this player, readable only by FPP's user.</li>
            <li>It gets a free HTTPS certificate for that name from Let's Encrypt, and renews it by itself. The check is done through DNS,
              so no other port is opened, and no email address is sent.</li>
            <li><b>Open the port</b> makes the button page, and nothing else, listen with HTTPS on its own port: a random one the plugin picks when you set this up, which you can change (every person's link changes with it).
              FPP's own pages are never on that port. The forwarding rule on your router is yours to add and remove.</li>
            <li>Your home's internet address becomes public under that name. Public addresses are found by internet scanners within minutes.
              They see "Not found": each person's link is a long random code, and addresses that keep guessing are blocked for a while.</li>
            <li>Choosing <b>Home network only</b> or a tunnel later closes the port and stops the address updates. Remove the rule from your router too.
              Uninstalling the plugin deletes the token and certificate; delete the DNS name at DuckDNS or Cloudflare yourself if you no longer want it.</li>
          </ul>
        </details>
      </div>
    </div>

    <div class="tab-pane fade" id="rb-tab-activity" role="tabpanel">
      <div class="d-flex flex-wrap gap-2 mb-2 align-items-center">
        <p class="text-body-secondary mb-0 me-auto" id="rb-activity-note"></p>
        <button type="button" id="rb-activity-refresh" class="buttons btn-outline-secondary">Refresh</button>
        <button type="button" id="rb-activity-clear" class="buttons btn-outline-danger">Delete all</button>
      </div>
      <div class="table-responsive"><table class="table table-sm">
        <thead><tr><th>When</th>
          <th>Who<select id="rb-activity-who" class="form-select form-select-sm mt-1 fw-normal rb-activity-who" aria-label="Show presses by"></select></th>
          <th>Button</th><th>Result</th><th>From</th></tr></thead>
        <tbody id="rb-activity"></tbody>
      </table></div>
    </div>

    <div class="tab-pane fade" id="rb-tab-alerts" role="tabpanel">
      <p>Get a phone alert when someone presses a button. Alerts go through <b>Pushover</b> (api.pushover.net) and are off until you enter your keys. Choose which presses alert on each button, or for a whole profile.</p>
      <details id="rb-po-help" class="border rounded p-3 mb-3">
        <summary class="fw-semibold">What is Pushover, and how do I get keys?</summary>
        <p class="mt-2"><b>Pushover</b> is a simple notification service: an app on your phone (iPhone, iPad or Android) that receives alerts sent by other programs, like this plugin.</p>
        <p>You need a Pushover account and its app on your phone. Pushover is a separate service with its own terms, at <a href="https://pushover.net/" target="_blank" rel="noopener noreferrer">pushover.net</a>.</p>
        <ol class="mb-2">
          <li>Make a free account at <a href="https://pushover.net/signup" target="_blank" rel="noopener noreferrer">pushover.net</a>, then install the Pushover app on your phone and log in, so your phone is registered.</li>
          <li>On the <a href="https://pushover.net/" target="_blank" rel="noopener noreferrer">pushover.net</a> home page, logged in, copy <b>Your User Key</b> into <i>Pushover user key</i> below.</li>
          <li>On the same page, choose <b>Create an Application/API Token</b>, name it e.g. "Light show buttons", and create it. Copy its <b>API Token/Key</b> into <i>Pushover app token</i> below.</li>
          <li>Click <b>Save keys</b>, then <b>Send a test alert</b>. Your phone should buzz within a few seconds.</li>
        </ol>
        <p class="small text-body-secondary mb-0">Each alert sends Pushover the person's name, the button and the result. Nothing is sent until you save keys here.</p>
      </details>
      <div id="rb-pushover-status" class="alert d-flex flex-wrap align-items-center gap-2" role="status">
        <span id="rb-pushover-text" class="me-auto"></span>
        <button type="button" id="rb-po-test" class="buttons btn-outline-secondary">Send a test alert</button>
        <button type="button" id="rb-po-clear" class="buttons btn-outline-danger">Remove keys</button>
      </div>
      <h6 id="rb-po-heading">Enter your Pushover keys</h6>
      <div class="row g-2">
        <div class="col-md-6"><label class="form-label" for="rb-po-user">Pushover user key</label>
          <input type="password" class="form-control" id="rb-po-user" autocomplete="off"></div>
        <div class="col-md-6"><label class="form-label" for="rb-po-token">Pushover app token</label>
          <input type="password" class="form-control" id="rb-po-token" autocomplete="off"></div>
      </div>
      <div class="form-text">Keys are kept on this player only, readable by FPP alone, and are never shown again.</div>
      <div class="d-flex flex-wrap gap-2 mt-3">
        <button type="button" id="rb-po-save" class="buttons btn-primary">Save keys</button>
      </div>
    </div>

<?php if (isset($uiLevel) && intval($uiLevel) >= 1) { ?>
    <div class="tab-pane fade" id="rb-tab-advanced" role="tabpanel">
      <p>These limits protect your show player from spurious internet traffic or DDoS attacks when the button page is public. If the plugin
        detects abnormal traffic volume, it will automatically sever the internet tunnel to keep the show running smoothly. The defaults are
        tuned for a Raspberry Pi—adjust them only if you have a specific reason.</p>
      <h5>Safety switch</h5>
      <p class="text-body-secondary">If the button page is flooded from the internet, it is taken off the internet (Tailscale Funnel turned off)
        and you get a Pushover alert, if alerts are on. People on your home network can still use their links.</p>
      <div class="row g-3 mb-4">
        <div class="col-md-6"><label class="form-label" for="rb-prot-max_requests_per_minute"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>Internet requests a minute<?php rbInfo('rb-prot-max_requests_per_minute', "How many requests a minute may arrive from the internet before the safety switch starts counting. Connections the page turns away without answering (oversized, idle, or an unfinished HTTPS handshake) count too. Normal use is a handful a minute; a flood is hundreds or thousands. Default 300."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-max_requests_per_minute" data-key="max_requests_per_minute" min="30" max="100000"></div>
        <div class="col-md-6"><label class="form-label" for="rb-prot-requests_seconds"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>…held for (seconds)<?php rbInfo('rb-prot-requests_seconds', "How long the request rate must stay above the limit before the switch trips, so a short burst from a scanner doesn't take the buttons offline. Default 60 seconds."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-requests_seconds" data-key="requests_seconds" min="10" max="3600"></div>
        <div class="col-md-6"><label class="form-label" for="rb-prot-max_cpu_percent"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>CPU limit (% of the player)<?php rbInfo('rb-prot-max_cpu_percent', "The share of the player's processor that Tailscale and the button page together may use while internet traffic is arriving. Above it, the safety switch starts counting, so the show keeps the power it needs. Default 50%."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-max_cpu_percent" data-key="max_cpu_percent" min="5" max="100"></div>
        <div class="col-md-6"><label class="form-label" for="rb-prot-cpu_seconds"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>…held for (seconds)<?php rbInfo('rb-prot-cpu_seconds', "How long the processor use must stay above the limit before the switch trips. Default 90 seconds."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-cpu_seconds" data-key="cpu_seconds" min="10" max="3600"></div>
        <div class="col-md-6"><label class="form-label" for="rb-prot-retry_minutes"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>Come back online after (minutes)<?php rbInfo('rb-prot-retry_minutes', "After tripping, the button page goes back on the internet by itself after this many minutes. 0 means it stays off until you click Make public. A second trip within 12 hours always stays off. Default 30."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-retry_minutes" data-key="retry_minutes" min="0" max="1440"></div>
        <div class="col-md-6"><label class="form-label" for="rb-prot-miss_limit"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>Unknown links before blocking an address<?php rbInfo('rb-prot-miss_limit', "An internet address that asks for this many unknown links within 10 minutes is treated as someone guessing links, and gets nothing for a while. Default 20."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-miss_limit" data-key="miss_limit" min="3" max="10000"></div>
        <div class="col-md-6"><label class="form-label" for="rb-prot-block_minutes"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>Block an address for (minutes)<?php rbInfo('rb-prot-block_minutes', "How long a guessing address is blocked. Default 15 minutes."); ?></label>
          <input type="number" class="form-control rb-narrow rb-prot" id="rb-prot-block_minutes" data-key="block_minutes" min="1" max="1440"></div>
      </div>
      <button type="button" id="rb-prot-reset" class="buttons btn-outline-secondary">Reset to defaults</button>
      <span class="small text-body-secondary ms-2">Click <b>Save changes</b> to apply.</span>

      <h5 class="mt-5">Tape stop</h5>
      <div class="form-check mb-1">
        <input class="form-check-input" type="checkbox" id="rb-warm">
        <label class="form-check-label" for="rb-warm"><i class='fas fa-fw fa-graduation-cap fa-nbsp ui-level-1' title='Advanced Level Setting'></i>Keep ffmpeg ready for tape stops<?php rbInfo('rb-warm', "A tape stop reads the playing song with ffmpeg, and when ffmpeg hasn't run for a while it can take one to a few extra seconds to start. With this on, while the show plays and a button uses a tape stop, the plugin reads a fraction of a second of the song every 4 minutes so ffmpeg stays ready. Each read takes well under a second of processor time on a Raspberry Pi 4 and about 2 seconds on a BeagleBone Black, at low priority: in our tests the show wasn't slowed, even on a single core. Nothing runs if no button uses a tape stop."); ?></label>
      </div>
      <p class="small text-body-secondary">On by default, and only does anything while the show plays and a button uses a tape stop.
        Turning it off saves a little processor time, but the first tape stop after a quiet spell can start a second or two later, and on a
        single-core player it may play a plain announcement instead. Click <b>Save changes</b> to apply.</p>

      <h5 class="mt-5">Button page port<?php rbInfo('rb-port', "The button page runs as its own small web server on this port, separate from FPP's own pages (port 80). Home-network links use it directly, for example http://fpp.local:8098/…, and Tailscale Funnel and Cloudflare Tunnel reach it from the player itself, so FPP's pages stay private. Keep 8098 unless another program on the player already uses it."); ?></h5>
      <p class="text-body-secondary">Change it only if another program on this player already uses port 8098. Every home-network link changes
        with it, so you'd need to send people their new links. Takes effect at once (no need to click Save changes).</p>
      <div class="d-flex flex-wrap align-items-end gap-2">
        <div><label class="form-label" for="rb-port">Port</label>
          <input type="number" class="form-control rb-narrow" id="rb-port" min="1025" max="65535"></div>
        <button type="button" id="rb-apply" class="buttons btn-outline-primary">Change port</button>
      </div>

      <h5 class="mt-5">Back up and restore</h5>
      <p class="text-body-secondary">FPP's own settings backup doesn't include Remote Buttons' buttons, profiles and people. Export them to a file
        here, and import it after a reinstall or on another player. Audio files aren't in it: copy those with FPP's File Manager.</p>
      <div class="card mb-3"><div class="card-body">
        <h6 class="card-title">Export</h6>
        <div class="form-check mb-2">
          <input class="form-check-input" type="checkbox" id="rb-export-private">
          <label class="form-check-label" for="rb-export-private">Include private data: people's links, PINs, Pushover keys, and the
            Cloudflare tunnel and DNS tokens</label>
        </div>
        <div id="rb-export-warn" class="alert alert-warning py-2 small" hidden><b>Keep this file like a password.</b> Anyone who has it can press
          everyone's buttons, send alerts from your Pushover account and run your tunnel. Without private data, the file is safe to keep anywhere, but
          after an import on another player everyone gets a new link and you enter the keys and tokens again.</div>
        <button type="button" id="rb-export" class="buttons btn-outline-primary">Export to a file</button>
      </div></div>
      <div class="card"><div class="card-body">
        <h6 class="card-title">Import</h6>
        <p class="small text-body-secondary mb-2">Replaces the buttons, profiles, people and page settings on this player with the file's. Remote access
          isn't turned on by an import.</p>
        <input type="file" class="form-control form-control-sm mb-2 w-auto" id="rb-import-file" accept=".json,application/json" aria-label="Export file">
        <button type="button" id="rb-import" class="buttons btn-outline-primary">Import</button>
        <div id="rb-import-result" class="mt-3" hidden></div>
      </div></div>
    </div>
<?php } ?>
  </div>

  <div class="modal fade" id="rb-bb" tabindex="-1" aria-labelledby="rb-bb-title" aria-hidden="true">
    <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-bb-title">Copy buttons from Big Buttons</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
      </div>
      <div class="modal-body">
        <p>Tick the buttons to copy. Each becomes an FPP command button here, with the same title, color and command.
          Big Buttons itself isn't changed, and later changes there don't carry over.</p>
        <div id="rb-bb-list"></div>
      </div>
      <div class="modal-footer justify-content-start">
        <button type="button" id="rb-bb-copy" class="buttons btn-primary">Copy selected</button>
        <button type="button" class="buttons btn-outline-secondary" data-bs-dismiss="modal">Cancel</button>
      </div>
    </div></div>
  </div>

  <div class="modal fade" id="rb-editor" tabindex="-1" aria-labelledby="rb-editor-title" aria-hidden="true"
       data-bs-backdrop="static" data-bs-keyboard="false">
    <div class="modal-dialog modal-xl modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-editor-title">Button</h5>
        <button type="button" class="btn-close rb-editor-close" aria-label="Cancel"></button>
      </div>
      <div class="modal-body"><div class="row g-3" id="rb-editor-fields"></div></div>
      <div class="modal-footer justify-content-start">
        <button type="button" id="rb-editor-done" class="buttons btn-primary">Done</button>
        <button type="button" id="rb-editor-cancel" class="buttons btn-outline-secondary rb-editor-close">Cancel</button>
      </div>
    </div></div>
  </div>

  <div class="modal fade" id="rb-ts-lock" tabindex="-1" aria-labelledby="rb-ts-lock-title" aria-hidden="true">
    <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-ts-lock-title">Lock this player down on your tailnet</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
      </div>
      <div class="modal-body">
        <p>Funnel publishes only the button page to the internet. Your <b>tailnet</b> is different: every device on it, and anyone you
          share this player with, can open FPP's own pages here (and anything else this player offers) without a password. These steps
          close that, and this player can't reach your other devices afterwards. You choose whether you can still manage FPP over
          Tailscale yourself (step 4), or whether nothing on your tailnet can reach it at all. Funnel keeps working either way, because Tailscale hands Funnel visitors to the button page inside this player: no port needs to be open to your
          tailnet for it.</p>
        <div class="alert alert-warning">
          <p class="mb-2"><b>Read this first if you use Tailscale for anything else.</b> These steps change your tailnet's access policy,
            which applies to <b>every</b> device on it, not just this player.</p>
          <ul class="mb-0">
            <li>Step 4 replaces an "everything can reach everything" rule. Your own devices keep reaching each other, but other
              <b>tagged</b> devices you already have (servers, subnet routers, exit nodes, other players) lose access unless you add rules
              for them.</li>
            <li>If you, or someone else, has customized your policy, have whoever knows it make these changes.</li>
            <li>If you installed Tailscale to manage FPP while you're away, choose <b>Keep managing it over Tailscale</b> in step 4.</li>
          </ul>
        </div>
        <ol>
          <li class="mb-3">Open your access policy at <a href="https://login.tailscale.com/admin/acls/file" target="_blank" rel="noopener noreferrer">login.tailscale.com/admin/acls/file</a>.
            <b>Copy everything in it and save it somewhere</b>, so you can paste it back if anything goes wrong.</li>
          <li class="mb-3">Create the tag: in the <code>"tagOwners"</code> section (add the section if there isn't one), add:
            <pre class="border rounded p-2 mt-2 mb-1 rb-pre" id="rb-lock-1">"tag:remote-buttons": ["autogroup:admin"]</pre>
            <button type="button" class="btn btn-sm btn-outline-secondary rb-snippet" data-from="#rb-lock-1">Copy</button></li>
          <li class="mb-3">Let the tag use Funnel: in <code>"nodeAttrs"</code>, add the tag to the entry with <code>"attr": ["funnel"]</code>, so it reads:
            <pre class="border rounded p-2 mt-2 mb-1 rb-pre" id="rb-lock-2">{"target": ["autogroup:member", "tag:remote-buttons"], "attr": ["funnel"]}</pre>
            <button type="button" class="btn btn-sm btn-outline-secondary rb-snippet" data-from="#rb-lock-2">Copy</button>
            <p class="mt-2 mb-1"><b>Optional:</b> if none of your other devices publishes anything with Funnel, let only this player use it,
              so no other device on your tailnet can put something on the internet by mistake. Use this entry instead:</p>
            <pre class="border rounded p-2 mb-1 rb-pre" id="rb-lock-6">{"target": ["tag:remote-buttons"], "attr": ["funnel"]}</pre>
            <button type="button" class="btn btn-sm btn-outline-secondary rb-snippet" data-from="#rb-lock-6">Copy</button></li>
          <li class="mb-3">Make sure no rule lets everything reach everything. A new tailnet's policy has one: in <code>"grants"</code>,
            <code>{"src": ["*"], "dst": ["*"], "ip": ["*"]}</code>, or in <code>"acls"</code>,
            <code>{"action": "accept", "src": ["*"], "dst": ["*:*"]}</code>. Replace it with the matching line below, which lets your own
            devices reach each other but leaves tagged devices out:
            <pre class="border rounded p-2 mt-2 mb-1 rb-pre" id="rb-lock-3">{"src": ["autogroup:member"], "dst": ["autogroup:member"], "ip": ["*"]}</pre>
            <button type="button" class="btn btn-sm btn-outline-secondary rb-snippet" data-from="#rb-lock-3">Copy (grants)</button>
            <pre class="border rounded p-2 mt-2 mb-1 rb-pre" id="rb-lock-4">{"action": "accept", "src": ["autogroup:member"], "dst": ["autogroup:member:*"]}</pre>
            <button type="button" class="btn btn-sm btn-outline-secondary rb-snippet" data-from="#rb-lock-4">Copy (acls)</button>
            <p class="mt-3 mb-1">Then choose one:</p>
            <ul>
              <li class="mb-2"><b>Keep managing it over Tailscale.</b> You (the tailnet's admins) can still open FPP's pages and SSH into
                this player from your own devices, wherever you are. Nobody else on your tailnet, and nobody you share this player
                with, can. Also add this to <code>"grants"</code>:
                <pre class="border rounded p-2 mt-2 mb-1 rb-pre" id="rb-lock-5">{"src": ["autogroup:admin"], "dst": ["tag:remote-buttons"], "ip": ["tcp:80", "tcp:22"]}</pre>
                <button type="button" class="btn btn-sm btn-outline-secondary rb-snippet" data-from="#rb-lock-5">Copy</button></li>
              <li><b>Lock it down completely.</b> Add nothing more. Nothing on your tailnet can reach this player, and you manage FPP
                from your home network only.</li>
            </ul>
            Click <b>Save</b>. Tailscale checks the policy and won't save one with a mistake in it.</li>
          <li class="mb-3">Tag this player: open <a href="https://login.tailscale.com/admin/machines" target="_blank" rel="noopener noreferrer">Machines</a>,
            click <b>⋯</b> next to this player, choose <b>Edit tags</b>, add <code>tag:remote-buttons</code>, and save. The player then belongs
            to your tailnet rather than your account, and its key no longer expires (so Funnel won't stop when it would have). Its name and
            address, and so everyone's links, stay the same. This page shows <b>Locked down</b> once it sees the tag.</li>
          <li>Check it: on your phone, with Wi-Fi off, open someone's link: it should still work. From a computer on your tailnet,
            <code>http://</code><i>this player's Tailscale address</i> should open FPP only if you chose <b>Keep managing it over
            Tailscale</b> and the computer is signed in as an admin. If a link stops working, paste your saved
            policy back and click Save.</li>
        </ol>
      </div>
      <div class="modal-footer">
        <button type="button" class="buttons btn-outline-secondary" data-bs-dismiss="modal">Close</button>
      </div>
    </div></div>
  </div>

  <div class="modal fade" id="rb-bass-guide" tabindex="-1" aria-labelledby="rb-bass-guide-title" aria-hidden="true">
    <div class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-bass-guide-title">Setting up bass reduction (optional)</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
      </div>
      <div class="modal-body">
        <p>Bass reduction lets a button take the bass out of the show's audio, for visitors who play the show so loud that
          it's felt in nearby homes. It uses the EQ in FPP 10's <b>Advanced</b> audio, which takes a one-time change in FPP.
          Only buttons that lower the bass need it.</p>
        <svg class="rb-topo" viewBox="0 0 760 210" role="img" aria-labelledby="rb-bass-desc" xmlns="http://www.w3.org/2000/svg">
          <desc id="rb-bass-desc">The show's audio goes into FPP's output group, through the EQ on your transmitter's sound card,
            then to the FM transmitter or speakers. A bass reduction button turns that EQ's bass down while it is on.</desc>
          <defs>
            <marker id="rb-ar-bass" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path class="f-out" d="M0,0 L10,5 L0,10 z"/></marker>
          </defs>
          <rect class="home" x="8" y="8" width="744" height="194" rx="14"/>
          <text class="t-zone t-home" x="28" y="30">THIS FPP (ADVANCED AUDIO)</text>
          <rect class="box" x="28" y="60" width="140" height="80" rx="10"/>
          <text class="t-label" x="98" y="96" text-anchor="middle">The show</text>
          <text class="t-small t-muted" x="98" y="114" text-anchor="middle">songs, announcements</text>
          <path class="l-out" d="M170,100 L214,100" marker-end="url(#rb-ar-bass)"/>
          <rect class="box" x="218" y="60" width="140" height="80" rx="10"/>
          <text class="t-label" x="288" y="92" text-anchor="middle">Output group</text>
          <text class="t-small t-muted" x="288" y="110" text-anchor="middle">step 3 and 4:</text>
          <text class="t-small t-muted" x="288" y="123" text-anchor="middle">holds your card</text>
          <path class="l-out" d="M360,100 L404,100" marker-end="url(#rb-ar-bass)"/>
          <rect class="part-on" x="408" y="48" width="170" height="104" rx="10"/>
          <text class="t-label t-out" x="493" y="74" text-anchor="middle">Sound card + EQ</text>
          <text class="t-small t-out" x="493" y="94" text-anchor="middle">steps 5 to 7: EQ on, flat</text>
          <text class="t-small t-bold t-out" x="493" y="118" text-anchor="middle">a bass button turns</text>
          <text class="t-small t-bold t-out" x="493" y="131" text-anchor="middle">its bass down, then back</text>
          <path class="l-out" d="M580,100 L624,100" marker-end="url(#rb-ar-bass)"/>
          <rect class="box" x="628" y="60" width="112" height="80" rx="10"/>
          <text class="t-label" x="684" y="92" text-anchor="middle">FM</text>
          <text class="t-label" x="684" y="110" text-anchor="middle">transmitter</text>
          <text class="t-small t-muted" x="684" y="126" text-anchor="middle">or speakers</text>
          <text class="t-small t-muted" x="380" y="186" text-anchor="middle">Input Mixing, the Routing Matrix and the live graph aren't needed for this: leave them as they are.</text>
        </svg>
        <ol class="mt-3">
          <li value="0"><b>Back up first.</b> In FPP, go to <b>Status/Control &gt; FPP Backups</b>, make a backup and download it.
            It holds Media Backend and your sound card choice, but not FPP's Advanced audio groups: if you already use Advanced audio
            with several cards, delays or EQ, also take a screenshot of its Output Audio Groups page.</li>
          <li><b>FPP Settings &gt; Audio/Video</b>: set <b>Media Backend</b> to <b>Advanced (Full PipeWire)</b>.</li>
          <li><b>Reboot</b> FPP.</li>
          <li>Under <b>PipeWire Audio</b>, click <b>Configure Output Audio Groups</b>.</li>
          <li><b>Check which sound card is in the group.</b> The first time, FPP makes a group with the card you had chosen in Simple
            mode. If you used Advanced audio before, FPP keeps that old group, which may hold a different card: make sure the card
            that feeds your transmitter or speakers is in it.</li>
          <li>Click <b>EQ</b> on that card's row.</li>
          <li>Tick <b>Parametric EQ</b>, and leave the bands flat: Remote Buttons does the turning down. The EQ button turns blue.</li>
          <li>Click <b>Save &amp; Apply</b>. The audio stops for a moment while FPP restarts it, so do this while the show is off.
            Then play a song and check it sounds as before.</li>
        </ol>
        <div class="d-flex align-items-center gap-2 mb-2">
          <h6 class="mb-0 me-auto">What Remote Buttons sees now</h6>
          <button type="button" class="btn btn-sm btn-outline-primary" id="rb-bass-guide-recheck">Check again</button>
        </div>
        <ul class="list-group mb-3" id="rb-bass-guide-steps"></ul>
        <p class="mb-1"><b>To undo the setup</b>, set Media Backend back to <b>Simple</b> and reboot. Simple mode ignores the Advanced
          settings, so your audio is as it was. Restoring your FPP backup does the same.</p>
        <p class="mb-0 text-body-secondary">Remote Buttons changes FPP's EQ only while a reduction is on, through FPP's own API, and
          never saves it: your saved EQ is what "normal" goes back to.</p>
      </div>
      <div class="modal-footer">
        <button type="button" class="buttons btn-outline-secondary" data-bs-dismiss="modal">Close</button>
      </div>
    </div></div>
  </div>

  <div class="modal fade" id="rb-topology" tabindex="-1" aria-labelledby="rb-topology-title" aria-hidden="true">
    <div class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-topology-title">How Tailscale Funnel connects your buttons to the internet</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
      </div>
      <div class="modal-body">
        <svg class="rb-topo" viewBox="0 0 760 360" role="img" aria-labelledby="rb-topo-desc" xmlns="http://www.w3.org/2000/svg">
          <desc id="rb-topo-desc">This FPP connects out to Tailscale and keeps the connection open. A neighbor's phone opens their link at
            Tailscale, which sends the request back down that connection to the button page only. Nothing comes in through the router.</desc>
          <defs>
            <marker id="rb-ar-out" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path class="f-out" d="M0,0 L10,5 L0,10 z"/></marker>
            <marker id="rb-ar-in" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path class="f-visit" d="M0,0 L10,5 L0,10 z"/></marker>
          </defs>

          <text class="t-zone" x="16" y="22">THE INTERNET</text>
          <rect class="home" x="470" y="8" width="282" height="344" rx="14"/>
          <text class="t-zone t-home" x="490" y="30">YOUR HOME</text>

          <!-- the router: closed -->
          <rect class="router" x="460" y="44" width="18" height="300" rx="3"/>
          <text class="t-small t-bold" x="452" y="236" text-anchor="end">YOUR ROUTER</text>
          <text class="t-small" x="452" y="249" text-anchor="end">no ports opened</text>

          <!-- Tailscale -->
          <path class="cloud" d="M232,118 C200,118 196,80 226,76 C228,48 272,40 288,60 C300,34 356,36 362,64 C396,58 408,94 388,108 C398,132 356,142 342,126 C326,144 262,142 254,124 C246,128 236,126 232,118 z"/>
          <text class="t-cloud" x="300" y="94" text-anchor="middle">Tailscale</text>
          <text class="t-cloud" x="300" y="111" text-anchor="middle">Funnel</text>
          <text class="t-small" x="300" y="160" text-anchor="middle">https://your-player.your-tailnet.ts.net</text>
          <text class="t-small t-muted" x="300" y="173" text-anchor="middle">gives visitors a secure HTTPS address</text>

          <!-- the neighbor's phone -->
          <rect class="phone" x="40" y="62" width="40" height="70" rx="7"/><rect class="phone-screen" x="46" y="72" width="28" height="48" rx="2"/>
          <text class="t-label" x="60" y="150" text-anchor="middle">Neighbor</text>
          <text class="t-small t-muted" x="60" y="164" text-anchor="middle">anywhere, on Wi-Fi</text>
          <text class="t-small t-muted" x="60" y="176" text-anchor="middle">or mobile data</text>

          <!-- the player -->
          <rect class="box" x="560" y="96" width="176" height="150" rx="10"/>
          <text class="t-label" x="648" y="120" text-anchor="middle">This FPP</text>
          <rect class="part-on" x="574" y="132" width="148" height="44" rx="6"/>
          <text class="t-small t-bold t-out" x="648" y="150" text-anchor="middle">Button page</text>
          <text class="t-small t-out" x="648" y="165" text-anchor="middle">published, port 8098</text>
          <rect class="part-off" x="574" y="186" width="148" height="48" rx="6"/>
          <text class="t-small t-bold t-muted" x="648" y="204" text-anchor="middle">FPP's own pages, SSH,</text>
          <text class="t-small t-muted" x="648" y="217" text-anchor="middle">the rest of your network:</text>
          <text class="t-small t-muted" x="648" y="229" text-anchor="middle">never published</text>

          <!-- 1. FPP connects out and keeps the line open -->
          <path class="l-out" d="M560,120 C500,100 460,86 410,84" marker-end="url(#rb-ar-out)"/>
          <text class="t-step t-out" x="618" y="62" text-anchor="middle">① This FPP connects OUT</text>
          <text class="t-small t-out" x="618" y="76" text-anchor="middle">encrypted, and keeps the line open</text>

          <!-- 2. the phone opens the link -->
          <path class="l-visit" d="M86,96 L212,96" marker-end="url(#rb-ar-in)"/>
          <text class="t-step t-visit" x="148" y="86" text-anchor="middle">② opens their link</text>

          <!-- 3. the request comes back down the same line -->
          <path class="l-back" d="M372,134 C430,170 490,168 570,158" marker-end="url(#rb-ar-out)"/>
          <text class="t-step t-out" x="330" y="200" text-anchor="middle">③ Tailscale sends it back down</text>
          <text class="t-small t-out" x="330" y="214" text-anchor="middle">that same line, to the button page only</text>

          <!-- nothing comes in directly -->
          <path class="l-blocked" d="M86,300 L446,300"/>
          <text class="t-blocked" x="452" y="306" text-anchor="end">✕</text>
          <text class="t-small t-bold t-bad" x="250" y="290" text-anchor="middle">Connections from the internet straight to your home</text>
          <text class="t-small t-bad" x="250" y="320" text-anchor="middle">stay blocked by your router, as they are today</text>
        </svg>
        <ul class="mt-3 mb-0">
          <li><b>Your FPP starts the connection</b>, from inside your home, and keeps it open. Nothing is opened on your router, so it also works
            with Starlink, cellular and other internet services that block incoming connections.</li>
          <li><b>Visitors reach Tailscale, not your home.</b> Tailscale passes their request down the connection your FPP opened. Visitors
            don't join your tailnet, and Tailscale only sees requests for the button page.</li>
          <li><b>Only the button page is published.</b> FPP's own pages, SSH and everything else on your network stay private.</li>
          <li><b>Each person needs their own link.</b> The address on its own always shows "Not found"; a link adds that person's private code.</li>
          <li><b>The safety switch</b> takes the button page off the internet if traffic gets heavy, so the show keeps running.</li>
        </ul>
      </div>
    </div></div>
  </div>

  <div class="modal fade" id="rb-topology-pf" tabindex="-1" aria-labelledby="rb-topology-pf-title" aria-hidden="true">
    <div class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-topology-pf-title">How port forwarding connects your buttons to the internet</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
      </div>
      <div class="modal-body">
        <svg class="rb-topo" viewBox="0 0 760 360" role="img" aria-labelledby="rb-topo-pf-desc" xmlns="http://www.w3.org/2000/svg">
          <desc id="rb-topo-pf-desc">This FPP keeps a DNS name pointed at your home. A neighbor's phone looks up that name, then connects straight
            to your home. A rule you add on your router passes one port to the button page on this FPP. Every other port stays closed.</desc>
          <defs>
            <marker id="rb-pf-ar-out" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path class="f-out" d="M0,0 L10,5 L0,10 z"/></marker>
            <marker id="rb-pf-ar-in" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path class="f-visit" d="M0,0 L10,5 L0,10 z"/></marker>
          </defs>

          <text class="t-zone" x="16" y="22">THE INTERNET</text>
          <rect class="home" x="470" y="8" width="282" height="344" rx="14"/>
          <text class="t-zone t-home" x="490" y="30">YOUR HOME</text>

          <!-- the router: one rule, added by the owner -->
          <rect class="router" x="460" y="44" width="18" height="110" rx="3"/>
          <rect class="router-open" x="459" y="160" width="20" height="30" rx="3"/>
          <rect class="router" x="460" y="196" width="18" height="148" rx="3"/>
          <text class="t-small t-bold" x="452" y="236" text-anchor="end">YOUR ROUTER</text>
          <text class="t-small t-bold t-warn" x="452" y="250" text-anchor="end">You add one rule here:</text>
          <text class="t-small t-warn" x="452" y="263" text-anchor="end">one port → this FPP</text>

          <!-- the DNS name -->
          <path class="cloud" d="M232,118 C200,118 196,80 226,76 C228,48 272,40 288,60 C300,34 356,36 362,64 C396,58 408,94 388,108 C398,132 356,142 342,126 C326,144 262,142 254,124 C246,128 236,126 232,118 z"/>
          <text class="t-cloud" x="300" y="94" text-anchor="middle">DuckDNS</text>
          <text class="t-small t-muted" x="300" y="110" text-anchor="middle">(or your DNS)</text>
          <text class="t-small" x="300" y="28" text-anchor="middle">myshow.duckdns.org → your home's address</text>

          <!-- the neighbor's phone -->
          <rect class="phone" x="40" y="140" width="40" height="70" rx="7"/><rect class="phone-screen" x="46" y="150" width="28" height="48" rx="2"/>
          <text class="t-label" x="60" y="228" text-anchor="middle">Neighbor</text>
          <text class="t-small t-muted" x="60" y="242" text-anchor="middle">anywhere, on Wi-Fi</text>
          <text class="t-small t-muted" x="60" y="254" text-anchor="middle">or mobile data</text>

          <!-- the player -->
          <rect class="box" x="560" y="120" width="176" height="150" rx="10"/>
          <text class="t-label" x="648" y="142" text-anchor="middle">This FPP</text>
          <rect class="part-on" x="574" y="152" width="148" height="46" rx="6"/>
          <text class="t-small t-bold t-out" x="648" y="171" text-anchor="middle">Button page</text>
          <text class="t-small t-out" x="648" y="186" text-anchor="middle">HTTPS, one port</text>
          <rect class="part-off" x="574" y="208" width="148" height="50" rx="6"/>
          <text class="t-small t-bold t-muted" x="648" y="226" text-anchor="middle">FPP's own pages, SSH,</text>
          <text class="t-small t-muted" x="648" y="239" text-anchor="middle">the rest of your network:</text>
          <text class="t-small t-muted" x="648" y="251" text-anchor="middle">not reachable</text>

          <!-- 1. FPP keeps the name current -->
          <path class="l-back" d="M600,120 C570,70 470,62 408,80" marker-end="url(#rb-pf-ar-out)"/>
          <text class="t-step t-out" x="648" y="62" text-anchor="middle">① This FPP keeps the name</text>
          <text class="t-small t-out" x="648" y="76" text-anchor="middle">pointed at your home, every 5 minutes</text>

          <!-- 2. the phone looks up the name -->
          <path class="l-visit" d="M66,136 C80,104 150,96 214,96" stroke-dasharray="5 4" marker-end="url(#rb-pf-ar-in)"/>
          <text class="t-step t-visit" x="110" y="92" text-anchor="middle">② looks up the name</text>

          <!-- 3. and connects straight to the home -->
          <path class="l-visit" d="M86,175 L572,175" marker-end="url(#rb-pf-ar-in)"/>
          <text class="t-step t-visit" x="270" y="166" text-anchor="middle">③ connects straight to your home</text>
          <text class="t-small t-visit" x="270" y="192" text-anchor="middle">HTTPS, through the rule you added</text>

          <!-- every other port -->
          <path class="l-blocked" d="M86,310 L446,310"/>
          <text class="t-blocked" x="452" y="316" text-anchor="end">✕</text>
          <text class="t-small t-bold t-bad" x="250" y="300" text-anchor="middle">Every other port into your home</text>
          <text class="t-small t-bad" x="250" y="330" text-anchor="middle">stays closed by your router, as it is today</text>
        </svg>
        <ul class="mt-3 mb-0">
          <li><b>Your router is your job.</b> Port forwarding is a setting in your home router, not in FPP: you add one rule that sends the button page's port
            to this FPP, and keep it working (reserve this FPP's address in the router, and add the rule again if you replace the router).
            This plugin can't see or change your router; it shows the rule to add and lets you test it.</li>
          <li><b>Visitors connect straight to your home</b>, with no company in between. Your home's internet address becomes public under the name.</li>
          <li><b>Some internet providers block incoming connections.</b> Starlink, T-Mobile and Verizon home internet, and some fiber and cable plans,
            share one internet address among many homes, so nothing on the internet can start a connection to yours, whatever your router says.
            If yours does, choose Tailscale Funnel or Cloudflare Tunnel instead: with those, your FPP connects out, so nothing has to come in.</li>
          <li><b>Only the button page is on that port</b>, always with HTTPS. FPP's own pages stay on your home network.</li>
          <li><b>Each person needs their own link.</b> The address on its own always shows "Not found"; a link adds that person's private code.</li>
          <li><b>The safety switch</b> closes the port if traffic gets heavy, so the show keeps running.</li>
        </ul>
      </div>
    </div></div>
  </div>
  <div class="modal fade" id="rb-topology-cf" tabindex="-1" aria-labelledby="rb-topology-cf-title" aria-hidden="true">
    <div class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable"><div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="rb-topology-cf-title">How Cloudflare Tunnel connects your buttons to the internet</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
      </div>
      <div class="modal-body">
        <svg class="rb-topo" viewBox="0 0 760 360" role="img" aria-labelledby="rb-topo-cf-desc" xmlns="http://www.w3.org/2000/svg">
          <desc id="rb-topo-cf-desc">This FPP connects out to Cloudflare and keeps the connection open. A neighbor's phone opens their link on
            your domain at Cloudflare, which sends the request back down that connection to the button page only. Nothing comes in through the router.</desc>
          <defs>
            <marker id="rb-cf-ar-out" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path class="f-out" d="M0,0 L10,5 L0,10 z"/></marker>
            <marker id="rb-cf-ar-in" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path class="f-visit" d="M0,0 L10,5 L0,10 z"/></marker>
          </defs>

          <text class="t-zone" x="16" y="22">THE INTERNET</text>
          <rect class="home" x="470" y="8" width="282" height="344" rx="14"/>
          <text class="t-zone t-home" x="490" y="30">YOUR HOME</text>

          <!-- the router: closed -->
          <rect class="router" x="460" y="44" width="18" height="300" rx="3"/>
          <text class="t-small t-bold" x="452" y="236" text-anchor="end">YOUR ROUTER</text>
          <text class="t-small" x="452" y="249" text-anchor="end">no ports opened</text>

          <!-- Cloudflare -->
          <path class="cloud" d="M232,118 C200,118 196,80 226,76 C228,48 272,40 288,60 C300,34 356,36 362,64 C396,58 408,94 388,108 C398,132 356,142 342,126 C326,144 262,142 254,124 C246,128 236,126 232,118 z"/>
          <text class="t-cloud" x="300" y="94" text-anchor="middle">Cloudflare</text>
          <text class="t-cloud" x="300" y="111" text-anchor="middle">Tunnel</text>
          <text class="t-small" x="300" y="160" text-anchor="middle">https://lights.your-domain.com</text>
          <text class="t-small t-muted" x="300" y="173" text-anchor="middle">your domain, with Cloudflare's HTTPS</text>

          <!-- the neighbor's phone -->
          <rect class="phone" x="40" y="62" width="40" height="70" rx="7"/><rect class="phone-screen" x="46" y="72" width="28" height="48" rx="2"/>
          <text class="t-label" x="60" y="150" text-anchor="middle">Neighbor</text>
          <text class="t-small t-muted" x="60" y="164" text-anchor="middle">anywhere, on Wi-Fi</text>
          <text class="t-small t-muted" x="60" y="176" text-anchor="middle">or mobile data</text>

          <!-- the player -->
          <rect class="box" x="560" y="96" width="176" height="150" rx="10"/>
          <text class="t-label" x="648" y="120" text-anchor="middle">This FPP</text>
          <rect class="part-on" x="574" y="132" width="148" height="44" rx="6"/>
          <text class="t-small t-bold t-out" x="648" y="150" text-anchor="middle">Button page</text>
          <text class="t-small t-out" x="648" y="165" text-anchor="middle">published, port 8098</text>
          <rect class="part-off" x="574" y="186" width="148" height="48" rx="6"/>
          <text class="t-small t-bold t-muted" x="648" y="204" text-anchor="middle">FPP's own pages, SSH,</text>
          <text class="t-small t-muted" x="648" y="217" text-anchor="middle">the rest of your network:</text>
          <text class="t-small t-muted" x="648" y="229" text-anchor="middle">not published</text>

          <!-- 1. FPP connects out and keeps the line open -->
          <path class="l-out" d="M560,120 C500,100 460,86 410,84" marker-end="url(#rb-cf-ar-out)"/>
          <text class="t-step t-out" x="618" y="62" text-anchor="middle">① This FPP connects OUT</text>
          <text class="t-small t-out" x="618" y="76" text-anchor="middle">encrypted, and keeps the line open</text>

          <!-- 2. the phone opens the link -->
          <path class="l-visit" d="M86,96 L212,96" marker-end="url(#rb-cf-ar-in)"/>
          <text class="t-step t-visit" x="148" y="86" text-anchor="middle">② opens their link</text>

          <!-- 3. the request comes back down the same line -->
          <path class="l-back" d="M372,134 C430,170 490,168 570,158" marker-end="url(#rb-cf-ar-out)"/>
          <text class="t-step t-out" x="330" y="200" text-anchor="middle">③ Cloudflare sends it back down</text>
          <text class="t-small t-out" x="330" y="214" text-anchor="middle">that same line, to the button page only</text>

          <!-- nothing comes in directly -->
          <path class="l-blocked" d="M86,300 L446,300"/>
          <text class="t-blocked" x="452" y="306" text-anchor="end">✕</text>
          <text class="t-small t-bold t-bad" x="250" y="290" text-anchor="middle">Connections from the internet straight to your home</text>
          <text class="t-small t-bad" x="250" y="320" text-anchor="middle">stay blocked by your router, as they are today</text>
        </svg>
        <ul class="mt-3 mb-0">
          <li><b>Your FPP starts the connection</b>, from inside your home, and keeps it open. Nothing is opened on your router, so it also works
            with Starlink, cellular and other internet services that block incoming connections.</li>
          <li><b>Visitors reach Cloudflare, not your home.</b> Your domain points at Cloudflare, which passes their request down the
            connection your FPP opened. Your home's address isn't revealed.</li>
          <li><b>Only the button page is published</b>, as long as the tunnel's only public hostname points to <code>127.0.0.1:8098</code>.
            The routes are set in your Cloudflare account; this plugin shows them and stops the tunnel if it publishes anything else,
            such as FPP's own pages. The tunnel is also blocked from the rest of your home network.</li>
          <li><b>Each person needs their own link.</b> The address on its own always shows "Not found"; a link adds that person's private code.</li>
          <li><b>The safety switch</b> takes the button page off the internet if traffic gets heavy, so the show keeps running.</li>
        </ul>
      </div>
    </div></div>
  </div>
</div>
<script type="text/javascript" src="<?php echo rbAsset('remote-buttons.js'); ?>"></script>
