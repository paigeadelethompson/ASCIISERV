"""Tealc — a Sopel bot that searches, plays, and records ASCII/ANSI art.

Commands (the ``.tealc <subcommand>`` spellings still work)::

    .ascii <name>              scroll art into the channel
    .search <terms> [page]     search the art library; page 2, 3, ... for more
    .random [terms]            play something at random
    .record <name>             start recording this channel into a new file
    .stop                      stop recording and/or scrolling
    .info <name>               show details about one file
    .list                      count the library
    .reload                    rescan the art directories
    .tealc                     greeting and command list

Everything the bot says is prefixed with the configured character name, and
all timing/permission behaviour is configurable in ``tealc.cfg``.
"""

from __future__ import annotations

import functools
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


def _strip_file_log_handlers(bot):
    """Remove Sopel's rotating-file handlers, leaving stderr only.

    The user does not want the per-day ``*.log`` files under ``logdir``;
    everything goes to stderr instead.
    """
    import logging
    import logging.handlers

    for name in ('sopel', 'sopel.raw', 'sopel.exceptions', 'asyncio', 'tealc'):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            is_file = (
                isinstance(handler, logging.handlers.TimedRotatingFileHandler)
                or hasattr(handler, 'baseFilename')
            )
            if not is_file:
                continue
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass

    # the TimedRotatingFileHandler touches its file at construction, before our
    # setup() runs, so wipe the ones Sopel just created rather than leaving
    # near-empty husks behind
    import glob
    import os

    logdir = getattr(bot.settings.core, 'logdir', 'logs') or 'logs'
    for path in glob.glob(os.path.join(logdir, '*.log')):
        try:
            os.remove(path)
        except OSError:
            pass


def setup(bot):
    """Set up the plugin: config section, index, scroller, recorder."""
    bot.settings.define_section('tealc', TealcSection)
    settings = bot.settings.tealc

    _strip_file_log_handlers(bot)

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


def _say(bot, message):
    """Send a non-art reply through the current destination."""
    bot.say(message)


def _guarded(func):
    """Keep a command failure out of Sopel's ugly error line.

    A broken scroll must never take the command down with it: log the
    traceback and answer with something the caller can act on.
    """
    @functools.wraps(func)
    def wrapper(bot, trigger):
        try:
            return func(bot, trigger)
        except Exception:
            LOGGER.exception('command failed: %s', func.__name__)
            _say(
                bot,
                'the scroll fought back and won — try .info <name> to see '
                'what the converter saw',
            )
    return wrapper


def _require_channel(bot, trigger):
    """Return an error string if this trigger came from a private message.

    Done as an explicit check rather than via ``@plugin.require_chanmsg``:
    that decorator returns a ``functools.wraps`` wrapper, and the plugin
    command only registers if the attribute-copying order between it and
    ``@plugin.command`` happens to line up.
    """
    if trigger.is_privmsg:
        return 'that works in a channel, not in private message'
    return None


def _require_privilege(bot, trigger, level_name):
    """Return an error string if the sender lacks the required privilege.

    The returned text has no prefix: callers pass it to :func:`_say`, which
    adds that.
    """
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
    return f'you need {level_name} to do that'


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
        # safe_name strips punctuation, so it rejects names that are nothing
        # but dashes; try the literal name before giving up
        candidate = name.strip().strip('"\'').strip('/')
        if not candidate or candidate in ('.', '..'):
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


def _did_you_mean(bot, name):
    """Suggest a close match when a name lookup fails.

    Only fires when the name carries no searchable letters/digits, since
    punctuation-only names are the case that needs explaining.
    """
    index = _state(bot).get('index')
    if index is None or library.normalize(name):
        return ''
    hits = index.search(name, limit=3, depth=2)
    if not hits:
        return ''
    names = ', '.join(_describe(art) for art in hits)
    return f' — did you mean: {names}?'


def _from_last_search(bot, sender, number):
    """Resolve a result number from this channel's last search.

    Numbers refer to absolute position across all pages: 1 is the first hit
    overall, 9 is the first on page 2, and so on.
    """
    cached = _state(bot)['last_search'].get(str(sender))
    if not cached:
        return None
    results = cached['all']
    if number < 1 or number > len(results):
        return None
    return results[number - 1]


