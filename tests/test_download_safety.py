"""자료 내려받기의 안전 장치. 연결할 IP, 넘겨 주는 답의 본문, 링크와 이름 다툼, 이미 있는 파일의 확인. 인터넷에는 가지 않는다."""
import contextlib
import errno
import hashlib
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from support import HAVE_REAL, ROOT, build_index, config, make_archive
from test_download import BODY, CDN, Case, asset
import download
import server

HUB, EDGE = "8.8.8.8", "1.1.1.1"                      # 공인 주소의 보기. 여기로 실제로 잇지는 않는다


def answer(*ips):
    """getaddrinfo 가 주는 꼴."""
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443, 0, 0) if ":" in ip else (ip, 443)) for ip in ips]


class Addresses(unittest.TestCase):
    def test_only_public_addresses_pass(self):
        for ip in ("10.0.0.1", "172.16.5.5", "192.168.0.1", "127.0.0.1", "169.254.169.254", "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255", "192.0.2.1", "198.18.0.1",
                   ".".join(("100", "64", "0", "1")), "::", "::1", "fe80::1", "fe80::1%en0", "fc00::1", "fd12::1", "ff02::1", "2001:db8::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
                   "64:ff9b::7f00:1", "64:ff9b::a00:1", "2002:7f00:1::", "2002:808:808::", "2001:0:808:808::1", "fec0::1"):
            with self.subTest(ip):
                self.assertFalse(download._public(ip))
        for ip in (HUB, EDGE, "2606:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"):
            with self.subTest(ip):
                self.assertTrue(download._public(ip))

    def test_one_private_answer_among_public_ones_is_refused(self):
        for ips in ((), ("127.0.0.1",), (HUB, "10.0.0.1"), (HUB, "::1"), ("::ffff:192.168.0.1", HUB)):
            with self.subTest(ips), mock.patch.object(socket, "getaddrinfo", return_value=answer(*ips)), self.assertRaises(download.Refused) as e:
                download.resolve("huggingface.co")
            self.assertNotIn("192.168", str(e.exception))
        with mock.patch.object(socket, "getaddrinfo", return_value=answer(HUB, HUB, EDGE)):
            self.assertEqual([at[0] for _, at in download.resolve("huggingface.co")], [HUB, EDGE])


class Wire:
    """소켓 흉내. 어디로 이었는지와 보낸 것을 적고, 미리 정한 답을 준다. 답을 얼마나 읽었는지도 센다."""
    made: list = []
    script: list = []

    def __init__(self, *_):
        self.at, self.sent, self.closed, self.data = None, b"", False, io.BytesIO(type(self).script.pop(0) if type(self).script else b"")
        type(self).made.append(self)

    def settimeout(self, *_):
        pass

    def connect(self, at):
        self.at = at
        if at[0] in type(self).down:
            raise OSError(errno.ECONNREFUSED, "refused")

    down: set = set()

    def sendall(self, b):
        self.sent += bytes(b)

    def makefile(self, *_, **__):
        return _Keep(self.data)

    def close(self):
        self.closed = True


class _Keep(io.RawIOBase):
    """http.client 가 닫아도 어디까지 읽었는지 남는다."""

    def __init__(self, data):
        self.data = data

    def readable(self):
        return True

    def readinto(self, b):
        return self.data.readinto(b)

    def readline(self, limit=-1):
        return self.data.readline(limit)

    def read(self, n=-1):
        return self.data.read(n)


