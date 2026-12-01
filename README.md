Meetings notifier
=================

Shows a dialog on all desktops/workspaces one minute before a Google
Calendar meeting starts. If not dismissed, plays an alert sound on
external speakers when the meeting starts (5 times, stops early on
Dismiss).

Only events from the configured calendar where you are an accepted
attendee or the creator are considered.

System requirements (Fedora)
--------------------

    dnf install python3-gobject pipewire-utils gws

* `pactl` and `pw-play` come from `pipewire-utils`
* `gws` is the Google Workspace CLI (https://github.com/jhutar/google-workspace-cli),
  log in once with `gws auth login`

Configuration
-------------

On first run a default config is created in
`~/.config/meetings-notifier/config`:

    [calendar]
    id = jhutar@redhat.com

    [sound]
    sink = alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__Speaker__sink
    volume = 0.3
    file = /home/<user>/<where_is_your_checkout>/meetings-notifier/assets/alert.wav
    plays = 3

Find your external speakers sink name with:

    pactl list short sinks

Run
---

    ./meetings_notifier.py

Use `-v` for debug logging.

Alert sound
-----------

Great alert sound in this repo was recorded by AlphaDarkWolf and downloaded from
[freesound.org](https://freesound.org/people/AlphaDarkWolf/sounds/591109/), thank you!