def _read(bot, art):
    settings = _settings(bot)
    return library.read_lines(
        art,
        encoding=settings.encoding,
        fallbacks=settings.fallback_encodings,
        max_width=settings.max_width,
        crop_mode=settings.crop_mode,
        strip_trailing=settings.strip_trailing,
        wire_limit=settings.wire_limit,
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


def _arg(trigger):
    """The rest of the command line, or '' when there were no parameters.

    ``Command.PATTERN_TEMPLATE`` makes group 2 ``None`` when the command was
    given with no arguments, so it can never be dereferenced directly.
    """
    return (trigger.group(2) or '').strip()


def _split_page(text):
    """Split a query from a trailing page number.

    ``.search kayos 3`` -> ``('kayos', 3)``. A bare number means "page N of the
    last search", so ``.search 3`` pages without repeating the query.

    :return: a ``(query, page)`` tuple; page is ``None`` if not given
    """
    text = (text or '').strip()
    parts = text.rsplit(' ', 1)
    if len(parts) == 2 and parts[1].isdigit():
        page = int(parts[1])
        if page > 0:
            return parts[0].strip(), page
    return text, None


def _pages(items, per_page, page):
    """Slice one page out of ``items``.

    :return: a ``(slice, page_number, page_count)`` tuple. An out-of-range
        page is returned unclamped (with an empty slice) so the caller can
        report it rather than silently showing a different page.
    """
    per_page = max(1, int(per_page or 1))
    count = max(1, -(-len(items) // per_page))
    page = max(1, int(page or 1))
    if page > count:
        return [], page, count
    start = (page - 1) * per_page
    return items[start:start + per_page], page, count


# --------------------------------------------------------------- commands
@plugin.command('tealc', 'scrolls')
@plugin.output_prefix('')
@plugin.example('.tealc')
@_guarded
def cmd_help(bot, trigger):
    """Show the list of tealc commands."""
    # `.tealc search foo` also matches this rule (the bare-command regex allows
    # trailing parameters), so bail out and let the specific subcommand answer
    if _arg(trigger):
        return

    settings = _settings(bot)
    _say(bot, settings.character_greeting)
    _say(
        bot,
        f'{settings.character_title}. Commands: '
        '.ascii <name> | .search <terms> [page] | .random [terms] | '
        '.info <name> | .record <name> | .stop | .list | .irssi | .reload',
    )
    _say(bot, f'{_state(bot).get("indexed", 0)} scrolls shelved.')


@plugin.command(
    'search', 'tealc search', 'tealc find', 'tealc s',
    'ascii search', 'art search',
)
@plugin.output_prefix('')
@plugin.example('.search acid', user_help=True)
@plugin.example('.search acid 2', user_help=True)
@_guarded
def cmd_search(bot, trigger):
    """Search the art library for files matching <terms> [page]."""
    settings = _settings(bot)
    state = _state(bot)
    index = state.get('index')
    if index is None:
        _say(bot, 'the library is still being built, try again in a moment')
        return

    query, page = _split_page(_arg(trigger))
    cache = state['last_search']
    key = str(trigger.sender)

    if not query:
        # a bare page number pages through the previous search
        previous = cache.get(key)
        if page and previous:
            _show_results(
                bot, settings, previous['query'], previous['all'], page)
            return
        _say(bot, 'search what? try: .search acid')
        return

    if len(query) < settings.search_min_length:
        _say(
            bot,
            f'query too short (minimum {settings.search_min_length} characters)',
        )
        return

    # Fetch every match, not just one page's worth, so the count in the header
    # is the real total and paging can walk the whole set. Capped by
    # search_max_results so a broad query can't pin the library in memory.
    results = index.search(
        query,
        limit=settings.search_max_results,
        depth=settings.search_path_depth,
    )
    if not results:
        cache.pop(key, None)
        _say(bot, f'no scroll answers to "{query}"')
        return

    cache[key] = {
        'query': query,
        'all': results,
    }
    _show_results(bot, settings, query, results, page or 1)


def _show_results(bot, settings, query, results, page):
    """Print one page of search results as '1 - 8 of 56 (page 1) match: <q>'."""
    per_page = max(1, int(settings.search_results or 1))
    slice_, page, pages = _pages(results, per_page, page)
    hits = len(results)

    if not slice_:
        # asked for a page past the end: say so rather than dumping another page
        _say(
            bot,
            f'page {page} is past the end — "{query}" has {pages} '
            f'page{"s" if pages != 1 else ""}, showing the last one',
        )
        slice_, page = _pages(results, per_page, pages)[0], pages

    first = (page - 1) * per_page + 1
    last = first + len(slice_) - 1

    # "56" is only the true total when the cap did not bite
    total = f'{hits}+' if hits >= settings.search_max_results else str(hits)

    if pages > 1:
        header = (
            f'{first} - {last} of {total} '
            f'(page {page}/{pages}) match "{query}"'
        )
    else:
        header = f'{first} - {last} of {total} match "{query}"'

    _say(bot, header)
    for art in slice_:
        _say(bot, f'  {_describe(art)}')

    if pages > 1:
        nxt = page + 1 if page < pages else 1
        _say(bot, f'more: .search {query} {nxt}')


@plugin.command(
    'ascii', 'art', 'ansi',
    'tealc play', 'tealc p',
)
@plugin.output_prefix('')
@plugin.example('.ascii nina', user_help=True)
@_guarded
def cmd_play(bot, trigger):
    """Scroll an art file into the channel.

    The picked name is printed before the art scrolls, so you can tell which
    scroll you're looking at without it sitting in the middle of the drawing.
    """
    error = _require_channel(bot, trigger)
    if error:
        _say(bot, error)
        return

    settings = _settings(bot)
    error = _require_privilege(bot, trigger, settings.min_privilege_play)
    if error:
        _say(bot, error)
        return

    name = _arg(trigger)
    if not name:
        _say(bot, 'play what? try: .ascii nina')
        return

    art = _find(bot, name)
    if art is None and name.isdigit():
        # a bare number refers to a result from the last search
        art = _from_last_search(bot, trigger.sender, int(name))
        if art is not None:
            name = art.display
    if art is None:
        hint = _did_you_mean(bot, name)
        _say(bot, f'no scroll named "{name}"{hint}')
        return

    try:
        lines = _read(bot, art)
    except OSError as exc:
        _say(bot, f'could not read that scroll: {exc.strerror or exc}')
        return
    if not lines:
        _say(bot, 'that scroll is empty')
        return

    # the name goes first, so it survives if the bot dies mid-scroll (you would
    # otherwise be left staring at a drawing with no idea what you got)
    _say(bot, f'loading {art.display}')

    state = _state(bot)
    scroller = state['scroller']
    # drop a finished scroller so it no longer counts against the concurrency
    # limit; otherwise the first play in a bot's life would block later ones
    scroller.release(trigger.sender)
    if scroller.is_busy(trigger.sender):
        _say(bot, 'already scrolling here, use .stop to halt it')
        return

    started = scroller.start(
        trigger.sender,
        lines,
        label=art.display,
    )
    if started is None:
        _say(bot, 'too many scrolls in flight, try again shortly')
        return


@plugin.command('random', 'tealc random', 'tealc r')
@plugin.output_prefix('')
@plugin.example('.random', user_help=True)
@_guarded
def cmd_random(bot, trigger):
    """Play a random scroll, optionally filtered by search <terms>."""
    import random as _random

    error = _require_channel(bot, trigger)
    if error:
        _say(bot, error)
        return

    settings = _settings(bot)
    error = _require_privilege(bot, trigger, settings.min_privilege_play)
    if error:
        _say(bot, error)
        return

    query = _arg(trigger)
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

    # say what we picked before scrolling; the art itself stays prefix-free.
    # Putting the name first matters: if the bot dies mid-scroll the last
    # visible line is the drawing instead of the title.
    _say(bot, f'loading {art.display}')

    scroller = _state(bot)['scroller']
    scroller.release(trigger.sender)
    if scroller.is_busy(trigger.sender):
        _say(bot, 'already scrolling here, use .stop to halt it')
        return
    if scroller.start(trigger.sender, lines, label=art.display) is None:
        _say(bot, 'too many scrolls in flight, try again shortly')
        return


@plugin.command(
    'record', 'tealc record', 'tealc rec',
    'ascii record', 'art record',
)
@plugin.output_prefix('')
@plugin.example('.record lastnight', user_help=True)
@_guarded
def cmd_record(bot, trigger):
    """Start recording this channel into a new art file named <name>."""
    error = _require_channel(bot, trigger)
    if error:
        _say(bot, error)
        return

    settings = _settings(bot)
    error = _require_privilege(bot, trigger, settings.min_privilege_record)
    if error:
        _say(bot, error)
        return

    recorder = _state(bot)['recorder']
    if recorder.is_recording(trigger.sender):
        _say(bot, 'already recording here, use .stop to finish')
        return

    raw = _arg(trigger)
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
        _say(bot, 'already recording here, use .stop to finish')
        return

    _say(bot, f'recording to {name}.txt — say .stop when you are done')


@plugin.command(
    'stop', 'tealc stop',
    'ascii stop', 'art stop', 'scroll stop', 'halt',
)
@plugin.output_prefix('')
@plugin.example('.stop', user_help=True)
@_guarded
def cmd_stop(bot, trigger):
    """Stop an active scroll and/or a recording in this channel."""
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

    scroller = state['scroller']
    # report how far it got, so stopping isn't silent
    active = scroller.active(trigger.sender)
    if scroller.stop(trigger.sender):
        if active is not None and active.sent < len(active.lines):
            did.append(
                f'scroll halted after {active.sent} of '
                f'{len(active.lines)} lines'
            )
        else:
            did.append('scroll halted')

    if did:
        _say(bot, '; '.join(did))
    else:
        _say(bot, 'nothing to stop here')


@plugin.command('info', 'tealc info', 'tealc i')
@plugin.output_prefix('')
@plugin.example('.info nina', user_help=True)
@_guarded
def cmd_info(bot, trigger):
    """Show what the converter makes of one art file.

    Runs the whole conversion without scrolling the art and reports which
    branch of the charset detection fired, with the counters behind it.
    """
    name = _arg(trigger)
    if not name:
        _say(bot, 'info about what? try: .info nina')
        return
    art = _find(bot, name)
    if art is None:
        _say(bot, f'no scroll named "{name}"')
        return

    settings = _settings(bot)
    try:
        _lines, report = library.inspect(
            art,
            encoding=settings.encoding,
            fallbacks=settings.fallback_encodings,
            max_width=settings.max_width,
            crop_mode=settings.crop_mode,
            strip_trailing=settings.strip_trailing,
            wire_limit=settings.wire_limit,
        )
    except OSError as exc:
        _say(bot, f'could not read that scroll: {exc.strerror or exc}')
        return
    except Exception as exc:
        # the debugging tool must not die on the thing being debugged
        _say(bot, f'the converter choked on that one: {exc!r}')
        return

    _say(
        bot,
        f'{art.display} — {art.size} bytes, '
        f'{report["width"]}x{report["lines"]}'
        + (f', in {art.folder}' if art.folder else ''),
    )
    scores = report['scores']
    scored = f', scores {scores}' if scores else ''
    _say(
        bot,
        f'charset {report["encoding"]} ({report["branch"]}): '
        f'{report["errors"]} decode errors, '
        f'{report["dialect"]} dialect, '
        f'{report["utf8_strays"]} utf-8 strays, '
        f'{report["utf8_multibyte"]} multibyte, '
        f'{report["mirc_marks"]} mirc marks, '
        f'{report["ansi_marks"]} ansi marks, '
        f'{report["c1_mapped"]} c1 mapped, '
        f'{report["junk_dropped"]} junk dropped, '
        f'{report["vt_mapped"]} vt mapped, '
        f'{report["wire_truncated"]} wire truncated, '
        f'{report["fffd"]} replacement chars, '
        f'sauce -{report["sauce_bytes"]}'
        f'{scored}',
    )


@plugin.command('irssi', 'tealc irssi')
@plugin.output_prefix('')
@plugin.example('.irssi', user_help=True)
@_guarded
def cmd_irssi(bot, trigger):
    """Show the irssi settings that make the scrolls draw right."""
    _say(
        bot,
        'terminal: monospace font, UTF-8 locale, '
        'TERM=xterm-256color (inside tmux/screen: screen-256color)',
    )
    _say(bot, '/set colors ON · /set hide_colors OFF · /set term_charset utf-8')
    _say(
        bot,
        'extended colours 16-98: irssi maps them to the 256-colour palette '
        'on its own; exact RGB takes /set colors_ansi_24bit ON '
        '(truecolour terminal)',
    )
    _say(
        bot,
        'bright backgrounds blinking? /set mirc_blink_fix ON, at the cost '
        'of the bright colours',
    )


@plugin.command(
    'list', 'tealc list', 'tealc ls',
    'ascii list', 'art list',
)
@plugin.output_prefix('')
@plugin.example('.list', user_help=True)
@plugin.example('.list 2', user_help=True)
@_guarded
def cmd_list(bot, trigger):
    """Count the scrolls, or page through them all: .list [page] [prefix]."""
    settings = _settings(bot)
    state = _state(bot)
    index = state.get('index')
    if index is None:
        _say(bot, 'the library is still being built, try again in a moment')
        return

    query, page = _split_page(_arg(trigger))
    total = len(index)

    # no query and no page: just the count
    if not query and page is None:
        _say(
            bot,
            f'{total} scrolls shelved across {len(index.roots)} '
            f'director{"y" if len(index.roots) == 1 else "ies"}'
            f' — browse with .list 1',
        )
        return

    # a filter reuses the search index so paging and scoring behave the same
    if query:
        entries = index.search(
            query,
            limit=settings.search_max_results,
            depth=settings.search_path_depth,
        )
        capped = len(entries) >= settings.search_max_results
        label = f'match: {query}'
    else:
        # no filter: every file, alphabetical, walked in pages
        entries = sorted(index.files, key=lambda art: art.display.lower())
        capped = False
        label = 'in the library'

    if not entries:
        _say(bot, f'no scroll answers to "{query}"')
        return

    _show_listing(bot, settings, entries, page or 1, label, capped)


def _show_listing(bot, settings, entries, page, label, capped):
    """Print one page of a plain listing as '1 - 8 of 56 (page 1/7) match: ...'."""
    per_page = max(1, int(settings.search_results or 1))
    slice_, page, pages = _pages(entries, per_page, page)

    if not slice_:
        _say(
            bot,
            f'page {page} is past the end — there {""}'
            f'{"s are" if pages != 1 else " is"} {pages} '
            f'page{"s" if pages != 1 else ""}, showing the last one',
        )
        slice_, page = _pages(entries, per_page, pages)[0], pages

    first = (page - 1) * per_page + 1
    last = first + len(slice_) - 1
    total = f'{len(entries)}+' if capped else str(len(entries))

    if pages > 1:
        header = (
            f'{first} - {last} of {total} '
            f'(page {page}/{pages}) {label}'
        )
    else:
        header = f'{first} - {last} of {total} {label}'

    _say(bot, header)
    for art in slice_:
        _say(bot, f'  {_describe(art)}')

    if pages > 1:
        nxt = page + 1 if page < pages else 1
        if query_hint(label):
            _say(bot, f'more: .list {query_hint(label)} {nxt}')
        else:
            _say(bot, f'more: .list {nxt}')


def query_hint(label):
    """Recover the filter from a listing label for the "more:" line."""
    prefix = 'match: '
    if label.startswith(prefix):
        return label[len(prefix):]
    return ''


@plugin.command('reload', 'tealc reload')
@plugin.output_prefix('')
@plugin.example('.reload', user_help=True)
@_guarded
def cmd_reload(bot, trigger):
    """Rescan the art directories."""
    # checked in the body for the same reason as _require_channel()
    if not (trigger.admin or trigger.owner):
        _say(bot, 'only admins can rebuild the library')
        return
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