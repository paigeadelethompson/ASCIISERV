"""Scrolling art playback.

A :class:`Scroller` owns one thread that walks a list of prepared lines and
sends them to a target with the configured delay/pacing. It is deliberately
dumb: everything about pacing comes from the config section, so tweaking
``scroll_delay`` / ``scroll_lines`` / ``scroll_pause`` changes the feel without
touching code.
"""

from __future__ import annotations

import logging
import threading
import time

LOGGER = logging.getLogger('tealc.player')


class Scroller:
    """Streams prepared lines to one target, honouring a stop flag."""

    def __init__(self, bot, target, lines, settings, label='', notice=None):
        self.bot = bot
        self.target = str(target)
        self.lines = list(lines)
        self.settings = settings
        self.label = label
        self.notice = notice
        self._stop = threading.Event()
        self._thread = None
        self._done = threading.Event()
        self.started = False
        self.sent = 0

    # -- lifecycle -----------------------------------------------------
    def start(self):
        """Start scrolling in the background."""
        if self.started:
            return
        self.started = True
        self._thread = threading.Thread(
            target=self._run,
            name='tealc-scroll-' + self.target,
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout=2.0):
        """Ask the scroller to stop and wait briefly for it to notice."""
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout)
        self._done.set()

    @property
    def running(self):
        return self.started and not self._done.is_set()

    def wait(self, timeout=None):
        """Block until playback finishes (mostly for tests)."""
        return self._done.wait(timeout)

    # -- work ----------------------------------------------------------
    def _run(self):
        settings = self.settings
        delay = max(0.0, float(settings.scroll_delay))
        burst = max(1, int(settings.scroll_lines))
        pause = max(0.0, float(settings.scroll_pause))
        use_ctcp = bool(settings.use_ctcp)

        try:
            for index, line in enumerate(self.lines):
                if self._stop.is_set():
                    break
                self._send(line, use_ctcp)
                self.sent += 1

                if (index + 1) % burst == 0 and index + 1 < len(self.lines):
                    if self._sleep(pause):
                        break
                elif delay and self._sleep(delay):
                    break
        except Exception:
            LOGGER.exception('failed while scrolling to %s', self.target)
            self.notice = 'failed while scrolling'
        finally:
            if self.notice:
                try:
                    self._notice(self.notice)
                except Exception:
                    LOGGER.exception('could not send playback notice')
            self._done.set()

    def _sleep(self, seconds):
        """Sleep, returning ``True`` if a stop was requested while waiting."""
        if seconds <= 0:
            return self._stop.is_set()
        return self._stop.wait(seconds)

    def _send(self, line, use_ctcp):
        # bot.write() goes straight to the backend, skipping Sopel's output
        # prefix: art must not be decorated with the bot's name.
        if use_ctcp:
            self.bot.action('\x01ACTION ' + line + '\x01', self.target)
        else:
            self.bot.write(('PRIVMSG', self.target), line)

    def _notice(self, text):
        """Send a plain text notice to the target's channel."""
        self.bot.write(('PRIVMSG', self.target), text)


class ScrollManager:
    """Keeps track of which targets are currently scrolling."""

    def __init__(self, bot, settings):
        self.bot = bot
        self.settings = settings
        self._lock = threading.Lock()
        self._active = {}

    def active(self, target):
        with self._lock:
            return self._active.get(str(target))

    def is_busy(self, target):
        scroller = self.active(target)
        return bool(scroller and scroller.running)

    def count(self):
        with self._lock:
            return sum(1 for s in self._active.values() if s.running)

    def start(self, target, lines, label='', announce=True):
        """Start scrolling ``lines`` to ``target``.

        :return: the :class:`Scroller`, or ``None`` if the limit is reached
        """
        target = str(target)
        limit = max(1, int(self.settings.max_concurrent_scrollers))
        with self._lock:
            if self.count() >= limit and self.is_busy(target):
                return None
            scroller = Scroller(self.bot, target, lines, self.settings, label)
            self._active[target] = scroller
        scroller.start()
        return scroller

    def stop(self, target):
        """Stop the scroller for ``target``.

        :return: ``True`` if something was stopped
        """
        target = str(target)
        with self._lock:
            scroller = self._active.pop(target, None)
        if scroller is None:
            return False
        scroller.stop()
        return True

    def stop_all(self):
        with self._lock:
            scrollers = list(self._active.values())
            self._active.clear()
        for scroller in scrollers:
            scroller.stop()
        return len(scrollers)


def wait_for(predicate, timeout=5.0, interval=0.05):
    """Poll ``predicate`` until it is true or ``timeout`` expires.

    Used in tests and in the recorder teardown to avoid fixed sleeps.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())