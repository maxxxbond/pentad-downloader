#!/usr/bin/env python3
"""Downloads whatever a link points at, for the Pentad Download extension.

No site APIs and no accounts: the work is done by the tools that read the pages themselves.
yt-dlp goes first (video and sound from well over a thousand sites), gallery-dl next (pictures,
galleries and posts), and a plain HTTP download last (a link straight to a file). When a site wants
a signed-in visitor (Instagram, a private video, a bot check) the same tool runs again with the
cookies of the user's browser, read on this computer by the tool itself. Cookies are never read
for a site that did not ask.

Commands:
  download URL [options]   download one link; prints one JSON event per line (see emit())
  spotlight [TEXT]         prints Spotlight items for the links in TEXT, else in the clipboard
  spotlight --clipboard    the same for the clipboard alone
  save-settings JSON       remembers the widget's settings for Spotlight and --notify runs

Standard library only.
"""

from __future__ import annotations

import argparse
import email.message
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

ENGINES = ("yt-dlp", "gallery-dl", "direct")
MODES = ("auto", "audio")
QUALITIES = ("best", "2160", "1440", "1080", "720", "480")
BROWSERS = ("auto", "none", "firefox", "chrome", "chromium", "brave", "edge", "opera", "vivaldi", "whale",
            "zen", "librewolf", "floorp")
# Extensions that mean the link is the file itself, so the plain download goes first.
DIRECT_EXTENSIONS = {
    "7z", "aac", "apk", "appimage", "avif", "bz2", "csv", "deb", "dmg", "docx", "epub", "exe", "flac", "gif",
    "gz", "heic", "iso", "jpeg", "jpg", "json", "m4a", "mkv", "mov", "mp3", "mp4", "odt", "ogg", "opus",
    "pdf", "png", "pptx", "rar", "rpm", "svg", "tar", "tgz", "torrent", "txt", "wav", "webm", "webp",
    "xlsx", "xz", "zip", "zst",
}
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"

# What a tool prints when the site wants a signed-in visitor.
LOGIN_PATTERN = re.compile(
    r"log ?in|sign in|cookies|csrf|rate.?limit|not a bot|private|age.?restrict|confirm your age|"
    r"authenticat|401|403", re.IGNORECASE)
# What a tool prints when the link is not one it can read.
UNSUPPORTED_PATTERN = re.compile(
    r"unsupported url|no suitable extractor|no video formats|there is no video|no media found|"
    r"is not a valid url", re.IGNORECASE)

SETTINGS_PATH = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "pentad-downloader" / "settings.json"
DEFAULT_SETTINGS = {
    "folder": "",
    "quality": "1080",
    "compatible": True,
    "browser": "auto",
    "playlists": False,
    "folderPerSite": False,
}

_child: subprocess.Popen | None = None


def emit(event: str, **fields) -> None:
    """One event per line on stdout: engine, title, info, progress, cookies, file, done, error."""
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def is_link(text: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc) and not any(c.isspace() for c in text)


LINK_PATTERN = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)


def links_in(text: str) -> list[str]:
    seen: list[str] = []
    for match in LINK_PATTERN.findall(text or ""):
        link = match.rstrip(".,;:!?)]}>")
        if is_link(link) and link not in seen:
            seen.append(link)
    return seen


def site_of(url: str) -> str:
    host = urllib.parse.urlsplit(url).hostname or ""
    host = re.sub(r"^(www|m|mobile)\.", "", host)
    return host


def download_folder(configured: str) -> Path:
    if configured and configured.strip():
        return Path(os.path.expandvars(os.path.expanduser(configured.strip())))
    try:
        found = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=3).stdout.strip()
        if found and found != str(Path.home()):
            return Path(found)
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Downloads"


def default_browser() -> str:
    """The desktop's default browser as a name these tools know, or '' when it is not one."""
    try:
        desktop = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True,
                                 text=True, timeout=3).stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        return ""
    for needle, name in (("librewolf", "librewolf"), ("zen", "zen"), ("floorp", "floorp"), ("firefox", "firefox"),
                         ("brave", "brave"), ("vivaldi", "vivaldi"), ("opera", "opera"), ("edge", "edge"),
                         ("whale", "whale"), ("google-chrome", "chrome"), ("chrome", "chrome"), ("chromium", "chromium")):
        if needle in desktop:
            return name
    return ""


