#!/usr/bin/python3
"""kiosk-input-watch (role kiosk, work package #466): the time of the last input on the rack display, for kiosk-check.

The display is touch-enabled, and a tap can open a tab or a menu that hides the playlist with nothing to close it.
This service reads the input devices (group input, nothing else) and sets the modification time of one file to the
time of the last event, at most every few seconds. kiosk-check restarts the browser KIOSK_TOUCH_RESET_SECONDS after
that. It reads no event's content and keeps nothing. Devices that come and go are picked up on the next scan.

Environment: KIOSK_INPUT_GLOB (default /dev/input/event*), KIOSK_INPUT_STAMP (the file),
KIOSK_INPUT_RESCAN (seconds between scans, default 30).
"""
import glob
import os
import selectors
import time

PATTERN = os.environ.get("KIOSK_INPUT_GLOB", "/dev/input/event*")
STAMP = os.environ.get("KIOSK_INPUT_STAMP", "/run/kiosk-input/last")
RESCAN = float(os.environ.get("KIOSK_INPUT_RESCAN", "30"))
COALESCE = 5.0  # seconds: one write for a burst of events


def main():
    watched = selectors.DefaultSelector()
    paths = {}
    last_scan, last_stamp = 0.0, 0.0
    while True:
        if time.monotonic() - last_scan >= RESCAN:
            last_scan = time.monotonic()
            for path in sorted(set(glob.glob(PATTERN)) - set(paths.values())):
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                except OSError:
                    continue
                paths[fd] = path
                watched.register(fd, selectors.EVENT_READ)
        for key, _ in watched.select(timeout=RESCAN):
            try:
                data = os.read(key.fd, 4096)
            except BlockingIOError:
                continue
            except OSError:
                data = b""
            if not data:  # unplugged
                watched.unregister(key.fd)
                os.close(key.fd)
                del paths[key.fd]
                continue
            if time.monotonic() - last_stamp >= COALESCE:
                last_stamp = time.monotonic()
                with open(STAMP + ".tmp", "w"):
                    pass
                os.replace(STAMP + ".tmp", STAMP)


if __name__ == "__main__":
    main()
