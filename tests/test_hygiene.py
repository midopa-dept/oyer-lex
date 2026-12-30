"""공개 저장소에 개인 경로, 기기 이름, 사설망 주소, 자료 파일이 섞이지 않았는지 본다.

여기에는 꼴만 적는다. 실제 이름을 적으면 막으려는 것을 이 파일이 공개하게 된다. 특정한 이름까지 막으려면 한 줄에
정규식 하나씩 적은 파일을 저장소 밖에 두고 OYER_LEX_PRIVATE_WORDS 로 그 자리를 알려 준다.
"""
import ipaddress
import os
import re
import unittest
from pathlib import Path

from support import ROOT

SKIP = {".git", "data", "__pycache__"}
FILES = [p for p in ROOT.rglob("*") if p.is_file() and not SKIP & set(p.relative_to(ROOT).parts[:-1])]
SHAPES = {
    "홈 폴더": r"/(?:Users|home)/(?!<)[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\(?!<)[A-Za-z0-9._-]+",
    "연결한 디스크": r"/Volumes/(?!<)[A-Za-z0-9._-]+",
    "사설망 이름": r"\btail[0-9a-f]{4,}\b|(?<![\w.>-])(?!(?:[\w-]+\.example|other)\.ts\.net)[\w-]+(?:\.[\w-]+)*\.ts\.net\b",
    "비밀 열쇠": r"BEGIN [A-Z ]*PRIVATE KEY-|\bgh[opsu]_[A-Za-z0-9]{20}|\bgithub_pat_\w{20}|\bhf_[A-Za-z0-9]{20}|\bsk-[a-z]{3}-\w|\btskey-\w",
    "전자우편": r"\b[\w.+-]+@(?!example\.|users\.noreply\.|huggingface\.co\b)[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|kr|io|dev|me)\b",
    "작업 도구의 이름표": r"\bbot:[a-z]\w*",
}
BAD = {k: re.compile(v, re.I) for k, v in SHAPES.items()}
IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)")
SHARED = ipaddress.ip_network((100 << 24 | 64 << 16, 10))   # 사설망 프로그램이 기기에 주는 주소(RFC 6598)


def leaks(text: str, more=()) -> list[str]:
    """글에서 걸린 것의 종류. 걸린 글은 되풀이해 적지 않는다."""
    out = [k for k, bad in BAD.items() if bad.search(text)]
    for m in IPV4.finditer(text):
        try:
            if ipaddress.ip_address(m[0]) in SHARED:
                out.append("사설망 주소")
        except ValueError:
            pass
    return out + [f"따로 준 목록의 {i}번째" for i, bad in enumerate(more, 1) if bad.search(text)]


def private_words() -> list[re.Pattern]:
    path = os.environ.get("OYER_LEX_PRIVATE_WORDS")
    return [re.compile(x.strip(), re.I) for x in Path(path).read_text("utf-8").splitlines() if x.strip()] if path else []