def cookie_source(browser: str) -> str:
    """The --cookies-from-browser value for a setting, '' for none. Firefox forks name their profile folder."""
    if browser == "none":
        return ""
    if browser == "auto":
        browser = default_browser()
        if not browser:
            return ""
    forks = {"zen": ".zen", "librewolf": ".librewolf", "floorp": ".floorp"}
    if browser in forks:
        folder = Path.home() / forks[browser]
        return f"firefox:{folder}" if folder.is_dir() else ""
    return browser if browser in BROWSERS else ""


def unique_path(folder: Path, name: str) -> Path:
    name = re.sub(r"[\x00-\x1f/\\]", "_", name).strip(" .") or "download"
    name = name[:200]
    candidate = folder / name
    stem, suffix = candidate.stem, candidate.suffix
    number = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({number}){suffix}"
        number += 1
    return candidate


def number_or_none(text: str):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value and value >= 0 else None


def run_tool(command: list[str], on_line) -> tuple[int, str]:
    """Runs a tool in its own process group, hands each stdout line to on_line, returns (code, stderr tail)."""
    global _child
    try:
        _child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  errors="replace", start_new_session=True, stdin=subprocess.DEVNULL)
    except OSError as error:
        return 127, str(error)
    tail: list[str] = []

    def read_errors():
        for line in _child.stderr:
            line = line.strip()
            if line:
                tail.append(line)
                del tail[:-40]

    reader = threading.Thread(target=read_errors, daemon=True)
    reader.start()
    for line in _child.stdout:
        on_line(line.rstrip("\n"))
    code = _child.wait()
    reader.join(timeout=2)
    _child = None
    return code, "\n".join(tail)


def last_error(text: str) -> str:
    lines = [line for line in text.splitlines() if "error" in line.lower()] or text.splitlines()
    message = lines[-1] if lines else ""
    message = re.sub(r"^(ERROR:\s*|\[[^\]]+\]\[error\]\s*)", "", message)
    return message[:400]


def ytdlp_command(url: str, folder: Path, options, cookies: str) -> list[str]:
    command = [
        "yt-dlp", "--newline", "--progress", "--no-mtime", "--no-colors", "--ignore-config",
        "--progress-template",
        "download:PENTAD-P %(progress._percent)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
        "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s",
        "--print", "before_dl:PENTAD-T %(title)s",
        "--print", "before_dl:PENTAD-I %(.{title,uploader,channel,description,duration,extractor_key,webpage_url})j",
        "--print", "after_move:PENTAD-F %(filepath)s",
        "-P", str(folder),
        "-o", "%(title).150B [%(id)s].%(ext)s",
    ]
    if not options.playlists:
        command.append("--no-playlist")
    if options.mode == "audio":
        command += ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
    else:
        sort = []
        if options.quality != "best":
            sort.append(f"res:{options.quality}")
        if options.compatible:
            sort += ["vcodec:h264", "acodec:m4a"]
            command += ["--merge-output-format", "mp4"]
        if sort:
            command += ["-S", ",".join(sort)]
    if cookies:
        command += ["--cookies-from-browser", cookies]
    return command + ["--", url]


def emit_info(text: str, names: dict[str, str]) -> None:
    """The info event: what the page says about the post (who posted it, its caption), for tools that read it.
    names maps each field of the event to the tool's own key; a field the page lacks is left out."""
    try:
        given = json.loads(text)
    except ValueError:
        return
    if not isinstance(given, dict):
        return
    fields = {}
    for field, key in names.items():
        value = given.get(key)
        if isinstance(value, str) and value.strip():
            fields[field] = value
        elif field == "duration" and isinstance(value, (int, float)) and not isinstance(value, bool):
            fields[field] = value
    if fields:
        emit("info", **fields)


