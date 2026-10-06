"""Indexing and reading of ASCII/ANSI art files.

The library walks the configured art directory, keeps a searchable index of
everything it finds, and knows how to turn a file into lines that are safe to
put on IRC (decoded, width-cropped, ANSI-aware).
"""

from __future__ import annotations

import codecs
import logging
import os
import re
import threading
import unicodedata

LOGGER = logging.getLogger('tealc.library')

#: Matches an ANSI escape sequence (CSI and OSC forms), used when measuring or
#: cropping lines: these take no columns on a real terminal, but they do count
#: as characters when a line is encoded to UTF-8 for the wire.
ANSI_SEQUENCE = re.compile(
    r'\x1b\[[0-?]*[ -/]*[@-~]'  # CSI ... final byte
    r'|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)'  # OSC ... BEL or ST
    r'|\x1b[@-Z\\-_]'  # Fe sequences
)

#: Characters that ANSI art uses as "padding" for background colours. They are
#: significant to a viewer, so they are never stripped.
PADDING = ' \t'

#: Characters that mIRC drops or renders as nothing.
INVISIBLE = re.compile('[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]')


#: Extensions stripped from a file name when it is shown or searched, so
#: ``fire.ANS`` and ``fire.txt`` are both just "fire".
DEFAULT_EXTENSIONS = ('txt', 'ans', 'asc', 'ansii', 'nfo', 'diz', 'acm')


class ArtFile:
    """One art file on disk, with a searchable name."""

    __slots__ = ('path', 'relpath', 'name', 'folder', 'size', 'mtime')

    def __init__(self, path, relpath, root, extensions=None):
        if extensions is None:
            extensions = DEFAULT_EXTENSIONS
        self.path = path
        self.relpath = relpath
        self.name = _strip_known_extension(
            os.path.basename(relpath), extensions)
        # parent folder relative to the root, e.g. "ans/fire-34"
        parent = os.path.dirname(relpath)
        self.folder = parent.replace(os.sep, '/')
        try:
            stat = os.stat(path)
        except OSError:
            self.size = 0
            self.mtime = 0.0
        else:
            self.size = stat.st_size
            self.mtime = stat.st_mtime

    @property
    def display(self):
        """Name to show in search results: relative path, no file extension."""
        return '/'.join(part for part in (self.folder, self.name) if part)

    def __repr__(self):
        return f'<ArtFile {self.display}>'


def _strip_known_extension(filename, extensions=DEFAULT_EXTENSIONS):
    """Strip a trailing art extension, so ``fire.ANS`` and ``fire.ans`` match."""
    known = {
        ext.lower().lstrip('.')
        for ext in extensions
        if ext and ext.strip('.')
    }
    root, ext = os.path.splitext(filename)
    if not root:
        # dotfiles like ".profile" keep their name
        return filename
    if ext.lower().lstrip('.') in known:
        return root
    return filename


