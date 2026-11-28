"""Translate terminal ANSI art into IRC-ready rows.

ANSI scene files draw a screen with cursor movement: a row is written, the
cursor is sent back up with ``ESC[A``, and the next fragment is written at a
column offset with ``ESC[nC``. Sent to a channel unchanged, those escapes show
up as literal ``[A[41C`` text and every fragment lands on its own chat line.

This module replays the escapes onto a small virtual screen and renders the
result as plain, fixed-width rows. Cursor movement and erases are consumed,
while SGR colour codes are kept: irssi parses ANSI colours in message text and
can draw the full 256-colour (and, with ``colors_ansi_24bit``, truecolour)
palette. Folding those colours down to mIRC's 0-15 would throw most of the
artwork away.
"""

from __future__ import annotations

import re

#: CSI sequences: parameters, optional intermediates, final byte.
CSI = re.compile(r'\x1b\[([0-?]*)([ -/]*)([@-~])')

#: OSC strings (title changes and the like) end in BEL or ST.
OSC = re.compile(r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')

#: Single-byte escapes that carry no useful picture information.
SINGLE_ESC = re.compile(r'\x1b[@-Z\\-_]')

#: Any escape, used to decide whether a file needs translating at all.
ANY_ESC = re.compile(
    CSI.pattern + '|' + OSC.pattern + '|' + SINGLE_ESC.pattern
)

#: A colour is ``None`` (default), ``('idx', n)`` for ANSI 0-15,
#: ``('256', n)`` for the xterm palette, or ``('rgb', r, g, b)``.
#: Style: foreground, background, bold, underline, reverse, blink.
DEFAULT_STYLE = (None, None, False, False, False, False)


def _colour_param(colour, background=False):
    """Return the SGR parameters that select ``colour``."""
    if colour is None:
        return '49' if background else '39'
    kind = colour[0]
    if kind == 'idx':
        value = colour[1]
        if value < 8:
            return str((40 if background else 30) + value)
        return str((100 if background else 90) + value - 8)
    prefix = '48' if background else '38'
    if kind == '256':
        return f'{prefix};5;{colour[1]}'
    return f'{prefix};2;{colour[1]};{colour[2]};{colour[3]}'


def _effective(style):
    """Apply bold as the bright colour variant, as terminals do.

    Sending ``ESC[1m`` for every bold run costs bytes and makes irssi toggle a
    font attribute; the bright colour index gives the same look with one code
    and, unlike a bold toggle, survives line breaks.
    """
    fg, bg, bold, underline, reverse, blink = style
    if bold:
        if fg is not None and fg[0] == 'idx' and fg[1] < 8:
            fg = ('idx', fg[1] + 8)
        if bg is not None and bg[0] == 'idx' and bg[1] < 8:
            bg = ('idx', bg[1] + 8)
    return fg, bg, underline, reverse, blink


def _style_code(old, new):
    """Emit the SGR codes that turn ``old`` style into ``new``."""
    parts = []
    if new == DEFAULT_STYLE:
        return '\x1b[0m'
    old_fg, old_bg, old_ul, old_rev, old_blink = _effective(old)
    fg, bg, underline, reverse, blink = _effective(new)
    if fg != old_fg:
        parts.append(_colour_param(fg))
    if bg != old_bg:
        parts.append(_colour_param(bg, background=True))
    if underline != old_ul:
        parts.append('4' if underline else '24')
    if reverse != old_rev:
        parts.append('7' if reverse else '27')
    if blink != old_blink:
        parts.append('5' if blink else '25')
    if not parts:
        return ''
    return '\x1b[' + ';'.join(parts) + 'm'


class Screen:
    """A virtual terminal that remembers each written cell and its style."""

    def __init__(self, default_style=DEFAULT_STYLE):
        self.default_style = default_style
        self.cells = {}
        self.style = default_style
        self.row = 0
        self.col = 0
        self.saved = None
        self.width = 0
        self.height = 0

    # -- drawing --------------------------------------------------------
    def put(self, char):
        """Write one character at the cursor and advance it."""
        self.cells[(self.row, self.col)] = (char, self.style)
        self.col += 1
        self.width = max(self.width, self.col)
        self.height = max(self.height, self.row + 1)

    def newline(self):
        self.row += 1
        self.col = 0
        self.height = max(self.height, self.row + 1)

    def _erase_cell(self, row, col):
        self.cells.pop((row, col), None)

    def erase_line(self, mode=0):
        for (row, col) in list(self.cells):
            if row != self.row:
                continue
            if mode == 1 and col >= self.col:
                continue
            if mode == 0 and col < self.col:
                continue
            self._erase_cell(row, col)

    def erase_display(self, mode=0):
        for (row, col) in list(self.cells):
            if mode == 2 or (mode == 0 and row >= self.row) or (
                    mode == 1 and row <= self.row):
                if mode == 0 and row == self.row and col < self.col:
                    continue
                if mode == 1 and row == self.row and col >= self.col:
                    continue
                self._erase_cell(row, col)

    # -- escape handling -------------------------------------------------
    def sgr(self, params):
        """Apply a Select Graphic Rendition sequence to the cursor's style."""
        try:
            numbers = [int(part or 0) for part in params.split(';')]
        except ValueError:
            return
        if not numbers:
            numbers = [0]

        fg, bg, bold, underline, reverse, blink = self.style
        index = 0
        while index < len(numbers):
            code = numbers[index]
            if code == 0:
                fg, bg, bold, underline, reverse, blink = self.default_style
            elif code == 1:
                bold = True
            elif code in (21, 22):
                bold = False
            elif code == 3:
                underline = True  # irssi has no italics in art; underline reads
            elif code == 23:
                underline = False
            elif code == 4:
                underline = True
            elif code == 24:
                underline = False
            elif code == 5:
                blink = True
            elif code == 25:
                blink = False
            elif code == 7:
                reverse = True
            elif code == 27:
                reverse = False
            elif code == 39:
                fg = None
            elif code == 49:
                bg = None
            elif 30 <= code <= 37:
                fg = ('idx', code - 30)
            elif 90 <= code <= 97:
                fg = ('idx', code - 90 + 8)
            elif 40 <= code <= 47:
                bg = ('idx', code - 40)
            elif 100 <= code <= 107:
                bg = ('idx', code - 100 + 8)
            elif code in (38, 48):
                # 38;5;n (palette) or 38;2;r;g;b (truecolour)
                target = 'fg' if code == 38 else 'bg'
                if (index + 1 < len(numbers)
                        and numbers[index + 1] == 5
                        and index + 2 < len(numbers)):
                    value = ('256', numbers[index + 2])
                    index += 2
                elif (index + 4 < len(numbers)
                      and numbers[index + 1] == 2):
                    value = ('rgb', numbers[index + 2],
                             numbers[index + 3], numbers[index + 4])
                    index += 4
                else:
                    index += 1
                    continue
                if target == 'fg':
                    fg = value
                else:
                    bg = value
            index += 1
        self.style = (fg, bg, bold, underline, reverse, blink)

    def csi(self, match):
        """Act on one CSI sequence: cursor moves, erases or styling."""
        params, intermediates, final = match.groups()
        # private (``?25l``) and intermediate forms carry no picture data
        if intermediates or '?' in params:
            return
        try:
            numbers = [int(part) if part else 0 for part in params.split(';')]
        except ValueError:
            return
        first = numbers[0] if numbers else 1
        amount = max(1, first)

        if final == 'A':
            self.row = max(0, self.row - amount)
        elif final == 'B':
            self.row += amount
        elif final == 'C':
            self.col += amount
            self.width = max(self.width, self.col)
        elif final == 'D':
            self.col = max(0, self.col - amount)
        elif final == 'E':
            self.row += amount
            self.col = 0
        elif final == 'F':
            self.row = max(0, self.row - amount)
            self.col = 0
        elif final in ('G', '`'):
            self.col = max(0, first - 1)
        elif final in ('H', 'f'):
            self.row = max(0, first - 1)
            self.col = max(0, (numbers[1] if len(numbers) > 1 else 1) - 1)
            self.width = max(self.width, self.col)
            self.height = max(self.height, self.row + 1)
        elif final == 'J':
            self.erase_display(numbers[0] if numbers else 0)
        elif final == 'K':
            self.erase_line(numbers[0] if numbers else 0)
        elif final == 'm':
            self.sgr(params)
        elif final == 's':
            self.saved = (self.row, self.col)
        elif final == 'u' and self.saved is not None:
            self.row, self.col = self.saved
        self.height = max(self.height, self.row + 1)

    def feed(self, text):
        """Replay a decoded ANSI file onto the screen."""
        text = text.replace('\r\n', '\n')
        pos = 0
        size = len(text)
        while pos < size:
            char = text[pos]
            if char == '\x1b':
                match = CSI.match(text, pos)
                if match:
                    self.csi(match)
                    pos = match.end()
                    continue
                match = OSC.match(text, pos)
                if match:
                    pos = match.end()
                    continue
                match = SINGLE_ESC.match(text, pos)
                if match:
                    pos = match.end()
                    continue
                pos += 1
                continue
            if char == '\n':
                self.newline()
            elif char == '\r':
                self.col = 0
            elif char == '\t':
                self.col = (self.col // 8 + 1) * 8
                self.width = max(self.width, self.col)
            elif ord(char) >= 0x20 and ord(char) != 0x7f:
                self.put(char)
            pos += 1

    # -- output ----------------------------------------------------------
    def render(self):
        """Turn the screen into IRC rows.

        :return: ``(lines, info)`` where ``info`` holds the screen width and
            the number of rows that survived trimming
        """
        lines = []
        width = max((col for _, col in self.cells), default=-1) + 1
        for row in range(self.height):
            cells = [
                self.cells.get((row, col), (' ', self.default_style))
                for col in range(width)
            ]
            # trailing plain padding would only wrap into extra chat lines
            while cells and cells[-1] == (' ', self.default_style):
                cells.pop()
            if not cells:
                lines.append('')
                continue
            parts = []
            style = self.default_style
            for char, cell_style in cells:
                if cell_style != style:
                    parts.append(_style_code(style, cell_style))
                    style = cell_style
                parts.append(char)
            lines.append(''.join(parts))

        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        return lines, {'width': width, 'height': len(lines)}


def needs_translation(text):
    """Whether ``text`` still contains terminal escapes."""
    return bool(ANY_ESC.search(text or ''))


def translate(text):
    """Replay ANSI art onto a virtual screen and render it as IRC rows.

    :return: ``(lines, info)``; see :meth:`Screen.render`
    """
    screen = Screen()
    screen.feed(text)
    return screen.render()