def try_ytdlp(url: str, folder: Path, options, cookies: str) -> tuple[list[str], str]:
    files: list[str] = []
    seen_info: list[bool] = []

    def on_line(line: str):
        if line.startswith("PENTAD-P "):
            parts = line[9:].split("|")
            values = [number_or_none(part) for part in parts] + [None] * 6
            percent, done, total, estimate, speed, eta = values[:6]
            emit("progress", percent=percent, downloaded=done, total=total or estimate, speed=speed, eta=eta)
        elif line.startswith("PENTAD-T "):
            emit("title", title=line[9:])
        elif line.startswith("PENTAD-I ") and not seen_info:
            seen_info.append(True)
            emit_info(line[9:], {"site": "extractor_key", "uploader": "uploader", "author": "channel",
                                 "title": "title", "description": "description", "duration": "duration",
                                 "url": "webpage_url"})
        elif line.startswith("PENTAD-F "):
            path = line[9:]
            if path not in files:
                files.append(path)
                emit("file", path=path)

    code, errors = run_tool(ytdlp_command(url, folder, options, cookies), on_line)
    return files, "" if code == 0 and files else (errors or f"yt-dlp stopped with code {code}")


# Printed before each file; a key the site does not have comes out as null.
GALLERYDL_INFO = ('PENTAD-I {{"site": {category!j}, "uploader": {fullname!j}, "author": {username!j}, '
                  '"title": {title!j}, "description": {description!j}, "url": {post_url!j}}}')


def try_gallerydl(url: str, folder: Path, options, cookies: str) -> tuple[list[str], str]:
    files: list[str] = []
    seen_info: list[bool] = []
    command = ["gallery-dl", "--config-ignore", "-D", str(folder), "--Print", GALLERYDL_INFO]
    if cookies:
        command += ["--cookies-from-browser", cookies]
    command += ["--", url]

    def on_line(line: str):
        if line.startswith("PENTAD-I "):
            if not seen_info:
                seen_info.append(True)
                emit_info(line[9:], {"site": "site", "uploader": "uploader", "author": "author", "title": "title",
                                     "description": "description", "url": "url"})
            return
        # gallery-dl prints each file it saved; "# " marks one that was already there.
        path = line[2:] if line.startswith("# ") else line
        if path.startswith("/") and path not in files:
            files.append(path)
            emit("file", path=path)

    emit("progress", percent=None, downloaded=None, total=None, speed=None, eta=None)
    code, errors = run_tool(command, on_line)
    if files and code == 0:
        return files, ""
    return files, errors or ("gallery-dl found nothing to download" if code == 0 else f"gallery-dl stopped with code {code}")


def filename_for(response, url: str) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    if disposition:
        message = email.message.Message()
        message["content-disposition"] = disposition
        name = message.get_filename()
        if name:
            return os.path.basename(name)
    name = os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(response.geturl() or url).path))
    return name or site_of(url) or "download"


