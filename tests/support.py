"""시험 공용 도구. 내 기록 DB 는 언제나 임시 폴더에 만든다."""
from __future__ import annotations

import atexit
import contextlib
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["OYER_NO_AUTO_DOWNLOAD"] = "1"          # 시험이 띄우는 서버와 실행기가 인터넷에 가지 않는다

import build_index  # noqa: E402
import config  # noqa: E402
from legal_db import LegalDB  # noqa: E402
from ox_cards import OxCards  # noqa: E402
from server import App, LawServer  # noqa: E402
from study_db import StudyDB  # noqa: E402

HAVE_REAL = config.ARCHIVE_DB.exists() and config.INDEX_DB.exists()
needs_real = unittest.skipUnless(HAVE_REAL, "원본 DB 나 검색 색인이 없다")
def has_prec() -> bool:
    """원본에 hf/prec 판례가 들었는지. 공개용 원본(public-clean)에는 없다."""
    with contextlib.closing(sqlite3.connect(config.db_uri(config.ARCHIVE_DB, "mode=ro&immutable=1"), uri=True)) as con:
        return con.execute("SELECT 1 FROM sources WHERE code='hf/prec'").fetchone() is not None


JSON_HEAD = {"Content-Type": "application/json", "X-Requested-With": "oyer-lex"}
_full: tempfile.TemporaryDirectory | None = None


def full_index() -> Path:
    """원본을 전부 넣은 색인(--no-public-clean)을 임시 폴더에 한 번만 만든다. 끝나면 폴더째 사라진다."""
    global _full
    if _full is None:
        _full = tempfile.TemporaryDirectory(prefix="oyer-lex-full-")
        atexit.register(_full.cleanup)
        build_index.build(config.ARCHIVE_DB, Path(_full.name) / "ix.sqlite", config.today_kst(),
                          say=lambda *_: None, public_clean=False)
    return Path(_full.name) / "ix.sqlite"
TODAY = "2026-12-29"

ARCHIVE_SCHEMA = """
CREATE TABLE sources(source_id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE raw_documents(raw_id INTEGER PRIMARY KEY, source_id INTEGER, raw_sha256 TEXT);
CREATE TABLE statutes(statute_id INTEGER PRIMARY KEY, name TEXT UNIQUE, kind TEXT, repealed_on TEXT);
CREATE TABLE statute_names(alias_key TEXT PRIMARY KEY, statute_id INTEGER);
CREATE TABLE statute_versions(statute_id INTEGER, article TEXT, sort INTEGER, title TEXT, body TEXT,
  law_no TEXT, revision_kind TEXT, effective_from TEXT, effective_to TEXT);
CREATE TABLE decisions(decision_id INTEGER PRIMARY KEY, court TEXT, case_no TEXT, case_name TEXT, decision_date TEXT,
  decision_type TEXT, panel TEXT, is_en_banc INTEGER, disposition TEXT, in_gazette INTEGER, issues TEXT, holdings TEXT,
  body TEXT, source_url TEXT, raw_sha256 TEXT, gazette_ref TEXT);
CREATE TABLE decision_case_nos(case_no TEXT, decision_id INTEGER);
CREATE TABLE issue_units(issue_id INTEGER PRIMARY KEY, decision_id INTEGER, item_no INTEGER, question TEXT, holding TEXT,
  opinion_type TEXT, aligned INTEGER);
CREATE TABLE issue_articles(issue_id INTEGER, statute_id INTEGER, article TEXT, old_law_before TEXT);
CREATE TABLE citation_edges(src_id INTEGER, dst_case_no TEXT, edge_type TEXT, scope_note TEXT);
CREATE TABLE citation_contexts(src_id INTEGER, dst_case_no TEXT, start INTEGER, stop INTEGER, proposition TEXT, opinion_type TEXT);
CREATE TABLE decision_opinions(decision_id INTEGER, ord INTEGER, opinion_type TEXT, about TEXT, authors TEXT, label_raw TEXT,
  start INTEGER, stop INTEGER, is_law INTEGER);
"""
EVIL = "<img src=x onerror=alert(1)><script>alert(2)</script>"
RULE = "취소의 의사표시가 상대방에게 도달하면 그 법률행위는 처음부터 무효로 보아야 하고, 이미 이행한 것은 서로 돌려주어야 한다"
FULL_BODY = f"""# 2003다20, 2003다21
출처: https://www.law.go.kr/y
【판시사항】
[1] 취소의 효과가 소급하는지 여부(적극) {EVIL}
【판결요지】
[1] [다수의견] {RULE}.
[반대의견] 취소한 때부터만 효력을 잃는다고 볼 수 없는 특별한 근거는 어디에도 적혀 있지 않으므로 다수의견에 찬성할 수 없다.
【주 문】
원심판결을 파기한다.【이 유】
1. 상고이유 제1점
가. 원심은 이 사건 매매가 취소되지 않았다고 판단하였다.
나. 그러나 민법 제3조 제1항에 따르면 {RULE}(대법원 2001. 5. 1. 선고 2001다10 판결 등 참조). {EVIL}
다. 그런데도 원심은 취소의 효과에 관한 법리를 오해하여 판결에 영향을 미친 잘못이 있다.
2. 결론
그러므로 원심판결을 파기한다. 이 판결에는 반대의견이 있다.
3. 대법관 갑, 대법관 을의 반대의견
취소한 때부터만 효력을 잃는다고 볼 수 없는 특별한 근거는 어디에도 적혀 있지 않으므로 다수의견에 찬성할 수 없다.
"""


