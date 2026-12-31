"""자료 내려받기. 시험 서버는 127.0.0.1 에 띄우고, https 부품만 그쪽으로 잇는 것으로 바꿔 끼운다. 인터넷에는 가지 않는다."""
import contextlib
import hashlib
import http.client
import http.server
import io
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from support import ROOT, LegalDB, build_index, config, make_archive
import download

BODY = bytes(i * 7 % 251 for i in range(300_000))
CDN = "https://us.aws.cdn.hf.co/xet/law.bin?sig=1"


def asset(body=BODY, **change):
    return download.Asset(**{"name": "law.bin", "url": "https://huggingface.co/datasets/x/y/resolve/main/law.bin", "size": len(body),
                             "sha256": hashlib.sha256(body).hexdigest(), "what": "시험 자료", **change})


class Web:
    """huggingface.co 와 CDN 흉내. 받은 요청을 적고, 시험이 정한 대로 끊거나 다른 것을 준다."""

    def __init__(self, body=BODY):
        self.body, self.seen, self.cut, self.ranges, self.to, self.linked, self.fail = body, [], [], True, CDN, {}, []
        self.broken = []                                     # 답하다가 난 뜻밖의 예외. 화면에 흘리지 않고 시험을 떨어뜨린다
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.answer(self)

            def log_message(self, *_):
                pass

        class Server(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                outer.broken.append(repr(sys.exc_info()[1]))

        self.srv = Server(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        port = self.srv.server_address[1]

        class Https(urllib.request.HTTPSHandler):
            def https_open(self, req):
                return self.do_open(lambda host, timeout=0, **_: http.client.HTTPConnection("127.0.0.1", port, timeout=timeout), req)

        with mock.patch.object(download.urllib.request, "getproxies", return_value={}):
            self.opener = download.make_opener(Https())

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def answer(self, h):
        host, want = h.headers["Host"], h.headers.get("Range")
        self.seen.append((host, h.path, want, h.headers.get("User-Agent")))
        if self.fail:
            h.send_response(self.fail.pop(0))
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        if host == "huggingface.co" and self.to:
            h.send_response(302)
            h.send_header("Location", self.to)
            for k, v in self.linked.items():
                h.send_header(k, v)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        at = int(re.fullmatch(r"bytes=(\d+)-", want)[1]) if want and self.ranges else 0
        part = self.body[at:]
        h.send_response(206 if at else 200)
        if at:
            h.send_header("Content-Range", f"bytes {at}-{len(self.body) - 1}/{len(self.body)}")
        h.send_header("Content-Length", str(len(part)))
        h.end_headers()
        with contextlib.suppress(ConnectionResetError, BrokenPipeError):    # 받는 쪽이 본문을 거절하고 먼저 끊는 것은 시험이 바라는 일이다
            h.wfile.write(part[:self.cut.pop(0)] if self.cut else part)
        h.close_connection = True


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.web = Web()
        self.addCleanup(lambda: self.assertEqual(self.web.broken, []))
        self.addCleanup(self.web.close)
        self.out, self.waits = io.StringIO(), []

    def fetch(self, a=None):
        return download.fetch(a or asset(), self.dir, self.web.opener, self.out, timeout=10, wait=self.waits.append)

    def left(self):
        names = sorted(p.name for p in self.dir.iterdir())
        if os.name == "nt" and "law.bin.part.lock" in names:
            # 닫으면 잠금이 풀려 다음 창이 곧바로 쓸 수 있다. 이 빈 파일만 남긴다.
            self.assertEqual((self.dir / "law.bin.part.lock").read_bytes(), b"")
            names.remove("law.bin.part.lock")
        return names


class MockServer(Case):
    """흉내 서버는 받는 쪽이 먼저 끊은 것만 조용히 넘긴다. 다른 예외는 적어 두었다가 시험을 떨어뜨린다."""

    def write(self, error):
        class Handler:
            headers, path, wfile = {"Host": "us.aws.cdn.hf.co"}, "/x", mock.Mock()
            send_response = send_header = end_headers = lambda *_: None
        Handler.wfile.write.side_effect = error
        self.web.answer(Handler())

    def test_only_a_client_that_hangs_up_is_let_pass(self):
        for quiet in (ConnectionResetError(54, "reset"), BrokenPipeError(32, "pipe")):
            self.write(quiet)
        with self.assertRaises(ValueError):
            self.write(ValueError("흉내 서버의 잘못"))

    def test_other_errors_are_recorded_instead_of_printed(self):
        said = io.StringIO()
        with mock.patch.object(self.web, "answer", side_effect=ValueError("흉내 서버의 잘못")), contextlib.redirect_stderr(said), self.assertRaises(download.DownloadError):
            self.fetch()
        self.assertEqual((said.getvalue(), set(self.web.broken)), ("", {"ValueError('흉내 서버의 잘못')"}))
        self.web.broken.clear()


class Fetch(Case):
    def test_fresh_download_is_verified_and_renamed(self):
        path = self.fetch()
        self.assertEqual(path.read_bytes(), BODY)
        self.assertEqual(self.left(), ["law.bin"])
        self.assertEqual([x[0] for x in self.web.seen], ["huggingface.co", "us.aws.cdn.hf.co"])
        self.assertEqual({x[3] for x in self.web.seen}, {f"oyer-lex/{config.VERSION}"})
        said = self.out.getvalue()
        for word in ("받는 중 / Downloading", "100%", "MB", "SHA-256", "받았습니다. / Done"):
            self.assertIn(word, said)

    def test_the_final_name_appears_only_after_the_hash_matched(self):
        real, seen = download._hash, []

        def spy(f, *a):
            part = self.dir / "law.bin.part"
            seen.append((part.exists() and os.path.samestat(os.fstat(f.fileno()), config.file_stat(part)), (self.dir / "law.bin").exists()))
            return real(f, *a)
        with mock.patch.object(download, "_hash", spy):
            self.fetch()
        self.assertEqual(seen, [(True, False), (False, True)])               # 이름을 주기 전에 한 번, 제자리에서 한 번 더

    def test_resumes_a_partial_file(self):
        (self.dir / "law.bin.part").write_bytes(BODY[:123_456])
        self.assertEqual(self.fetch().read_bytes(), BODY)
        self.assertEqual([x[2] for x in self.web.seen], ["bytes=123456-"] * 2)
        self.assertIn("잇습니다", self.out.getvalue())

    def test_a_complete_partial_file_needs_no_network(self):
        (self.dir / "law.bin.part").write_bytes(BODY)
        self.assertEqual(self.fetch().read_bytes(), BODY)
        self.assertEqual(self.web.seen, [])

    def test_server_without_ranges_starts_over(self):
        self.web.ranges = False
        (self.dir / "law.bin.part").write_bytes(b"x" * 1000)
        self.assertEqual(self.fetch().read_bytes(), BODY)

    def test_a_dropped_connection_is_picked_up_where_it_stopped(self):
        self.web.cut = [100_000, 50_000]
        self.assertEqual(self.fetch().read_bytes(), BODY)
        self.assertEqual([x[2] for x in self.web.seen if "cdn" in x[0]], [None, "bytes=100000-", "bytes=150000-"])
        self.assertEqual(self.waits, [1, 1])

    def test_busy_server_is_retried_and_then_given_up(self):
        self.web.fail = [503]
        self.assertEqual(self.fetch().read_bytes(), BODY)
        (self.dir / "law.bin").unlink()
        self.web.fail = [503] * 20
        with self.assertRaisesRegex(download.DownloadError, "HTTP 503"):
            self.fetch()
        self.web.fail = [404]
        before = len(self.web.seen)
        with self.assertRaisesRegex(download.DownloadError, "HTTP 404"):
            self.fetch()
        self.assertEqual(len(self.web.seen), before + 1)

    def test_a_changed_file_is_removed(self):
        self.web.body = BODY[:-1] + b"!"
        with self.assertRaisesRegex(download.DownloadError, "SHA-256"):
            self.fetch()
        self.assertEqual(self.left(), [])

    def test_a_corrupt_partial_file_is_thrown_away_once(self):
        (self.dir / "law.bin.part").write_bytes(b"x" * 5000)
        self.assertEqual(self.fetch().read_bytes(), BODY)
        self.assertEqual([x[2] for x in self.web.seen if "cdn" in x[0]], ["bytes=5000-", None])
        self.assertEqual(self.left(), ["law.bin"])

    def test_wrong_size_or_wrong_range_is_refused(self):
        self.web.body = BODY + b"more"
        with self.assertRaisesRegex(download.DownloadError, "size"):
            self.fetch()
        (self.dir / "law.bin.part").write_bytes(BODY[:10])
        with self.assertRaisesRegex(download.DownloadError, "range"):
            self.fetch()
        self.assertEqual(self.left(), ["law.bin.part"])

    def test_never_overwrites_and_never_follows_a_link(self):
        (self.dir / "law.bin").write_bytes(b"mine")
        with self.assertRaises(download.DownloadError):
            self.fetch()
        self.assertEqual((self.dir / "law.bin").read_bytes(), b"mine")
        if os.name == "posix":
            (self.dir / "law.bin").unlink()
            (self.dir / "victim").write_bytes(b"mine")
            (self.dir / "law.bin.part").symlink_to(self.dir / "victim")
            with self.assertRaises(download.Refused):
                self.fetch()
            self.assertEqual((self.dir / "victim").read_bytes(), b"mine")

    def test_two_windows_do_not_write_the_same_file(self):
        with download.Folder(self.dir) as box, download._alone(box, "law.bin.part.lock"):
            with self.assertRaisesRegex(download.DownloadError, "다른 창"):
                self.fetch()
            self.assertTrue((self.dir / "law.bin.part.lock").exists())
        self.fetch()

    def test_full_disk_is_told_before_starting(self):
        with mock.patch.object(download.shutil, "disk_usage", return_value=mock.Mock(free=1000)), self.assertRaisesRegex(download.DownloadError, "빈 자리"):
            self.fetch()
        self.assertEqual(self.web.seen, [])


class Refuse(Case):
    def test_addresses(self):
        for bad in ("http://huggingface.co/a", "file:///etc/passwd", "ftp://huggingface.co/a", "//huggingface.co/a", "", "https://example.com/a",
                    "https://huggingface.co.example.com/a", "https://evilhuggingface.co/a", "https://huggingface.co@example.com/a", "https://u:p@huggingface.co/a",
                    "https://huggingface.co:8443/a", "https://huggingface.co:x/a", "https://huggingface.co/../a", "https://huggingface.co/%2e%2e/a",
                    "https://huggingface.co/%252e%252e/a", "https://huggingface.co/a\\..\\b", "https://127.0.0.1/a", "https:///a"):
            with self.subTest(bad), self.assertRaises(download.Refused):
                download.check_url(bad)
        for good in (download.INDEX.url, download.ARCHIVE.url, CDN, "https://cdn-lfs.hf.co/a", "https://HUGGINGFACE.co:443/a"):
            self.assertEqual(download.check_url(good), good)

    def test_file_names(self):
        for bad in ("../x", "a/b", "a\\b", "..", ".hidden", "", "C:x", "a..b", "x\n", "한글"):
            with self.subTest(bad), self.assertRaises(download.Refused):
                self.fetch(asset(name=bad))
        self.assertEqual((self.left(), self.web.seen), ([], []))

    def test_redirects_away_from_https_or_the_host(self):
        for to in ("http://us.aws.cdn.hf.co/x", "file:///etc/passwd", "ftp://hf.co/x", "https://example.com/x", "https://huggingface.co/../../x"):
            with self.subTest(to):
                self.web.to = to
                with self.assertRaises(download.DownloadError):
                    self.fetch()
                self.assertEqual(self.web.seen[-1][0], "huggingface.co")         # 넘겨 준 곳으로는 가지 않았다
        self.web.to = "https://huggingface.co/loop"
        with self.assertRaises(download.DownloadError):
            self.fetch()
        self.assertEqual(self.left(), [])

    def test_a_plain_opener_part_does_not_exist(self):
        for url in (f"http://127.0.0.1:{self.web.srv.server_address[1]}/", Path(__file__).as_uri(), "ftp://127.0.0.1/x", "data:,x"):
            with self.subTest(url), self.assertRaises(urllib.error.URLError):
                self.web.opener.open(url)
        self.assertEqual(self.web.seen, [])

    def test_a_newer_published_file_stops_before_downloading(self):
        for linked in ({"X-Linked-Size": "1"}, {"X-Linked-ETag": f'"{"0" * 64}"'}):
            self.web.linked = linked
            with self.subTest(linked), self.assertRaisesRegex(download.Refused, "새 판"):
                self.fetch()
        self.assertFalse([x for x in self.web.seen if "cdn" in x[0]])
        self.web.linked = {"X-Linked-Size": str(len(BODY)), "X-Linked-ETag": f'"{asset().sha256}"'}
        self.fetch()

    def test_certificates_are_checked(self):
        ctx = download._context()
        self.assertEqual((ctx.verify_mode, ctx.check_hostname), (ssl.CERT_REQUIRED, True))
        self.assertTrue(ctx.get_ca_certs() or sys.platform != "darwin")


class Pinned(unittest.TestCase):
    def test_published_files(self):
        base = "https://huggingface.co/datasets/midopa-dept/oyer-lex-db/resolve/main/v1.1.0/"
        a, b = download.INDEX, download.ARCHIVE
        self.assertEqual((a.url, a.size, a.sha256), (base + "law_search.sqlite", 704_380_928, "5ab4b3b750a4a925892d11019c1cfcd493fdc08b5ba0b9d362f5ba05e92e7ddb"))
        self.assertEqual((b.url, b.size, b.sha256), (base + "legal_archive.public-clean.db", 2_411_286_528, "c059f4261f7372f7fb1428febe368215e4849f22a213f852c0a99cfc45a464c7"))
        self.assertEqual({a.name, b.name}, {"law_search.sqlite", "legal_archive.public-clean.db"})
        self.assertEqual(config.VERSION, "1.1.0")

    def test_only_the_standard_library(self):
        names = set(re.findall(r"^\s*(?:from|import) (\w+)", (ROOT / "download.py").read_text("utf-8"), re.M))
        self.assertLessEqual(names - {"config", "build_index"}, set(sys.stdlib_module_names))


class Ensure(Case):
    """실행기와 서버가 부르는 길."""

    def setUp(self):
        super().setUp()
        self.data = self.dir / "data"
        for name, value in (("DATA_DIR", self.data), ("INDEX_DB", self.data / "law_search.sqlite"), ("ARCHIVE_DB", self.data / "legal_archive.db"), ("STUDY_DB", self.data / "s.sqlite")):
            p = mock.patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("OYER_NO_AUTO_DOWNLOAD", "OYER_LEX_ARCHIVE_DB", "OYER_LEX_INDEX_DB"):
            os.environ.pop(k, None)

    def ensure(self, *a, **k):
        return download.ensure(*a, opener=self.web.opener, out=self.out, **k)

    def test_a_downloaded_index_opens_and_searches(self):
        make_archive(self.dir / "a.db")
        build_index.build(self.dir / "a.db", self.dir / "made.sqlite", "2026-12-29", say=lambda *_: None)
        self.web.body = (self.dir / "made.sqlite").read_bytes()
        with mock.patch.object(download, "INDEX", asset(self.web.body, name="law_search.sqlite")):
            self.assertEqual(self.ensure(), download.OK)
            self.assertEqual(self.ensure(), download.OK)                    # 두 번째에는 인터넷에 가지 않는다
        self.assertEqual(len(self.web.seen), 2)
        db = LegalDB(today=lambda: "2026-12-29")
        self.addCleanup(db.close)
        self.assertEqual(db.search("민3")["direct"]["article"], "제3조")

    def test_opt_out(self):
        self.assertEqual(self.ensure(no_download=True), download.OPTED_OUT)
        for value, off in (("1", True), ("true", True), ("yes", True), ("0", False), ("", False), ("false", False)):
            self.assertEqual(download.opted_out({"OYER_NO_AUTO_DOWNLOAD": value}), off, value)
        os.environ["OYER_NO_AUTO_DOWNLOAD"] = "1"
        self.assertEqual(self.ensure(with_archive=True), download.OPTED_OUT)
        self.assertEqual(self.web.seen, [])
        self.assertFalse(self.data.exists())

    def test_what_is_missing_decides_what_to_get(self):
        self.assertEqual(download.wanted(), [download.INDEX])
        self.assertEqual(download.wanted(True), [download.INDEX, download.ARCHIVE])
        self.data.mkdir()
        config.INDEX_DB.write_bytes(b"x")
        self.assertEqual((download.wanted(), download.wanted(True)), ([], [download.ARCHIVE]))
        config.ARCHIVE_DB.write_bytes(b"x")
        config.INDEX_DB.unlink()
        self.assertEqual(download.wanted(True), [])                      # 원본이 있으면 색인은 이 기기에서 만든다
        config.ARCHIVE_DB.unlink()
        with mock.patch.object(config, "INDEX_DB", self.dir / "elsewhere.sqlite"):
            self.assertEqual(download.wanted(), [])                      # 자리를 바꿔 둔 사람의 폴더에는 받지 않는다

    def test_with_archive_is_found_right_away(self):
        self.data.mkdir()
        config.INDEX_DB = config.local_index()
        config.INDEX_DB.write_bytes(b"x")
        with mock.patch.object(download, "ARCHIVE", asset(name="legal_archive.public-clean.db")), \
                mock.patch.object(config, "default_archive", lambda: self.data / "legal_archive.public-clean.db"):
            self.assertEqual(self.ensure(with_archive=True), download.OK)
            self.assertEqual(config.ARCHIVE_DB.read_bytes(), BODY)

    def test_offline_is_explained_without_a_traceback(self):
        class Down(urllib.request.HTTPSHandler):
            def https_open(self, req):
                raise urllib.error.URLError(OSError(8, "nodename nor servname provided"))
        with mock.patch.object(download.time, "sleep"), mock.patch.object(download.fetch, "__defaults__", (None, None, 60.0, lambda s: None)):
            self.assertEqual(download.ensure(opener=download.make_opener(Down()), out=self.out), download.FAILED)
        said = self.out.getvalue()
        for word in ("인터넷에 연결하지 못했거나", "Network unavailable", "받은 데부터 잇습니다", "Reconnect"):
            self.assertIn(word, said)
        self.assertNotIn("Traceback", said)
        self.assertFalse(config.INDEX_DB.exists())

    def test_side_files_cannot_be_the_study_record(self):
        with self.assertRaises(config.PathCollision):
            config.check_distinct(색인=config.INDEX_DB, 학습기록=Path(f"{config.INDEX_DB}.part"))

    def test_command_line(self):
        run = lambda *a, **env: subprocess.run([sys.executable, "-B", str(ROOT / "download.py"), *a], capture_output=True, encoding="utf-8", timeout=60,  # noqa: E731
                                               env={**os.environ, "PYTHONUTF8": "1", "OYER_LEX_INDEX_DB": str(self.dir / "no.sqlite"), "OYER_LEX_ARCHIVE_DB": str(self.dir / "no.db"), **env})
        self.assertEqual(run("--verify").returncode, 1)
        (self.dir / "no.sqlite").write_bytes(b"x")
        r = run("--verify")
        self.assertEqual(r.returncode, 1)
        self.assertIn("다릅니다", r.stdout)
        self.assertEqual(run("--nope").returncode, 2)

    def test_progress_on_a_terminal_stays_on_one_line(self):
        class Tty(io.StringIO):
            def isatty(self):
                return True
        out = Tty()
        bar = download.Progress(100, out)
        for n in (0, 50, 100):
            bar.last = 0
            bar(n)
        bar.end()
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertGreaterEqual(out.getvalue().count("\r"), 2)


class ServerFlag(unittest.TestCase):
    def test_server_without_data_and_without_download_says_so(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as d:
            env = {**os.environ, "PYTHONUTF8": "1", "OYER_LEX_ARCHIVE_DB": f"{d}/a.db", "OYER_LEX_INDEX_DB": f"{d}/i.sqlite", "OYER_LEX_STUDY_DB": f"{d}/s.sqlite"}
            r = subprocess.run([sys.executable, "-B", str(ROOT / "server.py"), "--port", "0", "--max-seconds", "1", "--no-download"], env=env, capture_output=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertEqual(list(Path(d).iterdir()), [])
            r = subprocess.run([sys.executable, "-B", str(ROOT / "server.py"), "--version"], env=env, capture_output=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.stdout.strip(), f"oyer-lex {config.VERSION}")


if __name__ == "__main__":
    unittest.main()
