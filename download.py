#!/usr/bin/env python3
"""법령·판례 자료를 받아 data/ 에 놓는다. 표준 라이브러리만 쓴다.

    python3 -B download.py                  검색 색인(약 704 MB)
    python3 -B download.py --with-archive   판결문 전문이 든 원본 DB(약 2.4 GB)까지
    python3 -B download.py --verify         받지 않고, 이미 있는 파일이 공개한 것과 같은지만 본다
    python3 -B download.py --trust          data/ 의 원본 DB 를 내가 고친 것으로 적어 두고 그대로 쓴다

받는 주소와 크기, SHA-256 은 아래에 박아 두었다. 받은 것은 '이름.part' 에 이어 쓰고, 크기와 SHA-256 이 모두 맞을 때만
제 이름을 준다. 이미 있는 이름은 덮지도 지우지도 않는다. 이름을 주는 일은 운영체제가 '비어 있을 때만' 을 지켜 주는
방법으로만 하고, 그런 방법이 없는 디스크에서는 받은 것을 .part 로 남기고 멈춘다. 하드 링크가 없어 이름 바꾸기로만 이름을
주는 디스크에서는, 이름을 준 바로 뒤에 남이 그 이름을 가져가면 남의 파일을 그대로 두고 멈추지만 .part 는 이미 옮겨져
남지 않는다. 그때는 처음부터 다시 받아야 한다. 제 이름을 준 뒤에는 그 자리의 파일을 한 번 더 읽어, 크기와 SHA-256 이
맞고 읽는 사이에 바뀌지 않았을 때만 받은 것으로 친다. 도중에 끊기면 다음에 그 자리부터 잇는다. https 가 아닌 주소와 Hugging Face
밖의 주소로는 가지 않고, 그 이름이 가리키는 IP 가 공인 주소일 때만 바로 그 IP 에 잇는다.
OYER_NO_AUTO_DOWNLOAD=1 이면 실행기와 서버가 스스로 받는 일이 없다(인터넷이 막힌 곳, 자동 시험).

이미 있는 파일은 쓰기 전에 본다. data/ 에 공개한 이름으로 놓인 파일은 크기와 SHA-256 이 공개한 것과 같아야 한다.
다르면 파일을 그대로 둔 채 까닭을 말하고 멈춘다. 파일 안에 적힌 말(만든 때 따위)은 근거로 삼지 않는다.
  색인: 예외가 없다. 이 기기에서 만든 색인은 다른 이름(law_search.local.sqlite)으로 두거나, server.py --index 나
        OYER_LEX_INDEX_DB 로 자리를 알려 준다.
  원본: refresh_db.py 로 갱신했으면 --trust 로 한 번 적어 둔다. 그 뒤로 파일이 바뀌면 다시 멈춘다.
사용자가 자리를 정한 파일, law_search.local.sqlite, legal_archive.db 는 공개한 것이라고 하지 않으므로 대조하지 않는다.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import stat
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import config

OK, FAILED, OPTED_OUT, DAMAGED = 0, 1, 3, 4
HOSTS = ("huggingface.co", "hf.co")          # 이 이름과 그 아래 이름(Hugging Face 가 파일을 내주는 CDN)만
CHUNK = 1 << 20
MAX_HOPS = 5
TRIES = 5                                    # 한 바이트도 못 받고 끊긴 것이 이만큼 이어지면 그만둔다
SPARE = 64 << 20                             # 다 받은 뒤에도 남겨 둘 빈 자리


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str
    what: str


_BASE = "https://huggingface.co/datasets/midopa-dept/oyer-lex-db/resolve/main/v1.1.0/"
INDEX = Asset("law_search.sqlite", _BASE + "law_search.sqlite", 704_380_928,
              "5ab4b3b750a4a925892d11019c1cfcd493fdc08b5ba0b9d362f5ba05e92e7ddb", "검색 색인 / search index")
ARCHIVE = Asset("legal_archive.public-clean.db", _BASE + "legal_archive.public-clean.db", 2_411_286_528,
                "c059f4261f7372f7fb1428febe368215e4849f22a213f852c0a99cfc45a464c7", "판결문 전문 / full-text archive")


class DownloadError(RuntimeError):
    """받지 못했다. 글은 그대로 사용자에게 보인다."""


class Refused(DownloadError):
    """받아서는 안 되는 주소나 이름이다. 다시 해도 같다."""


def check_url(url: str) -> str:
    """https 이고 Hugging Face 의 이름일 때만 돌려준다."""
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        raise Refused("주소를 읽을 수 없습니다. / Malformed URL.") from None
    host = (u.hostname or "").lower()
    if u.scheme != "https":
        raise Refused(f"https 가 아닌 주소라 받지 않습니다. / Refusing a non-HTTPS URL: {u.scheme or '?'}://{host}")
    if u.username is not None or u.password is not None or port not in (None, 443) or not any(host == h or host.endswith("." + h) for h in HOSTS):
        raise Refused(f"Hugging Face 가 아닌 주소라 받지 않습니다. / Refusing an unexpected host: {host}")
    path = unquote(unquote(u.path))
    if ".." in re.split(r"[/\\]", path) or re.search(r"[\x00-\x20\\]", path):
        raise Refused("주소의 경로가 이상해 받지 않습니다. / Refusing a suspicious path.")
    return url


def check_name(name: str) -> str:
    """폴더를 벗어날 수 없는 파일 이름일 때만 돌려준다."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", name) or ".." in name:
        raise Refused(f"파일 이름이 이상해 받지 않습니다. / Refusing a suspicious file name: {name!r}")
    return name