def try_direct(url: str, folder: Path, options, cookies: str) -> tuple[list[str], str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            kind = (response.headers.get_content_type() or "").lower()
            if kind in ("text/html", "application/xhtml+xml"):
                return [], "The link opens a web page, not a file"
            total = number_or_none(response.headers.get("Content-Length"))
            target = unique_path(folder, filename_for(response, url))
            partial = target.with_name(target.name + ".part")
            emit("title", title=target.name)
            done = 0
            with open(partial, "wb") as out:
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    emit("progress", percent=(100 * done / total) if total else None, downloaded=done, total=total,
                         speed=None, eta=None)
            partial.rename(target)
    except (OSError, ValueError) as error:
        return [], str(getattr(error, "reason", None) or error)
    emit("file", path=str(target))
    return [str(target)], ""


ATTEMPTS = {"yt-dlp": try_ytdlp, "gallery-dl": try_gallerydl, "direct": try_direct}


def engine_order(url: str, mode: str) -> list[str]:
    extension = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower().lstrip(".")
    if mode == "audio":
        return ["yt-dlp"]
    if extension in DIRECT_EXTENSIONS:
        return ["direct", "yt-dlp", "gallery-dl"]
    return ["yt-dlp", "gallery-dl", "direct"]


def available(engine: str) -> bool:
    return engine == "direct" or shutil.which(engine) is not None


def download(url: str, options) -> dict:
    """Tries the engines in order and returns {ok, files, reason, message}."""
    if not is_link(url):
        return {"ok": False, "files": [], "reason": "invalid", "message": "Not a web link"}
    folder = download_folder(options.folder)
    if options.folderPerSite:
        folder = folder / (site_of(url) or "other")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return {"ok": False, "files": [], "reason": "folder", "message": str(error)}

    order = [engine for engine in engine_order(url, options.mode) if available(engine)]
    missing = [engine for engine in engine_order(url, options.mode) if not available(engine)]
    if not order:
        return {"ok": False, "files": [], "reason": "missing-tool", "message": ", ".join(missing)}
    cookies = None  # resolved only when a site asks for them
    needs_login = False
    message = ""
    for engine in order:
        if engine == "direct" and needs_login:
            continue  # a page behind a sign-in is not a file
        emit("engine", engine=engine)
        files, error = ATTEMPTS[engine](url, folder, options, "")
        if not error:
            return {"ok": True, "files": files, "folder": str(folder)}
        if engine != "direct" and LOGIN_PATTERN.search(error) and not UNSUPPORTED_PATTERN.search(error):
            needs_login = True
            if cookies is None:
                cookies = cookie_source(options.browser)
            if cookies:
                emit("cookies", browser=cookies.split(":", 1)[0])
                files, error = ATTEMPTS[engine](url, folder, options, cookies)
                if not error:
                    return {"ok": True, "files": files, "folder": str(folder)}
        if files:
            # Part of a gallery came down before the error: keep what is there.
            return {"ok": True, "files": files, "folder": str(folder), "partial": last_error(error)}
        if not message or not UNSUPPORTED_PATTERN.search(error):
            message = last_error(error)
    if needs_login and not cookies:
        return {"ok": False, "files": [], "reason": "needs-cookies", "message": message}
    if needs_login:
        return {"ok": False, "files": [], "reason": "login-failed", "message": message}
    if missing and "yt-dlp" in missing:
        return {"ok": False, "files": [], "reason": "missing-tool", "message": ", ".join(missing)}
    return {"ok": False, "files": [], "reason": "failed", "message": message}


def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    try:
        stored = json.loads(SETTINGS_PATH.read_text())
        if isinstance(stored, dict):
            settings.update({key: stored[key] for key in DEFAULT_SETTINGS if key in stored})
    except (OSError, ValueError):
        pass
    return settings


def save_settings(text: str) -> int:
    try:
        given = json.loads(text)
    except ValueError:
        return 2
    if not isinstance(given, dict):
        return 2
    settings = {key: given[key] for key in DEFAULT_SETTINGS if key in given
                and isinstance(given[key], type(DEFAULT_SETTINGS[key]))}
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2))
    temporary.replace(SETTINGS_PATH)
    return 0