def normalize(text):
    """Fold text down to lowercase alphanumerics for fuzzy matching."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', '', text.lower())


def visible_width(text):
    """Column count of a line, ignoring ANSI and mIRC formatting codes."""
    width = 0
    pos = 0
    for match in ZERO_WIDTH.finditer(text):
        width += len(INVISIBLE.sub('', text[pos:match.start()]))
        pos = match.end()
    width += len(INVISIBLE.sub('', text[pos:]))
    return width


def strip_ansi(text):
    """Remove every ANSI escape sequence from a line."""
    return ANSI_SEQUENCE.sub('', text)


def crop_line(line, width):
    """Trim a line to ``width`` visible columns, keeping escape sequences."""
    if width <= 0:
        return line
    out = []
    columns = 0
    pos = 0
    for match in ZERO_WIDTH.finditer(line):
        chunk = line[pos:match.start()]
        if columns + visible_width(chunk) > width:
            out.append(_truncate(chunk, width - columns))
            pos = match.start()
            break
        out.append(chunk)
        out.append(match.group(0))
        columns += visible_width(chunk)
        pos = match.end()
    else:
        out.append(_truncate(line[pos:], width - columns))
    return ''.join(out)


def _truncate(chunk, columns):
    if columns <= 0:
        return ''
    if visible_width(chunk) <= columns:
        return chunk
    out = []
    used = 0
    for char in chunk:
        if INVISIBLE.match(char):
            out.append(char)
            continue
        if used >= columns:
            break
        out.append(char)
        used += 1
    return ''.join(out)


def _tokenize(line):
    """Split a line into ``(is_escape, text)`` tokens.

    Escape sequences are their own tokens so callers can move them around
    without counting them as columns.
    """
    tokens = []
    pos = 0
    for match in ZERO_WIDTH.finditer(line):
        if match.start() > pos:
            tokens.append((False, line[pos:match.start()]))
        tokens.append((True, match.group(0)))
        pos = match.end()
    if pos < len(line):
        tokens.append((False, line[pos:]))
    return tokens


def wrap_line(line, width):
    """Split a too-wide line into several lines of at most ``width`` columns.

    Escape sequences are re-emitted at the start of every chunk, so a colour
    or attribute set mid-line keeps applying to the truncated remainder.
    """
    if width <= 0 or visible_width(line) <= width:
        return [line]

    chunks = []
    current = []
    columns = 0
    # escape sequences seen so far: re-emitted at the head of every chunk so
    # colours set before the split keep applying to the remainder
    active = ''

    def flush():
        nonlocal current, columns
        if current:
            chunks.append(''.join(current))
            current = []
            columns = 0

    for is_escape, text in _tokenize(line):
        if is_escape:
            if columns == 0:
                # line boundary: keep only the tail of the active styling
                current.append(text)
            else:
                flush()
                current.append(active + text)
            active += text
            continue
        for char in text:
            if INVISIBLE.match(char):
                current.append(char)
                continue
            if columns == width:
                flush()
                current.append(active)
            current.append(char)
            columns += 1
    flush()
    return chunks


class ArtIndex:
    """A searchable index of art files under one or more directories."""

    def __init__(self, extensions, max_file_size=1024 * 1024):
        # an empty entry means "files with no extension at all", which the real
        # collection is full of
        self.extensions = tuple(
            ext.lower().lstrip('.') for ext in extensions
        )
        self.wanted = frozenset(
            ext for ext in self.extensions if ext
        )
        self.match_extensionless = '' in self.extensions
        self.max_file_size = max_file_size
        self._lock = threading.Lock()
        self._by_key = {}
        self._files = []
        self.roots = []

    # -- building ------------------------------------------------------
    def add_root(self, root):
        """Add a directory to scan on the next :meth:`rebuild`."""
        path = os.path.abspath(os.path.expanduser(root))
        if path not in self.roots:
            self.roots.append(path)
        return path

    def rebuild(self):
        """Rescan every root and rebuild the index.

        :return: the number of indexed files
        """
        by_key = {}
        files = []
        for root in self.roots:
            if not os.path.isdir(root):
                LOGGER.warning('art directory does not exist: %s', root)
                continue
            for path, relpath in self._walk(root):
                art = ArtFile(path, relpath, root, self.extensions)
                if art.size > self.max_file_size:
                    continue
                files.append(art)
                key = normalize(art.display)
                # first one wins, so root order decides precedence
                by_key.setdefault(key, art)
        with self._lock:
            self._by_key = by_key
            self._files = files
        return len(files)

    def _walk(self, root):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            # skip index/listing files that some mirrors drop in
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith('.') and d.lower() != '__pycache__'
            ]
            for filename in sorted(filenames):
                ext = os.path.splitext(filename)[1].lower().lstrip('.')
                if ext:
                    if ext not in self.wanted:
                        continue
                elif not self.match_extensionless:
                    continue
                path = os.path.join(dirpath, filename)
                relpath = os.path.relpath(path, root)
                yield path, relpath

    # -- querying ------------------------------------------------------
    def __len__(self):
        with self._lock:
            return len(self._files)

    @property
    def files(self):
        with self._lock:
            return list(self._files)

    def get(self, name):
        """Look up one file by name, path, or normalized form.

        :return: an :class:`ArtFile`, or ``None``
        """
        if not name:
            return None
        name = name.strip().strip('"\'').replace(os.sep, '/')

        # Exact display path first. normalize() strips punctuation, so a file
        # named "----------------" normalizes to "" and would be unreachable
        # by the fuzzy lookups below.
        with self._lock:
            for art in self._files:
                if art.display.lower() == name.lower():
                    return art

        # "nina.txt" should find "nina"
        stem = _strip_known_extension(os.path.basename(name), self.extensions)
        candidates = [name]
        if stem != os.path.basename(name):
            parent = os.path.dirname(name)
            candidates.append('/'.join(p for p in (parent, stem) if p))
        with self._lock:
            for candidate in candidates:
                hit = self._by_key.get(normalize(candidate))
                if hit is not None:
                    return hit
        # fall back to a suffix of a known path, e.g. "fire/flame"
        for candidate in candidates:
            key = normalize(candidate)
            if not key:
                continue
            with self._lock:
                for art in self._files:
                    if normalize(art.display).endswith(key):
                        return art
        return None

    def search(self, query, limit=8, depth=2):
        """Search the index.

        :param query: space-separated terms; all terms must match
        :param limit: maximum number of results
        :param depth: how many path components count as searchable "tags"
        :return: a list of :class:`ArtFile`, best match first
        """
        terms = [normalize(t) for t in (query or '').split() if t.strip()]
        terms = [t for t in terms if t]
        if not terms:
            return []
        limit = max(1, int(limit or 1))

        with self._lock:
            candidates = list(self._files)

        scored = []
        for art in candidates:
            score = self._score(art, terms, depth)
            if score is not None:
                scored.append((score, art.display.lower(), art))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [art for _, _, art in scored[:limit]]

    def _score(self, art, terms, depth):
        """Score one file against every term, or return ``None`` if any miss.

        Scoring favours, in order: exact name, name prefix, name substring,
        folder/tag match, then a loose match anywhere in the display path.
        """
        name = normalize(art.name)
        folder = normalize(art.folder)
        whole = normalize(art.display)
        total = 0
        for term in terms:
            best = None
            if name == term:
                best = 100
            elif name.startswith(term):
                best = 70 - min(len(name) - len(term), 20)
            elif term in name:
                best = 40
            elif folder and (term in folder or _in_tags(art, term, depth)):
                best = 25
            elif term in whole:
                best = 10
            if best is None:
                return None
            total += best
        return total


def _in_tags(art, term, depth):
    """Check whether ``term`` matches one of the art's top-level tags."""
    if depth <= 0:
        return False
    parts = art.folder.split('/')[:depth]
    for part in parts:
        if normalize(part) == term:
            return True
    return False


