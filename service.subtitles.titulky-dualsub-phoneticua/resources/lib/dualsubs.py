# -*- coding: utf-8 -*-
"""
Merges two subtitle files into a single ASS file with dual-position display.
Based on peno64/service.subtitles.opensubtitles-com-dualsub (GPL-2.0).
"""
import xbmc
import xbmcvfs
import xbmcaddon
import xbmcgui
import os
import re
import uuid
from json import loads, dumps

try:
    translatePath = xbmcvfs.translatePath
except AttributeError:
    translatePath = xbmc.translatePath

pysubs2 = None  # lazy import in mergesubs()

__addon__ = xbmcaddon.Addon()
__profile__ = translatePath(__addon__.getAddonInfo('profile'))
__temp__ = translatePath(os.path.join(__profile__, 'temp'))
__msg_box__ = xbmcgui.Dialog()

# ── Settings lookup tables (settings.xml uses type="select" → stores index) ──

_FONTS = ["Arial", "Verdana", "DejaVu Sans", "<Kodi Subtitles Font>"]
_COLORS = ["White", "Yellow"]
_CHARSETS_NAMES = [
    "Auto Chardet", "UTF8",
    "Central Europe (Windows)", "Central Europe (ISO)",
    "Cyrillic (Windows)", "Cyrillic (ISO)",
    "Western Europe (Windows)",
]
_LAYOUTS = ["Bottom-Top", "Bottom Left-Right", "Bottom-Bottom"]
_LEFT_RIGHT_SIDE_MARGIN = 200

# chardet has no Czech/Slovak model and answers with one of these for windows-1250
_LATIN_GUESSES = ("windows-1252", "windows-1254", "iso-8859-1", "iso-8859-9")
# Letters S, T, Z with caron, every seventh accented letter in Czech and Slovak
_WIN1250_LETTERS = (b"\x8a", b"\x8d", b"\x8e", b"\x9a", b"\x9d", b"\x9e")

# Positions and sizes in an ASS source are in units of its own PlayRes, which the merged file does not have
_ASS_LAYOUT_TAGS = re.compile(r"\\(?:pos|move|org|i?clip)\s*\([^)]*\)|\\fs[\d.]+")
_ASS_POSITION = re.compile(r"\\(?:pos|move)\s*\(")
_ASS_ALIGNMENT = re.compile(r"\\an?\d+")
_ASS_DRAWING = re.compile(r"\\p[1-9]")


def _idx(setting_id, default=0):
    """Read a type='select' setting as int index. Handles legacy string values gracefully."""
    val = __addon__.getSetting(setting_id)
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _lookup(setting_id, options, default=0):
    """Read a select setting, handling both index and legacy string values."""
    val = __addon__.getSetting(setting_id)
    # Try as index first
    try:
        idx = int(val)
        return options[min(idx, len(options) - 1)]
    except (ValueError, TypeError):
        pass
    # Try as string match
    if val in options:
        return val
    return options[default]


def _font(setting_id):
    return _lookup(setting_id, _FONTS)


def _color(setting_id):
    return _lookup(setting_id, _COLORS)


def _charset(setting_id):
    return _lookup(setting_id, _CHARSETS_NAMES)


def _apply_layout(top_style, bottom_style, bottom_top, left_right):
    """Configure subtitle placement for the selected dual-sub layout."""
    top_style.alignment = 8 if bottom_top else 2
    bottom_style.alignment = 2

    if left_right:
        # Use true edge alignment so the two subtitle lanes end up left/right
        # instead of both staying centered with only a slight horizontal shift.
        top_style.alignment = 3
        bottom_style.alignment = 1
        top_style.marginr = _LEFT_RIGHT_SIDE_MARGIN
        bottom_style.marginl = _LEFT_RIGHT_SIDE_MARGIN


