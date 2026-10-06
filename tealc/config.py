"""Config sections and helpers for the tealc plugin.

The plugin defines its own ``[tealc]`` section on top of Sopel's ``[core]``
section, so nick, server, channels, owners and the flood-protection knobs all
stay in one editable file (``tealc.cfg`` by default).
"""

from __future__ import annotations

from sopel.config import types


class TealcSection(types.StaticSection):
    """Settings for the tealc plugin."""

    # --- identity -------------------------------------------------------
    character_name = types.ValidatedAttribute(
        'character_name',
        default='Tealc',
    )
    character_title = types.ValidatedAttribute(
        'character_title',
        default='Keeper of the Ancient Scrolls',
    )
    character_greeting = types.ValidatedAttribute(
        'character_greeting',
        default='Greetings, traveller. The scrolls await.',
    )

    # --- library --------------------------------------------------------
    art_directory = types.ValidatedAttribute(
        'art_directory',
        default='arts',
    )
    recordings_directory = types.ValidatedAttribute(
        'recordings_directory',
        default='arts/recordings',
    )
    file_extensions = types.ListAttribute(
        'file_extensions',
        default=['txt', 'ans', 'asc', 'ansii', 'nfo', 'diz', 'acm'],
    )
    encoding = types.ValidatedAttribute(
        'encoding',
        default='utf-8',
    )
    fallback_encodings = types.ListAttribute(
        'fallback_encodings',
        default=['cp437', 'latin-1'],
    )
    max_file_size = types.ValidatedAttribute(
        'max_file_size',
        int,
        default=1024 * 1024,
    )

    # --- scroll / flood behaviour --------------------------------------
    # The single pacing knob. 0.02 = 50 lines/sec, which plays a typical piece in
    # about a second without looking like a paste. Defaults to 0 only when you
    # want the socket's full speed.
    scroll_delay = types.ValidatedAttribute(
        'scroll_delay',
        float,
        default=0.02,
    )
    scroll_lines = types.ValidatedAttribute(
        'scroll_lines',
        int,
        default=1000,
    )
    scroll_pause = types.ValidatedAttribute(
        'scroll_pause',
        float,
        default=0.0,
    )
    # Width handling is off by default: this art is 80 columns wide and uses
    # trailing spaces for background fills, so cropping or trimming it mangles
    # the drawing. Raise these only if your channel truncates.
    max_width = types.ValidatedAttribute(
        'max_width',
        int,
        default=0,
    )
    crop_mode = types.ChoiceAttribute(
        'crop_mode',
        choices=['crop', 'wrap', 'none'],
        default='none',
    )
    strip_trailing = types.BooleanAttribute(
        'strip_trailing',
        default=False,
    )
    # Lines longer than this many UTF-8 bytes are split across messages at a
    # space boundary, with the active colour re-emitted on the continuation:
    # the sender silently cuts whatever does not fit one PRIVMSG. 0 disables.
    wire_limit = types.ValidatedAttribute(
        'wire_limit',
        int,
        default=400,
    )
    use_ctcp = types.BooleanAttribute('use_ctcp', default=False)

    # --- search ---------------------------------------------------------
    # Results shown per page.
    search_results = types.ValidatedAttribute(
        'search_results',
        int,
        default=8,
    )
    # Ceiling on how many matches a single search will hold for paging.
    # Keeps a query like "a" from pinning thousands of entries in memory.
    search_max_results = types.ValidatedAttribute(
        'search_max_results',
        int,
        default=200,
    )
    search_min_length = types.ValidatedAttribute(
        'search_min_length',
        int,
        default=2,
    )
    search_path_depth = types.ValidatedAttribute(
        'search_path_depth',
        int,
        default=2,
    )

    # --- permissions ----------------------------------------------------
    min_privilege_play = types.ChoiceAttribute(
        'min_privilege_play',
        choices=['none', 'voice', 'halfop', 'op'],
        default='none',
    )
    min_privilege_record = types.ChoiceAttribute(
        'min_privilege_record',
        choices=['none', 'voice', 'halfop', 'op'],
        default='halfop',
    )

    # --- misc -----------------------------------------------------------
    command_name = types.ValidatedAttribute(
        'command_name',
        default='tealc',
    )
    max_concurrent_scrollers = types.ValidatedAttribute(
        'max_concurrent_scrollers',
        int,
        default=1,
    )


