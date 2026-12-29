# Remote Buttons for FPP

*After years of running a show without issue, some spectators began blocking neighbors' driveways
and refusing to move when they returned home or wanted to leave. I needed a way for neighbors to
trigger an immediate public service announcement (lowering the show music while the announcement
plays rather than stopping the show), with a secondary option to temporarily shut it down if necessary.*

## Use cases

Remote Buttons is meant to be used by a handful of people you trust, not for public exposure:

- **Neighbors who can ask viewers to behave.** When viewers block driveways or won't move on, a
  neighbor plays a public service announcement over the show from their phone, without having to
  call you.
- **Neighbors you trust with more control.** Give them pause, stop or other show buttons as well.
- **Family and friends who help with the show.** Give them the buttons they need, wherever they
  are.

In every case they use their own phone, from anywhere on the internet, and never get the keys to
FPP's own interface: they can only press the buttons you chose for them.

However, there may be use cases and features where you might expose some buttons to the public,
such as on a public-facing kiosk at your display. Give that link only buttons that are harmless
for anyone to press. Buttons that change the show, such as stop, playlists and commands, ask for
the profile's PIN if you set one, and the safety switch turns off remote access if the page gets
far more traffic than a handful of people would make.

Give neighbors, family and helpers their own link to a page of show buttons on their phone.
No app, no account and no password: each person gets a private link (and a QR code), and sees
only the buttons you choose for them.

<p align="center">
  <img src="images/phone.png" width="280"
       alt="The button page on a phone: the show's name, the song now playing, and four buttons: Please turn your radio down, Please don't block driveways, Pause show for 10 minutes, and Stop show after this song">
</p>

You build the buttons yourself, and every one can be customized: its label, its color, an
optional "Are you sure?" question, how long before it can be pressed again, whether it works
only during your show hours, and whether pressing it sends you a phone alert. The buttons above
are only examples. Each button can:

