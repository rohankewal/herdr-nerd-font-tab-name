"""The long-running watcher.

herdr startup hooks are one-shot, so this process is spawned detached and
supervises itself: it exits when the herdr server goes away, and refuses to
start a second copy for the same session.
"""

import select
import signal
import socket
import time

from .client import Client, EventStream, HerdrError

# Everything that can change what a tab is running, or which pane speaks for it.
EVENTS = (
    "tab.created",
    "tab.closed",
    "tab.renamed",
    "tab.moved",
    "tab.focused",
    "pane.created",
    "pane.closed",
    "pane.updated",
    "pane.focused",
    "pane.moved",
    "pane.exited",
    "pane.agent_detected",
    "layout.updated",
)

# Events arrive in bursts (a new tab emits four); wait this long for the burst
# to finish before doing a pass.
DEBOUNCE_SECONDS = 0.15


def connect_events(path=None, attempts=10, delay=0.5, timeout=1.0):
    """Open the event stream, retrying so a race with server startup survives."""
    last = None
    for attempt in range(attempts):
        try:
            return EventStream(path, timeout=timeout)
        except OSError as exc:
            last = exc
            if attempt + 1 < attempts:
                time.sleep(delay)
    raise last


class Watcher:
    def __init__(self, renamer_factory, socket_path=None, poll_interval=2.0, log=None):
        self.renamer_factory = renamer_factory
        self.socket_path = socket_path
        self.poll_interval = max(0.0, poll_interval)
        self.log = log or (lambda *_: None)
        self.running = True

    def stop(self, *_):
        self.running = False

    def install_signal_handlers(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            try:
                signal.signal(sig, self.stop)
            except (ValueError, OSError):
                pass

    def run(self):
        """Subscribe, then refresh on events and on the polling safety net."""
        events = connect_events(self.socket_path)
        renamer = self.renamer_factory(Client(self.socket_path))
        try:
            events.subscribe(EVENTS)
        except HerdrError as exc:
            self.log("subscribe failed: {}".format(exc))
            events.close()
            return 1

        self.log("watching {}".format(events.path))
        # The subscription replays current state as synthetic events, but do a
        # pass up front so labels are right even if that ever changes.
        self._refresh(renamer)
        last_pass = time.time()
        due = None

        while self.running:
            now = time.time()
            timeouts = [1.0]
            if due is not None:
                timeouts.append(max(0.0, due - now))
            if self.poll_interval:
                timeouts.append(max(0.0, last_pass + self.poll_interval - now))
            readable, _, _ = select.select([events.sock], [], [], min(timeouts))

            if readable:
                if not self._drain(events):
                    self.log("herdr closed the event stream; exiting")
                    break
                due = time.time() + DEBOUNCE_SECONDS

            now = time.time()
            if due is not None and now >= due:
                due = None
                self._refresh(renamer)
                last_pass = now
            elif self.poll_interval and now - last_pass >= self.poll_interval:
                self._refresh(renamer)
                last_pass = now

        events.close()
        return 0

    def _drain(self, events):
        """Read the pending events. False means the server hung up."""
        while True:
            try:
                message = events.read_message()
            except socket.timeout:
                return True
            except (OSError, ValueError):
                return False
            if message is None:
                return False
            if not events.has_buffered():
                return True

    def _refresh(self, renamer):
        try:
            for tab_id, label in renamer.refresh():
                self.log("renamed {} -> {}".format(tab_id, label))
        except HerdrError as exc:
            self.log("refresh failed: {}".format(exc))
        except OSError as exc:
            self.log("connection lost: {}".format(exc))
            self.running = False
        except Exception as exc:  # never let one bad pass kill the watcher
            self.log("unexpected error: {!r}".format(exc))
