"""Check the language link, the manifesto quote and file bytes, and release links in both languages."""
import hashlib
import re
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

from support import ROOT

PAGES = (
    ("README.md", "[English](README.en.md)", "관련 저장소", "참고 및 한계",
     "> **법전과 판례에 월세를 금한다.**<br>\n> 법은 읽을 수 있을 때 비로소 법이다. [선언문 전문 →](MANIFESTO.md)\n",
     "MANIFESTO.md", 3442, "dc47c26a7f89d967e041b9d37b86c08883cf5e1b8afd54f155053a682b19bf04"),
    ("README.en.md", "[한국어](README.md)", "Related Repositories", "Notes and Limitations",
     "> **Rent on Public Law Is Prohibited.**<br>\n> Law is law only when it can be read. [Read the manifesto →](MANIFESTO.en.md)\n",
     "MANIFESTO.en.md", 3074, "cf46f15fc97d9cdc89ba10f1b714abffc47008411f0eec7f46200e696c601fb7"),
)
URLS = ("https://github.com/midopa-dept/oyer-lex", "https://github.com/midopa-dept/oyer-harness",
        "https://github.com/midopa-dept/oyer-bench", "https://huggingface.co/midopa-dept")


class Readme(unittest.TestCase):
    def test_hero_quote_and_verbatim_manifesto(self):
        for name, language, _, _, quote, manifesto, size, digest in PAGES:
            with self.subTest(name):
                text = (ROOT / name).read_bytes().decode("utf-8")
                hero, body = re.split(r"\n(?=## )", text, maxsplit=1)
                self.assertRegex(hero + "\n", "^" + re.escape(language + "\n\n# oyer-lex\n\n") + r"[^\n]+[^다]?\.\n\n" + re.escape(quote) + r"\n?$")
                self.assertEqual(text.count(quote), 1)
                self.assertEqual(re.findall(r"(?m)^# (.+)$", re.sub(r"(?ms)^```.*?^```$", "", text)), ["oyer-lex"])
                raw = (ROOT / manifesto).read_bytes()
                self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()), (size, digest))
                title = quote.split("**")[1]
                self.assertTrue(raw.decode("utf-8").startswith(f"# {title}\n"))
                for word in ("start-mac.command", "start-windows.bat", "law_search.sqlite", "legal_archive.db",
                             "oyer init", "legalize-kr", "DATA_LICENSE.md", "AGPL-3.0"):
                    self.assertIn(word, body)
        # Windows checkouts must not turn the pinned bytes into CRLF.
        self.assertIn("MANIFESTO*.md text eol=lf", (ROOT / ".gitattributes").read_text("utf-8").splitlines())

    def test_first_five_minutes(self):
        """코딩을 모르는 사람이 보는 첫 화면: 세 걸음, 되었을 때의 화면, 막혔을 때. 개발자의 말은 그 아래에만 있다."""
        for (name, *_), stuck in zip(PAGES, ("막혔을 때", "If you get stuck")):
            with self.subTest(name):
                text = (ROOT / name).read_text("utf-8")
                self.assertEqual(len(re.findall(r"(?m)^---$", text)), 1)
                first, later = text.split("\n---\n")
                heads = re.findall(r"(?m)^## (.+)$", first)
                self.assertEqual((len(heads), heads[-1]), (3, stuck))
                steps = first.split(f"## {heads[0]}\n")[1].split("\n## ")[0]
                self.assertEqual(re.findall(r"(?m)^(\d)\. \*\*", steps), ["1", "2", "3"])
                for word in ("python.org", "Download ZIP", "start-mac.command", "start-windows.bat", "704 MB", "Add python.exe to PATH"):
                    self.assertIn(word, steps)
                self.assertIn("](docs/screenshot.png)", first.split(f"## {heads[1]}\n")[1].split("\n## ")[0])
                self.assertLess(len(first.splitlines()), 45)
                self.assertNotRegex(first, r"(?i)35B|GGUF|MCP|harness|schema|sqlite|build_index|SHA-256|server\.py|python3|환경 변수|environment variable|```|벤치|benchmark|pip")
                for word in ("download.py", "--with-archive", "OYER_NO_AUTO_DOWNLOAD", "schema 7", "build_index.py", "--no-download"):
                    self.assertIn(word, later)

    def test_the_first_page_matches_what_happens(self):
        """설치 화면, 검은 창의 글, 경고를 넘기기 전에 할 일, 이슈에 올리기 전에 지울 것."""
        import download                                         # 검은 창에 실제로 찍히는 말
        code = Path(download.__file__).read_text("utf-8")
        want = {"README.md": ("칸이 보이면 꼭 체크", "Enter를 누르면", "이 GitHub 페이지에서 받았는지 먼저 확인", "사용자 이름, 폴더 위치, 컴퓨터 주소가 보이면 지우고"),
                "README.en.md": ("if the first screen of the installer shows it", "press Enter to open the article", "First make sure you downloaded it from this GitHub page", "remove your user name, folder locations and computer addresses")}
        for name, words in want.items():
            with self.subTest(name):
                first = (ROOT / name).read_text("utf-8").split("\n---\n")[0]
                for word in (*words, "자료 파일이 공개한 것과 달라"):
                    self.assertIn(word, first)
                for word in ("받는 중 / Downloading", "받았습니다. / Done"):
                    self.assertIn(word, first)
                    self.assertIn(word, code)
        self.assertIn("자료 파일이 공개한 것과 달라", code)

    def test_what_is_said_below_the_line(self):
        """선언문은 라이선스가 아니라는 말, 결론 이름표의 성격, 표의 기준일, 새 옵션."""
        import constitutional
        self.assertEqual(constitutional.AS_OF, "2026-12-31")
        for name, words in {"README.md": ("라이선스가 아닙니다", "LICENSE를 따릅니다", "주문을 규칙으로 읽어 붙인 이름표", "2026년 12월 31일까지의 자료로 만든 표", "저절로 들어오지 않고", "실제로 바뀔 때만"),
                            "README.en.md": ("It is not a license, and LICENSE governs", "a label read from the order by fixed rules", "records up to 31 December 2026", "not added automatically", "only when the text of that article really changes")}.items():
            with self.subTest(name):
                later = (ROOT / name).read_text("utf-8").split("\n---\n")[1]
                for word in (*words, "--trust", ".verified", "`start-windows.bat`", "https://huggingface.co/datasets/midopa-dept/oyer-bench"):
                    self.assertIn(word, later)
                self.assertNotIn("모두 공개 원문에서 자른 그대로", later)

    def test_no_double_tilde(self):
        for name, *_ in PAGES:
            self.assertNotIn("~", re.sub(r"(?ms)^```.*?^```$|`[^`]*`", "", (ROOT / name).read_text("utf-8")))

    def test_related_repositories(self):
        for name, _, related, notes, *_ in PAGES:
            with self.subTest(name):
                text = (ROOT / name).read_text(encoding="utf-8")
                section = text.split(f"\n## {related}\n")[1].split("\n## ")[0]
                rows = [row for row in section.splitlines() if row.startswith("| ")]
                for url in URLS:
                    self.assertTrue(any(f"]({url})" in row for row in rows), url)
                for db in ("legal_archive.public-clean.db", "law_search.sqlite", "legal_search_20270101-c.db"):
                    self.assertIn(db, section)
                self.assertEqual(re.findall(r"^## (.+)$", text, re.M)[-1], notes)

    def test_local_links_and_images(self):
        for name, *_ in PAGES:
            page = ROOT / name
            for link in re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8")):
                with self.subTest(page=name, link=link):
                    url = urlsplit(link)
                    if url.scheme in ("https", "http"):
                        continue
                    target = ROOT / unquote(url.path) if url.path else page
                    self.assertTrue(target.is_file(), link)
                    if url.fragment:
                        headings = re.findall(r"^#{1,6} (.+)$", target.read_text(encoding="utf-8"), re.M)
                        anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                        self.assertIn(unquote(url.fragment), anchors)


if __name__ == "__main__":
    unittest.main()
