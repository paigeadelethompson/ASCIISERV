"""Recording channel traffic into a replayable art file.

Recording is deliberately simple: while a channel is being recorded, every
incoming PRIVMSG is appended to a file, and that file can then be replayed with
``.tealc play`` exactly like any other piece of art. Lines are stored raw
(ANSI codes intact) so the replay looks the same as it did live.
"""

from __future__ import annotations

import logging
import os
import threading
import time

LOGGER = logging.getLogger('sopel.tealc.recorder')


class Recorder:
    """Appends raw message lines for one channel to one file."""

    def __init__(self, target, path, nick, include_nick=True, max_bytes=0):
        self.target = str(target)
        self.path = path
        self.nick = str(nick)
        self.include_nick = include_nick
        self.max_bytes = max_bytes
        self.started = time.time()
        self.lines = 0
        self._lock = threading.Lock()
        self._handle = None

    def open(self):
        os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        self._handle = open(self.path, 'wb')
        return self

    def write(self, nick, text):
        """Append one message.

        :return: ``True`` if the line was written
        """
        with self._lock:
            if self._handle is None:
                return False
            if self.max_bytes and self._handle.tell() >= self.max_bytes:
                return False
            if self.include_nick:
                payload = f'\x02{nick}\x02 {text}'
            else:
                payload = text
            payload = payload.replace('\r', ' ').replace('\n', ' ')
            data = (payload + '\n').encode('utf-8', errors='replace')
            self._handle.write(data)
            self._handle.flush()
            self.lines += 1
            return True

    def close(self):
        with self._lock:
            if self._handle is not None:
                try:
                    self._handle.close()
                finally:
                    self._handle = None
        return self.path

    @property
    def duration(self):
        return time.time() - self.started

    @property
    def size(self):
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0


class RecorderManager:
    """Owns the active recorders, keyed by channel."""

    def __init__(self, bot, settings):
        self.bot = bot
        self.settings = settings
        self._lock = threading.Lock()
        self._recorders = {}

    def get(self, target):
        """The recorder for ``target``, or ``None``. Does not take the lock."""
        return self._recorders.get(str(target))

    def is_recording(self, target):
        return self.get(target) is not None

    def start(self, target, path, nick, include_nick=True, max_bytes=0):
        """Begin recording ``target`` into ``path``.

        :return: the :class:`Recorder`
        """
        target = str(target)
        recorder = Recorder(
            target, path, nick,
            include_nick=include_nick,
            max_bytes=max_bytes,
        ).open()
        with self._lock:
            existing = self._recorders.get(target)
            if existing is not None:
                recorder.close()
                raise RuntimeError(f'already recording in {target}')
            self._recorders[target] = recorder
        return recorder

    def stop(self, target):
        """Stop recording ``target``.

        :return: the finished :class:`Recorder`, or ``None``
        """
        target = str(target)
        with self._lock:
            recorder = self._recorders.pop(target, None)
        if recorder is None:
            return None
        recorder.close()
        return recorder

    def stop_all(self):
        with self._lock:
            recorders = list(self._recorders.values())
            self._recorders.clear()
        for recorder in recorders:
            recorder.close()
        return recorders

    def record_line(self, trigger):
        """Feed one incoming message to the recorder for its channel.

        Returns the recorder that consumed the line, or ``None``.
        """
        sender = trigger.sender
        if sender is None or sender.is_nick():
            return None
        recorder = self.get(sender)
        if recorder is None:
            return None
        if trigger.nick == self.bot.nick:
            # don't record our own art replays
            return None
        text = trigger.args[-1] if trigger.args else ''
        if not text:
            return None
        recorder.write(trigger.nick, text)
        return recorder