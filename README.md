# Tealc

A [Sopel](https://sopel.chat/) IRC bot that keeps a shelf of ASCII/ANSI art,
searches it, scrolls it into a channel line by line, and records channel traffic
into new art files.

The bot has a persona — by default *Tealc, Keeper of the Ancient Scrolls* — and
every setting for it, for the art library, and for scroll/flood pacing lives in
a single INI file (`tealc.cfg`). No config wizard: edit the file, restart.

## Install

```sh
poetry install
```

or, with plain pip:

```sh
pip install -e .
```

## Run

```sh
sopel -c tealc.cfg
```

Sopel reads `[core]` for connection details (nick, host, port, channels, owner,
flood protection) and `[tealc]` for everything plugin-specific.

## Commands

All commands are registered under the bot's nick plus a command prefix, so with
the default `prefix = \.` they look like this. `<name>` is a file in the library,
matched loosely (case-insensitive, punctuation ignored), and a path fragment
like `fire/flame` works too.

| Command | What it does |
| --- | --- |
| `.tealc` | Greeting and command list |
| `.tealc search <terms>` | Search the library; all terms must match |
| `.tealc play <name>` | Scroll art into the channel |
| `.tealc random [terms]` | Play a random scroll, optionally filtered |
| `.tealc info <name>` | Show dimensions and size of one file |
| `.tealc record <name>` | Start recording this channel into `<name>.txt` |
| `.tealc stop` | Stop recording and/or scrolling here |
| `.tealc list` | Count the library |
| `.tealc reload` | Rescan the art directories (admin only) |

Recording captures raw PRIVMSG text, ANSI codes intact, into
`recordings_directory`. The result is a normal art file: `.tealc play <name>`
replays it like anything else.

## Configuration highlights

Everything below lives in `[tealc]` unless noted.

**Persona**

- `character_name`, `character_title`, `character_greeting`
- `reply_prefix` — prefix for non-art replies, supports `{name}`/`{title}`.
  Set to empty for no prefix.

**Library**

- `art_directory`, `recordings_directory` — where files live
- `file_extensions` — which suffixes count as art
- `encoding` / `fallback_encodings` — decoding order; defaults to UTF-8 with
  CP437 as a fallback, because much of this collection is old DOS codepage
- `max_file_size` — files above this size are skipped while indexing

**Scroll and flood**

Sopel's own `[core]` flood settings (`flood_burst_lines`,
`flood_refill_rate`, `flood_empty_wait`, `flood_max_wait`, `flood_text_length`,
`flood_penalty_ratio`) apply as a hard ceiling. On top of those:

- `scroll_delay` — seconds between lines
- `scroll_lines` — lines per burst before the long pause
- `scroll_pause` — length of that pause
- `max_width` / `crop_mode` — width handling (`crop`, `wrap`, `none`)
- `use_ctcp` — send art as `/me` instead of PRIVMSG
- `announce_playback` — chatter before and after a play
- `max_concurrent_scrollers` — how many channels may scroll at once

**Permissions**

- `min_privilege_play` / `min_privilege_record` — `none`, `voice`, `halfop`,
  or `op`

## Tests

```sh
poetry run pytest
```