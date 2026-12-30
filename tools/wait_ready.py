#!/usr/bin/env python3
"""실행기(start-mac.command, start-windows.bat)가 쓰는 도구. 127.0.0.1 만 부른다.

    wait_ready.py PORT --free    포트가 비었으면 0, oyer-lex 가 이미 켜져 있으면 10, 다른 프로그램이 쓰면 11
    wait_ready.py PORT           /api/home 이 200 이 될 때까지 기다린다. 됐으면 0, 시간이 지나면 1
    wait_ready.py PORT --open    위와 같고, 됐으면 브라우저로 연다
"""
from __future__ import annotations

import argparse
import http.client
import subprocess
import sys
import time
import webbrowser

FREE, NOT_UP, OURS, OTHERS = 0, 1, 10, 11


def probe(port: int, timeout: float = 5.0) -> tuple[int, str] | None:
    """(/api/home 상태, 서버 이름). 아무도 듣고 있지 않으면 None."""
    con = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        con.request("GET", "/api/home")
        r = con.getresponse()
        r.read()
        return r.status, r.getheader("Server") or ""
    except ConnectionRefusedError:
        return None
    except (OSError, http.client.HTTPException):
        return 0, ""
    finally:
        con.close()


def is_ours(answer: tuple[int, str] | None) -> bool:
    return answer is not None and answer[0] == 200 and answer[1].startswith("oyer-lex")


def open_browser(url: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)
    else:
        webbrowser.open(url)


def port_number(text: str) -> int:
    n = int(text)
    if not 0 < n < 65536:
        raise argparse.ArgumentTypeError("포트는 1–65535 여야 한다")
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="oyer-lex 실행기 도구", allow_abbrev=False)
    ap.add_argument("port", type=port_number)
    ap.add_argument("--free", action="store_true")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--timeout", type=float, default=30.0)
    a = ap.parse_args(argv)
    if a.free:
        answer = probe(a.port)
        return FREE if answer is None else OURS if is_ours(answer) else OTHERS
    url = f"http://127.0.0.1:{a.port}/"
    end = time.monotonic() + a.timeout
    while time.monotonic() < end:
        if is_ours(probe(a.port)):
            if a.open:
                open_browser(url)
            return 0
        time.sleep(0.3)
    print(f"서버가 아직 답하지 않습니다. 잠시 뒤 브라우저에서 {url} 를 직접 열어 보세요.", file=sys.stderr)
    return NOT_UP


if __name__ == "__main__":
    sys.exit(main())
