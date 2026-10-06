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
        # opened by start() once everything is set up, so the worker cannot
        # report itself finished before start() has returned
        self._gate = threading.Event()
        self.started = False
        self.sent = 0

    # -- lifecycle -----------------------------------------------------
    def start(self):
        """Start scrolling in the background."""
        if self.started:
            return self
        self.started = True
        self._thread = threading.Thread(
            target=self._run,
            name='tealc-scroll-' + self.target,
            daemon=True,
        )
        self._thread.start()
        self._gate.set()
        return self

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
        self._gate.wait()
        settings = self.settings
        # A single steady interval between lines. Burst/pause are only applied
        # when scroll_delay is 0, so that setting scroll_delay gives an even
        # rate rather than a trickle punctuated by long pauses.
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

                if delay:
                    if self._sleep(delay):
                        break
                elif pause and (index + 1) % burst == 0:
                    if index + 1 < len(self.lines) and self._sleep(pause):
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
        # This goes to the underlying Sopel, not the SopelWrapper the command
        # received, so no output prefix gets prepended: art must not be
        # decorated with the bot's name. Lines already fit the wire budget:
        # the converter split anything longer at conversion time.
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
        """The scroller for ``target``, if any. Does not take the lock."""
        return self._active.get(str(target))

    def release(self, target):
        """Drop a finished scroller so it stops counting as busy."""
        scroller = self.active(target)
        if scroller is not None and not scroller.running:
            with self._lock:
                if self._active.get(str(target)) is scroller:
                    del self._active[str(target)]

    def is_busy(self, target):
        scroller = self.active(target)
        return bool(scroller and scroller.running)

    def count(self):
        """How many scrollers are currently running."""
        with self._lock:
            return sum(1 for s in self._active.values() if s.running)

    def start(self, target, lines, label=''):
        """Start scrolling ``lines`` to ``target``.

        :return: the :class:`Scroller`, or ``None`` if the limit is reached
        """
        target = str(target)
        limit = max(1, int(self.settings.max_concurrent_scrollers))
        scroller = Scroller(self.bot, target, lines, self.settings, label)
        with self._lock:
            running = sum(
                1 for s in self._active.values() if s.running
            )
            if running >= limit and self.is_busy(target):
                return None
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