#: Byte order marks, longest first: the UTF-32 LE mark starts with the
#: UTF-16 LE mark, so it must be checked earlier. The ``utf-16``/``utf-32``
#: codecs read the byte order back off the mark and strip it themselves,
#: and ``utf-8-sig`` drops the UTF-8 mark.
_BYTE_ORDER_MARKS = (
    (codecs.BOM_UTF32_LE, 'utf-32'),
    (codecs.BOM_UTF32_BE, 'utf-32'),
    (codecs.BOM_UTF8, 'utf-8-sig'),
    (codecs.BOM_UTF16_LE, 'utf-16'),
    (codecs.BOM_UTF16_BE, 'utf-16'),
)

#: Control characters that are meaningful in art: ESC starts ANSI sequences,
#: BEL terminates OSC strings, tab and line feeds are whitespace.
_HARMLESS_CONTROLS = frozenset('\t\n\r\x1b\x07')

#: mIRC formatting marks in raw bytes: colour codes (\x03fg,bg) and the
#: attribute toggles (bold, reset, monospace, reverse, italic, strikethrough,
#: underline).
_MIRC_MARK = re.compile(rb'\x03[0-9,]|[\x02\x0f\x11\x16\x1d\x1e\x1f]')

#: mIRC formatting codes in decoded text: they take no columns on a client,
#: so they must not count when measuring or cropping lines.
_MIRC_SEQUENCE = re.compile(
    r'\x03(?:[0-9]{1,2}(?:,[0-9]{1,2})?)?'  # colour: \x03, \x03fg, \x03fg,bg
    r'|[\x02\x0f\x11\x16\x1d\x1e\x1f]'  # attribute toggles
)