- **play an announcement over the show** ("Please turn your radio down", "Please don't block
  driveways"), lowering the show music while the announcement plays and bringing it back up
  afterwards. Each one has
  its own volume slider, which you can move while a test plays through the show to hear the change;
- or **tape-stop the show** for an announcement: the music slows to a stop, pitch dropping, like a
  tape machine switched off; the announcement plays, then the show spins back up where it
  stopped, stays paused, or ends (see [Tape stop](#tape-stop));
- **pause** the show for some minutes when viewers' behavior calls for it (cars blocking the
  road, people on the lawn, a rowdy crowd), which usually encourages people to move on, and
  **resume** it;
- **play a playlist**, then carry on with the show;
- **stop** the show, after the current song or right away, optionally with a tape stop first;
- **turn an effect on or off**, or toggle it: one of FPP's effects, such as a sign or a "tune to"
  message, loops over whatever else is playing until it's turned off;
- **turn on an effect along with another button**: an announcement, pause, playlist or stop
  button can also turn on one effect, while it runs (for example a sign during an announcement),
  right away, or once it's over, optionally turning it off again after some minutes. It never
  turns off an effect it didn't turn on;
- **run an FPP show command** (effects, overlays, volume, outputs, playlists);
- play an **Announcement Assistant** slot, if you use that plugin (it isn't required);
- **reduce the bass** in the show's audio, for visitors who play the show so loud that the bass
  is felt inside neighbors' homes (optional; needs a one-time audio setup in FPP, see
  [Bass reduction](#bass-reduction));
- **take the buttons off the internet** in an emergency (see [Keeping the show safe](#keeping-the-show-safe)).

FPP's own web interface is never shown to the people you invite. They can only press the
buttons on their link.

## Requirements

- FPP 10.0 or later (any 10.x), on a Raspberry Pi or other FPP OS player.
- Install it on the show's main player (FPP in Player mode). Players in Remote mode aren't
  supported yet: there, announcements play but the plugin can't see them start, and pause and stop
  don't apply.
- To reach the buttons off your home network, or let others use them, one of:
  - a free [Tailscale](https://tailscale.com) account (no domain needed), **or**
  - a free [Cloudflare](https://www.cloudflare.com) account with a domain that uses Cloudflare,
    for links on your own domain, **or**
  - access to your router's settings to forward one port, and a free
    [DuckDNS](https://www.duckdns.org) name (or a domain on Cloudflare). This doesn't work with
    internet providers that share one address among many homes (common with Starlink, T-Mobile
    and Verizon home internet).

  The plugin installs Tailscale or Cloudflare's `cloudflared` for you and walks you through
  configuring either of those tunnel providers. For port forwarding, it keeps your DuckDNS (or
  Cloudflare) name pointed at your home's internet address and gets a free HTTPS certificate
  from Let's Encrypt, renewing it by itself. See
  [How remote access works](#how-remote-access-works) for a picture of each.
- Runs on single-core players too. Tested on a BeagleBone Black (FPP 10.4, 32-bit): the button
  page uses about 35 MB of memory and 1% of the processor while idle, and Tailscale and
  `cloudflared` install and run there. The buttons, announcements, pause, stop and remote access
  work the same on any supported player.
- For [tape stop](#tape-stop), a multi-core player is strongly recommended (Raspberry Pi 3B+, 4
  or 5, or a 4-core BeagleBone such as the PocketBeagle 2). Tape stop still works on a
  single-core player if you can accept the wait; see [Tape stop](#tape-stop) for the measured
  times.
- The plugin installs Tailscale or `cloudflared` itself on FPP OS images based on Debian 12 or 13,
  64-bit or 32-bit (Raspberry Pi 2 and newer, BeagleBone). It can't on a Raspberry Pi Zero or 1
  (ARMv6 processor); there, use port forwarding, or install Tailscale yourself.

## Install

Open **Content Setup > Plugin Manager**, search for **Remote Buttons** and click Install. Then open
**Content Setup > Remote Buttons**.

## Getting started

1. On the **Status** tab, turn **Remote Buttons** on. The checklist below the switch shows what's left
   to set up, with a button to the right tab.
2. On the **Buttons** tab, a new install already has sample buttons and three sample clips: two
   announcements ("please turn your radio down", "please don't block driveways") and a pause that
   explains itself ("the show is taking a short break"), played once the show has gone dark.
   While paused, the pause button becomes **Resume show now**. The clips are copied to FPP's music
   folder, named `fpp-remote-buttons-<clip>.mp3`.
   *Updating from an older version?* Those put the clips in `music/RemoteButtons/<clip>.mp3`. The
   update moves the ones you haven't changed to the new names and updates this plugin's buttons, but
   it doesn't touch other plugins' settings: if an **Announcement Assistant** slot (or anything else)
   played one of the old files, choose the new `fpp-remote-buttons-<clip>.mp3` there.
   **These are only examples.** You can edit or delete any of them and add your own; nothing in
   the plugin depends on them. Click **Delete** on a button's row, then **Save changes**; delete
   the clips in **Content Setup > File Manager > Audio**.
   To use your own recordings, upload short clips (3 to 10 seconds) in **Content Setup > File
   Manager > Audio** and choose them in a button, or replace the sample files.
   Already use the **Big Buttons** plugin? See [Coming from Big Buttons](#coming-from-big-buttons).
   *The three sample clips were made with [ElevenLabs](https://elevenlabs.io) and are for
   non-commercial use only. If your show is commercial, record or license your own clips (see
   [audio/LICENSE](audio/LICENSE)).*
3. On the **People & links** tab, add each person and choose their **profile** (which set of buttons they
   get), then **Save changes**. Each person gets a link and a QR code to send them.
4. On the **Remote access** tab (optional), read the warning, choose **I understand the risks**, then
   one way in, and follow its four steps:
   - **Tailscale Funnel**: a Tailscale account, Install Tailscale, sign this player in, and
     Make the button page public. The address is `https://<player>.<tailnet>.ts.net/`. **Or:**
   - **Cloudflare Tunnel** (your domain must already be in your Cloudflare account): Install
     cloudflared; in Cloudflare create a tunnel (Zero Trust > Networking > Tunnels), choose
     Debian and arm64, and paste the **Install as a service** command into the plugin (don't
     run it); click **Connect the tunnel**; then in Cloudflare click Continue and add a route to
     the tunnel: a **Published application** on your domain (e.g. `lights.example.com`) with the
     Service URL `http://127.0.0.1:8098`. The plugin reads the address from the tunnel and warns you if the tunnel
     publishes anything else. **Or:**
   - **Port forwarding**: enter a DuckDNS subdomain and token (or a name on your Cloudflare
     domain and an API token: in Cloudflare, **Create Token**, click **Edit zone DNS** (DNS Write), use
     its pencil to choose your domain, leave it with no expiration, and copy it, as it's shown only once;
     use a name with no records yet:
     the plugin refuses one that has records it didn't make, and never changes or deletes them). Use a
     DuckDNS name just for this. The plugin keeps the name
     pointed at your home and gets a free HTTPS certificate from Let's Encrypt by itself. Click **Open the
     port**, add the rule it shows to your router (one port, the same outside and inside, to this
     player, TCP), and open the test address on your phone with Wi-Fi off. The address is
     `https://<name>.duckdns.org:<port>/`. The plugin picks a random port when you set this up (a
     setup from before keeps 8443); you can change it on the Remote access tab, which changes every
     person's link and the router rule.

   Everyone's links then work from anywhere, on Wi-Fi or mobile data. You can use only one way in at
   a time: Tailscale Funnel, Cloudflare Tunnel or port forwarding. Switching to another one gives
   everyone a new address, so you'll need to send them their new links.

The public address on its own always shows "Not found", on purpose. Only each person's link,
with its private code, opens their buttons.

## Tape stop

An announcement button can stop the show like a tape machine switched off (also called a vinyl
brake), instead of ducking it (lowering the show volume while the announcement plays). In the button editor, set
**How the show makes room** to **Tape stop**, then choose what happens **after the announcement**:

- **Spin back up and carry on**: the music speeds back up and the show continues where it stopped.
- **Stay paused until someone resumes it**: the button becomes **Resume show now**, which spins
  the show back up.
- **Stop the show**: the show ends, as a Stop button would.

The last two change the show, so they count as caution buttons and ask for the profile's PIN.

A **Stop the show** button can use it too: set **When** to **Right away, with a tape stop**. The
music winds down, then the show stops. Like a plain stop, it can then play a closing playlist
and an announcement over the silence (**Announcement after it stops**).
The lights go dark while the show is stopped: FPP blanks them whenever it pauses a sequence.
The music starts slowing down a moment after the press, while the plugin reads the song and
prepares the slowdown. How long that takes depends on the player (measured with the show playing,
December 2026):

| Player | Slowdown starts after the press |
|---|---|
| Raspberry Pi 4 (4 cores) | about 1 second |
| Raspberry Pi 3B+ (4 cores) | about 1.7 seconds |
| PocketBeagle 2 / BeagleBone 64 (4 cores) | 2 to 3 seconds |
| BeagleBone Black (1 core) | 6 to 9 seconds |

On a single-core player the music plays on for a while before it winds down: it works, but it
isn't on cue. More cores help because fppd keeps playing the show while the slowdown is prepared:
with the same PocketBeagle 2 limited to one core, the wait roughly doubled. The rest of the
plugin runs the same on any player.

**Keep ffmpeg ready for tape stops** (Advanced tab) is on by default. While the show plays and a
button uses a tape stop, it reads a fraction of a second of the song every 4 minutes, so `ffmpeg`
stays loaded and the first press after a quiet spell isn't a second or two slower (on a
single-core player, that first press could otherwise play a plain announcement instead). It costs
well under 1% of one core, at low priority; in our tests the show wasn't slowed, even on a single
core. You can turn it off to save that, at the cost of a slower first press.

Why it helps: a tape stop starts by running `ffmpeg` to read the song. `ffmpeg` and the libraries
it uses to read audio live on the SD card, which is slow. Linux keeps a copy of recently used files
in spare memory, which is many times faster, but drops what hasn't been used for a while. The short
read every 4 minutes keeps `ffmpeg` in that memory, so a press starts it from memory instead of the
SD card. Reading the song took 0.3 s instead of 2.4 s on a Raspberry Pi 4, and 2.2 s instead of
4 s on a BeagleBone Black ([PERFORMANCE.md](PERFORMANCE.md)).

FPP can't slow its own playback down, so the plugin makes the slowdown and the spin-up itself:
it reads the stretch of the song around the stopping point with `ffmpeg` (part of FPP OS) and
plays the slowed-down copy at the same spot as the show pauses or resumes. If no song is playing
(the show is off, paused, between songs or near the end of one), the button just plays the
announcement the usual way.

**Fine-tune tape stop**, a closed section in the button editor, sets the stop time and spin-up
time and how each curves, the quiet around the announcement, and the timing of the
swaps. The defaults were measured on a Raspberry Pi with FPP 10 and suit most shows.

## Bass reduction

Some visitors turn the show up so loud, with deep bass, that it can be felt inside the houses
around them. Bass reduction takes the bass out of the audio the show sends to your speakers or FM
transmitter, so there is little left for their stereo to boost. Nothing else about the show
changes, and normal sound comes back by itself.

It can be a button of its own ("Reduce bass"), or an option on an announcement, Announcement
Assistant or playlist button: turned down when the button is pressed, only while the announcement
plays, or once it has played. Each button chooses:

- **how strong**: Light (−18 dB below 100 Hz) takes out the deepest rumble and keeps the music
  full, and is the default; Medium (−24 dB below 150 Hz); Strong (−30 dB below 200 Hz, and −12 dB
  at 250 Hz) takes out almost all the bass. **Test** in the button editor plays it through the show
  for 10 seconds, before you save;
- **how long**: until someone restores it, until the song playing now ends, or for some minutes.

While the bass is down, the button that did it becomes **Restore normal bass** on the phone, with
the time left. **Trigger** on the Buttons tab is a real press, just like one from a phone, for the
full time: while the bass is down, that button's Trigger becomes Restore normal bass too, and a bar
above the list shows the time left and a Restore button. Another bass button can still be pressed, and replaces it. Normal bass also comes
back when Remote Buttons is turned off, with the emergency off button or the safety switch, and
whenever FPP's audio restarts.

### Setting it up

Bass reduction uses the EQ built into FPP 10's Advanced audio. FPP's default Simple audio has no
EQ, so it takes a one-time change in FPP. It's optional: the Status tab only mentions it, and only
buttons that use it need it.

0. **Back up first.** In FPP, go to **Status/Control > FPP Backups**, make a backup and download it.
   (The backup holds Media Backend and your sound card choice, but not FPP's Advanced audio groups.
   If you already use Advanced audio with several cards, delays or EQ, also take a screenshot of
   its Output Audio Groups page.)
1. **FPP Settings > Audio/Video**: set **Media Backend** to **Advanced (Full PipeWire)**.
2. **Reboot** FPP.
3. Under **PipeWire Audio**, click **Configure Output Audio Groups**.
4. **Check which sound card is in the group.** The first time, FPP makes a group with the card you
   had chosen in Simple mode. If you used Advanced audio before, FPP keeps that old group, which may
   hold a different card: make sure the card that feeds your transmitter or speakers is in it.
5. Click **EQ** on that card's row.
6. Tick **Parametric EQ**, and leave the bands flat: Remote Buttons does the turning down.
7. Click **Save & Apply**. The audio stops for a moment while FPP restarts it, so do this while the
   show is off. Then play a song and check it sounds as before.

The plugin checks each step and shows what's missing in the button editor and the setup guide,
which opens from the bass reduction row of the checklist on the Status tab. It changes FPP's EQ only while a reduction is on, through FPP's own API, and never
saves it: your saved EQ is what "normal" goes back to.

**To undo the setup**, set Media Backend back to **Simple** and reboot. Simple mode ignores the
Advanced settings, so the audio is as it was. Restoring your FPP backup does the same.

## How remote access works

Most home internet routers block every connection that starts on the internet, and nothing here
changes that unless you choose port forwarding. In every mode, only the button page is reachable from
outside. The plugin never publishes FPP's own pages, SSH or the rest of your home network; if your
Cloudflare tunnel publishes anything else, the plugin stops the tunnel (see below).

### Tailscale Funnel

<p align="center">
  <img src="images/topology-tailscale.png" width="760"
       alt="Diagram: this FPP connects out to Tailscale Funnel and keeps the line open. A neighbor's phone opens their link at the Funnel address, and Tailscale sends the request back down that same line to the button page only. No ports are opened on the router.">
</p>

1. The Remote Buttons plugin uses Tailscale to open an encrypted connection **out** from the
   player to Tailscale. Tailscale keeps that connection open, and reconnects it whenever it drops.
2. A neighbor opens their link, an `https://<player>.<tailnet>.ts.net/` address. Tailscale
   provides the HTTPS certificate.
3. Tailscale sends the request back down the connection the player opened, and only to the button
   page the Remote Buttons plugin serves.

Nothing is opened on your router, and it works with any internet provider, including ones that
share one address among many homes. You need a free Tailscale account, but no domain.

When the plugin installs Tailscale, it turns off Tailscale's log upload. Tailscale's service,
`tailscaled`, then starts at every boot, until you uninstall the plugin.

**Tailscale connects only while Remote Buttons needs it, unless you say otherwise.** When the
plugin installed Tailscale, it disconnects this player from your tailnet whenever Remote Buttons is
off, another way in is chosen, or FPP is stopped, and connects it again by itself (it stays signed
in). If you also use Tailscale to reach this player from away, for SSH or FPP's pages, choose
**Also to reach this player remotely** on the Remote access tab: it then stays connected all the
time. The button page and Funnel go off with Remote Buttons or FPP either way. A Tailscale you
installed yourself (or another plugin did) is never disconnected by the plugin.

#### Tailscale: what to be aware of

**Only the button page is public.** Funnel shares the button page with the internet and nothing
else; FPP's own pages stay private.

**Your other tailnet devices can't open FPP's pages.** When the plugin installed Tailscale, it
blocks other devices on your tailnet (your own computers and phones, and anyone you share this
player with) from FPP's pages on this player. They can still reach it by SSH and ping, on purpose,
so you can still manage it. If you installed Tailscale yourself (or another plugin did), nothing
changes until you choose on the Remote access tab: until then, your tailnet devices can open FPP's
pages, just as a computer on your home Wi-Fi can.

**You can lock it down.** Once the player is signed in, **Lock this player down on your tailnet**
on the Remote access tab walks you through it: a tag in Tailscale's access policy keeps your other
tailnet devices out, and keeps the player from reaching them. If you use Tailscale to manage FPP
while you're away, choose the option that still lets you (your tailnet's admins) open FPP's pages and
SSH in; otherwise nothing on your tailnet can reach it. An optional step lets only the player use
Funnel. The button links keep working either way. If you use Tailscale for other things, read the
guide's note first, because the access policy covers your whole tailnet.

### Cloudflare Tunnel

<p align="center">
  <img src="images/topology-cloudflare.png" width="760"
       alt="Diagram: this FPP connects out to Cloudflare Tunnel and keeps the line open. A neighbor's phone opens their link on your domain, and Cloudflare sends the request back down that same line to the button page only. No ports are opened on the router.">
</p>

1. The Remote Buttons plugin uses Cloudflare's `cloudflared` to open an encrypted connection
   **out** from the player to Cloudflare. `cloudflared` keeps that connection open, and
   reconnects it whenever it drops.
2. A neighbor opens their link, a name on your own domain such as `https://lights.example.com/`.
   Cloudflare provides the HTTPS certificate.
3. Cloudflare sends the request back down the connection the player opened, to the button page
   the Remote Buttons plugin serves.

Nothing is opened on your router, and it works with any internet provider, including ones that
share one address among many homes. You need a free Cloudflare account and a domain that uses
Cloudflare.

**Your Cloudflare account decides what the tunnel publishes.** Anyone who can sign in to it can add
a route at any time, to FPP's own pages, SSH or other devices on your home network, and FPP's UI
password doesn't help: the tunnel runs on the player, and FPP doesn't ask for its password from the
player itself. Remote Buttons checks the tunnel's routes every 30 seconds, whether or not its page is
open. If the tunnel publishes anything but the button page, it stops the tunnel and alerts you, until
you fix the routes and click **Make public** again. Protect your Cloudflare account with two-factor
sign-in.

**The tunnel is blocked from your home network's addresses.** Private network routes (Cloudflare WARP)
aren't visible from the player, so the plugin can't check them. Instead, it runs the tunnel with
every home network address blocked: it can reach the button page and Cloudflare, but not your router,
other players, cameras or computers by their home network addresses, whatever routes your account
has. A device that also has a public IPv6 address could still be reached through a route you add
yourself in your Cloudflare account. This needs systemd-resolved,
which FPP's own OS images run; without it, the Remote access tab says the tunnel isn't blocked.

### Port forwarding

<p align="center">
  <img src="images/topology-portforward.png" width="760"
       alt="Diagram: this FPP keeps a DuckDNS name pointed at your home. A neighbor's phone looks up the name, then connects straight to your home over HTTPS on the button page's port, through the one rule you added to your router. Every other port stays closed.">
</p>

1. While the port is open, the player keeps a name such as `myshow.duckdns.org` (or a name on
   your Cloudflare domain) pointed at your home's current internet address, checking every 5
   minutes. When the port closes (you close it, the safety switch trips, you choose another way in
   or turn Remote Buttons off), the name stops pointing anywhere, so it leads nobody to your home.
2. A neighbor's phone looks up that name.
3. The phone connects **straight to your home** over HTTPS on the button page's port, through the one rule
   you added to your router. The player serves the button page itself, with a free certificate
   it gets from Let's Encrypt and renews on its own.

No outside service carries the traffic, but your home's internet address becomes visible to
anyone who opens a link, and the open port can be found by scanners. Only that one port is
forwarded, and only to the button page; every other port stays closed. It doesn't work with
internet providers that share one address among many homes (common with Starlink, T-Mobile and
Verizon home internet). If you can, prefer Tailscale Funnel or Cloudflare Tunnel.

## Keeping the show safe

- **Links are keys.** Anyone who has a link can press its buttons. Give each person their own
  link, and revoke one at any time on the People & links tab.
- **Profiles** decide who sees which buttons. A profile can have a 4-digit **PIN** for its
  "caution" buttons (stop, playlists, commands): a second layer of authorization, so having the
  link alone isn't enough to press them. After 5 wrong tries those buttons lock for 15
  minutes, and the other buttons keep working.
- **Limits** on each button (time between presses) and each profile (presses per hour, per
  person), plus optional **hours** for announcements and pause.
- **Only show commands.** A button can run only FPP's show commands. Commands that reach beyond
  the show (reboot, scripts, URLs, settings, presets and If, which can run any other command)
  and commands added by other plugins are refused.
- **Protection from floods of traffic and CPU overload.** The plugin is meant for a handful of
  people, so a burst of internet traffic means something is wrong: a denial-of-service attack, or
  a link posted publicly. A safety switch watches two things:
  - **requests from the internet** to the button page: by default more than 300 a minute (a few
    people pressing buttons make a handful). Connections the page turns away without answering,
    such as oversized requests, idle connections and unfinished HTTPS handshakes, count too;
  - **CPU** used by the button page and the tunnel that carries its traffic (Tailscale or
    cloudflared): by default more than half the player's CPU for 90 seconds.

  If either goes over its limit, the plugin tears down the way in you chose: it removes the
  Tailscale Funnel, stops the Cloudflare Tunnel, or closes the forwarded port. The show keeps
  running, and links still work on your home network (unless you closed the button page to it,
  below), whose requests never count toward the limits. It tries again after 30 minutes, and if it trips twice in 12 hours it stays off until you
  turn remote access back on. It sends a phone alert each time, if you've set up alerts.
  Addresses that keep trying wrong links are blocked for 15 minutes. With FPP's interface level set
  to Advanced, these limits can be changed on the Advanced tab.

  With Tailscale Funnel or Cloudflare Tunnel, a flood then stops at Tailscale's or Cloudflare's
  servers and never reaches your home. With port forwarding, closing the port protects the
  player, but a large enough attack can still fill your home internet connection, because your
  address is public. If that worries you, choose Tailscale Funnel or Cloudflare Tunnel.
- **An emergency off button** (optional). Add a button that does "Emergency off: take buttons off
  the internet" to a trusted profile, such as yours or a helper's. It only goes in a profile with a
  PIN, and asks for that PIN when pressed. It turns off remote access (Tailscale Funnel, Cloudflare
  Tunnel or port forwarding) a few seconds later, and always sends a high-priority phone alert. The
  show keeps running, and links still work on your home network (unless you closed the button page
  to it, below). Remote access stays off until you click **Make public** (or **Open the port**) on
  the Remote access tab.
- **FPP's banner.** When remote access has been taken off the internet (by the safety switch, the
  emergency off button or the Cloudflare route check), when a turn-off hasn't worked yet, or when
  Remote Buttons is waiting for **Turn back on**, a message appears in the banner at the top of every
  FPP page, with a button that opens the plugin. It goes away by itself within a minute of the
  problem being fixed. This needs a small library the plugin builds on the player when it's
  installed; if it can't be built, everything works the same without the banner.
- **Keeping Tailscale and cloudflared current.** Both connect to the internet. While one of them is
  your way in, the plugin checks once a day for a newer version (it asks Tailscale's or Cloudflare's
  package site, and sends nothing else), shows it on the Remote access tab and in FPP's banner, and
  updates it only when you click **Update**. If something other than this plugin installed it, the tab
  says so: updating it there updates it for everything on the player that uses it, so it asks first.
  A copy that didn't come from Tailscale's or Cloudflare's package source can't be updated there;
  update it the way it was installed.
- **Closing the button page to your home network** (optional, with Tailscale Funnel or Cloudflare
  Tunnel). The button page normally also answers on your home network (port 8098), so home links
  keep working while the internet or the tunnel is down. **Home network access** on the Remote
  access tab closes that: the page then answers only through the tunnel, phones at home use the
  same links as everyone else, and if the tunnel is down nobody can press buttons.
- **Only the plugin's own page can change its settings.** Its settings endpoints refuse requests
  that don't carry the plugin page's own header, so another web site you visit can't change them
  from your browser.
- **Phone alerts** (optional) through [Pushover](https://pushover.net): for chosen buttons or
  people, whenever the safety switch trips, and whenever the emergency off button is pressed.
- Turning **Remote Buttons** off on the Status tab stops the button page everywhere, including
  on the internet.

## Privacy

- **Kept on this player:** the names you give people, and an activity log of who opened their
  page, pressed a button or tried a PIN, when, the result and their IP address. The log is kept
  30 days by default (you can change it, up to 365) and can be deleted from the Activity tab.
  Anyone who can open FPP can read people's links and the activity log.
- **Pushover** (only if you set it up): the person's name, the button and the result, sent to
  your phone.
- **Tailscale** or **Cloudflare** (only the one you turn on): visitors' requests reach this
  player through that company's servers. Tailscale is also sent this player's model, operating
  system and software versions, and can change its DNS settings. Your Cloudflare account decides
  what the tunnel publishes (see [Cloudflare Tunnel](#cloudflare-tunnel)). A Cloudflare tunnel token you paste stays on the player.
  If the plugin installs Tailscale, it turns off Tailscale's log upload, and keeps a root-only copy
  of the player's Tailscale identity in its data folder so a Reinstall brings back the same address.
  Installing either one downloads it from that company's package server (pkgs.tailscale.com or
  pkg.cloudflare.com).
- **Port forwarding** (only if you choose it): every 5 minutes while the port is open, your home's
  public IP address goes to DuckDNS or Cloudflare's DNS, so the name you chose points at it; that
  makes the address public. While the port is closed the name is cleared and points nowhere.
  The name goes to Let's Encrypt for the certificate (no email address). Visitors connect straight
  to this player. The token you paste stays on the player.
- Nothing else leaves the player. No analytics.

## Uninstall

Plugin Manager's Uninstall removes the plugin's services, settings, people, links, log and its
`fpp-remote-buttons_Pause_<minutes>` playlists (only those you haven't edited), and takes the button
page off the internet. It also removes the sample clips (`music/fpp-remote-buttons-*.mp3`), but only
those you haven't changed or replaced. Tailscale and cloudflared
are removed too, but only if the plugin installed them; ones you installed yourself are left
alone. The plugin deletes your Cloudflare tunnel token; the tunnel itself stays in your
Cloudflare account until you delete it there. For port forwarding, it clears the name at DuckDNS or
Cloudflare (it no longer points at your home), then deletes the token and certificate. Remove the
rule from your router, and the name itself at DuckDNS or Cloudflare if you no longer want it.

Plugin Manager's **Reinstall** keeps your buttons, people, links, settings and log on FPP 10.4
and later, and removes everything else, as FPP's plugin rules ask: Tailscale and cloudflared are
removed too if the plugin installed them. Afterwards the Status tab shows **Turn back on**. Until
you click it, the button page and remote access stay off. Clicking it reinstalls only what your
chosen way in needs: Tailscale (same identity and address) for Funnel, or cloudflared for a
Cloudflare tunnel, so everyone's links keep working. Nothing is reinstalled for port forwarding or
home only; if you choose Tailscale or Cloudflare later, it's installed then, with its saved
identity or token. **On FPP 10.0 to 10.3, Reinstall erases your buttons, people and links** (everyone needs a
new link), because those versions don't tell a plugin that an uninstall is part of a Reinstall.

**After an FPP OS upgrade**, which replaces the system the plugin's services live on, the plugin
puts its services back by itself when FPP starts, and waits for **Turn back on** the same way.
Updates keep everything running on every version.

## Coming from Big Buttons

If you already made buttons in the [Big Buttons](https://github.com/FalconChristmas/fpp-BigButtons)
plugin, click **Copy from Big Buttons** on the Buttons tab (it's shown only while Big Buttons
is installed). It lists your Big Buttons buttons;
tick the ones you want and they become FPP command buttons here, with the same title, color and
command. Then add them to profiles on the People & links tab and click **Save changes**.

- Only show commands can come over. Buttons that open a web page ("Browser URL") or run a command
  that reaches beyond the show (scripts, restarts, settings, other plugins' commands) are listed
  with the reason and can't be ticked.
- A button that Big Buttons also sends to other players (MultiSync) runs on this player only here.
- Icons, button sizes and tabs aren't copied. Buttons you already have here are marked and left
  unticked.
- It's a one-time copy: Big Buttons' settings are only read, never changed, and later changes in
  Big Buttons don't carry over. Both plugins can stay installed.

## Backing up

FPP's settings backup saves only the plugin's on/off and remote access choices, not its buttons,
profiles and people. To keep those, use **Export** on the Advanced tab (shown at FPP's Advanced
level), and **Import** the file after a reinstall or on another player. By default the file has no
private data, so after importing it on another player everyone gets a new link. Tick **Include
private data** to bring along people's links, PINs, Pushover keys, and the Cloudflare tunnel and
DNS tokens, then keep that file like a password. Audio isn't in the file: copy it with FPP's File
Manager. A File Copy backup with Plugins ticked also has everything, private data included.

## Credits

The built-in announcements were inspired by the Announcement Assistant plugin, which Remote
Buttons also works with. The FPP command buttons follow the idea of the Big Buttons plugin, whose
saved buttons can be copied in. No code is shared with either.

## Performance

Measured in December 2026, most of it during a real nightly show of about 130,000 channels at 40
frames a second, with audio. Its Raspberry Pi 3B+ show player sends 25,686 of those channels itself
every frame, and a BeagleBone Black drives 912 of the pixels. All the numbers, and how they were taken, are in [PERFORMANCE.md](PERFORMANCE.md).

| | BeagleBone Black (1 core, 512 MB, 32-bit) | Raspberry Pi 3B+ (4 cores, 1 GB, 64-bit) |
|---|---|---|
| Button page | 35 MB, about 1% of the processor | 55 MB, about 1% of the processor |
| Tunnel | `cloudflared` 33 MB | `tailscaled` 34–50 MB |
| Memory left with a show, a tunnel and visitors | 272 MB | 411 MB |
| Light output delayed by the plugin | no (worst wait 1 ms) | no (worst wait 0.3 ms) |
| Tape stop, press to slowdown | 6 to 9 s | 1.7 s |

- **The show's lights are never held up.** fppd sends each frame from a thread with real-time
  priority, so the plugin can't delay it, even on a single-core player that's busy with visitors
  and announcements. The plugin itself runs at low priority.
- **Memory isn't a concern**, even on a 512 MB BeagleBone Black with a show and a tunnel running.
- **Tape stop is the only feature that needs a faster player**: about 1 second on a Raspberry
  Pi 4, under 2 on a Pi 3B+, 2 to 3 on a PocketBeagle 2, and 6 to 9 on a BeagleBone Black.
- **Install before showtime on a single-core player.** FPP takes about 10 minutes to install the
  plugin's packages on a BeagleBone Black (about 1.5 minutes on a Pi 4).

## For developers

| Part | Where | Runs as |
|---|---|---|
| Settings page | `content.php`, `assets/` | FPP's web server |
| Owner API (settings, links, PINs, alerts, log) | `api.php`, at `/api/plugin/fpp-remote-buttons/...` | FPP's web server |
| The button page | `remote_buttons/` (Flask + waitress), port 8098 | `fpp-remote-buttons.service`, sandboxed |
| On/off, port, Tailscale and Cloudflare steps | `fpp-remote-buttons-apply.path` runs `scripts/apply.sh` | root |
| Cloudflare tunnel | `fpp-remote-buttons-cloudflared.service` runs `cloudflared` with your token | its own throwaway user, sandboxed |
| Port forwarding: DNS name and certificate | `fpp-remote-buttons-pf.timer` runs `remote_buttons/pfctl.py` (certbot, DNS check) every 5 minutes | fpp, sandboxed |
| Port forwarding: HTTPS | the button page also serves HTTPS (cheroot) on the forwarded port | `fpp-remote-buttons.service` |
| FPP's banner | `banner/RemoteButtonsBanner.cpp`, built by `scripts/fpp_install.sh` (`Makefile`) and loaded by fppd (`callbacks.sh`); shows the lines `remote_buttons/banner.py` writes to `banner.txt` | inside fppd |

Data lives in `media/plugindata/fpp-remote-buttons/`; the log is
`logs/plugin-fpp-remote-buttons.log` (no names, tokens or keys are written there).

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest jsonschema
    .venv/bin/pytest -q          # PHP tests run too when php is installed

Run the button page against a fake FPP:

    cp config.example.json settings.json   # set url to "http://127.0.0.1:8099" and the tokens
    .venv/bin/python tests/fake_fpp.py     # in one terminal
    REMOTE_BUTTONS_CONFIG=settings.json .venv/bin/waitress-serve --listen 127.0.0.1:8098 \
      --call 'remote_buttons:create_app'

Try changes on a **development** FPP, never a show player: copy your working tree to
`media/plugins/fpp-remote-buttons/` on it and run `sudo FPPDIR=/opt/fpp bash scripts/fpp_install.sh`
there, or install your fork from its URL in Plugin Manager.

## License

The code is under the [MIT License](LICENSE).

The sample announcement clips in `audio/` are **not** covered by the MIT License. They were
generated with [ElevenLabs](https://elevenlabs.io) (voices by ElevenLabs) and are provided for
use with this plugin, for non-commercial use only. See [audio/LICENSE](audio/LICENSE).
