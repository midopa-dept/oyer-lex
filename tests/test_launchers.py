"""두 번 눌러 켜는 실행기. macOS 쪽은 실제로 돌려 보고, 윈도우 배치 파일은 꼴만 본다."""
import contextlib
import hashlib
import http.server
import io
import os
import re
import shutil
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import ROOT, ServerCase, build_index, config, make_archive
from server import LawServer
sys.path.insert(0, str(ROOT / "tools"))
import download  # noqa: E402
import launch_windows  # noqa: E402
import wait_ready  # noqa: E402

MAC = ROOT / "start-mac.command"
WIN = ROOT / "start-windows.bat"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "bash 가 없다")
class Mac(unittest.TestCase):
    """코드만 옮긴 복사본에서 돌린다. 폴더 이름에 빈칸, 한글, '#' 을 넣는다."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.app = self.tmp / "oyer lex #1 (복사)"
        shutil.copytree(ROOT, self.app, ignore=shutil.ignore_patterns("data", "__pycache__", "tests", ".git"))
        (self.app / "data").mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "python3").symlink_to(sys.executable)
        self.opened = self.tmp / "opened.txt"
        fake = self.bin / "open"
        fake.write_text('#!/bin/sh\necho "$1" >> "$OPENED"\n', "utf-8")
        fake.chmod(0o755)
        self.port = free_port()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("OYER_LEX_")}
        self.env.update(PATH=f"{self.bin}{os.pathsep}{self.env['PATH']}", OPENED=str(self.opened),
                        OYER_LEX_PORT=str(self.port))

    def run_it(self, *args, **env):
        return subprocess.run([str(self.app / "start-mac.command"), *args], cwd=self.tmp, env={**self.env, **env},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def test_syntax_and_mode(self):
        subprocess.run(["bash", "-n", str(MAC)], check=True, timeout=30)
        self.assertEqual(stat.S_IMODE(MAC.stat().st_mode), 0o755)
        self.assertNotIn(b"\r", MAC.read_bytes())

    def test_check_without_data_explains(self):
        r = self.run_it("--check")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("data 폴더", r.stderr)
        self.assertIn("legal_archive.db", r.stderr)
        self.assertFalse(self.opened.exists())

    def stub_download(self, body: str) -> None:
        """받는 일만 흉내로 바꾼다. 진짜 받기는 test_download.py 가 본다."""
        real = self.app / "download_real.py"
        if not real.exists():
            (self.app / "download.py").rename(real)
        (self.app / "download.py").write_text("import sys, pathlib\nif __name__ != '__main__':\n    from download_real import *\nelse:\n"
                                              f"    pathlib.Path('asked.txt').write_text(' '.join(sys.argv[1:]))\n    {body}\n", "utf-8")

    def test_missing_data_is_downloaded_then_checked_or_explained(self):
        self.stub_download("sys.exit(1)")
        r = self.run_it("--with-archive")
        self.assertEqual((r.returncode, (self.app / "asked.txt").read_text("utf-8")), (1, "--auto --with-archive"))
        self.assertNotIn("data 폴더", r.stderr)                  # 못 받은 까닭은 download.py 가 이미 말했다
        self.stub_download("sys.exit(3)")
        self.assertIn("data 폴더", self.run_it("--no-download").stderr)
        self.assertEqual((self.app / "asked.txt").read_text("utf-8"), "--auto --no-download")
        self.run_it("--check")
        self.assertIn("--no-download", (self.app / "asked.txt").read_text("utf-8"))        # 확인만 할 때는 받지 않는다
        self.stub_download("sys.exit(130)")
        self.assertEqual(self.run_it().returncode, 130)

    def test_a_broken_data_file_stops_before_anything_starts(self):
        """진짜 download.py 로 본다. 깨진 색인으로는 켜지 않고, 파일은 그대로 둔다."""
        broken = self.app / "data" / "law_search.sqlite"
        broken.write_bytes(b"x")
        for args in ((), ("--check",), ("--no-download",)):
            with self.subTest(args):
                r = self.run_it(*args)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("자료 파일이 공개한 것과 달라", r.stderr)
                self.assertNotIn("data 폴더에 넣고", r.stderr)              # 자료가 없다는 안내와 섞이지 않는다
                self.assertNotIn(str(self.app), r.stdout + r.stderr)
        self.assertEqual((broken.read_bytes(), self.opened.exists()), (b"x", False))

    def test_opt_out_variable_reaches_the_real_downloader(self):
        r = self.run_it(OYER_NO_AUTO_DOWNLOAD="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("OYER_NO_AUTO_DOWNLOAD", r.stderr)
        self.assertIn("huggingface.co/datasets/midopa-dept/oyer-lex-db", r.stderr)
        self.assertEqual(list((self.app / "data").iterdir()), [])

    def test_check_with_data_starts_nothing(self):
        make_archive(self.app / "data" / "legal_archive.db")
        r = self.run_it("--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("확인 완료", r.stdout)
        self.assertFalse((self.app / "data" / "law_search.sqlite").exists())
        self.assertIsNone(wait_ready.probe(self.port))
        self.assertFalse(self.opened.exists())

    def test_check_accepts_environment_paths(self):
        make_archive(self.tmp / "elsewhere.db")
        self.assertEqual(self.run_it("--check", OYER_LEX_ARCHIVE_DB=str(self.tmp / "elsewhere.db")).returncode, 0)

    def test_check_without_a_new_enough_python(self):
        only = self.tmp / "only"
        only.mkdir()
        for name in ("dirname", "cat"):
            (only / name).symlink_to(shutil.which(name))
        (only / "python3").write_text("#!/bin/sh\nexit 1\n", "utf-8")
        (only / "python3").chmod(0o755)
        r = self.run_it("--check", PATH=str(only))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("Python 3.11 이상", r.stderr)

    def test_bad_arguments(self):
        self.assertEqual(self.run_it("--nope").returncode, 2)
        make_archive(self.app / "data" / "legal_archive.db")
        for bad in ("80;x", "0", "65536", "999999", "-1", "80 80"):
            with self.subTest(bad):
                self.assertEqual(self.run_it("--check", OYER_LEX_PORT=bad).returncode, 2)
        for good in ("1", "08796", "65535"):
            with self.subTest(good):
                self.assertEqual(self.run_it("--check", OYER_LEX_PORT=good).returncode, 0)

    @unittest.skipUnless(sys.platform == "darwin", "open 명령은 macOS 것")
    def test_double_click_on_an_empty_folder_ends_in_the_browser(self):
        """받은 ZIP 을 풀고 두 번 누른 사람의 길: 색인을 받고, 서버가 켜지고, 브라우저가 열린다."""
        make_archive(self.tmp / "a.db")
        build_index.build(self.tmp / "a.db", self.tmp / "ix.sqlite", config.today_kst(), say=lambda *_: None)
        self.stub_download(f"import shutil; shutil.copyfile({str(self.tmp / 'ix.sqlite')!r}, 'data/law_search.sqlite')")
        real, body = self.app / "download_real.py", (self.tmp / "ix.sqlite").read_bytes()      # 이 시험의 색인을 공개한 것으로 친다. 해시가 맞지 않으면 켜지지 않는다
        text = real.read_text("utf-8").replace(f"{download.INDEX.size:_}", str(len(body))).replace(download.INDEX.sha256, hashlib.sha256(body).hexdigest())
        self.assertNotIn(download.INDEX.sha256, text)
        real.write_text(text, "utf-8")
        with open(self.tmp / "log", "w", encoding="utf-8") as log:
            p = subprocess.Popen([str(self.app / "start-mac.command")], cwd=self.tmp, env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                end = time.monotonic() + 30
                while p.poll() is None and time.monotonic() < end and not self.opened.exists():
                    time.sleep(0.05)
                self.assertTrue(self.opened.exists(), (self.tmp / "log").read_text("utf-8"))
                self.assertEqual(wait_ready.probe(self.port)[0], 200)
            finally:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGINT)
                p.wait(20)
        self.assertEqual(self.opened.read_text("utf-8").strip(), f"http://127.0.0.1:{self.port}/")

    @unittest.skipUnless(sys.platform == "darwin", "open 명령은 macOS 것")
    def test_start_opens_the_browser_and_stops_cleanly(self):
        make_archive(self.app / "data" / "legal_archive.db")
        for sig in (signal.SIGINT, signal.SIGHUP):                 # Ctrl+C, 창 닫기
            with self.subTest(sig.name):
                self.opened.unlink(missing_ok=True)
                with open(self.tmp / "log", "wb") as log:
                    p = subprocess.Popen([str(self.app / "start-mac.command")], cwd=self.tmp, env=self.env,
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
                try:
                    end = time.monotonic() + 45
                    while not self.opened.exists() and p.poll() is None and time.monotonic() < end:
                        time.sleep(0.1)
                    said = (self.tmp / "log").read_text("utf-8", "replace")
                    self.assertTrue(self.opened.exists(), said)
                    time.sleep(0.2)
                    self.assertEqual(self.opened.read_text(encoding="utf-8").split(), [f"http://127.0.0.1:{self.port}/"])
                    self.assertTrue(wait_ready.is_ours(wait_ready.probe(self.port)))
                    # 켜진 채로 한 번 더 누르면 새 서버 없이 화면만 연다
                    again = self.run_it()
                    self.assertEqual(again.returncode, 0, again.stderr)
                    self.assertIn("이미 켜져", again.stdout)
                    os.killpg(p.pid, sig)
                    p.wait(15)
                finally:
                    if p.poll() is None:
                        os.killpg(p.pid, signal.SIGKILL)
                        p.wait(15)
                end = time.monotonic() + 10
                while wait_ready.probe(self.port) is not None and time.monotonic() < end:
                    time.sleep(0.1)
                self.assertIsNone(wait_ready.probe(self.port), "서버가 남았다")
                with self.assertRaises(ProcessLookupError):        # 도우미까지 남은 프로세스가 없다
                    for _ in range(50):
                        os.killpg(p.pid, 0)
                        time.sleep(0.1)

    def test_busy_port_is_not_taken_for_ours(self):
        make_archive(self.app / "data" / "legal_archive.db")
        with other_server(self.port):
            r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("다른 프로그램", r.stderr)
        self.assertFalse(self.opened.exists())


class WindowsHelper(unittest.TestCase):
    """tools/launch_windows.py 의 판단을 돌려 본다. 배치 파일과 달리 Python 이라 어디서나 돈다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.port = free_port()
        self.index, self.archive = self.dir / "ix.sqlite", self.dir / "a.db"
        for name, value in (("INDEX_DB", self.index), ("ARCHIVE_DB", self.archive), ("STUDY_DB", self.dir / "s.sqlite")):
            patch = mock.patch.object(config, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        opened = mock.patch.object(wait_ready, "open_browser")
        self.opened = opened.start()
        self.addCleanup(opened.stop)
        self.addCleanup(os.chdir, os.getcwd())

    def run_it(self, port: str | None = None) -> tuple[int, str]:
        with mock.patch.dict(os.environ, {"OYER_LEX_PORT": str(self.port) if port is None else port}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = launch_windows.main()
        return code, out.getvalue()

    def test_port_must_be_a_number_in_range(self):
        for bad in ("abc", "0", "65536", "123456", "8796 & calc", "-1", "８７９６"):
            with self.subTest(bad):
                code, said = self.run_it(bad)
                self.assertEqual(code, 2)
                self.assertIn("1–65535", said)

    def test_folders_and_collisions_are_not_data_files(self):
        self.assertIn("data 폴더", self.run_it()[1])
        self.archive.mkdir()
        code, said = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("폴더가 있습니다", said)
        with mock.patch.object(config, "INDEX_DB", self.archive):
            self.assertEqual(self.run_it()[0], 2)

    def test_download_result_decides_what_is_said(self):
        for got, told in ((launch_windows.download.FAILED, False), (launch_windows.download.OPTED_OUT, True)):
            with mock.patch.object(launch_windows.download, "ensure", return_value=got) as ensure:
                code, said = self.run_it()
            self.assertEqual((code, "data 폴더" in said), (1, told))
            self.assertEqual(ensure.call_args.args, (False, False))
        self.archive.write_bytes(b"x")                                      # 자료가 있어도 깨진 것이면 켜지 않는다
        with mock.patch.object(launch_windows.download, "ensure", return_value=launch_windows.download.DAMAGED), mock.patch.object(launch_windows, "serve") as serve:
            self.assertEqual(self.run_it(), (1, ""))
        serve.assert_not_called()
        self.archive.unlink()
        with mock.patch.object(launch_windows.download, "ensure", side_effect=KeyboardInterrupt):
            self.assertIn("받은 데부터", self.run_it()[1])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(launch_windows.main(["--nope"]), 2)

    def test_options_reach_the_downloader(self):
        for argv, want in (([], (False, False)), (["--no-download"], (False, True)), (["--with-archive"], (True, False)), (["--with-archive", "--no-download"], (True, True))):
            with self.subTest(argv), mock.patch.object(launch_windows.download, "ensure", return_value=launch_windows.download.FAILED) as ensure, \
                    mock.patch.dict(os.environ, OYER_LEX_PORT=str(self.port)):
                self.assertEqual(launch_windows.main(argv), 1)
                self.assertEqual(ensure.call_args.args, want)

    def test_running_server_is_reused_and_foreign_one_reported(self):
        make_archive(self.archive)
        with mock.patch.object(wait_ready, "probe", return_value=(200, "oyer-lex")):
            self.assertEqual(self.run_it()[0], 0)
        self.opened.assert_called_once_with(f"http://127.0.0.1:{self.port}/")
        with other_server(self.port):
            code, said = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("다른 프로그램", said)

    def test_losing_a_double_click_race_is_not_an_error(self):
        """포트를 확인한 뒤에 다른 창의 서버가 먼저 잡았다."""
        make_archive(self.archive)
        self.index.write_bytes(b"x")
        child = mock.Mock(**{"poll.return_value": 1, "wait.return_value": 1})
        with mock.patch.object(wait_ready, "probe", side_effect=[None, (200, "oyer-lex")]), \
                mock.patch.object(launch_windows.subprocess, "Popen", return_value=child):
            self.assertEqual(self.run_it()[0], 0)
        self.opened.assert_called_once()

    @unittest.skipUnless(sys.platform == "darwin", "open 명령과 프로세스 묶음이 필요하다")
    def test_really_builds_serves_and_stops(self):
        app = self.dir / "app"
        shutil.copytree(ROOT, app, ignore=shutil.ignore_patterns("data", "__pycache__", "tests", ".git"))
        (app / "data").mkdir()
        make_archive(app / "data" / "legal_archive.db")
        fake = self.dir / "open"
        fake.write_text('#!/bin/sh\necho "$1" >> "$OPENED"\n', "utf-8")
        fake.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OYER_LEX_")}
        env.update(PATH=f"{self.dir}{os.pathsep}{env['PATH']}", OPENED=str(self.dir / "opened"), OYER_LEX_PORT=str(self.port))
        with open(self.dir / "log", "wb") as log:
            p = subprocess.Popen([sys.executable, "-B", str(app / "tools" / "launch_windows.py")], cwd=self.dir, env=env,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        try:
            end = time.monotonic() + 45
            while not (self.dir / "opened").exists() and p.poll() is None and time.monotonic() < end:
                time.sleep(0.1)
            said = (self.dir / "log").read_text("utf-8", "replace")
            self.assertTrue((self.dir / "opened").exists(), said)
            os.killpg(p.pid, signal.SIGINT)
            self.assertEqual(p.wait(15), 0, said)
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(15)
        end = time.monotonic() + 10
        while wait_ready.probe(self.port) is not None and time.monotonic() < end:
            time.sleep(0.1)
        self.assertIsNone(wait_ready.probe(self.port), "서버가 남았다")


@unittest.skipUnless(hasattr(signal, "SIGHUP"), "SIGHUP 이 없다")
class Hangup(unittest.TestCase):
    def test_closing_the_terminal_ends_cleanly_even_if_hangup_was_ignored(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            d = Path(t)
            make_archive(d / "a.db")
            env = {**os.environ, "OYER_LEX_ARCHIVE_DB": str(d / "a.db"), "OYER_LEX_INDEX_DB": str(d / "ix.sqlite"),
                   "OYER_LEX_STUDY_DB": str(d / "s.sqlite")}
            start = ("import os, signal, sys; signal.signal(signal.SIGHUP, signal.SIG_IGN); "
                     "os.execv(sys.executable, [sys.executable, '-B', *sys.argv[1:]])")
            p = subprocess.Popen([sys.executable, "-c", start, str(ROOT / "server.py"), "--port", "0", "--max-seconds", "40"],
                                 env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                self.assertTrue(p.stdout.readline().startswith("http://127.0.0.1:"))
                time.sleep(0.2)
                p.send_signal(signal.SIGHUP)
                self.assertEqual(p.wait(10), 0)
            finally:
                p.stdout.close()
                if p.poll() is None:
                    p.kill()
                    p.wait(10)
            self.assertFalse((d / "s.sqlite-wal").exists(), "WAL 이 합쳐지지 않았다")


class other_server:
    """oyer-lex 가 아닌 무엇이 포트를 쓰는 상황."""
    def __init__(self, port: int):
        class Quiet(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        class Plain(socketserver.TCPServer):          # HTTPServer 는 열 때 DNS 에 이름을 되묻는다
            allow_reuse_address = True

        self.srv = Plain(("127.0.0.1", port), Quiet)

    def __enter__(self):
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02})
        self.thread.start()
        return self.srv

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(5)


class Helper(ServerCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        make_archive(d / "a.db")
        import build_index
        self.archive, self.index = d / "a.db", d / "ix.sqlite"
        build_index.build(self.archive, self.index, "2026-12-29", say=lambda *_: None)
        super().setUp()

    @mock.patch.object(sys, "stderr", new_callable=io.StringIO)
    def test_tells_free_ours_and_others_apart(self, _):
        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError("서버를 열 때 DNS 를 쓰면 안 된다")):
            LawServer(self.app, port=0).server_close()
        self.assertEqual(wait_ready.main([str(self.port), "--free"]), wait_ready.OURS)
        self.assertEqual(wait_ready.main([str(self.port), "--timeout", "5"]), 0)
        port = free_port()
        self.assertEqual(wait_ready.main([str(port), "--free"]), wait_ready.FREE)
        self.assertEqual(wait_ready.main([str(port), "--timeout", "0.5"]), wait_ready.NOT_UP)
        with other_server(port):
            self.assertEqual(wait_ready.main([str(port), "--free"]), wait_ready.OTHERS)


class Batch:
    """start-windows.bat 이 쓰는 명령만 아는 작은 해석기. 실제 파일을 한 줄씩 따라가며 Python 에 넘긴 줄을 모은다.

    윈도우의 cmd 를 대신하지는 못한다. 인자를 가르고 넘기는 줄의 뜻만 본다. 모르는 줄이 나오면 멈춘다.
    """

    def __init__(self, *args: str, env=None):
        self.args, self.env, self.ran, self.said, self.level = list(args), {k.upper(): v for k, v in (env or {}).items()}, [], [], 0
        lines = [x.strip() for x in WIN.read_text("ascii").splitlines()]
        at = {x[1:].lower(): i for i, x in enumerate(lines) if x.startswith(":")}
        i, self.code = 0, None
        for _ in range(500):
            line, i = lines[i], i + 1
            to = self.step(line)
            if self.code is not None:
                return
            if to:
                i = at[to.lower()]
        raise AssertionError("끝나지 않는다")

    def fill(self, line: str) -> str:
        line = line.replace("%~1", self.args[0].strip('"') if self.args else "").replace("%~dp0", "HERE")
        return re.sub(r"%(\w+)%", lambda m: str(self.level) if m[1].upper() == "ERRORLEVEL" else self.env.get(m[1].upper(), ""), line)

    def step(self, raw: str) -> str | None:
        line = self.fill(raw)
        low = line.lower()
        if not line or low.startswith(("rem ", "@echo", "chcp", "setlocal", "cd /d", "type ", ":")) or low in ("pause", "echo."):
            return None
        if m := re.fullmatch(r'set "(\w+)=(.*)"', line):
            self.env[m[1].upper()] = m[2]
        elif m := re.fullmatch(r'if (/i )?(not )?"([^"]*)"=="([^"]*)" goto (\w+)', line):
            same = m[3].lower() == m[4].lower() if m[1] else m[3] == m[4]
            return m[5] if same != bool(m[2]) else None
        elif m := re.fullmatch(r"if (not )?errorlevel (\d+) goto (\w+)", line):
            return m[3] if (self.level >= int(m[2])) != bool(m[1]) else None
        elif m := re.fullmatch(r"goto (\w+)", line):
            return m[1]
        elif re.fullmatch(r"shift(?: /1)?", low):
            self.args = self.args[1:]
        elif m := re.fullmatch(r"exit /b (\d+)", line):
            self.code = int(m[1])
        elif low.startswith("echo "):
            self.said.append(line[5:])
        elif raw.startswith("%PY%"):
            self.ran.append(line)
        else:
            raise AssertionError(f"해석기가 모르는 줄: {raw}")
        return None


class Windows(unittest.TestCase):
    """배치 파일의 인코딩과 분기, 인자 처리를 검사합니다."""
    def test_options_are_passed_on(self):
        """두 번 누른 창과 명령줄에서 부른 것 모두."""
        run = "py -3 -B tools\\launch_windows.py"
        for args, want in (((), ""), (("--no-download",), "--no-download"), (("--NO-DOWNLOAD",), "--no-download"), (('"--no-download"',), "--no-download"),
                           (("--with-archive",), "--with-archive"), (("--no-download", "--with-archive"), "--with-archive --no-download"),
                           (("--with-archive", "--with-archive"), "--with-archive")):
            with self.subTest(args):
                b = Batch(*args)
                self.assertEqual((b.code, b.ran[-1].split()), (0, f"{run} {want}".split()))
        # 바깥에서 정해 둔 같은 이름의 변수는 쓰이지 않는다
        self.assertEqual(Batch(env={"GET": "& calc", "KEEP": "& calc", "PY": "calc"}).ran[-1].split(), run.split())

    def test_other_options_stop_without_starting(self):
        for args in (("--nope",), ("--no-download", "x"), ("--no-download&calc",), ("/?",)):
            with self.subTest(args):
                b = Batch(*args)
                self.assertEqual((b.code, b.ran, len(b.said)), (1, [], 1))
                self.assertNotIn("calc", " ".join(b.said))                     # 받은 글을 되풀이해 찍지 않는다

    def test_the_helper_knows_the_same_options(self):
        text = WIN.read_text("ascii")
        said = set(re.findall(r'"%~1"=="(--[\w-]+)"', text))
        self.assertEqual(said, {"--with-archive", "--no-download"})
        for x in said:
            self.assertIn(f'"{x}"', (ROOT / "tools" / "launch_windows.py").read_text("utf-8"))
        self.assertLess(text.index(":nextarg"), text.index("launch_windows.py %GET% %KEEP%"))

    def test_structure(self):
        raw = WIN.read_bytes()
        text = raw.decode("ascii")
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        for want in ("chcp 65001", "setlocal EnableExtensions DisableDelayedExpansion", 'cd /d "%~dp0"', 'set "PY=py -3"',
                     'set "PY=python"', "(3, 11)", "tools\\launch_windows.py", 'if not "%ERRORLEVEL%"=="0" goto fail', "pause"):
            self.assertIn(want, text)
        # 환경 변수의 값이 명령줄에 풀리면 그 안의 & 따위가 명령이 된다. 배치 파일이 푸는 것은 스스로 정한 PY, GET, KEEP 과 ERRORLEVEL 뿐이다
        self.assertEqual(set(re.findall(r"%([A-Za-z_][A-Za-z0-9_]*)%", text)), {"PY", "GET", "KEEP", "ERRORLEVEL"})
        self.assertNotIn("!", text)
        labels = set(re.findall(r"^:(\w+)", text, re.M))
        self.assertEqual(set(re.findall(r"\bgoto (\w+)", text)) - labels, set())
        for name in re.findall(r"type (launch\\\S+)", text):
            self.assertTrue((ROOT / name.replace("\\", "/")).is_file(), name)


if __name__ == "__main__":
    unittest.main()
