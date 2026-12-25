# -*- coding: utf-8 -*-
"""Wrapper that launches the external OpenSubtitles browser uploader script."""

import os
import subprocess
import sys


class UploadError(Exception):
    pass


def find_uploader_script(configured_path=""):
    """Return a valid path to uploader.py or None."""
    if configured_path and os.path.isfile(configured_path):
        return configured_path

    # Well-known locations
    candidates = [
        os.path.join(
            os.path.expanduser("~"),
            "Documents", "Playground", "opensubtitles_web_uploader", "uploader.py",
        ),
        os.path.join(os.path.dirname(__file__), "..", "..", "uploader.py"),
    ]
    for path in candidates:
        path = os.path.normpath(path)
        if os.path.isfile(path):
            return path
    return None


def extract_srt_from_ass(ass_path, output_path=None):
    """Extract the Ukrainian (bottom-style) lines from dual ASS back to SRT for upload.

    OpenSubtitles expects plain SRT, not dual ASS format.
    Returns path to generated SRT file.
    """
    if output_path is None:
        base = os.path.splitext(ass_path)[0]
        output_path = base + ".upload.srt"

    events = []
    with open(ass_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if not line.startswith("Dialogue:"):
                continue
            # Only bottom-style lines (Ukrainian translation)
            if ",bottom-style," not in line:
                continue
            parts = line.split(",", 9)
            if len(parts) < 10:
                continue
            start = parts[1].strip()
            end = parts[2].strip()
            text = parts[9].strip()
            # Remove color override tags
            import re
            text = re.sub(r"\{[^}]*\}", "", text)
            # Convert \N back to newlines
            text = text.replace("\\N", "\n").replace("\\n", "\n")
            events.append((start, end, text))

    if not events:
        raise UploadError("No Ukrainian subtitle lines found in ASS file")

    with open(output_path, "w", encoding="utf-8") as fh:
        for idx, (start, end, text) in enumerate(events, 1):
            # Convert ASS timestamps (0:00:00.00) to SRT (00:00:00,000)
            srt_start = _ass_to_srt_timestamp(start)
            srt_end = _ass_to_srt_timestamp(end)
            fh.write("%d\n%s --> %s\n%s\n\n" % (idx, srt_start, srt_end, text))

    return output_path


def _ass_to_srt_timestamp(ass_ts):
    """Convert '0:01:23.45' to '00:01:23,450'."""
    parts = ass_ts.split(":")
    if len(parts) == 3:
        h = parts[0].zfill(2)
        m = parts[1].zfill(2)
        s_parts = parts[2].split(".")
        s = s_parts[0].zfill(2)
        cs = s_parts[1] if len(s_parts) > 1 else "0"
        ms = cs.ljust(3, "0")[:3]
        return "%s:%s:%s,%s" % (h, m, s, ms)
    return ass_ts


def build_upload_command(
    uploader_script,
    subtitle_path,
    language="uk",
    imdb_id="",
    fps="25.000",
    release_name="",
    username="",
    password="",
    machine_translated=True,
    auto_submit=False,
    comment="",
):
    """Build the command line for uploader.py."""
    python_exe = sys.executable or "python"

    cmd = [
        python_exe,
        uploader_script,
        "--subtitle", subtitle_path,
        "--language", language,
        "--imdb-id", imdb_id or "0000000",
        "--fps", fps,
        "--release-name", release_name or os.path.basename(subtitle_path),
    ]

    if username and password:
        cmd.extend(["--username", username, "--password", password])
    else:
        cmd.append("--anonymous")

    if machine_translated:
        cmd.append("--machine-translated")

    if comment:
        cmd.extend(["--comment", comment])

    if auto_submit:
        cmd.append("--submit")

    return cmd


def launch_upload(
    uploader_script,
    subtitle_path,
    language="uk",
    imdb_id="",
    fps="25.000",
    release_name="",
    username="",
    password="",
    machine_translated=True,
    auto_submit=False,
    comment="",
):
    """Launch the browser uploader as a detached process.

    Returns the subprocess.Popen object.
    """
    if not os.path.isfile(uploader_script):
        raise UploadError("Uploader script not found: %s" % uploader_script)

    if not os.path.isfile(subtitle_path):
        raise UploadError("Subtitle file not found: %s" % subtitle_path)

    cmd = build_upload_command(
        uploader_script=uploader_script,
        subtitle_path=subtitle_path,
        language=language,
        imdb_id=imdb_id,
        fps=fps,
        release_name=release_name,
        username=username,
        password=password,
        machine_translated=machine_translated,
        auto_submit=auto_submit,
        comment=comment,
    )

    # Launch detached so it doesn't block Kodi
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        )

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            **kwargs,
        )
    except OSError as exc:
        raise UploadError(exc)

    # A script that cannot run at all (missing module, bad arguments) ends at once
    try:
        code = proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        return proc
    if code:
        raise UploadError(subprocess.CalledProcessError(code, os.path.basename(uploader_script)))
    return proc
