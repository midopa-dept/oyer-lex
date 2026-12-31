"""화면 파일을 글로 읽어 위험한 쓰기, 바깥 주소, 개인 정보가 없는지 본다."""
import re
import unittest

from support import ROOT, config
from server import STATIC

WEB = config.WEB_DIR
TEXTS = {p.name: p.read_text("utf-8") for p in WEB.iterdir() if p.suffix in (".html", ".js", ".css", ".svg", ".webmanifest")}
JS = {n: t for n, t in TEXTS.items() if n.endswith(".js")}
PY = {str(p.relative_to(ROOT)): p.read_text("utf-8") for p in ROOT.rglob("*.py")}


class Web(unittest.TestCase):
    def test_no_html_from_strings(self):
        bad = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|DOMParser|setHTML|srcdoc|\beval\(|new Function|setTimeout\(\s*[\"'`]")
        for name, t in JS.items():
            self.assertIsNone(bad.search(t), name)

    def test_no_inline_code_or_style(self):
        t = TEXTS["index.html"]
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)|\son\w+=|\sstyle=|javascript:|<style", t))

    def test_nothing_loads_from_outside(self):
        allowed = {"http://www.w3.org/2000/svg"}
        for name, t in TEXTS.items():
            urls = set(re.findall(r"https?://[\w./-]+", t)) - allowed
            self.assertEqual(urls, set(), name)
            self.assertNotRegex(t, r"@import|url\(\s*[\"']?(?:https?:)?//")

    def test_every_file_is_routed(self):
        self.assertEqual({p.name for p in WEB.iterdir() if not p.name.startswith(".")}, {n for n, _ in STATIC.values()})

    def test_viewport_and_zoom(self):
        m = re.search(r'name="viewport" content="([^"]+)"', TEXTS["index.html"])[1]
        self.assertIn("viewport-fit=cover", m)
        self.assertNotRegex(m, r"user-scalable=no|maximum-scale")
        self.assertIn("prefers-reduced-motion", TEXTS["app.css"])

    def test_no_streaks_or_points(self):
        for name, t in JS.items():
            self.assertIsNone(re.search(r"streak|연속 \d*일|포인트|레벨|뽑기|랭킹|confetti|Notification", t), name)

    def test_server_uses_only_standard_library(self):
        import sys
        own = {p.stem for p in [*ROOT.glob("*.py"), *ROOT.glob("tools/*.py"), *ROOT.glob("tests/*.py")]} | {"tests"}
        for name, t in PY.items():
            for m in re.finditer(r"^\s*(?:from|import)\s+([\w.]+)", t, re.M):
                top = m[1].split(".")[0]
                self.assertTrue(top in sys.stdlib_module_names or top in own, f"{name}: {top}")

    def test_sql_values_are_bound(self):
        """SQL 안의 f-string 은 물음표 개수, 비교 방향, 파일 주소에만 쓴다."""
        ok = {"op", "order", "path", "tmp", "','.join('?' * len(nos))", "MAX_NOTE:,"}
        for name in ("legal_db.py", "study_db.py", "build_index.py"):
            for m in re.finditer(r'f"((?:SELECT|INSERT|UPDATE|DELETE|AND|ON|WHERE|file:)[^"]*)"', PY[name]):
                for hole in re.findall(r"\{([^}]+)\}", m[1]):
                    self.assertIn(hole, ok, f"{name}: {m[0][:80]}")

    def test_new_case_screen_files_are_kept_offline(self):
        sw = TEXTS["sw.js"]
        files = set(re.findall(r'"(/[\w.-]*)"', sw.split("const KEEP")[0]))
        self.assertTrue({f"/{n}" for n in JS if n != "sw.js"} <= files)
        self.assertIn('"/api/cited-by"', sw)

    def test_long_issue_lines_do_not_widen_the_page(self):
        """격자 칸은 폭을 정하지 않으면 줄바꿈 없는 긴 쟁점만큼 넓어져 휴대폰에서 오른쪽이 잘린다."""
        self.assertIn(".card { display: grid; grid-template-columns: minmax(0, 1fr);", (WEB / "app.css").read_text("utf-8"))

    def test_emphasis_is_only_colour_and_line(self):
        """강조를 끄면 남는 꾸밈이 없고, 켜도 글자나 글꼴 크기를 바꾸지 않는다."""
        css = TEXTS["app.css"]
        for m in re.finditer(r"([^{}]*\.(?:key|sig(?:-\w+)?))\s*\{([^}]*)\}", css):
            self.assertRegex(m[1], r"\.lit-(?:key|sign)")
            self.assertNotRegex(m[2], r"font|content|display|margin")
        self.assertRegex(css, r"i\.zone \{ display: none")
        self.assertIn('data: { at: s, label: z.label }', JS["statute.js"])            # 이름표는 글자가 아니라 속성이다

    def test_late_answers_and_failed_saves(self):
        """닫은 시트는 늦은 답이 다시 열지 못하고, 읽던 자리는 서버가 받은 뒤에만 저장된 것으로 친다."""
        peek = JS["statute.js"].split("export async function peek")[1].split("\n}\n")[0]
        self.assertIn('sheetTurn = () => ($("sheet").open ? turn : 0)', JS["dom.js"])
        self.assertIn("late = () => sheetTurn() !== mine", peek)
        self.assertEqual(len(re.findall(r"await get\(", peek)), 3)
        self.assertGreaterEqual(peek.count("if (late()) return;"), 4)                 # 성공 셋과 실패 하나
        self.assertRegex(peek, r"catch \(e\) \{\s*if \(late\(\)\) return;")
        reader = JS["reader.js"]
        self.assertEqual(len(re.findall(r"\.saved = ", reader)), 1)
        self.assertRegex(reader, r'await send\(job\.method, "/api/reading", job\.body\);\s*job\.view\.saved = job\.key;')
        self.assertIn('addEventListener("online", sendPlaces)', reader)

    def test_no_personal_paths_or_secrets(self):
        # 이 파일 자신이 걸리지 않게 조각을 이어 쓴다
        bad = re.compile("/Us" r"ers/\w|/Vol" r"umes/\w|@gm" r"ail|gh" r"p_|sk-" r"ant|BEGIN [A-Z ]*PRIVATE " r"KEY|\bts" r"key-")
        for name, t in {**TEXTS, **PY}.items():
            self.assertIsNone(bad.search(t), name)


if __name__ == "__main__":
    unittest.main()
