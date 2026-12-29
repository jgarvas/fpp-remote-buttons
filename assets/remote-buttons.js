/* Remote Buttons: the owner's settings page. content.php loads it, with a version in the address
 * so an update is never hidden behind a cached copy. Does nothing without the page's #rb element.
 * The server checks everything again when saving; this page only helps the owner get it right. */
(function () {
  'use strict';
  var API = '/api/plugin/fpp-remote-buttons/';
  var state = null;      // the last reply from GET state
  var draft = null;      // the settings being edited
  var editing = null;    // {index, button} while the button editor is open
  var lists = {playlists: [], music: [], commands: [], effects: [], aaSlots: null, bass: null};

  var TYPES = {
    announce: {name: 'Announcement', risk: 'safe', help: 'Plays an audio file over the show. Either ducks the show (lowers the show volume while the announcement plays, so the announcement stands out) or tape-stops it.'},
    aa: {name: 'Announcement Assistant slot', risk: 'safe', help: 'Plays one of your Announcement Assistant slots.'},
    pause: {name: 'Pause the show', risk: 'safe', help: 'Lights and music go dark for some minutes, then the show continues where it left off. While paused, this button becomes "Resume show now".'},
    resume: {name: 'Resume the show (old)', risk: 'safe', help: 'No longer needed: pause and playlist buttons become "Resume show now" by themselves while they run.'},
    playlist: {name: 'Play a playlist', risk: 'caution', help: 'Interrupts the show with a playlist; the show continues when it ends. While it plays, this button becomes "Resume show now".'},
    stop: {name: 'Stop the show', risk: 'caution', help: 'Ends the show for tonight.'},
    bass: {name: 'Bass reduction', risk: 'safe', help: 'Turns the bass down in the show\'s audio, for visitors who play the show so loud that it\'s felt in nearby homes. While it\'s on, this button becomes "Restore normal bass". Needs FPP\'s EQ set up once (see the setup guide).'},
    effect: {name: 'Turn an effect on or off', risk: 'caution', help: 'Turns one of FPP\'s effects on, off, or the other way from how it is now. An effect that is turned on loops in the background, over whatever else is playing, until it is turned off.'},
    command: {name: 'FPP command', risk: 'caution', help: 'Runs one FPP command. FPP does not report whether it worked.'},
    offline: {name: 'Emergency off: take buttons off the internet', risk: 'caution', help: 'Turns off remote access (Tailscale Funnel, Cloudflare Tunnel or port forwarding) until you click Make public on the Remote access tab. The show keeps running, and links still work on your home network. Always sends a high-priority alert. Only allowed in a profile that has a PIN.'}
  };
  // Same list as ALLOWED_COMMANDS in remote_buttons/actions.py: the only FPP commands a button may run.
  var ALLOWED_COMMANDS = [
    'Start Playlist', 'Start Playlist At Item', 'Start Playlist At Random Item', 'Insert Playlist After Current',
    'Insert Playlist Immediate', 'Insert Random Item From Playlist', 'Next Playlist Item', 'Prev Playlist Item',
    'Restart Playlist Item', 'Pause Playlist', 'Resume Playlist', 'Toggle Playlist',
    'Set Playlist Repeat', 'Stop Gracefully', 'Stop Now', 'Start Next Scheduled Item',
    'Extend Schedule', 'Effect Start', 'Effect Stop', 'Effects Stop',
    'FSEQ Effect Start', 'FSEQ Effect Stop', 'All Lights Off', 'Overlay Model Clear',
    'Overlay Model Effect', 'Overlay Model Fill', 'Overlay Model State', 'Outputs Off',
    'Outputs On', 'Play Media', 'Stop Media', 'Stop All Media',
    'Stop Media Slot', 'Set Slot Volume', 'Volume Set', 'Volume Adjust',
    'Volume Increase', 'Volume Decrease', 'Announcement Assistant - Play', 'Announcement Assistant - Stop'
  ];

  function esc(v) {
    return String(v === undefined || v === null ? '' : v).replace(/[&<>"']/g, function (c) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
  }
  function toast(msg, bad) {
    if ($.jGrowl) { $.jGrowl(msg, {themeState: bad ? 'danger' : 'success'}); } else if (bad) { alert(msg); }
  }
  function call(method, endpoint, body) {
    // X-Remote-Buttons: the API refuses changes without it, so other web sites can't make them (api.php).
    return $.ajax({url: API + endpoint, method: method, contentType: 'application/json', dataType: 'json',
                   headers: {'X-Remote-Buttons': '1'},
                   data: body === undefined ? undefined : JSON.stringify(body)})
      .then(function (r) {
        if (r && r.ok === false) { return $.Deferred().reject(r.error || 'Something went wrong.'); }
        return r;
      }, function (xhr) {
        // FPP answered but refused (a 403 or 404 from api.php carries its reason): show that reason.
        var r = xhr && xhr.responseJSON;
        if (r && r.error) { return $.Deferred().reject(r.error); }
        if (xhr && xhr.status) { return $.Deferred().reject('FPP answered with an error (HTTP ' + xhr.status + '). Try reloading this page.'); }
        return $.Deferred().reject('No answer from FPP. Is it running?');
      });
  }
  function fail(msg) { toast(msg, true); }
  function slug(text, taken) {
    var base = String(text).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'item';
    var id = base, n = 2;
    while (taken.indexOf(id) >= 0) { id = base + '-' + n++; }
    return id;
  }
  var unsaved = false;
  function dirty(on) {
    unsaved = on;
    $('#rb-save').prop('disabled', !on);
    $('#rb-dirty').prop('hidden', !on);
    if (state) { renderChecklist(); }
  }
  // An (i) next to a setting, the same as rbInfo() in content.php.
  // FPP's own help icon with the explanation in a tooltip on hover (or keyboard focus), like FPP's
  // settings pages. The word joiner keeps it on the line of the label's last word. Same as rbInfo() in content.php.
  function info(text) {
    return '&#8288;<span class="rb-info" tabindex="0" role="img" aria-label="About this setting: ' + esc(text) +
      '" data-bs-toggle="tooltip" data-bs-placement="auto" data-bs-title="' + esc(text) + '">' +
      '<img src="/images/redesign/help-icon.svg" class="icon-help" alt=""></span>';
  }
  // Tooltips for icons drawn after the page loaded (FPP sets up only those there at load).
  function dropTips(where) {
    $(where).find('.rb-info').each(function () {
      var t = window.bootstrap && bootstrap.Tooltip.getInstance(this);
      if (t) { t.dispose(); }
    });
  }

  // Loading

  function load(reply) {
    state = reply;
    $('#rb-examples').prop('hidden', !!(reply.dismissed || {}).examples);
    $('#rb-profile-examples').prop('hidden', !!(reply.dismissed || {}).profiles);
    draft = JSON.parse(JSON.stringify(reply.settings));
    draft.links = reply.links.map(function (l) { var c = $.extend({}, l); delete c.token; return c; });
    $('#rb-error').prop('hidden', true);
    renderAll();
    dirty(false);
  }
  function refresh() {
    return call('GET', 'state').then(load, function (msg) {
      $('#rb-error').text(msg).prop('hidden', false);
    });
  }
  function loadLists() {
    $.getJSON('/api/playlists').done(function (r) { lists.playlists = r || []; });
    $.getJSON('/api/effects').done(function (r) {
      lists.effects = (r || []).map(function (e) { return String(e).replace(/\.eseq$/i, ''); });
    });
    $.getJSON('/api/files/music').done(function (r) {
      lists.music = ((r && r.files) || []).map(function (f) { return f.name; });
      if (draft) { renderButtons(); renderChecklist(); }
    });
    $.getJSON('/api/commands').done(function (r) {
      lists.commands = (r || []).map(function (c) { return c.name; }).filter(function (n) { return ALLOWED_COMMANDS.indexOf(n) >= 0; });
    });
    $.getJSON('/api/plugin/fpp-AnnouncementAssistant/slots').done(function (r) { lists.aaSlots = r; });
    loadBass();
    loadNow();
  }

  function renderAll() {
    renderPage();
    renderButtons();
    renderProfiles();
    renderLinks();
    renderAlerts();
    renderRemote();
    renderAdvanced();
  }

  // Button page tab

  function renderPage() {
    var badge = $('#rb-status');
    if (state.running) {
      badge.text('Running').attr('class', 'badge text-bg-success');
    } else if (state.enabled && state.fppd === false) {
      badge.text('Waiting for FPP to start').attr('class', 'badge text-bg-secondary');
    } else if (state.enabled && startup && !startup.done) {
      badge.text('Turning on…').attr('class', 'badge text-bg-info');
    } else if (state.enabled) {
      badge.text('Starting… or failed: see the plugin log').attr('class', 'badge text-bg-warning');
    } else {
      badge.text('Stopped').attr('class', 'badge text-bg-secondary');
    }
    // After a Reinstall or an FPP upgrade the page is off whatever the saved setting says: the switch
    // shows that and waits, and Turn back on (above) is the one control until then.
    var waiting = !!state.restore_pending;
    $('#rb-onoff').text(waiting && state.enabled ? 'off until you click Turn back on' : state.enabled ? 'on' : 'off');
    $('#rb-restore').prop('hidden', !waiting);
    if (waiting) { badge.text('Waiting: Turn back on').attr('class', 'badge text-bg-warning'); }
    $('#rb-enabled').prop('checked', state.enabled && !waiting).prop('disabled', waiting);
    renderChecklist();
    $('#rb-port').val(state.port);
    $('#rb-title').val(draft.title || '');
    $('#rb-notice').val(draft.notice || '');
    $('#rb-days').val(draft.log_days || 30);
    var hours = draft.hours;
    $('#rb-hours-on').prop('checked', !!hours);
    $('#rb-hours-start').val(hours ? hours.start : '17:00').prop('disabled', !hours);
    $('#rb-hours-end').val(hours ? hours.end : '23:00').prop('disabled', !hours);
  }
  var BASS_GUIDE = '!bass-guide';     // a Status checklist row whose button opens the guide below
  // The bass reduction setup guide's live checklist (content.php, #rb-bass-guide).
  function renderGuideSteps() {
    var b = lists.bass, st = (b && b.steps) || {};
    var rows = [['advanced', 'Media Backend is Advanced (Full PipeWire)'], ['eq_on', 'A sound card in an output group has its EQ turned on'],
                ['applied', 'The EQ is applied (Save & Apply)'], ['running', 'FPP\'s audio is running the EQ']];
    var html = !b ? '<li class="list-group-item">Checking FPP\'s audio settings…</li>' : rows.map(function (r) {
      return '<li class="list-group-item rb-check"><span class="rb-check-icon">' +
        (st[r[0]] ? '<span class="text-success fw-bold">✓</span>' : '<span class="text-body-secondary">○</span>') + '</span>' +
        '<span class="rb-check-text">' + esc(r[1]) + '</span></li>';
    }).join('') + '<li class="list-group-item">' + (b.ready ? '<b>Ready.</b> Bass reduction works on ' +
      esc((b.cards || []).map(function (c) { return c.name; }).join(', ')) + '.' : esc(b.reason)) + '</li>';
    $('#rb-bass-guide-steps').html(html);
  }

  // Status tab: what's set up and what still needs doing, each with a link to the right tab.
  function renderChecklist() {
    var items = [];
    // tab: the tab its button goes to, or BASS_GUIDE for a button that opens the bass setup guide.
    var add = function (kind, text, tab, tabName) {
      items.push({kind: kind, text: text, tab: tab, tabName: tabName});
    };
    if (unsaved) { add('todo', 'You have unsaved changes. Click <b>Save changes</b> at the top.'); }
    if (state.restore_pending) {
      add('todo', 'Waiting for you to click <b>Turn back on</b> (above), after a Reinstall or an FPP upgrade.');
    } else if (!state.enabled) {
      add('todo', 'Remote Buttons is off. Turn it on with the switch above.');
    } else if (!state.running && state.fppd === false) {
      add('info', 'FPP is stopped, so the button page and remote access are off too. They come back when FPP starts.');
    } else if (!state.running && startup && !startup.done) {
      add('info', 'Remote Buttons is turning on (see the progress above).');
    } else if (!state.running) {
      add('warn', 'Remote Buttons is starting, or failed to start. If this stays, see the plugin log (Help &gt; Logs).');
    } else {
      add('done', 'Remote Buttons is on (switch above), and people can use their buttons.');
    }
    if (state.fpp_mode === 'remote') {
      // Review follow-up: Remote mode isn't supported yet. The show's player runs the show, so pause and
      // stop pressed here do nothing to it, and the plugin can't see an announcement start.
      add('warn', '<b>This FPP is in Remote mode.</b> Remote Buttons is meant for the show\'s main player (FPP in Player mode). ' +
          'Here, announcements play, but the plugin can\'t tell when they start, and pause and stop don\'t apply to the show. ' +
          'Install Remote Buttons on your player instead.');
    }
    var n = draft.buttons.length;
    if (n) { add('done', n + ' button' + (n === 1 ? '' : 's') + '.', 'buttons', 'Buttons'); }
    else { add('todo', 'Add at least one button.', 'buttons', 'Buttons'); }
    var noFile = draft.buttons.filter(missingFile);
    if (noFile.length) {
      add('todo', noFile.length + (noFile.length === 1 ? ' announcement needs an audio file' : ' announcements need an audio file') +
          ' (' + noFile.map(function (b) { return '"' + esc(b.label) + '"'; }).join(', ') + '). People don\'t see ' +
          (noFile.length === 1 ? 'it' : 'them') + ' until you upload one in FPP\'s File Manager and choose it in the button.', 'buttons', 'Buttons');
    }
    var people = draft.links.length;
    if (!people) {
      add('todo', 'Create at least one person, so they get a link to their buttons.', 'people', 'People &amp; links');
    } else {
      add('done', people + (people === 1 ? ' person has' : ' people have') + ' a link.', 'people', 'People &amp; links');
      var empty = draft.profiles.filter(function (p) {
        return !(p.buttons || []).length && draft.links.some(function (l) { return l.profile === p.id; });
      });
      empty.forEach(function (p) {
        add('warn', 'The profile "' + esc(p.name) + '" has no buttons, so its people see an empty page.', 'people', 'People &amp; links');
      });
    }
    var r = remote;
    if (r) {
      var safe = r.safety || {}, mode = accessMode(r), RA = '<b>Remote access:</b> ';
      var how = {cloudflare: 'your Cloudflare tunnel', portforward: 'port forwarding'}[mode] || 'Tailscale Funnel';
      var wantOn = {cloudflare: r.want.cloudflare, portforward: r.want.portforward}[mode];
      if (mode === 'tailscale') { wantOn = r.want.funnel; }
      // What is actually still published, not what the settings ask for: a turn-off can take a
      // moment, or fail (apply.sh then tries again every minute and says why).
      var fun = r.funnel || {}, cft = r.cloudflare || {}, stillOn = [];
      if (fun.on && (safe.tripped || !state.enabled || !r.want.funnel || mode !== 'tailscale')) { stillOn.push('Tailscale Funnel'); }
      if (cft.on && (safe.tripped || !state.enabled || !r.want.cloudflare || mode !== 'cloudflare')) { stillOn.push('your Cloudflare tunnel'); }
      var offErr = fun.off_error || cft.stop_error;
      if (stillOn.length || offErr) {
        add('warn', RA + '<b>still on the internet</b>' + (stillOn.length ? ' through ' + stillOn.join(' and ') : '') + '. ' +
            esc(offErr || 'It is being turned off; this updates when it is.'), 'remote', 'Remote access');
      } else if (mode === 'home' && !wantsInternet) {
        add('info', RA + 'not set up <span class="rb-muted">(links only work on your home network)</span>', 'remote', 'Remote access');
      } else if (safe.tripped && wantOn) {
        add('warn', RA + 'turned off ' + offBy(safe) + ' <span class="rb-muted">(links only work on your home network)</span>. ' +
            esc(safe.reason || ''), 'remote', 'Remote access');
      } else if (publicUrl(r) && state.enabled) {
        add('done', RA + 'connected through ' + how + ' <span class="rb-muted">(links work from the internet)</span>', 'remote', 'Remote access');
        if (mode === 'cloudflare' && (r.cloudflare.others || []).length) {
          add('warn', 'Your Cloudflare tunnel also publishes something other than the button page.', 'remote', 'Remote access');
        }
      } else if (!state.enabled) {
        add('info', RA + 'set up through ' + how + ', inactive while Remote Buttons is off <span class="rb-muted">(links don\'t work anywhere)</span>', 'remote', 'Remote access');
      } else {
        add('todo', RA + 'not connected. Finish setting up ' + MODE_NAME[mode] + ' <span class="rb-muted">(until then, links only work on your home network)</span>', 'remote', 'Remote access');
      }
    }
    var pfc = r && r.portforward && r.portforward.port_changed;
    if (pfc && accessMode(r) === 'portforward' && !(r.portforward.last_visit >= pfc.at)) {
      add('warn', '<b>You changed the port forwarding port to ' + esc(pfc.port) + '.</b> Change the rule on your router to port ' +
          esc(pfc.port) + ' (it was ' + esc(pfc.from) + '), then test it. Everyone\'s link changed too: send each person their new ' +
          'link from People &amp; links.', 'remote', 'Remote access');
    }
    // Bass reduction is optional, so it never makes the list look unfinished, unless a button uses it
    // and FPP's EQ isn't working for it any more (those buttons are hidden or do nothing then).
    if (lists.bass) {
      var bassUsers = draft.buttons.filter(usesBass);
      if (lists.bass.ready) {
        add('done', 'Bass reduction is ready <span class="rb-muted">(' + esc((lists.bass.cards || []).map(function (c) { return c.name; }).join(', ')) + ')</span>.', BASS_GUIDE, 'Setup guide');
      } else if (bassUsers.length) {
        add('warn', '<b>Bass reduction isn\'t working</b>, so ' + bassUsers.map(function (b) { return '"' + esc(b.label) + '"'; }).join(', ') +
            ' can\'t turn the bass down. ' + esc(lists.bass.reason), BASS_GUIDE, 'Fix');
      } else {
        add('info', 'Bass reduction isn\'t set up <span class="rb-muted">(optional; only needed for buttons that lower the bass)</span>.', BASS_GUIDE, 'Set up');
      }
    }
    if (state.pushover) { add('done', 'Phone alerts are on.', 'alerts', 'Alerts'); }
    else { add('info', 'Phone alerts are off (optional).', 'alerts', 'Alerts'); }
    var icon = {done: '<span class="text-success fw-bold">✓</span>', todo: '<span class="text-warning fw-bold">→</span>',
                warn: '<span class="text-danger fw-bold">!</span>', info: '<span class="text-body-secondary">○</span>'};
    $('#rb-checklist').html(items.map(function (it) {
      return '<li class="list-group-item rb-check"><span class="rb-check-icon">' + icon[it.kind] + '</span>' +
        '<span class="rb-check-text">' + it.text + '</span>' +
        // Something to do: a filled button. Otherwise an outlined one, to look or change things.
        (it.tab ? '<button type="button" class="btn btn-sm ' + (it.kind === 'todo' || it.kind === 'warn' ? 'btn-primary' : 'btn-outline-primary') +
                  ' text-nowrap rb-check-go ' + (it.tab === BASS_GUIDE ? 'rb-bass-guide-open"' : 'rb-goto" data-tab="' + it.tab + '"') +
                  '><span>' + it.tabName + '</span><i class="fas fa-arrow-right" aria-hidden="true"></i></button>' : '') +
        '</li>';
    }).join(''));
  }

  function readPage() {
    draft.title = $('#rb-title').val().trim() || 'Remote Buttons';
    var notice = $('#rb-notice').val().trim();
    if (notice) { draft.notice = notice; } else { delete draft.notice; }
    renderPreview();
    draft.log_days = parseInt($('#rb-days').val(), 10) || 30;
    // The plugin's own wording of the visitors' note follows the days (remote_buttons/relay.py does the same).
    if (draft.notice && /^(Button presses are logged with your name|Page openings, button presses and PIN attempts are logged with your name) and kept for \d+ days?\.$/.test(draft.notice)) {
      draft.notice = 'Page openings, button presses and PIN attempts are logged with your name and kept for ' + draft.log_days +
        (draft.log_days === 1 ? ' day.' : ' days.');
      $('#rb-notice').val(draft.notice);
    }
    var on = $('#rb-hours-on').prop('checked');
    $('#rb-hours-start, #rb-hours-end').prop('disabled', !on);
    if (on) { draft.hours = {start: $('#rb-hours-start').val(), end: $('#rb-hours-end').val()}; } else { delete draft.hours; }
    dirty(true);
  }

  // Buttons tab

  // Tape stop fine-tuning: defaults and limits, as remote_buttons/tapestop.py has them.
  var TAPESTOP_TUNE = [
    {key: 'stop_time', label: 'Stop time (s)', def: 3, min: 0.5, max: 10, step: 0.1,
     tip: 'How long the show takes to slow from full speed to a stop.'},
    {key: 'stop_curve', label: 'Stop curve', def: 1, min: 0.25, max: 4, step: 0.05,
     tip: '1 slows down steadily, like a turntable switched off. Above 1 it loses speed quickly at first and drags at the end; below 1 it holds its speed longer and drops at the end.'},
    {key: 'spinup_time', label: 'Spin-up time (s)', def: 1.5, min: 0.5, max: 10, step: 0.1,
     tip: 'How long the show takes to come back up to full speed afterwards.'},
    {key: 'spinup_curve', label: 'Spin-up curve', def: 1, min: 0.25, max: 4, step: 0.05,
     tip: '1 speeds up steadily. Above 1 it starts slowly and catches up at the end; below 1 it gets up to speed quickly.'},
    {key: 'gap', label: 'Silence around the announcement (s)', def: 0.5, min: 0, max: 5, step: 0.1,
     tip: 'A moment of quiet after the show stops, and again after the announcement before the show comes back.'},
    {key: 'overlap', label: 'Overlap (s)', def: 0.12, min: 0, max: 0.2, step: 0.01,
     tip: 'How much the slowdown (and spin-up) overlaps the show audio as they swap, so there is no gap. Raise it if you hear a tick when the slowdown starts.'},
    {key: 'start_delay', label: 'FPP start delay (s)', def: 0.11, min: 0, max: 0.5, step: 0.01,
     tip: 'How long FPP takes to start playing a clip. The slowdown is started this much early. 0.11 was measured on a Raspberry Pi with FPP 10.'},
    {key: 'resume_delay', label: 'FPP resume delay (s)', def: 0.4, min: 0, max: 0.5, step: 0.01,
     tip: 'How early the show is resumed before the spin-up reaches full speed, so the music comes back on time. 0.4 measured best on a Raspberry Pi with FPP 10. Lower it if the music comes back early (an echo); raise it if there is a gap.'}
  ];
  var TAPESTOP_STOP_KEYS = ['stop_time', 'stop_curve', 'overlap', 'start_delay'];   // all a stop button's tape stop uses
  var TAPESTOP_AFTER = ['spinup', 'pause', 'stop'];
  var TAPESTOP_AFTER_LABELS = ['Spin back up and carry on', 'Stay paused until someone resumes it', 'Stop the show'];
  function isTapeStop(a) { return a && a.type === 'announce' && a.mode === 'tapestop'; }
  // An announcement that keeps the show paused or stops it changes the show, like a stop button.
  function riskOf(a) {
    if (isTapeStop(a) && (a.after || 'spinup') !== 'spinup') { return 'caution'; }
    return (TYPES[(a || {}).type] || {risk: 'safe'}).risk;
  }

  function describe(b) {
    var text = describeAction(b), a = b.action || {};
    if (b.bass && bassWhens(a).length) {
      var w = bassWhens(a).filter(function (x) { return x[0] === (b.bass.when || 'now'); })[0];
      text += '; also reduces the bass (' + bassLabel(b.bass.strength || 'light').split(' (')[0].toLowerCase() + ', ' + w[1].toLowerCase() +
        ((b.bass.when || 'now') === 'during' ? '' : ', ' + bassUntilText(b.bass)) + ')';
    }
    return b.effect && effectWhens(a).length ? text + '; also turns on ' + effectSummary(b.effect, a) : text;
  }
  function describeAction(b) {
    var a = b.action || {};
    switch (a.type) {
      case 'announce':
        if (!isTapeStop(a)) { return 'Plays ' + a.file; }
        return 'Tape-stops the show, plays ' + a.file + ', then ' +
          {spinup: 'spins the show back up', pause: 'keeps it paused until someone resumes it', stop: 'stops the show'}[a.after || 'spinup'];
      case 'aa': return 'Announcement Assistant slot ' + a.slot;
      case 'pause': return 'Pauses for ' + a.minutes + ' minutes' + (thenClip(a) ? ', then plays ' + thenClip(a) : '');
      case 'resume': return 'Ends a pause';
      case 'playlist': return 'Plays ' + a.playlist;
      case 'stop': return a.mode === 'graceful' ? 'Stops after the current song' :
        (a.mode === 'tapestop' ? 'Tape-stops the show, then stops it' : 'Stops now') + (a.playlist ? ', then plays ' + a.playlist : '') +
        (thenClip(a) ? (a.playlist ? ' and ' : ', then plays ') + thenClip(a) : '');
      case 'command': return 'Runs ' + a.command;
      case 'effect': return {on: 'Turns on ', off: 'Turns off ', toggle: 'Turns on or off '}[a['do'] || 'toggle'] + a.effect;
      case 'offline': return 'Takes the buttons off the internet until you turn remote access back on';
      case 'bass': return 'Reduces the bass (' + bassLabel(a.strength || 'light').split(' (')[0].toLowerCase() + ', ' + bassUntilText(a) + ')';
    }
    return '';
  }
  // An announcement whose audio file isn't in FPP's music folder (e.g. a sample button on a new install).
  // The button page hides it until there is one. Unknown until FPP's file list has loaded.
  // The announcement a pause or stop button plays after it (its "then"), or ''.
  function thenClip(a) { return a.then && a.then.type === 'announce' ? clipPath(a.then.file) : ''; }
  // A bass button people don't see: FPP's EQ isn't set up for it (known once the check has answered).
  function bassMissing(b) { return (b.action || {}).type === 'bass' && !!lists.bass && !bassReady(); }
  function missingFile(b) {
    var a = b.action || {};
    if (a.type !== 'announce' || !lists.music) { return false; }
    return !a.file || lists.music.indexOf(String(a.file).replace(/^.*\/media\/music\//, '')) < 0;
  }
  // Listen to an announcement's clip in this browser (not through the show). FPP serves music files with
  // an audio type and range support at api/file/Music/<path>?play=1, as its own File Manager does.
  var player = null, playerBtn = null;
  function clipPath(file) { return String(file || '').replace(/^.*\/media\/music\//, ''); }
  function stopListening() {
    if (player) { player.pause(); player.removeAttribute('src'); player.load(); }
    if (playerBtn) { $(playerBtn).html($(playerBtn).data('idle')).attr('aria-pressed', 'false'); }
    player = null; playerBtn = null;
  }
  function listen(file, btn) {
    var wasThis = playerBtn === btn;
    stopListening();
    if (wasThis || !file) { return; }
    player = new Audio('/api/file/Music/' + encodeURIComponent(clipPath(file)).replace(/%2F/g, '/') + '?play=1');
    playerBtn = btn;
    $(btn).data('idle', $(btn).data('idle') || $(btn).html()).html('<i class="fas fa-stop me-1"></i>Stop').attr('aria-pressed', 'true');
    player.addEventListener('ended', stopListening);
    player.addEventListener('error', function () {
      stopListening();
      // Say so on the button itself, where the owner is looking; it resets after a few seconds.
      var idle = $(btn).data('idle');
      $(btn).html('Can\'t play here').attr('title', 'This browser couldn\'t play the clip. FPP can still play it during the show.');
      setTimeout(function () { if (playerBtn !== btn) { $(btn).html(idle); } }, 4000);
    });
    var started = player.play();
    if (started && started.catch) { started.catch(function () { /* the error event above reports it */ }); }
  }

  // Phone preview: the button page as someone with the chosen profile sees it. Same colors, order and
  // rules as remote_buttons/web.py and templates/index.html (keep them in step).
  var DEFAULT_COLORS = {aa: '#245c9c', announce: '#245c9c', pause: '#7a5200', resume: '#1f6b43',
                        playlist: '#e8edf2', stop: '#a32626', command: '#4b5563', effect: '#5b3f99', bass: '#0f5e66',
                        offline: '#7f1d1d'};
  // Who took the button page off the internet: the safety switch, or someone's emergency off button.
  function offBy(safe) { return safe.manual ? 'with the emergency off button' : 'by the safety switch'; }
  function textColor(bg) {
    var lum = [1, 3, 5].map(function (i) {
      var c = parseInt(bg.substr(i, 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * lum[0] + 0.7152 * lum[1] + 0.0722 * lum[2] > 0.35 ? '#10151c' : '#ffffff';
  }
  function renderPreview() {
    if (!draft) { return; }
    var select = $('#rb-preview-profile'), chosen = select.val();
    select.html(draft.profiles.map(function (p) {
      return '<option value="' + esc(p.id) + '">' + esc(p.name || p.id) + '</option>';
    }).join(''));
    if (chosen && draft.profiles.some(function (p) { return p.id === chosen; })) { select.val(chosen); }
    var profile = draft.profiles.filter(function (p) { return p.id === select.val(); })[0];
    var html = '<div class="rb-pv-title">' + esc(draft.title || 'Remote Buttons') + '</div>' +
      '<div class="rb-pv-state">Now playing: your show</div>';
    var shown = 0;
    ((profile && profile.buttons) || []).forEach(function (id) {
      var i = -1;
      draft.buttons.forEach(function (b, j) { if (b.id === id) { i = j; } });
      if (i < 0) { return; }
      var b = draft.buttons[i], kind = (b.action || {}).type, bg = b.color || DEFAULT_COLORS[kind] || '#245c9c';
      var lock = state.pins[profile.id] && riskOf(b.action) === 'caution';
      // hiddenNote: people don't see this button now (dashed). hint: they do; it just behaves specially.
      var hiddenNote = missingFile(b) ? 'Hidden until it has an audio file' : bassMissing(b) ? 'Hidden until bass reduction is set up' :
        kind === 'resume' ? 'Only shown while the show is paused' : '';
      var hint = kind === 'pause' || (isTapeStop(b.action) && b.action.after === 'pause') ? 'Becomes "Resume show now" while paused' : '';
      var note = hiddenNote || hint;
      html += '<button type="button" class="rb-pv-btn' + (kind === 'pause' ? ' rb-pv-pause' : '') + (hiddenNote ? ' rb-pv-hidden' : '') +
        '" data-i="' + i + '" data-bg="' + esc(bg) + '" data-fg="' + textColor(bg) + '" title="Edit this button">' +
        esc(b.label) + (lock ? ' 🔒' : '') + (note ? '<span class="rb-pv-note">' + note + '</span>' : '') + '</button>';
      shown++;
    });
    if (!shown) { html += '<div class="rb-pv-empty">No buttons for this profile yet. Choose them on the People &amp; links tab.</div>'; }
    if (draft.notice) { html += '<div class="rb-pv-notice">' + esc(draft.notice) + '</div>'; }
    $('#rb-preview').html(html).find('.rb-pv-btn').each(function () {
      // Set from script: FPP's content policy blocks style attributes in markup.
      this.style.backgroundColor = $(this).attr('data-bg');
      this.style.color = $(this).attr('data-fg');
    });
  }
  // Button order: the Buttons tab's order is the order on everyone's page, so each profile's list
  // follows it (the phone page and the preview show a profile's buttons in its own list's order).
  function moveButton(from, to) {
    if (from === to || to < 0 || to >= draft.buttons.length) { return; }
    draft.buttons.splice(to, 0, draft.buttons.splice(from, 1)[0]);
    var order = draft.buttons.map(function (b) { return b.id; });
    draft.profiles.forEach(function (p) {
      p.buttons = order.filter(function (id) { return (p.buttons || []).indexOf(id) >= 0; });
    });
    dirty(true); renderButtons(); renderProfiles();
  }
  // Drag by the grip, with FPP's own jQuery UI (and touch-punch, so it works on a tablet too).
  function makeSortable(list) {
    if (!$.fn.sortable || draft.buttons.length < 2) { return; }
    if (list.data('ui-sortable')) { list.sortable('destroy'); }
    list.sortable({
      // jQuery UI ignores drags that start on a button unless told otherwise; the grip is one.
      handle: '.rb-drag', cancel: 'input, textarea, select, option, button:not(.rb-drag)', axis: 'y', items: '> li', placeholder: 'list-group-item rb-drop', tolerance: 'pointer',
      start: function (e, ui) { ui.placeholder.height(ui.item.outerHeight()); },
      stop: function (e, ui) {
        var from = ui.item.find('.rb-drag').data('i'), to = ui.item.index();
        list.sortable('cancel');          // put the list back; moveButton re-renders it from draft
        setTimeout(function () { moveButton(from, to); }, 0);   // not while jQuery UI is still in its callback
      }
    });
  }
  function renderButtons() {
    if (playerBtn && !$.contains(document.getElementById('rb-editor') || document.body, playerBtn)) { stopListening(); }
    renderPreview();
    var list = $('#rb-button-list').empty();
    if (!draft.buttons.length) { list.append('<li class="list-group-item text-body-secondary">No buttons yet.</li>'); }
    draft.buttons.forEach(function (b, i) {
      var t = TYPES[(b.action || {}).type] || {name: '?', risk: 'safe'};
      var risk = riskOf(b.action) === 'caution' ? ' <span class="badge text-bg-warning" title="Changes or ends the show">caution</span>' : '';
      var swatch = b.color ? '<span class="rb-swatch me-2" data-color="' + esc(b.color) + '"></span>' : '';
      if (missingFile(b)) {
        risk += ' <span class="badge text-bg-danger" title="People don\'t see this button until its audio file is in FPP\'s music folder">needs an audio file</span>';
      }
      if (bassMissing(b)) {
        risk += ' <span class="badge text-bg-danger" title="People don\'t see this button until bass reduction is set up in FPP (setup guide: Status tab checklist)">needs bass setup</span>';
      } else if (b.bass && lists.bass && !bassReady()) {
        risk += ' <span class="badge text-bg-secondary" title="It works, but doesn\'t turn the bass down until bass reduction is set up in FPP (setup guide: Status tab checklist)">no bass cut</span>';
      }
      var clip = (b.action || {}).type === 'announce' ? b.action.file : thenClip(b.action || {});
      var clipThere = clip && lists.music.indexOf(clipPath(clip)) >= 0;
      var kindNow = (b.action || {}).type;
      if ((kindNow === 'pause' || kindNow === 'stop') && clip && !clipThere && lists.music.length) {
        risk += ' <span class="badge text-bg-warning" title="The ' + kindNow + ' still works; it just plays no announcement until the file is back">announcement file missing</span>';
      }
      list.append(
        '<li class="list-group-item d-flex flex-wrap align-items-center gap-2">' +
        '<button type="button" class="btn btn-sm btn-outline-secondary rb-drag" data-i="' + i + '" title="Drag to move (or use the arrow keys)" aria-label="Move ' + esc(b.label) + ': drag, or press the up and down arrow keys"><i class="fas fa-grip-vertical" aria-hidden="true"></i></button>' +
        '<div class="me-auto rb-row-text">' + swatch + '<b>' + esc(b.label) + '</b>' + risk +
        '<div class="small text-body-secondary">' + esc(t.name) + ': ' + esc(describe(b)) + '</div></div>' +
        '<div class="d-flex gap-2 flex-shrink-0">' + (clipThere
          ? '<button type="button" class="btn btn-sm btn-outline-success rb-listen" data-file="' + esc(clip) + '" aria-pressed="false" title="Play this clip here, in your browser (not through the show)"><i class="fas fa-play me-1"></i>Play</button>' : '') +
        (resumeFor(b)
          ? '<button type="button" class="btn btn-sm btn-success rb-trigger" data-i="' + i + '" title="This button\'s pause or playlist is on. Press to resume the show, as on the phone"><i class="fas fa-play me-1"></i>Resume show now</button>'
          : bassActiveFor(b)
          ? '<button type="button" class="btn btn-sm btn-info rb-trigger" data-i="' + i + '" title="This button has the bass turned down. Press to put normal bass back, as on the phone"><i class="fas fa-undo me-1"></i>Restore normal bass</button>'
          : '<button type="button" class="btn btn-sm btn-outline-warning rb-trigger" data-i="' + i + '" title="Press this button now, on the show, exactly as a phone would"><i class="fas fa-bolt me-1"></i>Trigger</button>') +
        '<button type="button" class="btn btn-sm btn-outline-primary rb-edit" data-i="' + i + '">Edit</button>' +
        '<button type="button" class="btn btn-sm btn-outline-danger rb-del" data-i="' + i + '">Delete</button></div></li>');
    });
    makeSortable(list);
    // Set from script: FPP's content policy blocks style attributes in markup.
    list.find('.rb-swatch').each(function () { this.style.backgroundColor = $(this).attr('data-color'); });
  }

  // Trigger: a real press on the show, run by the button page's service exactly as a person's press
  // (minus its hours, wait and caps), and logged on the Activity tab as "Owner (test)". A bass
  // button whose reduction is on shows "Restore normal bass" here as on the phone.
  function trigger(i, btn) {
    var b = draft.buttons[i];
    var saved = (state.settings.buttons || []).filter(function (s) { return s.id === b.id; })[0];
    if (!saved) { return toast('Save this button first, then trigger it.', true); }
    if (JSON.stringify(saved) !== JSON.stringify(b)) { return toast('This button has unsaved changes. Save first, then trigger it.', true); }
    var restoring = bassActiveFor(b) || resumeFor(b);
    if (!restoring && riskOf(b.action) === 'caution' && !confirm('Trigger "' + b.label + '" now? This really happens on the show: ' + describe(b) + '.')) { return; }
    var idle = $(btn).html();
    $(btn).prop('disabled', true).html('<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>' + (restoring ? (resumeFor(b) ? 'Resuming' : 'Restoring') : 'Triggering'));
    call('POST', 'trigger', {id: b.id})
      .then(function (r) { toast(b.label + ': ' + r.message); }, function (msg) { toast(b.label + ': ' + msg, true); })
      .always(function () {
        $(btn).prop('disabled', false).html(idle);
        loadNow();
      });
  }

  // What the buttons show right now, as on the phone (GET now, from the running button page):
  // now.bass, the bass reduction on, and now.resume, a pause or playlist button's activity, whose
  // button shows "Resume show now". Bars above the list say so, with the time left and a button to
  // end it; looked at again every 5 seconds while either is on.
  var now = {bass: null, resume: null}, nowTimer = null, nowTicks = [];
  function bassActiveFor(b) {
    var a = now.bass;
    return !!a && a.button === b.id && (b.action || {}).type === 'bass';
  }
  function resumeFor(b) { return !!now.resume && now.resume.button === b.id; }
  function leftText(left) {
    return Math.floor(left / 60) + ':' + ('0' + (left % 60)).slice(-2) + ' left';
  }
  function savedLabel(id) {
    var b = state && (state.settings.buttons || []).filter(function (s) { return s.id === id; })[0];
    return b ? '"' + b.label + '"' : 'a button';
  }
  function countDown(el, left) {
    var end = Date.now() + left * 1000;
    var show = function () { el.text(leftText(Math.max(0, Math.round((end - Date.now()) / 1000)))); };
    show(); nowTicks.push(setInterval(show, 1000));
  }
  function renderNow() {
    nowTicks.forEach(clearInterval); nowTicks = [];
    var bar = $('#rb-bass-now'), a = now.bass;
    if (!a) {
      bar.prop('hidden', true).empty();
    } else {
      var who = a.source === 'test' ? 'the editor\'s Test' : savedLabel(a.button);
      var until = {restore: 'until someone restores it', song: 'until this song ends', during: 'while its announcement or playlist plays'}[a.until] || '';
      bar.html('<i class="fas fa-volume-down" aria-hidden="true"></i><span class="me-auto"><b>Bass is turned down</b> (' +
        esc(bassLabel(a.strength)) + '), by ' + esc(who) + ' <span class="rb-now-left">' + esc(until) + '</span></span>' +
        '<button type="button" class="btn btn-sm btn-info" id="rb-bass-restore"><i class="fas fa-undo me-1"></i>Restore normal bass</button>').prop('hidden', false);
      if (typeof a.left === 'number') { countDown(bar.find('.rb-now-left'), a.left); }
    }
    var pbar = $('#rb-resume-now'), r = now.resume;
    if (!r) {
      pbar.prop('hidden', true).empty();
    } else {
      pbar.html('<i class="fas fa-pause" aria-hidden="true"></i><span class="me-auto"><b>' +
        (r.kind === 'paused' ? 'The show is paused' : 'A playlist button\'s playlist is playing') + '</b>, by ' +
        esc(savedLabel(r.button)) + ' <span class="rb-now-left">' + (r.left === null ? 'until someone resumes it' : '') + '</span></span>' +
        '<button type="button" class="btn btn-sm btn-success" id="rb-resume-go"><i class="fas fa-play me-1"></i>Resume show now</button>').prop('hidden', false);
      if (typeof r.left === 'number') { countDown(pbar.find('.rb-now-left'), r.left); }
    }
  }
  function loadNow() {
    clearTimeout(nowTimer); nowTimer = null;
    return call('GET', 'now').then(function (r) {
      var key = function () { return JSON.stringify([now.bass && now.bass.button, now.resume && now.resume.button]); };
      var was = key();
      now = {bass: r.bass || null, resume: r.resume || null};
      if (state && key() !== was) { renderButtons(); }
      renderNow();
    }, function () {}).always(function () {
      if (now.bass || now.resume) { nowTimer = setTimeout(loadNow, 5000); }
    });
  }

  function options(values, selected, labels) {
    var html = '';
    values.forEach(function (v, i) {
      html += '<option value="' + esc(v) + '"' + (String(v) === String(selected) ? ' selected' : '') + '>' + esc(labels ? labels[i] : v) + '</option>';
    });
    return html;
  }
  function field(id, label, input, help, width, tip) {
    return '<div class="col-md-' + (width || 6) + '"><label class="form-label" for="' + id + '">' + label + (tip ? info(tip) : '') + '</label>' + input +
      (help ? '<div class="form-text">' + help + '</div>' : '') + '</div>';
  }
  function pick(id, values, selected, labels) {
    // A select of known values, keeping a value that isn't in the list (e.g. a playlist not loaded yet).
    if (selected && values.indexOf(selected) < 0) { values = [selected].concat(values); labels = labels && [selected].concat(labels); }
    return '<select class="form-select" id="' + id + '">' + options([''].concat(values), selected || '', labels && ['(choose)'].concat(labels)) + '</select>';
  }

  // "Also turn on an effect": one effect that goes with an announcement, pause, playlist or stop
  // button (remote_buttons/effects.py). The choices of When depend on the kind of button.
  function effectWhens(a) {
    var t = a.type;
    if (t === 'announce' || t === 'aa') {
      return [['during', 'While the announcement plays'], ['now', 'Right away, and leave it on'], ['after', 'After the announcement, and leave it on']];
    }
    if (t === 'pause') {
      return [['during', 'While the show is paused'], ['now', 'Right away, and leave it on'], ['after', 'When the show continues, and leave it on']];
    }
    if (t === 'playlist') {
      return [['during', 'While the playlist plays'], ['now', 'Right away, and leave it on'], ['after', 'When the playlist ends, and leave it on']];
    }
    if (t === 'stop') {
      return [['now', 'Right away, and leave it on'], ['after', 'Once the show has stopped, and leave it on']];
    }
    return [];
  }
  function effectSummary(fx, a) {
    var w = effectWhens(a).filter(function (x) { return x[0] === fx.when; })[0];
    return fx.name + (w ? ', ' + w[1].charAt(0).toLowerCase() + w[1].slice(1) : '') +
      (fx.minutes ? ' (off after ' + fx.minutes + ' min)' : '');
  }
  function effectSection(b) {
    var a = b.action || {}, whens = effectWhens(a);
    if (!whens.length) { return ''; }
    var fx = b.effect || {}, when = fx.when || whens[0][0];
    var fxNames = fx.name && lists.effects.indexOf(fx.name) < 0 ? [fx.name].concat(lists.effects) : lists.effects.slice();
    if (!whens.some(function (x) { return x[0] === when; })) { when = whens[0][0]; }
    var open = editing.fxOpen === undefined ? !!fx.name : editing.fxOpen;
    return '<div class="col-12"><details id="rb-e-fx"' + (open ? ' open' : '') + '><summary>Also turn on an effect' +
      (fx.name ? ': <span class="text-body-secondary">' + esc(effectSummary(fx, a)) + '</span>' : ' (optional)') + '</summary>' +
      '<div class="form-text mb-2">Turns on one of FPP\'s effects with this button, for example a sign while an announcement plays. ' +
      'It only turns an effect off if it turned it on, so an effect your show already runs stays on. ' +
      'For more than one effect, make an FPP playlist that starts them and use a Play a playlist button.</div>' +
      '<div class="row g-3">' +
      field('rb-e-fx-name', 'Effect', '<select class="form-select" id="rb-e-fx-name">' +
            options([''].concat(fxNames), fx.name || '', ['(none)'].concat(fxNames)) + '</select>',
            lists.effects.length ? '' : 'No effects found. Upload one in FPP\'s File Manager (Effects tab) first.', 5,
            'One of FPP\'s effects (.eseq files in the Effects tab of FPP\'s File Manager). Choose (none) to turn none on.') +
      field('rb-e-fx-when', 'When', '<select class="form-select" id="rb-e-fx-when">' +
            options(whens.map(function (x) { return x[0]; }), when, whens.map(function (x) { return x[1]; })) + '</select>', '', 4,
            'While: on when the button works, off again when that ends. Leave it on: stays on until someone turns it off, the show\'s playlist does, or the minutes below run out.') +
      (when === 'during' ? '' :
        field('rb-e-fx-minutes', 'Turn it off after (min)', '<input type="number" class="form-control" id="rb-e-fx-minutes" min="1" max="1440" placeholder="leave on" value="' +
              (fx.minutes ? esc(fx.minutes) : '') + '">', '', 3, 'Optional. Turns the effect off again after this many minutes. Empty leaves it on.')) +
      '</div></details></div>';
  }
  function readEffect(b) {
    var whens = effectWhens(b.action || {});
    if (!whens.length) { delete b.effect; return; }
    var el = $('#rb-e-fx-name');
    if (!el.length) { return; }          // section not on screen (type just changed): keep what was there
    var name = el.val();
    if (!name) { delete b.effect; return; }
    var when = $('#rb-e-fx-when').val() || (b.effect || {}).when || whens[0][0];
    if (!whens.some(function (x) { return x[0] === when; })) { when = whens[0][0]; }
    var fx = {name: name, when: when}, m = parseInt($('#rb-e-fx-minutes').val(), 10);
    if (when !== 'during' && m >= 1) { fx.minutes = Math.min(1440, m); }
    b.effect = fx;
  }

  // Bass reduction (remote_buttons/bass.py): FPP's EQ turned down. lists.bass says whether FPP's EQ is set
  // up ({ready, reason, steps, strengths}); null until known.
  var BASS_STRENGTHS = ['light', 'medium', 'strong'];
  var BASS_UNTILS = [['restore', 'Until someone restores it'], ['song', 'Until the song playing now ends'], ['time', 'For some minutes']];
  function loadBass() {
    return call('GET', 'bass').then(function (r) {
      lists.bass = r;
      if (state) { renderChecklist(); renderGuideSteps(); }
      if (editing) { readEditor(); renderEditor(); }
    }, function () { lists.bass = {ready: false, reason: 'Couldn\'t check FPP\'s audio settings.', steps: {}, strengths: {}}; });
  }
  function bassReady() { return !!(lists.bass && lists.bass.ready); }
  function bassLabel(k) { return ((lists.bass || {}).strengths || {})[k] || ({light: 'Light', medium: 'Medium', strong: 'Strong'})[k]; }
  function usesBass(b) { return (b.action || {}).type === 'bass' || !!b.bass; }
  function bassWhens(a) {
    var t = a.type;
    if (t === 'announce' || t === 'aa') {
      return [['now', 'Right away'], ['during', 'Only while the announcement plays'], ['after', 'After the announcement']];
    }
    if (t === 'playlist') {
      return [['now', 'Right away'], ['during', 'Only while the playlist plays'], ['after', 'When the playlist ends']];
    }
    return [];
  }
  function bassUntilText(x) {
    if (x.until === 'time') { return 'for ' + x.minutes + ' min'; }
    return x.until === 'song' ? 'until the song ends' : 'until restored';
  }
  function bassNotReady() {
    return '<div class="alert alert-secondary py-2 mb-2">Bass reduction needs a one-time audio setup in FPP. ' +
      esc((lists.bass || {}).reason || '') + ' <a href="#" class="rb-bass-guide-open">Open the setup guide</a>.</div>';
  }
  function bassHoldFields(prefix, x, help) {
    var until = x.until || 'restore';
    return field(prefix + '-strength', 'How strong', '<select class="form-select" id="' + prefix + '-strength">' +
            options(BASS_STRENGTHS, x.strength || 'light', BASS_STRENGTHS.map(bassLabel)) + '</select>', '', 6,
            'How much bass comes out. Light takes out the deepest rumble and keeps the music full. Strong takes out almost all the bass. ' +
            'Click Test to hear it through the show for 10 seconds.') +
      (help === 'during' ? '' :
        field(prefix + '-until', 'How long', '<select class="form-select" id="' + prefix + '-until">' +
              options(BASS_UNTILS.map(function (u) { return u[0]; }), until, BASS_UNTILS.map(function (u) { return u[1]; })) + '</select>', '', 4,
              'Until restored: the button becomes "Restore normal bass" on the phone. Until the song ends: back to normal when the next song starts. For some minutes: back to normal by itself.') +
        (until === 'time' ? field(prefix + '-minutes', 'Minutes', '<input type="number" class="form-control" id="' + prefix + '-minutes" min="1" max="1440" value="' +
                                  esc(x.minutes || 10) + '">', '', 2, 'How long the bass stays down.') : ''));
  }
  function readBassHold(prefix, x) {
    var out = {strength: $('#' + prefix + '-strength').val() || x.strength || 'light'};
    var until = $('#' + prefix + '-until').length ? $('#' + prefix + '-until').val() : (x.until || 'restore');
    if (until && until !== 'restore') { out.until = until; }
    if (until === 'time') {
      var m = parseInt($('#' + prefix + '-minutes').val(), 10);
      out.minutes = Math.min(1440, Math.max(1, isNaN(m) ? (x.minutes || 10) : m));
    }
    if (out.strength === 'light') { delete out.strength; }
    return out;
  }
  function bassTestButton() {
    return '<div class="col-12"><button type="button" class="btn btn-sm btn-outline-primary" id="rb-e-bass-test"' + (bassReady() ? '' : ' disabled') + '>' +
      '<i class="fas fa-volume-down me-1"></i>Test this strength through FPP for 10 seconds</button></div>';
  }
  function bassSection(b) {
    var a = b.action || {}, whens = bassWhens(a);
    if (!whens.length) { return ''; }
    var x = b.bass || {}, on = !!b.bass, when = x.when || 'now';
    var open = editing.bassOpen === undefined ? on : editing.bassOpen;
    var ready = bassReady();
    return '<div class="col-12"><details id="rb-e-bass"' + (open ? ' open' : '') + '><summary>Also reduce the bass' +
      (on ? ': <span class="text-body-secondary">' + esc(bassLabel(x.strength || 'light').split(' (')[0] + ', ' +
        whens.filter(function (w) { return w[0] === when; })[0][1].toLowerCase() + (when === 'during' ? '' : ', ' + bassUntilText(x))) + '</span>' : ' (optional)') +
      (ready ? '' : info('Grayed out until FPP\'s EQ is set up for bass reduction. See the setup guide, from the checklist on the Status tab.')) + '</summary>' +
      '<div class="form-text mb-2">Turns the bass down in the show\'s audio with this button, for visitors who play the show so loud that it\'s felt in nearby homes.</div>' +
      (ready ? '' : bassNotReady()) +
      '<fieldset' + (ready || on ? '' : ' disabled') + '><div class="row g-3">' +
      '<div class="col-12"><div class="form-check"><input class="form-check-input" type="checkbox" id="rb-e-bass-on"' + (on ? ' checked' : '') + '>' +
      '<label class="form-check-label" for="rb-e-bass-on">Reduce the bass when this button is pressed</label></div></div>' +
      (on ? field('rb-e-bass-when', 'When', '<select class="form-select" id="rb-e-bass-when">' +
            options(whens.map(function (w) { return w[0]; }), when, whens.map(function (w) { return w[1]; })) + '</select>', '', 6,
            'Right away: when the button is pressed. Only while it plays: back to normal when the announcement (or playlist) ends. After: once it has ended.') +
        bassHoldFields('rb-e-bass', x, when === 'during' ? 'during' : '') + bassTestButton() : '') +
      '</div></fieldset></details></div>';
  }
  function readBass(b) {
    if (!bassWhens(b.action || {}).length) { delete b.bass; return; }
    var el = $('#rb-e-bass-on');
    if (!el.length) { return; }
    if (!el.prop('checked')) { delete b.bass; return; }
    var prev = b.bass || {}, when = $('#rb-e-bass-when').val() || prev.when || 'now';
    var x = when === 'during' ? {} : readBassHold('rb-e-bass', prev);
    var strength = $('#rb-e-bass-strength').val() || prev.strength;
    if (strength && strength !== 'light') { x.strength = strength; }
    if (when !== 'now') { x.when = when; }
    b.bass = x;
  }

  // The closed "Fine-tune tape stop" section. Empty fields mean the default.
  function tuneKeys(keys) {
    return TAPESTOP_TUNE.filter(function (k) { return !keys || keys.indexOf(k.key) >= 0; });
  }
  function tapestopTune(a, keys) {
    var tune = a.tapestop || {};
    var inputs = tuneKeys(keys).map(function (k) {
      var v = tune[k.key];
      return field('rb-e-tune-' + k.key, k.label, '<input type="number" class="form-control" id="rb-e-tune-' + k.key + '" min="' + k.min +
                   '" max="' + k.max + '" step="' + k.step + '" placeholder="' + k.def + '" value="' + (v === undefined ? '' : esc(v)) + '">', '', 3, k.tip);
    }).join('');
    return '<div class="col-12"><details id="rb-e-tune"' + (editing.tuneOpen ? ' open' : '') + '><summary>Fine-tune tape stop</summary>' +
      '<div class="form-text mb-2">The defaults suit most shows. Leave a field empty to use the default shown in it. ' +
      'Test with the button\'s Trigger on the Buttons tab after saving.</div><div class="row g-3">' + inputs + '</div></details></div>';
  }
  function readTune(previous, keys) {
    var out = {}, any = false;
    tuneKeys(keys).forEach(function (k) {
      var el = $('#rb-e-tune-' + k.key);
      var raw = el.length ? el.val() : (previous && previous[k.key] !== undefined ? String(previous[k.key]) : '');
      var v = parseFloat(raw);
      if (raw === '' || isNaN(v)) { return; }
      v = Math.min(k.max, Math.max(k.min, v));
      if (v !== k.def) { out[k.key] = v; any = true; }
    });
    return any ? out : undefined;
  }

  function openEditor(index) {
    var b = index === null ? {label: '', cooldown: 120, action: {type: 'announce', duck: 25}} : JSON.parse(JSON.stringify(draft.buttons[index]));
    editing = {index: index, button: b};
    $('#rb-editor-title').text(index === null ? 'New button' : 'Edit button');
    renderEditor();
    bootstrap.Modal.getOrCreateInstance(document.getElementById('rb-editor')).show();
  }
  function renderEditor() {
    var b = editing.button, a = b.action, t = TYPES[a.type];
    // A separate Resume button is only kept for settings that already have one: pause and playlist
    // buttons turn into "Resume show now" themselves.
    var types = Object.keys(TYPES).filter(function (k) {
      return (k !== 'aa' || lists.aaSlots || a.type === 'aa') && (k !== 'resume' || a.type === 'resume');
    });
    var bassOff = !bassReady() && a.type !== 'bass';
    var typeOptions = options(types, a.type, types.map(function (k) {
      return TYPES[k].name + (k === 'bass' && bassOff ? ' (needs FPP\'s EQ set up)' : '');
    }));
    if (bassOff) { typeOptions = typeOptions.replace('<option value="bass">', '<option value="bass" disabled>'); }
    var html =
      field('rb-e-label', 'Label', '<input class="form-control" id="rb-e-label" maxlength="60" value="' + esc(b.label) + '">', '', 6,
            'The words on the button, as people see it on their phone. Keep it to a few words.') +
      field('rb-e-type', 'What it does', '<select class="form-select" id="rb-e-type">' + typeOptions + '</select>', esc(t.help), 6,
            'The action this button performs. Actions marked "caution" can change or end the show, so give them only to people you trust.' +
            (bassOff ? ' Bass reduction is grayed out until FPP\'s EQ is set up for it: see the setup guide, from the checklist on the Status tab.' : ''));
    if (a.type === 'announce') {
      var vol = a.volume === undefined ? 100 : a.volume;
      html += field('rb-e-file', 'Audio file', '<div class="input-group">' + pick('rb-e-file', lists.music, a.file) +
                    '<button type="button" class="btn btn-outline-success rb-listen" data-from="#rb-e-file" aria-pressed="false" title="Play the chosen clip here, in your browser (not through the show)"><i class="fas fa-play me-1"></i>Listen</button></div>',
                    a.file && missingFile(b) ? '<span class="text-danger">This file isn\'t in FPP\'s music folder, so people don\'t see this button yet. Upload it in Content Setup &gt; File Manager, or choose another.</span>'
                                   : 'From FPP\'s music folder (Content Setup > File Manager).', 6,
                    'The recording to play. Upload it in FPP under Content Setup > File Manager > Audio. Short clips work best: 3 to 10 seconds.') +
        field('rb-e-room', 'How the show makes room', '<select class="form-select" id="rb-e-room">' +
              options(['duck', 'tapestop'], isTapeStop(a) ? 'tapestop' : 'duck', ['Duck: lower the show volume so the announcement stands out', 'Tape stop: slow the show to a stop']) + '</select>',
              isTapeStop(a) ? 'The show slows to a stop like a tape, the lights go dark, then the announcement plays. If no song is playing, it just plays the announcement.' : '', 6,
              'Duck: the music keeps playing, at a lower volume, while the announcement plays. Tape stop: the music slows down and stops like a tape machine (or a record player) switched off, with the pitch dropping, the announcement plays over the quiet, then the show carries on, stays paused or stops, as you choose. ' +
              'The slowdown starts about a second after the press on a Raspberry Pi 4, 1 to 3 seconds after it on other multi-core players, and about 6 to 9 seconds after it on a single-core player such as a BeagleBone Black.') +
        (isTapeStop(a) ?
          field('rb-e-after', 'After the announcement', '<select class="form-select" id="rb-e-after">' +
                options(TAPESTOP_AFTER, a.after || 'spinup', TAPESTOP_AFTER_LABELS) + '</select>',
                (a.after || 'spinup') === 'pause' ? 'While paused, this button becomes "Resume show now", which spins the show back up.' : '', 6,
                'Spin back up: the music speeds back up and the show carries on where it stopped. Stay paused: the show waits, lights dark, until someone presses "Resume show now". Stop the show: the show ends, as a Stop button would.') :
          field('rb-e-duck', 'Show volume while the announcement plays',
                '<div class="d-flex align-items-center gap-3">' +
                '<input type="range" class="form-range rb-vol-range" id="rb-e-duck" min="0" max="100" step="1" value="' + esc(a.duck === undefined ? 25 : a.duck) + '">' +
                '<span class="fw-semibold rb-vol-num" id="rb-e-duck-num">' + esc(a.duck === undefined ? 25 : a.duck) + '%</span></div>', '', 6,
                'How loud the show music plays while the announcement talks. 100% leaves the music as loud as it normally is, which is ' +
                'whatever the volume on FPP\'s Status page makes it; 25% plays it at about a quarter of that; 0% silences it. The Status ' +
                'page volume still applies on top, so turning that up or down changes this too. Afterwards the music fades back up. ' +
                '(If you\'ve set a level for the show\'s media slot in FPP\'s audio settings, the music never goes above that level.)')) +
        (isTapeStop(a) ? tapestopTune(a) : '') +
        field('rb-e-volume', 'Announcement volume',
              '<div class="d-flex flex-wrap align-items-center gap-3">' +
              '<input type="range" class="form-range rb-vol-range" id="rb-e-volume" min="0" max="100" step="1" value="' + esc(vol) + '">' +
              '<span class="fw-semibold rb-vol-num" id="rb-e-volume-num">' + esc(vol) + '%</span>' +
              '<button type="button" class="btn btn-sm btn-outline-primary text-nowrap" id="rb-e-volume-test">' +
              '<i class="fas fa-volume-up me-1"></i>Play through FPP</button></div>',
              '', 12,
              'How loud this announcement plays, separate from the show\'s volume. 100% plays the clip as recorded, at the volume set on ' +
              'FPP\'s Status page, the same volume the show uses; slide left to make it quieter than that. FPP can\'t play a clip louder ' +
              'than it was recorded, so 100% is the most; for a quieter recording, make a louder copy of the file. ' +
              'To find the right level, click Play through FPP: the clip plays through FPP\'s audio output (your speakers or FM ' +
              'transmitter, as a real press would) at the slider\'s level, even before you save, with the show volume lowered (ducked) ' +
              'if the show is playing. Move the slider while it plays to hear the change right away, then click Done and Save changes to keep the level.') +
        field('rb-e-busy', 'If one is already playing', '<select class="form-select" id="rb-e-busy">' +
              options(['ignore', 'interrupt'], a.busy || 'ignore', ['Ask to try later', 'Replace it']) + '</select>', '', 3,
              'What happens if this is pressed while another announcement is still playing: tell the person to try again shortly, or stop the other one and play this one.');
    } else if (a.type === 'aa') {
      var slots = lists.aaSlots || [];
      html += field('rb-e-slot', 'Slot', '<select class="form-select" id="rb-e-slot">' +
        options(slots.map(function (s) { return s.index + 1; }), a.slot, slots.map(function (s) { return (s.index + 1) + ': ' + s.label; })) + '</select>', '', 6,
        'The Announcement Assistant slot to play. Slots, their audio and their volume settings are set up in the Announcement Assistant plugin.');
    } else if (a.type === 'pause') {
      html += field('rb-e-minutes', 'Minutes', '<input type="number" class="form-control" id="rb-e-minutes" min="1" max="120" value="' + esc(a.minutes || 10) + '">',
                    'The plugin creates a dark playlist for this.', 3,
                    'How long the show pauses. The lights and music stop for this long, then the show carries on where it left off. Resume ends a pause early.') +
        field('rb-e-pause-clip', 'Announcement when it pauses (optional)', '<div class="input-group"><select class="form-select" id="rb-e-pause-clip">' +
                options([''].concat(lists.music.indexOf(thenClip(a)) < 0 && thenClip(a) ? [thenClip(a)] : [], lists.music), thenClip(a),
                        ['(none)'].concat(lists.music.indexOf(thenClip(a)) < 0 && thenClip(a) ? [thenClip(a)] : [], lists.music)) + '</select>' +
                '<button type="button" class="btn btn-outline-success rb-listen" data-from="#rb-e-pause-clip" aria-pressed="false" title="Play the chosen clip here, in your browser (not through the show)"><i class="fas fa-play me-1"></i>Listen</button></div>',
              'Plays once the show has gone dark, to explain the break.', 9,
              'An audio file from FPP\'s music folder, played right after the show pauses, for example "The show is taking a short break." It plays over the silence, so it never talks over the music.');
    } else if (a.type === 'playlist') {
      html += field('rb-e-playlist', 'Playlist', pick('rb-e-playlist', lists.playlists, a.playlist), '', 6,
                    'The FPP playlist to play. The show is interrupted while it plays, then continues where it left off.');
    } else if (a.type === 'stop') {
      html += field('rb-e-mode', 'When', '<select class="form-select" id="rb-e-mode">' +
                    options(['graceful', 'now', 'tapestop'], a.mode || 'now', ['After the current song', 'Right away', 'Right away, with a tape stop']) + '</select>',
                    a.mode === 'tapestop' ? 'The music slows to a stop like a tape, then the show stops. If no song is playing, it stops right away.' : '', 6,
                    'After the current song: the show finishes the song that is playing, then stops. Right away: it stops immediately. ' +
                    'Right away, with a tape stop: the music first slows down and stops like a tape machine switched off, with the pitch dropping, then the show stops.') +
        field('rb-e-closing', 'Then play (optional, not "after the current song")', pick('rb-e-closing', lists.playlists, a.playlist), 'e.g. a short goodnight playlist.', 6,
              'Optional. A playlist to play after stopping right away (with or without a tape stop), for example a short goodnight message.') +
        (a.mode === 'graceful' ? '' :
          field('rb-e-stop-clip', 'Announcement after it stops (optional)', '<div class="input-group"><select class="form-select" id="rb-e-stop-clip">' +
                options([''].concat(lists.music.indexOf(thenClip(a)) < 0 && thenClip(a) ? [thenClip(a)] : [], lists.music), thenClip(a),
                        ['(none)'].concat(lists.music.indexOf(thenClip(a)) < 0 && thenClip(a) ? [thenClip(a)] : [], lists.music)) + '</select>' +
                '<button type="button" class="btn btn-outline-success rb-listen" data-from="#rb-e-stop-clip" aria-pressed="false" title="Play the chosen clip here, in your browser (not through the show)"><i class="fas fa-play me-1"></i>Listen</button></div>',
                'Plays once the show has stopped, to explain why.', 6,
                'An audio file from FPP\'s music folder, played right after the show stops, for example "The show is over for tonight." It plays over the silence, so it never talks over the music.')) +
        (a.mode === 'tapestop' ? tapestopTune(a, TAPESTOP_STOP_KEYS) : '');
    } else if (a.type === 'effect') {
      html += field('rb-e-effect', 'Effect', pick('rb-e-effect', lists.effects.slice(), a.effect),
                    lists.effects.length ? '' : 'No effects found. Upload one in FPP\'s File Manager (Effects tab) first.', 6,
                    'One of FPP\'s effects (.eseq files in the Effects tab of FPP\'s File Manager).') +
        field('rb-e-do', 'Each press', '<select class="form-select" id="rb-e-do">' +
              options(['toggle', 'on', 'off'], a['do'] || 'toggle', ['Turns it on or off (toggle)', 'Turns it on', 'Turns it off']) + '</select>', '', 6,
              'Toggle turns the effect off if FPP is running it, otherwise on. Make separate On and Off buttons if you would rather people choose.');
    } else if (a.type === 'bass') {
      html += (bassReady() ? '' : '<div class="col-12">' + bassNotReady() + '</div>') +
        bassHoldFields('rb-e-bass', a, '') + bassTestButton();
    } else if (a.type === 'command') {
      html += field('rb-e-command', 'Command', pick('rb-e-command', lists.commands, a.command),
                    'Commands that reach beyond the show (reboot, scripts, settings, files…) are not offered.', 6,
                    'The FPP command to run, the same commands FPP offers elsewhere (for example Effect Start). Commands that could harm the player are never offered.') +
        field('rb-e-args', 'Arguments, one per line', '<textarea class="form-control" id="rb-e-args" rows="3">' + esc((a.args || []).join('\n')) + '</textarea>', '', 6,
              'The command\'s settings, one per line, in the order FPP lists them for that command. Check them with FPP\'s Run FPP Command button first.');
    }
    html += bassSection(b);
    html += effectSection(b);
    html +=
      field('rb-e-color', 'Color', '<div class="d-flex align-items-center gap-3">' +
            '<input type="color" class="form-control form-control-color" id="rb-e-color" value="' + esc(b.color || '#245c9c') + '">' +
            '<div class="form-check mb-0"><input class="form-check-input" type="checkbox" id="rb-e-color-auto"' + (b.color ? '' : ' checked') + '>' +
            '<label class="form-check-label" for="rb-e-color-auto">Default color</label></div></div>', '', 3,
            'The button\'s color on the phone page. With Default color ticked, it gets the standard color for its kind of button ' +
            '(announcements blue, pause amber, stop red, playlists light gray, effects purple). Untick it to choose your own color.') +
      field('rb-e-cooldown', 'Wait between presses (s)', '<input type="number" class="form-control" id="rb-e-cooldown" min="0" value="' + esc(b.cooldown || 0) + '">', '', 3,
            'After this button is pressed, nobody can press it again for this many seconds, so the same announcement can\'t play over and over. 0 = no wait. 120 suits announcements.') +
      field('rb-e-confirm', 'Ask before pressing (optional)', '<input class="form-control" id="rb-e-confirm" maxlength="120" value="' + esc(b.confirm || '') + '">',
            riskOf(a) === 'caution' ? 'Recommended for this button.' : '', 6,
            'Optional. A question shown before the button runs, for example "Stop the show for tonight?". The person has to confirm. Leave it empty to run straight away.') +
      '<div class="col-12"><div class="form-label mb-2">Phone alerts' +
      info('Sends a Pushover notification to your phone when anyone presses this button. Set up Pushover on the Alerts tab first.') + '</div>' +
      '<div class="form-check"><input class="form-check-input" type="checkbox" id="rb-e-alert"' + (b.alert ? ' checked' : '') + '>' +
      '<label class="form-check-label" for="rb-e-alert">Alert my phone whenever anyone presses this</label></div>' +
      '<div class="form-check ms-4"><input class="form-check-input" type="checkbox" id="rb-e-high"' + (b.priority === 'high' ? ' checked' : '') + (b.alert ? '' : ' disabled') + '>' +
      '<label class="form-check-label" for="rb-e-high">Make that alert loud (high priority)</label>' +
      info('Uses Pushover\'s high priority: a louder sound that also plays when your phone is set to quiet, depending on your phone\'s settings.') + '</div></div>';
    if (riskOf(a) === 'caution') {
      html += '<div class="col-12"><div class="alert alert-warning mb-0">Anyone with a link to a profile that has this button can press it. ' +
              'Give it only to people you trust, or set a PIN for their profile.</div></div>';
    }
    dropTips('#rb-editor-fields');      // a tooltip whose icon is redrawn would stay on screen
    $('#rb-editor-fields').html(html);
  }
  function readEditor() {
    var b = editing.button, type = $('#rb-e-type').val();
    var a = {type: type};
    // Fields on screen belong to the type shown before this change; read them only if it's the same type.
    var same = type === (b.action || {}).type;
    var val = function (id) { var el = $(id); return same && el.length ? el.val() : undefined; };
    var num = function (id) { var n = parseInt(val(id), 10); return isNaN(n) ? undefined : n; };
    if (type === 'announce') {
      a.file = val('#rb-e-file'); a.duck = num('#rb-e-duck'); a.busy = val('#rb-e-busy'); a.volume = num('#rb-e-volume');
      if (a.duck === undefined) { a.duck = (same && b.action.duck !== undefined) ? b.action.duck : 25; }
      var room = val('#rb-e-room');
      if (room === 'tapestop') {
        a.mode = 'tapestop';
        a.after = val('#rb-e-after') || (isTapeStop(b.action) ? b.action.after : undefined) || 'spinup';
        a.tapestop = readTune(isTapeStop(b.action) ? b.action.tapestop : undefined);
      }
    } else if (type === 'aa') {
      a.slot = num('#rb-e-slot');
    } else if (type === 'pause') {
      a.minutes = num('#rb-e-minutes') || 10;
      a.playlist = 'fpp-remote-buttons_Pause_' + a.minutes;
      var clip = val('#rb-e-pause-clip');
      a.then = clip ? {type: 'announce', file: clip, duck: 25} : undefined;
    } else if (type === 'playlist') {
      a.playlist = val('#rb-e-playlist');
    } else if (type === 'stop') {
      a.mode = val('#rb-e-mode') || 'graceful';
      if (a.mode !== 'graceful' && val('#rb-e-closing')) { a.playlist = val('#rb-e-closing'); }
      if (a.mode === 'tapestop') { a.tapestop = readTune(b.action.mode === 'tapestop' ? b.action.tapestop : undefined, TAPESTOP_STOP_KEYS); }
      var stopClip = $('#rb-e-stop-clip').length ? val('#rb-e-stop-clip') : thenClip(b.action || {});
      if (a.mode !== 'graceful' && stopClip) { a.then = {type: 'announce', file: stopClip, duck: 25}; }
    } else if (type === 'effect') {
      a.effect = val('#rb-e-effect');
      a['do'] = val('#rb-e-do') || 'toggle';
    } else if (type === 'bass') {
      $.extend(a, same ? readBassHold('rb-e-bass', b.action) : {});
    } else if (type === 'command') {
      a.command = val('#rb-e-command');
      a.args = (val('#rb-e-args') || '').split('\n').map(function (x) { return x.trim(); }).filter(Boolean);
    }
    Object.keys(a).forEach(function (k) { if (a[k] === undefined || a[k] === '') { delete a[k]; } });
    // Keep the old fields only when the type is unchanged (a new type starts clean).
    // Same type: keep fields this editor doesn't show (e.g. a stop's closing announcement).
    b.action = same ? $.extend({}, b.action, a) : a;
    if ((type === 'pause' || type === 'stop') ? !a.then : true) { delete b.action.then; }
    if (type === 'stop' && !a.playlist) { delete b.action.playlist; }
    if (type === 'stop' && !a.tapestop) { delete b.action.tapestop; }
    if (type === 'announce' && (a.volume === undefined || a.volume === 100)) { delete b.action.volume; }   // 100 = as recorded
    if (type === 'announce' && a.mode !== 'tapestop' && $('#rb-e-room').length) {      // back to ducking (lowering the show volume)
      delete b.action.mode; delete b.action.after; delete b.action.tapestop;
    }
    if (type === 'announce' && a.mode === 'tapestop' && !a.tapestop) { delete b.action.tapestop; }
    if (type === 'bass') { b.action = a; }      // only what's on screen: strength, until, minutes
    readBass(b);
    readEffect(b);
    b.label = $('#rb-e-label').val().trim();
    if ($('#rb-e-color-auto').prop('checked')) { delete b.color; } else { b.color = $('#rb-e-color').val(); }
    var cooldown = parseInt($('#rb-e-cooldown').val(), 10);
    if (cooldown > 0) { b.cooldown = cooldown; } else { delete b.cooldown; }
    var confirmText = $('#rb-e-confirm').val().trim();
    if (confirmText) { b.confirm = confirmText; } else { delete b.confirm; }
    if ($('#rb-e-alert').prop('checked')) { b.alert = true; } else { delete b.alert; }
    if ($('#rb-e-high').prop('checked')) { b.priority = 'high'; } else { delete b.priority; }
  }
  function closeEditor(save) {
    if (save) {
      readEditor();
      var b = editing.button;
      if (!b.label) { return fail('Give the button a label.'); }
      if (editing.index === null) {
        b.id = slug(b.label, draft.buttons.map(function (x) { return x.id; }));
        draft.buttons.push(b);
      } else {
        draft.buttons[editing.index] = b;
      }
      dirty(true);
    }
    editing = null;
    bootstrap.Modal.getOrCreateInstance(document.getElementById('rb-editor')).hide();
    renderButtons();
    renderProfiles();
  }
  function deleteButton(i) {
    var b = draft.buttons[i];
    if (!confirm('Delete the button "' + b.label + '"? It is removed from every profile.')) { return; }
    draft.buttons.splice(i, 1);
    draft.profiles.forEach(function (p) { p.buttons = (p.buttons || []).filter(function (id) { return id !== b.id; }); });
    dirty(true);
    renderButtons();
    renderProfiles();
  }

  // Copy from Big Buttons: reads that plugin's saved buttons (FPP's config/plugin.fpp-BigButtons.json, through
  // FPP's own configfile API) and makes our own FPP command buttons from the ones that can go behind a link.
  // It only reads: Big Buttons' file is never written, and nothing stays linked to it.
  var bbItems = [];
  function bbColor(c) {
    c = String(c || '').trim();
    if (/^#?[0-9a-f]{6}$/i.test(c)) { return '#' + c.replace('#', '').toLowerCase(); }
    if (!c) { return null; }
    var ctx = document.createElement('canvas').getContext('2d');
    ctx.fillStyle = '#010203';
    ctx.fillStyle = c;                     // a CSS color name such as "red"; anything else is ignored
    return /^#[0-9a-f]{6}$/i.test(ctx.fillStyle) && ctx.fillStyle !== '#010203' ? ctx.fillStyle : null;
  }
  function bbTabs(cfg) {
    // Current Big Buttons saves a list of tabs; very old versions saved one {buttons: {...}}.
    var tabs = $.isArray(cfg) ? cfg : (cfg && cfg.buttons ? [{title: '', buttons: cfg.buttons}] : []);
    return tabs.map(function (t) {
      var list = t && t.buttons ? t.buttons : [];
      var keys = Object.keys(list).sort(function (a, b) { return a - b; });
      return {title: (t && t.title) || '', buttons: keys.map(function (k) { return list[k]; }).filter(function (b) { return b && typeof b === 'object'; })};
    });
  }
  function bbCheck(b) {
    var cmd = b.command || '';
    if (!cmd) { return {skip: 'It has no action set.'}; }
    if (cmd === 'Browser URL') { return {skip: 'It opens a web page on the phone, which isn\'t a show action.'}; }
    if (ALLOWED_COMMANDS.indexOf(cmd) < 0) {
      return {skip: '"' + cmd + '" can\'t be put behind a link: it reaches beyond the show, or comes from another plugin.'};
    }
    var args = (b.args || []).map(String);
    var same = draft.buttons.some(function (d) {
      return d.action && d.action.type === 'command' && d.action.command === cmd &&
        JSON.stringify((d.action.args || []).map(String)) === JSON.stringify(args);
    });
    return {args: args, same: same,
            note: b.multisyncCommand === true || b.multisyncCommand === 'true' ? 'Big Buttons also sent this to other players; here it runs on this player only.' : ''};
  }
  function openBigButtons() {
    $.ajax({url: '/api/configfile/plugin.fpp-BigButtons.json', dataType: 'json', cache: false}).then(function (cfg) {
      bbItems = [];
      var html = '';
      bbTabs(cfg).forEach(function (tab) {
        if (!tab.buttons.length) { return; }
        html += '<h6 class="mt-3">' + esc(tab.title || 'Buttons') + '</h6><ul class="list-group mb-2">';
        tab.buttons.forEach(function (b) {
          var i = bbItems.length, c = bbCheck(b), label = String(b.description || b.command || 'Button').trim().slice(0, 60);
          bbItems.push({label: label, color: bbColor(b.color), command: b.command, args: c.args, ok: !c.skip});
          var color = bbItems[i].color ? '<span class="rb-swatch me-2" data-color="' + esc(bbItems[i].color) + '"></span>' : '';
          html += '<li class="list-group-item"><div class="form-check mb-0">' +
            '<input class="form-check-input rb-bb-pick" type="checkbox" id="rb-bb-' + i + '" data-i="' + i + '"' +
            (c.skip ? ' disabled' : (c.same ? '' : ' checked')) + '>' +
            '<label class="form-check-label" for="rb-bb-' + i + '">' + color + '<b>' + esc(label) + '</b>' +
            '<span class="d-block small text-body-secondary">' + esc(b.command || 'No action') +
            (c.args && c.args.length ? ': ' + esc(c.args.join(', ')) : '') + '</span>' +
            (c.skip ? '<span class="d-block small text-danger-emphasis">Can\'t be copied. ' + esc(c.skip) + '</span>' : '') +
            (c.same ? '<span class="d-block small text-body-secondary">You already have a button that does this.</span>' : '') +
            (c.note ? '<span class="d-block small text-warning-emphasis">' + esc(c.note) + '</span>' : '') +
            '</label></div></li>';
        });
        html += '</ul>';
      });
      if (!bbItems.length) {
        return toast('Big Buttons has no buttons saved on this player yet.', true);
      }
      $('#rb-bb-list').html(html).find('.rb-swatch').each(function () { this.style.backgroundColor = $(this).attr('data-color'); });
      bootstrap.Modal.getOrCreateInstance(document.getElementById('rb-bb')).show();
    }, function () {
      toast('No Big Buttons buttons found on this player. Install the Big Buttons plugin and save some buttons there first.', true);
    });
  }
  function copyBigButtons() {
    var ids = draft.buttons.map(function (b) { return b.id; }), copied = 0;
    $('#rb-bb-list .rb-bb-pick:checked').each(function () {
      var it = bbItems[$(this).data('i')];
      if (!it || !it.ok) { return; }
      var b = {id: slug(it.label, ids), label: it.label, action: {type: 'command', command: it.command, args: it.args}};
      if (it.color) { b.color = it.color; }
      ids.push(b.id);
      draft.buttons.push(b);
      copied++;
    });
    bootstrap.Modal.getOrCreateInstance(document.getElementById('rb-bb')).hide();
    if (!copied) { return; }
    dirty(true); renderButtons(); renderProfiles();
    toast('Copied ' + copied + ' button' + (copied === 1 ? '' : 's') + '. Add ' + (copied === 1 ? 'it' : 'them') +
          ' to profiles on the People & links tab, then click Save changes.');
  }

  // Profiles and people

  function renderProfiles() {
    renderPreview();
    var box = $('#rb-profiles').empty();
    draft.profiles.forEach(function (p, i) {
      var saved = state.settings.profiles.some(function (s) { return s.id === p.id; });
      var hasPin = !!state.pins[p.id];
      var risky = false, offline = false;
      var checks = draft.buttons.map(function (b) {
        var on = (p.buttons || []).indexOf(b.id) >= 0;
        var caution = riskOf(b.action) === 'caution';
        risky = risky || (on && caution);
        offline = offline || (on && (b.action || {}).type === 'offline');
        return '<div class="form-check"><input class="form-check-input rb-p-btn" type="checkbox" id="rb-p' + i + '-' + esc(b.id) + '" data-i="' + i + '" data-b="' + esc(b.id) + '"' + (on ? ' checked' : '') + '>' +
          '<label class="form-check-label" for="rb-p' + i + '-' + esc(b.id) + '">' + esc(b.label) + (caution ? ' <span class="badge text-bg-warning">caution</span>' : '') + '</label></div>';
      }).join('');
      var pinNote = !saved ? 'Save first to set a PIN.' : hasPin ? 'A PIN is set. Caution buttons ask for it.' : 'No PIN.';
      var warn = offline && !hasPin ?
        '<div class="alert alert-danger py-1 px-2 small mt-2 mb-0">An emergency off button needs a PIN on this profile. ' +
        (saved ? 'Set one below' : 'Untick it, save, set a PIN') + ', then add the button: Save won\'t accept it without one.</div>' :
        risky && !hasPin && p.id !== 'owner' ?
        '<div class="alert alert-warning py-1 px-2 small mt-2 mb-0">This profile can change or end the show with no PIN.</div>' : '';
      box.append(
        '<div class="col-md-6 col-xl-4"><div class="card h-100"><div class="card-body">' +
        '<div class="d-flex gap-2 mb-2"><input class="form-control rb-p-name" data-i="' + i + '" value="' + esc(p.name) + '" maxlength="40" aria-label="Profile name">' +
        '<button type="button" class="btn btn-sm btn-outline-danger rb-p-del" data-i="' + i + '" title="Delete profile">✕</button></div>' +
        checks +
        '<div class="form-check mt-2"><input class="form-check-input rb-p-alert" type="checkbox" id="rb-p' + i + '-alert" data-i="' + i + '"' + (p.alert_all ? ' checked' : '') + '>' +
        '<label class="form-check-label" for="rb-p' + i + '-alert">Alert me on every press</label></div>' +
        '<div class="d-flex flex-wrap align-items-center gap-2 mt-2"><label class="small" for="rb-p' + i + '-hour">Presses per hour, per person</label>' +
        '<input type="number" class="form-control form-control-sm rb-hour-box rb-p-hour" id="rb-p' + i + '-hour" data-i="' + i + '" min="0" max="1000" value="' + esc(p.max_per_hour || 0) + '">' +
        info('The most presses each person with this profile can make in an hour, across all their buttons. Stops a link from being used to play announcements over and over. 0 = no limit.') + '</div>' +
        '<div class="small text-body-secondary mt-2">' + pinNote + '</div>' +
        (saved ? '<div class="d-flex gap-2 mt-1"><input type="password" inputmode="numeric" maxlength="4" class="form-control form-control-sm rb-p-pin" data-i="' + i + '" placeholder="4 digits" aria-label="New PIN" autocomplete="new-password">' +
          '<button type="button" class="btn btn-sm btn-outline-primary text-nowrap rb-p-setpin" data-i="' + i + '">Set PIN</button>' +
          (hasPin ? '<button type="button" class="btn btn-sm btn-outline-danger text-nowrap rb-p-clearpin" data-i="' + i + '">Remove</button>' : '') + '</div>' : '') +
        warn + '</div></div></div>');
    });
    var select = $('#rb-new-profile');
    var chosen = select.val();
    select.html(options(draft.profiles.map(function (p) { return p.id; }), chosen, draft.profiles.map(function (p) { return p.name; })));
    renderLinks();
  }

  var remote = null;      // the last reply from GET remote (Tailscale, Cloudflare and port forwarding)
  var MODE_NAME = {tailscale: 'Tailscale Funnel', cloudflare: 'Cloudflare Tunnel', portforward: 'port forwarding'};
  // Port forwarding is public once the button page serves HTTPS for the internet (apply.sh closes it while the safety switch is tripped).
  function pfOn(r) {
    var pf = r.portforward || {};
    return !!(r.want && r.want.portforward && pf.listening && pf.url && state && state.enabled);
  }
  // The button page's public address, if the chosen way in has one working: links use it.
  function publicUrl(r) {
    if (!r) { return null; }
    var mode = accessMode(r), cf = r.cloudflare || {};
    if (mode === 'cloudflare') { return cf.on && cf.url ? cf.url : null; }
    if (mode === 'tailscale') { return r.funnel && r.funnel.on && r.funnel.url ? r.funnel.url : null; }
    if (mode === 'portforward') { return pfOn(r) ? r.portforward.url : null; }
    return null;
  }
  function isPublic(r) {
    return !!(r && ((r.funnel && r.funnel.on) || (r.cloudflare && r.cloudflare.on) || pfOn(r)));
  }
  function guestUrl(token) {
    var base = publicUrl(remote);
    return base ? base + token + '/' : homeUrl(token);
  }
  // The same link straight to this player: the button page always answers on the home network too,
  // so it still works while the internet, the tunnel or remote access is down (safety switch, emergency off).
  function homeUrl(token) {
    return location.protocol.replace('https', 'http') + '//' + location.hostname + ':' + state.port + '/' + token + '/';
  }
  function renderLinks() {
    var body = $('#rb-links').empty();
    if (!draft.links.length) { body.append('<tr><td colspan="5" class="text-body-secondary">No one yet. Add a person below.</td></tr>'); }
    draft.links.forEach(function (l, i) {
      var saved = state.links.filter(function (s) { return s.id === l.id; })[0];
      var two = !!publicUrl(remote) && !homeClosed(remote);
      // One line per address, as plain text with small actions; with a public address, the home one goes second.
      function line(label, url, home) {
        return '<div class="rb-link-line">' + (label ? '<span class="text-body-secondary">' + label + '</span> ' : '') +
          '<code class="user-select-all text-break">' + esc(url) + '</code>' +
          '<span class="rb-link-actions"><button type="button" class="btn btn-link btn-sm p-0 rb-copy" data-i="' + i + '"' +
          (home ? ' data-home="1"' : '') + '>Copy</button>' +
          (home ? '' : '<button type="button" class="btn btn-link btn-sm p-0 rb-qr" data-i="' + i + '">QR</button>') + '</span></div>';
      }
      var link = saved && saved.token ?
        '<div class="rb-link-lines">' + line(two ? 'From anywhere:' : '', guestUrl(saved.token), false) +
        (two ? line('On the home network:', homeUrl(saved.token), true) : '') +
        '<div class="rb-qr-box bg-white mt-2" id="rb-qr-' + i + '" hidden></div></div>' :
        '<span class="text-body-secondary">Save to make the link</span>';
      body.append('<tr><td class="rb-l-name">' + esc(l.name) + '</td>' +
        '<td data-label="Profile"><select class="form-select form-select-sm rb-l-profile" data-i="' + i + '" aria-label="Profile">' +
        options(draft.profiles.map(function (p) { return p.id; }), l.profile, draft.profiles.map(function (p) { return p.name; })) + '</select></td>' +
        '<td data-label="Quiet"><input class="form-check-input rb-l-quiet" type="checkbox" data-i="' + i + '"' + (l.quiet ? ' checked' : '') + ' aria-label="Quiet"></td>' +
        '<td class="rb-link-cell" data-label="Link">' + link + '</td>' +
        '<td class="rb-l-actions"><div class="d-flex gap-2 justify-content-end">' +
        (saved && saved.token ? '<button type="button" class="btn btn-sm btn-outline-warning text-nowrap rb-reset" data-i="' + i +
          '" title="Make a new link; the old one stops working">New link</button>' : '') +
        '<button type="button" class="btn btn-sm btn-outline-danger rb-l-del" data-i="' + i + '">Remove</button></div></td></tr>');
    });
  }
  function linkToken(i) {
    var saved = state.links.filter(function (s) { return s.id === draft.links[i].id; })[0];
    return saved && saved.token;
  }

  // Turning on, step by step: after Turn back on (which may reinstall the chosen way in's Tailscale or cloudflared) or the
  // switch, the Status tab shows what's happening until the button page and the chosen way in are up,
  // then says so, or says what failed. Without it the page only knew after a reload.
  var startup = null;      // {why, started, seen: {ts, cf}, done, timer}
  var STARTUP_LIMIT = 5 * 60 * 1000;
  function watchStartup(why) {
    if (startup && startup.timer) { clearTimeout(startup.timer); }
    startup = {why: why, started: Date.now(), seen: {}, done: false, timer: null};
    renderStartup();
    stepStartup();
  }
  function stepStartup() {
    var s = startup;
    $.when(call('GET', 'state').then(load), loadRemote()).always(function () {
      if (s !== startup) { return; }
      renderStartup();
      if (!s.done) { s.timer = setTimeout(stepStartup, 3000); }
    });
  }
  function renderStartup() {
    var box = $('#rb-progress'), s = startup;
    if (!s) { box.prop('hidden', true); return; }
    var r = remote || {}, cf = r.cloudflare || {}, want = r.want || {}, mode = remote ? accessMode(r) : 'home';
    if (r.installing) { s.seen.ts = true; }
    if (cf.installing) { s.seen.cf = true; }
    var steps = [], failed = null;
    var step = function (label, state_, detail) { steps.push({label: label, state: state_, detail: detail}); };
    step('Starting the button page', state.running ? 'done' : 'working');
    if (s.seen.ts) {
      step('Installing Tailscale (same address as before)', r.installing ? 'working' : r.installed ? 'done' : 'failed', r.installed ? '' : r.install_output);
    }
    if (s.seen.cf) {
      step('Installing cloudflared', cf.installing ? 'working' : cf.installed ? 'done' : 'failed', cf.installed ? '' : cf.install_output);
    }
    var wayIn = {tailscale: ['Turning Tailscale Funnel back on', want.funnel], cloudflare: ['Connecting the Cloudflare tunnel', want.cloudflare],
                 portforward: ['Opening the forwarded port', want.portforward]}[mode];
    if (wayIn && wayIn[1] && !state.tripped) {
      step(wayIn[0], publicUrl(r) ? 'done' : 'working');
    }
    steps.forEach(function (x) { if (x.state === 'failed' && !failed) { failed = x; } });
    var allDone = steps.every(function (x) { return x.state === 'done'; });
    var late = Date.now() - s.started > STARTUP_LIMIT;
    if (!state.enabled) {
      s.done = true; box.prop('hidden', true); return;
    }
    if (state.fppd === false) { s.done = true; }
    var icon = {done: '<span class="text-success" aria-hidden="true">✓</span>', failed: '<span class="text-danger" aria-hidden="true">✗</span>',
                working: '<span class="spinner-border spinner-border-sm text-secondary" aria-hidden="true"></span>'};
    var list = '<ul class="list-unstyled mb-0 mt-2">' + steps.map(function (x) {
      var still = x.state === 'working' && (failed || late);
      return '<li class="d-flex gap-2 align-items-start"><span style="width:1.2em">' + (still ? icon.failed : icon[x.state]) + '</span><div>' +
        esc(x.label) + (x.state === 'done' ? '' : still ? ': not finished' : x.state === 'failed' ? ': failed' : '…') +
        (x.state === 'failed' && x.detail ? '<pre class="small border rounded p-2 mt-1 mb-0 rb-pre">' + esc(x.detail) + '</pre>' : '') + '</div></li>';
    }).join('') + '</ul>';
    var title, cls;
    if (state.fppd === false) {
      title = 'FPP is stopped, so Remote Buttons waits for it. Everything comes back when FPP starts.'; cls = 'alert-secondary';
    } else if (allDone) {
      s.done = true;
      title = (s.why === 'restore' ? 'Remote Buttons is back on.' : 'Remote Buttons is on.') + ' People can use their links' +
        (publicUrl(r) ? ', at home and from the internet.' : ' on your home network.');
      cls = 'alert-success';
    } else if (failed || late) {
      s.done = true;
      title = (failed ? 'Something didn\'t work.' : 'This is taking longer than it should.') +
        ' See the steps below, the Remote access tab, and the plugin log (Help &gt; Logs).';
      cls = 'alert-danger';
    } else {
      title = s.why === 'restore' ? 'Turning back on… this can take a few minutes when Tailscale or cloudflared is reinstalled.' :
        'Turning on… this takes a few seconds.';
      cls = 'alert-info';
    }
    box.attr('class', 'alert mb-3 ' + cls).html('<div class="d-flex align-items-start gap-2"><div class="flex-grow-1"><b>' + title + '</b>' + list +
      '</div>' + (s.done ? '<button type="button" class="btn-close" id="rb-progress-close" aria-label="Close"></button>' : '') + '</div>').prop('hidden', false);
  }

  // Remote access (Tailscale Funnel)

  var remoteTimer = null;
  function loadRemote() {
    return call('GET', 'remote').then(function (r) {
      var was = publicUrl(remote);
      remote = r;
      renderRemote();
      if (publicUrl(r) !== was) { renderLinks(); }
    }, function (msg) { $('#rb-ts-steps, #rb-cf-steps, #rb-pf-steps').html('<li class="list-group-item">' + esc(msg) + '</li>'); });
  }
  function busy(r) {
    var cf = r.cloudflare || {}, pf = r.portforward || {};
    if (accessMode(r) === 'portforward') {
      // Waiting for the first address check or certificate, or for the owner's phone test.
      return pf.configured && (!pf.dns || (pf.cert && pf.cert.working) || (pf.dns.ok && !pf.cert) ||
        (pfOn(r) && !pf.last_visit));
    }
    if (accessMode(r) === 'cloudflare') {
      return cf.installing || cf.updating || (r.want && r.want.cloudflare && cf.installed && cf.token && cf.token.saved && !cf.on);
    }
    return r.installing || r.updating || r.connecting || (r.funnel && r.funnel.pending) ||
      (r.installed && r.state && r.state !== 'Running' && r.auth_url) || (r.want && r.want.funnel && r.state === 'Running' && !r.funnel.on);
  }
  // Review item 19: Tailscale and cloudflared face the internet, so keep them current. The plugin checks
  // once a day for a newer version of the one in use (remote_buttons/updates.py), whoever installed it.
  // Update updates a copy the plugin installed, or, after a warning, one installed from the vendor's
  // package source some other way; a copy installed another way is updated the way it was installed.
  function updateBox(x, name, action) {
    var html = '', cls = action === 'cf-update' ? 'rb-cf-do' : 'rb-ts-do', mine = x.how_installed === 'plugin';
    if (x.updating) {
      return '<p class="mt-2 mb-0">Updating ' + esc(name) + '…</p>' + (x.update_output ?
        '<pre class="small border rounded p-2 mt-2 mb-0 rb-pre">' + esc(x.update_output) + '</pre>' : '');
    }
    var ver = x.version ? String(x.version).split('-')[0] : '';      // Tailscale's is 1.106.6-t1234abcd
    var have = ver ? esc(name) + ' ' + esc(ver) : esc(name);
    var line;
    if (x.newer) {
      line = '<b>' + esc(name) + ' ' + esc(x.latest) + ' is available.</b> This player has ' + esc(ver || 'an older version') +
        '. It connects to the internet, so update it.';
    } else if (x.latest) {
      line = have + ' is the newest version.';
    } else {
      line = x.latest_error ? esc(x.latest_error) : 'Not checked for a newer version yet.';
    }
    var days = x.latest_checked ? Math.floor((Date.now() / 1000 - x.latest_checked) / 86400) : null;
    var when = days === null ? '' : ' Checked ' + (days < 1 ? 'today' : days === 1 ? 'yesterday' : days + ' days ago') +
      '; it\'s checked once a day.';
    // The daily check runs while the program runs: cloudflared while Remote Buttons is on, Tailscale while connected.
    if (name === 'Tailscale' ? x.state !== 'Running' : (state && !state.enabled)) {
      when += ' Update checks are paused while ' + (name === 'Tailscale' ? 'Tailscale is disconnected.' : 'Remote Buttons is off.');
    }
    var label = x.newer ? 'Update to ' + esc(x.latest) : 'Check for updates';
    if (x.how_installed === 'other') {
      html += '<div class="alert alert-warning small mt-2 mb-0">' + line + when + '<br>' + esc(name) + ' on this player wasn\'t installed by ' +
        'Remote Buttons, and not from ' + esc(name === 'Tailscale' ? 'Tailscale' : 'Cloudflare') + '\'s package source, so it can\'t ' +
        'be updated here. Update it the way it was installed.</div>';
    } else if (!mine) {
      html += '<div class="alert alert-warning small mt-2 mb-0">' + line + when + '<br>' + esc(name) + ' on this player was installed ' +
        'some other way, not by Remote Buttons' + (x.fpp_tailscale_plugin ? ' (perhaps by the Tailscale plugin)' : '') + '. ' +
        'Updating it here updates it for everything on this player that uses it.' +
        '<div class="mt-2"><button type="button" class="btn btn-sm ' + (x.newer ? 'btn-warning' : 'btn-outline-secondary') + ' ' + cls +
        '" data-action="' + action + '" data-shared="1">' + (x.newer ? 'Update anyway to ' + esc(x.latest) : 'Check for updates anyway') +
        '</button></div></div>';
    } else {
      html += '<div class="d-flex flex-wrap align-items-center gap-2 mt-2">' +
        '<button type="button" class="btn btn-sm ' + (x.newer ? 'btn-primary' : 'btn-outline-secondary') + ' ' + cls +
        '" data-action="' + action + '">' + label + '</button>' +
        '<span class="small ' + (x.newer || x.latest_error ? 'text-warning-emphasis' : 'text-body-secondary') + '">' + line + when + '</span></div>';
    }
    if (x.update_output) {
      html += '<pre class="small border rounded p-2 mt-2 mb-0 rb-pre">' + esc(x.update_output) + '</pre>';
    }
    return html;
  }
  // Port forwarding's port (rb-6sl): one number, outside on the router and inside here. Changing it
  // changes every person's link and the router rule, so the page says so before and after.
  function pfPortEditor(pf) {
    var port = pf.port || 8443;
    return '<div class="small mt-2 rb-pf-port">' +
      '<span class="rb-pf-port-show">Port <code>' + esc(port) + '</code>' +
      ' <button type="button" class="buttons btn-outline-secondary btn-sm ms-1 rb-pf-port-edit">Change</button></span>' +
      '<span class="rb-pf-port-form d-none"><label class="me-1" for="rb-pf-port-input">New port</label>' +
      '<input type="number" min="1025" max="65535" class="form-control form-control-sm d-inline-block w-auto me-1" id="rb-pf-port-input" ' +
      'value="' + esc(port) + '">' +
      '<button type="button" class="buttons btn-primary btn-sm me-1 rb-pf-port-save">Save</button>' +
      '<button type="button" class="buttons btn-outline-secondary btn-sm rb-pf-port-cancel">Cancel</button>' +
      '<span class="d-block text-body-secondary mt-1">1025 to 65535, not used by anything else on this player. Changing it changes every ' +
      'person\'s link, and the rule on your router.</span></span></div>';
  }

  function pollRemote() {
    clearTimeout(remoteTimer);
    if (!$('#rb-tab-remote').hasClass('active')) { return; }
    loadRemote().always(function () {
      if (remote && busy(remote)) { remoteTimer = setTimeout(pollRemote, 3000); }
    });
  }
  function remoteAction(action, extra) {
    $('#rb-ts-steps button, #rb-cf-steps button, #rb-pf-steps button, .rb-mode').prop('disabled', true);
    call('POST', 'remote', $.extend({action: action}, extra)).then(function (r) { remote = r; renderRemote(); renderLinks(); pollRemote(); }, function (msg) {
      fail(msg); renderRemote();
    });
  }
  function qrInto(box, text) {
    call('POST', 'qr', {text: text}).then(function (r) { box.html(r.svg); });
  }
  var wantsInternet = false;     // ticked "I understand the risks" but hasn't picked an option yet
  // The way in: the owner's choice, or, before the first choice, whatever is already set up.
  function accessMode(r) {
    if (r.want && ['home', 'tailscale', 'cloudflare', 'portforward'].indexOf(r.want.access) >= 0) { return r.want.access; }
    if ((r.want && r.want.cloudflare) || (r.cloudflare && r.cloudflare.on)) { return 'cloudflare'; }
    return (r.want && r.want.funnel) || (r.funnel && r.funnel.on) ? 'tailscale' : 'home';
  }
  function renderRemote() {
    var r = remote;
    if (!r || !state) { return; }
    var mode = accessMode(r);
    // "I understand the risks" only reveals the internet options; nothing changes until one is chosen.
    var internet = mode !== 'home' || wantsInternet;
    $('#rb-remote-warn').prop('hidden', state.enabled);
    $('#rb-risk-' + (internet ? 'internet' : 'home')).prop('checked', true);
    $('#rb-internet-options').prop('hidden', !internet);
    $('.rb-mode').prop('disabled', false);
    $('.rb-mode').prop('checked', function () { return $(this).val() === mode; });
    // Agreed to the risks but no option chosen yet: say what to do next, and point at the one that works today.
    var choosing = internet && mode === 'home';
    $('#rb-mode-prompt').prop('hidden', !choosing);
    $('label[for^="rb-mode-"]').toggleClass('rb-mode-next', choosing);
    $('.rb-access').each(function () {
      var m = $(this).data('mode');
      $(this).prop('hidden', m === 'home' ? internet : m !== mode);
    });
    var kept = [];
    if (r.installed && r.state === 'Running') { kept.push('Tailscale is still installed and signed in'); }
    if (r.cloudflare && r.cloudflare.token && r.cloudflare.token.saved) { kept.push('your Cloudflare tunnel token is kept'); }
    if (r.portforward && r.portforward.configured) { kept.push('your port forwarding name and certificate are kept'); }
    $('#rb-home-note').text(kept.length ? kept.join('; ') + ' on this player; only the button page\'s public address is off.' : '');
    // Moved away from Tailscale but still connected: FPP can still be opened from the tailnet; offer to disconnect.
    var tsOn = r.installed && r.state === 'Running' && mode !== 'tailscale';
    $('#rb-ts-elsewhere').prop('hidden', !tsOn).html(tsOn ? '<div class="alert alert-secondary mb-0"><p class="mb-2"><b>This player is still ' +
      'connected to Tailscale.</b> ' + (r.firewall === 'block' ? 'Your other Tailscale devices can\'t open FPP here (SSH still works).' :
      'Your other Tailscale devices can still open FPP\'s pages here without a password.') + ' Disconnect it if you no longer need it' +
      (r.fpp_tailscale_plugin || !r.installed_by_plugin ? '; other things on this player may use it, such as ' +
        (r.fpp_tailscale_plugin ? 'the Tailscale plugin.' : 'your own access over Tailscale.') : '.') + '</p>' +
      '<button type="button" class="buttons btn-outline-secondary btn-sm rb-ts-do" data-action="ts-disconnect">Disconnect from Tailscale</button></div>' : '');
    if (mode === 'tailscale') { renderTailscale(r); }
    if (mode === 'cloudflare') { renderCloudflare(r); }
    if (mode === 'portforward') { renderPortForward(r); }
    renderHomeNet(mode);
    renderChecklist();
  }
  // Review item 26: with a tunnel, the button page can stop answering on the home network (port 8098):
  // people then reach it only through the tunnel's address. Open by default.
  function homeClosed(r, setting) {     // setting: the owner's choice, whatever the way in
    var closed = !!(r && r.want && r.want.home === 'closed');
    return setting ? closed : closed && ['tailscale', 'cloudflare'].indexOf(accessMode(r)) >= 0;
  }
  function renderHomeNet(mode) {
    var tunnel = mode === 'tailscale' || mode === 'cloudflare', closed = homeClosed(remote, true);
    $('#rb-home-net').prop('hidden', !tunnel).html(!tunnel ? '' :
      '<details class="border rounded p-3"' + (closed ? ' open' : '') + '><summary class="fw-semibold">Home network access: ' +
      (closed ? 'closed' : 'open') + '</summary><p class="mt-2">' + (closed ?
        'The button page answers only through the tunnel. Phones on your home network use the same links as everyone else, ' +
        'over the internet. If the tunnel is down (or the safety switch or emergency off takes the buttons off the internet), ' +
        'nobody can press buttons, at home either.' :
        'The button page also answers on your home network (port ' + esc(state.port) + '), so the home network links keep working ' +
        'while the internet or the tunnel is down. Anyone on your home network who has a link can use it that way.') + '</p>' +
      '<button type="button" class="buttons btn-outline-secondary btn-sm rb-home-do" data-action="' + (closed ? 'home-open' : 'home-close') + '">' +
      (closed ? 'Open it to the home network again' : 'Close it to the home network') + '</button></details>');
  }
  // Tailscale as four steps. Done steps show a tick and one line; the current step shows what to do.
  function renderTailscale(r) {
    var badge = $('#rb-ts-badge'), f = r.funnel || {}, safe = r.safety || {};
    var button = function (action, label, cls) {
      return '<button type="button" class="buttons ' + (cls || 'btn-primary') + ' rb-ts-do" data-action="' + action + '">' + label + '</button>';
    };
    var out = function (text) { return text ? '<pre class="small border rounded p-2 mt-2 mb-0 rb-pre">' + esc(text) + '</pre>' : ''; };
    var link = function (url) { return '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(url) + '</a>'; };
    var hhmm = function (t) { return new Date(t * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}); };
    var connected = r.installed && r.state === 'Running';
    // Disconnected by the plugin while it isn't needed (used only for Remote Buttons): still signed in.
    var parked = r.installed && r.installed_by_plugin && !!r.down_by_plugin && r.state === 'Stopped';
    var steps = [], current = -1;
    if (state.restore_pending) {
      badge.text('Waiting').attr('class', 'badge text-bg-warning');
      $('#rb-ts-steps').html('<li class="list-group-item">Waiting for <b>Turn back on</b> on the Status tab, after a Reinstall or an FPP ' +
        'upgrade. Your Tailscale settings are kept. If Tailscale is your way in and the plugin had installed it, it\'s reinstalled with the same address.</li>');
      $('#rb-ts-extra').html('');
      return;
    }

    steps.push({title: 'A Tailscale account', done: connected || parked,
      body: '<p class="mb-0">Make a free account at ' + link('https://login.tailscale.com/start') +
        ' if you don\'t have one. You can sign in with Google, Microsoft, Apple or GitHub. Already use Tailscale? Use that account.</p>'});

    var install;
    if (r.installed) {
      install = 'Installed' + (r.version ? ' (version ' + esc(r.version.split('-')[0]) + ')' : '') + '.' +
        updateBox(r, 'Tailscale', 'ts-update');
    } else if (r.installing) {
      install = '<p class="mb-0">Installing Tailscale. This takes a minute or two.</p>' + out(r.install_output);
    } else {
      install = '<p>Installs Tailscale from Tailscale\'s own package source. No command line needed.</p>' +
        button('install', 'Install Tailscale') + out(r.install_output);
    }
    steps.push({title: 'Install Tailscale on this player', done: r.installed, body: install});

    var signin;
    if (connected) {
      // Which tailnet and account: so the owner can tell it joined their own, not someone else's.
      // A personal tailnet is named after its account: say it once.
      signin = 'Signed in' + (r.tailnet ? ' to <b>' + esc(r.tailnet) + '</b>' : '') +
        (r.account && r.account !== r.tailnet ? ' by <b>' + esc(r.account) + '</b>' : '') + ' as <code>' + esc(r.dns_name) + '</code>' +
        ((r.tags || []).length ? ', tagged <code>' + esc(r.tags.join(', ')) + '</code>' : '') + '.' +
        '<span class="d-block fst-italic text-body-secondary mt-1">(Not your account? Sign it out with <code>tailscale logout</code>, ' +
        'or remove it on Tailscale\'s Machines page.)</span>';
    } else if (parked) {
      signin = '<p class="mb-2"><b>Signed in, and disconnected for now</b> because ' + esc(r.down_by_plugin) + '. Tailscale is used only ' +
        'for Remote Buttons on this player, so it connects again by itself when Remote Buttons is on, Tailscale is your way in and FPP ' +
        'is running.</p>' + useBox(r);
    } else if (r.auth_url) {
      signin = '<p><b>Approve this player in your Tailscale account:</b> open the link, or scan the code with your phone, and sign in.</p>' +
        '<p>' + link(r.auth_url) + '</p><div class="rb-qr-box bg-white" id="rb-ts-qr"></div>' +
        '<p class="small text-body-secondary mt-2 mb-0">Waiting for approval… this page continues by itself.</p>';
    } else {
      signin = '<p>Connects this player to your Tailscale account. You\'ll get a link and a QR code to approve it.</p>' +
        (r.installed ? button('connect', 'Sign in to Tailscale') : '');
    }
    steps.push({title: 'Sign this player in to Tailscale', done: connected || parked, body: signin});

    var pub, pubDone = false;
    if (safe.tripped && r.want.funnel) {
      badge.text(safe.manual ? 'Turned off' : 'Paused for safety').attr('class', 'badge text-bg-danger');
      pub = '<div class="alert alert-danger mb-2"><b>Taken off the internet ' + offBy(safe) + (safe.since ? ' at ' + esc(hhmm(safe.since)) : '') +
        '.</b> ' + esc(safe.reason || '') + '. ' +
        (safe.until ? 'It comes back by itself at ' + esc(hhmm(safe.until)) + '.' : 'It stays off until you turn it back on.') +
        ' Links still work on your home network.</div>' + button('funnel-on', 'Make public now', 'btn-outline-primary');
    } else if (f.on) {
      pubDone = true;
      badge.text('Public').attr('class', 'badge text-bg-success');
      pub = '<div class="alert alert-success mb-2"><p class="mb-2"><b>The button page is public.</b> Its internet address is ' +
        '<code class="rb-base-url">' + esc(f.url) + '</code></p>' +
        '<p class="mb-0">That address on its own always shows "Not found", to anyone, on purpose. Only each person\'s own link opens their ' +
        'buttons: the address plus their private code, from the People &amp; links tab. Those links now use this address and work from anywhere.</p></div>' +
        button('funnel-off', 'Stop publishing', 'btn-outline-danger');
    } else if (f.pending || (r.want.funnel && !f.output)) {
      badge.text('Turning on…').attr('class', 'badge text-bg-warning');
      pub = f.enable_url ?
        '<p><b>One more step at Tailscale (first time only):</b> open this link, sign in, and click <b>Enable</b> to allow Funnel ' +
          '(and HTTPS certificates) on your tailnet. This page continues by itself.</p><p>' + link(f.enable_url) + '</p>' +
          button('funnel-off', 'Cancel', 'btn-outline-secondary') :
        '<p class="mb-0">Turning on Funnel…</p>';
    } else {
      pub = '<p>Gives the button page a public address, https://<i>this-player</i>.ts.net. The first time, Tailscale asks you to allow ' +
        'Funnel on your account; a link appears here.</p>' +
        (!state.enabled ? '<p class="mb-0 text-body-secondary">Turn Remote Buttons on (Status tab) first.</p>' :
          connected ? button('funnel-on', 'Make the button page public') : '') + out(f.output);
    }
    steps.push({title: 'Publish the button page', done: pubDone, body: pub});

    // Step 1 can't be checked from here: it stays open as a note until the player is signed in.
    for (var i = 1; i < steps.length; i++) { if (!steps[i].done) { current = i; break; } }
    if (!badge.hasClass('text-bg-danger') && !pubDone && !(f.pending || r.want.funnel)) {
      badge.text(current <= 1 ? 'Not set up' : 'Step ' + (current + 1) + ' of 4').attr('class', 'badge text-bg-secondary');
    }
    var html = steps.map(function (st, k) {
      var mark = st.done ? '<span class="text-success fw-bold">✓</span> ' : '';
      var open = k === current || (k === 3 && pubDone) || (k === 0 && !st.done);
      var cls = 'list-group-item' + (k === current ? ' list-group-item-primary' : '') + (!st.done && k > current && current >= 0 ? ' text-body-secondary' : '');
      return '<li class="' + cls + '"><span class="fw-semibold">' + mark + st.title + '</span>' +
        (st.done && !open ? '<span class="small ms-2">' + (k === 0 ? '' : st.body) + '</span>' : '') +
        (open ? '<div class="mt-2">' + st.body + '</div>' : '') + '</li>';
    }).join('');
    $('#rb-ts-steps').html(html);
    if (r.installed && !connected && r.auth_url) { qrInto($('#rb-ts-qr'), r.auth_url); }

    // What being on a tailnet means, and the optional lockdown (content.php, #rb-ts-lock).
    var extra = '';
    if (connected) {
      extra = (r.installed_by_plugin ? useBox(r) : '') + tailnetBox(r, button);
      extra += '<p class="small text-body-secondary mt-2 mb-0">' + (r.installed_by_plugin ?
        (r.logs_off ? 'Log upload to Tailscale is turned off on this player.' : 'Turning off log upload to Tailscale…') :
        'You installed Tailscale yourself, so its settings, including log upload to Tailscale, stay as you set them.') + '</p>';
      // One Tailscale connection for everything on this player: say so when something else uses it too.
      if (r.fpp_tailscale_plugin || !r.installed_by_plugin) {
        extra += '<div class="alert alert-warning mt-3 mb-0"><b>This Tailscale connection is shared.</b> ' +
          (r.fpp_tailscale_plugin ? 'The Tailscale plugin uses it too. ' : 'It was set up outside Remote Buttons, and other things may use it. ') +
          'Signing this player out, disconnecting it or renaming it there also breaks people\'s links here. Remote Buttons only ' +
          'turns its own Funnel link on and off, and leaves Tailscale installed when it is uninstalled.</div>';
      }
    }
    $('#rb-ts-extra').html(extra);
  }

  // A Tailscale the plugin installed: only for Remote Buttons (disconnected while not needed), or also
  // to reach this player remotely (always connected). Someone else's Tailscale is never touched.
  function useBox(r) {
    var remote = r.use === 'remote';
    var opt = function (value, title, text) {
      var id = 'rb-ts-use-' + value, on = (value === 'remote') === remote;
      return '<div class="form-check' + (value === 'buttons' ? ' mb-2' : ' mb-0') + '">' +
        '<input class="form-check-input rb-ts-use" type="radio" name="rb-ts-use" id="' + id + '" value="' + value + '"' + (on ? ' checked' : '') + '>' +
        '<label class="form-check-label" for="' + id + '"><b>' + title + '</b> ' + text + '</label></div>';
    };
    return '<div class="alert alert-secondary mt-3 mb-0"><p class="mb-2"><b>How do you use Tailscale on this player?</b></p>' +
      opt('buttons', 'Only for Remote Buttons.', 'Tailscale disconnects whenever Remote Buttons is off, another way in is chosen or FPP ' +
        'is stopped, and connects again by itself.') +
      opt('remote', 'Also to reach this player remotely.', 'Tailscale stays connected all the time, for SSH or FPP\'s pages from away. ' +
        'The button page and Funnel still go off with Remote Buttons or FPP.') + '</div>';
  }

  // Other Tailscale devices and FPP. "Locked down" only when the plugin's own block is in place, which it
  // checks; a tag alone can't be confirmed from here (the access policy lives in the owner's account).
  function tailnetBox(r, button) {
    var fw = r.firewall, tagged = (r.tags || []).indexOf('tag:remote-buttons') >= 0;
    var guide = '<button type="button" class="btn btn-link p-0 align-baseline" data-bs-toggle="modal" data-bs-target="#rb-ts-lock">';
    if (r.userspace) {
      return '<div class="alert alert-danger mt-3 mb-0"><b>Tailscale runs in userspace networking mode here.</b> In this mode your other ' +
        'Tailscale devices reach FPP as if from the player itself, so FPP\'s UI password doesn\'t apply and no firewall rule can keep them out. ' +
        'Remote Buttons doesn\'t connect or turn on Funnel in this mode. Change tailscaled\'s settings (remove ' +
        '<code>--tun=userspace-networking</code>) to use it.</div>';
    }
    if (fw === 'block') {
      return '<div class="alert alert-success mt-3 mb-0"><p class="mb-2"><b>Locked down.</b> Your other Tailscale devices can\'t open FPP\'s ' +
        'pages or fppd on this player. SSH still works, and Funnel still publishes the button page.</p>' +
        button('ts-fpp-allow', 'Let my Tailscale devices open FPP', 'btn-outline-secondary btn-sm') + '</div>';
    }
    if (fw === 'ask') {
      return '<div class="alert alert-warning mt-3 mb-0"><p class="mb-2"><b>Should your other Tailscale devices be able to open FPP here?</b> ' +
        'Right now every device on your tailnet can open FPP\'s pages on this player without a password. This Tailscale was set up outside ' +
        'Remote Buttons, so nothing changes until you choose. Blocking keeps SSH working, but you can no longer manage FPP from those devices.</p>' +
        button('ts-fpp-block', 'Block FPP from them (recommended)', 'btn-primary btn-sm') + ' ' +
        button('ts-fpp-allow', 'Let them open FPP', 'btn-outline-secondary btn-sm') + '</div>';
    }
    var why = fw === 'unavailable' ? '<p class="mb-2">Remote Buttons couldn\'t add its block on this player (iptables isn\'t available). ' +
      'Use Tailscale\'s access policy instead: ' + guide + 'see the steps</button>.</p>' : '';
    return '<div class="alert alert-secondary mt-3 mb-0"><p class="mb-2"><b>Your tailnet can reach this whole player.</b> Funnel publishes only ' +
      'the button page to the internet, but every device on your tailnet, and anyone you share this player with, can open FPP\'s own ' +
      'pages here without a password, as someone on your home network can.</p>' + why +
      (tagged ? '<p class="mb-2">This player is tagged <code>tag:remote-buttons</code>, but Remote Buttons can\'t read your access policy ' +
        'from here, so it can\'t tell whether the tag keeps other devices out.</p>' : '') +
      (fw === 'unavailable' ? '' : button('ts-fpp-block', 'Block FPP from my Tailscale devices', 'btn-outline-primary btn-sm') + ' ') +
      guide + 'Or lock it down in Tailscale\'s access policy</button></div>';
  }

  // Cloudflare Tunnel as four steps, like Tailscale's: account, install, the tunnel's token, publish.
  function renderCloudflare(r) {
    var cf = r.cloudflare || {}, badge = $('#rb-cf-badge'), safe = r.safety || {}, want = r.want || {};
    if (state.restore_pending) {
      badge.text('Waiting').attr('class', 'badge text-bg-warning');
      $('#rb-cf-steps').html('<li class="list-group-item">Waiting for <b>Turn back on</b> on the Status tab, after a Reinstall or an FPP ' +
        'upgrade. Your tunnel token is kept. If Cloudflare is your way in and the plugin had installed cloudflared, it\'s reinstalled.</li>');
      return;
    }
    var button = function (action, label, cls) {
      return '<button type="button" class="buttons ' + (cls || 'btn-primary') + ' rb-cf-do" data-action="' + action + '">' + label + '</button>';
    };
    var out = function (text) { return text ? '<pre class="small border rounded p-2 mt-2 mb-0 rb-pre">' + esc(text) + '</pre>' : ''; };
    var link = function (url, text) { return '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(text || url) + '</a>'; };
    var hhmm = function (t) { return new Date(t * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}); };
    var saved = cf.token && cf.token.saved;
    var routeSteps = '<ol class="mb-2">' +
      '<li>If Cloudflare\'s tunnel setup is still open, click <b>Continue</b> to finish it: it now sees this player.</li>' +
      '<li>Click your tunnel\'s name, open <b>Routes</b>, click <b>Add route</b> and choose <b>Published application</b>.</li>' +
      '<li><b>Domain:</b> pick yours from the list. <b>Subdomain:</b> anything you like, e.g. <code>lights</code>. ' +
        '<b>Service URL:</b> paste <code class="user-select-all">http://127.0.0.1:' + esc(state.port) + '</code> (the button page, and nothing else).</li>' +
      '<li>Click <b>Add route</b>.</li></ol>';
    var steps = [], current = -1;

    steps.push({title: 'A Cloudflare account with your domain', done: cf.on,
      body: '<p class="mb-0">A free account at ' + link('https://dash.cloudflare.com/sign-up', 'dash.cloudflare.com') +
        ', with your domain <b>already added to it</b> (Cloudflare runs its DNS), so it appears in Cloudflare\'s list of your domains. ' +
        'The button page gets a subdomain of it, e.g. lights.example.com; the rest of your domain is unaffected.</p>'});

    var install;
    if (cf.installed) {
      install = 'Installed' + (cf.version ? ' (version ' + esc(cf.version) + ')' : '') + '.' +
        updateBox(cf, 'cloudflared', 'cf-update');
    } else if (cf.installing) {
      install = '<p class="mb-0">Installing cloudflared. This takes a minute or two.</p>' + out(cf.install_output);
    } else {
      install = '<p>Installs cloudflared, Cloudflare\'s tunnel program, from Cloudflare\'s own package source. No command line needed.</p>' +
        button('cf-install', 'Install cloudflared') + out(cf.install_output);
    }
    steps.push({title: 'Install cloudflared on this player', done: cf.installed, body: install});

    var tok = saved ?
      'Tunnel <code>' + esc(String(cf.token.tunnel).slice(0, 8)) + '…</code> saved. ' + button('cf-forget', 'Use a different tunnel', 'btn-outline-secondary btn-sm ms-1') :
      '<ol class="mb-2"><li>In ' + link('https://dash.cloudflare.com/', 'Cloudflare') + ', open <b>Zero Trust</b> &gt; <b>Networking</b> &gt; ' +
        '<b>Tunnels</b> and click <b>Create a tunnel</b>.</li>' +
        '<li>Name it, e.g. <code>fpp-show</code>, and click <b>Create tunnel</b>.</li>' +
        '<li>On the next page, choose <b>Debian</b> and <b>arm64</b> to show the commands. Copy the one under <b>Install as a service</b> ' +
        '(it starts with <code>sudo cloudflared service install</code>) and paste it below. <b>Don\'t run it anywhere</b>: this player ' +
        'already has cloudflared, and only the token inside the command is used.</li></ol>' +
      // A password field, so the token isn't left readable on screen (the whole one-line command pastes fine).
      '<input type="password" class="form-control font-monospace small mb-2" id="rb-cf-token" spellcheck="false" autocomplete="off" ' +
        'placeholder="Paste the command or token from Cloudflare (it contains a long code starting with eyJ)" aria-label="Tunnel token">' +
      button('cf-token', 'Save token') +
      '<p class="small text-body-secondary mt-2 mb-0">The token stays on this player and is never shown again. Treat it like a password: ' +
        'with it, anyone could run your tunnel.</p>';
    steps.push({title: 'Create a tunnel in Cloudflare and paste its token', done: saved, body: tok});

    var pub, pubDone = false, others = cf.others || [];
    var othersWarn = others.length ? '<div class="alert alert-danger mt-2 mb-2"><b>This tunnel also publishes:</b><ul class="mb-1">' +
      others.map(function (o) { return '<li><code>' + esc(o.hostname + (o.path ? ' ' + o.path : '')) + '</code> → <code>' + esc(o.service) + '</code></li>'; }).join('') +
      '</ul>Those aren\'t the button page: anyone on the internet may reach them. Remove them from the tunnel in Cloudflare unless you meant to publish them ' +
      '(never FPP\'s own pages, port 80).</div>' : '';
    // The tunnel runs blocked from the home network where systemd-resolved runs (scripts/apply.sh).
    var homeBlock = cf.home_blocked ?
      '<p class="small text-body-secondary mb-2"><i class="fas fa-shield-alt"></i> The tunnel can reach the button page and Cloudflare, ' +
        'and no other device on your home network by its home network address.</p>' :
      '<div class="alert alert-warning mb-2"><b>The tunnel isn\'t blocked from your home network</b>, because systemd-resolved isn\'t ' +
        'running on this player. Routes in your Cloudflare account could reach other devices at home. FPP\'s own OS images run it.</div>';
    if (safe.tripped && want.cloudflare) {
      badge.text(safe.manual ? 'Turned off' : 'Paused for safety').attr('class', 'badge text-bg-danger');
      pub = '<div class="alert alert-danger mb-2"><b>Taken off the internet ' + offBy(safe) + (safe.since ? ' at ' + esc(hhmm(safe.since)) : '') +
        '.</b> ' + esc(safe.reason || '') + '. ' +
        (safe.until ? 'It comes back by itself at ' + esc(hhmm(safe.until)) + '.' : 'It stays off until you turn it back on.') +
        ' Links still work on your home network.</div>' + button('cf-on', 'Make public now', 'btn-outline-primary');
    } else if (cf.on) {
      pubDone = true;
      badge.text(others.length ? 'Public: check routes' : 'Public').attr('class', 'badge ' + (others.length ? 'text-bg-danger' : 'text-bg-success'));
      pub = '<div class="alert alert-success mb-2"><p class="mb-2"><b>The button page is public.</b> Its internet address is ' +
        '<code class="rb-base-url">' + esc(cf.url) + '</code></p>' +
        '<p class="mb-0">That address on its own always shows "Not found", to anyone, on purpose. Only each person\'s own link opens their ' +
        'buttons: the address plus their private code, from the People &amp; links tab. Those links now use this address and work from anywhere.</p></div>' +
        ((cf.also || []).length ? '<p class="small text-body-secondary mb-2">Also reaches the button page: ' +
          cf.also.map(function (h) { return '<code>' + esc(h) + '</code>'; }).join(', ') + '. Links use the address above.</p>' : '') +
        homeBlock + othersWarn + button('cf-off', 'Stop publishing', 'btn-outline-danger');
    } else if (want.cloudflare && cf.installed && saved && state.enabled) {
      badge.text('Turning on…').attr('class', 'badge text-bg-warning');
      if (cf.error) {
        pub = '<p><b>The tunnel couldn\'t connect to Cloudflare.</b> If the token was wrong or the tunnel was deleted in Cloudflare, ' +
          'click <b>Use a different tunnel</b> above and paste a new one.</p>' + out(cf.error) + button('cf-off', 'Stop', 'btn-outline-secondary');
      } else if (!cf.connections) {
        pub = '<p class="mb-0">Connecting to Cloudflare…</p>';
      } else {
        badge.text('One more step').attr('class', 'badge text-bg-warning');
        pub = '<p><b>The tunnel is connected.</b> Now finish in Cloudflare and give the button page its address:</p>' + routeSteps +
          '<p class="small text-body-secondary">This page continues by itself once Cloudflare sends the route, usually within seconds.</p>' +
          othersWarn + button('cf-off', 'Cancel', 'btn-outline-secondary');
      }
    } else {
      // Cloudflare's setup won't continue until this player connects, so this comes before the route.
      pub = '<p>Connects this player to your tunnel. Cloudflare waits for this before it lets you continue, then you add the button page\'s address there. ' +
        'Nothing is published until you do.</p>' +
        (!state.enabled ? '<p class="mb-0 text-body-secondary">Turn Remote Buttons on (Status tab) first.</p>' :
          cf.installed && saved ? button('cf-on', 'Connect the tunnel') : '');
    }
    steps.push({title: 'Publish the button page', done: pubDone, body: pub});

    for (var i = 1; i < steps.length; i++) { if (!steps[i].done) { current = i; break; } }
    if (!pubDone && !badge.hasClass('text-bg-danger') && !(want.cloudflare && cf.installed && saved && state.enabled)) {
      badge.text(current <= 1 ? 'Not set up' : 'Step ' + (current + 1) + ' of 4').attr('class', 'badge text-bg-secondary');
    }
    var keep = $('#rb-cf-token').val();      // a re-render mustn't lose a half-pasted token
    $('#rb-cf-steps').html(steps.map(function (st, k) {
      var mark = st.done ? '<span class="text-success fw-bold">✓</span> ' : '';
      var open = k === current || (k === 3 && pubDone) || (k === 0 && !st.done);
      var cls = 'list-group-item' + (k === current ? ' list-group-item-primary' : '') + (!st.done && k > current && current >= 0 ? ' text-body-secondary' : '');
      return '<li class="' + cls + '"><span class="fw-semibold">' + mark + st.title + '</span>' +
        (st.done && !open ? '<span class="small ms-2">' + (k === 0 ? '' : st.body) + '</span>' : '') +
        (open ? '<div class="mt-2">' + st.body + '</div>' : '') + '</li>';
    }).join(''));
    if (keep) { $('#rb-cf-token').val(keep); }
  }

  // The question before switching from one way in to another: what stops, and what's kept for switching back.
  function switchQuestion(r, now, want) {
    var name = function (m) { return m === 'portforward' ? 'Port forwarding' : MODE_NAME[m]; };
    var lines = ['Switch from ' + name(now) + ' to ' + name(want) + '?'];
    if (isPublic(r)) {
      lines.push('The button page goes off the internet now. Everyone\'s links stop working away from home, and change once ' +
        name(want) + ' is set up.');
    } else {
      lines.push(name(now) + ' stops, and you start ' + name(want) + '\'s steps.');
    }
    var cf = r.cloudflare || {}, pf = r.portforward || {};
    var kept = {
      tailscale: r.installed ? 'Tailscale stays installed' + (r.state === 'Running' ? ' and signed in' : '') : '',
      cloudflare: cf.installed || (cf.token && cf.token.saved) ?
        [cf.installed ? 'cloudflared stays installed' : '', cf.token && cf.token.saved ? 'your tunnel token is kept' : ''].filter(Boolean).join(' and ') : '',
      portforward: pf.configured ? 'your name (' + pf.host + '), its token and the certificate are kept' : ''
    }[now];
    if (kept) { lines.push(kept.charAt(0).toUpperCase() + kept.slice(1) + ', so switching back later doesn\'t mean starting over.'); }
    if (now === 'portforward') { lines.push('The port on this player closes. If you won\'t switch back, remove the rule from your router too.'); }
    return lines.join('\n\n');
  }

  // Port forwarding as four steps: a name for the home, the address and certificate (automatic), open the port,
  // then the router rule and a test from a phone. remote_buttons/pfctl.py does the work.
  var pfProvider = 'duckdns';
  function renderPortForward(r) {
    var pf = r.portforward || {}, badge = $('#rb-pf-badge'), safe = r.safety || {}, want = r.want || {};
    var dns = pf.dns || {}, cert = pf.cert || {};
    if (state.restore_pending) {
      badge.text('Waiting').attr('class', 'badge text-bg-warning');
      $('#rb-pf-next').prop('hidden', true);
      $('#rb-pf-steps').html('<li class="list-group-item">Waiting for <b>Turn back on</b> on the Status tab, after a Reinstall or an FPP ' +
        'upgrade. Your name, token and certificate are kept.</li>');
      return;
    }
    var button = function (action, label, cls) {
      return '<button type="button" class="buttons ' + (cls || 'btn-primary') + ' rb-pf-do" data-action="' + action + '">' + label + '</button>';
    };
    var out = function (text) { return text ? '<pre class="small border rounded p-2 mt-2 mb-0 rb-pre">' + esc(text) + '</pre>' : ''; };
    var link = function (url, text) { return '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(text || url) + '</a>'; };
    var hhmm = function (t) { return new Date(t * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}); };
    var day = function (t) { return new Date(t * 1000).toLocaleDateString([], {month: 'short', day: 'numeric'}); };
    var steps = [], current = -1, on = pfOn(r);
    var testUrl = pf.url ? pf.url + 'rb-test' : '';

    // 1. A name for the home
    var name;
    if (pf.configured) {
      name = '<code>' + esc(pf.host) + '</code> (' + (pf.provider === 'duckdns' ? 'DuckDNS' : 'Cloudflare DNS') + ') ' +
        button('pf-forget', 'Change', 'btn-outline-secondary btn-sm ms-1');
    } else {
      var duck = pfProvider === 'duckdns';
      name = '<div class="btn-group btn-group-sm mb-2" role="group" aria-label="DNS service">' +
          '<button type="button" class="btn ' + (duck ? 'btn-primary' : 'btn-outline-primary') + ' rb-pf-provider" data-provider="duckdns">DuckDNS (free, no domain)</button>' +
          '<button type="button" class="btn ' + (duck ? 'btn-outline-primary' : 'btn-primary') + ' rb-pf-provider" data-provider="cloudflare">My domain on Cloudflare</button></div>' +
        (duck ?
          '<ol class="mb-2"><li>Go to ' + link('https://www.duckdns.org/', 'duckdns.org') + ' and sign in (with Google, GitHub and others; it\'s free).</li>' +
            '<li>Under <b>domains</b>, type a name, e.g. <code>myshow</code>, and click <b>add domain</b>. You get <code>myshow.duckdns.org</code>.</li>' +
            '<li>Copy your <b>token</b>, shown near the top of the page, and enter both below.</li></ol>' +
            '<p class="small text-body-secondary mb-2">Use a DuckDNS name just for this: it stops pointing anywhere whenever the port is closed.</p>' +
            '<div class="row g-2 mb-2"><div class="col-md-5"><div class="input-group input-group-sm"><input class="form-control" id="rb-pf-name" ' +
              'placeholder="myshow" aria-label="DuckDNS subdomain" autocomplete="off" spellcheck="false"><span class="input-group-text">.duckdns.org</span></div></div>' +
            '<div class="col-md-7"><input type="password" class="form-control form-control-sm font-monospace" id="rb-pf-token" placeholder="Token, e.g. a7c4d0ad-…" ' +
              'aria-label="DuckDNS token" autocomplete="off" spellcheck="false"></div></div>' :
          '<p class="mb-2">Your domain must already be in your Cloudflare account. This player creates one address record (an <b>A record</b>) for the name you choose, ' +
            'and keeps it pointed at your home.</p>' +
            '<ol class="mb-2"><li>In ' + link('https://dash.cloudflare.com/profile/api-tokens', 'Cloudflare') + ' (your profile, <b>API Tokens</b>), ' +
              'click <b>Create Token</b> and give it a name, e.g. <code>Remote Buttons</code>.</li>' +
            '<li>Under <b>Policies</b>, click <b>Edit zone DNS</b>. It adds a zone policy with <b>DNS Write</b>, the only permission needed. ' +
              'Click its pencil and choose your domain, so the token can change only that domain.</li>' +
            '<li>Leave <b>Token expiration</b> at <b>No expiration</b>: this player uses the token every 5 minutes and to renew the certificate, ' +
              'so a token that expires stops port forwarding without warning. Leave <b>Client IP address filtering</b> empty, because your home\'s address can change.</li>' +
            '<li>Click <b>Continue to summary</b>, check it names your domain, then <b>Create token</b>. Copy the token straight away: Cloudflare shows it only once. ' +
              'Enter it below with the name you want, e.g. <code>lights.example.com</code>. ' +
              'Pick a name that isn\'t used yet (not one used by a Cloudflare tunnel).</li></ol>' +
            '<div class="row g-2 mb-2"><div class="col-md-5"><input class="form-control form-control-sm" id="rb-pf-name" placeholder="lights.example.com" ' +
              'aria-label="Name for the button page" autocomplete="off" spellcheck="false"></div>' +
            '<div class="col-md-7"><input type="password" class="form-control form-control-sm font-monospace" id="rb-pf-token" placeholder="API token" ' +
              'aria-label="Cloudflare API token" autocomplete="off" spellcheck="false"></div></div>') +
        button('pf-dns', 'Save') +
        '<p class="small text-body-secondary mt-2 mb-0">The token stays on this player and is never shown again.</p>';
    }
    steps.push({title: 'A name for your home', done: pf.configured, body: name});

    // 2. Address and certificate (automatic)
    var auto, autoDone = !!(dns.ok && cert.ok);
    if (!pf.configured) {
      auto = '<p class="mb-0">Automatic: this player keeps the name pointed at your home and gets a free HTTPS certificate from Let\'s Encrypt.</p>';
    } else if (pf.packages === false) {
      auto = '<div class="alert alert-danger mb-0">A part this needs is missing (python3-certbot or python3-cheroot). Reinstall the plugin from Plugin Manager.</div>';
    } else if (!pf.dns) {
      auto = '<p class="mb-0">Checking your home\'s internet address…</p>';
    } else if (!dns.ok) {
      // When the service couldn't be reached (or a wrong clock broke the secure connection), the
      // name and token may well be right: don't suggest entering them again.
      auto = '<p><b>Couldn\'t update the name.</b></p>' + out(dns.error) + '<p class="small mt-2">Fix it, then ' + button('pf-check', 'Try again', 'btn-outline-primary btn-sm') +
        (dns.unreachable ? '.</p>' : ', or click <b>Change</b> above to enter the name and token again.</p>');
    } else {
      var lines = [dns.parked ?
        (pf.listening ? '<li>Pointing <code>' + esc(pf.host) + '</code> at your home\'s internet address…</li>' :
          '<li><code>' + esc(pf.host) + '</code> points nowhere while the port is closed, so the name leads nobody to your home. ' +
          'It points at your home within seconds of opening the port (a phone or network that looked it up meanwhile can take up to 10 minutes to see it).</li>') :
        '<li><code>' + esc(pf.host) + '</code> points at your home\'s internet address, <code>' + esc(dns.ip) + '</code>. Checked every 5 minutes. ' +
          'When the port closes, or you choose another way in or turn Remote Buttons off, the name stops pointing here.</li>'];
      if (cert.ok) {
        lines.push('<li>HTTPS certificate from Let\'s Encrypt, valid until ' + esc(day(cert.not_after)) + '. It renews by itself.</li>');
      } else if (cert.working || !pf.cert) {
        lines.push('<li>Getting an HTTPS certificate from Let\'s Encrypt. This takes a minute or two.</li>');
      } else {
        lines.push('<li><b>Couldn\'t get the HTTPS certificate.</b> It tries again within the hour.' + out(cert.error) + '</li>');
      }
      auto = '<ul class="mb-' + (cert.ok || cert.working || !pf.cert ? '0' : '2') + '">' + lines.join('') + '</ul>' +
        (!cert.ok && !cert.working && pf.cert ? button('pf-check', 'Try now', 'btn-outline-primary btn-sm') : '');
    }
    steps.push({title: 'Your address and HTTPS certificate', done: autoDone, body: autoDone ?
      (dns.parked ? 'Name checked (it points at your home once the port is open)' : '<code>' + esc(dns.ip) + '</code>') +
        ', certificate until ' + esc(day(cert.not_after)) + '.' : auto});

    // 3. Open the port
    var open, openDone = on;
    if (safe.tripped && want.portforward) {
      openDone = false;
      badge.text(safe.manual ? 'Turned off' : 'Paused for safety').attr('class', 'badge text-bg-danger');
      open = '<div class="alert alert-danger mb-2"><b>Closed ' + offBy(safe) + (safe.since ? ' at ' + esc(hhmm(safe.since)) : '') +
        '.</b> ' + esc(safe.reason || '') + '. ' +
        (safe.until ? 'It opens again by itself at ' + esc(hhmm(safe.until)) + '.' : 'It stays closed until you open it again.') +
        ' Links still work on your home network.</div>' + button('pf-on', 'Open the port now', 'btn-outline-primary');
    } else if (on) {
      open = 'The button page listens for the internet with HTTPS on port <code>' + esc(pf.port) + '</code>. ' + button('pf-off', 'Close the port', 'btn-outline-danger btn-sm ms-1');
      open += pfPortEditor(pf);
    } else if (want.portforward && state.enabled && autoDone) {
      open = '<p class="mb-0">Opening…</p>';
    } else {
      open = '<p>The button page, and nothing else, starts listening with HTTPS on port <code>' + esc(pf.port || 8443) + '</code>. ' +
        'Nobody outside your home reaches it until you forward that port on your router (next step).</p>' + pfPortEditor(pf) +
        (!state.enabled ? '<p class="mb-0 text-body-secondary">Turn Remote Buttons on (Status tab) first.</p>' :
          autoDone ? button('pf-on', 'Open the port') : '');
    }
    steps.push({title: 'Open the port on this player', done: openDone, body: open});

    // 4. Router rule and test
    var visited = pf.last_visit && on;
    var rule = '<table class="table table-sm w-auto mb-2"><tbody>' +
      '<tr><th class="fw-normal text-body-secondary">Outside (external) port</th><td><code>' + esc(pf.port || 8443) + '</code></td></tr>' +
      '<tr><th class="fw-normal text-body-secondary">Inside (internal) IP address</th><td><code>' + esc(pf.lan_ip || 'this player\'s address') + '</code></td></tr>' +
      '<tr><th class="fw-normal text-body-secondary">Inside (internal) port</th><td><code>' + esc(pf.port || 8443) + '</code></td></tr>' +
      '<tr><th class="fw-normal text-body-secondary">Protocol</th><td><code>TCP</code></td></tr></tbody></table>';
    var router = '<p class="mb-2">In your router\'s app or web page, find <b>Port forwarding</b> (also called <i>Virtual server</i>, <i>NAT</i> or ' +
        '<i>Applications</i>) and add this rule:</p>' + rule +
      '<p class="small text-body-secondary mb-2">Also reserve this player\'s address in the router (<i>DHCP reservation</i> or <i>static lease</i>), ' +
        'so the rule keeps pointing at it.</p>';
    var test = '<p class="mb-2"><b>Test it from your phone with Wi-Fi off</b> (many routers can\'t reach their own address from inside the home): open ' +
      '<code class="user-select-all">' + esc(testUrl) + '</code>. It should say "It works", and this step turns green.</p>';
    var trouble = '<details class="small"><summary>It doesn\'t work</summary><ul class="mt-2 mb-0">' +
      '<li>Check the rule above, port numbers included, and that it\'s turned on. Some routers need a restart after a change.</li>' +
      '<li>If your router shows its own internet (WAN) address and it isn\'t <code>' + esc(dns.ip || '') + '</code>, or it starts with ' +
        '<code>100.64</code>–<code>100.127</code>, your internet provider shares one address among many homes (common with Starlink, ' +
        'T-Mobile, Verizon home internet and some fiber). Port forwarding can\'t work there: choose <b>Tailscale Funnel</b> or ' +
        '<b>Cloudflare Tunnel</b> above instead.</li>' +
      '<li>Some providers block incoming connections, or need you to turn them on in their own app.</li></ul></details>';
    var fwd;
    if (visited) {
      if (!badge.hasClass('text-bg-danger')) { badge.text('Public').attr('class', 'badge text-bg-success'); }
      fwd = '<div class="alert alert-success mb-2"><p class="mb-2"><b>The button page is public.</b> Reached from the internet ' + (new Date(pf.last_visit * 1000).toDateString() === new Date().toDateString() ? 'at ' + esc(hhmm(pf.last_visit)) :
        'on ' + esc(new Date(pf.last_visit * 1000).toLocaleDateString([], {month: 'short', day: 'numeric'})) + ' at ' + esc(hhmm(pf.last_visit))) +
        '. Its address is <code class="rb-base-url">' + esc(pf.url) + '</code></p>' +
        '<p class="mb-0">That address on its own always shows "Not found", to anyone, on purpose. Only each person\'s own link opens their buttons: ' +
        'the address plus their private code, from the People &amp; links tab. Those links now use this address and work from anywhere.</p>' +
        '<p class="small mb-0 mt-2">The test page is closed now, so strangers can\'t use it. A new name on the same port doesn\'t need ' +
        'another test, because the router rule is the same. After a change to your router or internet service, ' +
        '<button type="button" class="buttons btn-outline-secondary btn-sm rb-pf-retest">Test again</button></p></div>' +
        '<details class="small"><summary>The router rule</summary>' + rule + '</details>';
    } else if (on) {
      fwd = router + test + trouble;
    } else {
      fwd = router;
    }
    steps.push({title: 'Forward the port on your router and test it', done: !!visited, body: fwd});

    for (var i = 0; i < steps.length; i++) { if (!steps[i].done) { current = i; break; } }
    // What's happening, or what the owner does next, in one line above the steps.
    var next, nextCls = 'alert-primary';
    if (!pf.configured) {
      next = '<b>Next:</b> enter a name and token (step 1).';
    } else if (pf.packages === false) {
      next = '<b>Needs fixing:</b> a part is missing (step 2).'; nextCls = 'alert-danger';
    } else if (!autoDone) {
      if (pf.dns && !dns.ok) { next = '<b>Needs you:</b> the name couldn\'t be updated (step 2).'; nextCls = 'alert-danger'; }
      else if (pf.cert && !cert.ok && !cert.working) { next = '<b>Waiting:</b> the certificate failed; it tries again within the hour, or click Try now (step 2).'; nextCls = 'alert-warning'; }
      else { next = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span><b>Working:</b> checking your address and getting the HTTPS ' +
             'certificate. This takes a minute or two; nothing to do yet.'; nextCls = 'alert-info'; }
    } else if (safe.tripped && want.portforward) {
      next = '<b>Closed by the safety switch</b> (step 3).'; nextCls = 'alert-danger';
    } else if (!on && !state.enabled) {
      next = '<b>Next:</b> turn Remote Buttons on (Status tab).';
    } else if (!on && want.portforward) {
      next = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span><b>Working:</b> opening the port…'; nextCls = 'alert-info';
    } else if (!on) {
      next = '<b>Next:</b> click <b>Open the port</b> (step 3).';
    } else if (!visited) {
      next = '<b>Next:</b> add the rule to your router if you haven\'t, then test from your phone with Wi-Fi off (step 4).';
    } else {
      next = '<b>Done.</b> The button page is public; people\'s links work from anywhere.'; nextCls = 'alert-success';
    }
    $('#rb-pf-next').attr('class', 'alert py-2 mb-2 ' + nextCls).html(next).prop('hidden', false);
    if (!badge.hasClass('text-bg-danger') && !visited) {
      badge.text(current === 0 ? 'Not set up' : on ? 'Waiting for a test' : 'Step ' + (current + 1) + ' of 4').attr('class', 'badge text-bg-' + (on ? 'warning' : 'secondary'));
    }
    var keepName = $('#rb-pf-name').val(), keepToken = $('#rb-pf-token').val();
    $('#rb-pf-steps').html(steps.map(function (st, k) {
      var mark = st.done ? '<span class="text-success fw-bold">✓</span> ' : '';
      var open = k === current || (k === 3 && visited);
      var cls = 'list-group-item' + (k === current ? ' list-group-item-primary' : '') + (!st.done && k > current && current >= 0 ? ' text-body-secondary' : '');
      return '<li class="' + cls + '"><span class="fw-semibold">' + mark + st.title + '</span>' +
        (st.done && !open ? '<span class="small ms-2">' + st.body + '</span>' : '') +
        (open ? '<div class="mt-2">' + st.body + '</div>' : '') + '</li>';
    }).join(''));
    if (keepName) { $('#rb-pf-name').val(keepName); }
    if (keepToken) { $('#rb-pf-token').val(keepToken); }
  }

  // Advanced: the safety switch and link-guessing limits (only on the page at FPP's Advanced level)

  // Mirrors DEFAULTS in remote_buttons/breaker.py (a test checks they match).
  var PROTECT_DEFAULTS = {max_requests_per_minute: 300, requests_seconds: 60, max_cpu_percent: 50, cpu_seconds: 90,
                          retry_minutes: 30, miss_limit: 20, block_minutes: 15};
  function renderAdvanced() {
    $('#rb-warm').prop('checked', draft.tapestop_warm !== false);     // on unless turned off
    var p = draft.protect || {};
    $('.rb-prot').each(function () {
      var k = $(this).data('key');
      $(this).val(p[k] !== undefined ? p[k] : PROTECT_DEFAULTS[k]);
    });
  }
  function readAdvanced() {
    var p = {};
    $('.rb-prot').each(function () {
      var k = $(this).data('key'), v = parseInt($(this).val(), 10);
      if (!isNaN(v) && v !== PROTECT_DEFAULTS[k]) { p[k] = v; }      // store only what differs
    });
    if (Object.keys(p).length) { draft.protect = p; } else { delete draft.protect; }
    dirty(true);
  }

  // Activity and alerts

  var activity = [];      // the last GET activity, filtered on the page by the Who menu
  function renderActivity() {
    call('GET', 'activity').then(function (r) {
      activity = r.entries;
      $('#rb-activity-note').text('Kept for ' + (draft ? draft.log_days || 30 : 30) + ' days, then deleted automatically.');
      whoMenu();
      showActivity();
    }, fail);
  }
  // Everyone with a link (by name), then any other name in the log (the owner's tests, people since removed).
  function whoMenu() {
    var select = $('#rb-activity-who'), chosen = select.val() || '';
    var people = (draft ? draft.links : []).map(function (l) { return l.name; });
    var others = [];
    activity.forEach(function (e) {
      if (e.who && people.indexOf(e.who) < 0 && others.indexOf(e.who) < 0) { others.push(e.who); }
    });
    people = people.filter(function (n, k) { return people.indexOf(n) === k; }).sort();
    others.sort();
    function opts(names) { return names.map(function (n) { return '<option value="' + esc(n) + '">' + esc(n) + '</option>'; }).join(''); }
    select.html('<option value="">Everyone</option>' +
      (people.length ? '<optgroup label="People">' + opts(people) + '</optgroup>' : '') +
      (others.length ? '<optgroup label="Others in the log">' + opts(others) + '</optgroup>' : ''));
    select.val(people.concat(others).indexOf(chosen) >= 0 ? chosen : '');
  }
  function showActivity() {
    var who = $('#rb-activity-who').val() || '', body = $('#rb-activity').empty();
    var shown = activity.filter(function (e) { return !who || e.who === who; });
    if (!shown.length) {
      body.append('<tr><td colspan="5" class="text-body-secondary">' + (who ? 'Nothing from ' + esc(who) + ' yet.' : 'Nothing yet.') + '</td></tr>');
    }
    shown.forEach(function (e) {
      var when = new Date(e.time);
      body.append('<tr><td>' + esc(isNaN(when) ? e.time : when.toLocaleString()) + '</td><td>' + esc(e.who) + '</td><td>' +
        esc(e.button || e.action || '') + '</td><td>' + esc(e.result || '') + '</td><td>' + esc(e.ip || '') + '</td></tr>');
    });
  }
  function renderAlerts() {
    var po = state.pushover;
    $('#rb-pushover-status').toggleClass('alert-success', !!po).toggleClass('alert-secondary', !po);
    $('#rb-pushover-text').html(po ?
      '<b>Alerts are on.</b> Saved keys: user key ending in <code>' + esc(po.user) + '</code>, app token ending in <code>' + esc(po.token) + '</code>.' :
      '<b>Alerts are off.</b> Enter your Pushover keys below to turn them on.');
    $('#rb-po-test, #rb-po-clear').prop('hidden', !po);
    $('#rb-po-heading').text(po ? 'Replace the keys' : 'Enter your Pushover keys');
    $('#rb-po-save').text(po ? 'Save new keys' : 'Save keys');
    // Open the how-to while there are no keys; fold it away once alerts work.
    $('#rb-po-help').prop('open', !po);
  }

  // Wiring

  function bind() {
    $('#rb').on('input change', '.rb-field', readPage);
    $('#rb-save').on('click', function () {
      if (editing) { return fail('Finish editing the button first (Done or Cancel).'); }
      // rev: the settings as this page loaded them; the save is refused if they've changed since.
      call('POST', 'save', {settings: draft, rev: state.rev}).then(function (r) { load(r); toast('Saved. The button page picks it up within a few seconds.'); }, fail);
    });
    // The main switch acts at once; the port changes from Remote access.
    var setService = function (enabled, port, btn) {
      if (btn) { btn.prop('disabled', true); }
      return call('POST', 'service', {enabled: enabled, port: port})
        .then(function (r) {
          state.enabled = r.enabled; state.running = r.running; state.port = r.port;
          renderPage(); renderLinks(); renderRemote();
          toast(r.running ? 'Remote Buttons is on.' : r.enabled ? 'Turning on… this takes a few seconds.' : 'Remote Buttons is off.');
          if (r.enabled && !r.running && r.fppd !== false) { watchStartup('on'); }
        }, function (msg) { fail(msg); renderPage(); })
        .always(function () { if (btn) { btn.prop('disabled', false); } });
    };
    $('#rb-enabled').on('change', function () {
      var on = $(this).prop('checked');
      if (!on && isPublic(remote) &&
          !confirm('Turn Remote Buttons off? The button page stops, at home and on the internet, until you turn it back on.')) {
        $(this).prop('checked', true);
        return;
      }
      setService(on, state.port, $(this));
    });
    $('#rb-apply').on('click', function () {
      var port = parseInt($('#rb-port').val(), 10);
      if (port === state.port) { return toast('That is already the port.'); }
      if (!confirm('Change the port to ' + port + '? Every home-network link changes; send people their new links.')) { return; }
      setService(state.enabled, port, $(this));
    });
    // Help icons: hover (or keyboard focus) shows the tooltip; clicking does nothing, as in FPP.
    $(document).on('mouseenter focusin', '#rb .rb-info', function () {
      if (!window.bootstrap || bootstrap.Tooltip.getInstance(this)) { return; }
      bootstrap.Tooltip.getOrCreateInstance(this, {trigger: 'hover focus'}).show();
    });
    $(document).on('click', '#rb .rb-info', function (e) { e.preventDefault(); e.stopPropagation(); });
    $('#rb').on('hide.bs.modal', '.modal', function () { dropTips(this); });
    $('#rb').on('change', '#rb-preview-profile', renderPreview);
    $('#rb').on('click', '#rb-progress-close', function () { startup = null; renderStartup(); });
    // "Go to" buttons: data-tab is a tab's short name (the Status checklist: "alerts") or its full id
    // (the import summary: "#rb-tab-remote"). One handler for both: with two, the first threw on the
    // other's form and stopped the click (jQuery runs no further handlers after an error).
    $('#rb').on('click', '.rb-goto', function () {
      var tab = String($(this).data('tab') || '');
      var link = document.querySelector('[data-bs-target="' + (tab.charAt(0) === '#' ? tab : '#rb-tab-' + tab) + '"]');
      if (!link) { return; }
      bootstrap.Tab.getOrCreateInstance(link).show();
      window.scrollTo(0, 0);
    });
    $('#rb').on('click', '#rb-restore-btn', function () {
      var btn = $(this).prop('disabled', true);
      call('POST', 'restore').then(function (r) { load(r); watchStartup('restore'); },
        function (msg) { toast(msg, true); }).always(function () { btn.prop('disabled', false); });
    });
    // Copy buttons next to the policy snippets in the tailnet lockdown guide.
    $('#rb').on('click', '.rb-snippet', function () {
      var from = $($(this).data('from'))[0], text = from.textContent;
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { toast('Copied.'); });
      } else {
        var range = document.createRange(); range.selectNodeContents(from);
        var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
        document.execCommand('copy'); toast('Copied.');
      }
    });
    $('#rb').on('click', '.rb-pv-btn', function () { openEditor(parseInt($(this).attr('data-i'), 10)); });
    $('#rb-editor-fields').on('change', '#rb-e-alert', function () {
      $('#rb-e-high').prop('disabled', !$(this).prop('checked'));
      if (!$(this).prop('checked')) { $('#rb-e-high').prop('checked', false); }
    });

    $('#rb-add-button').on('click', function () { openEditor(null); });
    $('#rb-bb-open').on('click', openBigButtons);
    $('#rb-bb-copy').on('click', copyBigButtons);
    $(document).on('click', '#rb-bass-restore', function () {
      $(this).prop('disabled', true);
      call('POST', 'bass-test', {restore: true})
        .then(function (r) { toast(r.message); }, function (msg) { toast(msg, true); })
        .always(function () { loadNow(); });
    });
    $(document).on('click', '#rb-resume-go', function () {
      var r = now.resume;
      var i = r ? draft.buttons.map(function (b) { return b.id; }).indexOf(r.button) : -1;
      if (i < 0) { return loadNow(); }
      trigger(i, this);
    });
    $('#rb-button-list').on('click', '.rb-edit', function () { openEditor($(this).data('i')); })
      .on('click', '.rb-del', function () { deleteButton($(this).data('i')); })
      .on('click', '.rb-trigger', function () { trigger($(this).data('i'), this); })
      .on('keydown', '.rb-drag', function (e) {
        var i = $(this).data('i'), to = e.key === 'ArrowUp' ? i - 1 : e.key === 'ArrowDown' ? i + 1 : null;
        if (to === null) { return; }
        e.preventDefault();
        moveButton(i, to);
        $('#rb-button-list .rb-drag').eq(Math.max(0, Math.min(to, draft.buttons.length - 1))).trigger('focus');
      });
    $('#rb-editor-fields').on('change', '#rb-e-type, #rb-e-mode, #rb-e-room, #rb-e-after', function () { readEditor(); renderEditor(); });
    $('#rb-editor-fields').on('toggle', '#rb-e-tune', function () { editing.tuneOpen = this.open; });
    $('#rb-editor-fields').on('toggle', '#rb-e-fx', function () { editing.fxOpen = this.open; });
    $('#rb-editor-fields').on('toggle', '#rb-e-bass', function () { editing.bassOpen = this.open; });
    $('#rb-editor-fields').on('change', '#rb-e-bass-on, #rb-e-bass-when, #rb-e-bass-until', function () { readEditor(); renderEditor(); });
    $(document).on('click', '#rb-e-bass-test', function () {
      var btn = $(this).prop('disabled', true);
      call('POST', 'bass-test', {strength: $('#rb-e-bass-strength').val() || 'light'}).then(function (r) {
        toast(r.message + ' It goes back to normal by itself.');
        loadNow();
      }, fail).always(function () { setTimeout(function () { btn.prop('disabled', false); }, 10000); });
    });
    $(document).on('click', '.rb-bass-guide-open', function (e) {
      e.preventDefault();
      renderGuideSteps();
      bootstrap.Modal.getOrCreateInstance(document.getElementById('rb-bass-guide')).show();
      loadBass();
    });
    $('#rb-bass-guide-recheck').on('click', function () { loadBass(); });
    $('#rb-editor-fields').on('change', '#rb-e-fx-when, #rb-e-fx-name', function () { readEditor(); renderEditor(); });
    $('#rb').on('click', '.rb-listen', function () {
      var from = $(this).data('from');
      listen(from ? $(from).val() : $(this).attr('data-file'), this);
    });
    // "Got it, don't show again" on the example notes: saved on the player, so it stays hidden everywhere.
    $('#rb').on('click', '.rb-dismiss', function () {
      var what = $(this).data('what'), box = $(this).closest('.rb-examples');
      box.prop('hidden', true);
      call('POST', 'dismiss', {what: what}).then(function () { state.dismissed = $.extend({}, state.dismissed); state.dismissed[what] = true; },
        function (msg) { box.prop('hidden', false); toast('Could not save that: ' + msg, true); });
    });
    $('#rb-editor-done').on('click', function () { stopListening(); closeEditor(true); });
    // Announcement volume: the number follows the slider; while the editor's own test plays,
    // moving it changes the clip's level on FPP's audio output right away.
    var clipLive = false, clipTimer = null;
    $(document).on('input', '#rb-e-duck', function () { $('#rb-e-duck-num').text(this.value + '%'); });
    $(document).on('input', '#rb-e-volume', function () {
      var v = parseInt(this.value, 10);
      $('#rb-e-volume-num').text(v + '%');
      if (!clipLive) { return; }
      clearTimeout(clipTimer);
      clipTimer = setTimeout(function () {
        call('POST', 'clip-volume', {volume: v}).then(function (r) { if (!r.live) { clipLive = false; } });
      }, 120);
    });
    $(document).on('click', '#rb-e-volume-test', function () {
      var btn = this, b = editing.button;
      readEditor();
      var saved = editing.index === null ? null : (state.settings.buttons || []).filter(function (x) { return x.id === b.id; })[0];
      var bare = function (x) { var c = JSON.parse(JSON.stringify(x)); delete c.action.volume; return JSON.stringify(c); };
      if (!saved || bare(saved) !== bare(b)) {
        return toast('Save this button first (Done, then Save changes). After that the slider works without saving again.', true);
      }
      var idle = $(btn).html();
      $(btn).prop('disabled', true).html('<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>Playing');
      call('POST', 'trigger', {id: b.id, volume: parseInt($('#rb-e-volume').val(), 10)})
        .then(function (r) {
          clipLive = true;
          toast(r.message + ' Move the slider to change its volume while it plays.');
        }, function (msg) { toast(msg, true); })
        .always(function () { $(btn).prop('disabled', false).html(idle); });
    });
    $('#rb-editor').on('hidden.bs.modal', function () { clipLive = false; });
    // Cancel, or the dialog's ×. Clicking outside it or pressing Esc doesn't close it, so edits aren't lost by accident.
    $('.rb-editor-close').on('click', function () { stopListening(); closeEditor(false); });

    $('#rb-add-profile').on('click', function () {
      var name = 'New profile ' + (draft.profiles.length + 1);
      draft.profiles.push({id: slug(name, draft.profiles.map(function (p) { return p.id; })), name: name, buttons: [], max_per_hour: 10});
      dirty(true); renderProfiles();
    });
    $('#rb-profiles')
      .on('input', '.rb-p-name', function () { draft.profiles[$(this).data('i')].name = $(this).val(); dirty(true); })
      .on('change', '.rb-p-name', renderProfiles)
      .on('change', '.rb-p-btn', function () {
        var p = draft.profiles[$(this).data('i')], id = String($(this).data('b')), on = $(this).prop('checked');
        var chosen = (p.buttons || []).filter(function (bid) { return bid !== id; });
        if (on) { chosen.push(id); }
        // keep the order of the Buttons tab
        p.buttons = draft.buttons.map(function (b) { return b.id; }).filter(function (bid) { return chosen.indexOf(bid) >= 0; });
        dirty(true); renderProfiles();
      })
      .on('input change', '.rb-p-hour', function () {
        var p = draft.profiles[$(this).data('i')], n = parseInt($(this).val(), 10);
        if (n > 0) { p.max_per_hour = Math.min(n, 1000); } else { delete p.max_per_hour; }
        dirty(true);
      })
      .on('change', '.rb-p-alert', function () {
        var p = draft.profiles[$(this).data('i')];
        if ($(this).prop('checked')) { p.alert_all = true; } else { delete p.alert_all; }
        dirty(true);
      })
      .on('click', '.rb-p-del', function () {
        var p = draft.profiles[$(this).data('i')];
        if (draft.profiles.length <= 1) { return fail('Keep at least one profile: people get their buttons through a profile. Change this one instead, or add another first.'); }
        if (draft.links.some(function (l) { return l.profile === p.id; })) { return fail('Move or remove the people in "' + p.name + '" first.'); }
        if (!confirm('Delete the profile "' + p.name + '"?')) { return; }
        draft.profiles.splice($(this).data('i'), 1); dirty(true); renderProfiles();
      })
      .on('click', '.rb-p-setpin, .rb-p-clearpin', function () {
        var i = $(this).data('i'), clear = $(this).hasClass('rb-p-clearpin');
        var pin = clear ? '' : $('.rb-p-pin[data-i="' + i + '"]').val();
        if (!clear && !/^[0-9]{4}$/.test(pin)) { return fail('A PIN is 4 digits.'); }
        call('POST', 'pin', {profile: draft.profiles[i].id, pin: pin}).then(function (r) {
          state.pins = r.pins; renderProfiles(); toast(clear ? 'PIN removed.' : 'PIN set.');
        }, fail);
      });

    $('#rb-add-link').on('click', function () {
      var name = $('#rb-new-name').val().trim();
      if (!name) { return fail('Type the person\'s name.'); }
      if (!$('#rb-new-profile').val()) { return fail('Add a profile first.'); }
      draft.links.push({id: slug(name, draft.links.map(function (l) { return l.id; })), name: name, profile: $('#rb-new-profile').val()});
      $('#rb-new-name').val('');
      dirty(true); renderLinks();
      toast('Added. Save changes to make their link.');
    });
    $('#rb-links')
      .on('change', '.rb-l-profile', function () { draft.links[$(this).data('i')].profile = $(this).val(); dirty(true); })
      .on('change', '.rb-l-quiet', function () {
        var l = draft.links[$(this).data('i')];
        if ($(this).prop('checked')) { l.quiet = true; } else { delete l.quiet; }
        dirty(true);
      })
      .on('click', '.rb-l-del', function () {
        var l = draft.links[$(this).data('i')];
        if (!confirm('Remove ' + l.name + '? Their link stops working when you save.')) { return; }
        draft.links.splice($(this).data('i'), 1); dirty(true); renderLinks();
      })
      .on('click', '.rb-copy', function () {
        var home = !!$(this).data('home'), token = linkToken($(this).data('i'));
        var url = home ? homeUrl(token) : guestUrl(token), done = home ? 'Home network link copied.' : 'Link copied.';
        if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(url).then(function () { toast(done); });
        } else {
          var tmp = $('<textarea class="visually-hidden" readonly>').val(url).appendTo(this.parentNode);
          tmp.trigger('select'); document.execCommand('copy'); tmp.remove(); toast(done);
        }
      })
      .on('click', '.rb-qr', function () {
        var i = $(this).data('i'), box = $('#rb-qr-' + i);
        if (!box.prop('hidden')) { return box.prop('hidden', true); }
        call('POST', 'qr', {text: guestUrl(linkToken(i))}).then(function (r) {
          // The SVG comes from our own QR tool (remote_buttons/tool.py), not from user input.
          box.html(r.svg).prop('hidden', false);
        }, fail);
      })
      .on('click', '.rb-reset', function () {
        var l = draft.links[$(this).data('i')];
        if (!confirm('Make a new link for ' + l.name + '? Their old link stops working right away.')) { return; }
        call('POST', 'link-reset', {id: l.id}).then(function (r) {
          state.links = r.links; renderLinks(); toast('New link made. Send it to ' + l.name + '.');
        }, fail);
      });

    $('button[data-bs-target="#rb-tab-activity"]').on('shown.bs.tab', renderActivity);
    $('button[data-bs-target="#rb-tab-remote"]').on('shown.bs.tab', pollRemote);
    $('#rb').on('input change', '.rb-prot', readAdvanced);
    $('#rb-prot-reset').on('click', function () { delete draft.protect; renderAdvanced(); dirty(true); });
    $('#rb-warm').on('change', function () {
      if (this.checked) { delete draft.tapestop_warm; } else { draft.tapestop_warm = false; }
      dirty(true);
    });

    // Back up and restore: the plugin's own export file (FPP's settings backup leaves plugindata/ out).
    $('#rb-export-private').on('change', function () { $('#rb-export-warn').prop('hidden', !this.checked); });
    $('#rb-export').on('click', function () {
      if (unsaved && !confirm('You have unsaved changes. The file has your settings as last saved. Export anyway?')) { return; }
      call('POST', 'export', {private: $('#rb-export-private').is(':checked')}).then(function (r) {
        var url = URL.createObjectURL(new Blob([JSON.stringify(r.file, null, 1)], {type: 'application/json'}));
        $('<a>').attr({href: url, download: r.name}).appendTo('body')[0].click();
        setTimeout(function () { URL.revokeObjectURL(url); $('a[download]').remove(); }, 1000);
        toast(r.file.private ? 'Exported, with private data. Keep the file safe.' : 'Exported.');
      }, fail);
    });
    $('#rb-import').on('click', function () {
      var f = $('#rb-import-file')[0].files[0];
      if (!f) { return fail('Choose an export file first.'); }
      var reader = new FileReader();
      reader.onload = function () {
        var file;
        try { file = JSON.parse(reader.result); } catch (e) { return fail('That file isn\'t a Remote Buttons export.'); }
        var s = file && file.settings || {};
        var count = function (a, one, many) { a = a || []; return a.length + ' ' + (a.length === 1 ? one : many); };
        var q = 'Replace the buttons, profiles, people and page settings on this player with the file\'s?\n\n' +
          'The file has ' + count(s.buttons, 'button', 'buttons') + ', ' + count(s.profiles, 'profile', 'profiles') + ' and ' +
          count(s.links, 'person', 'people') + (file.exported ? ', exported ' + new Date(file.exported).toLocaleString() : '') + '.\n\n' +
          (file.private ? 'It includes private data: people keep their links, and saved keys and tokens come along.' :
            'It has no private data: people this player already knows keep their links; anyone else gets a new one.') +
          (unsaved ? '\n\nYour unsaved changes here are lost.' : '');
        if (!confirm(q)) { return; }
        call('POST', 'import', {file: file}).then(function (r) {
          var im = r.imported;
          delete r.imported;
          load(r);
          dirty(false);
          loadRemote();
          var lines = ['<b>Imported.</b> ' + im.people + (im.people === 1 ? ' person' : ' people') +
            (im.new ? ': ' + im.new + ' got a new link, shown on People &amp; links. Send them the new one.' : ', all with their links as before.')];
          if (im.pins) { lines.push(im.pins + (im.pins === 1 ? ' PIN' : ' PINs') + ' in place.'); }
          if (im.pushover) { lines.push('Alert keys imported.'); }
          // What's left, in order: nothing faces the network after an import until the owner turns it on.
          var go = function (tab, label) {
            return ' <button type="button" class="btn btn-sm btn-outline-primary ms-1 rb-goto" data-tab="' + tab + '">' + label + '</button>';
          };
          var todo = [];
          if (!state.enabled) { todo.push('Turn <b>Remote Buttons</b> on, on the Status tab.' + go('#rb-tab-page', 'Go to Status')); }
          var ways = [];
          if (im.dns) {
            ways.push('<b>Port forwarding</b> uses the saved name and token. It gets a new HTTPS certificate by itself in a minute or two ' +
              '(the file never holds one); then click <b>Open the port</b>, and test from your phone with Wi-Fi off.');
          }
          if (im.cloudflare) { ways.push('<b>Cloudflare Tunnel</b> uses the saved token: install cloudflared if it asks, then turn the tunnel on.'); }
          ways.push('<b>Tailscale Funnel</b> isn\'t in the file: choosing it means installing Tailscale and signing in again.');
          todo.push('To reach the buttons from outside your home, choose your way in on the Remote access tab:' +
            '<ul class="mb-1">' + ways.map(function (w) { return '<li>' + w + '</li>'; }).join('') + '</ul>' +
            'The line at the top of each option says what\'s happening and what to do next.' + go('#rb-tab-remote', 'Go to Remote access'));
          if (im.missing_audio.length) {
            todo.push('Copy these into Music with FPP\'s File Manager; their buttons stay hidden until then: ' +
              im.missing_audio.map(function (m) { return '<code>' + esc(m) + '</code>'; }).join(', '));
          }
          $('#rb-import-result').html('<div class="alert alert-success mb-0">' + lines.join('<br>') +
            '<p class="fw-semibold mt-2 mb-1">What\'s next</p><ol class="mb-0">' +
            todo.map(function (t) { return '<li class="mb-1">' + t + '</li>'; }).join('') + '</ol></div>').prop('hidden', false);
          $('#rb-import-file').val('');
        }, fail);
      };
      reader.readAsText(f);
    });
    $(document).on('click', '#rb-pf-steps .rb-pf-retest', function () { remoteAction('pf-retest'); });
    $(document).on('click', '#rb-pf-steps .rb-pf-port-edit, #rb-pf-steps .rb-pf-port-cancel', function () {
      var box = $(this).closest('.rb-pf-port');
      box.find('.rb-pf-port-show, .rb-pf-port-form').toggleClass('d-none');
      if (!box.find('.rb-pf-port-form').hasClass('d-none')) { box.find('input').trigger('focus').trigger('select'); }
    });
    $(document).on('click', '#rb-pf-steps .rb-pf-port-save', function () {
      var now = (remote && remote.portforward && remote.portforward.port) || 8443;
      var port = parseInt($('#rb-pf-port-input').val(), 10);
      if (!(port >= 1025 && port <= 65535)) { return fail('Choose a port from 1025 to 65535.'); }
      if (port === now) { $(this).closest('.rb-pf-port').find('.rb-pf-port-cancel').trigger('click'); return; }
      if (!confirm('Change the port from ' + now + ' to ' + port + '?\n\nEvery person\'s link changes: send each of them their new link ' +
          'from People & links. Their old links stop working from the internet.\n\nYou also need to change the rule on your router ' +
          'to port ' + port + ', then test it.')) { return; }
      remoteAction('pf-port', {port: port});
    });
    $(document).on('click', '#rb-home-net .rb-home-do', function () {
      var action = $(this).data('action');
      if (action === 'home-close' && !confirm('Close the button page to your home network? It then answers only through the tunnel: ' +
          'home network links stop working, and if the tunnel is down nobody can press buttons, at home either.')) { return; }
      remoteAction(action);
    });
    $(document).on('change', '.rb-ts-use', function () {
      var value = $(this).val();
      if (value === 'buttons' && !confirm('Use Tailscale only for Remote Buttons? It disconnects whenever Remote Buttons is off, ' +
          'another way in is chosen or FPP is stopped. If you reach this player over Tailscale, that cuts your access then.')) {
        $('#rb-ts-use-remote').prop('checked', true);
        return;
      }
      remoteAction(value === 'remote' ? 'ts-use-remote' : 'ts-use-buttons');
    });
    $(document).on('click', '#rb-ts-steps .rb-ts-do, #rb-ts-extra .rb-ts-do, #rb-ts-elsewhere .rb-ts-do', function () {
      var action = $(this).data('action'), shared = remote && (remote.fpp_tailscale_plugin || !remote.installed_by_plugin);
      if (action === 'ts-update' && $(this).data('shared') && !confirm('Update Tailscale? Remote Buttons didn\'t install it, so ' +
          'this updates it for everything on this player that uses it. The button page and your Tailscale access drop for a few seconds ' +
          'while it restarts.')) { return; }
      if (action === 'funnel-on' && !confirm('Publish the button page on the internet? Anyone with a person\'s link can then press their buttons from anywhere.')) { return; }
      if (action === 'ts-fpp-block' && !confirm('Block FPP from your other Tailscale devices? You won\'t be able to open FPP\'s pages here from them ' +
          'any more (SSH still works, and people\'s links still work).')) { return; }
      if (action === 'ts-fpp-allow' && !confirm('Let your other Tailscale devices open FPP here? They can then use FPP\'s pages and settings ' +
          'without a password, as someone on your home network can.')) { return; }
      if (action === 'ts-disconnect' && !confirm('Disconnect this player from Tailscale? ' + (shared ? 'Everything else on this player that uses ' +
          'Tailscale (' + (remote.fpp_tailscale_plugin ? 'the Tailscale plugin, ' : '') + 'and your own access over Tailscale) loses it too. ' : '') +
          'It stays signed in; Connect brings it back.')) { return; }
      remoteAction(action);
    });
    $('.rb-risk').on('change', function () {
      var mode = accessMode(remote || {});
      if ($(this).val() === 'internet') {
        wantsInternet = true;
        renderRemote();
        return;
      }
      wantsInternet = false;
      if (mode === 'home') { renderRemote(); return; }
      if (remote && (isPublic(remote) || remote.want.funnel || remote.want.cloudflare || remote.want.portforward) &&
          !confirm('Take the button page off the internet? Links stop working away from home. ' +
                   ({cloudflare: 'cloudflared stays installed and your tunnel token is kept.',
                     portforward: 'The port closes; remove the rule from your router too.'}[mode] || 'Tailscale stays installed and signed in.'))) {
        renderRemote();
        return;
      }
      remoteAction('use-home');
    });
    $('.rb-mode').on('change', function () {
      var want = $(this).val(), now = accessMode(remote || {});
      if (want === now || !MODE_NAME[want]) { return; }
      // One way in at a time. Moving away from one the owner has started setting up always asks first.
      if (now !== 'home' && !confirm(switchQuestion(remote || {}, now, want))) {
        renderRemote();
        return;
      }
      remoteAction('use-' + want);
    });
    $('#rb-pf-steps').on('click', '.rb-pf-provider', function () {
      pfProvider = $(this).data('provider');
      $('#rb-pf-name, #rb-pf-token').val('');
      renderRemote();
    }).on('click', '.rb-pf-do', function () {
      var action = $(this).data('action');
      if (action === 'pf-on' && !confirm('Open the port? Once your router forwards it, anyone with a person\'s link can press their buttons from anywhere.')) { return; }
      if (action === 'pf-off' && !confirm('Close the port? Links stop working away from home until you open it again.')) { return; }
      if (action === 'pf-forget' && !confirm('Enter a different name? The port closes until the new name has its certificate. ' +
          'The old name stops pointing at your home. At Cloudflare, only the address record Remote Buttons made is removed.')) { return; }
      if (action === 'pf-dns') {
        var name = $('#rb-pf-name').val().trim(), token = $('#rb-pf-token').val().trim();
        if (!name || !token) { return fail('Enter the name and the token first.'); }
        var body = {provider: pfProvider, name: name, token: token};
        // A DuckDNS name that already points somewhere: the API asks first (api.php).
        $('#rb-pf-steps button').prop('disabled', true);
        return $.ajax({url: API + 'remote', method: 'POST', contentType: 'application/json', dataType: 'json',
                       headers: {'X-Remote-Buttons': '1'}, data: JSON.stringify($.extend({action: 'pf-dns'}, body))})
          .then(function (r) {
            if (r && r.confirm) {
              if (confirm(r.confirm)) { return remoteAction('pf-dns', $.extend(body, {confirmed: true})); }
              return renderRemote();
            }
            if (r && r.ok === false) { fail(r.error || 'Something went wrong.'); return renderRemote(); }
            remote = r; renderRemote(); renderLinks(); pollRemote();
          }, function () { fail('Could not reach FPP. Try reloading this page.'); renderRemote(); });
      }
      remoteAction(action);
    });
    $('#rb-cf-steps').on('click', '.rb-cf-do', function () {
      var action = $(this).data('action');
      if (action === 'cf-on' && !confirm('Connect this player to your Cloudflare tunnel? Once the tunnel has a route to the button page, anyone with a person\'s link can press their buttons from anywhere.')) { return; }
      if (action === 'cf-update' && $(this).data('shared') && !confirm('Update cloudflared? Remote Buttons didn\'t install it, so ' +
          'this updates it for everything on this player that uses it. The tunnel drops for a few seconds while it restarts.')) { return; }
      if (action === 'cf-forget' && !confirm('Forget this tunnel token? The tunnel stops until you paste a token again. The tunnel stays in your Cloudflare account.')) { return; }
      if (action === 'cf-token') {
        var text = $('#rb-cf-token').val().trim();
        if (!text) { return fail('Paste the token (or the whole command) from Cloudflare first.'); }
        return remoteAction('cf-token', {token: text});
      }
      remoteAction(action);
    });
    $('#rb-activity-refresh').on('click', renderActivity);
    $('#rb-activity-who').on('change', showActivity);
    $('#rb-activity-clear').on('click', function () {
      if (!confirm('Delete the whole activity log? This cannot be undone.')) { return; }
      call('POST', 'activity-clear', {}).then(function () { renderActivity(); toast('Activity log deleted.'); }, fail);
    });

    $('#rb-po-save').on('click', function () {
      call('POST', 'pushover', {user_key: $('#rb-po-user').val(), api_token: $('#rb-po-token').val()}).then(function (r) {
        state.pushover = r.pushover; $('#rb-po-user, #rb-po-token').val(''); renderAlerts(); toast('Alert keys saved. Alerts are on.');
      }, fail);
    });
    $('#rb-po-test').on('click', function () {
      call('POST', 'pushover-test', {}).then(function () { toast('Test alert sent. Check your phone.'); }, fail);
    });
    $('#rb-po-clear').on('click', function () {
      if (!confirm('Remove the saved Pushover keys? Alerts stop until you enter keys again.')) { return; }
      call('POST', 'pushover', {clear: true}).then(function (r) { state.pushover = r.pushover; renderAlerts(); toast('Keys removed. Alerts are off.'); }, fail);
    });

    window.addEventListener('beforeunload', function (e) {
      if (!$('#rb-save').prop('disabled')) { e.preventDefault(); e.returnValue = ''; }
    });
  }

  // Once everything is set up (Remote Buttons on, a button, a person with a link, and remote access
  // set up and not turned off by the safety switch), the page opens on Buttons, where an owner
  // goes from then on. Waiting for Turn back on (after a Reinstall or an FPP upgrade), it stays on
  // Status, where that button is. Only at page load, and never after the owner has picked a tab themselves.
  // Decided from GET state alone (access, tripped), which answers at once; GET remote takes seconds.
  var tabPicked = false;
  function openOnButtons() {
    if (tabPicked || !state || !state.settings) { return; }
    var ready = state.enabled && !state.restore_pending && (state.settings.buttons || []).length && (state.links || []).length &&
      state.access && state.access !== 'home' && !state.tripped;
    if (ready) { bootstrap.Tab.getOrCreateInstance(document.querySelector('[data-bs-target="#rb-tab-buttons"]')).show(); }
  }

  $(function () {
    if (!document.getElementById('rb')) { return; }
    bind();
    $('#rb [data-bs-toggle="tab"]').one('click', function () { tabPicked = true; });
    $('#rb').on('click', '.rb-goto', function () { tabPicked = true; });
    loadLists();
    refresh().then(function () { openOnButtons(); return loadRemote(); });
  });
}());
