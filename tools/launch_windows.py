#!/usr/bin/env python3
"""start-windows.bat 이 부르는 실행기.

배치 파일은 Python 을 고르기만 하고, 포트·자료 경로 확인과 서버 켜기는 여기서 한다. 그래서 환경 변수의 값이
cmd 명령줄에 풀려 다른 명령으로 읽히는 일이 없다.
"""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = [sys.executable, "-X", "utf8", "-B"]     # 옛 코드 페이지에서도 자식의 한국어 출력이 깨지거나 멈추지 않는다
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import build_index  # noqa: E402
import config  # noqa: E402
import download  # noqa: E402
import wait_ready  # noqa: E402


def message(name: str) -> None:
    print((ROOT / "launch" / name).read_text("utf-8-sig"), flush=True)


def has_fts5() -> bool:
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        con.close()


def serve(port: int) -> int:
    url = f"http://127.0.0.1:{port}/"
    server = subprocess.Popen([*PYTHON, "server.py", "--port", str(port), "--no-download"])
    try:
        end = time.monotonic() + 30
        while server.poll() is None and time.monotonic() < end:
            if wait_ready.is_ours(wait_ready.probe(port, timeout=1)):
                wait_ready.open_browser(url)
                break
            time.sleep(0.3)
        code = server.wait()
    except KeyboardInterrupt:                       # 같은 창의 서버도 Ctrl+C 를 받는다
        code = 0
    finally:
        if server.poll() is None:
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()                       # 거두지 않으면 DB 파일이 잠긴 채 남을 수 있다
    if code and wait_ready.is_ours(wait_ready.probe(port)):
        wait_ready.open_browser(url)                # 두 번 겹쳐 눌렀다. 먼저 켜진 쪽을 연다
        return 0
    return code


def main(argv: list[str] = ()) -> int:
    os.chdir(ROOT)
    strange = [x for x in argv if x not in ("--with-archive", "--no-download")]
    if strange:
        print(f"모르는 인자입니다: {strange[0]} (쓸 수 있는 것: --with-archive, --no-download)")
        return 2
    text = os.environ.get("OYER_LEX_PORT") or "8796"
    if not re.fullmatch(r"[0-9]{1,5}", text) or not 0 < int(text) < 65536:
        print("OYER_LEX_PORT 는 1–65535 사이의 숫자여야 합니다.")
        return 2
    port = int(text)
    if not has_fts5():
        print("이 Python 의 SQLite 에는 전문 검색(FTS5)이 없습니다. python.org 의 Python 을 설치해 주세요.")
        return 1
    index, archive = config.INDEX_DB, config.ARCHIVE_DB
    try:
        config.check_distinct(원본=archive, 색인=index, 학습기록=config.STUDY_DB)
    except config.PathCollision as e:
        print(e)
        return 2
    for path in (index, archive):
        if path.is_dir():
            print(f"파일이 있어야 할 자리에 폴더가 있습니다: {path.name}")
            return 1
    try:
        got = download.ensure("--with-archive" in argv, "--no-download" in argv, out=sys.stdout)
    except KeyboardInterrupt:
        print("\n멈췄습니다. 다시 켜면 받은 데부터 잇습니다.")
        return 1
    if got == download.DAMAGED:                     # 까닭과 할 일은 이미 적었다
        return 1
    archive = config.ARCHIVE_DB
    if not index.is_file() and not archive.is_file():
        if got != download.FAILED:                  # 못 받은 까닭은 이미 적었다
            message("nodata.txt")
        return 1
    answer = wait_ready.probe(port)
    if wait_ready.is_ours(answer):
        print("이미 켜져 있습니다. 브라우저를 엽니다.")
        wait_ready.open_browser(f"http://127.0.0.1:{port}/")
        return 0
    if answer is not None:
        message("portbusy.txt")
        return 1
    if archive.is_file() and build_index.outdated(index) is not None and subprocess.run([*PYTHON, "build_index.py", "--if-needed"], check=False).returncode:
        print("색인을 만들지 못했습니다. 위 오류를 확인해 주세요.")
        return 1
    print("oyer-lex 를 켭니다. 끄려면 이 창을 닫으세요.", flush=True)
    return serve(port)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
