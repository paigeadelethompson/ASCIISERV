"""Tests for the scroller and its manager."""

import threading
import time

import pytest

from tealc import library
from tealc.player import ScrollManager, Scroller, wait_for


class FakeSettings:
    scroll_delay = 0.0
    scroll_lines = 2
    scroll_pause = 0.0
    use_ctcp = False
    max_concurrent_scrollers = 1


class FakeBot:
    """Records writes the way the real backend would."""

    def __init__(self):
        self.lines = []
        self.actions = []
        self._lock = threading.Lock()

    def write(self, args, text=None):
        with self._lock:
            if text is not None:
                self.lines.append((' '.join(args), text))
            else:
                self.lines.append((' '.join(args), None))

    def action(self, text, dest):
        with self._lock:
            self.actions.append((text, dest))

    def texts(self):
        return [text for _, text in self.lines if text is not None]


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def settings():
    return FakeSettings()


def make(bot, settings, lines, target='#chan'):
    return Scroller(bot, target, lines, settings)


def test_scroller_sends_every_line(bot, settings):
    scroller = make(bot, settings, ['one', 'two', 'three'])
    scroller.start()
    assert scroller.wait(5)
    assert bot.texts() == ['one', 'two', 'three']


def test_scroller_targets_privmsg_to_channel(bot, settings):
    make(bot, settings, ['hi']).start().wait(5)
    assert bot.lines == [('PRIVMSG #chan', 'hi')]


def test_scroller_counts_lines_sent(bot, settings):
    scroller = make(bot, settings, ['a', 'b'])
    scroller.start()
    scroller.wait(5)
    assert scroller.sent == 2


def test_scroller_sends_ctcp_when_configured(bot, settings):
    settings.use_ctcp = True
    scroller = make(bot, settings, ['waves'])
    scroller.start()
    scroller.wait(5)
    assert bot.actions == [('\x01ACTION waves\x01', '#chan')]
    assert bot.texts() == []


def test_stop_halts_playback_early(bot, settings):
    settings.scroll_delay = 0.05
    lines = [f'line{i}' for i in range(200)]
    scroller = make(bot, settings, lines)
    scroller.start()
    assert wait_for(lambda: scroller.sent > 0, timeout=2)
    scroller.stop()
    assert scroller.sent < len(lines)
    assert not scroller.running


def test_stop_is_idempotent(bot, settings):
    scroller = make(bot, settings, ['a'])
    scroller.start()
    scroller.wait(5)
    scroller.stop()
    scroller.stop()


def test_running_reflects_state(bot, settings):
    scroller = make(bot, settings, ['a'])
    assert not scroller.running
    scroller.start()
    assert scroller.wait(5)
    assert not scroller.running


def test_start_twice_is_a_noop(bot, settings):
    scroller = make(bot, settings, ['a'])
    scroller.start()
    scroller.start()
    assert scroller.wait(5)
    assert bot.texts() == ['a']


def test_pause_happens_every_burst_lines(bot, settings):
    # burst/pause pacing applies when scroll_delay is 0 (documented design)
    slept = []
    settings.scroll_delay = 0.0
    settings.scroll_lines = 2
    settings.scroll_pause = 0.01

    real_wait = Scroller._sleep

    def counting_sleep(self, seconds):
        slept.append(seconds)
        return real_wait(self, 0)

    Scroller._sleep = counting_sleep
    try:
        make(bot, settings, ['1', '2', '3', '4']).start().wait(5)
    finally:
        Scroller._sleep = real_wait

    assert 0.01 in slept  # the configured pause was used at the burst edge


def test_manager_starts_and_tracks(bot, settings):
    manager = ScrollManager(bot, settings)
    manager.start('#chan', ['a'])
    assert manager.is_busy('#chan')
    assert wait_for(lambda: not manager.is_busy('#chan'), timeout=5)


def test_manager_stop_returns_true_when_active(bot, settings):
    settings.scroll_delay = 0.05
    manager = ScrollManager(bot, settings)
    manager.start('#chan', [str(i) for i in range(200)])
    assert wait_for(lambda: manager.is_busy('#chan'), timeout=2)
    assert manager.stop('#chan') is True
    assert not manager.is_busy('#chan')


def test_manager_stop_returns_false_when_idle(bot, settings):
    assert ScrollManager(bot, settings).stop('#chan') is False


def test_manager_blocks_second_scroller_per_channel(bot, settings):
    settings.scroll_delay = 0.05
    manager = ScrollManager(bot, settings)
    first = manager.start('#chan', [str(i) for i in range(200)])
    assert first is not None
    # same target already busy -> rejected
    assert manager.start('#chan', ['x']) is None
    manager.stop('#chan')


def test_manager_allows_distinct_channels(bot, settings):
    settings.max_concurrent_scrollers = 2
    manager = ScrollManager(bot, settings)
    assert manager.start('#a', ['x']) is not None
    assert manager.start('#b', ['y']) is not None
    manager.stop_all()


def test_manager_stop_all(bot, settings):
    settings.max_concurrent_scrollers = 3
    manager = ScrollManager(bot, settings)
    manager.start('#a', ['x'])
    manager.start('#b', ['y'])
    assert manager.stop_all() == 2
    assert manager.count() == 0


def test_wait_for_returns_true_when_predicate_holds():
    assert wait_for(lambda: True, timeout=0.1)


def test_wait_for_times_out():
    started = time.time()
    assert not wait_for(lambda: False, timeout=0.2, interval=0.05)
    assert time.time() - started >= 0.15