class Pinning(unittest.TestCase):
    """_Pinned 를 진짜로 돌리고 소켓과 이름 풀이만 바꾼다."""

    def setUp(self):
        self.wire = type("W", (Wire,), {"made": [], "script": [], "down": set()})
        self.asked, self.names = [], {"huggingface.co": [answer(HUB)], "us.aws.cdn.hf.co": [answer(EDGE)]}

        def look(host, port, *_, **__):
            self.asked.append(host)
            todo = self.names[host]
            return todo.pop(0) if len(todo) > 1 else todo[0]
        self.tls = mock.Mock()
        self.tls.wrap_socket.side_effect = lambda sock, server_hostname: sock
        for target, name, value in ((socket, "getaddrinfo", look), (socket, "socket", self.wire)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def opener(self, proxies=None):
        with mock.patch.object(download.urllib.request, "getproxies", return_value=proxies or {}), mock.patch.object(download, "_context", return_value=self.tls):
            op = download.make_opener()
        # HTTPSHandler 는 진짜 SSLContext 를 바란다. 만든 뒤에 바꿔 끼운다
        next(h for h in op.handlers if isinstance(h, download._Https))._context = self.tls
        return op

    def open(self, url="https://huggingface.co/a", proxies=None):
        with self.opener(proxies).open(url, timeout=5) as r:
            return r.read()

    OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"

    def test_connects_to_the_checked_address_and_asks_the_name_once(self):
        # 두 번째로 물으면 안쪽 주소를 주는 이름이다. 한 번만 묻고 그 답으로 이으므로 걸리지 않는다
        self.names["huggingface.co"] = [answer(HUB), answer("127.0.0.1")]
        self.wire.script[:] = [self.OK]
        self.assertEqual(self.open(), b"ok")
        self.assertEqual((self.asked, [w.at for w in self.wire.made]), (["huggingface.co"], [(HUB, 443)]))
        self.assertEqual(self.tls.wrap_socket.call_args.kwargs["server_hostname"], "huggingface.co")       # 인증서는 이름으로 본다
        self.assertIn(b"Host: huggingface.co\r\n", self.wire.made[0].sent)

    def test_a_private_answer_opens_no_socket(self):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
            self.names["huggingface.co"] = [answer(ip)]
            with self.subTest(ip), self.assertRaises(download.Refused):
                self.open()
        self.assertEqual(self.wire.made, [])

    def test_every_hop_is_checked(self):
        self.names["us.aws.cdn.hf.co"] = [answer("192.168.0.10")]
        self.wire.script[:] = [f"HTTP/1.1 302 Found\r\nLocation: {CDN}\r\nContent-Length: 0\r\n\r\n".encode()]
        with self.assertRaises(download.Refused):
            self.open()
        self.assertEqual((self.asked, [w.at[0] for w in self.wire.made]), (["huggingface.co", "us.aws.cdn.hf.co"], [HUB]))

    def test_the_next_checked_address_is_tried_when_one_is_down(self):
        self.names["huggingface.co"] = [answer("2606:4700::1111", HUB)]
        self.wire.down.add("2606:4700::1111")
        self.wire.script[:] = [b"", self.OK]
        self.assertEqual(self.open(), b"ok")
        self.assertEqual([(w.at[0], w.closed) for w in self.wire.made][0], ("2606:4700::1111", True))
        self.assertEqual((self.wire.made[1].at[0], self.asked), (HUB, ["huggingface.co"]))

    def test_a_proxy_is_given_the_checked_address(self):
        """프록시는 사설 주소여도 된다. 다만 이름이 아니라 확인한 IP 를 받는다."""
        self.wire.script[:] = [b"HTTP/1.1 200 Connection established\r\n\r\n" + self.OK]
        with mock.patch.object(socket, "create_connection", side_effect=lambda at, *_: self.dial(at)):
            self.assertEqual(self.open(proxies={"https": "http://user:pw@10.0.0.9:3128"}), b"ok")
        self.assertEqual(self.dialed, [("10.0.0.9", 3128)])
        head = self.wire.made[0].sent.split(b"\r\n\r\n")[0].decode()
        self.assertTrue(head.startswith(f"CONNECT {HUB}:443 HTTP/1.1\r\nHost: {HUB}:443"), head)
        self.assertIn("Proxy-Authorization: Basic ", head)
        self.assertNotIn("huggingface", head)
        self.assertEqual(self.tls.wrap_socket.call_args.kwargs["server_hostname"], "huggingface.co")
        self.assertNotIn(b"Proxy-Authorization", self.wire.made[0].sent.split(b"\r\n\r\n", 1)[1])          # 목적지에는 프록시 비밀번호를 주지 않는다

    def test_a_proxy_that_refuses_is_explained(self):
        self.wire.script[:] = [b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"]
        with mock.patch.object(socket, "create_connection", side_effect=lambda at, *_: self.dial(at)), self.assertRaisesRegex(download.Refused, "프록시.*403"):
            self.open(proxies={"https": "http://10.0.0.9:3128"})
        self.assertTrue(self.wire.made[0].closed)

    def test_a_proxy_only_network_is_explained(self):
        """이름을 풀 수 없는 망에서는 확인할 IP 가 없다. 확인하지 않고 프록시에 맡기지 않는다."""
        with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror(8, "unknown")), mock.patch.object(socket, "create_connection") as dial:
            with self.assertRaisesRegex(download.Refused, "브라우저로 받아 data 폴더"):
                self.open(proxies={"https": "http://10.0.0.9:3128"})
            with self.assertRaises(urllib.error.URLError):                       # 프록시가 없으면 그냥 인터넷이 끊긴 것이다
                self.open()
        dial.assert_not_called()

    dialed: list = []

    def dial(self, at):
        self.dialed = [*self.dialed, at]
        return self.wire()

    def test_a_failed_handshake_closes_the_socket(self):
        self.tls.wrap_socket.side_effect = ssl.SSLCertVerificationError("bad")
        with self.assertRaises(urllib.error.URLError):
            self.open()
        self.assertTrue(self.wire.made[0].closed)

    def test_redirect_bodies_are_never_read(self):
        """물려받은 처리기는 다음으로 가기 전에 본문을 모두 메모리에 읽는다. 여기서는 읽지 않고 닫는다."""
        big = 50_000_000
        self.wire.script[:] = [f"HTTP/1.1 302 Found\r\nLocation: {CDN}\r\nContent-Length: {big}\r\n\r\n".encode() + b"x" * 300_000, self.OK]
        with mock.patch.object(download.http.client.HTTPResponse, "read", autospec=True, side_effect=download.http.client.HTTPResponse.read) as read:
            self.assertEqual(self.open(), b"ok")
        self.assertEqual(read.call_count, 1)                                 # 마지막 답만 읽었다
        self.assertTrue(self.wire.made[0].closed)

    def test_too_many_redirects(self):
        self.wire.script[:] = [f"HTTP/1.1 302 Found\r\nLocation: https://huggingface.co/{i}\r\n\r\n".encode() for i in range(20)]
        with self.assertRaisesRegex(download.Refused, "너무 여러 번"):
            self.open()
        self.assertEqual(len(self.wire.made), download.MAX_HOPS + 1)


class Answers(unittest.TestCase):
    """서버의 답이 이상할 때. 모두 DownloadError 로 끝나고 받은 것을 넘겨 쓰지 않는다."""

    class Reply(io.BytesIO):
        def __init__(self, status, body, **headers):
            super().__init__(body)
            self.status, self.headers = status, {k.replace("_", "-"): v for k, v in headers.items()}

        def geturl(self):
            return CDN

    def pull(self, reply, have=b""):
        f = io.BytesIO(have)
        opener = mock.Mock()
        opener.open.return_value = reply
        try:
            download._pull(asset(b"0123456789"), f, opener, lambda n: None, 5)
        finally:
            self.left = f.getvalue()
        return self.left

    def test_good_answers(self):
        self.assertEqual(self.pull(self.Reply(200, b"0123456789", Content_Length="10")), b"0123456789")
        self.assertEqual(self.pull(self.Reply(200, b"0123456789")), b"0123456789")
        self.assertEqual(self.pull(self.Reply(206, b"456789", Content_Range="bytes 4-9/10", Content_Length="6"), b"0123"), b"0123456789")

    def test_lengths_that_are_not_numbers(self):
        for bad in ("abc", "", "-1", "1e9", "10, 10", "１０", "9" * 40):
            with self.subTest(bad), self.assertRaisesRegex(download.DownloadError, "Content-Length"):
                self.pull(self.Reply(200, b"0123456789", Content_Length=bad))
            self.assertEqual(self.left, b"")

    def test_ranges_that_do_not_add_up(self):
        for said, size in (("bytes 4-9/10", "7"), ("bytes 4-8/10", "6"), ("bytes 4-12/10", "9"), ("bytes 4-3/10", "0"), ("bytes 3-9/10", "7"), ("bytes 4-9/11", "6"),
                           ("bytes 4-9/*", "6"), ("bytes x-9/10", "6"), ("", "6"), (None, "6")):
            with self.subTest(said, size=size), self.assertRaisesRegex(download.DownloadError, "range"):
                self.pull(self.Reply(206, b"456789", Content_Length=size, **({} if said is None else {"Content_Range": said})), b"0123")
            self.assertEqual(self.left, b"0123")

    def test_bytes_beyond_the_known_size(self):
        with self.assertRaisesRegex(download.DownloadError, "too many bytes"):
            self.pull(self.Reply(200, b"0123456789" + b"x" * 1000))            # 길이를 적지 않은 답
        self.assertEqual(self.left, b"")
        reply = self.Reply(200, b"0123456789" + b"x" * 10_000_000)
        with self.assertRaises(download.DownloadError):
            self.pull(reply)
        self.assertLessEqual(reply.tell() if not reply.closed else 11, 11)

    def test_a_short_part_is_kept_and_the_rest_asked_again(self):
        with self.assertRaises(ConnectionError):
            self.pull(self.Reply(206, b"45", Content_Range="bytes 4-5/10", Content_Length="2"), b"0123")
        self.assertEqual(self.left, b"012345")


@unittest.skipUnless(os.name == "posix", "링크를 만들 수 있는 곳")
class Links(Case):
    """받는 폴더에 링크를 심거나, 받는 사이에 이름을 가로챘을 때."""

    def setUp(self):
        super().setUp()
        self.box = self.dir / "data"
        self.box.mkdir()
        self.outside = self.dir / "outside"
        self.outside.mkdir()
        self.victim = self.outside / "victim"
        self.victim.write_bytes(b"mine")

    def fetch(self, a=None, folder=None):
        return download.fetch(a or asset(), folder or self.box, self.web.opener, self.out, timeout=10, wait=self.waits.append)

    def test_a_linked_folder_is_refused(self):
        (self.dir / "link").symlink_to(self.outside)
        with self.assertRaisesRegex(download.Refused, "링크"):
            self.fetch(folder=self.dir / "link")
        self.assertEqual(([p.name for p in self.outside.iterdir()], self.web.seen), (["victim"], []))

    def test_part_and_lock_that_are_links_or_not_files(self):
        for name in ("law.bin.part", "law.bin.part.lock"):
            spot = self.box / name
            for kind, make in (("symlink", lambda: spot.symlink_to(self.victim)), ("hard link", lambda: os.link(self.victim, spot)), ("fifo", lambda: os.mkfifo(spot)),
                               ("dangling", lambda: spot.symlink_to(self.outside / "new"))):
                with self.subTest(name, kind=kind):
                    make()
                    with self.assertRaises(download.Refused):
                        self.fetch()
                    self.assertTrue(os.path.lexists(spot))                     # 남이 둔 것을 지우지도 않는다
                    spot.unlink()
                    self.assertEqual((self.victim.read_bytes(), sorted(p.name for p in self.outside.iterdir())), (b"mine", ["victim"]))
        self.assertEqual(self.web.seen, [])

    def during(self, act):
        """확인을 마치고 이름을 주기 직전에 act 를 한다."""
        real = download._hash

        def spy(f, *a):
            got = real(f, *a)
            act()
            return got
        return mock.patch.object(download, "_hash", spy)

    def test_a_final_name_that_appears_meanwhile_is_not_overwritten(self):
        for kind, make in (("file", lambda: (self.box / "law.bin").write_bytes(b"theirs")), ("link", lambda: (self.box / "law.bin").symlink_to(self.victim))):
            with self.subTest(kind), self.during(make), self.assertRaisesRegex(download.DownloadError, "덮어쓰지"):
                self.fetch()
            self.assertEqual((self.box / "law.bin").read_bytes(), b"theirs" if kind == "file" else b"mine")
            self.assertEqual(self.victim.read_bytes(), b"mine")
            (self.box / "law.bin").unlink()
            self.assertEqual((self.box / "law.bin.part").read_bytes(), BODY)    # 받은 것은 남아 다음에 바로 쓴다
        self.assertEqual(self.fetch().read_bytes(), BODY)

    def at(self, name, act, nth=1):
        """공개하는 도중의 바로 그 순간, 곧 Folder.<name> 이 nth 번째로 불릴 때 앞에(before) 끼어든다."""
        real, calls = getattr(download.Folder, name), []

        def spy(box, *a):
            calls.append(a)
            if len(calls) == nth:
                act(box, *a)
            return real(box, *a)
        return mock.patch.object(download.Folder, name, spy)

    def names(self):
        return sorted(p.name for p in self.box.iterdir())

    def rival(self, *_):
        (self.box / "law.bin").write_bytes(b"theirs")

    def test_a_rival_at_the_very_moment_of_publication(self):
        """마지막 확인과 이름 주기 사이에 들어선 파일. 링크를 만들 수 있는 디스크와 없는 디스크 모두."""
        no_links = mock.patch.object(download.os, "link", side_effect=OSError(errno.EPERM, "no links"))
        for name, disk, at in (("링크", contextlib.nullcontext(), self.at("_link", self.rival)), ("이름 바꾸기", no_links, self.at("_rename_free", self.rival, 2)),
                               ("이름 바꾸기 직전", no_links, self.at("_give", self.rival))):
            with self.subTest(name):
                with disk, at, self.assertRaisesRegex(download.DownloadError, "덮어쓰지"):
                    self.fetch()
                self.assertEqual(self.names(), ["law.bin", "law.bin.part"])
                self.assertEqual(((self.box / "law.bin").read_bytes(), (self.box / "law.bin.part").read_bytes()), (b"theirs", BODY))
                (self.box / "law.bin").unlink()
        seen = len(self.web.seen)
        self.assertEqual(self.fetch().read_bytes(), BODY)
        self.assertEqual(len(self.web.seen), seen)                               # 남겨 둔 것을 확인만 하고 쓴다

    def test_a_rival_that_replaces_the_name_just_given(self):
        """이름을 준 바로 뒤에 다른 파일이 그 이름을 가져갔다. 그것도 두고, 우리 것도 남긴다."""
        real = download.Folder._give

        def give(box, own, final):
            real(box, own, final)
            (self.box / "new").write_bytes(b"theirs")
            os.replace(self.box / "new", self.box / "law.bin")
        with mock.patch.object(download.Folder, "_give", give), self.assertRaisesRegex(download.Refused, "바뀌었습니다"):
            self.fetch()
        self.assertEqual(self.names(), ["law.bin", "law.bin.part"])
        self.assertEqual(((self.box / "law.bin").read_bytes(), (self.box / "law.bin.part").read_bytes()), (b"theirs", BODY))

    def test_a_part_swapped_at_the_very_moment_it_is_moved(self):
        """확인한 뒤 옮기기 직전에 .part 가 남의 것이 되었다. 남의 것은 제자리로 돌아가고 최종 이름은 생기지 않는다."""
        def swap(box, name, *_):
            if name == "law.bin.part":
                os.rename(self.box / name, self.outside / "ours")
                (self.box / name).write_bytes(b"theirs")
        with self.at("_aside", swap), self.assertRaisesRegex(download.Refused, "바뀌었습니다"):
            self.fetch()
        self.assertEqual((self.names(), (self.box / "law.bin.part").read_bytes()), (["law.bin.part"], b"theirs"))
        self.assertEqual((self.outside / "ours").read_bytes(), BODY)

    def test_both_names_taken_leaves_everything_and_says_where(self):
        def both(*_):
            self.rival()
            (self.box / "law.bin.part").write_bytes(b"theirs too")
        with self.at("_give", both), self.assertRaisesRegex(download.DownloadError, "덮어쓰지") as e:
            self.fetch()
        kept, = [n for n in self.names() if ".aside-" in n]
        self.assertIn(kept, str(e.exception))
        self.assertEqual([(self.box / n).read_bytes() for n in ("law.bin", "law.bin.part", kept)], [b"theirs", b"theirs too", BODY])

    def test_cleaning_up_removes_only_our_own_file(self):
        """실패한 뒤 빈 .part 와 잠금 파일을 치우는 순간에 남의 파일이 그 이름을 가져갔다."""
        for name in ("law.bin.part", "law.bin.part.lock"):
            def swap(box, seen, *_, name=name):
                if seen == name:
                    (self.box / name).unlink()
                    (self.box / name).write_bytes(b"theirs")
            nth = 1 if name.endswith(".part") else 2
            self.web.fail = [404]
            with self.subTest(name), self.at("_aside", swap, nth), self.assertRaisesRegex(download.DownloadError, "HTTP 404"):
                self.fetch()
            self.assertEqual((self.names(), (self.box / name).read_bytes()), ([name], b"theirs"))
            (self.box / name).unlink()

    def test_a_disk_that_cannot_promise_stops_and_keeps_the_part(self):
        """두 방법이 다 없는 디스크. 덮을 수도 있는 이름 바꾸기로 물러서지 않는다."""
        with mock.patch.object(download.os, "link", side_effect=OSError(errno.EPERM, "no links")), \
                mock.patch.object(download, "_exclusive_rename", return_value=(None, 0)), mock.patch.object(download.os, "replace", side_effect=AssertionError("덮는 이름 바꾸기")):
            with self.assertRaisesRegex(download.DownloadError, r"law\.bin\.part"):
                self.fetch()
            self.assertEqual(self.names(), ["law.bin.part", "law.bin.part.lock"])           # 지울 때도 물러서지 않아 잠금 파일은 남는다
            self.assertEqual((self.box / "law.bin.part").read_bytes(), BODY)
            self.rival()
            with self.assertRaisesRegex(download.DownloadError, "덮어쓰지"):
                self.fetch()
            self.assertEqual((self.box / "law.bin").read_bytes(), b"theirs")
        (self.box / "law.bin").unlink()
        self.assertEqual(self.fetch().read_bytes(), BODY)                        # 남은 것이 다음 일을 막지 않는다
        self.assertEqual(self.names(), ["law.bin"])

    def test_a_disk_that_fails_only_at_the_last_step(self):
        """옮기기까지는 되었는데 이름을 주는 두 방법이 모두 실패했다. 물러서지 않고 제자리에 돌려놓는다."""
        real, calls = download.Folder._rename_free, []

        def flaky(box, name, to):
            calls.append(to)
            if to == "law.bin":
                raise OSError(errno.EIO, "io")
            return real(box, name, to)
        with mock.patch.object(download.os, "link", side_effect=OSError(errno.EIO, "io")), mock.patch.object(download.Folder, "_rename_free", flaky), \
                self.assertRaisesRegex(download.DownloadError, r"law\.bin\.part"):
            self.fetch()
        self.assertEqual((self.names(), (self.box / "law.bin.part").read_bytes(), calls.count("law.bin")), (["law.bin.part"], BODY, 1))

    def test_a_disk_with_links_only(self):
        """덮지 않는 이름 바꾸기가 없는 디스크. 링크로 주고, 링크로 되돌린다."""
        with mock.patch.object(download, "_exclusive_rename", return_value=(None, 0)):
            self.assertEqual(self.fetch().read_bytes(), BODY)
            self.assertEqual(self.names(), ["law.bin"])
            (self.box / "law.bin").unlink()
            with self.at("_give", self.rival), self.assertRaisesRegex(download.DownloadError, "덮어쓰지"):
                self.fetch()
            self.assertEqual(self.names(), ["law.bin", "law.bin.part"])
            self.assertEqual(((self.box / "law.bin").read_bytes(), (self.box / "law.bin.part").read_bytes()), (b"theirs", BODY))

    def test_the_exclusive_rename_really_is_exclusive(self):
        if sys.platform in ("darwin", "linux"):
            self.assertIsNotNone(download._exclusive_rename()[0])
        for spot in ("a", "b"):
            (self.box / spot).write_bytes(spot.encode())
        with download.Folder(self.box) as box:
            with self.assertRaises(FileExistsError):
                box._rename_free("a", "b")
            with self.assertRaises(FileNotFoundError):
                box._rename_free("none", "c")
            box._rename_free("a", "c")
        self.assertEqual({n: (self.box / n).read_bytes() for n in self.names()}, {"b": b"b", "c": b"a"})

    def test_no_call_that_may_overwrite_a_public_name(self):
        text = (ROOT / "download.py").read_text("utf-8")
        self.assertNotIn("os.replace", text)
        self.assertEqual(text.count("os.unlink("), text.count("os.unlink(self._at(aside)") + text.count("os.unlink(self._at(probe)") + text.count("os.unlink(self._at(own)"))

    def test_a_part_swapped_after_the_check_is_not_published(self):
        def swap():
            (self.box / "law.bin.part").unlink()
            (self.box / "law.bin.part").write_bytes(b"evil")
        with self.during(swap), self.assertRaisesRegex(download.Refused, "바뀌었습니다"):
            self.fetch()
        self.assertFalse((self.box / "law.bin").exists())

    def test_a_folder_swapped_meanwhile_gets_nothing(self):
        """연 폴더를 붙들고 있으므로, 경로가 다른 폴더를 가리키게 되어도 그쪽에는 쓰지 않는다."""
        def swap():
            self.box.rename(self.dir / "moved")
            self.box.symlink_to(self.outside)
        with self.during(swap), self.assertRaisesRegex(download.Refused, "바뀌어"):       # 제자리에서 다시 읽을 수 없으니 받았다고 하지 않는다
            self.fetch()
        self.assertEqual([p.name for p in self.outside.iterdir()], ["victim"])
        self.assertEqual((self.dir / "moved" / "law.bin").read_bytes(), BODY)

    def test_a_disk_without_hard_links(self):
        with mock.patch.object(download.os, "link", side_effect=OSError(errno.EPERM, "no links")):
            self.assertEqual(self.fetch().read_bytes(), BODY)
            self.assertEqual(sorted(p.name for p in self.box.iterdir()), ["law.bin"])
            (self.box / "law.bin").unlink()
            with self.during(lambda: (self.box / "law.bin").write_bytes(b"theirs")), self.assertRaisesRegex(download.DownloadError, "덮어쓰지"):
                self.fetch()
            self.assertEqual((self.box / "law.bin").read_bytes(), b"theirs")
            self.assertEqual((self.box / "law.bin.part").read_bytes(), BODY)

    def test_a_lock_removed_at_that_very_moment_is_opened_again(self):
        """먼저 끝난 창이 잠금 파일을 지우는 순간에 겹치면 다시 연다."""
        real, fails = os.open, [2]

        def flaky(path, flags, *a, **k):
            if str(path).endswith(".lock") and fails[0]:
                fails[0] -= 1
                raise FileNotFoundError(errno.ENOENT, "gone")
            return real(path, flags, *a, **k)
        with mock.patch.object(download.os, "open", flaky), mock.patch.object(download.os, "supports_dir_fd", {flaky, os.link}):
            self.assertEqual(self.fetch().read_bytes(), BODY)
        self.assertEqual(fails, [0])

    def test_downloads_at_once_publish_one_good_file(self):
        many = 6
        gate, results = threading.Barrier(many), []

        def run():
            gate.wait()
            try:
                results.append(download.fetch(asset(), self.box, self.web.opener, io.StringIO(), timeout=10, wait=lambda s: None).name)
            except download.DownloadError as e:
                results.append(type(e).__name__)
        threads = [threading.Thread(target=run) for _ in range(many)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual((len(results), results.count("law.bin")), (many, 1), results)
        self.assertLessEqual(set(results), {"law.bin", "DownloadError"})
        self.assertEqual((self.box / "law.bin").read_bytes(), BODY)
        self.assertEqual([p.name for p in self.box.iterdir()], ["law.bin"])


class Pinned(Case):
    """작은 색인과 원본을 공개한 것으로 친다."""

    def setUp(self):
        super().setUp()
        self.data = self.dir / "data"
        self.data.mkdir()
        self.index, self.archive = self.data / "law_search.sqlite", self.data / "legal_archive.public-clean.db"
        make_archive(self.dir / "a.db")
        build_index.build(self.dir / "a.db", self.dir / "pub.sqlite", "2026-12-29", say=lambda *_: None)
        self.published = (self.dir / "pub.sqlite").read_bytes()
        for target, name, value in ((config, "DATA_DIR", self.data), (config, "INDEX_DB", self.index), (config, "ARCHIVE_DB", self.archive), (config, "STUDY_DB", self.data / "s.sqlite"),
                                    (download, "INDEX", asset(self.published, name=self.index.name)),
                                    (download, "ARCHIVE", asset((self.dir / "a.db").read_bytes(), name=self.archive.name))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def ensure(self, **k):
        self.out = io.StringIO()
        return download.ensure(no_download=True, opener=self.web.opener, out=self.out, **k)

    def own(self, **meta):
        """스스로를 다르게 소개하는 멀쩡한 색인."""
        shutil.copyfile(self.dir / "pub.sqlite", self.index)
        with contextlib.closing(sqlite3.connect(self.index)) as con, con:
            for k, v in meta.items():
                con.execute("UPDATE meta SET v=? WHERE k=?", (v, k))


class Existing(Pinned):
    """이미 data/ 에 있는 파일. 켜기 전에 공개한 것과 대조한다."""

    def test_a_broken_index_stops_the_start_and_is_left_alone(self):
        cut = bytearray(self.published)
        cut[-1] ^= 1
        for name, body in (("한 바이트", b"x"), ("빈 파일", b""), ("끊긴 파일", self.published[:-4096]), ("한 비트가 다른 파일", bytes(cut)), ("덧붙은 파일", self.published + b"\0")):
            with self.subTest(name):
                self.index.write_bytes(body)
                self.assertEqual(self.ensure(), download.DAMAGED)
                self.assertEqual(self.index.read_bytes(), body)
                said = self.out.getvalue()
                for word in ("자료 파일이 공개한 것과 달라", "law_search.sqlite", "옮긴 뒤", "law_search.local.sqlite", "--index", "OYER_LEX_INDEX_DB", "left untouched"):
                    self.assertIn(word, said)
                self.assertNotIn(str(self.dir), said)                          # 이슈에 붙여도 되는 글이다
        self.assertEqual((self.web.seen, [p.name for p in self.data.iterdir()]), ([], ["law_search.sqlite"]))

    def test_data_of_an_earlier_release_is_not_called_broken(self):
        body = b"x" * 5000
        self.index.write_bytes(body)
        for old, want, other in ((len(body), "앞 판의 것", "손상된"), (len(body) + 1, "손상된", "앞 판의 것")):
            self.out.seek(0)
            self.out.truncate()
            with mock.patch.dict(download.OLD_SIZES, {"law_search.sqlite": old}):
                self.assertEqual(self.ensure(), download.DAMAGED)
            said = self.out.getvalue()
            self.assertIn(want, said)
            self.assertNotIn(other, said)
            self.assertNotIn(str(self.dir), said)
        self.assertEqual((self.index.read_bytes(), self.web.seen), (body, []))
        self.assertIn('DATA_DIR / "study_state.sqlite"', Path(config.__file__).read_text("utf-8"))      # 안내문에 적은 이름

    def test_the_published_file_is_hashed_once_and_again_after_a_change(self):
        self.index.write_bytes(self.published)
        with mock.patch.object(download, "_hash", side_effect=download._hash) as h:
            self.assertEqual((self.ensure(), h.call_count), (download.OK, 1))
            self.assertEqual((self.ensure(), h.call_count), (download.OK, 1))
            with open(self.index, "r+b") as f:
                f.seek(5000)
                f.write(b"\xff\xfe\xfd")
            os.utime(self.index, ns=(1, 1))
            self.assertEqual((self.ensure(), h.call_count), (download.DAMAGED, 2))
        note = json.loads((self.data / "law_search.sqlite.verified").read_text("utf-8"))
        self.assertEqual(note["how"], download.PUBLISHED)

    def test_a_receipt_from_elsewhere_or_a_broken_one_is_not_believed(self):
        self.index.write_bytes(b"x")
        spot = self.data / "law_search.sqlite.verified"
        good = download._note(download.INDEX.sha256, self.index.stat(), download.PUBLISHED)
        for note in (json.dumps({**good, "how": download.OWN}), json.dumps({**good, "sha256": hashlib.sha256(b"x").hexdigest(), "how": download.OWN}), json.dumps({**good, "ctime_ns": 1}),
                     "", "[]", "null", "{", json.dumps({**good, "sha256": "0" * 64}), json.dumps({**good, "inode": 1}), json.dumps({**good, "how": "?"}), json.dumps({"how": download.OWN})):
            with self.subTest(note[:20]):
                spot.write_text(note, "utf-8")
                self.assertEqual(self.ensure(), download.DAMAGED)

    def test_what_an_index_says_about_itself_is_not_believed(self):
        """만든 때나 형식을 달리 적은 멀쩡한 색인. 공개한 자리에서는 해시가 맞아야만 쓴다."""
        for change in ({"built_at": "2027-01-02T00:00:00Z"}, {"built_at": ""}, {"schema": "1"}, {"archive": "1:0"}):
            with self.subTest(change):
                self.own(**change)
                body = self.index.read_bytes()
                self.assertEqual(self.ensure(), download.DAMAGED)
                self.assertEqual(download.trust(io.StringIO()), download.FAILED)       # 적어 달라고 해도 색인은 안 된다
                self.assertEqual(self.ensure(), download.DAMAGED)
                self.assertEqual(self.index.read_bytes(), body)
        self.assertEqual([p.name for p in self.data.iterdir()], [self.index.name])

    def test_an_archive_is_not_believed_on_the_word_of_an_index(self):
        shutil.copyfile(self.dir / "a.db", self.archive)
        self.assertEqual(self.ensure(), download.OK)                            # 공개한 것 그대로
        with contextlib.closing(sqlite3.connect(self.archive)) as con, con:
            con.execute("UPDATE decisions SET case_name='고침' WHERE decision_id=11")
        self.assertEqual(self.ensure(), download.DAMAGED)
        self.assertIn("--trust", self.out.getvalue())
        shutil.copyfile(self.dir / "pub.sqlite", config.local_index())
        with contextlib.closing(sqlite3.connect(config.local_index())) as con, con:
            con.execute("UPDATE meta SET v=? WHERE k='archive'", (build_index.fingerprint(self.archive),))
        with mock.patch.object(config, "INDEX_DB", config.local_index()):
            self.assertEqual(self.ensure(), download.DAMAGED)
            self.assertEqual(download.trust(io.StringIO()), download.OK)
            self.assertEqual(self.ensure(), download.OK)
            with open(self.archive, "ab") as f:
                f.write(b"\0")
            self.assertEqual(self.ensure(), download.DAMAGED)                    # 바뀌면 다시 묻는다

    def test_the_receipt_is_of_the_bytes_that_were_read(self):
        """확인하는 사이에 파일이 바뀌면 옛 해시와 새 파일을 묶은 쪽지를 쓰지 않는다."""
        real = download._hash

        def swapped(f, *a):
            got = real(f, *a)
            (self.dir / "new").write_bytes(b"\0" * len(self.published))
            os.replace(self.dir / "new", self.index)
            return got

        def edited(f, *a):
            got = real(f, *a)
            was = self.index.stat()
            with open(self.index, "r+b") as g:
                g.write(b"\xff" * 16)
            os.utime(self.index, ns=(was.st_atime_ns, was.st_mtime_ns))          # 고친 때를 되돌려 놓아도
            return got
        for name, spy in (("바꿔치기", swapped), ("고치기", edited)):
            if os.name == "nt":
                continue                                                         # 열어 둔 파일을 바꿀 수 없고, ctime 은 만든 때다
            with self.subTest(name):
                self.index.write_bytes(self.published)
                with mock.patch.object(download, "_hash", spy):
                    self.assertEqual(self.ensure(), download.DAMAGED)
                self.assertFalse((self.data / "law_search.sqlite.verified").exists())
                self.assertEqual(self.ensure(), download.DAMAGED)

    @unittest.skipUnless(os.name == "posix", "링크를 만들 수 있는 곳")
    def test_a_link_turned_elsewhere_while_reading(self):
        """data/ 의 색인이 다른 디스크를 가리키는 링크일 때. 읽은 파일은 그대로인데 링크만 다른 파일로 돌아갔다."""
        (self.dir / "other").write_bytes(b"\0" * len(self.published))
        self.index.symlink_to(self.dir / "pub.sqlite")
        self.assertEqual(self.ensure(), download.OK)
        (self.data / "law_search.sqlite.verified").unlink()
        real = download._hash

        def turn(f, *a):
            got = real(f, *a)
            self.index.unlink()
            self.index.symlink_to(self.dir / "other")
            return got
        with mock.patch.object(download, "_hash", turn):
            self.assertEqual(self.ensure(), download.DAMAGED)
        self.assertFalse((self.data / "law_search.sqlite.verified").exists())

    def test_a_file_swapped_after_the_download_is_checked_again(self):
        """이름을 준 뒤 쪽지를 쓰기 전에 바뀐 파일. 쪽지는 받은 파일의 것이라 새 파일에 통하지 않는다."""
        self.web.body, real = self.published, download.remember

        def late(path, *a):
            (self.dir / "new").write_bytes(b"\0" * len(self.published))
            os.replace(self.dir / "new", path)
            real(path, *a)
        with mock.patch.dict(os.environ, OYER_NO_AUTO_DOWNLOAD=""), mock.patch.object(download, "remember", late):
            download.ensure(opener=self.web.opener, out=io.StringIO())
        self.assertEqual(self.ensure(), download.DAMAGED)

    def test_files_the_user_pointed_at_are_not_compared(self):
        (self.dir / "mine.sqlite").write_bytes(b"x")
        with mock.patch.object(config, "INDEX_DB", self.dir / "mine.sqlite"):
            self.assertEqual(self.ensure(), download.OK)
        (self.data / "legal_archive.db").write_bytes(b"x")
        with mock.patch.object(config, "ARCHIVE_DB", self.data / "legal_archive.db"):
            self.assertEqual(self.ensure(), download.OK)

    def test_a_fresh_download_leaves_a_receipt(self):
        self.web.body = self.published
        with mock.patch.dict(os.environ, OYER_NO_AUTO_DOWNLOAD=""):
            self.assertEqual(download.ensure(opener=self.web.opener, out=io.StringIO()), download.OK)
        self.assertTrue((self.data / "law_search.sqlite.verified").is_file())
        with mock.patch.object(download, "_hash", side_effect=AssertionError("다시 읽었다")):
            self.assertEqual(self.ensure(), download.OK)

    def test_a_file_edited_in_place_after_its_hash_is_not_vouched_for(self):
        """해시가 맞은 뒤, 이름을 주기 전이나 준 바로 뒤에 같은 파일의 내용이 같은 길이로 고쳐졌다. 고친 때를 되돌려 놓아도 쪽지를 쓰지 않는다."""
        self.web.body = self.published

        def edit(path):
            was = path.stat()
            with open(path, "r+b") as g:
                g.seek(5000)
                g.write(b"\xff\xfe\xfd")
            os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))
        fill, publish = download._fill, download.Folder.publish

        def before(asset, f, *a):
            fill(asset, f, *a)
            edit(self.data / "law_search.sqlite.part")

        def after(box, *a):
            publish(box, *a)
            edit(self.index)
        for name, patch in (("이름을 주기 전", mock.patch.object(download, "_fill", before)), ("이름을 준 뒤", mock.patch.object(download.Folder, "publish", after))):
            with self.subTest(name):
                said = io.StringIO()
                with patch, mock.patch.dict(os.environ, OYER_NO_AUTO_DOWNLOAD=""):
                    self.assertEqual(download.ensure(opener=self.web.opener, out=said), download.DAMAGED)
                self.assertIn("확인한 뒤에 바뀌어", said.getvalue())
                self.assertNotIn("받았습니다. / Done", said.getvalue())
                self.assertFalse((self.data / "law_search.sqlite.verified").exists())
                self.assertEqual((self.ensure(), self.index.stat().st_size), (download.DAMAGED, len(self.published)))
                self.index.unlink()

    @unittest.skipUnless(os.name == "posix", "링크를 만들 수 있는 곳")
    def test_a_linked_receipt_is_not_written_through(self):
        self.index.write_bytes(self.published)
        (self.dir / "victim").write_bytes(b"mine")
        (self.data / "law_search.sqlite.verified").symlink_to(self.dir / "victim")
        self.assertEqual(self.ensure(), download.OK)
        self.assertEqual((self.dir / "victim").read_bytes(), b"mine")

    def test_the_study_record_cannot_be_the_receipt(self):
        with self.assertRaises(config.PathCollision) as e:
            config.check_distinct(색인=self.index, 학습기록=Path(f"{self.index}.verified"))
        self.assertNotIn(str(self.dir), str(e.exception))


class Served(Pinned):
    """원본 없이 색인만 있는 서버."""

    def setUp(self):
        super().setUp()
        config.ARCHIVE_DB = self.data / "none.db"                               # Pinned 의 mock 이 되돌린다

    def app(self):
        with contextlib.redirect_stderr(io.StringIO()):
            app = server.App(server.open_legal(), server.StudyDB(), server.OxCards())
        self.addCleanup(app.close)
        return app

    def swap(self, body, path=None):
        (self.dir / "new").write_bytes(body)
        os.replace(self.dir / "new", path or self.index)


class ServerGate(Served):
    """서버는 확인한 바로 그 색인만 연다. 켤 때도, 켜진 채로 다시 열 때도."""

    def other(self) -> bytes:
        """크기가 같고 해시만 다른 멀쩡한 색인."""
        self.own(built_at="2027-01-02T00:00:00Z")
        body = self.index.read_bytes()
        self.index.unlink()
        self.assertEqual((len(body), body == self.published), (len(self.published), False))
        return body

    def main(self, *args):
        """(끝난 값, 서버를 만든 횟수, 색인을 연 횟수, 말한 글)"""
        said = io.StringIO()
        with mock.patch.object(sys, "argv", ["server.py", "--port", "0", *args]), mock.patch.object(server, "LawServer") as made, mock.patch.object(server, "run", return_value=0), \
                mock.patch.object(server, "LegalDB", side_effect=server.LegalDB) as opened, mock.patch.object(build_index, "outdated", side_effect=build_index.outdated) as looked, \
                contextlib.redirect_stderr(said):
            code = server.main()
        for call in made.call_args_list:
            call.args[0].close()
        return code, made.call_count, opened.call_count + looked.call_count, said.getvalue()

    def test_a_failed_download_never_opens_what_took_the_name(self):
        """받는 도중에 다른 색인이 그 이름을 먼저 가졌다. 받기는 실패하고, 남의 색인으로 켜지도 않는다."""
        body, give = self.other(), download.Folder._give
        self.web.body = self.published

        def rival(box, *a):
            self.index.write_bytes(body)
            give(box, *a)
        real = download.ensure
        with mock.patch.dict(os.environ, OYER_NO_AUTO_DOWNLOAD=""), mock.patch.object(download.Folder, "_give", rival), \
                mock.patch.object(download, "ensure", lambda *a, **k: real(*a, opener=self.web.opener, **k)):
            code, made, opened, said = self.main()
        self.assertEqual((code, made, opened), (2, 0, 0), said)
        self.assertIn("덮어쓰지", said)
        self.assertIn("자료 파일이 공개한 것과 달라", said)
        self.assertEqual(self.index.read_bytes(), body)

    def test_whatever_the_download_said_the_index_is_checked(self):
        """받기의 결과를 믿지 않고 여는 자리에서 다시 본다. 원본이 곁에 있어도 같다."""
        body = self.other()
        for got in (download.OK, download.FAILED, download.OPTED_OUT):
            for archive in (False, True):
                with self.subTest(got, archive=archive), mock.patch.object(download, "ensure", return_value=got), \
                        mock.patch.object(config, "ARCHIVE_DB", self.dir / "a.db" if archive else self.data / "none.db"):
                    self.index.write_bytes(body)
                    code, made, opened, said = self.main()
                    self.assertEqual((code, made, opened), (2, 0, 0), said)
                    self.assertIn("공개한 색인과 달라 열지 않습니다", said)
                    self.assertNotIn(str(self.dir), said)

    def test_windows_simulated_file_times(self):
        """Windows에서 경로와 손잡이가 서로 다른 ctime과 폭이 다른 파일 번호를 줄 때도 검증하고 연다."""
        self.index.write_bytes(self.published)
        original = os.fstat

        def by_handle(fd):
            st = original(fd)
            return mock.Mock(st_dev=st.st_dev + (1 << 32), st_ino=st.st_ino + (1 << 64), st_mode=st.st_mode, st_nlink=st.st_nlink,
                             st_size=st.st_size, st_mtime_ns=st.st_mtime_ns, st_ctime_ns=st.st_ctime_ns + 100)

        with mock.patch.object(config, "WINDOWS", True, create=True), mock.patch.object(os, "supports_dir_fd", set()), mock.patch.object(os, "fstat", by_handle):
            self.assertEqual(self.ensure(), download.OK, self.out.getvalue())
            with mock.patch.object(download, "_hash", side_effect=AssertionError("영수증을 쓰지 못했다")):
                self.assertEqual(self.ensure(), download.OK)
                app = self.app()
                self.assertEqual(app.legal.index_mark, app.legal.held_mark)
                self.assertEqual(app.legal.search("민3")["direct"]["article"], "제3조")

    def test_a_missing_archive_does_not_stop_a_good_index(self):
        self.index.write_bytes(self.published)
        with mock.patch.object(download, "fetch", side_effect=download.DownloadError("원본을 못 받았다")), mock.patch.dict(os.environ, OYER_NO_AUTO_DOWNLOAD=""):
            code, made, _, said = self.main("--with-archive")
        self.assertEqual((code, made), (0, 1), said)
        self.assertIn("원본을 못 받았다", said)

    def test_a_file_swapped_between_the_check_and_the_opening(self):
        body, real = self.other(), server.LegalDB
        self.index.write_bytes(self.published)

        def late(*a, **k):
            (self.dir / "new").write_bytes(body)
            os.replace(self.dir / "new", self.index)
            return real(*a, **k)
        with mock.patch.object(server, "LegalDB", late), contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(server.IndexRefused, "확인하는 사이에"):
            server.open_legal()
        self.index.unlink()                                                     # 없던 자리에 그사이 생긴 것도 열지 않는다
        with mock.patch.object(server, "LegalDB", late), self.assertRaisesRegex(server.IndexRefused, "확인하는 사이에"):
            server.open_legal()
        self.index.unlink()
        with self.assertRaisesRegex(server.IndexMissing, "색인이 없다"):
            server.open_legal()

    def reload(self, app):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            app.reload_if_swapped()
        return app.legal.meta["built_at"], said.getvalue()

    @unittest.skipUnless(os.name == "posix", "열어 둔 파일을 바꿀 수 있는 곳")
    def test_a_running_server_refuses_another_index_in_the_published_place(self):
        body = self.other()
        self.index.write_bytes(self.published)
        app = self.app()
        first, built = app.legal, app.legal.meta["built_at"]
        self.swap(body)
        now, said = self.reload(app)
        self.assertEqual((now, app.legal is first), (built, True))
        self.assertIn("공개한 색인과 달라 열지 않습니다", said)
        self.assertEqual(app.legal.search("민3")["direct"]["article"], "제3조")       # 전에 확인한 파일을 계속 읽는다
        with mock.patch.object(download, "_hash", side_effect=AssertionError("거절한 파일을 요청마다 다시 읽었다")):
            self.assertEqual(self.reload(app), (built, ""))
        self.swap(self.published)                                               # 공개한 것이 돌아오면 그것을 새로 연다
        self.reload(app)
        self.assertEqual((app.legal is first, app.legal.meta["built_at"]), (False, built))

    @unittest.skipUnless(os.name == "posix", "열어 둔 파일을 바꿀 수 있는 곳")
    def test_an_open_index_edited_in_place_is_no_longer_read(self):
        """cp 로 덮어쓰면 열어 둔 바로 그 파일이 바뀐다. 옛 연결도 새 글을 읽게 되므로 답하지 않는다."""
        body = self.other()
        self.index.write_bytes(self.published)
        app = self.app()
        was = self.index.stat()
        with open(self.index, "r+b") as f:
            f.write(body)
        os.utime(self.index, ns=(was.st_atime_ns, was.st_mtime_ns))
        for _ in range(2):
            with self.assertRaises(server.ApiError) as e, contextlib.redirect_stderr(io.StringIO()):
                app.reload_if_swapped()
            self.assertEqual(e.exception.status, 503)
        self.swap(self.published)
        self.reload(app)

    @unittest.skipUnless(os.name == "posix", "열어 둔 파일을 바꿀 수 있는 곳")
    def test_own_indexes_are_still_refreshed_while_running(self):
        body = self.other()
        for path in (config.local_index(), self.data / "mine.sqlite"):
            with self.subTest(path.name), mock.patch.object(config, "INDEX_DB", path):
                path.write_bytes(self.published)
                app = self.app()
                self.swap(body, path)
                self.assertEqual(self.reload(app), ("2027-01-02T00:00:00Z", ""))


@unittest.skipUnless(os.name == "posix", "열어 둔 파일을 바꿀 수 있는 곳")
class Tainted(Served):
    """켜진 서버에 /api/article 을 물어, 확인한 색인의 글만 나오는지 본문까지 본다. 제3조의 제목이 A 는 취소, B 는 변경, C 는 기타다."""

    def setUp(self):
        super().setUp()
        self.b, self.c = self.titled("변경"), self.titled("기타")
        self.index.write_bytes(self.published)
        self.live = self.app()
        srv = server.LawServer(self.live, port=0)
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.port = srv.server_address[1]
        for step in (thread.join, srv.server_close, srv.shutdown):              # 거꾸로 불린다
            self.addCleanup(step)
        self.said = io.StringIO()                                               # 서버 스레드가 하는 말
        self.enterContext(contextlib.redirect_stderr(self.said))
        self.assertEqual(self.ask(), (200, "취소"))

    def titled(self, title: str) -> bytes:
        spot = self.dir / "titled.sqlite"
        spot.write_bytes(self.published)
        with contextlib.closing(sqlite3.connect(spot)) as con, con:
            self.assertGreater(con.execute("UPDATE articles SET title=? WHERE title='취소'", (title,)).rowcount, 0)
        body = spot.read_bytes()
        self.assertEqual(len(body), len(self.published))
        return body

    def ask(self):
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            con.request("GET", "/api/article?" + urllib.parse.urlencode({"law": "민법", "sort": 300}))
            r = con.getresponse()
            got = json.loads(r.read())
            return r.status, got["title"] if r.status == 200 else None
        finally:
            con.close()

    def edit(self, body, path=None):
        """같은 파일에 같은 길이로 덮어쓰고 고친 때를 되돌린다."""
        path = path or self.index
        was = path.stat()
        with open(path, "r+b") as f:
            f.write(body)
        os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns), (was.st_ino, was.st_mtime_ns))

    def away(self):
        os.rename(self.index, self.dir / "moved")

    def restore(self):
        old = self.live.legal
        self.swap(self.published)
        self.assertEqual([self.ask(), self.ask()], [(200, "취소")] * 2)
        self.assertIsNot(self.live.legal, old)

    def test_an_edited_index_stays_shut_until_a_verified_one_is_opened(self):
        """A 로 켜고, 같은 파일을 B 로 덮고, 그 자리를 C 로 바꾸거나 비운다. A 를 새로 열 때까지 내내 503 이다."""
        steps = {"다른 색인으로 교체": lambda: self.swap(self.c), "옮겨서 비움": self.away, "지움": lambda: self.index.unlink(), "깨진 파일": lambda: self.swap(b"x"),
                 "한 번 더 고침": lambda: self.edit(self.c)}
        for name, step in steps.items():
            with self.subTest(name):
                self.edit(self.b)
                self.assertEqual([self.ask(), self.ask()], [(503, None)] * 2)
                step()
                self.assertEqual([self.ask(), self.ask()], [(503, None)] * 2)
                self.restore()
        self.edit(self.b)
        self.assertEqual(self.ask(), (503, None))
        for name in ("다른 색인으로 교체", "옮겨서 비움", "다른 색인으로 교체", "한 번 더 고침", "지움"):          # 이어서 일어나도 풀리지 않는다
            steps[name]()
            self.assertEqual((name, self.ask()), (name, (503, None)))
        self.restore()
        self.edit(self.b)
        self.away()
        self.assertEqual(self.ask(), (503, None))
        self.edit(self.published, self.dir / "moved")                            # 열어 둔 파일이 도로 A 가 되어도 그 연결은 다시 쓰지 않는다
        with mock.patch.object(download, "_hash", side_effect=AssertionError("버린 연결을 다시 읽었다")):
            self.assertEqual([self.ask(), self.ask()], [(503, None)] * 2)
        self.restore()

    def test_an_edit_hidden_by_a_later_swap_is_noticed(self):
        """고치고 나서 다음 물음이 오기 전에 그 자리까지 바뀌었다. 자리의 이름만 보아서는 알 수 없다."""
        for name, step in (("교체", lambda: self.swap(self.c)), ("비움", self.away)):
            with self.subTest(name):
                self.edit(self.b)
                step()
                self.assertEqual([self.ask(), self.ask()], [(503, None)] * 2)
                self.restore()
        self.away()
        self.assertEqual(self.ask(), (200, "취소"))
        self.edit(self.b, self.dir / "moved")                                    # 옮겨 간 곳에서 고쳐도 열어 둔 파일이다
        self.assertEqual(self.ask(), (503, None))

    def test_a_plain_swap_keeps_the_verified_file(self):
        for name, step in (("교체", lambda: self.swap(self.c)), ("비움", self.away)):
            with self.subTest(name):
                step()
                self.assertEqual(self.ask(), (200, "취소"))
                with mock.patch.object(download, "_hash", side_effect=AssertionError("요청마다 다시 읽었다")):
                    self.assertEqual(self.ask(), (200, "취소"))
                self.restore()


