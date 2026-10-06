"""Indexing and reading of ASCII/ANSI art files.

The library walks the configured art directory, keeps a searchable index of
everything it finds, and knows how to turn a file into lines that are safe to
put on IRC (decoded, width-cropped, ANSI-aware).
"""

from __future__ import annotations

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
    """Column count of a line, ignoring ANSI escape sequences."""
    width = 0
    pos = 0
    for match in ANSI_SEQUENCE.finditer(text):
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
    for match in ANSI_SEQUENCE.finditer(line):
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
    for match in ANSI_SEQUENCE.finditer(line):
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
    or attribute set mid-line keeps applying to the wrapped remainder.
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


def decode(data, encoding='cp437', fallbacks=()):
    """Decode art bytes, trying the configured encoding then the fallbacks."""
    candidates = [encoding] + [e for e in fallbacks if e != encoding]
    for candidate in candidates:
        try:
            return data.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode('latin-1', errors='replace')


def read_lines(art, encoding='cp437', fallbacks=(), max_width=78,
               crop_mode='crop', strip_trailing=True):
    """Read an art file into lines ready to be sent to IRC.

    :param art: the :class:`ArtFile` to read
    :param encoding: primary encoding
    :param fallbacks: encodings to try if the primary one fails
    :param max_width: column limit; ``0`` disables width handling
    :param crop_mode: ``crop``, ``wrap`` or ``none``
    :param strip_trailing: drop trailing padding spaces on each line
    :return: a list of lines (already width-handled)
    """
    with open(art.path, 'rb') as handle:
        data = handle.read()

    text = decode(data, encoding=encoding, fallbacks=fallbacks)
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
    return out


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