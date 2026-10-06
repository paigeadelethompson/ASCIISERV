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

All commands use the configured prefix (`prefix = \.` by default). `<name>` is a
file in the library, matched loosely (case-insensitive, punctuation ignored),
and a path fragment like `fire/flame` works too. After a search you can play a
result by its number (`.ascii 9`). The longer `.tealc <cmd>` spellings still
work as aliases.

| Command | What it does |
| --- | --- |
| `.tealc` | Greeting and command list |
| `.search <terms>` | Search the library; all terms must match |
| `.search <terms> <n>` | Page `n` of the results (or just `.search <n>`) |
| `.ascii <name>` | Scroll art into the channel |
| `.random [terms]` | Play a random scroll, optionally filtered |
| `.info <name>` | Show dimensions and size of one file |
| `.record <name>` | Start recording this channel into `<name>.txt` |
| `.stop` | Stop recording and/or scrolling here |
| `.list` | Count the library |
| `.reload` | Rescan the art directories (admin only) |

Recording captures raw PRIVMSG text, ANSI codes intact, into
`recordings_directory`. The result is a normal art file: `.ascii <name>`
replays it like anything else.

Search keeps every match for the channel, so you can page through it without
repeating the query. Matches are capped by `search_max_results` so a broad
query like `a` cannot pin thousands of entries in memory.

## Configuration highlights

Everything below lives in `[tealc]` unless noted.

**Persona**

- `character_name`, `character_title`, `character_greeting`

**Library**

- `art_directory`, `recordings_directory` — where files live
- `file_extensions` — which suffixes count as art
- `encoding` / `fallback_encodings` — decoding order; defaults to UTF-8 with
  CP437 as a fallback. The decoder actually tries each candidate and picks the
  one that looks most like art, so a CP437 file never renders as mojibake
- `max_file_size` — files above this size are skipped while indexing

**Scroll and flood**

Sopel's own `[core]` flood settings (`flood_burst_lines`,
`flood_refill_rate`, `flood_empty_wait`, `flood_max_wait`, `flood_text_length`,
`flood_penalty_ratio`) apply as a hard ceiling. On top of those:

- `scroll_delay` — seconds between lines; the single pacing knob
- `scroll_lines` / `scroll_pause` — burst pause, only used when
  `scroll_delay` is 0
- `max_width` / `crop_mode` — width handling (`crop`, `wrap`, `none`)
- `wire_limit` — split lines longer than this many bytes so the sender does
  not silently cut them (0 disables)
- `use_ctcp` — send art as `/me` instead of PRIVMSG
- `max_concurrent_scrollers` — how many channels may scroll at once

Playback is silent apart from the art itself: no "now playing" line.

**Permissions**

- `min_privilege_play` / `min_privilege_record` — `none`, `voice`, `halfop`,
  or `op`

## Tests

```sh
poetry run pytest
```