class _Redirects(urllib.request.HTTPRedirectHandler):
    """넘겨 주는 답을 따라간다. 물려받은 것은 다음으로 가기 전에 본문을 끝까지 읽으므로, 읽지 않고 닫는 것으로 바꾼다."""

    def http_error_302(self, req, fp, code, msg, headers):
        try:
            to = headers.get("location")
            if not to:
                return None
            hops = getattr(req, "hops", 0) + 1
            if hops > MAX_HOPS:
                raise Refused("주소를 너무 여러 번 넘겨 받아 그만둡니다. / Too many redirects.")
            new = self.redirect_request(req, fp, code, msg, headers, urljoin(req.full_url, to))
            if new is None:
                return None
            new.hops = hops
        finally:
            fp.close()                                       # 연결까지 닫힌다. 본문은 한 바이트도 받지 않는다
        return self.parent.open(new, timeout=req.timeout)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        # Hugging Face 는 넘겨 주는 응답에 파일의 크기와 SHA-256 을 적는다. 박아 둔 것과 다르면 받기 전에 그친다
        want = getattr(req, "asset", None)
        size, tag = headers.get("X-Linked-Size"), (headers.get("X-Linked-ETag") or "").strip('"')
        if want and ((size and size != str(want.size)) or (re.fullmatch(r"[0-9a-f]{64}", tag) and tag != want.sha256)):
            raise Refused("공개 저장소의 파일이 이 판의 oyer-lex 가 아는 것과 다릅니다. oyer-lex 새 판을 받아 주세요. / "
                          "The published file no longer matches this release. Please get a newer oyer-lex.")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            new.asset = want
        return new


def _context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    # python.org 의 macOS Python 은 인증서 설치 단추를 누르기 전에는 믿는 인증서가 하나도 없다. 그때는 macOS 가 가진 목록을 쓴다
    if sys.platform == "darwin" and not ctx.get_ca_certs() and os.path.exists("/etc/ssl/cert.pem"):
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    return ctx


def _public(ip: str) -> bool:
    """누구나 닿는 인터넷 주소인지. 사설·루프백·링크 로컬과, 그런 주소를 속에 품은 IPv6 는 아니다."""
    x = ipaddress.ip_address(ip.partition("%")[0])
    if x.version == 6:
        if x.ipv4_mapped:
            x = x.ipv4_mapped
        elif x in ipaddress.ip_network("64:ff9b::/96"):      # IPv6 만 되는 통신망이 IPv4 를 감싸는 표준 주소(NAT64)
            x = ipaddress.IPv4Address(int(x) & 0xFFFFFFFF)
        elif x.sixtofour or x.teredo or x.is_site_local:
            return False
    return x.is_global and not (x.is_multicast or x.is_reserved or x.is_unspecified)