#: Everything that occupies no columns on an IRC client: ANSI escapes and
#: mIRC formatting codes.
ZERO_WIDTH = re.compile(ANSI_SEQUENCE.pattern + '|' + _MIRC_SEQUENCE.pattern)

#: ANSI escape introducer.
_ANSI_MARK = re.compile(rb'\x1b\[')

#: Pseudo-encoding for IRC-native art: UTF-8 where the bytes are valid UTF-8,
#: cp1252 for the stray bytes — the way IRC clients have always read mixed
#: art. mIRC-era files are Windows files, so the 8-bit dialect is cp1252,
#: never CP437.
IRC_HYBRID = 'utf-8+cp1252'

#: Controls worth putting on the wire: the mIRC formatting codes, ANSI's ESC,
#: BEL (OSC terminator) and whitespace. Everything else below 0x20 is junk
#: that some clients render as boxes.
_WIRE_CONTROLS = frozenset('\x02\x03\x07\x0f\x11\x16\x1b\x1d\x1e\x1f\t\n\r')


def _dialect(data):
    """Guess the art dialect from its markup: ``irc``, ``ansi`` or ``plain``.

    mIRC-coloured pieces come from Windows IRC clients, so their 8-bit bytes
    are cp1252; ANSI-escaped pieces come from DOS, so theirs are CP437.
    """
    if _MIRC_MARK.search(data) and not _ANSI_MARK.search(data):
        return 'irc'
    if _ANSI_MARK.search(data):
        return 'ansi'
    return 'plain'


#: ANSI SGR colour parameter -> mIRC colour number. The classic 8 map to the
#: dark half of the IRC palette, the bright 8 to the light half.
_ANSI_TO_MIRC = {
    30: 1, 31: 5, 32: 3, 33: 7, 34: 2, 35: 6, 36: 10, 37: 15,
    90: 14, 91: 4, 92: 9, 93: 8, 94: 12, 95: 13, 96: 11, 97: 0,
}

#: ANSI SGR attribute parameter -> the mIRC formatting character.
_ANSI_TOGGLES = {
    1: '\x02',   # bold
    3: '\x1d',   # italic
    4: '\x1f',   # underline
    7: '\x16',   # reverse
    9: '\x1e',   # strikethrough
}

#: An SGR sequence (colour/attribute) and a cursor-forward sequence.
_SGR = re.compile(r'\x1b\[([0-9;]*)m')
_CURSOR_FORWARD = re.compile(r'\x1b\[([0-9]*)C')


