"""Config sections and helpers for the tealc plugin.

The plugin defines its own ``[tealc]`` section on top of Sopel's ``[core]``
section, so nick, server, channels, owners and the flood-protection knobs all
stay in one editable file (``tealc.cfg`` by default).
"""

from __future__ import annotations

from sopel.config import types


class TealcSection(types.StaticSection):
    """Settings for the tealc plugin."""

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

    # --- search ---------------------------------------------------------
    # Results shown per page.
    search_results = types.ValidatedAttribute(
        'search_results',
        int,
        default=20,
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


