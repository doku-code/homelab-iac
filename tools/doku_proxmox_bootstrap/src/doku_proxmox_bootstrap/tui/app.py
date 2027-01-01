"""The provisioning terminal interface's loop: draw screens.render's lines, map each key to a model action (#1235).

handle() is the whole mapping, a pure function of (session, view, key), so the keys are tested without a terminal;
run() is the curses loop around it and nothing else. Keyboard only: 1-7 choose a screen at any time, Up/Down move,
PgUp/PgDn scroll, q quits. On the approval screen, before the confirmation, every printable key (digits included) is
part of the host name: Esc leaves it.
"""
import curses
import dataclasses
import datetime
import locale
import os
import sys
from pathlib import Path
from typing import Callable, Optional

from .. import Refused, deployment_input
from ..iso import write_private
from . import model, screens

ENTER = ("\n", "\r", curses.KEY_ENTER)
BACKSPACE = ("\b", "\x7f", curses.KEY_BACKSPACE)
ESC = "\x1b"
NO_INPUT = 100  # consecutive read errors after which the terminal is taken as gone


@dataclasses.dataclass(frozen=True)
class Environment:
    """What the loop needs from the machine: the clock, a fresh observation, the handoff, where the report goes."""
    clock: Callable[[], datetime.datetime]
    observe: Callable[[], dict]
    deliver: Callable[[model.Approved], object]
    report_path: Optional[Path] = None
    void: Optional[Callable[[], object]] = None  # called whenever a confirmation is voided: clears the handoff
    handed_note: str = ""  # what follows a handoff here (the stick: q restarts into the installation; #1236 finding 4),
    # drawn on every screen while the handoff is in force (#1236 review 2, finding 4)


def cancelled(session):
    """The confirmation withdrawn; handle() then calls env.void, which clears the handoff, and drops the banner."""
    return dataclasses.replace(session, confirmed=None, confirmed_at="",
                               message="Cancelled: no confirmation and no handoff; nothing will be installed.")


def cursor_limit(session, screen):
    if screen == 1:
        return len(session.seen["storage"])
    if screen == 3:
        return len(session.seen["network"])
    if screen == 4 and session.derived:
        return len(session.derived["disks"])
    return 0


def parsed_request(text):
    """'field value' → (field, value) for a field the model knows (the longest that matches), or None."""
    for field in sorted(model.CONTROLLER_FIELDS, key=len, reverse=True):
        if text.startswith(field + " ") and text[len(field) + 1:].strip():
            return field, text[len(field) + 1:].strip()
    return None


def handle(session, view, key, env, rows=screens.MIN_ROWS, cols=screens.MIN_COLS):
    """(session, view, quit) after one key. Below the minimum size nothing is shown, so every key but q is ignored;
    while a handoff is in force there, q is ignored too (it would restart into the installation unseen) and x still
    cancels (#1236 review 3, finding 7). Whenever a confirmation is voided, env.void clears what an earlier handoff
    wrote."""
    if rows < screens.MIN_ROWS or cols < screens.MIN_COLS:
        if session.confirmed and session.handed_banner:
            if key == "x":
                after = cancelled(session)
                if env.void:
                    env.void()
                return dataclasses.replace(after, handed_banner=""), view, False
            return session, view, False
        return session, view, key == "q"
    after, view, done = step(session, view, key, env, rows, cols)
    if session.confirmed and not after.confirmed:
        if env.void:
            env.void()
        after = dataclasses.replace(after, handed_banner="")
    return after, view, done