def notify(summary: str, body: str = "", replace: str = "", actions: list[tuple[str, str]] | None = None) -> str:
    """A desktop notification; returns its id (for replacing) or the chosen action when actions are given."""
    command = ["notify-send", "-a", "Download", "-i", "folder-download", "-p"]
    if replace:
        command += ["-r", replace]
    for key, label in actions or []:
        command += ["-A", f"{key}={label}"]
    command += ["--", summary, body]
    try:
        out = subprocess.run(command, capture_output=True, text=True, timeout=None if actions else 5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    if actions:
        return next((line for line in lines if line in {key for key, _ in actions}), "")
    return lines[0] if lines else ""


FAILURE_TEXT = {
    "needs-cookies": "The site wants you signed in. Sign in there in your browser and pick it in the Download settings.",
    "login-failed": "The site still refused with your browser's sign-in.",
    "missing-tool": "Install yt-dlp and gallery-dl: sudo pacman -S yt-dlp gallery-dl ffmpeg",
    "invalid": "That is not a web link.",
    "folder": "The download folder cannot be written.",
}


def run_download(args) -> int:
    settings = load_settings()
    for key in DEFAULT_SETTINGS:
        value = getattr(args, key, None)
        if value is not None:
            settings[key] = value
    options = argparse.Namespace(mode=args.mode, **settings)
    if options.quality not in QUALITIES:
        options.quality = "1080"
    if options.browser not in BROWSERS:
        options.browser = "auto"

    note = notify("Downloading…", site_of(args.url)) if args.notify else ""
    result = download(args.url, options)
    if result["ok"]:
        emit("done", files=result["files"], folder=result.get("folder", ""), partial=result.get("partial", ""))
    else:
        emit("error", reason=result["reason"], message=result.get("message", ""))
    if args.notify:
        if result["ok"]:
            files = result["files"]
            title = os.path.basename(files[0]) if len(files) == 1 else f"{len(files)} files"
            choice = notify("Downloaded", title, note, [("open", "Open"), ("folder", "Show in folder")])
            if choice == "open":
                subprocess.Popen(["xdg-open", files[0]], start_new_session=True)
            elif choice == "folder":
                subprocess.Popen(["xdg-open", result.get("folder") or os.path.dirname(files[0])], start_new_session=True)
        else:
            notify("Download failed", FAILURE_TEXT.get(result["reason"]) or result.get("message", ""), note)
    return 0 if result["ok"] else 1


def clipboard_text() -> str:
    for command in (["wl-paste", "--no-newline", "--type", "text/plain"], ["wl-paste", "--no-newline"]):
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return done.stdout[:65536]
    return ""


def spotlight_items(text: str) -> list[dict]:
    from_clipboard = not links_in(text)
    links = links_in(text) or links_in(clipboard_text())[:5]
    helper = os.path.abspath(__file__)
    items = []
    for url in links[:5]:
        base = [sys.executable or "python3", "-I", helper, "download", url, "--notify"]
        items.append({
            "id": "download:" + url,
            "title": ("Download the copied link from {site}" if from_clipboard else "Download from {site}").format(site=site_of(url)),
            "subtitle": url,
            "keywords": ["download", "save", site_of(url)],
            "actions": [
                {"label": "Download", "run": base + ["--mode", "auto"]},
                {"label": "Sound only (MP3)", "run": base + ["--mode", "audio"]},
                {"label": "Copy link", "copy": url},
            ],
        })
    return items


def on_terminate(signum, frame):
    if _child is not None:
        try:
            os.killpg(_child.pid, signal.SIGTERM)
        except OSError:
            pass
    emit("error", reason="cancelled", message="")
    sys.exit(130)


def flag(value: str) -> bool:
    return value.lower() in ("1", "true", "yes", "on")


def main(argv: list[str]) -> int:
    # Spotlight adds whatever the user typed as the last argument, so it is never parsed as options.
    if argv[:1] == ["spotlight"]:
        rest = argv[1:]
        text = "" if rest[:1] == ["--clipboard"] else " ".join(rest)
        print(json.dumps(spotlight_items(text), ensure_ascii=False))
        return 0
    parser = argparse.ArgumentParser(prog="pentad_download")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("download")
    one.add_argument("url")
    one.add_argument("--mode", choices=MODES, default="auto")
    one.add_argument("--folder")
    one.add_argument("--quality", choices=QUALITIES)
    one.add_argument("--browser", choices=BROWSERS)
    one.add_argument("--compatible", type=flag)
    one.add_argument("--playlists", type=flag)
    one.add_argument("--folder-per-site", dest="folderPerSite", type=flag)
    one.add_argument("--notify", action="store_true")
    store = commands.add_parser("save-settings")
    store.add_argument("json")
    args = parser.parse_args(argv)

    if args.command == "save-settings":
        return save_settings(args.json)
    signal.signal(signal.SIGTERM, on_terminate)
    signal.signal(signal.SIGINT, on_terminate)
    return run_download(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
