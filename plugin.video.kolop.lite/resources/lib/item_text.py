# -*- coding: utf-8 -*-
"""Splits the texts that Stream Cinema and CSFD deliver as one long string."""

import re

SEPARATOR = ' \u00b7 '
PREFERRED_LANGS = ('CZ', 'SK', 'EN')

# "Ray Gunn - [B]EN+tit, PT, EN[/B] (2026) [I]Animovany[/I]"
_TITLE_RE = re.compile(
    r'^(?P<title>.+?)'
    r'(?:\s+-\s+\[B\](?P<langs>[^\[]*)\[/B\])?'
    r'(?:\s+\((?P<year>\d{4})\))?'
    r'(?:\s+\[I\][^\[]*\[/I\])?\s*$'
)
_TAG_RE = re.compile(r'\[/?(?:B|I|COLOR[^\]]*|UPPERCASE|LOWERCASE|CAPITALIZE|LIGHT)\]', re.I)
# "USA 2026 126 min", "USA 2026 2x47 min", "USA (1999-2026) 68 h 21 min (Minutaz: 22-30 min)"
_ORIGIN_RE = re.compile(
    r'^(?P<country>\D*?)[\s,]*\(?(?P<from>\d{4})(?P<range>\s*[\u2013-]\s*(?P<to>\d{4})?)?\s*\)?[\s,]*(?P<rest>.*)$'
)
_EPISODE_RE = re.compile(r'\(Minut[^()\d]*:\s*(\d+(?:\s*[\u2013-]\s*\d+)?\s*min)\)')
_RUNTIME_RE = re.compile(r'^(?:\d+\s*x\s*)?((?:\d+\s*h\s*)?\d+\s*min|\d+\s*h)\b')


def split_title(raw_title):
    """Returns (title, languages) without the year, the genre and the markup."""
    match = _TITLE_RE.match((raw_title or '').strip())
    if not match:
        return '', []
    langs = [lang.strip() for lang in (match.group('langs') or '').split(',')]
    return _TAG_RE.sub('', match.group('title')).strip(), [lang for lang in langs if lang]


def short_langs(langs, limit=3):
    """Czech, Slovak and English first; "EN+tit" (with subtitles) replaces "EN"."""
    unique = list(dict.fromkeys(langs))
    unique = [lang for lang in unique if lang + '+tit' not in unique]

    def rank(lang):
        base = lang.split('+')[0]
        return PREFERRED_LANGS.index(base) if base in PREFERRED_LANGS else len(PREFERRED_LANGS)

    unique.sort(key=rank)
    shown = unique[:limit]
    if len(unique) > limit:
        shown.append('+%d' % (len(unique) - limit))
    return ', '.join(shown)


def split_origin(origin):
    """Returns (country, years, runtime); for a series the length of one episode."""
    origin = (origin or '').strip()
    match = _ORIGIN_RE.match(origin)
    if not match:
        return origin, '', ''

    years = match.group('from')
    if match.group('range'):
        years += '\u2013' + (match.group('to') or '')

    rest = match.group('rest')
    episode = _EPISODE_RE.search(rest)
    runtime = episode or _RUNTIME_RE.match(rest)
    return match.group('country').strip(), years, runtime.group(1) if runtime else ''


def tidy_text(text):
    """CSFD leaves spaces around linked names: "Petera ( Jordan Firstman ) ."."""
    text = re.sub(r'\(\s+', '(', text or '')
    return re.sub(r'\s+([).,;:!?])', r'\1', text)


def join_parts(*parts):
    return SEPARATOR.join(part for part in parts if part)
