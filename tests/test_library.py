"""Tests for the art library: indexing, matching, decoding, cropping."""

import codecs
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


def test_trim_line_cuts_at_whole_characters():
    assert library.trim_line('ab cd ef gh', 4) == ('ab c', True)


def test_trim_line_keeps_colour_code_whole():
    assert library.trim_line('\x031,4abcdef', 6) == ('\x031,4ab', True)


def test_trim_line_keeps_ansi_sequence_whole():
    assert library.trim_line('\x1b[31mabcdef', 7) == ('\x1b[31mab', True)


def test_trim_line_keeps_reset_code_whole():
    assert library.trim_line('\x0eabc', 1) == ('\x0e', True)


def test_trim_line_never_splits_multibyte_character():
    assert library.trim_line('█████', 7) == ('██', True)


def test_trim_line_under_budget_is_unchanged():
    assert library.trim_line('abc', 10) == ('abc', False)


def test_trim_line_zero_budget_is_disabled():
    assert library.trim_line('abc', 0) == ('abc', False)


def test_read_lines_keeps_blank_rows(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('\n\n  \nHI\n\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, encoding='utf-8') == ['', '', '', 'HI']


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


def test_read_lines_keeps_full_width(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('ABCDEFGH\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art) == ['ABCDEFGH']


def test_read_lines_strips_trailing_padding(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_text('AB   \n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art) == ['AB']


def test_read_lines_strips_wide_trailing_padding(tmp_path):
    # 110 trailing spaces on an otherwise short row must not make the sent
    # line wrap into an extra screen row in the client
    path = tmp_path / 'a.txt'
    path.write_text('░' * 20 + ' ' * 200 + '\n', encoding='utf-8')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    lines = library.read_lines(art, budget=460)
    assert lines == ['░' * 20 + '\x0f']


def test_read_lines_budget_trims_and_resets(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'\x031,4' + '█'.encode() * 10 + b'\x0eAB\n')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    lines, report = library.inspect(art, budget=20)
    assert report['trimmed'] == 1
    assert len(lines) == 1
    assert lines[0] == '\x031,4' + '█' * 5 + '\x0f'
    assert len(lines[0].encode('utf-8')) <= 20


def test_decode_uses_fallback_encoding():
    # three stray bytes is past the "damaged UTF-8" allowance, so the
    # fallback charsets get scored
    data = '███'.encode('cp437')
    assert library.decode(data, encoding='utf-8', fallbacks=['cp437']) == '███'


def test_plain_file_with_two_strays_is_damaged_utf8():
    # valid UTF-8 plus two stray bytes: 0x80 is the cp1252 euro sign, 0x81
    # is undefined in cp1252 and is dropped
    text, report = library.convert('café '.encode('utf-8') + b'\x80\x81')
    assert report['branch'] == 'stray-hybrid'
    assert report['utf8_strays'] == 2
    assert report['utf8_multibyte'] == 1
    assert text == 'café €'


def test_convert_reports_the_irc_hybrid_branch():
    data = b'\x031,1 \x037,4' + b'\xa6' * 5 + b'\x031,1 '
    text, report = library.convert(data)
    assert report['branch'] == 'irc-hybrid'
    assert report['encoding'] == library.IRC_HYBRID
    assert report['dialect'] == 'irc'
    assert report['utf8_strays'] == 5
    assert text == '\x031,1 \x037,4' + '¦' * 5 + '\x031,1 '


def test_convert_reports_scores_on_the_scored_branch():
    data = '█▓▒░ ▄▀'.encode('cp437')
    _text, report = library.convert(data)
    assert report['branch'] == 'scored'
    assert report['encoding'] == 'cp437'
    assert report['scores']['cp437'] > report['scores']['latin-1']


def test_sauce_record_is_stripped():
    art = b'\x1b[1mART'
    sauce = b'SAUCE00' + b'\x00' * 121
    text, report = library.convert(art + sauce)
    assert report['sauce_bytes'] == 128
    assert text == '\x1b[1mART'  # escape kept as-is; SAUCE gone


def test_sauce_eof_marker_and_comment_block_go_too():
    art = b'ART'
    comment = b'COMNT' + b'x' * 64
    record = bytearray(b'SAUCE00' + b'\x00' * 121)
    record[104] = 1  # one 64-byte comment block
    _text, report = library.convert(art + b'\x1a' + comment + bytes(record))
    assert report['sauce_bytes'] == 1 + 5 + 64 + 128


def test_visible_width_ignores_mirc_codes():
    assert library.visible_width('\x031,4HI\x0f') == 2
    assert library.visible_width('\x0393,27HI\x03') == 2
    assert library.visible_width('\x0eHI') == 2


def test_ansi_escapes_pass_through_unchanged():
    assert library.decode(b'\x1b[31;43mX\x1b[0m') == '\x1b[31;43mX\x1b[0m'


def test_background_only_colour_gets_default_foreground():
    text, report = library.convert(b'\x03,1X')
    assert text == '\x030,1X'
    assert report['bg_fixed'] == 1
    assert library.visible_width(text) == 1


def test_read_lines_fixes_bare_background_codes(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'\x03,1X\n')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, budget=460) == ['\x030,1X\x0f']


def test_inspect_returns_lines_and_report(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'ONE\r\nTWO\r\n')
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    lines, report = library.inspect(art, encoding='utf-8')
    assert lines == ['ONE', 'TWO']
    assert report['branch'] == 'strict'
    assert report['lines'] == 2
    assert report['width'] == 3
    assert report['trimmed'] == 0


def test_decode_never_raises():
    data = bytes(range(256))
    assert isinstance(library.decode(data, encoding='utf-8',
                                    fallbacks=['cp437']), str)


def test_detect_utf8_with_bom():
    data = b'\xef\xbb\xbfHI\n'
    assert library.detect_encoding(data) == 'utf-8-sig'
    assert library.decode(data) == 'HI\n'


def test_detect_utf16_with_bom():
    data = 'HI\r\n'.encode('utf-16')
    assert library.detect_encoding(data) == 'utf-16'
    assert library.decode(data) == 'HI\r\n'


def test_detect_utf16_be_with_bom():
    data = codecs.BOM_UTF16_BE + 'HI'.encode('utf-16-be')
    assert library.detect_encoding(data) == 'utf-16'
    assert library.decode(data) == 'HI'


def test_detect_utf32_with_bom():
    data = 'HI'.encode('utf-32')
    assert library.detect_encoding(data) == 'utf-32'
    assert library.decode(data) == 'HI'


def test_detect_utf16_without_bom():
    assert library.decode('HELLO'.encode('utf-16-le')) == 'HELLO'
    assert library.decode('HELLO'.encode('utf-16-be')) == 'HELLO'


def test_detect_utf32_without_bom():
    assert library.decode('HELLO'.encode('utf-32-le')) == 'HELLO'
    assert library.decode('HELLO'.encode('utf-32-be')) == 'HELLO'


def test_detect_latin1_prose_over_cp437():
    data = 'Café naïve'.encode('latin-1')
    assert library.decode(data) == 'Café naïve'


def test_detect_cp437_art_over_latin1():
    data = '█▓▒░ ▄▀'.encode('cp437')
    assert library.decode(data) == '█▓▒░ ▄▀'


def test_mirc_art_reads_8bit_bytes_as_cp1252():
    # mIRC-coloured art comes from Windows: 0xa6 is ¦, not cp437's ª
    data = b'\x031,1 \x037,4' + b'\xa6' * 5 + b'\x031,1 '
    assert library.detect_encoding(data) == library.IRC_HYBRID
    assert library.decode(data) == '\x031,1 \x037,4' + '¦' * 5 + '\x031,1 '


def test_mirc_art_keeps_utf8_and_fills_strays():
    # valid UTF-8 sequences win; a stray 0x80 is the cp1252 euro sign
    data = b'\x034 PAID \xe2\x96\x88 \x80 \x0f'
    assert library.decode(data) == '\x034 PAID █ € \x0f'


def test_ansi_art_stays_cp437():
    data = b'\x1b[1m' + '░▒'.encode('cp437')
    # cp437 glyphs and the SGR escape both survive untouched
    assert library.decode(data) == '\x1b[1m░▒'


def test_c1_codepoints_map_back_to_cp1252():
    # a latin-1 pass-through of cp1252 bytes leaves U+0080-U+009F behind
    assert library.decode('x\u0080y'.encode('utf-8')) == 'x€y'


def test_junk_controls_are_dropped_but_formatting_stays():
    assert library.decode(b'a\x0bb\x7fc') == 'abc'
    # the ANSI reset is left as-is, and mIRC's own \x0e reset survives too
    assert library.decode(b'\x02\x031,4x\x0e\x1b[0m') == '\x02\x031,4x\x0e\x1b[0m'


def test_read_lines_utf16_file(tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes('ONE\r\nTWO\r\n'.encode('utf-16'))
    art = library.ArtFile(str(path), 'a', str(tmp_path))
    assert library.read_lines(art, encoding='utf-8') == ['ONE', 'TWO']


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