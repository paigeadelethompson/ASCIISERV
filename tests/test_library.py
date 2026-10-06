"""Tests for the art library: indexing, matching, decoding, cropping."""

import os

import pytest

from tealc import library


@pytest.fixture
def index(art_dir, recordings_dir):
    idx = library.ArtIndex(['txt', 'ans'])
    idx.add_root(art_dir)
    idx.add_root(recordings_dir)
    idx.rebuild()
    return idx


def test_rebuild_indexes_only_configured_extensions(index):
    displays = sorted(art.display for art in index.files)
    assert displays == [
        'ans/fire/flame',
        'hello',
        'rip/nina',
    ]


def test_notart_html_is_skipped(index):
    assert not any('notart' in art.display for art in index.files)


def test_display_is_relative_with_forward_slashes(index):
    flame = index.get('flame')
    assert flame is not None
    assert flame.display == 'ans/fire/flame'
    assert flame.folder == 'ans/fire'


def test_get_by_exact_name(index):
    assert index.get('nina').display == 'rip/nina'


def test_get_ignores_extension(index):
    assert index.get('nina.txt').display == 'rip/nina'


def test_get_is_case_insensitive(index):
    assert index.get('NINA').display == 'rip/nina'


def test_get_by_suffix_of_full_path(index):
    assert index.get('fire/flame').display == 'ans/fire/flame'


def test_get_unknown_name_returns_none(index):
    assert index.get('no-such-scroll') is None


def test_search_finds_by_name(index):
    results = index.search('nina')
    assert [art.display for art in results] == ['rip/nina']


def test_search_finds_by_folder_tag(index):
    results = index.search('rip')
    assert [art.display for art in results] == ['rip/nina']


def test_search_ranks_exact_name_first(index):
    results = index.search('flame')
    assert results[0].display == 'ans/fire/flame'


def test_search_requires_all_terms(index):
    assert index.search('flame nothinglikethis') == []


def test_search_is_case_insensitive(index):
    assert [a.display for a in index.search('NINA')] == ['rip/nina']


def test_search_limit_is_respected(index):
    for limit in (1, 2, 3):
        assert len(index.search('a', limit=limit)) <= limit


def test_search_empty_query_returns_nothing(index):
    assert index.search('') == []


def test_normalize_strips_separators():
    assert library.normalize('Block_Tronics-3030!') == 'blocktronics3030'
    assert library.normalize('ÁCID') == 'acid'


def test_visible_width_ignores_ansi():
    line = '\x1b[1;31mABC\x1b[0m'
    assert library.visible_width(line) == 3


def test_strip_ansi():
    assert library.strip_ansi('\x1b[1;31mAB\x1b[0m') == 'AB'


def test_crop_line_keeps_codes():
    line = '\x1b[1;31mABCDE\x1b[0m'
    cropped = library.crop_line(line, 3)
    assert library.strip_ansi(cropped) == 'ABC'
    assert '\x1b[1;31m' in cropped


def test_crop_line_zero_width_is_noop():
    line = '\x1b[1;31mABC\x1b[0m'
    assert library.crop_line(line, 0) == line


def test_crop_line_leaves_narrow_lines_alone():
    assert library.crop_line('AB', 10) == 'AB'


def test_wrap_line_splits_at_width():
    chunks = library.wrap_line('ABCDEF', 2)
    assert [library.visible_width(c) for c in chunks] == [2, 2, 2]
    assert ''.join(library.strip_ansi(c) for c in chunks) == 'ABCDEF'


def test_wrap_line_repeats_codes_on_each_chunk():
    line = '\x1b[1;31mABCDEF'
    chunks = library.wrap_line(line, 3)
    assert len(chunks) == 2
    for chunk in chunks:
        assert chunk.startswith('\x1b[1;31m')


def test_wrap_line_short_line_is_unchanged():
    assert library.wrap_line('AB', 10) == ['AB']


def test_read_lines_strips_blank_edges(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('\n\n  \nHI\n\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, encoding='utf-8') == ['HI']


def test_read_lines_normalises_crlf(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'ONE\r\nTWO\r\n')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, encoding='utf-8') == ['ONE', 'TWO']


def test_read_lines_drops_bom(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'\xef\xbb\xbfHI\n')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, encoding='utf-8') == ['HI']


def test_read_lines_crops_by_default(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('ABCDEFGH\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, max_width=4) == ['ABCD']


def test_read_lines_wrap_mode(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('ABCDEFGH\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, max_width=4, crop_mode='wrap') == [
        'ABCD', 'EFGH']


def test_read_lines_none_mode_keeps_width(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('ABCDEFGH\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, max_width=4, crop_mode='none') == [
        'ABCDEFGH']


def test_read_lines_can_keep_trailing_padding(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('AB   \n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, strip_trailing=False) == ['AB   ']


def test_decode_uses_fallback_encoding():
    data = '█'.encode('cp437')
    assert library.decode(data, encoding='utf-8', fallbacks=['cp437']) == '█'


def test_decode_never_raises():
    data = bytes(range(256))
    assert isinstance(library.decode(data, encoding='utf-8',
                                    fallbacks=['cp437']), str)


def test_safe_name_sanitises():
    assert library.safe_name('../../etc/passwd') == 'etc-passwd'
    assert library.safe_name('my cool art') == 'my_cool_art'
    assert library.safe_name('..') is None
    assert library.safe_name('') is None
    assert library.safe_name(None) is None


def test_safe_name_removes_control_characters():
    assert library.safe_name('a\nb\x00c') == 'abc'


def test_max_file_size_is_enforced(tmp_path):
    (tmp_path / 'big.txt').write_text('x' * 5000, encoding='utf-8')
    (tmp_path / 'small.txt').write_text('ok', encoding='utf-8')
    idx = library.ArtIndex(['txt'], max_file_size=1000)
    idx.add_root(str(tmp_path))
    assert idx.rebuild() == 1


def test_rebuild_warns_on_missing_root(tmp_path):
    idx = library.ArtIndex(['txt'])
    idx.add_root(str(tmp_path / 'nope'))
    assert idx.rebuild() == 0


def test_rebuild_returns_count(art_dir):
    idx = library.ArtIndex(['txt', 'ans'])
    idx.add_root(art_dir)
    assert idx.rebuild() == 3


def test_index_skips_hidden_directories(tmp_path):
    hidden = tmp_path / '.git'
    hidden.mkdir()
    (hidden / 'x.txt').write_text('nope', encoding='utf-8')
    (tmp_path / 'y.txt').write_text('yes', encoding='utf-8')
    idx = library.ArtIndex(['txt'])
    idx.add_root(str(tmp_path))
    assert idx.rebuild() == 1


def test_arts_without_extension_are_found(art_dir):
    # the real collection has files with no suffix at all
    orphan = os.path.join(art_dir, 'supg00n')
    with open(orphan, 'w', encoding='utf-8') as handle:
        handle.write('art\n')
    idx = library.ArtIndex([''])
    idx.add_root(art_dir)
    assert idx.rebuild() >= 1