"""Tests for the ANSI-to-IRC translator."""

from pathlib import Path

import pytest

from tealc import library, translator


def test_needs_translation_detects_escapes():
    assert translator.needs_translation('\x1b[31mHI\x1b[0m')
    assert translator.needs_translation('\x1b]0;title\x07HI')
    assert not translator.needs_translation('plain art')
    assert not translator.needs_translation('\x031,4mIRC art\x0f')


def test_cursor_up_and_forward_build_one_row():
    lines, info = translator.translate(
        '\x1b[2CAB\n\x1b[A\x1b[4C█')
    assert lines == ['  AB█']
    assert info['height'] == 1


def test_cursor_home_and_absolute_position():
    lines, _info = translator.translate('AB\x1b[1;4HX')
    assert lines == ['AB X']


def test_carriage_return_overwrites_the_row():
    lines, _info = translator.translate('AB\rC')
    assert lines == ['CB']


def test_sgr_colours_survive_on_the_row():
    lines, _info = translator.translate('\x1b[31mR\x1b[32mG\x1b[0mW')
    assert lines == ['\x1b[31mR\x1b[32mG\x1b[0mW']
    assert '\x03' not in lines[0]


def test_bold_becomes_the_bright_colour_variant():
    lines, _info = translator.translate('\x1b[1;31;44mX')
    assert lines == ['\x1b[91;104mX']


def test_256_colour_is_not_folded_down():
    lines, _info = translator.translate('\x1b[38;5;196mR')
    assert lines == ['\x1b[38;5;196mR']


def test_truecolour_is_not_folded_down():
    lines, _info = translator.translate('\x1b[38;2;12;34;56mR')
    assert lines == ['\x1b[38;2;12;34;56mR']


def test_erase_to_end_of_line_removes_stale_cells():
    lines, _info = translator.translate(
        'ABCDE\x1b[3D\x1b[0KXY')
    assert lines == ['ABXY']


def test_private_and_oscs_are_dropped():
    lines, _info = translator.translate('\x1b[?25l\x1b]0;title\x07HI\x1b[?25h')
    assert lines == ['HI']


def test_blank_rows_inside_art_survive():
    lines, _info = translator.translate('TOP\n\nBOTTOM')
    assert lines == ['TOP', '', 'BOTTOM']


def test_read_lines_translates_ansi_file(tmp_path):
    path = tmp_path / 'packed.ans'
    path.write_bytes(
        b'\x1b[31mAB\n\x1b[A\x1b[3C\x1b[32m'
        + '█'.encode('utf-8') + b'\x1b[0m\n')
    art = library.ArtFile(str(path), 'packed', str(tmp_path))
    lines, report = library.inspect(art, encoding='utf-8')
    assert report['translated'] is True
    assert report['dialect'] == 'ansi'
    assert lines == ['\x1b[31mAB\x1b[0m \x1b[32m█']
    assert '\x1b[A' not in lines[0]


def test_native_mirc_art_is_not_translated(tmp_path):
    path = tmp_path / 'irc.txt'
    path.write_bytes(b'\x031,4HI\x0f\n')
    art = library.ArtFile(str(path), 'irc', str(tmp_path))
    lines, report = library.inspect(art, encoding='utf-8')
    assert report['translated'] is False
    assert lines == ['\x031,4HI\x0f']


def test_archived_ansi_art_renders_as_rows():
    path = (Path(__file__).resolve().parents[1]
            / 'arts/birdnetstream/ans/acid-100/ANSI-100.ANS')
    if not path.is_file():
        pytest.skip('full art archive not present')
    art = library.ArtFile(
        str(path), 'ans/acid-100/ANSI-100.ANS', str(path.parents[3]))
    lines, report = library.inspect(
        art, encoding='utf-8', fallbacks=['cp437', 'latin-1'], budget=460)
    assert report['translated'] is True
    assert report['lines'] > 100
    assert report['width'] <= 120
    assert not any('\x1b[A' in line or '\x1b[C' in line for line in lines)
    assert any('\x1b[' in line for line in lines)  # colours are kept
    assert all(len(line.encode('utf-8')) <= 460 for line in lines)
