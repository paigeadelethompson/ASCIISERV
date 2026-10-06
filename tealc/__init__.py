"""Tealc — a Sopel bot that searches, plays, and records ASCII/ANSI art.

Commands (all under the configured ``command_name``, default ``tealc``)::

    .tealc search <terms>      search the art library
    .tealc play <name>         scroll art into the channel
    .tealc random [terms]      play something at random
    .tealc record <name>       start recording this channel into a new file
    .tealc stop                stop recording and/or scrolling
    .tealc info <name>         show details about one file
    .tealc list                count the library
    .tealc reload              rescan the art directories

Everything the bot says is prefixed with the configured character name, and
all timing/permission behaviour is configurable in ``tealc.cfg``.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from sopel import plugin

from . import library
from .config import TealcSection
from .player import ScrollManager
from .recorder import RecorderManager

LOGGER = logging.getLogger('tealc')

__version__ = '0.1.0'

#: privilege names understood by ``min_privilege_play`` / ``_record``
PRIVILEGES = {
    'none': 0,
    'voice': plugin.VOICE,
    'halfop': plugin.HALFOP,
    'op': plugin.OP,
}


def setup(bot):
    """Set up the plugin: config section, index, scroller, recorder."""
    bot.settings.define_section('tealc', TealcSection)
    settings = bot.settings.tealc

    state = bot.memory.setdefault('tealc', {})
    index = library.ArtIndex(
        settings.file_extensions,
        max_file_size=settings.max_file_size,
    )
    index.add_root(settings.art_directory)
    if settings.recordings_directory:
        index.add_root(settings.recordings_directory)

    state['index'] = index
    state['scroller'] = ScrollManager(bot, settings)
    state['recorder'] = RecorderManager(bot, settings)
    state['last_search'] = {}
    state['indexed'] = 0

    # Indexing 12k files takes a moment; do it off the startup path.
    thread = threading.Thread(
        target=_reindex,
        args=(bot,),
        name='tealc-index',
        daemon=True,
    )
    thread.start()
    state['index_thread'] = thread


def shutdown(bot):
    """Stop all playback and recording on shutdown."""
    state = bot.memory.get('tealc')
    if not state:
        return
    scroller = state.get('scroller')
    if scroller is not None:
        scroller.stop_all()
    recorder = state.get('recorder')
    if recorder is not None:
        for rec in recorder.stop_all():
            LOGGER.info('closed recording %s (%d lines)', rec.path, rec.lines)


def _reindex(bot):
    state = bot.memory.get('tealc')
    if not state:
        return
    index = state['index']
    started = time.time()
    count = index.rebuild()
    state['indexed'] = count
    LOGGER.info(
        'indexed %d files from %d roots in %.2fs',
        count, len(index.roots), time.time() - started,
    )


# ---------------------------------------------------------------- helpers
def _state(bot):
    return bot.memory.setdefault('tealc', {})


def _settings(bot):
    return bot.settings.tealc


def _prefix(bot):
    """The configured reply prefix, with {name}/{title} filled in."""
    settings = _settings(bot)
    template = getattr(settings, 'reply_prefix', '{name}: ')
    if not template:
        return ''
    return template.format(
        name=settings.character_name,
        title=settings.character_title,
    )


def _say(bot, message):
    """Send a prefixed, non-art reply through the current destination."""
    bot.say(_prefix(bot) + message)


def _require_privilege(bot, trigger, level_name):
    """Return an error string if the sender lacks the required privilege."""
    level = PRIVILEGES.get((level_name or 'none').lower(), 0)
    if not level:
        return None
    if trigger.is_privmsg:
        return None
    channel = bot.channels.get(trigger.sender)
    if channel is None:
        return None
    if channel.has_privilege(trigger.nick, level):
        return None
    return (
        f'{_prefix(bot)}you need {level_name} to do that'
    )


def _find(bot, name):
    """Look up one art file, searching the index then the filesystem."""
    index = _state(bot).get('index')
    if index is None:
        return None
    art = index.get(name)
    if art is not None:
        return art

    # fall back to a direct path inside one of the configured roots
    settings = _settings(bot)
    candidate = library.safe_name(name)
    if not candidate:
        return None
    for root in index.roots:
        for ext in settings.file_extensions:
            for ext_prefix in ('', '.'):
                path = os.path.join(
                    root, candidate + ext_prefix + '.' + ext)
                if os.path.isfile(path):
                    return library.ArtFile(
                        path,
                        os.path.relpath(path, root),
                        root,
                    )
    return None


def _read(bot, art):
    settings = _settings(bot)
    return library.read_lines(
        art,
        encoding=settings.encoding,
        fallbacks=settings.fallback_encodings,
        max_width=settings.max_width,
        crop_mode=settings.crop_mode,
        strip_trailing=True,
    )


def _describe(art, lines=None):
    """Format one art file for a search result line."""
    text = art.display
    if len(text) > 60:
        # trim the middle so both the tag and the filename stay visible
        head = text[:40]
        tail = text[-18:]
        text = head + '...' + tail
    return text


def _format_results(artists, total, query):
    lines = [f'{len(artists)} of {total} scrolls match "{query}":']
    for art in artists:
        lines.append(f'  {_describe(art)}')
    lines.append(f'play one with: .{_settings_name()} play <name>')
    return lines


def _settings_name():
    return 'tealc'


# --------------------------------------------------------------- commands
@plugin.command('tealc')
@plugin.output_prefix('')
@plugin.example('.tealc')
def cmd_help(bot, trigger):
    """Show the list of tealc commands."""
    settings = _settings(bot)
    name = settings.character_name
    _say(bot, settings.character_greeting)
    _say(
        bot,
        f'{settings.character_title}. Commands: '
        '.tealc search <terms> | .tealc play <name> | '
        '.tealc random [terms] | .tealc info <name> | '
        '.tealc record <name> | .tealc stop | .tealc list | .tealc reload',
    )
    _say(bot, f'{_state(bot).get("indexed", 0)} scrolls shelved.')


@plugin.command('tealc search', 'tealc find', 'tealc s')
@plugin.output_prefix('')
@plugin.example('.tealc search acid', user_help=True)
def cmd_search(bot, trigger):
    """Search the art library for files matching <terms>."""
    settings = _settings(bot)
    query = trigger.group(2).strip()
    if not query:
        _say(bot, 'search what? try: .tealc search acid')
        return
    if len(query) < settings.search_min_length:
        _say(bot, f'query too short (minimum {settings.search_min_length} characters)')
        return

    state = _state(bot)
    index = state.get('index')
    if index is None:
        _say(bot, 'the library is still being built, try again in a moment')
        return

    total = len(index)
    results = index.search(
        query,
        limit=settings.search_results,
        depth=settings.search_path_depth,
    )
    if not results:
        _say(bot, f'no scroll answers to "{query}"')
        return

    state['last_search'][str(trigger.sender)] = results
    _say(bot, f'{len(results)} of {total} scrolls match "{query}":')
    for art in results:
        _say(bot, f'  {_describe(art)}')


@plugin.command('tealc play', 'tealc p')
@plugin.output_prefix('')
@plugin.require_chanmsg('play art in a channel, not in private message')
@plugin.example('.tealc play nina', user_help=True)
def cmd_play(bot, trigger):
    """Scroll an art file into the channel."""
    settings = _settings(bot)
    error = _require_privilege(bot, trigger, settings.min_privilege_play)
    if error:
        _say(bot, error[len(_prefix(bot)):])
        return

    name = trigger.group(2).strip()
    if not name:
        _say(bot, 'play what? try: .tealc play nina')
        return

    art = _find(bot, name)
    if art is None:
        _say(bot, f'no scroll named "{name}"')
        return

    try:
        lines = _read(bot, art)
    except OSError as exc:
        _say(bot, f'could not read that scroll: {exc.strerror or exc}')
        return
    if not lines:
        _say(bot, 'that scroll is empty')
        return

    state = _state(bot)
    scroller = state['scroller']
    if scroller.is_busy(trigger.sender):
        _say(bot, 'already scrolling here, use .tealc stop to halt it')
        return

    started = scroller.start(
        trigger.sender,
        lines,
        label=art.display,
        announce=settings.announce_playback,
    )
    if started is None:
        _say(bot, 'too many scrolls in flight, try again shortly')
        return
    if settings.announce_playback:
        _say(bot, f'unfurling {art.display} ({len(lines)} lines)')


@plugin.command('tealc random', 'tealc r')
@plugin.output_prefix('')
@plugin.require_chanmsg('play art in a channel, not in private message')
@plugin.example('.tealc random', user_help=True)
def cmd_random(bot, trigger):
    """Play a random scroll, optionally filtered by search <terms>."""
    import random as _random

    settings = _settings(bot)
    error = _require_privilege(bot, trigger, settings.min_privilege_play)
    if error:
        _say(bot, error[len(_prefix(bot)):])
        return

    query = trigger.group(2).strip()
    index = _state(bot).get('index')
    if index is None:
        _say(bot, 'the library is still being built, try again in a moment')
        return

    if query:
        pool = index.search(query, limit=64, depth=settings.search_path_depth)
    else:
        pool = index.files
    if not pool:
        _say(bot, 'nothing to play' if not query else f'no scroll answers to "{query}"')
        return

    art = _random.choice(pool)
    try:
        lines = _read(bot, art)
    except OSError as exc:
        _say(bot, f'could not read that scroll: {exc.strerror or exc}')
        return
    if not lines:
        _say(bot, 'that scroll is empty, picking again next time')
        return

    scroller = _state(bot)['scroller']
    if scroller.is_busy(trigger.sender):
        _say(bot, 'already scrolling here, use .tealc stop to halt it')
        return
    if scroller.start(trigger.sender, lines, label=art.display) is None:
        _say(bot, 'too many scrolls in flight, try again shortly')
        return
    if settings.announce_playback:
        _say(bot, f'the fickle scroll lands on {art.display} ({len(lines)} lines)')


@plugin.command('tealc record', 'tealc rec')
@plugin.output_prefix('')
@plugin.require_chanmsg('record a channel, not in private message')
@plugin.example('.tealc record lastnight', user_help=True)
def cmd_record(bot, trigger):
    """Start recording this channel into a new art file named <name>."""
    settings = _settings(bot)
    error = _require_privilege(bot, trigger, settings.min_privilege_record)
    if error:
        _say(bot, error[len(_prefix(bot)):])
        return

    recorder = _state(bot)['recorder']
    if recorder.is_recording(trigger.sender):
        _say(bot, 'already recording here, use .tealc stop to finish')
        return

    raw = trigger.group(2).strip()
    name = library.safe_name(raw) if raw else None
    if raw and not name:
        _say(bot, f'"{raw}" is not a usable filename')
        return
    if not name:
        stamp = time.strftime('%Y%m%d-%H%M%S')
        name = f'{_clean_channel(trigger.sender)}-{stamp}'

    directory = settings.recordings_directory or settings.art_directory
    path = os.path.join(os.path.expanduser(directory), name + '.txt')
    if os.path.exists(path):
        _say(bot, f'a scroll named {name} already exists, pick another name')
        return

    try:
        recorder.start(trigger.sender, path, trigger.nick)
    except OSError as exc:
        _say(bot, f'could not open that scroll: {exc.strerror or exc}')
        return
    except RuntimeError:
        _say(bot, 'already recording here, use .tealc stop to finish')
        return

    _say(bot, f'recording to {name}.txt — say .tealc stop when you are done')


@plugin.command('tealc stop')
@plugin.output_prefix('')
@plugin.example('.tealc stop', user_help=True)
def cmd_stop(bot, trigger):
    """Stop recording and/or scrolling in this channel."""
    state = _state(bot)
    did = []

    recorder = state['recorder']
    if recorder.get(trigger.sender) is not None:
        finished = recorder.stop(trigger.sender)
        if finished is not None:
            did.append(
                f'recorded {finished.lines} lines '
                f'({finished.size} bytes, {finished.duration:.0f}s)'
            )

    if state['scroller'].stop(trigger.sender):
        did.append('scroll halted')

    if did:
        _say(bot, '; '.join(did))
    else:
        _say(bot, 'nothing to stop here')


@plugin.command('tealc info', 'tealc i')
@plugin.output_prefix('')
@plugin.example('.tealc info nina', user_help=True)
def cmd_info(bot, trigger):
    """Show size and dimensions of one art file."""
    name = trigger.group(2).strip()
    if not name:
        _say(bot, 'info about what? try: .tealc info nina')
        return
    art = _find(bot, name)
    if art is None:
        _say(bot, f'no scroll named "{name}"')
        return

    lines = None
    try:
        lines = _read(bot, art)
    except OSError:
        pass

    if lines:
        width = max((library.visible_width(line) for line in lines), default=0)
        dims = f'{width}x{len(lines)}'
    else:
        dims = 'unreadable'
    _say(
        bot,
        f'{art.display} — {art.size} bytes, {dims}'
        + (f', in {art.folder}' if art.folder else ''),
    )


@plugin.command('tealc list', 'tealc ls')
@plugin.output_prefix('')
@plugin.example('.tealc list', user_help=True)
def cmd_list(bot, trigger):
    """Report how many scrolls are shelved."""
    index = _state(bot).get('index')
    if index is None:
        _say(bot, 'the library is still being built, try again in a moment')
        return
    _say(
        bot,
        f'{len(index)} scrolls shelved across {len(index.roots)} '
        f'director{"y" if len(index.roots) == 1 else "ies"}',
    )


@plugin.command('tealc reload')
@plugin.output_prefix('')
@plugin.require_admin('Only admins can rebuild the library.')
@plugin.example('.tealc reload', user_help=True)
def cmd_reload(bot, trigger):
    """Rescan the art directories."""
    _say(bot, 'rescanning the shelves...')
    _reindex(bot)
    _say(bot, f'{_state(bot).get("indexed", 0)} scrolls shelved')


# ---------------------------------------------------------------- recording
@plugin.rule('.*')
@plugin.priority('low')
@plugin.thread(False)
def record_channel(bot, trigger):
    """Append channel traffic to an active recording."""
    state = bot.memory.get('tealc')
    if not state:
        return
    recorder = state.get('recorder')
    if recorder is None:
        return
    try:
        recorder.record_line(trigger)
    except Exception:
        LOGGER.exception('failed to record a line')


def _clean_channel(name):
    """Turn a channel name into something usable in a filename."""
    cleaned = ''.join(c for c in str(name) if c.isalnum() or c in '-_.')
    return (cleaned.lstrip('#') or 'channel').lower()