def _vt_colors(text):
    """Translate VT100/ANSI colour escapes into mIRC formatting codes.

    IRC clients speak \\x03 colours; SGR colour and attribute sequences
    become their \\x03 equivalents, cursor-forward becomes spaces, and every
    other escape (cursor movement, window ops) is dropped: none of it means
    anything in a chat message.

    :return: ``(text, translated_count)``
    """
    translated = 0
    fg = None
    bg = None

    def sgr(match):
        nonlocal translated, fg, bg
        translated += 1
        params = [
            p for p in match.group(1).split(';') if p != ''
        ] or ['0']
        out = []
        changed = False
        for param in params:
            code = int(param)
            if code == 0:
                out.append('\x0f')
                fg = None
                bg = None
            elif code == 5:  # blink: no mIRC equivalent
                continue
            elif code in (22, 23, 24, 25, 27, 29):
                out.append('\x0f')
            elif code in _ANSI_TOGGLES:
                out.append(_ANSI_TOGGLES[code])
            elif code == 39:  # default foreground
                fg = None
                changed = True
            elif code == 49:  # default background
                bg = None
                changed = True
            elif code in _ANSI_TO_MIRC:
                fg = _ANSI_TO_MIRC[code]
                changed = True
            elif 40 <= code <= 47:
                bg = _ANSI_TO_MIRC[code - 10]
                changed = True
            elif 100 <= code <= 107:
                bg = _ANSI_TO_MIRC[code - 10]
                changed = True
        if changed:
            # mIRC needs a foreground before a background; with none set,
            # fall back to the client default (black)
            if fg is None and bg is not None:
                fg = 1
            if fg is not None and bg is not None:
                out.append('\x03%d,%d' % (fg, bg))
            elif fg is not None:
                out.append('\x03%d' % fg)
            else:
                out.append('\x03')
        return ''.join(out)

    text = _SGR.sub(sgr, text)
    text = _CURSOR_FORWARD.sub(
        lambda match: ' ' * int(match.group(1) or 1), text)
    text = ANSI_SEQUENCE.sub('', text)
    return text, translated


def _wire_wrap(line, limit):
    """Truncate a line to fit the IRC byte budget.

    A PRIVMSG payload is capped (~460 bytes once the hostmask and target
    are paid for); whatever does not fit is silently cut by the sender.
    Truncating at the budget keeps the line as a single message instead of
    splitting it across several. Formatting codes count toward the budget:
    they travel on the wire too.

    :return: ``(pieces, split_count)``
    """
    if limit <= 0 or len(line.encode('utf-8')) <= limit:
        return [line], 0

    out = []
    current_bytes = 0
    pos = 0
    while pos < len(line):
        mark = _MIRC_SEQUENCE.match(line, pos)
        if mark:
            code = mark.group(0)
            code_bytes = len(code.encode('utf-8'))
            if current_bytes + code_bytes > limit:
                break
            out.append(code)
            current_bytes += code_bytes
            pos = mark.end()
            continue
        char = line[pos]
        char_bytes = len(char.encode('utf-8'))
        if current_bytes + char_bytes > limit:
            break
        out.append(char)
        current_bytes += char_bytes
        pos += 1
    return [''.join(out)], 0


def _hybrid(data, fallback='cp1252'):
    """Decode UTF-8 sequence-by-sequence; invalid bytes go through cp1252."""
    out = []
    pos = 0
    size = len(data)
    while pos < size:
        byte = data[pos]
        if byte < 0x80:
            out.append(chr(byte))
            pos += 1
            continue
        for length in (4, 3, 2):
            try:
                out.append(data[pos:pos + length].decode('utf-8'))
            except UnicodeDecodeError:
                continue
            pos += length
            break
        else:
            # stray byte: cp1252's few undefined slots are dropped, not shown
            out.append(bytes([byte]).decode(fallback, errors='ignore'))
            pos += 1
    return ''.join(out)


def _sanitize(text):
    """Make decoded text safe to write to IRC.

    C1 codepoints (U+0080-U+009F) are never legitimate wire content: they are
    what a latin-1 pass-through made of cp1252 bytes, so they map back to the
    cp1252 glyphs (or vanish for the handful of undefined slots). Junk C0
    controls and DEL are dropped; the mIRC/ANSI formatting codes stay.

    :return: ``(clean_text, c1_mapped, junk_dropped)``
    """
    mapped = 0
    dropped = 0
    out = []
    for char in text:
        code = ord(char)
        if 0x80 <= code <= 0x9F:
            glyph = bytes([code]).decode('cp1252', errors='ignore')
            if glyph:
                out.append(glyph)
                mapped += 1
            else:
                dropped += 1
        elif code < 0x20 or code == 0x7F:
            if char in _WIRE_CONTROLS:
                out.append(char)
            else:
                dropped += 1
        else:
            out.append(char)
    return ''.join(out), mapped, dropped