def resolve(host: str, port: int = 443) -> list[tuple]:
    """host 의 주소를 한 번만 묻고, 모두 공인 주소일 때만 돌려준다. 연결은 여기서 나온 주소로만 한다."""
    found = list(dict.fromkeys((family, at) for family, _, _, _, at in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    if not found or not all(_public(at[0]) for _, at in found):
        raise Refused(f"{host} 가 인터넷의 주소가 아닌 곳을 가리켜 받지 않습니다. VPN 이나 보안 프로그램이 주소를 바꾸는지 확인해 주세요. / "
                      "The host resolves to a non-public address.")
    return found


def _dial(found: list[tuple], timeout) -> socket.socket:
    """확인한 주소에 차례로 이어 본다. 이름을 다시 묻지 않는다."""
    error: OSError = OSError("주소가 없다")
    for family, at in found:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if isinstance(timeout, (int, float)):
                sock.settimeout(timeout)
            sock.connect(at)
            return sock
        except OSError as e:
            sock.close()
            error = e
    raise error


class _Pinned(http.client.HTTPSConnection):
    """확인한 IP 로 잇고, 인증서는 본디 이름으로 확인한다. 이름을 물은 뒤 답이 바뀌어도 다른 곳으로 가지 않는다.

    프록시가 있으면 프록시에게 이름이 아니라 확인한 IP 를 준다. 그래야 프록시 쪽에서 다른 주소로 풀리지 않는다.
    """
    through: tuple[str, int, dict] | None = None

    def set_tunnel(self, host, port=None, headers=None):
        u = urlsplit(f"//{host}")
        self.through = (u.hostname, port or u.port or 443, dict(headers or {}))

    def connect(self):
        name, port = self.through[:2] if self.through else (self.host, self.port)
        try:
            found = resolve(name, port)
        except socket.gaierror:
            if not self.through:
                raise
            raise Refused("이 통신망은 프록시로만 나가고 주소를 직접 알아볼 수 없어, 안전한 곳인지 확인하지 못했습니다. "
                          "브라우저로 받아 data 폴더에 넣거나 다른 인터넷에서 받아 주세요. / "
                          "This network only allows a proxy, so the address could not be checked. Download the file in a browser instead.") from None
        if self.through:
            sock = socket.create_connection((self.host, self.port), self.timeout)     # 사용자가 정한 프록시라 사설 주소여도 된다
        else:
            sock = _dial(found, self.timeout)
        try:
            if self.through:
                self._ask_proxy(sock, found[0][1][0], port)
            self.sock = self._context.wrap_socket(sock, server_hostname=name)
        except BaseException:
            sock.close()
            raise

    def _ask_proxy(self, sock, ip: str, port: int) -> None:
        to = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
        head = [f"CONNECT {to} HTTP/1.1", f"Host: {to}", *(f"{k}: {v}" for k, v in self.through[2].items())]
        sock.sendall(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
        r = http.client.HTTPResponse(sock, method="CONNECT")
        try:
            r.begin()
            if r.status != 200:
                raise Refused(f"프록시가 연결을 거절했습니다(HTTP {r.status}). 다른 인터넷에서 받거나, 브라우저로 받아 data 폴더에 넣어 주세요. / "
                              "The proxy refused the connection.")
        finally:
            r.close()


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Pinned, req, context=self._context)


def make_opener(https: urllib.request.BaseHandler | None = None) -> urllib.request.OpenerDirector:
    """https 만 아는 여는 도구. http·file·ftp 를 여는 부품이 아예 없다. 시험은 https 부품만 바꿔 끼운다."""
    op = urllib.request.OpenerDirector()
    op.addheaders = [("User-Agent", f"oyer-lex/{config.VERSION}")]
    proxies = {k: v for k, v in urllib.request.getproxies().items() if k == "https"}
    for h in (urllib.request.ProxyHandler(proxies), https or _Https(context=_context()), urllib.request.HTTPDefaultErrorHandler(), urllib.request.UnknownHandler(),
              _Redirects(), urllib.request.HTTPErrorProcessor()):
        op.add_handler(h)
    return op


class Progress:
    """한 줄 진행 표시. 창이 아니라 파일로 나가면 10% 마다 한 줄씩 적는다."""

    def __init__(self, total: int, out=None):
        self.total, self.out = total, out or sys.stderr
        self.live = bool(getattr(self.out, "isatty", lambda: False)())
        self.began, self.first, self.last, self.step, self.wide = time.monotonic(), None, 0.0, -1, 0

    def __call__(self, done: int, verb: str = "받는 중 / Downloading") -> None:
        now, pct = time.monotonic(), done * 100 // self.total
        if self.first is None:
            self.first = done
        if not (now - self.last >= 0.25 or done == self.total) if self.live else pct // 10 == self.step:
            return
        self.last, self.step = now, pct // 10
        speed = (done - self.first) / max(now - self.began, 0.001)
        left = f", 남은 시간 / ETA {_span((self.total - done) / speed)}" if speed > 0 and done < self.total else ""
        text = f"  {verb} {pct:3d}%  {done / 1e6:,.0f} / {self.total / 1e6:,.0f} MB  ({speed / 1e6:,.1f} MB/s{left})"
        if self.live:
            self.out.write("\r" + text.ljust(self.wide))
            self.wide = len(text)
        else:
            self.out.write(text + "\n")
        self.out.flush()

    def end(self) -> None:
        if self.live and self.wide:
            self.out.write("\n")
            self.out.flush()


def _span(sec: float) -> str:
    sec = int(min(sec, 359_999))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def _is_link(st: os.stat_result) -> bool:
    """심볼릭 링크와, 윈도우의 정션 같은 재분석 지점."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


class Folder:
    """받는 폴더. 연 폴더를 붙들고 그 안의 이름만 만진다. 도중에 경로가 다른 곳을 가리키게 되어도 따라가지 않는다.

    윈도우에는 폴더를 붙들고 여는 길이 없어, 만질 때마다 같은 폴더인지 다시 본다.
    """

    def __init__(self, path: Path):
        path.mkdir(parents=True, exist_ok=True)
        self.path, self.fd = path, None
        self.was = os.lstat(path)
        if _is_link(self.was) or not stat.S_ISDIR(self.was.st_mode):
            raise Refused(f"{path.name} 폴더가 링크라 받지 않습니다. 자료를 다른 디스크에 두려면 파일을 직접 받아 OYER_LEX_INDEX_DB 로 자리를 알려 주세요. / "
                          "The data folder is a link.")
        if os.open in os.supports_dir_fd and os.link in os.supports_dir_fd:
            self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if not os.path.samestat(os.fstat(self.fd), self.was):
                self.close()
                raise Refused("받는 동안 폴더가 바뀌었습니다. / The data folder changed.")

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _at(self, name: str):
        if self.fd is not None:
            return name
        now = os.lstat(self.path)
        if _is_link(now) or not os.path.samestat(now, self.was):
            raise Refused("받는 동안 폴더가 바뀌었습니다. / The data folder changed.")
        return self.path / name

    def lstat(self, name: str) -> os.stat_result | None:
        try:
            return os.stat(self._at(name), dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def open(self, name: str):
        """이어 쓸 파일을 연다. 없으면 만든다. 링크이거나, 보통 파일이 아니거나, 다른 이름이 더 있는 파일은 쓰지 않는다."""
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        for _ in range(20):
            st = self.lstat(name)
            if st is not None and (_is_link(st) or not stat.S_ISREG(st.st_mode)):
                break
            try:
                f = os.fdopen(os.open(self._at(name), flags, 0o644, dir_fd=self.fd), "r+b", buffering=0)
            except FileNotFoundError:                        # 다른 창이 바로 그때 지웠다. 다시 연다
                continue
            if self.holds(name, f):
                return f
            gone = self.lstat(name) is None or not os.fstat(f.fileno()).st_nlink
            f.close()
            if not gone:
                break
        raise Refused(f"{name} 이 링크이거나 보통 파일이 아닙니다. 확인하고 치운 뒤 다시 해 주세요. / {name} is not a plain file.")

    def _regular(self, name: str) -> os.stat_result | None:
        st = self.lstat(name)
        if st is None or _is_link(st) or not stat.S_ISREG(st.st_mode):
            return None
        if config.WINDOWS:
            try:
                return config.file_stat(self._at(name))
            except FileNotFoundError:
                return None
        return st

    def holds(self, name: str, f) -> bool:
        """name 이 지금도 우리가 연 바로 그 파일이고, 다른 이름이 없는지."""
        mine, now = os.fstat(f.fileno()), self._regular(name)
        return now is not None and stat.S_ISREG(mine.st_mode) and mine.st_nlink == 1 and os.path.samestat(mine, now)

    def _is(self, name: str, mine: os.stat_result) -> bool:
        now = self._regular(name)
        return now is not None and os.path.samestat(now, mine) and (now.st_size, now.st_mtime_ns) == (mine.st_size, mine.st_mtime_ns)

    def _rename_free(self, name: str, to: str) -> None:
        """to 가 비어 있을 때만 이름을 바꾼다. 있으면 FileExistsError 이고, 그 약속을 지킬 수 없는 곳에서는 다른 OSError 다."""
        a, b = self._at(name), self._at(to)
        if os.name == "nt":                                  # 윈도우의 이름 바꾸기는 있는 이름을 덮지 않는다
            os.rename(a, b)
            return
        call, flag = _exclusive_rename()
        if call is None:
            raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))
        if self.fd is None:
            a, b = os.path.abspath(a), os.path.abspath(b)
        at = -1 if self.fd is None else self.fd
        if call(at, os.fsencode(a), at, os.fsencode(b), flag):
            import ctypes
            e = ctypes.get_errno()
            raise OSError(e, os.strerror(e))

    def _link(self, name: str, to: str) -> None:
        os.link(self._at(name), self._at(to), src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)

    def _aside(self, name: str) -> str | None:
        """name 을 남이 모르는 이름으로 옮긴다. 옮긴 뒤에 들여다보면, 보는 것과 만지는 것 사이에 남이 끼어들 이름이 없다.

        덮지 않고 되돌릴 길이 없는 디스크에서는 옮기지 않고 OSError 를 낸다.
        """
        to, probe = (f"{name}.aside-{secrets.token_hex(16)}" for _ in range(2))
        try:
            try:
                self._rename_free(name, to)
            except FileNotFoundError:
                raise
            except OSError:
                if os.name == "nt":
                    raise
                self._link(name, probe)                      # 링크로 되돌릴 수 있는 곳인지 먼저 본다. 안 되면 여기서 그친다
                os.unlink(self._at(probe), dir_fd=self.fd)
                os.rename(self._at(name), self._at(to), src_dir_fd=self.fd, dst_dir_fd=self.fd)    # 방금 지은 128비트 이름이라 덮일 것이 없다
        except FileNotFoundError:
            return None
        return to

    def _put_back(self, aside: str, name: str) -> None:
        """옮겨 둔 것을 제자리에 돌린다. 그사이 다른 것이 들어섰거나 돌릴 길이 없으면 둘 다 그대로 둔다."""
        try:
            self._rename_free(aside, name)
        except (FileExistsError, FileNotFoundError):
            pass
        except OSError:
            with contextlib.suppress(OSError):
                self._link(aside, name)
                os.unlink(self._at(aside), dir_fd=self.fd)

    def drop(self, name: str, f) -> None:
        """우리가 연 f 의 이름을 지운다. 이름이 그사이 남의 것이 되었으면 지우지 않고 제자리에 돌린다.

        그렇게 할 길이 없는 디스크에서는 지우지 않는다. 남은 빈 파일과 잠금 파일은 다음에 그대로 다시 쓴다.
        """
        mine = os.fstat(f.fileno())
        if os.name == "nt":                                  # 열어 둔 채로는 옮기지도 지우지도 못한다
            f.close()
        try:
            aside = self._aside(name) if self._is(name, mine) else None
        except OSError:
            return
        if aside is None:
            return
        if self._is(aside, mine):
            os.unlink(self._at(aside), dir_fd=self.fd)
        else:
            self._put_back(aside, name)

    def publish(self, part: str, final: str, f) -> None:
        """확인을 마친 f 에 제 이름을 준다. 내용이 그대로인지는 부른 쪽이 그 자리의 파일을 다시 읽어 확인한다.

        final 은 비어 있을 때만 갖는다. 누가 먼저 가졌거나 뒤에 바꿔 놓았으면 그것은 건드리지 않고, 우리 것은 part 로 되돌린다.
        이름 바꾸기로 준 뒤에 바뀌었으면 되돌릴 이름이 남아 있지 않다. 남의 파일만 그대로 두고 멈추며, 다시 받아야 한다.
        """
        os.fsync(f.fileno())
        mine = os.fstat(f.fileno())
        swapped = "확인한 파일이 다른 것으로 바뀌었습니다. / The verified file was replaced."
        if not self.holds(part, f):
            raise Refused(swapped)
        if os.name == "nt":
            f.close()
        try:
            own = self._aside(part)
        except OSError:
            raise self._no_way(final) from None
        if own is None:
            raise Refused(swapped)
        try:
            if not self._is(own, mine):
                raise Refused(swapped)
            self._give(own, final)
            if not self._is(final, mine):
                raise Refused(swapped)
        except BaseException as e:
            self._put_back(own, part)
            if isinstance(e, DownloadError) and self._is(own, mine):         # part 자리에도 다른 것이 들어섰다
                raise type(e)(f"{e}\n  받은 파일은 {own} 로 두었습니다. / The verified file was kept as {own}.") from None
            raise
        if self._is(own, mine):                              # 링크로 주었으면 옮겨 둔 이름이 남아 있다
            os.unlink(self._at(own), dir_fd=self.fd)
        if os.name != "nt":
            os.fsync(self.fd if self.fd is not None else f.fileno())
        if not self._is(final, mine):
            raise Refused(swapped)

    def _give(self, own: str, final: str) -> None:
        """own 에 final 이라는 이름을 준다. '비어 있을 때만' 을 운영체제가 지켜 주는 두 방법만 쓴다."""
        taken = DownloadError(f"이미 있는 파일은 덮어쓰지 않습니다. / Refusing to overwrite: {final}")
        for way in (self._rename_free,) if os.name == "nt" else (self._link, self._rename_free):
            try:
                return way(own, final)
            except FileExistsError:
                raise taken from None
            except OSError:
                continue
        raise self._no_way(final)

    def _no_way(self, final: str) -> DownloadError:
        return DownloadError(f"이 디스크에서는 있는 파일을 덮지 않고 이름을 줄 방법이 없어 멈췄습니다. 받은 파일은 온전하며 {final}.part 로 두었습니다. "
                             f"{final} 이 없는지 보고 이름에서 .part 를 떼면, 다음에 켤 때 확인하고 씁니다. / "
                             f"This disk cannot rename without a risk of overwriting. The verified file was kept as {final}.part.")


@functools.cache
def _exclusive_rename():
    """(부를 것, 깃발). macOS 의 renameatx_np(RENAME_EXCL), Linux 의 renameat2(RENAME_NOREPLACE). 없으면 (None, 0)."""
    try:
        import ctypes
        name, flag = {"darwin": ("renameatx_np", 4), "linux": ("renameat2", 1)}[sys.platform]
        call = getattr(ctypes.CDLL(None, use_errno=True), name)
        call.argtypes, call.restype = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint), ctypes.c_int
        return call, flag
    except (ImportError, OSError, AttributeError, KeyError):
        return None, 0


@contextlib.contextmanager
def _alone(folder: Folder, name: str):
    """같은 파일을 두 창이 함께 받지 않게 한다. 프로세스가 죽으면 잠금도 풀린다."""
    f, mine = folder.open(name), False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not folder.holds(name, f):                    # 먼저 끝난 창이 막 지운 잠금 파일이다
                raise OSError
            mine = True
        except OSError:
            raise DownloadError("다른 창에서 이미 받고 있습니다. 그 창이 끝나기를 기다려 주세요. / Another window is already downloading.") from None
        yield
    finally:
        if mine and os.name != "nt":
            folder.drop(name, f)                             # 잠근 채로 지운다. 못 잠근 쪽은 남의 것을 지우지 않는다
        f.close()


def _hash(f, tick=lambda done: None) -> str:
    h, done = hashlib.sha256(), 0
    f.seek(0)
    while block := f.read(CHUNK):
        h.update(block)
        done += len(block)
        tick(done)
    return h.hexdigest()


def _same(a: os.stat_result, b: os.stat_result) -> bool:
    return os.path.samestat(a, b) and (a.st_size, a.st_mtime_ns, a.st_ctime_ns) == (b.st_size, b.st_mtime_ns, b.st_ctime_ns)


def digest(path: Path, tick=lambda done: None) -> tuple[str, os.stat_result] | None:
    """(SHA-256, 읽은 바로 그 파일의 신원). 읽는 사이에 내용이나 이름이 바뀌었으면 None."""
    with open(path, "rb") as f:
        was = os.fstat(f.fileno())
        got = _hash(f, tick)
        now = os.fstat(f.fileno())
    try:
        return (got, now) if _same(was, now) and _same(now, config.file_stat(path)) else None
    except FileNotFoundError:
        return None


def unchanged(asset: Asset, f) -> os.stat_result | None:
    """열어 둔 f 의 내용이 아직 공개한 것과 같으면 지금의 신원, 아니면 None. 이름이 어디로 갔는지는 보지 않는다."""
    was = os.fstat(f.fileno())
    if was.st_size != asset.size or _hash(f) != asset.sha256:
        return None
    now = os.fstat(f.fileno())
    return now if _same(was, now) else None


def matches(path: Path, asset: Asset) -> os.stat_result | None:
    """공개한 것과 크기와 SHA-256 이 같으면 확인한 파일의 신원, 아니면 None."""
    if not path.is_file() or path.stat().st_size != asset.size:
        return None
    got = digest(path)
    return got[1] if got and got[0] == asset.sha256 else None


def _length(r) -> int | None:
    """Content-Length. 없으면 None, 수가 아니면 그만둔다."""
    text = r.headers.get("Content-Length")
    if text is None:
        return None
    if not re.fullmatch(r"[0-9]{1,18}", text.strip()):
        raise DownloadError("서버가 파일 크기를 잘못 적어 보냈습니다. / Malformed Content-Length.")
    return int(text)


def _pull(asset: Asset, f, opener, tick, timeout: float) -> None:
    """f 의 끝에 이어 받는다. 끊기면 예외가 나고, 받은 데까지는 남는다."""
    have = f.seek(0, os.SEEK_END)
    if have > asset.size:
        f.truncate(0)
        have = f.seek(0)
    if have == asset.size:
        return
    req = urllib.request.Request(check_url(asset.url), headers={"Accept-Encoding": "identity", **({"Range": f"bytes={have}-"} if have else {})})
    req.asset = asset
    with opener.open(req, timeout=timeout) as r:
        check_url(r.geturl())
        if r.headers.get("Content-Encoding") not in (None, "identity"):
            raise DownloadError("서버가 파일을 다른 꼴로 보냈습니다. / Unexpected content encoding.")
        size, stop = _length(r), asset.size
        if have and r.status == 206:
            m = re.fullmatch(r"bytes ([0-9]{1,18})-([0-9]{1,18})/([0-9]{1,18})", r.headers.get("Content-Range") or "")
            first, last, whole = map(int, m.groups()) if m else (-1, -1, -1)
            if first != have or whole != asset.size or not first <= last < whole or size not in (None, last - first + 1):
                raise DownloadError("서버가 다른 자리부터 보냈습니다. / The server sent the wrong range.")
            stop = last + 1
        elif r.status == 200:
            if size not in (None, asset.size):
                raise DownloadError(f"파일 크기가 다릅니다. / Unexpected size: {size}")
            have = f.seek(0)                                # 이어 주지 않는 서버다. 처음부터 받는다
            f.truncate(0)
        else:
            raise DownloadError(f"서버가 뜻밖의 답을 했습니다. / Unexpected HTTP status {r.status}")
        while have < stop and (block := r.read(min(CHUNK, stop - have))):
            _write(f, block)
            have += len(block)
            tick(have)
        if have < asset.size:
            raise ConnectionError("끊겼습니다")
        if size is None and _more(r):                       # 길이를 적지 않은 답은 끝났는지 한 바이트를 더 청해 본다
            f.truncate(0)
            raise DownloadError("서버가 정해진 크기보다 많이 보냈습니다. / Unexpected size: too many bytes.")


def _write(f, block: bytes) -> None:
    left = memoryview(block)
    while left:
        left = left[f.write(left):]


def _more(r) -> bool:
    try:
        return bool(r.read(1))
    except (OSError, http.client.HTTPException):
        return False


def _why(e: BaseException) -> str:
    if isinstance(e, urllib.error.HTTPError):
        return f"서버가 거절했습니다. / HTTP {e.code}"
    reason = getattr(e, "reason", e)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return ("보안 인증서를 확인하지 못했습니다. 컴퓨터의 날짜와 시각이 맞는지, 학교·회사 보안 프로그램이 막는지 확인해 주세요. / "
                "Could not verify the server certificate.")
    return f"인터넷에 연결하지 못했거나 연결이 끊겼습니다. / Network unavailable ({type(reason).__name__})"


def fetch(asset: Asset, folder: Path, opener=None, out=None, timeout: float = 60.0, wait=time.sleep, *, done=lambda st: None) -> Path:
    """asset 을 folder 에 놓고 그 경로를 돌려준다. done 에는 제자리에서 다시 읽어 확인한 파일의 신원을 준다. 못 받으면 DownloadError 이고, 제 이름의 파일은 만들지 않는다.

    받기, 확인하기, 디스크에 남기기, 이름 주기를 모두 한 번 연 같은 파일로 한다.
    """
    out = out or sys.stderr
    final, part = check_name(asset.name), asset.name + ".part"
    check_url(asset.url)
    say = lambda text: print(text, file=out, flush=True)  # noqa: E731
    with Folder(folder) as box:
        def free() -> None:
            if box.lstat(final) is not None:
                raise DownloadError(f"이미 있는 파일은 덮어쓰지 않습니다. / Refusing to overwrite: {final}")
        free()
        opener = opener or make_opener()
        with _alone(box, part + ".lock"):
            free()                                           # 잠그기를 기다리는 사이 다른 창이 끝냈을 수 있다
            f = box.open(part)
            try:
                _fill(asset, f, folder, opener, out, say, timeout, wait)
                box.publish(part, final, f)
            except BaseException:
                if not f.closed and not os.fstat(f.fileno()).st_size and box.holds(part, f):
                    box.drop(part, f)                        # 한 바이트도 없거나 버리기로 한 것
                raise
            finally:
                f.close()
    say("  제자리에 놓은 파일을 한 번 더 확인합니다. / Checking the file in place.")
    st = matches(folder / final, asset)                      # 앞의 해시는 이름을 주기 전의 것이다. 그 뒤로 같은 파일의 내용이 고쳐졌을 수 있다
    if st is None:
        raise Refused(f"받은 파일이 확인한 뒤에 바뀌어 쓰지 않습니다. 파일은 그대로 두었습니다. / {final} changed after it was verified.")
    done(st)
    say(f"  받았습니다. / Done: {final}")
    return folder / final


def _fill(asset: Asset, f, folder: Path, opener, out, say, timeout, wait) -> None:
    """f 를 공개한 것과 같게 채운다. 맞지 않으면 f 를 비우고 DownloadError."""
    have = os.fstat(f.fileno()).st_size
    need = asset.size - min(have, asset.size) + SPARE
    if shutil.disk_usage(folder).free < need:
        raise DownloadError(f"디스크에 빈 자리가 모자랍니다. {need / 1e9:.1f} GB 가 더 있어야 합니다. / Not enough free disk space.")
    say(f"{asset.what} — {asset.name} ({asset.size / 1e6:,.0f} MB)")
    fresh = have == 0
    if have:
        say(f"  받다 만 것({have / 1e6:,.0f} MB)부터 잇습니다. / Resuming.")
    while True:
        _pull_all(asset, f, opener, Progress(asset.size, out), say, timeout, wait)
        bar = Progress(asset.size, out)
        say("  파일이 온전한지 확인합니다. / Verifying SHA-256.")
        got = _hash(f, lambda n: bar(n, "확인 중 / Verifying"))
        bar.end()
        if got == asset.sha256:
            return
        f.truncate(0)
        if fresh:
            raise DownloadError("받은 파일이 공개한 것과 달라 지웠습니다. 잠시 뒤 다시 해 주세요. / SHA-256 mismatch; the file was removed.")
        say("  이어 받은 파일이 맞지 않아 지우고 처음부터 다시 받습니다. / Mismatch after resuming; starting over.")
        fresh = True


def _pull_all(asset, f, opener, bar, say, timeout, wait) -> None:
    """끊기면 받은 자리부터 잇는다. 조금이라도 나아가는 동안에는 계속한다."""
    dry = 0
    size = lambda: os.fstat(f.fileno()).st_size  # noqa: E731
    while True:
        before = size()
        try:
            _pull(asset, f, opener, bar, timeout)
            bar.end()
            return
        except DownloadError:
            bar.end()
            raise
        except urllib.error.HTTPError as e:
            bar.end()
            e.close()
            if e.code == 416 and before:                 # 받다 만 것이 서버의 파일과 맞지 않는다
                f.truncate(0)
            elif e.code not in (408, 425, 429, 500, 502, 503, 504):
                raise DownloadError(_why(e)) from None
            error = e
        except (OSError, http.client.HTTPException) as e:
            bar.end()
            if getattr(e, "errno", None) == 28:
                raise DownloadError("디스크가 가득 찼습니다. / Disk full.") from None
            error = e
        dry = 0 if size() > before else dry + 1
        if isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError) or dry >= TRIES:
            raise DownloadError(_why(error)) from None
        pause = min(2 ** dry, 15)
        say(f"  연결이 끊겨 {pause}초 뒤에 잇습니다. / Connection lost; retrying in {pause}s.")
        wait(pause)


# ── 이미 있는 파일 ─────────────────────────────────────────────

PUBLISHED, OWN = "공개한 것", "내가 만든 것"


def _receipt(path: Path) -> Path:
    return path.with_name(path.name + ".verified")


def _note(sha256: str, st: os.stat_result, how: str) -> dict:
    return {"sha256": sha256, "inode": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "ctime_ns": st.st_ctime_ns, "how": how}


def remember(path: Path, sha256: str, st: os.stat_result, how: str) -> None:
    """한 번 본 파일을 켤 때마다 다시 읽지 않게 적어 둔다. st 는 해시를 낸 바로 그 파일의 것이다.

    그 자리의 파일이 그것이 아니거나 조금이라도 바뀌면 이 쪽지는 쓰이지 않는다.
    """
    with contextlib.suppress(OSError, Refused), Folder(path.parent) as box, box.open(_receipt(path).name) as f:
        note = json.dumps(_note(sha256, st, how), ensure_ascii=False).encode()
        f.truncate(0)
        _write(f, note)


def _remembered(path: Path, asset: Asset) -> os.stat_result | None:
    """전에 확인한 그 파일이 그대로 있으면 그 신원. '내가 고친 것' 이라는 쪽지는 원본에만 통하고, 색인은 공개한 해시라야 한다."""
    try:
        note = json.loads(_receipt(path).read_text("utf-8"))
        st = config.file_stat(path)
        if note != _note(note["sha256"], st, note["how"]):
            return None
        good = note["sha256"] == asset.sha256 if note["how"] == PUBLISHED else note["how"] == OWN and asset is not INDEX
        return st if good else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def checked(asset: Asset, path: Path, out=None) -> os.stat_result | None:
    """써도 되는 파일이면 확인한 그 파일의 신원, 아니면 None. 전에 확인한 그대로면 다시 읽지 않는다."""
    if st := _remembered(path, asset):
        return st
    if path.stat().st_size == asset.size:
        print(f"{path.name} 이 온전한지 한 번 확인합니다. / Verifying SHA-256.", file=out or sys.stderr, flush=True)
    if st := matches(path, asset):
        remember(path, asset.sha256, st, PUBLISHED)
    return st


def published_places() -> list[tuple[Asset, Path]]:
    """공개한 이름으로 data/ 에 놓인 파일들."""
    return [(a, path) for a, path in ((INDEX, config.INDEX_DB), (ARCHIVE, config.ARCHIVE_DB)) if config.same_path(path, config.DATA_DIR / a.name) and path.is_file()]


def damaged(out=None) -> list[Asset]:
    """쓰기 전에 볼 것을 모두 보고, 써서는 안 되는 것을 준다. 파일은 건드리지 않는다."""
    return [a for a, path in published_places() if checked(a, path, out) is None]


OLD_SIZES = {"law_search.sqlite": 510_529_536, "legal_archive.public-clean.db": 2_132_684_800}      # 1.0.0–1.0.3 이 받던 자료


def refuse_damaged(out) -> bool:
    """써서는 안 되는 파일이 있으면 까닭과 할 일을 말하고 True."""
    bad = damaged(out)
    if not bad:
        return False
    places = {a: path for a, path in published_places()}
    if all(a in places and OLD_SIZES.get(a.name) not in (None, a.size) and places[a].stat().st_size == OLD_SIZES[a.name] for a in bad):
        print(f"\n자료가 앞 판의 것이라 켜지 않았습니다: {', '.join(a.name for a in bad)}\n"
              "  이 판은 새로 받은 법령 자료를 씁니다. data 폴더에서 이 파일을 다른 곳으로 옮긴 뒤 다시 켜면 새 자료를 받습니다.\n"
              "  파일은 그대로 두었습니다. 메모와 복습 기록은 다른 파일(study_state.sqlite)에 있어 그대로 이어집니다.\n"
              "  직접 갱신한 원본이면 python3 -B download.py --trust 를 한 번 실행한 뒤 켜세요.\n"
              "  This data file belongs to an earlier release and was left untouched. Move it out of the data folder and start again to download the new one. "
              "Your notes are in study_state.sqlite and are kept.", file=out, flush=True)
        return True
    print(f"\n자료 파일이 공개한 것과 달라 켜지 않았습니다: {', '.join(a.name for a in bad)}\n"
          "  받다가 끊겼거나 디스크에서 손상된 파일일 수 있습니다. 파일은 그대로 두었습니다.\n"
          "  data 폴더에서 그 파일을 다른 곳으로 옮긴 뒤 다시 켜면 새로 받습니다.", file=out)
    if INDEX in bad:
        print(f"  직접 만든 색인이면 이름을 {config.local_index().name} 로 바꾸거나, python3 server.py --index <파일> 또는\n"
              "  환경 변수 OYER_LEX_INDEX_DB 로 자리를 알려 주세요.", file=out)
    if ARCHIVE in bad:
        print("  직접 갱신한 원본이면 python3 -B download.py --trust 를 한 번 실행한 뒤 켜세요.", file=out)
    print("  This data file differs from the published one and was left untouched. Move it out of the data folder and start again."
          + (f"\n  If you built the index yourself, rename it to {config.local_index().name} or use server.py --index." if INDEX in bad else "")
          + ("\n  If you refreshed the archive yourself, run download.py --trust." if ARCHIVE in bad else ""), file=out, flush=True)
    return True


def opted_out(env=os.environ) -> bool:
    return (env.get("OYER_NO_AUTO_DOWNLOAD") or "").strip().lower() not in ("", "0", "false", "no")


def wanted(with_archive: bool = False) -> list[Asset]:
    """지금 받아야 하는 것. 자료의 자리를 환경 변수로 바꿔 둔 사람의 자리에는 받지 않는다."""
    out = []
    have_archive = config.ARCHIVE_DB.is_file()
    if not config.INDEX_DB.exists() and not have_archive and config.same_path(config.INDEX_DB, config.DATA_DIR / INDEX.name):
        out.append(INDEX)
    if with_archive and not have_archive and config.ARCHIVE_DB.parent == config.DATA_DIR:
        out.append(ARCHIVE)
    return out


def ensure(with_archive: bool = False, no_download: bool = False, opener=None, out=None, folder: Path | None = None) -> int:
    """실행기와 서버가 켜기 전에 부른다. 없는 자료만 받는다. 이미 있으면 인터넷에 가지 않는다."""
    out = out or sys.stderr
    if refuse_damaged(out):
        return DAMAGED
    todo = wanted(with_archive)
    if not todo:
        return OK
    if no_download or opted_out():
        return OPTED_OUT
    print(f"처음 한 번, 법령·판례 자료 {sum(a.size for a in todo) / 1e6:,.0f} MB 를 받습니다. 창을 닫아도 다음에 이어 받습니다.\n"
          "First run: downloading the law database. You can close this window and resume later.", file=out, flush=True)
    try:
        for a in todo:
            seen = []
            remember(fetch(a, folder or config.DATA_DIR, opener, out, done=seen.append), a.sha256, seen[0], PUBLISHED)
    except DownloadError as e:
        print(f"\n자료를 받지 못했습니다. / Download failed.\n  {e}\n"
              "  인터넷에 연결한 뒤 다시 켜면 받은 데부터 잇습니다. / Reconnect and start again to resume.", file=out, flush=True)
        return DAMAGED if refuse_damaged(out) else FAILED     # 못 받은 까닭이, 그 자리에 다른 파일이 들어선 것일 수 있다
    except OSError as e:
        print(f"\n자료를 저장하지 못했습니다. / Could not save the file: {e.strerror or type(e).__name__}", file=out, flush=True)
        return FAILED
    if not os.environ.get("OYER_LEX_ARCHIVE_DB"):
        config.ARCHIVE_DB = config.default_archive()         # 방금 받은 이름으로 다시 찾는다
    return OK


def verify(out=None) -> int:
    """있는 파일이 공개한 것과 같은지. 직접 만든 색인은 다른 것이 정상이다."""
    bad, seen = 0, 0
    for a, path in ((INDEX, config.INDEX_DB), (ARCHIVE, config.ARCHIVE_DB)):
        if path.is_file():
            seen += 1
            same = matches(path, a) is not None
            bad += not same
            print(f"{path.name}: {'공개한 것과 같습니다. / OK' if same else '공개한 것과 다릅니다(직접 만든 것이면 정상입니다). / differs'}", file=out or sys.stdout)
    if not seen:
        print("자료 파일이 없습니다. / No data files.", file=out or sys.stdout)
    return FAILED if bad or not seen else OK


def trust(out=None) -> int:
    """data/ 에 공개한 이름으로 놓인 원본 DB 를 사용자가 고친 것으로 적어 둔다. 파일이 바뀌면 다시 해야 한다.

    색인은 적어 주지 않는다. 공개한 색인의 자리에는 공개한 것만 둔다.
    """
    out, bad = out or sys.stdout, False
    places = published_places()
    for a, path in places:
        got = digest(path)
        if got and (got[0] == a.sha256 or a is not INDEX):
            how = PUBLISHED if got[0] == a.sha256 else OWN
            remember(path, *got, how)
            print(f"{path.name}: {'공개한 것과 같습니다. / OK' if how == PUBLISHED else '내가 고친 것으로 적었습니다. / trusted as your own'}", file=out)
        elif got:
            bad = True
            print(f"{path.name}: 공개한 것과 다릅니다. 직접 만든 색인은 이름을 {config.local_index().name} 로 바꾸거나 server.py --index 로 알려 주세요. / "
                  "differs; rename it or use server.py --index", file=out)
        else:
            bad = True
            print(f"{path.name}: 읽는 사이에 바뀌었습니다. 다시 해 주세요. / changed while reading", file=out)
    if not places:
        print("data 폴더에 자료 파일이 없습니다. / No data files.", file=out)
    return OK if places and not bad else FAILED


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="oyer-lex 자료 받기 / download the oyer-lex data files", allow_abbrev=False)
    ap.add_argument("--with-archive", action="store_true", help="판결문 전문이 든 원본 DB(약 2.4 GB)도 받는다")
    ap.add_argument("--auto", action="store_true", help="실행기가 부르는 방식. OYER_NO_AUTO_DOWNLOAD 를 따른다")
    ap.add_argument("--no-download", action="store_true", help="받지 않는다. 자료가 있으면 0, 없으면 3 으로 끝난다")
    ap.add_argument("--verify", action="store_true", help="받지 않고 있는 파일의 SHA-256 을 확인한다")
    ap.add_argument("--trust", action="store_true", help="data/ 의 원본 DB 를 내가 고친 것으로 적어 두고 그대로 쓴다")
    a = ap.parse_args(argv)
    try:
        if a.verify:
            return verify()
        if a.trust:
            return trust()
        config.check_distinct(원본=config.ARCHIVE_DB, 색인=config.INDEX_DB, 학습기록=config.STUDY_DB)
        if not a.auto and not a.no_download:
            os.environ.pop("OYER_NO_AUTO_DOWNLOAD", None)      # 손으로 부른 것은 받겠다는 뜻이다
            nothing = not wanted(a.with_archive)
            got = ensure(a.with_archive)
            if nothing and got == OK:
                print("받을 것이 없습니다. 자료가 이미 있습니다. / Nothing to download.")
            return got
        return ensure(a.with_archive, a.no_download)
    except config.PathCollision as e:
        print(e, file=sys.stderr)
        return FAILED
    except KeyboardInterrupt:
        print("\n멈췄습니다. 다시 켜면 받은 데부터 잇습니다. / Stopped. Start again to resume.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