def mergesubs(file):
    """
    Merge subtitle files into a dual-subtitle ASS file.
    file[0] → bottom position, file[1] → top position.
    Returns path to the merged .ass file, None when a file cannot be read (the user has been told).
    """
    global pysubs2
    if pysubs2 is None:
        try:
            import pysubs2 as _p
        except ImportError:
            import sys
            addon_lib = os.path.dirname(__file__)
            if addon_lib not in sys.path:
                sys.path.insert(0, addon_lib)
            import pysubs2 as _p
        pysubs2 = _p

    loc = _lookup('subtitle_locations', _LAYOUTS)
    bottom_top   = (loc == 'Bottom-Top')
    bottom_bottom = (loc == 'Bottom-Bottom')
    left_right   = (loc == 'Bottom Left-Right')

    # Load subtitle files into pysubs2
    subs = [pysubs2.SSAFile()]   # subs[0] = output container
    bottom = True
    for sub_path in file:
        encoding = charset_detect(sub_path, bottom)
        try:
            result = _load_subtitle(sub_path, encoding)
        except Exception as e:
            __msg_box__.ok("DualSub Error", "Cannot load subtitle:\n%s\n%s" % (sub_path, e))
            return None
        subs.append(result)
        bottom = not bottom

    # Ensure temp dir exists
    os.makedirs(__temp__, exist_ok=True)
    ass_path = os.path.join(__temp__, "%s.ass" % str(uuid.uuid4()))

    # ── Build styles ──────────────────────────────────────────────────────────
    top_style    = pysubs2.SSAStyle()
    bottom_style = pysubs2.SSAStyle()

    _apply_layout(top_style, bottom_style, bottom_top, left_right)

    # Top style
    top_style.fontsize   = int(__addon__.getSetting('top_fontsize'))
    top_style.bold       = (__addon__.getSetting('top_bold') == 'true')
    top_style.fontname   = _resolve_font(_font('top_font'))
    top_style.primarycolor = pysubs2.Color(255, 255, 255, 0)  # always white
    if __addon__.getSetting('top_background') == 'true':
        top_style.backcolor    = pysubs2.Color(0, 0, 0, 128)
        top_style.outlinecolor = pysubs2.Color(0, 0, 0, 128)
        top_style.borderstyle  = 4
    top_style.shadow   = int(__addon__.getSetting('top_shadow'))
    top_style.outline  = int(__addon__.getSetting('top_outline'))
    top_style.marginv  = int(__addon__.getSetting('top_verticalmargin'))

    if bottom_bottom:
        delta = max(int(__addon__.getSetting('top_fontsize')),
                    int(__addon__.getSetting('bottom_fontsize')))
        delta = 0 if delta <= 17 else (delta - 17) * 2
        top_style.marginv += 40 + delta

    # Bottom style
    bottom_style.fontsize   = int(__addon__.getSetting('bottom_fontsize'))
    bottom_style.bold       = (__addon__.getSetting('bottom_bold') == 'true')
    bottom_style.fontname   = _resolve_font(_font('bottom_font'))
    bottom_style.primarycolor = pysubs2.Color(255, 255, 0, 0)  # always yellow
    if __addon__.getSetting('bottom_background') == 'true':
        bottom_style.backcolor    = pysubs2.Color(0, 0, 0, 128)
        bottom_style.outlinecolor = pysubs2.Color(0, 0, 0, 128)
        bottom_style.borderstyle  = 4
    bottom_style.shadow  = int(__addon__.getSetting('bottom_shadow'))
    bottom_style.outline = int(__addon__.getSetting('bottom_outline'))
    bottom_style.marginv = int(__addon__.getSetting('bottom_verticalmargin'))

    if __addon__.getSetting('dualsub_swap') == 'true':
        subs[0].styles['top-style']    = bottom_style
        subs[0].styles['bottom-style'] = top_style
    else:
        subs[0].styles['top-style']    = top_style
        subs[0].styles['bottom-style'] = bottom_style

    # Inline ASS color override tags (format: \1c&HBBGGRR& — BGR order, no alpha)
    # These force colors even if Kodi's system subtitle color setting overrides styles.
    def _ass_color_tag(color):
        return '{\\1c&H%02X%02X%02X&}' % (color.b, color.g, color.r)

    _bottom_ctag = _ass_color_tag(subs[0].styles['bottom-style'].primarycolor)
    _top_ctag    = _ass_color_tag(subs[0].styles['top-style'].primarycolor)

    # ── Merge events ──────────────────────────────────────────────────────────
    if __addon__.getSetting('autoShft') == 'true':
        timeThresh = int(__addon__.getSetting('autoShftAmt'))
    else:
        timeThresh = -1

    minTime = int(__addon__.getSetting('minTime'))
    l1 = len(subs[1])
    l2 = len(subs[2]) if len(subs) >= 3 else 0

    i = j = 0
    prevStart1    = -1
    prevEnd1      = 999999
    prevIndex2    = -1
    prevIndexBot  = -1
    prevIndexTop  = -1

    while i < l1 or j < l2:
        if i < l1:
            line1 = subs[1][i].copy()
            line1.style = 'bottom-style'
            line1.text  = _bottom_ctag + line1.text
            prevIndexBot = _setminTime(minTime, prevIndexBot, subs[0], line1)
            subs[0].append(line1)

        if timeThresh < 0:
            j = i
            if j < l2:
                line2 = subs[2][j].copy()
                line2.style = 'top-style'
                line2.text  = _top_ctag + line2.text
                prevIndexTop = _setminTime(minTime, prevIndexTop, subs[0], line2)
                subs[0].append(line2)
        else:
            while j < l2:
                line2 = subs[2][j].copy()
                if i < l1 and line2.start > line1.start + timeThresh:
                    break
                line2.style = 'top-style'
                line2.text  = _top_ctag + line2.text
                if i < l1:
                    if abs(line2.start - line1.start) <= timeThresh:
                        start = line1.start
                        if prevIndex2 >= 0 and line1.start <= subs[0][prevIndex2].end:
                            start = subs[0][prevIndex2].end + 10
                        # Lines that overlap in the source keep their time, they would get lost
                        if start < line2.end and abs(start - line2.start) <= timeThresh:
                            line2.start = start
                    if abs(line2.end - line1.end) <= timeThresh and line1.end > line2.start:
                        line2.end = line1.end
                if prevIndex2 >= 0 and subs[0][prevIndex2].start == prevStart1:
                    if line2.start > prevEnd1:
                        subs[0][prevIndex2].end = prevEnd1
                    elif line2.start - 10 > subs[0][prevIndex2].start:
                        subs[0][prevIndex2].end = line2.start - 10
                prevIndex2   = len(subs[0])
                prevIndexTop = _setminTime(minTime, prevIndexTop, subs[0], line2)
                subs[0].append(line2)
                j += 1

            if i < l1:
                prevStart1 = line1.start
                prevEnd1   = line1.end
            else:
                prevStart1 = -1
                prevEnd1   = 999999
        i += 1

    _setminTime(minTime, prevIndexBot, subs[0], None)
    _setminTime(minTime, prevIndexTop, subs[0], None)

    subs[0].save(ass_path, format_='ass')
    return ass_path