def _utf8_scan(data):
    """Count UTF-8 damage: ``(stray bytes, valid multibyte sequences)``."""
    strays = 0
    multibyte = 0
    pos = 0
    size = len(data)
    while pos < size:
        if data[pos] < 0x80:
            pos += 1
            continue
        for length in (4, 3, 2):
            try:
                data[pos:pos + length].decode('utf-8')
            except UnicodeDecodeError:
                continue
            multibyte += 1
            pos += length
            break
        else:
            strays += 1
            pos += 1
    return strays, multibyte


def _strip_sauce(data):
    """Cut a trailing SAUCE metadata record, if one is there.

    ANSI scene files end with a 128-byte SAUCE record (``SAUCE00`` magic),
    optionally preceded by a COMNT comment block and a ^Z EOF marker. Played
    as art, that record is a screenful of garbage.

    :return: ``(art_bytes, stripped_count)``
    """
    if len(data) < 128 or data[-128:-121] != b'SAUCE00':
        return data, 0
    cut = len(data) - 128
    comments = data[cut + 104]
    block = 5 + 64 * comments
    if comments and cut >= block and data[cut - block:cut - block + 5] == b'COMNT':
        cut -= block
    if cut > 0 and data[cut - 1:cut] == b'\x1a':
        cut -= 1
    return data[:cut], len(data) - cut


def _nul_pattern(sample, step, nul_mods, char_mod):
    """Check a fixed-width charset's NUL signature in raw bytes.

    UTF-16/32 store ASCII as the character byte plus one or three NULs, so
    the bytes at the NUL offsets are almost all zero while the bytes at the
    character offset almost never are.
    """
    for mod in nul_mods:
        positions = sample[mod::step]
        if len(positions) < 2 or positions.count(0) / len(positions) < 0.9:
            return False
    positions = sample[char_mod::step]
    return len(positions) >= 2 and positions.count(0) / len(positions) < 0.1


def _guess_wide(data):
    """Spot BOM-less UTF-16/32 by its alternating NUL bytes, or ``None``."""
    sample = data[:512]
    if len(sample) >= 8:
        # UTF-32 first: three NULs per character would also satisfy parts of
        # the UTF-16 test.
        if _nul_pattern(sample, 4, (1, 2, 3), 0):
            return 'utf-32-le'
        if _nul_pattern(sample, 4, (0, 1, 2), 3):
            return 'utf-32-be'
    if len(sample) >= 4:
        if _nul_pattern(sample, 2, (1,), 0):
            return 'utf-16-le'
        if _nul_pattern(sample, 2, (0,), 1):
            return 'utf-16-be'
    return None


def _score_text(text):
    """Grade a decoding: mojibake is penalised, the art repertoire rewarded.

    CP437 art decodes to box-drawing and block glyphs; the same bytes read
    as latin-1 come out as control characters and stray symbols, and latin-1
    prose read as CP437 comes out as Greek and maths symbols, so the genuine
    charset scores highest.
    """
    score = 0
    for char in text:
        if char in _HARMLESS_CONTROLS:
            continue
        code = ord(char)
        if char == '\ufffd':
            score -= 5
        elif unicodedata.category(char) in ('Cc', 'Cf'):
            score -= 10
        elif 0x2500 <= code <= 0x25FF:
            # box drawing, block elements, geometric shapes: CP437 art
            score += 2
        elif 0x0370 <= code <= 0x03FF or 0x2200 <= code <= 0x22FF:
            # Greek letters and maths symbols: what CP437 makes of latin-1
            # prose (é -> Θ, ï -> ∩), so they hint at a wrong decoding
            score -= 1
    return score