def step(session, view, key, env, rows, cols=screens.MIN_COLS):
    now = env.clock
    if view.prompting:
        if key in ENTER:
            found = parsed_request(view.prompt)
            session = model.request(session, *found) if found else dataclasses.replace(
                session, message=f"Write a field and its value; fields: {', '.join(model.CONTROLLER_FIELDS)}.")
            return session, dataclasses.replace(view, prompting=False, prompt=""), False
        if key == ESC:
            return session, dataclasses.replace(view, prompting=False, prompt=""), False
        if key in BACKSPACE:
            return session, dataclasses.replace(view, prompt=view.prompt[:-1]), False
        if isinstance(key, str) and key.isprintable() and len(view.prompt) < 60:
            return session, dataclasses.replace(view, prompt=view.prompt + key), False
        return session, view, False
    if key == "x" and session.confirmed and session.handed_banner:  # on every screen while a handoff is in force
        return cancelled(session), view, False
    if view.screen == 7 and not session.confirmed:
        if key == ESC:
            return session, dataclasses.replace(view, screen=6, typing=""), False
        if key in ENTER:
            confirmed = model.confirm(session, view.typing, now())
            return confirmed, dataclasses.replace(view, typing=""), False
        if key in BACKSPACE:
            return session, dataclasses.replace(view, typing=view.typing[:-1]), False
        if isinstance(key, str) and key.isprintable():  # digits too: a host name has them (Esc leaves the screen)
            if len(view.typing) < 63:
                return session, dataclasses.replace(view, typing=view.typing + key), False
            return session, view, False
    if view.screen == 7 and session.confirmed:
        if key == "h":
            try:
                target = model.handoff(session, env.observe(), now(), env.deliver)
                return dataclasses.replace(session, message=f"Handed off: {target}.",
                                           handed_banner=env.handed_note), view, False
            except Refused as refusal:
                return model.refused_handoff(session, refusal), view, False
        if key == "x":  # the confirmation and, through env.void, its handoff withdrawn
            return cancelled(session), view, False
        if key == ESC:
            return session, dataclasses.replace(view, screen=6), False
    if isinstance(key, str) and key in "1234567" and len(key) == 1:
        return session, screens.View(screen=int(key)), False
    if key == "q":
        return session, view, True
    if key in (curses.KEY_UP, curses.KEY_DOWN):
        limit = cursor_limit(session, view.screen)
        step = -1 if key == curses.KEY_UP else 1
        return session, dataclasses.replace(view, cursor=max(0, min(view.cursor + step, limit - 1)), follow=True), False
    if key in (curses.KEY_NPAGE, curses.KEY_PPAGE):  # from the line shown, then freely (review 5565, M5)
        step = rows - 10 if key == curses.KEY_NPAGE else -(rows - 10)
        shown = screens.layout(session, view, rows, cols)[2]
        return session, dataclasses.replace(view, scroll=max(0, shown + step), follow=False), False
    if key in ENTER and view.screen in (1, 4):
        return session, dataclasses.replace(view, details=not view.details), False
    if key == "r" and view.screen == 1:
        try:
            return model.reobserve(session, env.observe(), now()), view, False
        except Refused as refusal:
            return dataclasses.replace(session, message=str(refusal).replace("\n", " ")), view, False
    if key == "c" and view.screen in (2, 3, 4):
        return session, dataclasses.replace(view, prompting=True, prompt=""), False
    if view.screen == 4 and session.derived and session.derived["disks"] and key in (" ", "k"):
        disk = session.derived["disks"][min(view.cursor, len(session.derived["disks"]) - 1)]
        value = deployment_input.pin(disk)[1]
        action = model.select_target if key == " " else model.keep_out
        return action(session, value, now()), view, False
    if view.screen == 4 and key == "a":
        return model.acknowledge(session, now()), view, False
    if view.screen == 4 and key == "u":
        return model.undo(session, now()), view, False
    if view.screen == 3 and key == " ":
        if not session.seen["network"]:
            return dataclasses.replace(session, message="No card was observed."), view, False
        card = session.seen["network"][min(view.cursor, len(session.seen["network"]) - 1)]
        if not card["mac_permanent"]:
            return dataclasses.replace(session, message="That card's permanent MAC is unknown: never the management card."), view, False
        return model.select_card(session, card["mac_permanent"], now()), view, False
    if view.screen == 6 and key == "w":
        if env.report_path is None:
            return dataclasses.replace(session, message="No report path was given (--out)."), view, False
        try:
            write_private(Path(env.report_path), model.report(session).encode())
        except OSError as error:
            return dataclasses.replace(session, message=f"The session report could not be written "
                                                        f"({error.strerror or error.__class__.__name__})."), view, False
        return dataclasses.replace(session, message=f"Session report written: {env.report_path}."), view, False
    return session, view, False


def draw(stdscr, lines):
    rows, cols = stdscr.getmaxyx()
    stdscr.erase()
    for y, line in enumerate(lines[:rows]):
        try:  # the last cell of the last line cannot be written without scrolling
            stdscr.addstr(y, 0, line[:cols - 1] if y == rows - 1 else line[:cols])
        except curses.error:
            pass
    stdscr.refresh()


def run(stdscr, session, env, on_frame=None):
    """The loop: draw, read a key, apply it. Returns the last session when the operator quits."""
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    stdscr.keypad(True)
    view, errors = screens.View(), 0
    while True:
        rows, cols = stdscr.getmaxyx()
        lines = screens.render(session, view, rows, cols)
        draw(stdscr, lines)
        if on_frame:
            on_frame(view, lines)
        try:
            key = stdscr.get_wch()
            errors = 0
        except curses.error:
            errors += 1  # a terminal that has gone gives nothing but errors: stop instead of spinning
            if errors >= NO_INPUT:
                raise Refused("the terminal gives no more input") from None
            continue
        if key == curses.KEY_RESIZE:
            continue
        session, view, done = handle(session, view, key, env, rows, cols)
        if done:
            return session


def main(session, env, on_frame=None, stdin=None, stdout=None):
    """The terminal's set-up around run(): a person at a terminal (standard input and output both terminals, so keys
    cannot be piped in; #1235 review 1, finding 7), the locale for printable characters, a short Esc delay."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    if not (stdin.isatty() and stdout.isatty()):
        raise Refused("the console needs a terminal: standard input and output are not both one")
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        raise Refused("the terminal's locale is not installed: set LANG to one that is (C.UTF-8)") from None
    os.environ.setdefault("ESCDELAY", "25")
    return curses.wrapper(run, session, env, on_frame)