class Hygiene(unittest.TestCase):
    def test_no_personal_names_or_addresses(self):
        more = private_words()
        for p in FILES:
            name = p.relative_to(ROOT).as_posix()
            self.assertEqual(leaks(p.read_bytes().decode("utf-8", "replace") + "\n" + name, more), [], name)

    def test_the_shapes_catch_made_up_examples(self):
        """지어낸 보기로 그물이 살아 있는지 본다. 이 파일도 검사를 받으므로 보기는 조각을 이어 만든다."""
        j = "".join
        for kind, text in (("홈 폴더", j(("/Us", "ers/someone/x"))), ("홈 폴더", j(("/ho", "me/someone/x"))), ("홈 폴더", j(("C:\\Us", "ers\\someone"))),
                           ("연결한 디스크", j(("/Vol", "umes/Disk/x"))), ("사설망 이름", j(("tail", "0a1b2c"))), ("사설망 이름", j(("https://box.tail", "0a1b2c.ts", ".net/"))),
                           ("사설망 이름", j(("my-box.ts", ".net"))), ("사설망 주소", j(("100.", "101.102.103"))), ("비밀 열쇠", j(("-----BEGIN OPENSSH PRIV", "ATE KEY-----"))),
                           ("비밀 열쇠", j(("gh", "p_", "a" * 36))), ("비밀 열쇠", j(("hf", "_", "a" * 34))), ("전자우편", j(("someone", "@", "mail.com"))), ("작업 도구의 이름표", j(("bo", "t:helper")))):
            with self.subTest(kind=kind):
                self.assertIn(kind, leaks(text))
        for fine in ("<your-host>.ts.net", "box.example.ts.net", "other.ts.net", "100.0.0.1", "100.128.0.1", "127.0.0.1:8796", "midopa-dept/oyer-lex", "/Users/<이름>/x", "1.2.3.4.5"):
            with self.subTest(fine=fine):
                self.assertEqual(leaks(fine), [])
        self.assertEqual(leaks("하나 둘", [re.compile("셋"), re.compile("둘")]), ["따로 준 목록의 2번째"])

    def test_this_file_holds_no_real_name(self):
        """그물에 실제 이름을 조각내어 적어 두지 않는다. 나란히 놓인 문자열이 붙어 이름이 되는 것까지 본다."""
        text = Path(__file__).read_text("utf-8")
        glued = re.sub(r"""["']\s*(?:r|f|rf)?["']""", "", "\n".join(x for x in text.splitlines() if "j((" not in x))
        self.assertEqual(leaks(glued, private_words()), [])

    def test_no_data_files_or_internal_documents(self):
        names = [p.relative_to(ROOT).as_posix() for p in FILES]
        for n in names:
            self.assertNotRegex(n, r"\.(sqlite|db|jsonl)(\.|$)|^(AUDIT|REPORT_(?!OYER_LEX))|^spec_|^cards/|\.DS_Store")

    def test_licenses_are_present(self):
        text = (ROOT / "LICENSE").read_text("utf-8")
        self.assertIn("GNU AFFERO GENERAL PUBLIC LICENSE", text)
        self.assertIn("Version 3, 19 November 2007", text)
        self.assertIn("Copyright (C) 2026 midopa-dept", (ROOT / "NOTICE").read_text("utf-8"))
        data = (ROOT / "DATA_LICENSE.md").read_text("utf-8")
        for want in ("제7조", "제4호", "open.law.go.kr", "legalize-kr/precedent-kr", "9495fbb325e9", "MIT License", "CC BY 4.0",
                     "hf/detc", "oyer_ox_v2", "openrail"):
            self.assertIn(want, data)

    def test_notice_credits_the_constitutional_court_collection(self):
        """CC BY 4.0 이 바라는 것: 만든 이, 원본 주소, 조건의 이름과 주소, 고친 것. 마치지 못한 검토를 알리는 말은 없다."""
        notice, data = (ROOT / "NOTICE").read_text("utf-8"), (ROOT / "DATA_LICENSE.md").read_text("utf-8")
        for want in ("hf/detc", "mosshoon/korean-constitutional-decisions", "https://huggingface.co/datasets/mosshoon/korean-constitutional-decisions",
                     "18db5e910df7d214d549a72d7b58505027afa0a8", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
            with self.subTest(want):
                self.assertIn(want, notice)
                self.assertIn(want, data)
        self.assertIn("고친 것", notice)
        self.assertIn("Changes", notice)
        for name in ("NOTICE", "DATA_LICENSE.md", "README.md", "README.en.md"):
            self.assertNotRegex((ROOT / name).read_text("utf-8"), r"법률 ?검토|확인 필요|legal review|TODO|TBD", name)

    def test_data_folder_is_ignored_by_git(self):
        self.assertIn("data/*", (ROOT / ".gitignore").read_text("utf-8").split())


if __name__ == "__main__":
    unittest.main()