def _detect(data, encoding, fallbacks, report):
    """Pick the charset of one file's bytes, recording why in ``report``.

    Every file is judged on its own bytes, in order:

    * a byte order mark is authoritative (UTF-8/16/32, either byte order)
    * BOM-less UTF-16/32 shows up as alternating NUL bytes
    * bytes that decode cleanly under the primary encoding are that encoding
    * mIRC-coloured art reads as UTF-8 with cp1252 strays (:data:`IRC_HYBRID`)
    * a plain file with one or two stray bytes is UTF-8 with strays too
    * otherwise the best-scoring of the fallback charsets wins

    :return: an encoding name suitable for ``bytes.decode``, or
        :data:`IRC_HYBRID`
    """
    if not data:
        report['branch'] = 'empty'
        return encoding

    for mark, name in _BYTE_ORDER_MARKS:
        if data.startswith(mark):
            report['branch'] = 'bom'
            return name

    wide = _guess_wide(data)
    if wide is not None:
        try:
            data.decode(wide)
        except UnicodeDecodeError:
            pass
        else:
            report['branch'] = 'wide'
            return wide

    try:
        data.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        pass
    else:
        report['branch'] = 'strict'
        return encoding

    dialect = report['dialect']
    if dialect == 'irc':
        report['branch'] = 'irc-hybrid'
        return IRC_HYBRID
    # a couple of stray bytes make the file damaged UTF-8, not a CP437 one;
    # ANSI art is excluded: its high bytes are genuinely CP437, however few
    if dialect == 'plain' and report['utf8_strays'] <= 2:
        report['branch'] = 'stray-hybrid'
        return IRC_HYBRID

    best = None
    for candidate in dict.fromkeys(fallbacks):
        if candidate == encoding:
            continue
        try:
            text = data.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
        score = _score_text(text)
        report['scores'][candidate] = score
        if best is None or score > best[1]:
            best = (candidate, score)
    if best is not None:
        report['branch'] = 'scored'
        return best[0]
    report['branch'] = 'last-resort'
    return 'latin-1'


def convert(data, encoding='utf-8', fallbacks=('cp437', 'latin-1')):
    """Decode art bytes into text, and report every decision made.

    :return: ``(text, report)`` where the report names the branch of the
        converter that produced the text and the counters behind it:
        ``branch``, ``encoding``, ``dialect``, ``size``, ``sauce_bytes``,
        ``utf8_strays``, ``utf8_multibyte``, ``mirc_marks``, ``ansi_marks``,
        ``scores``, ``c1_mapped``, ``junk_dropped``, ``vt_mapped`` (ANSI
        colour escapes translated to mIRC codes), ``fffd`` (replacement
        chars in the output) and ``errors`` (strays + replacement chars:
        the headline decode-error count)
    """
    size = len(data)
    data, stripped = _strip_sauce(data)
    strays, multibyte = _utf8_scan(data)
    report = {
        'branch': '',
        'encoding': '',
        'dialect': _dialect(data),
        'size': size,
        'sauce_bytes': stripped,
        'utf8_strays': strays,
        'utf8_multibyte': multibyte,
        'mirc_marks': len(_MIRC_MARK.findall(data)),
        'ansi_marks': len(_ANSI_MARK.findall(data)),
        'scores': {},
        'c1_mapped': 0,
        'junk_dropped': 0,
        'vt_mapped': 0,
        'fffd': 0,
    }

    name = _detect(data, encoding, fallbacks, report)
    report['encoding'] = name
    if name == IRC_HYBRID:
        text = _hybrid(data)
    else:
        try:
            text = data.decode(name)
        except (UnicodeDecodeError, LookupError):
            text = data.decode(name, errors='replace')
    text, report['c1_mapped'], report['junk_dropped'] = _sanitize(text)
    text, report['vt_mapped'] = _vt_colors(text)
    report['fffd'] = text.count('\ufffd')
    report['errors'] = strays + report['fffd']
    return text, report


def decode(data, encoding='utf-8', fallbacks=('cp437', 'latin-1')):
    """Decode art bytes into text, whatever charset the file really is.

    The charset is detected per file (:func:`detect_encoding`) and the text
    decoded to ``str``; from there it is written to IRC as UTF-8. Never
    raises: an undecodable file degrades to replacement characters.
    """
    text, _report = convert(data, encoding=encoding, fallbacks=fallbacks)
    return text


