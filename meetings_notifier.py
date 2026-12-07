#!/usr/bin/env python3
"""Notify about upcoming Google Calendar meetings.

Fetches events via the `gws` CLI every ~10 minutes, shows a dialog on all
workspaces one minute before an event starts, and plays an alert sound on
external speakers when the event starts, unless the dialog was dismissed.
"""

import argparse
import configparser
import datetime
import json
import logging
import logging.handlers
import os
import shutil
import signal
import subprocess
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

APP_NAME = "meetings-notifier"
CONFIG_PATH = os.path.expanduser(f"~/.config/{APP_NAME}/config")
STATE_DIR = os.environ.get(
    "XDG_STATE_HOME", os.path.expanduser("~/.local/state")
)
LOG_PATH = os.path.join(STATE_DIR, APP_NAME, f"{APP_NAME}.log")
DEFAULT_SOUND_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "assets", "alert.wav"
)
POLL_SECONDS = 600
DIALOG_BEFORE_START = 60   # seconds before event start to show the dialog
LATE_ALERT_SECONDS = 600    # max event start age to still alert on startup
ALERT_GAP_SECONDS = 1      # gap between alert sound plays

DEFAULT_CONFIG = {
    "calendar": {"id": "jhutar@redhat.com"},
    "sound": {
        "sink": "alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__Speaker__sink",
        "volume": "0.3",
        "file": DEFAULT_SOUND_FILE,
        "plays": "3",
    },
}

log = logging.getLogger(APP_NAME)


REQUIRED_BINARIES = ("gws", "pactl", "pw-play")


def check_binaries():
    """Fail fast if any required external binary is not available."""
    missing = [b for b in REQUIRED_BINARIES if shutil.which(b) is None]
    if missing:
        raise SystemExit(
            "Missing required binaries: "
            + ", ".join(missing)
            + " (on Fedora: dnf install pipewire-utils gws)"
        )


def load_config():
    """Read config file, creating it with defaults if missing."""
    config = configparser.ConfigParser()
    if not os.path.exists(CONFIG_PATH):
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        config.read_dict(DEFAULT_CONFIG)
        with open(CONFIG_PATH, "w") as fd:
            config.write(fd)
        log.info(f"Created default config {CONFIG_PATH}")
    else:
        config.read(CONFIG_PATH)
    return config


class Event:
    """A calendar event we care about, plus its notification state."""

    def __init__(self, event_id, summary, start):
        self.id = event_id
        self.summary = summary
        self.start = start
        self.dismissed = False
        self.dialog_shown = False
        self.alert_started = False

    def __str__(self):
        return f"<{self.summary} ({self.start.isoformat()})>"

    def update(self, summary, start):
        """Refresh event data; moved event resets the dismissal."""
        self.summary = summary
        if self.start != start:
            self.start = start
            self.dismissed = False