def make_archive(path: Path) -> None:
    """원본과 같은 꼴의 작은 DB. 글은 모두 지어낸 것이다."""
    db = sqlite3.connect(path)
    db.executescript(ARCHIVE_SCHEMA)
    many = db.executemany
    many("INSERT INTO sources VALUES(?,?)", [(1, "law.go.kr"), (2, "hf/prec")])
    many("INSERT INTO raw_documents VALUES(?,?,?)", [(1, 1, "s1"), (2, 2, "s-hf")])
    many("INSERT INTO statutes VALUES(?,?,?,?)",
         [(1, "민법", "법률", None), (2, "민사소송법", "법률", None), (3, "폐지된 법", "법률", "2010-01-01")])
    many("INSERT INTO statute_names VALUES(?,?)", [("민법전", 1)])
    many("INSERT INTO statute_versions VALUES(?,?,?,?,?,?,?,?,?)", [
        (1, "제1조", 100, "법원", "제1조(법원) 옛 글이다.", "1", "제정", "1960-01-01", "2020-01-01"),
        (1, "제1조", 100, "법원", "제1조(법원) 지금 글이다.", "2", "일부개정", "2020-01-01", "2027-03-01"),
        (1, "제1조", 100, "법원", "제1조(법원) 앞으로 바뀔 글이다.", "3", "일부개정", "2027-03-01", None),
        (1, "제2조", 200, None, "제2조 삭제 <2001.1.1>", "2", "일부개정", "2001-01-01", None),
        (1, "제3조", 300, "취소", f"제3조(취소) ①전조의 행위는 취소할 수 있다.\n②전항의 취소는 3년 내에 하여야 한다. {EVIL}",
         "2", "일부개정", "2001-01-01", None),
        (1, "제4조", 400, "앞날", "제4조(앞날) 새로 생길 조문이다.", "3", "일부개정", "2027-03-01", None),
        (2, "제1조", 100, "이상", "제1조(이상) 소송은 공정하게 한다.", "1", "제정", "2002-07-01", None)])
    many("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)", [
        (11, "대법원", "2001다10", "손해배상", "2001-05-01", "판결", "소부", 0, "기각", 0, "취소의 요건", "취소는 엄격하게 본다.",
         f"【주 문】\n상고를 기각한다. {EVIL}\n【이 유】\n민법 제3조 제1항과 2003다20 판결을 본다.", "https://www.law.go.kr/x", "s1"),
        (12, "대법원", "2003다20, 2003다21", "소유권이전등기", "2003-05-01", "판결", "전원합의체", 1, "파기환송", 1, "취소의 효과", "소급한다.",
         FULL_BODY, "https://www.law.go.kr/y", "s1"),
        (13, "대법원", "2005다30", "대여금", "2005-05-01", "판결", "소부", 0, "기각", 0, "취소와 해제", None,
         "【이 유】\n사본이다.", "https://www.law.go.kr/z", "s-hf"),
        (14, "헌법재판소", "2004헌마5", "위헌확인", "2004-05-01", "결정", "전원재판부", 0, "기각", 0, "평등", "취소라는 말은 요지에만 있다.",
         "【이 유】\n결정이다.", "https://www.law.go.kr/w", "s1")])
    many("INSERT INTO decision_case_nos VALUES(?,?)",
         [("2001다10", 11), ("2003다20", 12), ("2003다21", 12), ("2005다30", 13), ("2004헌마5", 14)])
    many("INSERT INTO issue_units VALUES(?,?,?,?,?,?,?)", [
        (1, 11, 1, "취소의 요건", "취소는 엄격하게 본다.", "법정의견", 1), (2, 11, 2, "절차", "절차는 다르다.", "법정의견", 1),
        (3, 12, 1, "취소의 효과", "소급한다.", "법정의견", 1), (4, 13, 1, "취소와 해제", None, "법정의견", 1)])
    many("INSERT INTO issue_articles VALUES(?,?,?,?)",
         [(1, 1, "제3조", None), (3, 1, "제3조", None), (4, 1, "제3조", None), (2, 2, "제1조", None), (3, 2, "제1조", "구법")])
    many("INSERT INTO citation_edges VALUES(?,?,?,?)",
         [(12, "2001다10", "cites", None), (14, "2001다10", "cites", None), (12, "2001다10", "overrules", "이 판결과 어긋나는 범위에서 폐기")])
    db.execute("UPDATE decisions SET gazette_ref='공2003상, 100' WHERE decision_id=12")
    turn = FULL_BODY.index("3. 대법관 갑")
    many("INSERT INTO decision_opinions VALUES(?,?,?,?,?,?,?,?,?)",
         [(12, 0, "다수의견", None, None, None, FULL_BODY.index("1. 상고이유"), turn, 1),
          (12, 1, "반대의견", None, "대법관 갑, 대법관 을", "반대의견", turn, len(FULL_BODY), 0)])
    many("INSERT INTO citation_contexts VALUES(?,?,?,?,?,?)",
         [(12, "2001다10", 9, 10, f"반대쪽에서 끌어 쓴 문장 {EVIL}", "반대의견"), (12, "2001다10", 20, 30, f"{RULE} {EVIL}", "다수의견")])
    db.commit()
    db.close()


