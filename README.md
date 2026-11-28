# Tealc

A [Sopel](https://sopel.chat/) IRC bot that keeps a shelf of ASCII/ANSI art,
searches it, scrolls it into a channel line by line, and records channel traffic
into new art files.

There is no character or persona: playback is silent apart from the art, and
every setting for the library, playback and permissions lives in a single INI
file (`tealc.cfg`). No config wizard: edit the file, restart.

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
poetry run ASCIISERV
```

This starts Sopel with `./tealc.cfg`. You can also run it directly:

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
| `.tealc` | Command list |
| `.search <terms>` | Search the library; all terms must match |
| `.search <terms> <n>` | Page `n` of the results (or just `.search <n>`) |
| `.ascii <name>` | Scroll art into the channel |
| `.random [terms]` | Play a random file, optionally filtered |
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

## Playback

Each art row becomes one raw PRIVMSG with no prefix or chatter. The library
decodes each file on its own terms (UTF-8, CP437, UTF-16/32, or mIRC-style
mixed bytes) and drops a trailing SAUCE record. Terminal ANSI files are then
replayed onto a virtual screen: cursor-up/forward sequences and erases are
consumed, leaving laid-out rows, so the client draws the picture instead of
printing `[A[41C` fragments on separate chat lines. ANSI colour codes stay on
the rows — irssi parses them and can draw the full 256-colour palette (and
24-bit colour with `/set colors_ansi_24bit ON`) instead of mIRC's 16 colours.
Native IRC art keeps its mIRC markup unchanged. Trailing spaces/tabs
are dropped so wide rows do not wrap into extra screen rows. A row is only
trimmed when it would not fit the relay — the budget
comes from Sopel's `LINELEN` and hostmask — cutting on whole characters and
never inside a control sequence, then closed with a reset so colours cannot
bleed into the next row.

Pacing is Sopel's flood protection and nothing else. In `[core]`:

- `flood_burst_lines = 1`, `flood_empty_wait = 0.03` — one row every ~30 ms
- `flood_refill_rate`, `flood_max_wait`, `flood_text_length`,
  `flood_penalty_ratio` — keep long art rows free of length penalties

Change `flood_empty_wait` to make playback faster or slower.

## Configuration highlights

Everything below lives in `[tealc]` unless noted.

**Library**

- `art_directory`, `recordings_directory` — where files live
- `file_extensions` — which suffixes count as art
- `encoding` / `fallback_encodings` — decoding order; defaults to UTF-8 with
  CP437 as a fallback. The decoder actually tries each candidate and picks the
  one that looks most like art, so a CP437 file never renders as mojibake
- `max_file_size` — files above this size are skipped while indexing

**Playback**

- `max_concurrent_scrollers` — how many channels may play at once
- pacing lives in `[core]`, described above

**Search**

- `search_results` — results per page
- `search_max_results` — cap on matches held for paging
- `search_min_length`, `search_path_depth` — query rules

**Permissions**

- `min_privilege_play` / `min_privilege_record` — `none`, `voice`, `halfop`,
  or `op`

## Tests

```sh
poetry run pytest
```

## Problems

- `.random` plays the chosen file with no prefix or chatter, so the file name is
  never shown. Use `.info <name>` on a result from `.search` if you need to know
  what was played.
- Lots of art does not play right. The library decodes each file on its own
  terms and replays ANSI cursor movement on a virtual screen, but a lot of the
  collection still comes out mangled: wrong character sets, broken layout,
  control codes in the output, or rows cut off at the relay's line budget.
  `.info <name>` reports which decode path was used for a given file.
- 

```
23:08 <*sq> .ascii jackpot

23:08 <%A>       ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
23:08 <%A>       ════════════════════════════════════════════════════════════════════════════════════════════════════════COMNTin da 2021                                     
           SAUCE00Jackpot                            grenade 
```
bullshit with sauce that the fucking piece of shit fucked up 

