# Performance measurements

Measured in December 2026 on real FPP players, most of it while a real show was playing. The
short version is in the README under [Performance](README.md#performance). This file has the
numbers and how they were taken.

## The players

| Player | Processor | Memory | FPP | Role in the tests |
|---|---|---|---|---|
| Raspberry Pi 4 | 4 × Cortex-A72, 1.5 GHz | 4 GB | 10.6 and the nightly, 64-bit | development player, test show |
| Raspberry Pi 3B+ | 4 × Cortex-A53, 1.4 GHz | 905 MB | 10.4, 64-bit | show player (Player mode), real show with audio |
| PocketBeagle 2 (BeagleBone 64) | 4 × Cortex-A53, 1.4 GHz | 949 MB | 10.4, 64-bit | show controller (Remote mode) |
| BeagleBone Black | 1 × Cortex-A8, 1 GHz | 479 MB | 10.4, 32-bit | show controller (Remote mode), real show |

## The show

The real-show measurements were taken during a home Christmas show of **about 130,000 channels**
(about 43,400 RGB pixels) across eight controllers, at **40 frames a second**, with audio:

- **The show player** (the Raspberry Pi 3B+) sends **25,686 channels** itself every frame, over
  the network: 34 E1.31 universes (17,340 channels) to a Falcon F48, 11 universes (5,610
  channels) to a Falcon F16v4, and 2,736 channels by DDP to the BeagleBone Black.
- **The other players run their own copies of each sequence**, in step with the show player over
  MultiSync: a 20,736-pixel matrix (62,208 channels) on a Raspberry Pi 4, and BeagleBone and
  PocketBeagle controllers with 28,002, 9,300 and 5,106 channels.
- **The BeagleBone Black** drives **912 pixels on 12 of its 21 pixel ports** (2,736 channels)
  through a K8-B cape, from the show player's data. It ran the plugin as a load test; the plugin
  itself belongs on the show player (Remote mode isn't supported).
- **The PocketBeagle 2** drives up to **3,100 pixels on 14 of its 48 ports** (9,300 channels)
  through a K16-Max cape. It wasn't measured during the show.

For comparison, the test show used before these measurements (FPP's review on a BeagleBone Black)
was 8,192 channels at 40 frames a second.

## Summary

- **The show's light output is never slowed by the plugin.** fppd runs the thread that sends
  out each frame (`FPP-ChannelOut`) at real-time priority (`SCHED_FIFO`), so ordinary programs
  can't delay it. Its longest wait for the processor in any quarter second was 1 ms on the
  single-core BeagleBone Black under heavy load, and 0.33 ms on the Pi 3B+.
- **Memory is not a concern, even on a 512 MB board.** On the BeagleBone Black, with a show,
  the button page, a Cloudflare tunnel and visitor traffic all at once, 272 MB of its 479 MB was
  still available.
- **Only tape stop depends on the hardware.** On a multi-core player the music starts slowing
  1 to 3 seconds after the press; on the single-core BeagleBone Black, 6 to 9 seconds. The
  buttons, announcements, pause, stop and remote access work the same everywhere.
- **The plugin runs at low priority** (`Nice=10`), and that matters: the same tape stop work at
  normal priority roughly doubled fppd's worst wait on one core.

## Tape stop: press to slowdown, show playing

What the time is made of: `ffmpeg` reads a few seconds of the playing song, the slowdown is
rendered (with `numpy`), and the clip is lined up with the show. Times are from the plugin's own
log ("slowing N s after the press").

| Player | Slowdown starts after the press | Read / render |
|---|---|---|
| Raspberry Pi 4 | 0.9–1.1 s | 0.3 s / 0.05–0.1 s |
| Raspberry Pi 3B+ (real show, two presses) | 1.7 s, 1.7 s | 0.99–1.02 s / 0.20 s |
| PocketBeagle 2, 4 cores | 1.9–3.1 s (first press 2.7 s) | 1.25–1.94 s / 0.15–0.63 s |
| PocketBeagle 2, limited to 2 cores | 2.8–3.4 s | 1.42–2.25 s / 0.23–0.99 s |
| PocketBeagle 2, limited to 1 core | 3.8–5.4 s | 2.09–4.33 s / 0.27–1.07 s |
| BeagleBone Black (1 core) | 5.7–7.1 s | about 2.2 s warm, 4 s cold / about 1.2 s |

"Limited to N cores" means every process on the board was pinned to those cores with `taskset`,
to see what the same processor does with fewer cores. On one core, the first press after a
cold start couldn't read the song in time and played a plain announcement instead; the plugin
reads further ahead on a real single-core player for that reason (the BeagleBone Black's first
press then worked, at 7.1 s).

### Where the time goes, without a show

The same script and the same song on each player (seconds). "Warm" means `ffmpeg` was
already in memory; "cold" is after Linux's file cache was cleared.

| | PocketBeagle 2 | Raspberry Pi 4 | BeagleBone Black |
|---|---|---|---|
| `ffmpeg` read, warm | 0.94–1.04 | 0.31–0.32 | 2.2 |
| `ffmpeg` read, cold | 1.75 | 2.39 | 4 |
| Render with `numpy` | 0.14–0.19 | 0.05–0.10 | 1.2 |
| Render in plain Python | 1.8 | 0.6 | 5.3 |

- `numpy` makes the render 10 to 13 times faster on every player. The plugin installs it.
- On a quiet board, one core is as fast as four (within 10%): the read and the render each use
  one core. More cores help once fppd is playing a show at the same time.
- The Raspberry Pi 3B+ reads in about 0.9 s warm and 2.1–2.5 s cold.

### Keep ffmpeg ready (on by default)

While a song plays and a button uses tape stop, the plugin reads 0.2 s of the song every
4 minutes so `ffmpeg` stays in memory.

| Player | Processor time per read | Average |
|---|---|---|
| Raspberry Pi 4 | 0.30 s | 0.1% of one core |
| PocketBeagle 2 | 0.85 s | 0.35% |
| BeagleBone Black | about 2 s | about 0.9% |

fppd's total wait for the processor on the Raspberry Pi 4 with a test show (sequence and audio),
in milliseconds per quarter second, mean / worst:

| | Show only | Keep-ready reads | Full tape stop work, `Nice=10` | Full tape stop work, normal priority |
|---|---|---|---|---|
| All 4 cores | 0.2 / 2.2 | 0.1 / 1.0 | 0.2 / 1.9 | 0.3 / 3.9 |
| Everything on 1 core | 8.3 / 23.5 | 7.9 / 28.4 | 9.4 / 22.7 | 3.3 / 39.3 |

## Real shows

Both players were running a real nightly show. The BeagleBone Black was a Remote, following
the show player over MultiSync and driving real props; the Pi 3B+ was the show player itself,
with the show's audio.

fppd's threads were measured separately: `FPP-ChannelOut` sends each frame to the lights
(real-time priority); `FPP-ReadFrames` and `FSEQReadThread` read frames from the sequence file
ahead of it (normal priority). "Wait" is how long a thread was ready to run but waiting for the
processor, per quarter second (from `/proc/<pid>/task/<tid>/schedstat`).

### BeagleBone Black (1 core, 479 MB), Remote mode

The show's sequence ran at 40 frames a second.

| | Memory available | Button page | Tunnel | Whole board busy | `FPP-ChannelOut` worst wait | `FPP-ReadFrames` worst wait |
|---|---|---|---|---|---|---|
| Show, plugin installed but off | 305 MB | — | — | 22% | | |
| Show, plugin on, no visitors | 282 MB | 34 MB, 1% CPU | — | 24% | 0.5 ms | 24 ms |
| About 3 visitor requests a second on the home network, an announcement every 11 s | 279 MB | 35 MB, 16% CPU | — | 61% | 1.0 ms | 152 ms |
| `cloudflared` installing during the show (75 s) | | | | | 0.4 ms | 115 ms |
| Cloudflare tunnel connected, no visitors | 279 MB | | 33 MB | | 0.4 ms | 23 ms |
| About 2 visitor requests a second through the tunnel, announcements | 272 MB | 36 MB, 12% CPU | `cloudflared` 33 MB, 8% CPU | 61% | 1.0 ms | 169 ms |

fppd logged no late frames, sync problems, underruns or errors. The visitor load is far more than
real visitors cause; a neighbor opening a link and pressing a button is a few requests.

### Raspberry Pi 3B+ (4 cores, 905 MB), Player mode with audio

Remote access was Tailscale Funnel.

| | Memory available | Button page | `tailscaled` | Whole board busy | `FPP-ChannelOut` worst wait | `FPP-ReadFrames` worst wait |
|---|---|---|---|---|---|---|
| Show, plugin on, Funnel up, no visitors | 417 MB | 55 MB, 1% CPU | 34 MB | 12% | 0.33 ms | 5.5 ms |
| About 3 visitor requests a second through Funnel | 411 MB | 56 MB, 5% CPU | 50 MB, 20% CPU | 19% | 0.31 ms | 29 ms |
| Duck announcement | | | | | 0.24 ms | 5 ms |
| Tape stop, twice | | | | | 0.19 / 0.26 ms | 114 / 20 ms |

The announcement played at once and the show's volume was back 8 seconds later. Both tape stops
started slowing 1.7 s after the press, and the show spun back up where it stopped. The one
114 ms wait came while fppd paused and resumed the sequence.

## Resource use

| | BeagleBone Black (32-bit) | Raspberry Pi 3B+ (64-bit) |
|---|---|---|
| Button page, idle | 34–35 MB, about 1% CPU | 55 MB, about 1% CPU |
| `cloudflared` | 24–33 MB | |
| `tailscaled` | 26 MB | 34–50 MB |

Only one tunnel runs at a time. Remote access status on the settings page loads in 1.5–2 s on
the BeagleBone Black (it took 24–28 s before it was reworked) and 0.35 s on a Raspberry Pi 4.

## Install times

| | BeagleBone Black | Raspberry Pi 4 |
|---|---|---|
| Fresh install from the Plugins page, packages included | about 10.5 minutes | about 1.5 minutes |
| Tailscale, through the plugin | 102 s | 25 s |
| `cloudflared`, through the plugin | 69–75 s | 20 s |

On a single-core player, install the plugin well before showtime: the end of the package install
overlapped a show starting and pushed the load average to 4.4.

## Safety

- **Flood:** with port forwarding, about 1,164 internet requests a minute (limit 300) closed the
  port and sent an alert in the same second; the button page stayed up on the home network.
- **Idle connections:** 250 connections opened and left idle on the home network port made a
  normal request wait 14.8 s, until the server dropped them at its 15-second limit; the
  forwarded HTTPS port drops a connection that doesn't start TLS within 1 second.
- **FPP stopped:** the button page and the forwarded port closed within 3 seconds of fppd
  stopping, and came back within 3 seconds of it starting.
