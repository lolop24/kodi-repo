# -*- coding: utf-8 -*-
"""TitDeepL LocalSub: translate CZ/SK subtitles and queue remote uploads."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import uuid
import zipfile

from urllib import request as urlrequest
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode, urlparse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from resources.lib.deepl import DeepLCancelled, DeepLError, DeepLTranslator
from resources.lib.generator import (
    SUPPORTED_EXTENSIONS,
    EmptySubtitleError,
    generate_translated_subtitle,
    guess_language_from_name,
    merge_two_subtitles_to_dual_ass,
    safe_stem,
)
from resources.lib.os_check import (
    check_ukrainian_subtitles,
    download_subtitle,
    format_choice_list,
    os_login,
    resolve_imdb_id,
)
from resources.lib.os_uploader import UploadError, extract_srt_from_ass
from resources.lib.settings_migrator import migrate_settings
from resources.lib.source_matching import build_source_score, normalize_name
from resources.lib.upload_helper import (
    HelperUploadError,
    download_helper_cached_subtitle,
    download_helper_cached_dualsub,
    download_helper_embedded_dual_subtitle,
    get_helper_embedded_dual_job,
    queue_helper_embedded_dual_job,
    queue_helper_upload,
    upload_helper_dual_subtitle,
)


try:
    translatePath = xbmcvfs.translatePath
except AttributeError:
    translatePath = xbmc.translatePath


migrate_settings()
__addon__ = xbmcaddon.Addon()
__scriptid__ = __addon__.getAddonInfo("id")
__scriptname__ = __addon__.getAddonInfo("name")
__profile__ = translatePath(__addon__.getAddonInfo("profile"))
__workdir__ = os.path.join(__profile__, "generated")
__active_embedded_job_path__ = os.path.join(__profile__, "active_embedded_dual_job.json")
__media_relay_state_path__ = os.path.join(__profile__, "media_relay_state.json")
__media_relay_registry_path__ = os.path.join(__profile__, "media_relay_registry.json")
__dialog__ = xbmcgui.Dialog()
try:
    __settings__ = __addon__.getSettings()
except AttributeError:
    __settings__ = None
KNOWN_SUBTITLE_ADDON_TEMP_DIRS = (
    ("TitulkyDualSub", "special://temp/tds/"),
    ("TitulkyDualSub", "special://profile/addon_data/service.subtitles.titulky-dualsub/temp"),
    ("OpenSubtitles", "special://profile/addon_data/service.subtitles.opensubtitles/temp"),
    ("Titulky.com", "special://profile/addon_data/service.subtitles.titulky.com/temp"),
    ("Edna.cz", "special://profile/addon_data/service.subtitles.edna.cz/temp"),
)
_SOURCE_LANG_MAP = {"0": "auto", "1": "cs", "2": "sk"}
_RESOLVED_IMDB_CACHE = {}
_EMBEDDED_SOURCE_LANGS = ("sk", "cs")
_LOGSENDER_ADDON_ID = "service.lolop-logsender"
PARTIAL_SUFFIX = ".part"
_LANGUAGE_ALIASES = {
    "ces": "cs",
    "cze": "cs",
    "cz": "cs",
    "cs": "cs",
    "slk": "sk",
    "slo": "sk",
    "sk": "sk",
    "uk": "uk",
    "ukr": "uk",
}
_LANGUAGE_LABELS = {
    "cs": "Czech",
    "sk": "Slovak",
    "uk": "Ukrainian",
}


class ExtractionCancelled(Exception):
    pass


def log(message, level=xbmc.LOGINFO):
    xbmc.log("[%s] %s" % (__scriptid__, message), level)


def get_setting(name, default=""):
    if __settings__ is not None:
        try:
            value = __settings__.getString(name)
            return value if value != "" else default
        except Exception:
            pass
    try:
        value = __addon__.getSettingString(name)
    except Exception:
        value = __addon__.getSetting(name)
    return value if value != "" else default


def get_setting_int(name, default=0):
    value = ""
    try:
        value = __addon__.getSetting(name)
    except Exception:
        value = ""
    if value != "":
        try:
            return int(str(value).strip())
        except Exception:
            return default
    try:
        return int(__addon__.getSettingInt(name))
    except Exception:
        pass
    if __settings__ is not None:
        try:
            return int(__settings__.getInt(name))
        except Exception:
            pass
    return default


def get_bounded_setting_int(name, default, minimum, maximum):
    try:
        value = int(str(get_setting(name, str(default))).strip())
    except Exception:
        value = default
    return max(minimum, min(maximum, value))


def get_source_language():
    raw = str(get_setting_int("source_language", 0))
    return _SOURCE_LANG_MAP.get(raw, raw)


def get_setting_bool(name, default=False):
    if __settings__ is not None:
        try:
            return bool(__settings__.getBool(name))
        except Exception:
            pass
    try:
        return __addon__.getSettingBool(name)
    except Exception:
        value = __addon__.getSetting(name)
        if value == "":
            return default
        return value.lower() == "true"


def get_other_addon_setting(addon_id, setting_id):
    try:
        addon = xbmcaddon.Addon(addon_id)
        try:
            value = addon.getSettingString(setting_id)
        except Exception:
            value = addon.getSetting(setting_id)
    except Exception:
        value = ""
    return value or ""


def get_helper_url():
    return (
        get_setting("helper_url", "").strip()
        or get_other_addon_setting(_LOGSENDER_ADDON_ID, "helper_url").strip()
    )


def get_helper_token():
    return (
        get_setting("helper_token", "").strip()
        or get_other_addon_setting(_LOGSENDER_ADDON_ID, "helper_token").strip()
    )


def ensure_workdir(clear=False):
    if clear and os.path.isdir(__workdir__):
        shutil.rmtree(__workdir__, ignore_errors=True)
    os.makedirs(__workdir__, exist_ok=True)


def cleanup_workdir(max_age_seconds=48 * 60 * 60):
    if not os.path.isdir(__workdir__):
        return
    cutoff = time.time() - max_age_seconds
    for name in os.listdir(__workdir__):
        path = os.path.join(__workdir__, name)
        if not os.path.isfile(path):
            continue
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            continue


def get_translator(is_cancelled=None):
    api_key = get_setting("deepl_api_key").strip()
    base_url = get_setting("deepl_api_base_url", "").strip()
    if not api_key:
        raise DeepLError(__addon__.getLocalizedString(32033))
    if not base_url:
        if api_key.endswith(":fx"):
            base_url = "https://api-free.deepl.com"
        else:
            base_url = "https://api.deepl.com"
    return DeepLTranslator(auth_key=api_key, base_url=base_url, is_cancelled=is_cancelled)


def params():
    if len(sys.argv) < 3:
        return {}
    query = sys.argv[2].lstrip("?")
    return dict(parse_qsl(query))


def end_directory():
    xbmcplugin.endOfDirectory(int(sys.argv[1]))


def add_action_item(label, action, source_label="Action"):
    url = "plugin://%s/?action=%s" % (__scriptid__, action)
    list_item = xbmcgui.ListItem(label=source_label, label2=label)
    list_item.setProperty("sync", "false")
    list_item.setProperty("hearing_imp", "false")
    xbmcplugin.addDirectoryItem(
        handle=int(sys.argv[1]),
        url=url,
        listitem=list_item,
        isFolder=False,
    )


def add_plugin_item(label, action, source_label="Action", extra_params=None):
    query = {"action": action}
    if extra_params:
        query.update(extra_params)
    url = "plugin://%s/?%s" % (__scriptid__, urlencode(query))
    list_item = xbmcgui.ListItem(label=source_label, label2=label)
    list_item.setProperty("sync", "false")
    list_item.setProperty("hearing_imp", "false")
    xbmcplugin.addDirectoryItem(
        handle=int(sys.argv[1]),
        url=url,
        listitem=list_item,
        isFolder=False,
    )


def add_download_item(label, source_path, source_label):
    url = "plugin://%s/?action=download&source=%s" % (
        __scriptid__,
        quote(source_path, safe=""),
    )
    list_item = xbmcgui.ListItem(label=source_label, label2=label)
    list_item.setProperty("sync", "false")
    list_item.setProperty("hearing_imp", "false")
    xbmcplugin.addDirectoryItem(
        handle=int(sys.argv[1]),
        url=url,
        listitem=list_item,
        isFolder=False,
    )


def download(path):
    list_item = xbmcgui.ListItem(label=os.path.basename(path))
    xbmcplugin.addDirectoryItem(
        handle=int(sys.argv[1]),
        url=path,
        listitem=list_item,
        isFolder=False,
    )


def split_kodi_path(path):
    path = path.rstrip("/\\")
    if not path:
        return "", ""
    idx = max(path.rfind("/"), path.rfind("\\"))
    if idx < 0:
        return "", path
    return path[:idx], path[idx + 1 :]


def jsonrpc(method, params=None):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    try:
        raw = xbmc.executeJSONRPC(json.dumps(payload))
        parsed = json.loads(raw)
    except Exception as exc:
        log("JSON-RPC %s failed: %s" % (method, exc), xbmc.LOGWARNING)
        return {}
    if parsed.get("error"):
        log("JSON-RPC %s error: %s" % (method, parsed.get("error")), xbmc.LOGWARNING)
        return {}
    return parsed.get("result") or {}


def get_video_info():
    info = {}
    info["title"] = xbmc.getInfoLabel("VideoPlayer.Title") or ""
    info["original_title"] = xbmc.getInfoLabel("VideoPlayer.OriginalTitle") or ""
    info["tvshow_title"] = xbmc.getInfoLabel("VideoPlayer.TVShowTitle") or ""
    info["season"] = xbmc.getInfoLabel("VideoPlayer.Season") or ""
    info["episode"] = xbmc.getInfoLabel("VideoPlayer.Episode") or ""
    info["year"] = xbmc.getInfoLabel("VideoPlayer.Year") or ""
    info["imdb"] = xbmc.getInfoLabel("VideoPlayer.IMDBNumber") or ""
    info["filename"] = xbmc.getInfoLabel("Player.Filename") or ""
    info["filepath"] = xbmc.Player().getPlayingFile() if xbmc.Player().isPlaying() else ""

    active_players = jsonrpc("Player.GetActivePlayers")
    if isinstance(active_players, dict):
        active_players = active_players.get("result", [])
    if not isinstance(active_players, list):
        active_players = []

    player_id = None
    for player in active_players:
        if player.get("type") == "video":
            player_id = player.get("playerid")
            break

    if player_id is not None:
        item_result = jsonrpc(
            "Player.GetItem",
            {
                "playerid": player_id,
                "properties": [
                    "title",
                    "originaltitle",
                    "showtitle",
                    "season",
                    "episode",
                    "year",
                    "file",
                    "imdbnumber",
                    "uniqueid",
                ],
            },
        )
        item = item_result.get("item") or {}
        if item.get("title") and not info["title"]:
            info["title"] = item.get("title", "")
        if item.get("originaltitle") and not info["original_title"]:
            info["original_title"] = item.get("originaltitle", "")
        if item.get("showtitle") and not info["tvshow_title"]:
            info["tvshow_title"] = item.get("showtitle", "")
        if item.get("season") not in (None, "") and not info["season"]:
            info["season"] = str(item.get("season"))
        if item.get("episode") not in (None, "") and not info["episode"]:
            info["episode"] = str(item.get("episode"))
        if item.get("year") and not info["year"]:
            info["year"] = str(item.get("year"))
        file_path = item.get("file") or ""
        if file_path and not info["filepath"]:
            info["filepath"] = file_path
        if file_path and not info["filename"]:
            _, info["filename"] = split_kodi_path(file_path)
        if not info["imdb"]:
            info["imdb"] = str(item.get("imdbnumber") or "")
        if not info["imdb"]:
            unique_ids = item.get("uniqueid") or {}
            info["imdb"] = str(unique_ids.get("imdb") or "")

    return info


def current_subtitle_context():
    names = []
    languages = []
    try:
        current_name = xbmc.Player().getSubtitles()
    except Exception:
        current_name = ""
    if current_name:
        names.append(current_name)

    current_lang = xbmc.getInfoLabel("VideoPlayer.SubtitlesLanguage")
    if current_lang:
        languages.append(current_lang)

    active_players = jsonrpc("Player.GetActivePlayers")
    if isinstance(active_players, dict):
        active_players = active_players.get("result", [])
    if not isinstance(active_players, list):
        active_players = []

    player_id = None
    for player in active_players:
        if player.get("type") == "video":
            player_id = player.get("playerid")
            break

    if player_id is not None:
        props = jsonrpc(
            "Player.GetProperties",
            {"playerid": player_id, "properties": ["currentsubtitle", "subtitleenabled"]},
        )
        current = props.get("currentsubtitle") or {}
        for key in ("name", "label"):
            value = current.get(key)
            if value:
                names.append(value)
        if current.get("language"):
            languages.append(current["language"])

    deduped_names = list(dict.fromkeys(name for name in names if name))
    deduped_languages = list(dict.fromkeys(lang for lang in languages if lang))
    return {"names": deduped_names, "languages": deduped_languages}


def normalize_subtitle_language(language):
    return _LANGUAGE_ALIASES.get(str(language or "").strip().lower(), "")


def language_label(language_code):
    return _LANGUAGE_LABELS.get(language_code, language_code.upper())


def active_video_player_id():
    active_players = jsonrpc("Player.GetActivePlayers")
    if isinstance(active_players, dict):
        active_players = active_players.get("result", [])
    if not isinstance(active_players, list):
        return None
    for player in active_players:
        if player.get("type") == "video":
            return player.get("playerid")
    return None


def current_embedded_subtitles():
    player_id = active_video_player_id()
    if player_id is None:
        return []

    props = jsonrpc(
        "Player.GetProperties",
        {"playerid": player_id, "properties": ["subtitles"]},
    )
    subtitles = props.get("subtitles") or []
    if not isinstance(subtitles, list):
        return []

    results = []
    for subtitle in subtitles:
        language_code = normalize_subtitle_language(subtitle.get("language"))
        if language_code not in ("cs", "sk", "uk"):
            continue
        name = str(subtitle.get("name") or "").strip()
        results.append(
            {
                "kodi_index": subtitle.get("index"),
                "language": language_code,
                "raw_language": str(subtitle.get("language") or "").strip(),
                "name": name,
                "forced": bool(subtitle.get("isforced")),
                "impaired": bool(subtitle.get("isimpaired")),
            }
        )
    return results


def helper_url_is_configured():
    return bool(get_helper_url())


def current_playback_path():
    video_info = get_video_info()
    return video_info.get("filepath", "") or xbmc.getInfoLabel("Player.Filenameandpath") or ""


def subtitle_track_rank(track):
    title = str(track.get("title") or track.get("name") or "").lower()
    forced = bool(track.get("forced")) or "forced" in title
    impaired = bool(track.get("impaired")) or "sdh" in title or "impaired" in title
    return (1 if forced else 0, 1 if impaired else 0, int(track.get("index") or 0))


def first_preferred_track(tracks, language_code):
    candidates = [track for track in tracks if track.get("language") == language_code]
    if not candidates:
        return None
    candidates.sort(key=subtitle_track_rank)
    return candidates[0]


def embedded_subtitle_source_items():
    if not get_setting_bool("enable_embedded_subtitles", True):
        return []

    video_info = get_video_info()
    video_path = video_info.get("filepath", "") or xbmc.getInfoLabel("Player.Filenameandpath")
    if not video_path:
        return []

    tracks = current_embedded_subtitles()
    ukrainian_track = first_preferred_track(tracks, "uk")
    if ukrainian_track is None:
        return []

    helper_dual = helper_url_is_configured()
    items = []
    if not helper_dual:
        items.append(
            {
                "label": "Embedded: use existing Ukrainian subtitles",
                "action": "embedded_single",
                "source_label": "EMB UK",
                "params": {"language": "uk"},
            }
        )

    for language_code in _EMBEDDED_SOURCE_LANGS:
        source_track = first_preferred_track(tracks, language_code)
        if source_track is None:
            continue
        label = (
            "Helper progressive dual: %s + Ukrainian"
            if helper_dual
            else "Embedded dual: %s + Ukrainian"
        ) % language_label(language_code)
        items.append(
            {
                "label": label,
                "action": "embedded_helper_dual" if helper_dual else "embedded_dual",
                "source_label": "HELP %s+UK" % language_code.upper() if helper_dual else "EMB %s+UK" % language_code.upper(),
                "params": {"source_language": language_code, "ukrainian_language": "uk"},
            }
        )
    return items


def embedded_tool(name, default):
    value = get_setting(name, default).strip()
    return value or default


def ffmpeg_tool():
    return embedded_tool("ffmpeg_path", "ffmpeg")


def ffprobe_tool():
    return embedded_tool("ffprobe_path", "ffprobe")


def sanitize_process_text(text, video_path):
    cleaned = str(text or "")
    if video_path:
        cleaned = cleaned.replace(video_path, "<video>")
    if len(cleaned) > 1200:
        cleaned = cleaned[-1200:]
    return cleaned.strip()


def probe_embedded_subtitle_streams(video_path):
    cmd = [
        ffprobe_tool(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-show_entries",
        "stream=index,codec_type,codec_name:stream_tags=language,title:stream_disposition=forced,hearing_impaired",
        "-of",
        "json",
        video_path,
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
    except FileNotFoundError:
        raise RuntimeError("ffprobe was not found. Set ffprobe path in add-on settings.")
    except subprocess.TimeoutExpired:
        raise RuntimeError("ffprobe timed out while reading embedded subtitle streams.")

    if proc.returncode != 0:
        raise RuntimeError("ffprobe failed: %s" % sanitize_process_text(proc.stderr, video_path))

    try:
        data = json.loads(proc.stdout or "{}")
    except Exception as exc:
        raise RuntimeError("ffprobe returned invalid JSON: %s" % exc)

    streams = []
    for stream in data.get("streams") or []:
        if stream.get("codec_type") != "subtitle":
            continue
        tags = stream.get("tags") or {}
        disposition = stream.get("disposition") or {}
        language_code = normalize_subtitle_language(tags.get("language"))
        if language_code not in ("cs", "sk", "uk"):
            continue
        streams.append(
            {
                "index": stream.get("index"),
                "language": language_code,
                "raw_language": str(tags.get("language") or "").strip(),
                "title": str(tags.get("title") or "").strip(),
                "codec": str(stream.get("codec_name") or "").strip(),
                "forced": bool(disposition.get("forced")),
                "impaired": bool(disposition.get("hearing_impaired")),
            }
        )
    return streams


def select_embedded_stream(streams, language_code):
    stream = first_preferred_track(streams, language_code)
    if stream is None:
        raise RuntimeError("No embedded %s subtitle stream found." % language_label(language_code))
    if stream.get("index") in (None, ""):
        raise RuntimeError("Embedded %s subtitle stream has no ffmpeg index." % language_label(language_code))
    return stream


def embedded_cache_base(video_path):
    video_info = get_video_info()
    title = video_info.get("tvshow_title") or video_info.get("title") or "embedded"
    episode_key = build_episode_key(video_info)
    return safe_stem("%s.%s" % (title, episode_key)) if episode_key else safe_stem(title)


def embedded_subtitle_cache_path(video_path, stream):
    cache_key = hashlib.sha1(
        ("%s|%s|%s|%s" % (video_path, stream.get("index"), stream.get("language"), stream.get("title"))).encode("utf-8")
    ).hexdigest()[:12]
    name = "%s.embedded.%s.stream%s.%s.srt" % (
        embedded_cache_base(video_path),
        stream.get("language"),
        stream.get("index"),
        cache_key,
    )
    return os.path.join(__workdir__, name)


def embedded_dual_cache_path(video_path, source_stream, ukrainian_stream):
    cache_key = hashlib.sha1(
        (
            "%s|%s|%s|%s|%s"
            % (
                video_path,
                source_stream.get("index"),
                source_stream.get("language"),
                ukrainian_stream.get("index"),
                ukrainian_stream.get("language"),
            )
        ).encode("utf-8")
    ).hexdigest()[:12]
    name = "%s.embedded.%s-uk.dual.%s.ass" % (
        embedded_cache_base(video_path),
        source_stream.get("language"),
        cache_key,
    )
    return os.path.join(__workdir__, name)


def remove_file(path):
    try:
        os.remove(path)
    except OSError:
        pass


def count_subtitle_cues(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            return sum(1 for line in handle if line.strip().isdigit())
    except Exception:
        return 0


def extract_embedded_subtitle(video_path, stream, progress=None):
    ensure_workdir()
    final_path = embedded_subtitle_cache_path(video_path, stream)
    if os.path.isfile(final_path) and os.path.getsize(final_path) > 0:
        return final_path

    # ffmpeg writes under another name: only a complete file may be reused next time.
    output_path = final_path[: -len(".srt")] + PARTIAL_SUFFIX + ".srt"
    remove_file(output_path)

    cmd = [
        ffmpeg_tool(),
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-i",
        video_path,
        "-map",
        "0:%s" % stream.get("index"),
        "-c:s",
        "srt",
        output_path,
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    except FileNotFoundError:
        raise RuntimeError("ffmpeg was not found. Set ffmpeg path in add-on settings.")
    monitor = xbmc.Monitor()
    while True:
        try:
            _, stderr = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if monitor.abortRequested() or (progress is not None and progress.iscanceled()):
                proc.kill()
                proc.communicate()
                remove_file(output_path)
                raise ExtractionCancelled("Extraction was cancelled.")

    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        raise RuntimeError("ffmpeg did not create subtitle file: %s" % sanitize_process_text(stderr, video_path))

    cues = count_subtitle_cues(output_path)
    if cues == 0:
        remove_file(output_path)
        raise RuntimeError("Extracted embedded subtitle file has no readable subtitle cues.")

    if proc.returncode != 0:
        log(
            "ffmpeg returned %s while extracting embedded subtitle, keeping non-empty output: %s"
            % (proc.returncode, sanitize_process_text(stderr, video_path)),
            xbmc.LOGWARNING,
        )
        return output_path
    os.replace(output_path, final_path)
    return final_path


def get_external_addon_setting(addon_id, setting_id):
    try:
        return xbmcaddon.Addon(addon_id).getSetting(setting_id)
    except Exception:
        return ""


def set_external_addon_setting(addon_id, setting_id, value):
    try:
        xbmcaddon.Addon(addon_id).setSetting(setting_id, str(value or ""))
        return True
    except Exception:
        return False


def stream_cinema_setting(setting_id):
    return get_external_addon_setting("plugin.video.stream-cinema", setting_id)


def stream_cinema_bool_setting(setting_id, default=False):
    value = stream_cinema_setting(setting_id)
    if value == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def stream_cinema_int_setting(setting_id, default=0):
    try:
        return int(str(stream_cinema_setting(setting_id)).strip())
    except Exception:
        return default


def stream_cinema_selected_item():
    try:
        raw = xbmcgui.Window(10000).getProperty("SC:selected")
    except Exception:
        raw = ""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def stream_cinema_window_json_property(name):
    try:
        raw = xbmcgui.Window(10000).getProperty(name)
    except Exception:
        raw = ""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def compact_log_value(value, max_len=180):
    text = str(value or "").strip()
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def dict_keys_summary(value, max_items=18):
    if not isinstance(value, dict):
        return ""
    keys = sorted(str(key) for key in value.keys())
    if len(keys) > max_items:
        return ", ".join(keys[:max_items]) + ", ..."
    return ", ".join(keys)


def sanitize_http_error_text(text):
    cleaned = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    for secret in (
        stream_cinema_setting("kraska.token"),
        stream_cinema_setting("system.auth_token"),
        get_helper_token(),
    ):
        if secret:
            cleaned = cleaned.replace(secret, "<token>")
    if len(cleaned) > 500:
        cleaned = cleaned[:497] + "..."
    return cleaned


def http_json(url, data=None, headers=None, timeout=30, stage="HTTP JSON"):
    payload = None
    if data is not None:
        payload = json.dumps(data).encode("utf-8")
    request = urlrequest.Request(url, data=payload, headers=headers or {})
    try:
        with urlrequest.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        details = sanitize_http_error_text(body)
        if details:
            raise RuntimeError("%s failed with HTTP %s: %s" % (stage, exc.code, details))
        raise RuntimeError("%s failed with HTTP %s" % (stage, exc.code))
    try:
        return json.loads(raw or "{}")
    except Exception as exc:
        raise RuntimeError("%s returned invalid JSON: %s" % (stage, exc))


def stream_cinema_api_headers(uid):
    return {
        "User-Agent": "Kodi TitDeepL LocalSub/%s" % __addon__.getAddonInfo("version"),
        "X-Uuid": uid,
        "X-AUTH-TOKEN": stream_cinema_setting("system.auth_token"),
    }


def stream_cinema_query_items(stream_path, uid):
    parsed = urlparse(stream_path)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    default_query = {
        "ver": "2.0",
        "uid": uid,
        "skin": xbmc.getSkinDir() if hasattr(xbmc, "getSkinDir") else "skin.estuary",
        "lang": "sk",
    }

    parental = False
    if stream_cinema_bool_setting("parental.control.enabled", False):
        hour_now = int(time.strftime("%H"))
        parental = (
            stream_cinema_int_setting("parental.control.start", 0)
            <= hour_now
            <= stream_cinema_int_setting("parental.control.end", 0)
        )
    if stream_cinema_bool_setting("stream.dubed", False) or (
        parental and stream_cinema_bool_setting("parental.control.dubed", False)
    ):
        default_query["dub"] = "1"
    if not parental and stream_cinema_bool_setting("stream.dubed.titles", False):
        default_query["dub"] = "1"
        default_query["tit"] = "1"
    if parental:
        default_query["m"] = {"0": "0", "1": "6", "2": "12", "3": "15", "4": "18"}.get(
            stream_cinema_setting("parental.control.rating"),
            "0",
        )
    if stream_cinema_bool_setting("plugin.show.genre", False):
        default_query["gen"] = "1"
    if "HDR" not in query:
        default_query["HDR"] = "0" if stream_cinema_bool_setting("stream.exclude.hdr", False) else "1"
    if "DV" not in query:
        default_query["DV"] = "0" if stream_cinema_bool_setting("stream.exclude.dolbyvision", False) else "1"
    if stream_cinema_bool_setting("plugin.show.old.menu", False):
        default_query["old"] = "1"

    query.update(default_query)
    prefs = stream_cinema_window_json_property("SC:stream_filter_prefs")
    if prefs:
        query.update(prefs)

    always_array = ("co", "ca", "ge", "mu")
    items = []
    for key, value in sorted(query.items(), key=lambda item: str(item[0])):
        if isinstance(value, (list, tuple)):
            for entry in value:
                items.append(("%s[]" % key if key in always_array else key, entry))
        elif key in always_array:
            items.append(("%s[]" % key, value))
        else:
            items.append((key, value))
    return parsed.path or stream_path.split("?", 1)[0], items


def stream_cinema_api_url(stream_path, uid):
    path, query_items = stream_cinema_query_items(stream_path, uid)
    return "https://stream-cinema.online/kodi%s?%s" % (path, urlencode(query_items))


def stream_cinema_kraska_login():
    username = stream_cinema_setting("kraska.user")
    password = stream_cinema_setting("kraska.pass")
    if not username or not password:
        return ""
    data = http_json(
        "https://api.kra.sk/api/user/login",
        data={"data": {"username": username, "password": password}},
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Kodi TitDeepL LocalSub/%s" % __addon__.getAddonInfo("version"),
        },
        timeout=30,
        stage="Kra.sk login",
    )
    token = str(data.get("session_id") or "").strip()
    if token:
        set_external_addon_setting("plugin.video.stream-cinema", "kraska.token", token)
    return token


def kraska_file_download(ident, token, stage):
    return http_json(
        "https://api.kra.sk/api/file/download",
        data={"data": {"ident": ident}, "session_id": token},
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Kodi TitDeepL LocalSub/%s" % __addon__.getAddonInfo("version"),
        },
        timeout=30,
        stage=stage,
    )


def stream_cinema_ident_candidates(selected, api_data):
    candidates = []

    def add(label, ident):
        ident = str(ident or "").strip()
        if not ident:
            return
        if ident not in [item[1] for item in candidates]:
            candidates.append((label, ident))

    version = api_data.get("version")
    version_key = "v%s" % version if version is not None else ""
    version_value = api_data.get(version_key) if version_key else ""
    if version_key and version_value:
        add("api %s" % version_key, "%s:%s" % (version_key, version_value))
    add("selected xxx", selected.get("xxx"))
    add("selected ident", selected.get("ident"))
    return candidates


def resolve_kraska_direct_url(candidates, kraska_token):
    token = kraska_token
    errors = []
    refreshed = False
    for label, ident in candidates:
        while True:
            try:
                resolved = kraska_file_download(ident, token, "Kra.sk file download (%s)" % label)
                direct_url = (resolved.get("data") or {}).get("link") or ""
                if direct_url:
                    return direct_url
                errors.append("%s returned no link (keys=%s)" % (label, dict_keys_summary(resolved.get("data") or {})))
            except Exception as exc:
                errors.append("%s: %s" % (label, exc))
                if not refreshed:
                    refreshed = True
                    try:
                        new_token = stream_cinema_kraska_login()
                    except Exception as login_exc:
                        errors.append("Kra.sk login refresh failed: %s" % login_exc)
                        new_token = ""
                    if new_token and new_token != token:
                        token = new_token
                        log("Embedded subtitles: refreshed Kra.sk session and retrying direct URL resolve")
                        continue
            break
    raise RuntimeError("; ".join(errors[-4:]) or "Kra.sk file download failed")


def resolve_stream_cinema_selected_url(video_path):
    if "127.0.0.1" not in video_path and "localhost" not in video_path:
        return video_path

    selected = stream_cinema_selected_item()
    stream_path = str(selected.get("url") or "").strip()
    if not stream_path.startswith("/"):
        log(
            "Embedded subtitles: Stream Cinema selected item has no API path (keys=%s)"
            % dict_keys_summary(selected),
            xbmc.LOGWARNING,
        )
        return video_path

    uid = stream_cinema_setting("system.uuid") or stream_cinema_setting("uid")
    auth_token = stream_cinema_setting("system.auth_token")
    kraska_token = stream_cinema_setting("kraska.token")
    if not kraska_token:
        try:
            kraska_token = stream_cinema_kraska_login()
        except Exception as exc:
            log("Embedded subtitles: Kra.sk session refresh failed before resolve: %s" % exc, xbmc.LOGWARNING)
    if not uid or not auth_token or not kraska_token:
        missing = []
        if not uid:
            missing.append("uid")
        if not auth_token:
            missing.append("auth_token")
        if not kraska_token:
            missing.append("kraska_token")
        log("Embedded subtitles: missing Stream Cinema setting(s): %s" % ", ".join(missing), xbmc.LOGWARNING)
        return video_path

    try:
        sc_url = stream_cinema_api_url(stream_path, uid)
        log(
            "Embedded subtitles: resolving Stream Cinema direct URL (path=%s, selected_keys=%s)"
            % (compact_log_value(stream_path), dict_keys_summary(selected))
        )
        data = http_json(sc_url, headers=stream_cinema_api_headers(uid), timeout=30, stage="Stream Cinema API")
        candidates = stream_cinema_ident_candidates(selected, data)
        if not candidates:
            log(
                "Embedded subtitles: Stream Cinema API returned no playable ident (response_keys=%s)"
                % dict_keys_summary(data),
                xbmc.LOGWARNING,
            )
            return video_path
        direct_url = resolve_kraska_direct_url(candidates, kraska_token)
        if direct_url:
            log("Embedded subtitles: using direct Stream Cinema media URL for extraction")
            return direct_url
    except Exception as exc:
        log("Embedded subtitles: Stream Cinema direct URL resolve failed: %s" % exc, xbmc.LOGWARNING)
    return video_path


def current_video_path_for_extraction():
    video_info = get_video_info()
    video_path = video_info.get("filepath", "") or xbmc.getInfoLabel("Player.Filenameandpath")
    if not video_path:
        raise RuntimeError("Current video path is empty; cannot extract embedded subtitles.")
    return resolve_stream_cinema_selected_url(video_path)


def safe_json_read(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            parsed = json.load(handle)
        return parsed if isinstance(parsed, dict) else default
    except Exception:
        return default


def read_active_embedded_job():
    return safe_json_read(__active_embedded_job_path__, {}) or {}


def write_active_embedded_job(record):
    os.makedirs(__profile__, exist_ok=True)
    with open(__active_embedded_job_path__, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)


def clear_active_embedded_job():
    try:
        os.remove(__active_embedded_job_path__)
    except OSError:
        pass


def safe_json_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = "%s.tmp" % path
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
    try:
        os.replace(temp_path, path)
    except AttributeError:
        if os.path.exists(path):
            os.remove(path)
        os.rename(temp_path, path)


def register_media_relay_url(media_url):
    state = safe_json_read(__media_relay_state_path__, {}) or {}
    base_url = str(state.get("base_url") or "").strip().rstrip("/")
    token = str(state.get("token") or "").strip()
    if not base_url or not token:
        raise RuntimeError("Kodi media relay is not ready yet. Restart Kodi or wait a few seconds after addon update.")

    registry = safe_json_read(__media_relay_registry_path__, {}) or {}
    records = registry.get("records")
    if not isinstance(records, dict):
        records = {}
    now = int(time.time())
    records = {
        key: value
        for key, value in records.items()
        if isinstance(value, dict) and now - int(value.get("created_at") or 0) < 6 * 60 * 60
    }
    relay_id = hashlib.sha1(("%s|%s|%s" % (media_url, now, uuid.uuid4().hex)).encode("utf-8")).hexdigest()[:24]
    records[relay_id] = {
        "target": media_url,
        "created_at": now,
    }
    safe_json_write(__media_relay_registry_path__, {"records": records, "updated_at": now})
    return "%s/media/%s?token=%s" % (base_url, relay_id, quote(token, safe=""))


def normalized_helper_url_for_display(helper_url):
    helper_url = (helper_url or "").strip().rstrip("/")
    if helper_url and not helper_url.startswith(("http://", "https://")):
        helper_url = "http://" + helper_url
    return helper_url


def helper_is_local(helper_url):
    parsed = urlparse(normalized_helper_url_for_display(helper_url))
    host = (parsed.hostname or "").lower()
    return host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("127.")


def media_url_is_local_to_kodi(media_url):
    parsed = urlparse(str(media_url or ""))
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme in ("http", "https"):
        return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")
    if scheme in ("ftp", "smb", "nfs"):
        return False
    return True


def helper_media_url_for_extraction(helper_url):
    media_url = current_video_path_for_extraction()
    if not helper_is_local(helper_url) and media_url_is_local_to_kodi(media_url):
        try:
            relay_url = register_media_relay_url(media_url)
            log("Embedded subtitles: using Kodi media relay for helper extraction")
            return relay_url
        except Exception as exc:
            raise RuntimeError(
                "Remote helper cannot read this Kodi-local media URL and Kodi media relay is unavailable: %s"
                % exc
            )
    return media_url


def current_total_seconds():
    player_id = active_video_player_id()
    if player_id is None:
        return 0
    props = jsonrpc("Player.GetProperties", {"playerid": player_id, "properties": ["totaltime"]})
    total = props.get("totaltime") or {}
    try:
        hours = int(total.get("hours") or 0)
        minutes = int(total.get("minutes") or 0)
        seconds = int(total.get("seconds") or 0)
        milliseconds = int(total.get("milliseconds") or 0)
    except Exception:
        return 0
    return hours * 3600 + minutes * 60 + seconds + (1 if milliseconds else 0)


def current_playback_seconds():
    player_id = active_video_player_id()
    if player_id is None:
        return 0
    props = jsonrpc("Player.GetProperties", {"playerid": player_id, "properties": ["time"]})
    current = props.get("time") or {}
    try:
        hours = int(current.get("hours") or 0)
        minutes = int(current.get("minutes") or 0)
        seconds = int(current.get("seconds") or 0)
        milliseconds = int(current.get("milliseconds") or 0)
    except Exception:
        return 0
    return hours * 3600 + minutes * 60 + seconds + (1 if milliseconds else 0)


def embedded_job_record(job_id, helper_url, source_language, ukrainian_language, video_info):
    return {
        "job_id": job_id,
        "helper_url": normalized_helper_url_for_display(helper_url),
        "source_language": source_language,
        "ukrainian_language": ukrainian_language,
        "playback_path": current_playback_path(),
        "playback_start_seconds": current_playback_seconds(),
        "title": video_info.get("tvshow_title") or video_info.get("title") or "",
        "episode_key": build_episode_key(video_info),
        "last_loaded_seconds": 0,
        "last_version": "",
        "created_at": int(time.time()),
        "updated_at": int(time.time()),
    }


def download_latest_embedded_helper_subtitle(helper_url, helper_token, job_id, version):
    ensure_workdir()
    return download_helper_embedded_dual_subtitle(
        helper_url=helper_url,
        helper_token=helper_token,
        job_id=job_id,
        output_dir=__workdir__,
        version=version or "latest",
        timeout=45,
    )


def queue_progressive_embedded_dual(source_language, ukrainian_language="uk", progress=None):
    helper_url = get_helper_url()
    if not helper_url:
        raise RuntimeError(__addon__.getLocalizedString(32045) or "Remote helper URL is not set.")

    helper_token = get_helper_token()
    media_url = helper_media_url_for_extraction(helper_url)
    video_info = ensure_video_imdb(get_video_info(), media_url)
    chunk_seconds = get_bounded_setting_int("embedded_helper_chunk_seconds", 300, 60, 1800)
    first_chunk_seconds = min(180, chunk_seconds)
    first_timeout = get_bounded_setting_int("embedded_helper_first_timeout", 240, 30, 900)
    max_seconds = current_total_seconds() or 7200
    playback_seconds = current_playback_seconds()
    start_seconds = max(0, playback_seconds - 60)
    release_name = build_release_name(video_info, media_url)

    if progress:
        progress.update(5, "Queueing helper extraction job...")
    log(
        "Embedded subtitles: queueing helper job (start=%ss, first_window=%ss, chunk=%ss)"
        % (start_seconds, first_chunk_seconds, chunk_seconds)
    )

    response = queue_helper_embedded_dual_job(
        helper_url=helper_url,
        helper_token=helper_token,
        media_url=media_url,
        source_language=source_language,
        ukrainian_language=ukrainian_language,
        imdb_id=video_info.get("imdb", "").strip(),
        release_name=release_name,
        tvshow_title=video_info.get("tvshow_title", "").strip(),
        season=clean_episode_number(video_info.get("season", "")),
        episode=clean_episode_number(video_info.get("episode", "")),
        title=video_info.get("title", "").strip(),
        year=video_info.get("year", "").strip(),
        start_seconds=start_seconds,
        chunk_seconds=chunk_seconds,
        first_chunk_seconds=first_chunk_seconds,
        max_seconds=max_seconds,
        timeout=45,
    )
    job_id = str(response.get("job_id") or "").strip()
    if not job_id:
        raise RuntimeError("Remote helper did not return an embedded subtitle job id.")

    record = embedded_job_record(job_id, helper_url, source_language, ukrainian_language, video_info)
    write_active_embedded_job(record)
    log("Queued helper embedded dual job %s for %s + Ukrainian" % (job_id[:8], language_label(source_language)))

    started = time.time()
    last_status = str(response.get("status") or "queued")
    while time.time() - started < first_timeout:
        if progress and progress.iscanceled():
            __dialog__.notification(
                __scriptname__,
                "Helper is still preparing dual subtitles in background.",
                xbmcgui.NOTIFICATION_INFO,
                3500,
            )
            return None

        elapsed = int(time.time() - started)
        percent = min(95, 10 + int((elapsed / float(first_timeout)) * 80))
        if progress:
            progress.update(percent, "Waiting for subtitles near current playback... [%s]" % last_status)

        time.sleep(2)
        job = get_helper_embedded_dual_job(helper_url, helper_token, job_id, timeout=20)
        last_status = str(job.get("status") or last_status)
        error = str(job.get("error") or "").strip()
        if last_status == "failed":
            clear_active_embedded_job()
            raise RuntimeError(error or "Remote helper failed while extracting embedded dual subtitles.")

        ready_seconds = int(job.get("latest_ready_seconds") or 0)
        if ready_seconds <= 0:
            continue

        version = str(job.get("latest_version") or ready_seconds)
        subtitle_path = download_latest_embedded_helper_subtitle(helper_url, helper_token, job_id, version)
        record["last_loaded_seconds"] = ready_seconds
        record["last_version"] = version
        record["updated_at"] = int(time.time())
        write_active_embedded_job(record)
        if progress:
            progress.update(100, "First helper subtitle chunk is ready.")
        return subtitle_path

    __dialog__.notification(
        __scriptname__,
        "Helper is still preparing dual subtitles; they will load automatically when ready.",
        xbmcgui.NOTIFICATION_INFO,
        5000,
    )
    return None


def generate_or_load_embedded_single(language_code, progress=None):
    video_path = current_video_path_for_extraction()
    streams = probe_embedded_subtitle_streams(video_path)
    stream = select_embedded_stream(streams, language_code)
    return extract_embedded_subtitle(video_path, stream, progress)


def generate_or_load_embedded_dual(source_language, ukrainian_language="uk", progress=None):
    video_path = current_video_path_for_extraction()
    streams = probe_embedded_subtitle_streams(video_path)
    source_stream = select_embedded_stream(streams, source_language)
    ukrainian_stream = select_embedded_stream(streams, ukrainian_language)
    dual_path = embedded_dual_cache_path(video_path, source_stream, ukrainian_stream)
    if os.path.isfile(dual_path) and os.path.getsize(dual_path) > 0:
        return dual_path

    source_path = extract_embedded_subtitle(video_path, source_stream, progress)
    ukrainian_path = extract_embedded_subtitle(video_path, ukrainian_stream, progress)
    if source_path.endswith(PARTIAL_SUFFIX + ".srt") or ukrainian_path.endswith(PARTIAL_SUFFIX + ".srt"):
        dual_path = dual_path[: -len(".ass")] + PARTIAL_SUFFIX + ".ass"
    return merge_two_subtitles_to_dual_ass(source_path, ukrainian_path, dual_path)


def file_mtime(path):
    try:
        translated = translatePath(path) if path.startswith("special://") else path
        return os.path.getmtime(translated)
    except Exception:
        try:
            return xbmcvfs.Stat(path).st_mtime()  # smb://, nfs:// and other Kodi paths
        except Exception:
            return 0


def sorted_sources(candidates, video_name, subtitle_context):
    ordered = []
    for source in candidates:
        _, name = split_kodi_path(source["path"])
        score = build_source_score(name, video_name, subtitle_context.get("names"))
        enriched = dict(source)
        enriched["_score"] = score
        enriched["_mtime"] = file_mtime(source["path"])
        ordered.append(enriched)
    ordered.sort(
        key=lambda item: (
            item["_score"][0],
            item["_score"][1],
            item["_score"][2],
            item["_mtime"],
            item["label"].lower(),
        ),
        reverse=True,
    )
    for source in ordered:
        source.pop("_score", None)
        source.pop("_mtime", None)
    return ordered


def local_copy(source_path):
    _, name = split_kodi_path(source_path)
    ext = os.path.splitext(name)[1].lower()
    local_path = os.path.join(__workdir__, "src_%s%s" % (uuid.uuid4().hex, ext))
    if not xbmcvfs.copy(source_path, local_path):
        raise IOError("Failed to copy %s" % source_path)
    return local_path


def extract_first_supported_from_zip(zip_path):
    local_zip = local_copy(zip_path)
    with zipfile.ZipFile(local_zip) as archive:
        for member in archive.namelist():
            ext = os.path.splitext(member)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            target = os.path.join(__workdir__, "zip_%s%s" % (uuid.uuid4().hex, ext))
            with archive.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            return {"path": target, "name": os.path.basename(member)}
    raise IOError("No supported subtitle file found in ZIP")


def custom_subtitle_folder_sources(video_name, subtitle_context):
    subtitle_dir = translatePath("special://subtitles")
    results = []
    if not subtitle_dir or not xbmcvfs.exists(subtitle_dir):
        return results
    try:
        _, files = xbmcvfs.listdir(subtitle_dir)
    except Exception as exc:
        log("Failed to list current subtitle cache: %s" % exc, xbmc.LOGWARNING)
        return results
    for name in sorted(files):
        ext = os.path.splitext(name)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            continue
        path = os.path.join(subtitle_dir, name)
        label = "Custom subtitle folder: %s" % name
        results.append({"path": path, "label": label, "source_label": "Custom"})
    return sorted_sources(results, video_name, subtitle_context)


def sibling_sources(video_name, subtitle_context):
    video_path = xbmc.Player().getPlayingFile() or xbmc.getInfoLabel("Player.Filenameandpath")
    results = []
    if not video_path:
        return results
    directory, _ = split_kodi_path(video_path)
    if not directory:
        return results
    try:
        _, files = xbmcvfs.listdir(directory)
    except Exception as exc:
        log("Failed to list sibling subtitles for %s: %s" % (video_path, exc), xbmc.LOGWARNING)
        return results
    for name in sorted(files):
        ext = os.path.splitext(name)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            continue
        path = directory.rstrip("/\\") + "/" + name
        lang = guess_language_from_name(name) or "auto"
        label = "Nearby subtitle: %s" % name
        results.append({"path": path, "label": label, "source_label": lang.upper()})
    return sorted_sources(results, video_name, subtitle_context)


def temp_sources(video_name, subtitle_context, limit=20):
    temp_dir = translatePath("special://temp")
    results = []
    if not temp_dir or not os.path.isdir(temp_dir):
        return results
    current_names = subtitle_context.get("names") or []
    recent_cutoff = time.time() - (24 * 60 * 60)
    scanned = 0
    for root, _, files in os.walk(temp_dir):
        scanned += 1
        if scanned > 200:
            break
        for name in files:
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            path = os.path.join(root, name)
            mtime = file_mtime(path)
            if mtime and mtime < recent_cutoff:
                continue
            score = build_source_score(name, video_name, current_names)
            if not any(score[:3]) and "subtitle" not in normalize_name(root):
                continue
            lang = guess_language_from_name(name) or "auto"
            results.append(
                {
                    "path": path,
                    "label": "Kodi temp subtitle: %s" % name,
                    "source_label": lang.upper(),
                }
            )
    return sorted_sources(results, video_name, subtitle_context)[:limit]


def known_subtitle_addon_temp_sources(video_name, subtitle_context):
    results = []
    for provider_name, special_path in KNOWN_SUBTITLE_ADDON_TEMP_DIRS:
        base_dir = translatePath(special_path)
        if not base_dir or not os.path.isdir(base_dir):
            continue
        try:
            names = sorted(os.listdir(base_dir))
        except Exception as exc:
            log("Failed to list %s temp subtitles: %s" % (provider_name, exc), xbmc.LOGWARNING)
            continue
        for name in names:
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            path = os.path.join(base_dir, name)
            lang = guess_language_from_name(name) or "auto"
            results.append(
                {
                    "path": path,
                    "label": "%s temp subtitle: %s" % (provider_name, name),
                    "source_label": lang.upper(),
                }
            )
    return sorted_sources(results, video_name, subtitle_context)


def _is_already_translated(path):
    _, name = split_kodi_path(path)
    lower = name.lower()
    if ".deepl." in lower:
        return True
    lang = guess_language_from_name(name)
    return lang == "uk"


def unique_sources():
    video_path = xbmc.Player().getPlayingFile() or xbmc.getInfoLabel("Player.Filenameandpath")
    _, video_name = split_kodi_path(video_path)
    subtitle_context = current_subtitle_context()
    sources = []
    seen = set()
    sources.extend(custom_subtitle_folder_sources(video_name, subtitle_context))
    sources.extend(known_subtitle_addon_temp_sources(video_name, subtitle_context))
    sources.extend(sibling_sources(video_name, subtitle_context))
    if not sources:
        sources.extend(temp_sources(video_name, subtitle_context))
    deduped = []
    for source in sources:
        path = source["path"]
        if path in seen:
            continue
        seen.add(path)
        if _is_already_translated(path):
            continue
        deduped.append(source)
    return deduped


def build_source_items():
    items = []
    action_label = __addon__.getLocalizedString(32040) or "Queue remote upload"
    for source in unique_sources():
        label = "%s -> Translate + %s" % (source["label"], action_label)
        items.append(
            {
                "label": label,
                "source_path": source["path"],
                "source_label": source["source_label"],
            }
        )
    return items


def source_cache_path(source_path, source_language, output_name_hint=None):
    _, name = split_kodi_path(output_name_hint or source_path)
    name = name or output_name_hint or source_path
    extension = os.path.splitext(name)[1].lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError("Unsupported subtitle format: %s" % extension)
    cache_basis = "%s|%s|%s|dualass" % (source_path, file_mtime(source_path), source_language)
    cache_key = hashlib.sha1(cache_basis.encode("utf-8")).hexdigest()[:12]
    target_name = "%s.%s.uk.deepl.ass" % (safe_stem(name), cache_key)
    return os.path.join(__workdir__, target_name)


def generate_or_load_translated_subtitle(source_path, is_cancelled=None):
    ensure_workdir()
    cleanup_workdir()

    source_language = get_source_language()
    output_path = source_cache_path(source_path, source_language)
    if os.path.exists(output_path):
        return output_path

    translator = get_translator(is_cancelled)
    _, source_name = split_kodi_path(source_path)
    local_source = local_copy(source_path)
    info = generate_translated_subtitle(
        local_source,
        __workdir__,
        translator,
        source_language,
        source_name_hint=source_name or source_path,
        output_name_hint=source_name or source_path,
        output_path=output_path,
    )
    return info["path"]


def check_and_maybe_download_os(source_path):
    video_info = ensure_video_imdb(get_video_info(), source_path)
    imdb_id = video_info.get("imdb", "")
    title = video_info.get("title", "")
    year = video_info.get("year", "")
    season = clean_episode_number(video_info.get("season", ""))
    episode = clean_episode_number(video_info.get("episode", ""))
    if is_episode_video(video_info):
        title = video_info.get("tvshow_title", "")
        year = ""  # year of the show or of the episode, Kodi does not say which
        if not season or not episode:
            log("OS check: episode without season/episode number, skipping check")
            return None

    if not imdb_id and not title:
        log("OS check: no video info, skipping check")
        return None

    log("OS check: imdb=%s title=%s year=%s" % (imdb_id, title, year))

    try:
        found = check_ukrainian_subtitles(
            imdb_id=imdb_id, title=title, year=year, season=season, episode=episode
        )
    except Exception as exc:
        log("OS check failed: %s" % exc, xbmc.LOGWARNING)
        return None

    if not found:
        log("OS check: no Ukrainian subs found")
        return None

    log("OS check: found %d Ukrainian sub(s)" % len(found))

    choice_labels = format_choice_list(found)
    choice_labels.append("[DeepL] Translate with DeepL instead")

    selected = __dialog__.select(
        "Ukrainian subtitles on OpenSubtitles",
        choice_labels,
    )

    if selected < 0:
        return "CANCEL"

    if selected == len(choice_labels) - 1:
        return None

    chosen = found[selected]
    file_id = chosen.get("file_id")
    if not file_id:
        log("OS download: no file_id", xbmc.LOGWARNING)
        return None

    log("OS download: file_id=%s release=%s" % (file_id, chosen.get("release", "")))

    os_user = get_setting("os_username", "")
    os_pass = get_setting("os_password", "")
    auth_token = None
    if os_user and os_pass:
        try:
            auth_token = os_login(os_user, os_pass)
        except Exception as exc:
            log("OS login failed: %s, trying anonymous" % exc, xbmc.LOGWARNING)

    ensure_workdir()
    ua_path = download_subtitle(file_id, auth_token=auth_token, output_dir=__workdir__)
    if ua_path and os.path.isfile(ua_path):
        log("OS download OK: %s (%d bytes)" % (ua_path, os.path.getsize(ua_path)))
        return ua_path

    log("OS download failed", xbmc.LOGWARNING)
    __dialog__.notification(
        __scriptname__,
        "Download failed, falling back to DeepL",
        xbmcgui.NOTIFICATION_WARNING,
        3000,
    )
    return None


def build_release_name(video_info, fallback_path):
    release_name = video_info.get("filename", "") or ""
    if release_name:
        return release_name

    filepath = video_info.get("filepath", "") or ""
    if filepath:
        _, release_name = split_kodi_path(filepath)
        if release_name:
            return release_name

    title = video_info.get("title", "") or ""
    if title:
        return title

    return os.path.basename(fallback_path)


def clean_episode_number(value):
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        number = int(float(text))
    except Exception:
        return ""
    return str(number) if number >= 0 else ""


def build_episode_key(video_info):
    season = clean_episode_number(video_info.get("season", ""))
    episode = clean_episode_number(video_info.get("episode", ""))
    if not season or not episode:
        return ""
    return "S%02dE%02d" % (int(season), int(episode))


def is_episode_video(video_info):
    return bool(
        (video_info.get("tvshow_title") or "").strip()
        or clean_episode_number(video_info.get("season", ""))
        or clean_episode_number(video_info.get("episode", ""))
    )


def ensure_video_imdb(video_info, fallback_path=""):
    imdb_id = str(video_info.get("imdb", "") or "").replace("tt", "").strip()
    if imdb_id.isdigit():
        video_info["imdb"] = imdb_id
        return video_info
    if is_episode_video(video_info):
        # The search below knows only movies: an episode called "Pilot" would get the id of a film "Pilot".
        return video_info

    release_name = build_release_name(
        video_info,
        fallback_path or video_info.get("filepath", "") or video_info.get("filename", ""),
    )
    cache_key = "|".join(
        [
            str(video_info.get("title", "") or ""),
            str(video_info.get("original_title", "") or ""),
            str(video_info.get("tvshow_title", "") or ""),
            str(video_info.get("season", "") or ""),
            str(video_info.get("episode", "") or ""),
            str(video_info.get("year", "") or ""),
            str(release_name or ""),
            str(video_info.get("filename", "") or ""),
        ]
    )

    cached = _RESOLVED_IMDB_CACHE.get(cache_key)
    if cached:
        video_info["imdb"] = cached
        return video_info

    resolved = resolve_imdb_id(
        imdb_id=imdb_id,
        title=video_info.get("title", ""),
        original_title=video_info.get("original_title", ""),
        year=video_info.get("year", ""),
        release_name=release_name,
        filename=video_info.get("filename", ""),
    )
    if not resolved:
        log(
            "IMDb resolve failed [title=%s, original_title=%s, year=%s, release=%s, filename=%s]"
            % (
                video_info.get("title", ""),
                video_info.get("original_title", ""),
                video_info.get("year", ""),
                release_name,
                video_info.get("filename", ""),
            )
        )
        return video_info

    resolved_imdb = str(resolved.get("imdb_id", "")).strip()
    if resolved_imdb:
        video_info["imdb"] = resolved_imdb
        _RESOLVED_IMDB_CACHE[cache_key] = resolved_imdb
        log(
            "Resolved IMDb id via OpenSubtitles search: %s (query=%s, match=%s, feature=%s)"
            % (
                resolved_imdb,
                resolved.get("query", ""),
                resolved.get("matched_by", ""),
                resolved.get("feature_title", ""),
            )
        )
    return video_info


def build_helper_lookup_summary(video_info, release_name, source_name):
    details = []
    imdb_id = (video_info.get("imdb", "") or "").strip()
    title = (video_info.get("title", "") or "").strip()
    tvshow_title = (video_info.get("tvshow_title", "") or "").strip()
    episode_key = build_episode_key(video_info)
    year = (video_info.get("year", "") or "").strip()
    if imdb_id:
        details.append("imdb=%s" % imdb_id)
    if tvshow_title:
        details.append("show=%s" % tvshow_title)
    if episode_key:
        details.append("episode=%s" % episode_key)
    if release_name:
        details.append("release=%s" % release_name)
    if source_name:
        details.append("source=%s" % source_name)
    if title:
        details.append("title=%s" % title)
    if year:
        details.append("year=%s" % year)
    return ", ".join(details) if details else "no lookup metadata"


def helper_cache_message(prefix, details, reason=""):
    message = prefix
    if details:
        message = "%s [%s]" % (message, details)
    if reason:
        message = "%s: %s" % (message, reason)
    return message


def helper_lookup_context(fallback_path="", source_path=""):
    lookup_path = source_path or fallback_path or ""
    video_info = ensure_video_imdb(get_video_info(), lookup_path)
    release_name = build_release_name(video_info, lookup_path)
    _, source_name = split_kodi_path(lookup_path)
    if not source_name:
        _, source_name = split_kodi_path(video_info.get("filepath", "") or video_info.get("filename", ""))
    if not source_name and lookup_path:
        source_name = os.path.basename(lookup_path)

    context = {
        "imdb_id": video_info.get("imdb", "").strip(),
        "release_name": release_name,
        "source_filename": source_name or lookup_path,
        "title": video_info.get("title", "").strip(),
        "year": video_info.get("year", "").strip(),
        "tvshow_title": video_info.get("tvshow_title", "").strip(),
        "season": clean_episode_number(video_info.get("season", "")),
        "episode": clean_episode_number(video_info.get("episode", "")),
    }
    context["lookup_details"] = build_helper_lookup_summary(
        video_info,
        release_name,
        context["source_filename"],
    )
    return video_info, context


def upload_dual_subtitle_to_helper(ass_path, source_path="", source_language=""):
    helper_url = get_helper_url()
    if not helper_url:
        log("Dualsub helper cache save skipped: helper URL is empty")
        return
    if not ass_path or not os.path.isfile(ass_path):
        log("Dualsub helper cache save skipped: missing ASS file %s" % ass_path, xbmc.LOGWARNING)
        return

    _, source_name = split_kodi_path(source_path)
    detected_source_language = (
        normalize_subtitle_language(source_language)
        or normalize_subtitle_language(guess_language_from_name(source_name or source_path))
    )
    setting_language = get_source_language()
    if not detected_source_language and setting_language in ("cs", "sk"):
        detected_source_language = setting_language

    _, context = helper_lookup_context(ass_path, source_path or ass_path)
    if not context["imdb_id"] and not any(
        (context["release_name"], context["source_filename"], context["title"], context["tvshow_title"])
    ):
        log("Dualsub helper cache save skipped: no lookup metadata [%s]" % context["lookup_details"], xbmc.LOGWARNING)
        return

    try:
        response = upload_helper_dual_subtitle(
            helper_url=helper_url,
            helper_token=get_helper_token(),
            subtitle_path=ass_path,
            imdb_id=context["imdb_id"],
            release_name=context["release_name"],
            source_filename=context["source_filename"],
            title=context["title"],
            year=context["year"],
            tvshow_title=context["tvshow_title"],
            season=context["season"],
            episode=context["episode"],
            source_language=detected_source_language,
        )
        log(
            "Dualsub helper cache saved: %s [%s]"
            % (response.get("subtitle_filename", os.path.basename(ass_path)), context["lookup_details"])
        )
    except HelperUploadError as exc:
        if exc.code == 404:
            log("Dualsub helper cache save skipped: this helper version has no dualsub cache")
            return
        message = helper_cache_message("Dualsub helper cache save failed", context["lookup_details"], str(exc))
        log(message, xbmc.LOGWARNING)
        __dialog__.notification(__scriptname__, message, xbmcgui.NOTIFICATION_WARNING, 5000)


def cached_dualsub_source_items():
    helper_url = get_helper_url()
    if not helper_url:
        return []

    video_path = current_playback_path()
    _, context = helper_lookup_context(video_path, video_path)
    if not context["imdb_id"] and not any(
        (context["release_name"], context["source_filename"], context["title"], context["tvshow_title"])
    ):
        log("Saved dualsub lookup skipped: no lookup metadata [%s]" % context["lookup_details"], xbmc.LOGWARNING)
        return []

    try:
        cached = download_helper_cached_dualsub(
            helper_url=helper_url,
            helper_token=get_helper_token(),
            output_dir=__workdir__,
            imdb_id=context["imdb_id"],
            release_name=context["release_name"],
            source_filename=context["source_filename"],
            title=context["title"],
            year=context["year"],
            tvshow_title=context["tvshow_title"],
            season=context["season"],
            episode=context["episode"],
        )
    except HelperUploadError as exc:
        if exc.code == 404:
            log("Saved dualsub lookup skipped: this helper version has no dualsub cache")
            return []
        message = helper_cache_message("Saved dualsub lookup failed", context["lookup_details"], str(exc))
        log(message, xbmc.LOGWARNING)
        __dialog__.notification(__scriptname__, message, xbmcgui.NOTIFICATION_WARNING, 5000)
        return []

    if not cached or not cached.get("found"):
        reason = ""
        if isinstance(cached, dict):
            reason = str(cached.get("reason") or "").strip()
        log(helper_cache_message("Saved dualsub lookup: no cached dualsub", context["lookup_details"], reason))
        return []

    cached_path = cached.get("path")
    if not cached_path or not os.path.isfile(cached_path):
        message = helper_cache_message(
            "Saved dualsub lookup failed",
            context["lookup_details"],
            "helper returned no readable subtitle file",
        )
        log(message, xbmc.LOGWARNING)
        __dialog__.notification(__scriptname__, message, xbmcgui.NOTIFICATION_WARNING, 5000)
        return []

    matched_by = cached.get("matched_by", "match")
    log(
        "Saved dualsub lookup: using %s (match=%s, query=%s)"
        % (os.path.basename(cached_path), matched_by, cached.get("lookup_summary", context["lookup_details"]))
    )
    return [
        {
            "label": "Saved dualsub from helper [%s]" % matched_by,
            "action": "cached_dual",
            "source_label": "SAVED DUAL",
            "params": {"path": cached_path},
        }
    ]


def build_dual_subtitle_from_ukrainian(source_path, ukrainian_path):
    _, source_name = split_kodi_path(source_path)
    local_source = local_copy(source_path)
    output_name = "%s.dual.ass" % safe_stem(source_name or "subtitle")
    output_path = os.path.join(__workdir__, output_name)
    dual_path = merge_two_subtitles_to_dual_ass(local_source, ukrainian_path, output_path)
    upload_dual_subtitle_to_helper(dual_path, source_path=source_path)
    return dual_path


def check_helper_for_cached_translation(source_path):
    helper_url = get_helper_url()
    if not helper_url:
        log("Helper cache check skipped: helper URL is empty")
        return None

    video_info = ensure_video_imdb(get_video_info(), source_path)
    imdb_id = video_info.get("imdb", "").strip()
    helper_token = get_helper_token()
    release_name = build_release_name(video_info, source_path)
    _, source_name = split_kodi_path(source_path)
    title = video_info.get("title", "").strip()
    year = video_info.get("year", "").strip()
    tvshow_title = video_info.get("tvshow_title", "").strip()
    season = clean_episode_number(video_info.get("season", ""))
    episode = clean_episode_number(video_info.get("episode", ""))
    lookup_details = build_helper_lookup_summary(video_info, release_name, source_name or source_path)
    if not imdb_id:
        log("Helper cache check: IMDb missing, trying fallback lookup [%s]" % lookup_details)

    if not imdb_id and not any((release_name, source_name, title)):
        log("Helper cache check skipped: no lookup metadata [%s]" % lookup_details, xbmc.LOGWARNING)
        return None

    try:
        cached = download_helper_cached_subtitle(
            helper_url=helper_url,
            helper_token=helper_token,
            output_dir=__workdir__,
            imdb_id=imdb_id,
            release_name=release_name,
            source_filename=source_name or source_path,
            title=title,
            year=year,
            tvshow_title=tvshow_title,
            season=season,
            episode=episode,
        )
    except HelperUploadError as exc:
        message = helper_cache_message("Saved translation lookup failed", lookup_details, str(exc))
        log("Helper cache check failed: %s" % message, xbmc.LOGWARNING)
        __dialog__.notification(__scriptname__, message, xbmcgui.NOTIFICATION_WARNING, 5000)
        return None

    if not cached or not cached.get("found"):
        reason = ""
        if isinstance(cached, dict):
            reason = str(cached.get("reason") or "").strip()
        message = helper_cache_message(
            "Helper cache check: no saved translation",
            lookup_details,
            reason or "no match on helper",
        )
        log(message)
        return None

    path = cached.get("path")
    if not path or not os.path.isfile(path):
        message = helper_cache_message(
            "Helper cache check: helper returned invalid file path",
            lookup_details,
            "missing downloaded cache file",
        )
        log(message, xbmc.LOGWARNING)
        __dialog__.notification(__scriptname__, message, xbmcgui.NOTIFICATION_WARNING, 5000)
        return None

    log(
        "Helper cache check: using %s (job_status=%s match=%s, query=%s)"
        % (
            os.path.basename(path),
            cached.get("job_status", "unknown"),
            cached.get("matched_by", "unknown"),
            cached.get("lookup_summary", lookup_details),
        )
    )
    __dialog__.notification(
        __scriptname__,
        "Using saved translation from LibreELEC helper [%s]"
        % cached.get("matched_by", "match"),
        xbmcgui.NOTIFICATION_INFO,
        3500,
    )
    return path


def notify_upload_success(response, auto_submit):
    message = __addon__.getLocalizedString(32044 if auto_submit else 32042)
    job_id = ""
    if isinstance(response, dict):
        job_id = response.get("job_id", "")
    if job_id:
        message = "%s [%s]" % (message, job_id[:8])
    __dialog__.notification(
        __scriptname__,
        message,
        xbmcgui.NOTIFICATION_INFO,
        5000,
    )


def try_upload_to_opensubtitles(ass_path):
    if not get_setting_bool("auto_upload", False):
        return

    helper_url = get_helper_url()
    if not helper_url:
        log("Upload skipped: helper URL is empty", xbmc.LOGWARNING)
        __dialog__.notification(
            __scriptname__,
            __addon__.getLocalizedString(32045),
            xbmcgui.NOTIFICATION_WARNING,
            3000,
        )
        return

    video_info = ensure_video_imdb(get_video_info(), ass_path)
    imdb_id = video_info.get("imdb", "").strip()
    if not imdb_id:
        details = build_helper_lookup_summary(video_info, build_release_name(video_info, ass_path), os.path.basename(ass_path))
        log("OpenSubtitles upload skipped: missing IMDb id for current video [%s]" % details)
        return

    try:
        srt_path = extract_srt_from_ass(ass_path)
    except UploadError as exc:
        log("Upload: failed to extract SRT: %s" % exc, xbmc.LOGWARNING)
        __dialog__.notification(
            __scriptname__,
            "%s: %s" % (__addon__.getLocalizedString(32043), exc),
            xbmcgui.NOTIFICATION_ERROR,
            5000,
        )
        return

    helper_token = get_helper_token()
    os_user = get_setting("os_username", "")
    os_pass = get_setting("os_password", "")
    auto_submit = get_setting_bool("auto_submit", False)
    machine_translated = get_setting_bool("mark_machine_translated", True)
    release_name = build_release_name(video_info, ass_path)
    tvshow_title = video_info.get("tvshow_title", "").strip()
    season = clean_episode_number(video_info.get("season", ""))
    episode = clean_episode_number(video_info.get("episode", ""))

    try:
        log("Queueing helper upload for %s" % os.path.basename(srt_path))
        response = queue_helper_upload(
            helper_url=helper_url,
            helper_token=helper_token,
            subtitle_path=srt_path,
            language="uk",
            imdb_id=imdb_id,
            fps="25.000",
            release_name=release_name,
            tvshow_title=tvshow_title,
            season=season,
            episode=episode,
            username=os_user,
            password=os_pass,
            machine_translated=machine_translated,
            auto_submit=auto_submit,
            comment="DeepL translated from Czech/Slovak",
        )
        log("Helper accepted upload job: %s" % response)
        notify_upload_success(response, auto_submit)
    except HelperUploadError as exc:
        log("Helper upload failed for %s: %s" % (release_name, exc), xbmc.LOGWARNING)
        __dialog__.notification(
            __scriptname__,
            "%s [%s]: %s" % (__addon__.getLocalizedString(32043), release_name, exc),
            xbmcgui.NOTIFICATION_ERROR,
            5000,
        )


def search():
    ensure_workdir()
    cleanup_workdir()
    cached_dual_items = cached_dualsub_source_items()
    embedded_items = embedded_subtitle_source_items()
    has_deepl_key = bool(get_setting("deepl_api_key").strip())

    for item in cached_dual_items:
        add_plugin_item(
            item["label"],
            item["action"],
            item["source_label"],
            item.get("params") or {},
        )

    for item in embedded_items:
        add_plugin_item(
            item["label"],
            item["action"],
            item["source_label"],
            item.get("params") or {},
        )

    if not has_deepl_key:
        if cached_dual_items or embedded_items:
            add_action_item("Open settings", "settings", "Settings")
            return
        add_action_item(__addon__.getLocalizedString(32033), "settings", "Setup")
        add_action_item("Open settings", "settings", "Settings")
        return

    items = build_source_items()
    if items:
        for item in items:
            add_download_item(item["label"], item["source_path"], item["source_label"])
    else:
        add_action_item(__addon__.getLocalizedString(32031), "noop", "Info")

    add_action_item("Browse subtitle file", "browse", "Browse")
    add_action_item("Open settings", "settings", "Settings")


def translation_error_text(exc):
    if isinstance(exc, EmptySubtitleError):
        return __addon__.getLocalizedString(32034)
    return str(exc)


def browse_and_generate():
    mask = ".zip|" + "|".join(SUPPORTED_EXTENSIONS)
    default_path = translatePath("special://subtitles")
    source = __dialog__.browse(
        1,
        "Choose subtitle file",
        "video",
        mask,
        False,
        False,
        default_path,
        False,
    )
    if not source or source == default_path:
        return None

    source_language = get_source_language()
    try:
        translator = get_translator()
        if source.lower().endswith(".zip"):
            prepared = extract_first_supported_from_zip(source)
            prepared_path = prepared["path"]
            prepared_name = prepared["name"]
        else:
            prepared_path = local_copy(source)
            _, prepared_name = split_kodi_path(source)
        info = generate_translated_subtitle(
            prepared_path,
            __workdir__,
            translator,
            source_language,
            source_name_hint=prepared_name or source,
            output_name_hint=prepared_name or source,
        )
        info["source_path"] = source
        return info
    except Exception as exc:
        __dialog__.ok(__scriptname__, "%s\n%s" % (__addon__.getLocalizedString(32030), translation_error_text(exc)))
        return None


def handle_action():
    action = params().get("action", "search")
    if action in ("search", "manualsearch"):
        search()
        return

    if action == "browse":
        ensure_workdir()
        info = browse_and_generate()
        if info:
            upload_dual_subtitle_to_helper(
                info["path"],
                source_path=info.get("source_path", ""),
                source_language=info.get("detected_language", ""),
            )
            try_upload_to_opensubtitles(info["path"])
            download(info["path"])
        return

    if action == "cached_dual":
        cached_path = params().get("path", "")
        if cached_path and os.path.isfile(cached_path):
            download(cached_path)
        else:
            message = "Saved dualsub is no longer available on this device."
            log(message, xbmc.LOGWARNING)
            __dialog__.notification(__scriptname__, message, xbmcgui.NOTIFICATION_WARNING, 4000)
        return

    if action == "embedded_single":
        language_code = normalize_subtitle_language(params().get("language", "uk")) or "uk"
        progress = xbmcgui.DialogProgress()
        progress.create(__scriptname__, "Extracting embedded %s subtitles..." % language_label(language_code))
        try:
            path = generate_or_load_embedded_single(language_code, progress)
            progress.close()
            download(path)
        except ExtractionCancelled:
            progress.close()
            log("User cancelled the extraction")
        except Exception as exc:
            progress.close()
            message = "Could not extract embedded subtitle track.\nLanguage: %s\nReason: %s" % (
                language_label(language_code),
                exc,
            )
            log(message, xbmc.LOGWARNING)
            __dialog__.ok(__scriptname__, message)
        return

    if action == "embedded_dual":
        source_language = normalize_subtitle_language(params().get("source_language", "sk")) or "sk"
        ukrainian_language = normalize_subtitle_language(params().get("ukrainian_language", "uk")) or "uk"
        progress = xbmcgui.DialogProgress()
        progress.create(
            __scriptname__,
            "Extracting embedded %s + Ukrainian subtitles..."
            % language_label(source_language),
        )
        try:
            path = generate_or_load_embedded_dual(source_language, ukrainian_language, progress)
            progress.close()
            download(path)
        except ExtractionCancelled:
            progress.close()
            log("User cancelled the extraction")
        except Exception as exc:
            progress.close()
            message = "Could not build embedded dual subtitles.\nSource: %s\nReason: %s" % (
                "%s + %s" % (language_label(source_language), language_label(ukrainian_language)),
                exc,
            )
            log(message, xbmc.LOGWARNING)
            __dialog__.ok(__scriptname__, message)
        return

    if action == "embedded_helper_dual":
        source_language = normalize_subtitle_language(params().get("source_language", "sk")) or "sk"
        ukrainian_language = normalize_subtitle_language(params().get("ukrainian_language", "uk")) or "uk"
        progress = xbmcgui.DialogProgress()
        progress.create(
            __scriptname__,
            "Preparing helper dual subtitles: %s + Ukrainian..."
            % language_label(source_language),
        )
        try:
            path = queue_progressive_embedded_dual(source_language, ukrainian_language, progress=progress)
            progress.close()
            if path:
                download(path)
        except HelperUploadError as exc:
            progress.close()
            message = "Could not prepare helper dual subtitles.\nSource: %s\nReason: %s" % (
                "%s + %s" % (language_label(source_language), language_label(ukrainian_language)),
                exc,
            )
            log(message, xbmc.LOGWARNING)
            __dialog__.ok(__scriptname__, message)
        except Exception as exc:
            progress.close()
            message = "Could not prepare helper dual subtitles.\nSource: %s\nReason: %s" % (
                "%s + %s" % (language_label(source_language), language_label(ukrainian_language)),
                exc,
            )
            log(message, xbmc.LOGWARNING)
            __dialog__.ok(__scriptname__, message)
        return

    if action == "download":
        source_path = params().get("source", "")
        if not source_path:
            return

        ensure_workdir()
        cleanup_workdir()
        os_result = check_and_maybe_download_os(source_path)

        if os_result == "CANCEL":
            log("User cancelled")
            return

        if os_result and os.path.isfile(os_result):
            log("Using OS Ukrainian subtitle: %s" % os_result)
            try:
                dual_path = build_dual_subtitle_from_ukrainian(source_path, os_result)
                download(dual_path)
            except Exception as exc:
                __dialog__.ok(__scriptname__, "Merge failed:\n%s" % exc)
            return

        helper_result = check_helper_for_cached_translation(source_path)
        if helper_result and os.path.isfile(helper_result):
            try:
                dual_path = build_dual_subtitle_from_ukrainian(source_path, helper_result)
                download(dual_path)
            except Exception as exc:
                __dialog__.ok(__scriptname__, "Merge failed:\n%s" % exc)
            return

        progress = xbmcgui.DialogProgress()
        progress.create(__scriptname__, __addon__.getLocalizedString(32035))
        try:
            translated_path = generate_or_load_translated_subtitle(source_path, progress.iscanceled)
            progress.close()
            upload_dual_subtitle_to_helper(translated_path, source_path=source_path)
            try_upload_to_opensubtitles(translated_path)
            download(translated_path)
        except DeepLCancelled:
            progress.close()
            log("User cancelled the translation")
        except DeepLError as exc:
            progress.close()
            __dialog__.ok(__scriptname__, str(exc))
        except Exception as exc:
            progress.close()
            __dialog__.ok(
                __scriptname__,
                "%s\nSource: %s\nReason: %s"
                % (__addon__.getLocalizedString(32030), os.path.basename(source_path), translation_error_text(exc)),
            )
        return

    if action == "settings":
        __addon__.openSettings()
        add_action_item("Settings updated. Search again to refresh.", "search", "Info")
        return

    if action == "noop":
        return

    log("Unknown action: %s" % action, xbmc.LOGWARNING)


try:
    handle_action()
except Exception as exc:
    log("Action failed: %s\n%s" % (exc, traceback.format_exc()), xbmc.LOGERROR)
    __dialog__.notification(__scriptname__, str(exc) or exc.__class__.__name__, xbmcgui.NOTIFICATION_ERROR, 5000)
finally:
    # Kodi's subtitle dialog waits for this, also after an error.
    end_directory()
