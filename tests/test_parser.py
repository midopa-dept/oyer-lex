"""검색어 해석: 줄임말, 조문 번호, 사건번호, 낱말."""
import unittest

from tests import support  # noqa: F401
from legal_text import ALIASES, CORE_LAWS, LawNames, bigrams, fts_query, parse_query, squash

NAMES = LawNames.build(sorted({*CORE_LAWS, *ALIASES.values()}))


def p(text, default=None):
    return parse_query(text, NAMES, default)


class ArticleQuery(unittest.TestCase):
    def check(self, text, law, num, sub=None, para=None, item=None, default=None):
        with self.subTest(text):
            q = p(text, default)
            self.assertEqual((q.kind, q.law, q.num, q.sub, q.para, q.item), ("article", law, num, sub, para, item))

    def test_article_names(self):
        from legal_text import article_name
        self.assertEqual([article_name(*divmod(n, 100)) for n in (1, 100, 33503)], ["전문", "제1조", "제335조의3"])

    def test_shorthand(self):
        for t in ("민752", "민 752", "민법752", "민법 752", "민법 752조", "민법 제752조", "민법제752조", " 민752 ", "민법 제 752 조"):
            self.check(t, "민법", 752)

    def test_branch_number(self):
        for t in ("상335의3", "상 335의3", "상법 제335조의3", "상법 335조의 3", "상335-3", "상법 제335조의3조"):
            self.check(t, "상법", 335, 3)
        self.check("민752의2", "민법", 752, 2)

    def test_paragraph_and_item(self):
        self.check("민법 제107조 제1항", "민법", 107, para=1)
        self.check("민법 107조 2항", "민법", 107, para=2)
        self.check("민107②", "민법", 107, para=2)
        self.check("민107 ㉑", "민법", 107, para=21)
        self.check("민법 제840조 제6호", "민법", 840, item=6)
        self.check("상법 제335조의3 제1항 제2호", "상법", 335, 3, 1, 2)
        self.check("민법 제126조 단서", "민법", 126)

    def test_bare_number_uses_open_law(self):
        self.check("107", "민법", 107)
        self.check("제107조", "민법", 107)
        self.check("42", "상법", 42, default="상법")

    def test_every_required_alias(self):
        want = {"민": "민법", "민소": "민사소송법", "민집": "민사집행법", "상": "상법", "형": "형법", "형소": "형사소송법",
                "헌": "대한민국헌법", "헌재": "헌법재판소법", "행소": "행정소송법", "행절": "행정절차법", "행기": "행정기본법",
                "국배": "국가배상법", "부등": "부동산등기법", "주임": "주택임대차보호법", "상임": "상가건물 임대차보호법",
                "어음": "어음법", "수표": "수표법", "가소": "가사소송법", "채회": "채무자 회생 및 파산에 관한 법률", "공탁": "공탁법"}
        for short, law in want.items():
            self.check(f"{short}1", law, 1)

    def test_fullwidth_and_quotes(self):
        self.check("민１０７", "민법", 107)
        self.check("「민법」 제107조", "민법", 107)
        self.check("채무자회생및파산에관한법률 제1조", "채무자 회생 및 파산에 관한 법률", 1)


class CaseQuery(unittest.TestCase):
    def test_case_numbers(self):
        for t, want in {"2000다38718": "2000다38718", "94다18249": "94다18249", "2013헌다1": "2013헌다1", "2000 다 38718": "2000다38718",
                        "대법원 2000다38718 판결": "2000다38718", "대법원 2001. 5. 8. 선고 2000다38718": "2000다38718",
                        "2017다257067, 257074": "2017다257067", "4290민상1": None, "2016도1": "2016도1", "2010두1": "2010두1"}.items():
            with self.subTest(t):
                q = p(t)
                if want:
                    self.assertEqual((q.kind, q.case_no), ("case", want))
                else:
                    self.assertEqual(q.kind, "case")

    def test_article_is_not_a_case(self):
        self.assertEqual(p("민법 제10조").kind, "article")
        self.assertEqual(p("상335의3").kind, "article")


class KeywordQuery(unittest.TestCase):
    def test_words(self):
        self.assertEqual(p("소멸시효 중단").terms, ["소멸시효", "중단"])
        q = p("민법 취소")
        self.assertEqual((q.kind, q.law, q.terms), ("keyword", "민법", ["취소"]))
        self.assertEqual(p("상 계").terms, ["상계"])
        self.assertIsNone(p("상 계").law)

    def test_law_name_alone(self):
        for t in ("민법", "민", "주임법", "채무자회생법"):
            self.assertEqual(p(t).kind, "law", t)

    def test_edges(self):
        for t in ("", "   ", ",,", None):
            self.assertEqual(p(t).kind, "empty")
        self.assertEqual(p("민0").kind, "keyword")
        self.assertEqual(p("없는법 12조").kind, "keyword")
        for t in ('" OR 1=1 --', "'; DROP TABLE articles; --", "a* NEAR(b)", "(((", "💥", "ㄱㄴㄷ", "가" * 5000, "\x00\x01"):
            with self.subTest(t[:12]):
                q = p(t)
                self.assertIn(q.kind, ("keyword", "empty"))
                expr = fts_query(q.terms)
                if expr:
                    self.assertRegex(expr.replace(" AND ", ""), r'^["0-9a-z가-힣一-龥 *]+$')


class Tokens(unittest.TestCase):
    def test_two_letter_words_and_spacing(self):
        self.assertEqual(bigrams("법률행위의 취소"), bigrams("법률행위의취소"))
        self.assertIn("취소", bigrams("법률행위의 취소").split())
        self.assertNotIn("소그", bigrams("취소. 그러나").split())
        self.assertEqual(fts_query(["취소"]), '"취소"')
        self.assertEqual(fts_query(["소멸시효"], "title"), 'title : ("소멸 멸시 시효")')
        self.assertIsNone(fts_query(["", "!!"]))
        self.assertEqual(squash(" 손해-배상(기) "), "손해배상기")


if __name__ == "__main__":
    unittest.main()
