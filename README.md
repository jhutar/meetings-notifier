Meetings notifier
=================

Shows a dialog on all desktops/workspaces one minute before a Google
Calendar meeting starts. If not dismissed, plays an alert sound on
external speakers when the meeting starts, repeating until dismissed or
played a configured number of times. Old sink volume and mute state are
restored afterwards.

Only events from the configured calendar where you are an accepted
attendee or the creator are considered. Events are fetched every ~10
minutes via the `gws` CLI; a failed fetch is logged and retried on the
next cycle.

System requirements (Fedora)
----------------------------

    dnf install python3-gobject pipewire-utils gws

* `pactl` and `pw-play` come from `pipewire-utils`
* `gws` is the Google Workspace CLI (https://github.com/jhutar/google-workspace-cli),
  log in once with `gws auth login`

All required binaries are checked at startup.

Configuration
-------------

On first run a default config is created in
`~/.config/meetings-notifier/config`:

    [calendar]
    id = jhutar@redhat.com

    [sound]
    sink = alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__Speaker__sink
    volume = 0.3
    file = /path/to/meetings-notifier/assets/alert.wav
    plays = 3

Find your external speakers sink name with:

    pactl list short sinks

and test it with:

    pw-play --target <sink-name> /path/to/meetings-notifier/assets/alert.wav

Run
---

    ./meetings_notifier.py

Use `-v` for INFO logging or `--debug` for DEBUG logging on the
console. No matter the options, DEBUG logging always goes to
`~/.local/state/meetings-notifier/meetings-notifier.log`.
Use `--test` to inject a demo event starting
in 61 seconds to see the dialog and the alert in action.

Alert sound
-----------

The alert sound in this repo was recorded by AlphaDarkWolf and downloaded
from [freesound.org](https://freesound.org/people/AlphaDarkWolf/sounds/591109/)
under CC0 licence, thank you!
