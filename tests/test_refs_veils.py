"""참조 조문 찾기와 가림막 어구 찾기."""
import unittest

from tests import support  # noqa: F401
from legal_text import ALIASES, CORE_LAWS, LawNames, find_cases, find_refs, find_veils, split_article

NAMES = LawNames.build(sorted({*CORE_LAWS, *ALIASES.values()}))


def refs(text, law="민법", sort=50000, para=None):
    return [{**r, "text": text[r["s"]:r["e"]]} for r in find_refs(text, NAMES, law, sort, para)]


def veils(text):
    return [(text[v["s"]:v["e"]], v["kind"]) for v in find_veils(text)]


class Refs(unittest.TestCase):
    def test_same_law(self):
        r, = refs("제107조의 규정을 준용한다.")
        self.assertEqual((r["law"], r["sort"], r["text"]), ("민법", 10700, "제107조"))
        r, = refs("제839조의2 제3항의 기간")
        self.assertEqual((r["sort"], r["para"]), (83902, 3))

    def test_previous_article_and_paragraph(self):
        r, = refs("전조의 규정은", sort=10800)
        self.assertEqual((r["type"], r["n"]), ("prev", 1))
        r, = refs("전2조의 규정은", sort=10800)
        self.assertEqual(r["n"], 2)
        r, = refs("전항의 의사표시", sort=10700, para=2)
        self.assertEqual((r["type"], r["para"]), ("para", 1))
        r, = refs("전2항의 경우", sort=10700, para=3)
        self.assertEqual((r["para"], r["to_para"]), (1, 2))
        self.assertEqual(refs("전항의 의사표시", sort=10700, para=1), [])
        r, = refs("제1항의 경우에는", sort=10700, para=2)
        self.assertEqual((r["type"], r["sort"], r["para"]), ("para", 10700, 1))

    def test_not_a_reference(self):
        for t in ("보전조치를 한다", "안전조합의 규약", "전세권자는", "완전항변"):
            self.assertEqual(refs(t, sort=10800, para=2), [], t)

    def test_other_law(self):
        r, = refs("「민사집행법」 제248조에 따라", law="민사소송법")
        self.assertEqual((r["law"], r["sort"]), ("민사집행법", 24800))
        r, = refs("민법 제750조와", law="상법")
        self.assertEqual((r["law"], r["text"]), ("민법", "민법 제750조"))
        a, b = refs("「민법」 제750조 및 제751조", law="상법")
        self.assertEqual((a["law"], b["law"]), ("민법", "민법"))
        a, b = refs("「상법」 제1조와 같은 법 제2조", law="민법")
        self.assertEqual((b["law"], b["sort"]), ("상법", 200))

    def test_unknown_law_is_left_alone(self):
        self.assertEqual(refs("「없는 나라의 법률」 제3조에 따라"), [])

    def test_range(self):
        r, = refs("제643조 내지 제647조의 규정")
        self.assertEqual((r["sort"], r["to_sort"], r["text"]), (64300, 64700, "제643조 내지 제647조"))
        r, = refs("제10조부터 제12조까지의 규정")
        self.assertEqual((r["sort"], r["to_sort"], r["text"]), (1000, 1200, "제10조부터 제12조까지"))

    def test_old_law(self):
        r, = refs("구 민법(1990. 1. 13. 법률 제4199호로 개정되기 전의 것) 제1000조", law=None, sort=None)
        self.assertTrue(r["old"])

    def test_spans_never_leave_text(self):
        for t in ("제1조", "제1조 제2항 제3호, 제4조의5 및 전조", "같은 법 제3조", "법 제3조", "제0조", "제9999조의999"):
            for r in refs(t, para=2):
                self.assertTrue(0 <= r["s"] < r["e"] <= len(t))

    def test_cases(self):
        t = "대법원 2001. 5. 8. 선고 2000다38718 판결, 94누9900 참조"
        self.assertEqual([c["case_no"] for c in find_cases(t)], ["2000다38718", "94누9900"])
        self.assertEqual(t[find_cases(t)[0]["s"]:find_cases(t)[0]["e"]], "2000다38718")


class Veils(unittest.TestCase):
    def test_required_phrases(self):
        for text, want in {"그 의사를 표시하여야 한다.": "하여야 한다", "이를 취소할 수 있다.": "취소할 수 있다", "선의로 점유한 것으로 추정한다.": "추정한다",
                           "승낙한 것으로 본다.": "것으로 본다", "그 행위는 무효로 한다.": "무효로 한다", "그 등기에 소급하여 효력이 있다.": "소급하여",
                           "장래에 대하여 효력을 잃는다.": "장래에 대하여", "선의의 제삼자에게": "선의의", "악의의 수익자는": "악의의",
                           "안 날로부터 3년 내에": "3년", "행위를 한 날부터 10년을": "10년", "송달된 날부터 2주 이내에": "2주",
                           "제삼자에게 대항하지 못한다.": "대항하지 못한다", "과실이 없는 때에는 그러하지 아니하다.": "그러하지 아니하다",
                           "손해를 배상할 책임이 있다.": "책임이 있다", "2분의 1": "2분의 1"}.items():
            with self.subTest(text):
                self.assertIn(want, [v[0] for v in veils(text)])

    def test_numbers_that_are_not_periods(self):
        for t in ("제3조의 규정", "2020년 법률 제10호", "제2항 제3호"):
            self.assertNotIn("기간", [k for _, k in veils(t)], t)

    def test_sorted_and_disjoint(self):
        t = "선의이며 과실 없이 10년간 점유한 자는 소급하여 취소할 수 있다. 그러나 3년 내에 하여야 한다. 그러하지 아니하다."
        v = find_veils(t)
        self.assertGreater(len(v), 5)
        for a, b in zip(v, v[1:]):
            self.assertLessEqual(a["e"], b["s"])

    def test_most_of_the_sentence_stays(self):
        t = "취소권은 추인할 수 있는 날로부터 3년내에 법률행위를 한 날로부터 10년내에 행사하여야 한다."
        hidden = sum(v["e"] - v["s"] for v in find_veils(t))
        self.assertLess(hidden / len(t), 0.4)


class Split(unittest.TestCase):
    def test_paragraphs_items_tags(self):
        p = split_article("제107조", "진의 아닌 의사표시", "제107조(진의 아닌 의사표시) ①본문이다. <개정 2010.1.1>\n②둘째다.\n  1. 첫 호\n  가. 첫 목\n  2의2. 가지 호")
        self.assertEqual([(x["mark"], x["level"]) for x in p], [("①", 0), ("②", 0), ("1.", 1), ("가.", 2), ("2의2.", 1)])
        self.assertEqual(p[0]["text"], "본문이다.")
        self.assertEqual(p[0]["tags"], "<개정 2010.1.1>")

    def test_deleted_and_empty(self):
        self.assertIn("삭제", split_article("제2조", None, "제2조 삭제 <2001.1.1>")[0]["text"])
        self.assertEqual(split_article("제2조", None, "")[0]["text"], "")
        self.assertEqual(split_article("전문", None, "전문가에게 맡긴다.")[0]["text"], "전문가에게 맡긴다.")      # 번호 없는 짧은 법

    def test_table_kept_in_one_block(self):
        p = split_article("제3조", None, "제3조 표\n┌──┐\n│가│\n└──┘\n끝")
        self.assertEqual([bool(x.get("table")) for x in p], [False, True, False])


if __name__ == "__main__":
    unittest.main()
