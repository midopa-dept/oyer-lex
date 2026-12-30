"""O/X 카드 두 가지 꼴. 실제 oyer_ox_v2.jsonl 로도 보려면 OYER_LEX_OXV2 에 그 파일을 준다(읽기만 한다)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from support import ServerCase, config, make_archive, TODAY
import build_index
from ox_cards import CREDIT, OxCards

PUBLIC = [
    {"format": "ox", "id": "s1", "source_type": "statute", "law_name": "민법", "article": "제3조", "gold": "X",
     "statement": "취소할 수 없다.", "original_sentence": "취소할 수 있다.", "law_as_of": "2026-12-29", "license": "CC-BY-4.0"},
    {"format": "ox", "id": "s2", "source_type": "statute", "law_name": "헌법", "article": "제10조의2", "gold": "O",
     "statement": "가\u2028나", "original_sentence": "가\u2028나", "law_as_of": "2026-12-29", "license": "CC-BY-4.0"},
    {"format": "ox", "id": "p1", "source_type": "precedent", "court": "대법원", "case_no": "2001다10", "decided_on": "2001-05-01",
     "article": None, "law_name": "민법", "gold": "O", "statement": "엄격하게 본다.", "original_sentence": "엄격하게 본다.",
     "law_as_of": "2001-05-01", "license": "CC-BY-4.0"},
]
PRIVATE = {"kind": "ox", "card_id": "c1", "front": "문장", "answer": "O", "back": "O. 풀이", "article": "제3조"}
BAD = ["{broken", "[]", "null", json.dumps({**PUBLIC[0], "gold": "?"}), json.dumps({**PUBLIC[0], "article": None}),
       json.dumps({**PUBLIC[2], "court": None})]


def write(path: Path, rows) -> Path:
    path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in rows), "utf-8")
    return path


class Formats(unittest.TestCase):
    def test_both_formats_in_one_file(self):
        with tempfile.TemporaryDirectory(prefix="oyer-lex-") as t:
            ox = OxCards(write(Path(t) / "c.jsonl", [*PUBLIC, PRIVATE, *BAD]))
            self.assertEqual(ox.count(), 4)
            got = ox.for_article("민법", 300)
            self.assertEqual([c["id"] for c in got], ["s1", "c1"])
            self.assertEqual((got[0]["front"], got[0]["answer"], got[0]["back"], got[0]["credit"]),
                             ("취소할 수 없다.", "X", "X. 취소할 수 있다.", CREDIT))
            self.assertNotIn("credit", got[1])
            self.assertEqual(ox.for_article("대한민국헌법", 1002)[0]["id"], "s2")
            self.assertEqual(ox.for_decision("대법원", "2001다10", "2001-05-01")[0]["id"], "p1")
            self.assertEqual(ox.for_article("상법", 300), [])

    def test_default_path_is_inside_data(self):
        if not os.environ.get("OYER_LEX_CARDS"):
            self.assertEqual(config.CARDS_JSONL, config.DATA_DIR / "cards.jsonl")


class Served(ServerCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.archive, self.index = d / "a.db", d / "ix.sqlite"
        make_archive(self.archive)
        build_index.build(self.archive, self.index, TODAY, say=lambda *_: None)
        super().setUp()
        self.app.ox = OxCards(write(d / "c.jsonl", PUBLIC))

    def test_article_and_decision_carry_cards(self):
        self.assertEqual([c["id"] for c in self.get("/api/article", law="민법", sort=300).json["ox"]], ["s1"])
        d = self.get("/api/decision", court="대법원", no="2001다10", date="2001-05-01").json
        self.assertEqual([c["id"] for c in d["ox"]], ["p1"])


@unittest.skipUnless(os.environ.get("OYER_LEX_OXV2"), "OYER_LEX_OXV2 를 주지 않았다")
class RealDeck(unittest.TestCase):
    def test_every_item_is_loaded(self):
        path = Path(os.environ["OYER_LEX_OXV2"])
        before = path.stat().st_mtime_ns
        rows = [json.loads(x) for x in path.read_text("utf-8").split("\n") if x]
        ox = OxCards(path)
        self.assertEqual((len(rows), ox.count()), (2280, 2280))
        kinds = {t: sum(r["source_type"] == t for r in rows) for t in ("statute", "precedent")}
        self.assertEqual((sum(map(len, ox._articles.values())), sum(map(len, ox._decisions.values()))),
                         (kinds["statute"], kinds["precedent"]))
        self.assertEqual({r["license"] for r in rows}, {"CC-BY-4.0"})
        self.assertEqual(path.stat().st_mtime_ns, before)


if __name__ == "__main__":
    unittest.main()
