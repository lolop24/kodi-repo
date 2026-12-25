# -*- coding: utf-8 -*-
"""File hashing and metadata extraction for subtitle matching."""
import os
import struct

import xbmcvfs
import xbmc
import xbmcgui

from urllib.parse import unquote
from resources.lib.utilities import get_file_size, is_remote_media_path, log


_HASH_CACHE_PATH = "TDS.Hash.Path"
_HASH_CACHE_SIZE = "TDS.Hash.Size"
_HASH_CACHE_OSHASH = "TDS.Hash.OSHash"


def get_file_data(file_original_path, skip_remote_hash=False):
    item = {"temp": False, "rar": False, "file_original_path": file_original_path}
    log(__name__, "Processing item: %s" % item)

    if file_original_path.find("http") > -1:
        orig_path = xbmc.getInfoLabel('Window(10000).Property(videoinfo.current_path)')
        orig_size = xbmc.getInfoLabel('Window(10000).Property(videoinfo.current_size)')
        orig_oshash = xbmc.getInfoLabel('Window(10000).Property(videoinfo.current_oshash)')
        if orig_path:
            item["basename"] = os.path.basename(str(orig_path))
            item["file_original_path"] = str(orig_path)
        if orig_size:
            item["file_size"] = int(orig_size)
        if orig_oshash:
            item["moviehash"] = orig_oshash
        if any((orig_path, orig_size, orig_oshash)):
            return item
        item["temp"] = True

    elif file_original_path.find("rar://") > -1:
        item["rar"] = True
        item["file_original_path"] = os.path.dirname(file_original_path[6:])
        item["basename"] = os.path.basename(file_original_path)

    elif file_original_path.find("stack://") > -1:
        stack_path = file_original_path.split(" , ")
        item["file_original_path"] = stack_path[0][8:]

    if not item["temp"]:
        item["basename"] = os.path.basename(file_original_path)
        skip_hash = skip_remote_hash and is_remote_media_path(item["file_original_path"])
        cached = _get_cached_hash(item["file_original_path"])
        # An entry without a hash may only say that hashing was switched off at that time
        if cached and (cached[1] or skip_hash):
            item["file_size"], item["moviehash"] = cached
            log(__name__, "Using cached file metadata for %s" % item["file_original_path"])
            return item

        if skip_hash:
            item["file_size"] = get_file_size(item["file_original_path"], item["rar"])
            item["moviehash"] = ""
            log(__name__, "Skipping moviehash for remote path: %s" % item["file_original_path"])
            _set_cached_hash(item["file_original_path"], item["file_size"], item["moviehash"])
            return item

        try:
            item["file_size"], item["moviehash"] = _hash_file(
                item["file_original_path"], item["rar"]
            )
            _set_cached_hash(item["file_original_path"], item["file_size"], item["moviehash"])
        except Exception as e:
            log(__name__, "Hash error: %s" % e)
            item["file_size"] = 0
            item["moviehash"] = ""
    return item


def _get_cached_hash(file_path):
    try:
        window = xbmcgui.Window(10000)
        cached_path = window.getProperty(_HASH_CACHE_PATH)
        cached_size = window.getProperty(_HASH_CACHE_SIZE)
        cached_hash = window.getProperty(_HASH_CACHE_OSHASH)
        if cached_path == file_path and cached_size:
            return int(cached_size), cached_hash
    except Exception as exc:
        log(__name__, "Cache read error: %s" % exc)
    return None


def _set_cached_hash(file_path, file_size, moviehash):
    try:
        window = xbmcgui.Window(10000)
        window.setProperty(_HASH_CACHE_PATH, str(file_path or ""))
        window.setProperty(_HASH_CACHE_SIZE, str(file_size or 0))
        window.setProperty(_HASH_CACHE_OSHASH, str(moviehash or ""))
    except Exception as exc:
        log(__name__, "Cache write error: %s" % exc)


def _hash_file(file_path, rar):
    if rar:
        return _hash_rar(unquote(file_path))

    long_long_format = "q"
    byte_size = struct.calcsize(long_long_format)
    with xbmcvfs.File(file_path) as f:
        file_size = f.size()
        hash_ = file_size
        if file_size < 65536 * 2:
            return file_size, ""
        buffer = f.readBytes(65536)
        f.seek(max(0, file_size - 65536), 0)
        buffer += f.readBytes(65536)

    for x in range(int(65536 / byte_size) * 2):
        size = x * byte_size
        (l_value,) = struct.unpack(long_long_format, buffer[size:size + byte_size])
        hash_ += l_value
        hash_ = hash_ & 0xFFFFFFFFFFFFFFFF

    return file_size, "%016x" % hash_


def _hash_rar(first_rar_file):
    f = xbmcvfs.File(first_rar_file)
    a = f.readBytes(4)
    if a != b"Rar!":
        raise Exception("Not a rar file.")
    seek = 0
    for i in range(4):
        f.seek(max(0, seek), 0)
        a = f.readBytes(100)
        type_, flag, size = struct.unpack("<BHH", a[2:2 + 5])
        if 0x74 == type_:
            if 0x30 != struct.unpack("<B", a[25:25 + 1])[0]:
                raise Exception("Bad compression method.")
            s_divide_body_start = seek + size
            s_divide_body, s_unpack_size = struct.unpack("<II", a[7:7 + 2 * 4])
            if flag & 0x0100:
                s_unpack_size = (struct.unpack("<I", a[36:36 + 4])[0] << 32) + s_unpack_size
            last_rar_file = _get_last_split(first_rar_file, (s_unpack_size - 1) // s_divide_body)
            hash_ = _add_file_hash(first_rar_file, s_unpack_size, s_divide_body_start)
            hash_ = _add_file_hash(last_rar_file, hash_, (s_unpack_size % s_divide_body) + s_divide_body_start - 65536)
            f.close()
            return s_unpack_size, "%016x" % hash_
        seek += size
    raise Exception("No body block in rar.")


def _get_last_split(first_rar_file, x):
    if first_rar_file[-3:] == "001":
        return first_rar_file[:-3] + ("%03d" % (x + 1))
    if first_rar_file[-11:-6] == ".part":
        return first_rar_file[0:-6] + ("%02d" % (x + 1)) + first_rar_file[-4:]
    if first_rar_file[-10:-5] == ".part":
        return first_rar_file[0:-5] + ("%1d" % (x + 1)) + first_rar_file[-4:]
    return first_rar_file[0:-2] + ("%02d" % (x - 1))


def _add_file_hash(name, hash_, seek):
    f = xbmcvfs.File(name)
    f.seek(max(0, seek), 0)
    for i in range(8192):
        hash_ += struct.unpack("<q", f.readBytes(8))[0]
        hash_ = hash_ & 0xffffffffffffffff
    f.close()
    return hash_
