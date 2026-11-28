"""Tests for the command callables, using Sopel's mock IRC backend."""

import os

import pytest

from conftest import privmsgs


def run(bot, triggerfactory, line, pattern=r'.*'):
    """Feed one line through the bot's dispatcher and return what it said."""
    bot.backend.clear_message_sent()
    trigger = triggerfactory(bot, line, pattern=pattern)
    bot.dispatch(trigger)
    settle(bot)
    return privmsgs(bot)


def settle(bot, target='#chan'):
    """Wait for threaded rules and any playing scroller to finish."""
    for thread in bot.running_triggers:
        thread.join(timeout=5)
    scroller = bot.memory['tealc']['scroller'].active(target)
    if scroller is not None:
        scroller.wait(5)


def join(bot, nick='tester'):
    channel = bot.make_identifier('#chan')
    bot.channels[channel] = bot.make_identifier_memory()  # placeholder
    return channel


def test_search_reports_matches(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.search nina')
    assert any('match "nina"' in line for line in out)
    assert any('rip/nina' in line for line in out)


def test_bare_tealc_does_not_answer_subcommands(loaded, triggerfactory):
    # regression: the bare `.tealc` rule used to swallow `.tealc search ...`
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.tealc search nina')
    assert not any('Commands:' in line for line in out)


def test_bare_tealc_shows_help(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.tealc')
    assert any('Commands:' in line for line in out)


def test_help_mentions_short_commands(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.tealc')
    joined = ' '.join(out)
    for command in ('.ascii', '.search', '.random', '.record', '.stop'):
        assert command in joined


def test_search_with_no_query_asks_for_one(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.search')
    assert any('search what?' in line for line in out)


def test_search_short_query_is_rejected(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.search a')
    assert any('too short' in line for line in out)


def test_search_no_match(loaded, triggerfactory):
    out = run(
        loaded, triggerfactory,
        ':tester!u@h PRIVMSG #chan :.search zzzznotathing')
    assert any('no files match' in line for line in out)


def test_play_sends_art_lines(loaded, triggerfactory):
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.ascii nina')
    sent = privmsgs(loaded)
    assert any('(  )' in line for line in sent)
    assert all(line.endswith('\x0f') for line in sent)
    assert not any('loading' in line for line in sent)


def test_play_unknown_name(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.ascii nope-nope')
    assert any('no file named' in line for line in out)


def test_play_with_no_name_asks_for_one(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.ascii')
    assert any('play what?' in line for line in out)


def test_play_refuses_in_privmsg(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG tealc :.ascii nina')
    assert not any('(  )' in line for line in out)


def test_info_reports_dimensions(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.info nina')
    assert any('4x3' in line for line in out)


def test_info_unknown_name(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.info nope')
    assert any('no file named' in line for line in out)


def test_list_counts_library(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.list')
    assert any('files indexed' in line for line in out)


def test_stop_with_nothing_running(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.stop')
    assert any('nothing to stop' in line for line in out)


def test_replies_have_no_prefix(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.list')
    assert not any(line.startswith('Tealc:') for line in out)


def test_irssi_hints_mention_key_settings(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.irssi')
    joined = ' '.join(out)
    for hint in (
            'colors ON', 'hide_colors OFF', 'term_charset',
            'colors_ansi_24bit', 'mirc_blink_fix', '256-colour'):
        assert hint in joined


def test_record_creates_file_and_stop_reports(loaded, triggerfactory, recordings_dir):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record lastnight')
    assert any('recording to lastnight.txt' in line for line in out)
    assert os.path.isfile(os.path.join(recordings_dir, 'lastnight.txt'))

    # feed a message through the recording rule
    trigger = triggerfactory(loaded, ':someone!u@h PRIVMSG #chan :hello there')
    loaded.dispatch(trigger)

    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.stop')
    assert any('recorded 1 lines' in line for line in out)

    path = os.path.join(recordings_dir, 'lastnight.txt')
    with open(path, encoding='utf-8') as handle:
        assert 'someone' in handle.read()


def test_record_refuses_duplicate_name(loaded, triggerfactory, recordings_dir):
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record dupe')
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.stop')
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record dupe')
    assert any('already exists' in line for line in out)


def test_record_twice_in_same_channel(loaded, triggerfactory):
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record one')
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record two')
    assert any('already recording' in line for line in out)
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.stop')


def test_record_rejects_bad_filename(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record ...')
    assert any('not a usable filename' in line for line in out)


def test_record_requires_chanmsg(loaded, triggerfactory, recordings_dir):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG tealc :.record pmtest')
    assert not any('recording to' in line for line in out)
    assert not os.path.isfile(os.path.join(recordings_dir, 'pmtest.txt'))


def test_record_auto_names_when_omitted(loaded, triggerfactory, recordings_dir):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record')
    assert any('recording to chan-' in line for line in out)
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.stop')


def test_random_plays_something(loaded, triggerfactory):
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.random')
    sent = privmsgs(loaded)
    assert sent
    assert all(line.endswith('\x0f') for line in sent)


def test_random_with_filter_no_match(loaded, triggerfactory):
    out = run(
        loaded, triggerfactory,
        ':tester!u@h PRIVMSG #chan :.random zzzznotathing')
    assert any('no files match' in line for line in out)


def test_ansi_alias_works(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.ansi nina')
    assert any('(  )' in line for line in out)
    assert not any('loading' in line for line in out)


def test_art_alias_works(loaded, triggerfactory):
    out = run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.art nina')
    assert any('(  )' in line for line in out)
    assert not any('loading' in line for line in out)


def test_recording_ignores_bot_own_lines(loaded, triggerfactory, recordings_dir):
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.record selftest')
    # the bot's own chatter should not land in the recording
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.list')
    run(loaded, triggerfactory, ':tester!u@h PRIVMSG #chan :.stop')
    path = os.path.join(recordings_dir, 'selftest.txt')
    with open(path, encoding='utf-8') as handle:
        assert 'files indexed' not in handle.read()
