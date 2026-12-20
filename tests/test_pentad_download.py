"""The download helper against fake yt-dlp and gallery-dl programs and a local web server."""

import http.server
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "helper" / "pentad_download.py"

# Behaves by the link: "needs-login" fails until cookies are given, "pictures" is not a video site,
# "slow" sleeps so a cancel can catch it, anything else downloads one file.
FAKE_YTDLP = r'''
import os, sys, time
args = sys.argv[1:]
url = args[-1]
folder = args[args.index("-P") + 1]
open(os.environ["CALLS"], "a").write("yt-dlp " + " ".join(args) + "\n")
if "pictures" in url:
    print("ERROR: Unsupported URL: " + url, file=sys.stderr); sys.exit(1)
if "needs-login" in url and "--cookies-from-browser" not in args:
    print("ERROR: [Instagram] abc: Requested content is not available, rate-limit reached or login required. Use --cookies", file=sys.stderr); sys.exit(1)
if "slow" in url:
    open(os.environ["CALLS"], "a").write("pid %d\n" % os.getpid())
    time.sleep(30)
print("PENTAD-T A clip", flush=True)
print('PENTAD-I {"title": "A clip", "uploader": "Someone", "channel": "someone", "description": "Line one\\nline two", "duration": 12.5, "extractor_key": "Youtube", "webpage_url": "' + url + '"}', flush=True)
print('PENTAD-I {"title": "Again"}', flush=True)
print("PENTAD-P 50.0|500|1000|NA|250.5|2", flush=True)
print("PENTAD-P 100.0|1000|1000|NA|NA|0", flush=True)
path = os.path.join(folder, "A clip [abc].mp4")
open(path, "w").write("video")
print("PENTAD-F " + path, flush=True)
'''

FAKE_GALLERYDL = r'''
import os, sys
args = sys.argv[1:]
url = args[-1]
folder = args[args.index("-D") + 1]
open(os.environ["CALLS"], "a").write("gallery-dl " + " ".join(args) + "\n")
if "needs-login" in url and "--cookies-from-browser" not in args:
    print("[instagram][error] HttpError: 'Redirect to login page'", file=sys.stderr); sys.exit(4)
if "nothing" in url:
    print("[gallery-dl][error] No suitable extractor found for '" + url + "'", file=sys.stderr); sys.exit(64)
for name in ("1.jpg", "2.jpg"):
    print('PENTAD-I {"site": "instagram", "uploader": "someone", "author": null, "title": null, "description": "A caption", "url": "' + url + '"}')
    path = os.path.join(folder, name)
    open(path, "w").write("picture")
    print(path)
print("# " + os.path.join(folder, "0.jpg"))
'''


def alive(pid):
    """True while the process runs; a zombie waiting for a reaper does not count."""
    try:
        state = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return state != "Z"