def _resolve_font(name):
    if name == '<Kodi Subtitles Font>':
        try:
            result = xbmc.executeJSONRPC(dumps({
                'jsonrpc': '2.0', 'id': 1,
                'method': 'Settings.GetSettingValue',
                'params': {'setting': 'subtitles.fontname'}
            }))
            name = loads(result).get('result', {}).get('value', '') or 'Arial'
        except Exception:
            name = 'Arial'
    return name


def _load_subtitle(path, encoding):
    with open(path, encoding=encoding, errors="replace") as fp:
        text = fp.read()
    try:
        result = pysubs2.SSAFile.from_string(text)
    except pysubs2.UnknownFPSError:
        # MicroDVD without the frame rate in its first line belongs to the playing video
        result = pysubs2.SSAFile.from_string(text, fps=_video_fps())
    if getattr(result, "format", None) in ("ass", "ssa"):
        result.events = [ev for ev in result.events if not _ASS_DRAWING.search(ev.text)]
        for ev in result.events:
            ev.marginl = ev.marginr = ev.marginv = 0
            if _ASS_POSITION.search(ev.text):  # there the alignment is only the anchor of the position
                ev.text = _ASS_ALIGNMENT.sub("", ev.text)
            ev.text = _ASS_LAYOUT_TAGS.sub("", ev.text)
    return result


def _video_fps():
    try:
        fps = float(xbmc.getInfoLabel("Player.Process(videofps)"))
    except ValueError:
        fps = 0
    return fps if fps > 0 else 25.0


def _bom_encoding(raw):
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    return None


def _detect_encoding(raw):
    if b"\x00" not in raw:
        text = raw.decode("utf-8", "replace")
        broken = text.count("\ufffd")
        # A few damaged bytes do not make a UTF-8 file something else
        if broken * 10 <= sum(char > "\x7f" for char in text) - broken:
            return "utf-8"
    import chardet
    enc = chardet.detect(raw).get("encoding") or "utf-8"
    if enc.lower() in _LATIN_GUESSES:
        carons = sum(raw.count(letter) for letter in _WIN1250_LETTERS)
        # A Czech name in a French file has them as well, so one is not enough
        if carons * 20 > sum(byte >= 0xc0 for byte in raw):
            return "windows-1250"
        if b"\xb9" in raw and b"\xbe" in raw:  # s and z with caron
            return "iso-8859-2"
    return "gbk" if enc.lower() == "gb2312" else enc


def charset_detect(filename, bottom):
    label = _charset('bottom_characterset' if bottom else 'top_characterset')
    try:
        with open(filename, 'rb') as fi:
            raw = fi.read()
        # A byte order mark says what the file is, whatever the settings expect
        encoding = _bom_encoding(raw)
        if encoding or label == 'Auto Chardet':
            return encoding or _detect_encoding(raw)
    except Exception:
        return 'utf-8'
    _map = {
        'UTF8': 'utf-8', 'UTF16': 'utf-16',
        'Central Europe (Windows)': 'windows-1250',
        'Central Europe (ISO)':     'iso-8859-2',
        'Cyrillic (Windows)':       'windows-1251',
        'Cyrillic (ISO)':           'iso-8859-5',
        'Western Europe (Windows)': 'windows-1252',
    }
    return _map.get(label, 'utf-8')


def _setminTime(minTime, prevIndex, events, line1):
    if minTime > 0 and prevIndex >= 0:
        line0 = events[prevIndex]
        dur = line0.end - line0.start
        if dur < minTime:
            longer = minTime
            if line1 is not None and line0.start + longer > line1.start:
                longer = line1.start - line0.start - 50
            line0.end = line0.start + max(dur, longer)
    return len(events)
