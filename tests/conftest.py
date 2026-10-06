"""Shared pytest fixtures for the tealc test suite."""

import os

import pytest

CONFIG = """
[core]
nick = tealc
owner = tester
enable = coretasks
prefix = \\.

[tealc]
art_directory = {art_dir}
recordings_directory = {recordings_dir}
encoding = utf-8
fallback_encodings =
    cp437
scroll_delay = 0.0
scroll_lines = 1000
scroll_pause = 0.0
scroll_pause = 0.0
announce_playback = true
"""


@pytest.fixture
def art_dir(tmp_path):
    """A tiny art library with a handful of files."""
    root = tmp_path / 'arts'
    (root / 'rip').mkdir(parents=True)
    (root / 'ans' / 'fire').mkdir(parents=True)

    (root / 'hello.txt').write_text('hello\nscroll\n', encoding='utf-8')
    (root / 'rip' / 'nina.txt').write_text(
        ' __\n(  )\n(__)\n', encoding='utf-8')
    (root / 'ans' / 'fire' / 'flame.ans').write_bytes(
        b'\x1b[1;31mF\x1b[0m\n'
        b'\x1b[1;33mA\x1b[0m\n'
        b'\x1b[1;32mM\x1b[0m\n'
        b'\x1b[1;34mE\x1b[0m\n'
    )
    (root / 'notart.html').write_text('<html></html>', encoding='utf-8')
    return str(root)


@pytest.fixture
def recordings_dir(tmp_path):
    path = tmp_path / 'recordings'
    path.mkdir()
    return str(path)


@pytest.fixture
def settings(configfactory, art_dir, recordings_dir):
    return configfactory(
        'tealc.cfg',
        CONFIG.format(art_dir=art_dir, recordings_dir=recordings_dir),
    )


@pytest.fixture
def mockbot(botfactory, settings):
    return botfactory(settings)


@pytest.fixture
def loaded(botfactory, settings):
    """A bot with the tealc plugin set up and its index built."""
    bot = botfactory(settings).preloaded(settings, ['tealc'])
    thread = bot.memory['tealc']['index_thread']
    thread.join(timeout=10)
    assert not thread.is_alive(), 'index build did not finish'
    return bot


def sent_lines(bot):
    """Decode the raw lines the bot has sent."""
    return [
        raw.decode('utf-8', errors='replace').rstrip('\r\n')
        for raw in bot.backend.message_sent
    ]


def privmsgs(bot, target=None):
    """Extract PRIVMSG text, optionally filtered by target."""
    out = []
    for line in sent_lines(bot):
        if not line.startswith('PRIVMSG '):
            continue
        _, rest = line.split(' ', 1)
        dest, _, text = rest.partition(' :')
        if target and dest != target:
            continue
        out.append(text)
    return out


@pytest.fixture
def out(loaded):
    return privmsgs(loaded)


def build_config(configfactory, tmp_path, **overrides):
    """Build a config whose tealc section is tweaked by keyword arguments."""
    art = overrides.pop('art_directory', str(tmp_path / 'arts'))
    recs = overrides.pop('recordings_directory', str(tmp_path / 'recordings'))
    os.makedirs(art, exist_ok=True)
    os.makedirs(recs, exist_ok=True)

    lines = ['[core]', 'nick = tealc', 'owner = tester', 'prefix = \\.', '']
    lines += ['[tealc]', f'art_directory = {art}',
              f'recordings_directory = {recs}']
    for key, value in overrides.items():
        lines.append(f'{key} = {value}')
    return configfactory('tealc.cfg', '\n'.join(lines) + '\n')