class Files(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.endswith(".pdf"):
            body = b"%PDF-1.4 fake"
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
        else:
            body = b"<html>page</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class HelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.out = root / "out"
        self.calls = root / "calls.txt"
        self.calls.write_text("")
        for name, body in (("yt-dlp", FAKE_YTDLP), ("gallery-dl", FAKE_GALLERYDL)):
            path = self.bin / name
            path.write_text("#!" + sys.executable + "\n" + textwrap.dedent(body))
            path.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin) + ":/usr/bin:/bin", CALLS=str(self.calls),
                        XDG_CONFIG_HOME=str(root / "config"), HOME=str(root), NO_PROXY="127.0.0.1",
                        no_proxy="127.0.0.1")

    def tearDown(self):
        self.temp.cleanup()

    def run_helper(self, *args):
        done = subprocess.run([sys.executable, "-I", str(HELPER), *args], capture_output=True, text=True,
                              env=self.env, timeout=30)
        events = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
        return done.returncode, events

    def download(self, url, *extra):
        return self.run_helper("download", url, "--folder", str(self.out), *extra)

    def test_video_site_downloads_with_progress_and_title(self):
        code, events = self.download("https://youtube.com/watch?v=abc")
        self.assertEqual(code, 0)
        kinds = [event["event"] for event in events]
        self.assertEqual(kinds[0], "engine")
        self.assertIn("title", kinds)
        progress = [event for event in events if event["event"] == "progress"]
        self.assertEqual(progress[0]["percent"], 50.0)
        self.assertEqual(progress[0]["total"], 1000)
        self.assertIsNone(progress[1]["speed"])
        self.assertEqual(events[-1]["event"], "done")
        self.assertEqual(events[-1]["files"], [str(self.out / "A clip [abc].mp4")])
        calls = self.calls.read_text()
        self.assertIn("--no-playlist", calls)
        self.assertIn("-S res:1080,vcodec:h264,acodec:m4a", calls)
        self.assertNotIn("--cookies-from-browser", calls)
        self.assertIn("-- https://youtube.com/watch?v=abc", calls)

    def test_video_site_tells_who_posted_it_once(self):
        code, events = self.download("https://youtube.com/watch?v=abc")
        infos = [event for event in events if event["event"] == "info"]
        self.assertEqual(infos, [{"event": "info", "site": "Youtube", "uploader": "Someone", "author": "someone",
                                  "title": "A clip", "description": "Line one\nline two", "duration": 12.5,
                                  "url": "https://youtube.com/watch?v=abc"}])

    def test_gallery_tells_its_caption_once_and_leaves_out_what_it_lacks(self):
        code, events = self.download("https://example.com/pictures/1")
        infos = [event for event in events if event["event"] == "info"]
        self.assertEqual(infos, [{"event": "info", "site": "instagram", "uploader": "someone",
                                  "description": "A caption", "url": "https://example.com/pictures/1"}])
        self.assertIn("--Print PENTAD-I", self.calls.read_text())

    def test_login_retries_with_the_chosen_browser_only_after_the_site_asks(self):
        code, events = self.download("https://instagram.com/reel/needs-login/", "--browser", "firefox")
        self.assertEqual(code, 0)
        self.assertIn({"event": "cookies", "browser": "firefox"}, events)
        lines = [line for line in self.calls.read_text().splitlines() if line.startswith("yt-dlp")]
        self.assertEqual(len(lines), 2)
        self.assertNotIn("--cookies-from-browser", lines[0])
        self.assertIn("--cookies-from-browser firefox", lines[1])

    def test_login_without_a_browser_says_it_needs_one(self):
        code, events = self.download("https://instagram.com/reel/needs-login/", "--browser", "none")
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]["event"], "error")
        self.assertEqual(events[-1]["reason"], "needs-cookies")

    def test_zen_reads_its_own_firefox_profile_folder(self):
        (Path(self.temp.name) / ".zen").mkdir()
        code, events = self.download("https://instagram.com/reel/needs-login/", "--browser", "zen")
        self.assertEqual(code, 0)
        self.assertIn("--cookies-from-browser firefox:" + str(Path(self.temp.name) / ".zen"), self.calls.read_text())

    def test_pictures_go_to_gallery_dl(self):
        code, events = self.download("https://example.com/pictures/1")
        self.assertEqual(code, 0)
        self.assertEqual([event["engine"] for event in events if event["event"] == "engine"], ["yt-dlp", "gallery-dl"])
        self.assertEqual(len(events[-1]["files"]), 3)

    def test_a_link_to_a_file_is_downloaded_directly(self):
        code, events = self.download(self.base + "/papers/report.pdf")
        self.assertEqual(code, 0)
        self.assertEqual(events[0], {"event": "engine", "engine": "direct"})
        self.assertEqual((self.out / "report.pdf").read_bytes(), b"%PDF-1.4 fake")
        self.assertEqual(self.calls.read_text(), "")

    def test_a_web_page_nobody_can_read_fails_with_the_last_reason(self):
        code, events = self.download(self.base + "/pictures/nothing")
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]["reason"], "failed")

    def test_sound_only_asks_yt_dlp_for_mp3(self):
        code, _ = self.download("https://youtube.com/watch?v=abc", "--mode", "audio")
        self.assertEqual(code, 0)
        self.assertIn("-x --audio-format mp3", self.calls.read_text())

    def test_folder_per_site(self):
        code, events = self.download("https://www.youtube.com/watch?v=abc", "--folder-per-site", "true")
        self.assertEqual(code, 0)
        self.assertEqual(events[-1]["folder"], str(self.out / "youtube.com"))

    def test_missing_tools_are_named(self):
        for name in ("yt-dlp", "gallery-dl"):
            (self.bin / name).unlink()
        self.env["PATH"] = str(self.bin)  # the real tools in /usr/bin must not count
        code, events = self.download("https://youtube.com/watch?v=abc", "--mode", "audio")
        self.assertEqual(events[-1]["reason"], "missing-tool")

    def test_not_a_link(self):
        code, events = self.download("file:///etc/passwd")
        self.assertEqual(events[-1]["reason"], "invalid")

    def test_settings_saved_by_the_widget_are_used_by_spotlight_runs(self):
        code, _ = self.run_helper("save-settings", json.dumps({"folder": str(self.out / "saved"), "quality": "720",
                                                              "evil": "x", "playlists": "yes"}))
        self.assertEqual(code, 0)
        stored = json.loads((Path(self.temp.name) / "config" / "pentad-downloader" / "settings.json").read_text())
        self.assertEqual(stored, {"folder": str(self.out / "saved"), "quality": "720"})
        code, events = self.run_helper("download", "https://youtube.com/watch?v=abc")
        self.assertEqual(events[-1]["folder"], str(self.out / "saved"))
        self.assertIn("res:720", self.calls.read_text())

    def test_spotlight_lists_typed_links(self):
        done = subprocess.run([sys.executable, "-I", str(HELPER), "spotlight", "get https://youtu.be/x, please"],
                              capture_output=True, text=True, env=self.env)
        items = json.loads(done.stdout)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["subtitle"], "https://youtu.be/x")
        self.assertEqual(items[0]["actions"][0]["run"][-3:], ["--notify", "--mode", "auto"])
        self.assertEqual(items[0]["actions"][1]["run"][-1], "audio")

    def test_stopping_the_helper_stops_the_tool(self):
        process = subprocess.Popen([sys.executable, "-I", str(HELPER), "download", "https://youtube.com/slow",
                                    "--folder", str(self.out)], stdout=subprocess.PIPE, text=True, env=self.env)
        deadline = time.time() + 10
        pid = None
        while time.time() < deadline and pid is None:
            for line in self.calls.read_text().splitlines():
                if line.startswith("pid "):
                    pid = int(line[4:])
            time.sleep(0.05)
        self.assertIsNotNone(pid)
        process.send_signal(signal.SIGTERM)
        out, _ = process.communicate(timeout=10)
        self.assertIn('"reason": "cancelled"', out)
        time.sleep(0.2)
        self.assertFalse(alive(pid))


if __name__ == "__main__":
    unittest.main()