def free_archive(db: LegalDB) -> None:
    """윈도우는 열린 파일을 옮기거나 바꾸지 못한다. 쉬고 있는 원본 연결을 닫는다. 다음에 읽을 때 저절로 다시 연다."""
    if db._ar:
        db._ar.close()


class Reply:
    def __init__(self, res: http.client.HTTPResponse):
        self.status, self.headers, self.body = res.status, res.headers, res.read()

    @property
    def json(self) -> dict:
        return json.loads(self.body)


class ServerCase(unittest.TestCase):
    """시험마다 127.0.0.1 의 빈 포트에 서버를 띄우고 끝나면 닫는다."""
    index: Path | None = None
    archive: Path | None = None
    legal_today = staticmethod(config.today_kst)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="oyer-lex-")
        self.day = [date(2026, 12, 29)]
        study = StudyDB(Path(self._tmp.name) / "study.sqlite", today=lambda: self.day[0])
        self.app = App(LegalDB(self.index, self.archive, today=self.legal_today), study, OxCards())
        self.srv = LawServer(self.app, port=0, allow_hosts=("law.example.ts.net",))
        self.port = self.srv.server_address[1]
        self.host = f"127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02})
        self._thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._thread.join(5)
        self.app.close()
        self._tmp.cleanup()
        self.assertFalse(self._thread.is_alive())

    def call(self, method: str, path: str, body=None, headers=None, raw: bytes | None = None) -> Reply:
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
        try:
            con.request(method, path, data, headers if headers is not None else (JSON_HEAD if method not in ("GET", "HEAD") else {}))
            return Reply(con.getresponse())
        finally:
            con.close()

    def get(self, path: str, **params) -> Reply:
        return self.call("GET", f"{path}?{urlencode(params)}" if params else path)

    def ok(self, method: str, path: str, body=None) -> dict:
        r = self.call(method, path, body)
        self.assertEqual(r.status, 200, r.body.decode())
        return r.json