def detect_encoding(data, encoding='utf-8', fallbacks=('cp437', 'latin-1')):
    """Detect the charset of one file's bytes.

    :return: an encoding name suitable for ``bytes.decode``, or the
        :data:`IRC_HYBRID` pseudo-encoding handled by :func:`decode`;
        see :func:`convert` for the decision process
    """
    _text, report = convert(data, encoding=encoding, fallbacks=fallbacks)
    return report['encoding']


def read_lines(art, encoding='utf-8', fallbacks=(), max_width=0,
               crop_mode='none', strip_trailing=False, wire_limit=400):
    """Read an art file into lines ready to be sent to IRC.

    Defaults do not alter the art: no width handling and no whitespace
    stripping. ANSI pieces rely on trailing spaces for background fills and
    are typically 80 columns wide, so cropping or trimming them visibly
    breaks the drawing.

    :param art: the :class:`ArtFile` to read
    :param encoding: primary encoding (see :func:`detect_encoding`)
    :param fallbacks: candidate charsets for detection, most preferred first
    :param max_width: column limit; ``0`` disables width handling
    :param crop_mode: ``crop``, ``wrap`` or ``none``
    :param strip_trailing: drop trailing padding spaces on each line
    :param wire_limit: split lines longer than this many UTF-8 bytes so the
        sender does not silently cut them; ``0`` disables
    :return: a list of lines (already width-handled)
    """
    lines, _report = _process(
        art, encoding, fallbacks, max_width, crop_mode, strip_trailing,
        wire_limit)
    return lines


def inspect(art, encoding='utf-8', fallbacks=(), max_width=0,
            crop_mode='none', strip_trailing=False, wire_limit=400):
    """Read an art file exactly like :func:`read_lines`, but also report how.

    Goes through the whole conversion without playing anything, so the
    ``.info`` command can say which branch of the converter fired and what
    the counters looked like.

    :return: ``(lines, report)``; see :func:`convert` for the report, plus
        ``lines`` and ``width`` for the processed result
    """
    return _process(
        art, encoding, fallbacks, max_width, crop_mode, strip_trailing,
        wire_limit)


def _process(art, encoding, fallbacks, max_width, crop_mode, strip_trailing,
             wire_limit):
    """Shared body of :func:`read_lines` and :func:`inspect`."""
    with open(art.path, 'rb') as handle:
        data = handle.read()

    text, report = convert(data, encoding=encoding, fallbacks=fallbacks)
    # normalise line endings and drop a BOM if one snuck in
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if text.startswith('\ufeff'):
        text = text[1:]

    out = []
    for raw in text.split('\n'):
        line = raw
        if crop_mode == 'crop':
            line = crop_line(line, max_width)
        elif crop_mode == 'wrap':
            for piece in wrap_line(line, max_width):
                out.append(piece.rstrip() if strip_trailing else piece)
            continue
        out.append(line.rstrip(PADDING) if strip_trailing else line)

    # trim leading/trailing blank lines, they only waste scroll space
    while out and not strip_ansi(out[0]).strip():
        out.pop(0)
    while out and not strip_ansi(out[-1]).strip():
        out.pop()

    # finally make every line fit the wire: longer lines are silently cut
    # by the sender otherwise
    truncated = []
    report['wire_truncated'] = 0
    for line in out:
        pieces, splits = _wire_wrap(line, wire_limit)
        report['wire_truncated'] += splits
        truncated.extend(pieces)
    out = truncated

    report['lines'] = len(out)
    report['width'] = max((visible_width(line) for line in out), default=0)
    return out, report


def safe_name(name):
    """Turn user input into a filename-safe stem.

    :return: a cleaned name, or ``None`` if nothing usable is left
    """
    if not name:
        return None
    name = name.strip().strip('"\'')
    name = re.sub(r'[/\\]+', '-', name)
    name = re.sub(r'[\x00-\x1f\x7f]', '', name)
    name = re.sub(r'[^A-Za-z0-9._ -]+', '', name)
    name = re.sub(r'\s+', '_', name).strip('._-')
    if not name or name in ('.', '..'):
        return None
    return name[:80]