class Commands(unittest.TestCase):
    """손으로 부르는 명령과 서버가 같은 판단을 한다. 말한 글에는 경로가 없다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name) / "app"
        shutil.copytree(ROOT, self.app, ignore=shutil.ignore_patterns("data", "__pycache__", "tests", ".git", "docs"))
        (self.app / "data").mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("OYER_")}
        self.env.update(PYTHONUTF8="1", OYER_NO_AUTO_DOWNLOAD="1")

    def run_it(self, *args, **env):
        r = subprocess.run([sys.executable, "-B", *args], cwd=self.app, env={**self.env, **env}, capture_output=True, encoding="utf-8", timeout=60)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn(str(self.app), r.stdout + r.stderr)
        return r.returncode, r.stdout + r.stderr

    def test_a_broken_index(self):
        (self.app / "data" / "law_search.sqlite").write_bytes(b"x")
        self.assertEqual(self.run_it("download.py", "--auto")[0], download.DAMAGED)
        code, said = self.run_it("server.py", "--port", "0", "--max-seconds", "1")
        self.assertEqual(code, 2)
        self.assertIn("자료 파일이 공개한 것과 달라", said)
        self.assertEqual(self.run_it("download.py", "--trust")[0], download.FAILED)      # 색인은 적어 주지 않는다
        self.assertEqual(self.run_it("download.py", "--auto")[0], download.DAMAGED)

    def built(self, *args) -> None:
        make_archive(self.app.parent / "a.db")
        self.assertEqual(self.run_it("build_index.py", "--archive", str(self.app.parent / "a.db"), *args)[0], 0)

    def test_an_index_made_here_never_takes_the_published_name(self):
        """원본만 가진 사람. 만든 색인은 제 이름으로 남고, 다시 켜도 그대로 쓰인다."""
        make_archive(self.app / "data" / "legal_archive.db")
        serve = ("server.py", "--port", "0", "--max-seconds", "1")
        for again in (False, True):
            code, said = self.run_it(*serve)
            self.assertEqual((code, "새로 만듭니다" in said), (0, not again), said)
            self.assertIn("이 컴퓨터에서 만든 색인(law_search.local.sqlite)", said)
        self.assertFalse((self.app / "data" / "law_search.sqlite").exists())
        self.assertEqual(self.run_it("build_index.py", "--out", "data/law_search.sqlite")[0], 2)
        self.assertEqual(self.run_it("tools/refresh_db.py", "--out", "data/law_search.sqlite")[0], 2)
        code, said = self.run_it("tools/refresh_db.py")
        previous = self.app / "data" / "law_search.local.sqlite.prev"
        if os.name == "nt":
            self.assertEqual((code, previous.exists()), (1, False), said)
            self.assertIn("macOS 와 Linux", said)
        else:
            self.assertEqual((code, previous.exists()), (0, True), said)
        self.assertFalse((self.app / "data" / "law_search.sqlite").exists())
        self.assertEqual(self.run_it(*serve)[0], 0)

    def test_an_own_index_needs_an_explicit_choice(self):
        """공개한 자리에 둔 것은 멀쩡한 색인이라도 거절하고, --index 나 환경 변수로 알려 주면 쓴다."""
        self.built("--out", str(self.app / "data" / "mine.sqlite"))
        shutil.copyfile(self.app / "data" / "mine.sqlite", self.app / "data" / "law_search.sqlite")
        serve = ("server.py", "--port", "0", "--max-seconds", "1")
        self.assertEqual(self.run_it(*serve)[0], 2)
        self.assertEqual(self.run_it(*serve, "--index", "data/mine.sqlite")[0], 0)
        self.assertEqual(self.run_it(*serve, OYER_LEX_INDEX_DB=str(self.app / "data" / "mine.sqlite"))[0], 0)
        for same in ("data/law_search.sqlite", "data/../data/law_search.sqlite", str(self.app / "data" / "law_search.sqlite")):
            with self.subTest(same):                                             # 같은 자리를 달리 적어도 같은 규칙이다
                self.assertEqual(self.run_it(*serve, "--index", same)[0], 2)
                self.assertEqual(self.run_it(*serve, OYER_LEX_INDEX_DB=same)[0], 2)
        self.assertEqual(self.run_it(*serve, "--index", "data/none.sqlite")[0], 2)

    def test_a_published_index_wins_over_one_made_here(self):
        """둘 다 있으면 공개한 자리의 것을 본다. 그것이 깨졌으면 만든 것으로 슬쩍 넘어가지 않는다."""
        (self.app / "data" / "law_search.sqlite").write_bytes(b"x")
        make_archive(self.app.parent / "a.db")
        code, said = self.run_it("build_index.py", "--archive", str(self.app.parent / "a.db"))
        self.assertEqual(code, 0)
        self.assertIn("--index data/law_search.local.sqlite", said)
        self.assertEqual((self.app / "data" / "law_search.sqlite").read_bytes(), b"x")
        self.assertEqual(self.run_it("server.py", "--port", "0", "--max-seconds", "1")[0], 2)
        (self.app / "data" / "law_search.sqlite").unlink()
        self.assertEqual(self.run_it("server.py", "--port", "0", "--max-seconds", "1")[0], 0)

    def test_messages_people_paste_have_no_paths(self):
        self.assertEqual(self.run_it("server.py", "--port", "0", "--max-seconds", "1", "--no-download")[0], 2)
        same = str(self.app / "data" / "x.sqlite")
        for name in ("download.py", "server.py"):
            code, said = self.run_it(name, *(() if name == "download.py" else ("--port", "0", "--max-seconds", "1")), OYER_LEX_INDEX_DB=same, OYER_LEX_STUDY_DB=same)
            self.assertNotEqual(code, 0, name)
            self.assertIn("x.sqlite", said)
        code, said = self.run_it("build_index.py")
        self.assertNotEqual(code, 0)
        self.assertIn("legal_archive", said)


@unittest.skipUnless(HAVE_REAL and config.INDEX_DB.stat().st_size == download.INDEX.size and config.ARCHIVE_DB.stat().st_size == download.ARCHIVE.size, "공개한 색인과 원본이 없다")
class Real(unittest.TestCase):
    def test_the_pins_are_those_of_the_published_files(self):
        self.assertTrue(download.matches(config.INDEX_DB, download.INDEX))
        self.assertTrue(download.matches(config.ARCHIVE_DB, download.ARCHIVE))


if __name__ == "__main__":
    unittest.main()