class MeetingDialog(Gtk.Window):
    """Dialog shown on all workspaces with a Dismiss button."""

    def __init__(self, event, on_dismiss):
        super().__init__(title=f"Meeting: {event.summary}")
        self.set_default_size(350, 100)
        self.stick()
        self.set_keep_above(True)
        self.set_urgency_hint(True)
        self.set_skip_taskbar_hint(False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(15)
        label = Gtk.Label()
        label.set_markup(
            f"<b>{GLib.markup_escape_text(event.summary)}</b>\n"
            f"Starts at {event.start.astimezone().strftime('%H:%M')}"
        )
        box.pack_start(label, True, True, 0)

        button = Gtk.Button(label="Dismiss")
        button.connect("clicked", self.on_dismiss_clicked, event, on_dismiss)
        box.pack_start(button, False, False, 0)

        self.add(box)
        self.show_all()

    def on_dismiss_clicked(self, button, event, on_dismiss):
        """Handle the Dismiss button: stop caring about this meeting."""
        on_dismiss(event)
        self.close()


class Alert(threading.Thread):
    """Play the alert sound a configured number of times on external speakers."""

    def __init__(self, sink, volume, sound_file, plays):
        super().__init__(daemon=True)
        self._sink = sink
        self._volume = int(float(volume) * 100)
        self._sound_file = sound_file
        self._plays = plays
        self._stop = threading.Event()
        self._proc = None
        self._old_volume = None
        self._old_mute = None

    def run(self):
        """Play the alert, restoring sink volume and mute state afterwards."""
        try:
            self._prepare_sink()
            for _ in range(self._plays):
                if self._stop.is_set():
                    break
                self._play_once()
                self._stop.wait(ALERT_GAP_SECONDS)
        finally:
            self._restore_sink()

    def _run_pactl(self, *args):
        """Run a pactl command, returning its stdout."""
        result = subprocess.run(
            ["pactl", *args], capture_output=True, text=True, check=True
        )
        return result.stdout

    def _prepare_sink(self):
        """Unmute the sink and set the alert volume, remembering old state."""
        try:
            self._old_mute = "yes" in self._run_pactl("get-sink-mute", self._sink)
            volume_out = self._run_pactl("get-sink-volume", self._sink)
            self._old_volume = volume_out.split("%")[0].split()[-1]
            self._run_pactl("set-sink-mute", self._sink, "0")
            self._run_pactl("set-sink-volume", self._sink, f"{self._volume}%")
        except (subprocess.CalledProcessError, IndexError) as e:
            log.warning(f"Can not set up sink {self._sink}: {e}")

    def _restore_sink(self):
        """Restore sink volume and mute state saved by _prepare_sink."""
        if self._old_volume is None:
            return
        try:
            self._run_pactl("set-sink-volume", self._sink, f"{self._old_volume}%")
            self._run_pactl(
                "set-sink-mute", self._sink, "1" if self._old_mute else "0"
            )
        except subprocess.CalledProcessError as e:
            log.warning(f"Can not restore sink {self._sink}: {e}")

    def _play_once(self):
        """Play the sound file once on the configured sink."""
        try:
            self._proc = subprocess.Popen(
                ["pw-play", "--target", self._sink, self._sound_file]
            )
            self._proc.wait()
        except OSError as e:
            log.warning(f"Can not play alert sound: {e}")
        finally:
            self._proc = None

    def stop(self):
        """Stop the alert early (Dismiss clicked)."""
        self._stop.set()
        if self._proc is not None:
            self._proc.terminate()


class MeetingsNotifier:
    """Main application: fetch events, show dialogs, run alerts."""

    def __init__(self, config):
        self._cal_id = config["calendar"]["id"]
        self._sound = config["sound"]
        self.events = {}
        self._alerts = {}

    # Calendar

    def refresh(self):
        """Fetch events for the next hour via gws and update the event list."""
        try:
            items = self._fetch_events()
        except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError) as e:
            log.warning(f"Calendar fetch failed, will retry next cycle: {e}")
            return True
        wanted = {}
        for item in items:
            if self._wanted(item):
                wanted[item["id"]] = item
        for item in wanted.values():
            self._add_event(item)
        # Drop events we no longer care about: declined, cancelled, deleted
        # or simply gone from the calendar.
        for event_id in list(self.events):
            if event_id in wanted:
                continue
            self._forget_event(event_id, "declined, cancelled or gone")
        return True   # keep the GLib timer running

    def _forget_event(self, event_id, reason):
        """Drop a tracked event and stop its alert, if any."""
        event = self.events.pop(event_id)
        alert = self._alerts.pop(event_id, None)
        if alert is not None:
            alert.stop()
        log.info(f"Removed event {event} ({reason})")

    def _event_still_on_calendar(self, event):
        """Re-check a single event via gws to catch late deletions.

        Returns False only when the event is gone, cancelled or unwanted;
        on other errors (network, auth) assume it still exists so we
        never miss a real meeting.
        """
        params = {"calendarId": self._cal_id, "eventId": event.id}
        try:
            result = subprocess.run(
                [
                    "gws", "calendar", "events", "get",
                    "--params", json.dumps(params),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(result.stdout)
            return self._wanted(data)
        except subprocess.CalledProcessError as e:
            if "Not Found" in e.stderr:
                return False
            log.warning(f"Can not re-check {event}, assuming it exists: {e}")
            return True
        except (json.JSONDecodeError, OSError) as e:
            log.warning(f"Can not re-check {event}, assuming it exists: {e}")
            return True

    def _fetch_events(self):
        """Call gws to list events from now to one hour ahead."""
        now = datetime.datetime.now(datetime.timezone.utc)
        params = {
            "calendarId": self._cal_id,
            "singleEvents": True,
            "maxResults": 50,
            "timeMin": now.isoformat(),
            "timeMax": (now + datetime.timedelta(hours=1)).isoformat(),
        }
        items = []
        while True:
            log.info(f"Querying calendar {self._cal_id} via gws (timeMin={params['timeMin']}, timeMax={params['timeMax']})")
            log.debug(f"gws params: {params}")
            result = subprocess.run(
                ["gws", "calendar", "events", "list", "--params", json.dumps(params)],
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(result.stdout)
            items += data.get("items", [])
            if "nextPageToken" not in data:
                log.info(f"gws returned {len(items)} event(s)")
                return items
            log.info(f"gws page done, {len(items)} event(s) so far, fetching next page")
            params["pageToken"] = data["nextPageToken"]

    @staticmethod
    def _wanted(event):
        """Check event is confirmed, has exact start and we attend it."""
        if event.get("status") != "confirmed":
            return False
        if event.get("eventType") in ("workingLocation", "outOfOffice"):
            return False
        if "dateTime" not in event.get("start", {}):
            return False   # skip all-day events
        self_attendee = next(
            (a for a in event.get("attendees", []) if a.get("self")), None
        )
        if self_attendee is not None and self_attendee.get("responseStatus") == "declined":
            return False   # we rejected it, even if we created it
        created_by_me = event.get("creator", {}).get("self", False)
        accepted = (
            self_attendee is not None
            and self_attendee.get("responseStatus") == "accepted"
        )
        return created_by_me or accepted

    def _add_event(self, item):
        """Store a fetched event, or update an already known one."""
        start = datetime.datetime.fromisoformat(item["start"]["dateTime"])
        if item["id"] in self.events:
            self.events[item["id"]].update(item["summary"], start)
        else:
            self.events[item["id"]] = Event(item["id"], item["summary"], start)
            log.info(f"Loaded event {self.events[item['id']]}")

    # Dialogs and alerts

    def check(self):
        """Show dialogs for events starting soon and start alerts on time."""
        now = datetime.datetime.now(datetime.timezone.utc)
        for event in list(self.events.values()):
            if event.dismissed:
                continue
            until_start = (event.start - now).total_seconds()
            if 0 < until_start <= DIALOG_BEFORE_START and not event.dialog_shown:
                if not self._event_still_on_calendar(event):
                    self._forget_event(event.id, "deleted, declined or changed")
                    continue
                event.dialog_shown = True
                MeetingDialog(event, self.on_dismiss)
                log.info(f"Shown dialog for {event}")
            elif until_start <= 0 and not event.alert_started:
                # Event already started (e.g. app launched mid-meeting): alert
                # only if recent enough, otherwise ignore the event for good.
                if -until_start > LATE_ALERT_SECONDS:
                    event.alert_started = True
                    log.info(f"Ignoring {event}, started too long ago")
                    continue
                if not self._event_still_on_calendar(event):
                    self._forget_event(event.id, "deleted, declined or changed")
                    continue
                event.alert_started = True
                if not event.dialog_shown:
                    event.dialog_shown = True
                    MeetingDialog(event, self.on_dismiss)
                    log.info(f"Shown dialog for {event} (already started)")
                alert = Alert(
                    self._sound["sink"],
                    self._sound["volume"],
                    self._sound["file"],
                    int(self._sound["plays"]),
                )
                self._alerts[event.id] = alert
                alert.start()
                log.info(f"Started alert for {event}")
        return True   # keep the GLib timer running

    def inject_test_event(self):
        """Add a fake event starting in 61 seconds to demo dialogs and alerts."""
        start = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=61)
        event = Event("test-event", "TEST event (--test)", start)
        self.events[event.id] = event
        log.info(f"Injected test event {event}")

    def on_dismiss(self, event):
        """Stop caring about the meeting: mark dismissed and stop its alert."""
        event.dismissed = True
        alert = self._alerts.get(event.id)
        if alert is not None:
            alert.stop()
        log.info(f"Dismissed {event}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="log INFO and up to the console",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="log DEBUG and up to the console",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="inject a test event starting in 61 seconds",
    )
    args = parser.parse_args()

    # Always log DEBUG and up to a file, console verbosity depends on options.
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    log_format = "%(asctime)s %(levelname)s %(message)s"
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=2
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(log_format))
    console_handler = logging.StreamHandler()
    if args.debug:
        console_handler.setLevel(logging.DEBUG)
    elif args.verbose:
        console_handler.setLevel(logging.INFO)
    else:
        console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(logging.Formatter(log_format))
    logging.basicConfig(
        level=logging.DEBUG,
        handlers=[file_handler, console_handler],
    )
    log.info(f"Logging to file {LOG_PATH}")

    # Handle pressing Ctrl+C properly, ignored by default
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    check_binaries()

    app = MeetingsNotifier(load_config())
    app.refresh()
    if args.test:
        app.inject_test_event()
    GLib.timeout_add_seconds(POLL_SECONDS, app.refresh)
    GLib.timeout_add_seconds(1, app.check)
    Gtk.main()


if __name__ == "__main__":
    main()
