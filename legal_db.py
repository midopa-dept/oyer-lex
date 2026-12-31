"""법령 색인과 원본 판례 DB 를 읽는다. 둘 다 읽기 전용으로만 연다."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import queue
import re
import sqlite3
import threading
import unicodedata
from array import array
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from dataclasses import replace
from itertools import combinations
from pathlib import Path

import case_card
import config
import constitutional
import legal_terms
import pair_swap
from build_index import SCHEMA_VERSION, fingerprint, open_archive, public_hashes, stat_mark
from case_text import (BRACKET_HEAD, LAW_OPINIONS, OPINION_HEAD, Outline, answer_veils, find_signals, find_zones, flat_cuts, head_label,
                       holding_units, match_keys, predicate_veils)
from legal_text import (CORE_LAWS, DELETED, LawNames, Query, article_name, find_cases, find_cues, find_items, find_refs, find_veils,
                        fts_query, mark_applies, para_number, parse_query, quoted_dates, split_article, squash, to_utf16, utf16_at)

# 이 조문을 부르는 조문 가운데 그날 시행 중인 판. 목록과 건수가 같은 조건을 쓴다: (법, 번호, 날, 날)
_CALLERS = ("FROM xrefs x JOIN articles a USING(rid) JOIN laws l ON l.law_id=a.law_id WHERE x.law_id=? AND x.sort=? "
            "AND a.effective_from<=? AND (a.effective_to IS NULL OR a.effective_to>?)")
_PROBE = {"articles": "SELECT 1 FROM articles_fts WHERE articles_fts MATCH ? LIMIT 1",
          "decisions": "SELECT 1 FROM decisions_fts WHERE decisions_fts MATCH ? LIMIT 1"}
CHIPS = [("민", "민법"), ("상", "상법"), ("민소", "민사소송법"), ("형", "형법"), ("형소", "형사소송법"),
         ("헌", "대한민국헌법"), ("행소", "행정소송법")]


class IndexMissing(RuntimeError):
    pass


class IndexRefused(IndexMissing):
    """공개한 색인의 자리에 공개한 것으로 확인되지 않은 파일이 있다."""


def same_text(a, b) -> bool:
    """두 판의 제목과 글이 같은지. 띄어쓰기와 '<개정 2026.9.8>' 같은 날짜 표시는 빼고 본다."""
    flat = lambda r: [re.sub(r"<[^<>]*\d{4}\.[^<>]*>|\s+", "", unicodedata.normalize("NFC", r[k] or "")) for k in ("title", "body")]  # noqa: E731
    return flat(a) == flat(b)


def real_changes(now, later: list) -> list:
    """앞으로 시행될 판 가운데 바로 앞의 판과 글이 달라지는 것만, 이른 것부터.

    법의 다른 조문만 고쳐도 국가법령정보센터는 그 시행일로 모든 조문을 다시 준다. 글이 그대로인 판은 바뀌는 것이 아니다.
    """
    out = []
    for r in later:
        if now is None or not same_text(now, r):
            out.append(r)
        now = r
    return out


class IndexSwapped(RuntimeError):
    """색인 파일이 새것으로 바뀌었다. 옛 것을 읽던 객체는 새 연결을 열지 않는다."""


def mark_of(st) -> tuple[int, int, int, int]:
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def index_mark(path: Path) -> tuple[int, int, int, int]:
    return mark_of(config.file_stat(path))


class _Pool:
    """요청 스레드마다 연결을 새로 열지 않도록 돌려 쓴다."""

    def __init__(self, opener):
        self._open, self._q = opener, queue.LifoQueue()

    @contextmanager
    def get(self):
        try:
            con = self._q.get_nowait()
        except queue.Empty:
            con = self._open()
        try:
            yield con
        finally:
            self._q.put(con)

    def close(self) -> None:
        while True:
            try:
                self._q.get_nowait().close()
            except queue.Empty:
                return


def _open_index(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(config.db_uri(path, "mode=ro"), uri=True, check_same_thread=False)
    try:
        con.execute("PRAGMA query_only=1")
        con.execute("PRAGMA cache_size=-32000")
    except BaseException:
        con.close()
        raise
    con.row_factory = sqlite3.Row
    return con


class LegalDB:
    def __init__(self, index: Path | None = None, archive: Path | None = None, today=config.today_kst, only: tuple | None = None):
        """only 를 주면 index_mark 가 그것과 같은 파일만 열고(확인한 바로 그 파일), held 로 붙들어 뒤에도 그대로인지 볼 수 있게 한다."""
        self.index_path, self.archive_path = Path(index or config.INDEX_DB), Path(archive or config.ARCHIVE_DB)
        self.today = today
        pair_swap.recover(self.index_path)              # 지난 갱신이 두 파일 사이에서 끊겼으면 먼저 맞춘다
        if not self.index_path.exists():
            raise IndexMissing(f"검색 색인이 없다: {self.index_path.name}. 먼저 build_index.py 를 돌린다.")
        self.index_mark = index_mark(self.index_path)
        if only is not None and self.index_mark != only:
            raise IndexRefused(f"확인하는 사이에 {self.index_path.name} 이 바뀌어 열지 않습니다. / {self.index_path.name} changed while it was being checked.")
        self.held = self.held_mark = None
        self.tainted = False                            # held 의 내용이 바뀐 것을 본 뒤로는 True
        self._ix = _Pool(self._open_same_index)
        self._ar_mark: tuple | None = None
        self._ar: _Pool | None = None
        self._public: tuple[tuple | None, set[str]] | None = None
        self._counts: tuple[str, dict] | None = None
        self._public_lock = threading.Lock()
        try:
            if only is not None:
                self.held = open(self.index_path, "rb")     # 이름이 없어지거나 다른 파일의 것이 되어도 이 파일을 본다
                self.held_mark = mark_of(os.fstat(self.held.fileno()))
                if self.held_mark != only:
                    raise IndexSwapped("색인이 새로 바뀌었다")
            self._load()
        except BaseException:
            self.close()                                # 열다 만 연결을 남기지 않는다
            raise

    def _load(self) -> None:
        with self._ix.get() as c:
            self.meta = dict(c.execute("SELECT k, v FROM meta").fetchall())
            if self.meta.get("schema") != SCHEMA_VERSION:
                raise IndexMissing("검색 색인이 옛 형식이다. 원본 DB 가 있으면 build_index.py 를 다시 돌리고, 없으면 새 law_search.sqlite 를 받는다.")
            self.laws = {r["name"]: dict(r) for r in c.execute("SELECT * FROM laws ORDER BY rank")}
            self._flat_names = {n: squash(n) for n in self.laws}
            self.names = LawNames.build(list(self.laws), c.execute("SELECT alias, name FROM law_alias").fetchall())
            self._rid_range = {r[0]: (r[1], r[2]) for r in c.execute(
                "SELECT law_id, min(rid), max(rid) FROM articles GROUP BY 1")}
            # 사건번호로 판례를 찾는 색인만 있어 거꾸로(판례 → 모든 사건번호) 묻는 것은 느리다. 번호가 여럿인 것만 외워 둔다.
            self._joined: dict[int, list[str]] = {}
            for rid, no in c.execute("SELECT rid, case_no FROM case_nos WHERE rid IN "
                                     "(SELECT n.rid FROM case_nos n JOIN decisions d USING(rid) WHERE n.case_no<>d.case_no)"):
                self._joined.setdefault(rid, []).append(no)
            # 원본의 decision_id 로 색인의 행을 찾는 표. 사건번호로 다시 찾으면 '2017도16593-1' 같은 것을 놓친다.
            self._rid_of = array("i", bytes(4 * (c.execute("SELECT coalesce(max(src_id),0) FROM decisions").fetchone()[0] + 1)))
            for src, rid in c.execute("SELECT src_id, rid FROM decisions"):
                self._rid_of[src] = rid
            # 판결 둘 이상이 함께 쓰는 사건번호. 번호만으로는 어느 판결인지 정해지지 않는다.
            self._twins: dict[str, list[dict]] = {}
            for x in c.execute("SELECT n.case_no no, d.rid, d.court, d.case_no, d.decided FROM case_nos n JOIN decisions d USING(rid) "
                               "WHERE n.case_no IN (SELECT case_no FROM case_nos GROUP BY case_no HAVING count(*)>1) ORDER BY d.rid"):
                self._twins.setdefault(x["no"], []).append(dict(x))
            # 편·장·절은 다 합쳐도 몇 만 줄이라 외워 둔다. 조문마다 자리를 물을 때 표를 다시 읽지 않는다.
            self._sections: dict[int, list[tuple]] = {}
            for r in c.execute("SELECT law_id, ord, level, label, path, start_sort, end_sort FROM sections ORDER BY law_id, ord"):
                self._sections.setdefault(r[0], []).append(tuple(r)[1:])
            self.terms = legal_terms.Terms(self.names, self.laws, lambda law, sort: c.execute(
                "SELECT 1 FROM articles WHERE law_id=? AND sort=? LIMIT 1", (self.laws[law]["law_id"], sort)).fetchone() is not None)
            self._last_en_banc = c.execute("SELECT coalesce(max(rid),0) FROM decisions WHERE en_banc=1").fetchone()[0]
        self.public_clean = self.meta["public_clean"] == "1"
        self._excluded_ids = [int(x) for x in self.meta["excluded_source_ids"].split(",") if x]
        if self.public_clean and self.archive_path.exists():
            with self._archive() as a:
                self._public_set(a)                       # 첫 판례를 열 때 기다리지 않게 미리 읽는다

    def _open_same_index(self) -> sqlite3.Connection:
        con = _open_index(self.index_path)
        try:
            if index_mark(self.index_path) != self.index_mark:
                raise IndexSwapped("색인이 새로 바뀌었다")
        except BaseException:
            con.close()
            raise
        return con

    def _public_set(self, a) -> set[str]:
        with self._public_lock:
            if self._public is None or self._public[0] != self._ar_mark:
                self._public = (self._ar_mark, public_hashes(a, self._excluded_ids))
            return self._public[1]

    def _may_serve(self, a, raw_sha256: str) -> bool:
        """public-clean 색인이면 원본 DB 에 무엇이 들어 있든 공개 출처의 글만 내보낸다."""
        return not self.public_clean or raw_sha256 in self._public_set(a)

    def close(self) -> None:
        self._ix.close()
        if self._ar:
            self._ar.close()
        if self.held:
            self.held.close()

    # ── 원본 DB ─────────────────────────────────────────────
    @contextmanager
    def _archive(self):
        """원본이 바뀌었으면 연결을 버리고 다시 연다. immutable 연결은 바뀐 파일을 알아채지 못한다."""
        mark = stat_mark(self.archive_path)
        if mark != self._ar_mark or self._ar is None:
            if self._ar:
                self._ar.close()                  # 바뀌기 전 파일을 붙들고 있지 않는다
            self._ar, self._ar_mark = _Pool(lambda: open_archive(self.archive_path)), mark
        with self._ar.get() as con:
            yield con

    def epoch(self) -> str:
        """지금 내주는 자료의 판. 색인·원본·공개 범위 가운데 하나라도 바뀌면 달라진다(화면의 사본 관리용)."""
        try:
            archive = fingerprint(self.archive_path)
        except OSError:
            archive = "none"
        key = f"{self.meta['public_clean']}|{self.meta['built_at']}|{self.index_mark}|{archive}|{config.VERSION}|{constitutional.AS_OF}"
        return hashlib.sha256(key.encode()).hexdigest()[:16]

    def status(self) -> dict:
        try:
            stale = fingerprint(self.archive_path) != self.meta["archive"]
            present = True
        except OSError:
            stale, present = False, False
        return {"built_on": self.meta["built_on"], "articles": int(self.meta["articles"]), "laws": int(self.meta["laws"]),
                "decisions": int(self.meta["decisions"]), "searchable": int(self.meta["searchable"]),
                "archive_present": present, "index_stale": stale}

    def freshness(self) -> dict:
        """이 색인이 어느 날까지의 자료인지. 조문 수는 시행 중인 것, 시행일이 지났는데 새 판이 없는 것, 앞으로 시행될 것으로 가른다."""
        m, t = self.meta, self.today()
        if self._counts is None or self._counts[0] != t:
            with self._ix.get() as c:
                now, later, lapsed = c.execute(
                    "SELECT coalesce(sum(live),0), coalesce(sum(effective_from>?),0), coalesce(sum(live AND lapses_on<=?),0) FROM (SELECT effective_from, lapses_on, "
                    "effective_from<=? AND (effective_to IS NULL OR effective_to>?) live FROM articles)", (t, t, t, t)).fetchone()
            self._counts = (t, {"articles_now": now - lapsed, "articles_future": later, "articles_lapsed": lapsed})
        return {"statute_cutoff": m["statute_cutoff"], "case_cutoff": m["case_cutoff"],
                "case_cutoffs": json.loads(m["case_cutoffs"]), "built_at": m["built_at"], **self._counts[1],
                "law_count": int(m["laws"]), "article_count": int(m["articles"]), "decision_count": int(m["decisions"]),
                "public_clean": self.public_clean, "outlined_laws": int(m["outlined_laws"]), "archive_present": self.archive_path.exists()}

    # ── 조문 ────────────────────────────────────────────────
    def _row(self, c, law_id: int, sort: int):
        t = self.today()
        return c.execute("SELECT * FROM articles WHERE law_id=? AND sort=? AND effective_from<=? "
                         "AND (effective_to IS NULL OR effective_to>?)", (law_id, sort, t, t)).fetchone()

    def _ahead(self, c, law_id: int, sort: int) -> list:
        """앞으로 시행될 판 모두. 글이 그대로인 것은 real_changes 로 거른다."""
        return c.execute("SELECT * FROM articles WHERE law_id=? AND sort=? AND effective_from>? ORDER BY effective_from", (law_id, sort, self.today())).fetchall()

    def _lapsed(self, r) -> str | None:
        """새 판을 받지 못한 채 닫힌 날이 지난 조문이면 그날. 화면은 글을 그대로 보이고 표시를 붙인다."""
        return r["lapses_on"] if r["lapses_on"] and r["lapses_on"] <= self.today() else None

    def _step(self, c, law_id: int, sort: int, direction: int, n: int = 1) -> list[int]:
        """앞이나 뒤로 삭제되지 않은 조문 n 개의 번호."""
        t = self.today()
        op, order = ("<", "DESC") if direction < 0 else (">", "ASC")
        out: list[int] = []
        for s, a, b in c.execute(
                f"SELECT sort, article, substr(body,1,40) FROM articles WHERE law_id=? AND sort{op}? AND effective_from<=? "
                f"AND (effective_to IS NULL OR effective_to>?) ORDER BY sort {order}", (law_id, sort, t, t)):
            if not DELETED.match(b):
                out.append(s)
                if len(out) == n:
                    break
        return out

    def has_article(self, law: str, sort: int) -> bool:
        info = self.laws.get(law)
        if not info:
            return False
        with self._ix.get() as c:
            return self._row(c, info["law_id"], sort) is not None

    def label(self, law: str, sort: int) -> dict | None:
        """목록에 적을 이름. 지금 시행 중인 글이 없고 앞으로 시행될 글만 있으면 그 글의 이름과 시행일(not_yet)을 준다. 둘 다 없으면 None."""
        info = self.laws.get(law)
        if not info:
            return None
        with self._ix.get() as c:
            now = self._row(c, info["law_id"], sort)
            r = now or next(iter(self._ahead(c, info["law_id"], sort)), None)
        return {"law": law, "sort": sort, "article": r["article"], "title": r["title"], "not_yet": None if now else r["effective_from"]} if r else None

    def article(self, law: str, sort: int, brief: bool = False) -> dict | None:
        info = self.laws.get(law)
        if not info:
            return None
        with self._ix.get() as c:
            r = self._row(c, info["law_id"], sort)
            later = next(iter(real_changes(r, self._ahead(c, info["law_id"], sort))), None)
            if r is None and later is None:
                return None
            pending = r is None
            r = r or later
            out = {"law": law, "sort": sort, "article": r["article"], "title": r["title"],
                   "deleted": bool(DELETED.match(r["body"])), "effective_from": r["effective_from"],
                   "not_yet": pending, "lapsed_on": self._lapsed(r), "paras": self._paras(c, info, r),
                   "place": self.place(info["law_id"], sort), "reviews": self._reviews(c, law, r)}
            if pending:
                out["before"] = self._before(info["law_id"], r)
            if brief:
                return out
            prev, nxt = self._step(c, info["law_id"], sort, -1), self._step(c, info["law_id"], sort, 1)
            out["prev"] = self._mini(c, info, prev[0]) if prev else None
            out["next"] = self._mini(c, info, nxt[0]) if nxt else None
            out["repealed_on"] = info["repealed_on"]
            if later is not None and not pending:
                out["upcoming"] = {"effective_from": later["effective_from"], "paras": self._paras(c, info, later), "reviews": self._reviews(c, law, later)}
            out.update(self._stats(c, info["law_id"], sort))
            out["linked"] = c.execute("SELECT count(*) FROM links l JOIN decisions d USING(rid) WHERE law_id=? AND sort=? "
                                      "AND d.unverified=0", (info["law_id"], sort)).fetchone()[0]
        return out

    def _reviews(self, c, law: str, r) -> list[dict]:
        """이 글에 남은 위헌·헌법불합치 부분(constitutional.py). 결정이 색인에 있으면 열 수 있게 자리를 함께 준다."""
        out = constitutional.reviews(law, r["sort"], r["body"], self.today())
        for x in out:
            d = self._ruling(c, x["case_no"], x["date"])
            x["decision"] = {"court": d["court"], "case_no": d["case_no"], "date": d["decided"]} if d else None
        return out

    def _before(self, law_id: int, r) -> dict:
        """앞으로 시행될 글만 있는 조문의 앞선 글. 원본에 있으면 그 시행일을, 없으면 글에 적힌 가장 이른 개정 날짜를 준다.

        새로 생긴 조문일 수도 있으므로 화면은 둘 다 없을 때 '전부터 있었다' 고 말하지 않는다.
        """
        was = None
        if self.archive_path.exists():
            with self._archive() as a:
                was = a.execute("SELECT max(effective_from) FROM statute_versions WHERE statute_id=? AND article=? AND sort=? AND effective_from<=?",
                                (law_id, r["article"], r["sort"], self.today())).fetchone()[0]
        days = sorted(f"{y}-{int(m):02d}-{int(d):02d}" for tag in re.findall(r"<(?:개정|신설)[^<>]*>", r["body"]) for y, m, d in re.findall(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})", tag))
        amended = days[0] if days and int(days[0][:4]) < int(r["effective_from"][:4]) - 1 else None
        return {"effective_from": was, "amended": amended}

    def _mini(self, c, info: dict, sort: int) -> dict:
        r = self._row(c, info["law_id"], sort)
        return {"sort": sort, "article": r["article"], "title": r["title"]}

    def place(self, law_id: int, sort: int) -> str | None:
        """이 조문이 놓인 가장 깊은 자리. '제3편 채권 › 제5장 불법행위' """
        deepest = None
        for _, _, _, path, start, end in self._sections.get(law_id, ()):
            if start > sort:
                break
            if sort <= end:
                deepest = path
        return deepest

    def _stats(self, c, law_id: int, sort: int) -> dict:
        """조문 머리에 보일 건수. 개정 이력은 원본 DB 가 있어야 열리므로 없으면 0 이다."""
        r = c.execute("SELECT versions FROM stats WHERE law_id=? AND sort=?", (law_id, sort)).fetchone()
        versions = r["versions"] if r and self.archive_path.exists() else 0
        if versions:                                              # 개정 이력에 보이지 않을, 글이 그대로인 앞날의 판은 세지 않는다
            ahead = self._ahead(c, law_id, sort)
            versions -= len(ahead) - len(real_changes(self._row(c, law_id, sort), ahead)) if ahead else 0
        t = self.today()
        return {"backrefs": c.execute("SELECT count(*) " + _CALLERS, (law_id, sort, t, t)).fetchone()[0],
                "versions": versions}

    def _paras(self, c, info: dict, r) -> list[dict]:
        out, home = split_article(r["article"], r["title"], r["body"]), None
        homes, have = [], set()
        for p in out:                                    # (항, 호) 가 실제로 있는지 먼저 적어 둔다
            home = para_number(p) or home
            homes.append(home)
            if p["level"] == 1:
                have.add((home, p["mark"].rstrip(".")))
        for p, home in zip(out, homes):
            text = p["text"]
            if p.get("table"):
                continue
            found = find_refs(text, self.names, info["name"], r["sort"], home)
            found += find_items(text, found, info["name"], r["sort"], home, have)
            found.sort(key=lambda x: x["s"])
            mark_applies(text, found)
            p["refs"] = [x for x in (self._resolve_ref(c, f, r["sort"]) for f in found) if x]
            p["veils"], p["cues"] = find_veils(text), find_cues(text)
            to_utf16(text, [*p["refs"], *p["veils"], *p["cues"]])
        return out

    def _resolve_ref(self, c, ref: dict, home_sort: int) -> dict | None:
        if ref["type"] == "prev":
            steps = self._step(c, self.laws[ref["law"]]["law_id"], home_sort, -1, ref["n"])
            if not steps:
                return None
            ref = {**{k: ref[k] for k in ("s", "e", "law", "apply") if k in ref}, "type": "article", "sort": steps[-1]}
            if len(steps) > 1:
                ref["to_sort"] = steps[0]
            return ref
        info = self.laws.get(ref["law"])
        return ref if info and self._row(c, info["law_id"], ref["sort"]) is not None else None

    def article_range(self, law: str, sort: int, to_sort: int, limit: int = 12) -> dict | None:
        """참조 창에 보일 조문들. `제643조 내지 제647조` 처럼 묶음이면 여러 개다."""
        info = self.laws.get(law)
        if not info:
            return None
        t = self.today()
        with self._ix.get() as c:
            sorts = [s for (s,) in c.execute(
                "SELECT sort FROM articles WHERE law_id=? AND sort BETWEEN ? AND ? AND effective_from<=? "
                "AND (effective_to IS NULL OR effective_to>?) ORDER BY sort", (info["law_id"], sort, to_sort, t, t))]
        items = [self.article(law, s, brief=True) for s in sorts[:limit]]
        return {"items": items, "more": max(0, len(sorts) - limit)} if items else None

    def law_toc(self, name: str) -> dict | None:
        """법의 차례. 조문은 한 줄로 늘어놓고, sections 가 그 위의 편·장·절을 조문 번호의 범위로 가리킨다."""
        info = self.laws.get(name)
        if not info:
            return None
        t = self.today()
        with self._ix.get() as c:
            rows = c.execute("SELECT a.sort, a.article, a.title, substr(a.body,1,60) b, a.lapses_on, s.cases FROM articles a "
                             "JOIN stats s ON s.law_id=a.law_id AND s.sort=a.sort WHERE a.law_id=? AND a.effective_from<=? "
                             "AND (a.effective_to IS NULL OR a.effective_to>?) ORDER BY a.sort", (info["law_id"], t, t)).fetchall()
            marks = {}
            for law, sort in constitutional.REVIEWS:
                if law == name and (r := self._row(c, info["law_id"], sort)):
                    marks[sort] = constitutional.badge(law, sort, r["body"], t)
        items = [{"sort": r["sort"], "article": r["article"], "title": r["title"] or ("삭제" if DELETED.match(r["b"]) else None),
                  "cases": r["cases"], "heat": heat(r["cases"]), **({"review": marks[r["sort"]]} if marks.get(r["sort"]) else {})} for r in rows]
        lapsed = [x for r in rows if (x := self._lapsed(r))]
        return {"law": name, "kind": info["kind"], "repealed_on": info["repealed_on"], "items": items,
                "lapsed": {"count": len(lapsed), "on": min(lapsed)} if lapsed else None,
                "sections": self._section_rows(info["law_id"], items), "outline": info["law_id"] in self._sections}

    def _section_rows(self, law_id: int, items: list[dict]) -> list[dict]:
        rows = [dict(zip(("ord", "level", "label", "path", "from", "to"), s)) for s in self._sections.get(law_id, ())]
        if not rows and len(items) > 50:
            # 원문에 편·장·절이 없는 긴 법만 번호로 끊는다. 제목이 아니라 번호 범위라는 것이 글에 드러난다
            for i in range(0, len(items), 50):
                part = items[i:i + 50]
                label = f'{part[0]["article"]}부터 {part[-1]["article"]}까지'
                rows.append({"ord": i // 50, "level": 1, "label": label, "path": label, "from": part[0]["sort"], "to": part[-1]["sort"]})
        sorts = [x["sort"] for x in items]
        for s in rows:
            part = items[bisect_left(sorts, s["from"]):bisect_right(sorts, s["to"])]
            s["count"], s["cases"] = len(part), sum(x["cases"] for x in part)
        return [s for s in rows if s["count"]]

    def law_list(self, q: str = "", kind: str = "") -> dict:
        """수록한 법 전체를 이름과 종류로 거른다. 줄임말(주임법, 공정거래법)로도 찾는다."""
        want = squash(q)
        nick = self.terms.nick.get(want)
        alias = (self.names.resolve(q) or (nick and nick.law)) if want else None
        rows = [{"law": n, "kind": i["kind"], "articles": i["articles"], "core": i["rank"] < len(CORE_LAWS), "repealed": bool(i["repealed_on"])}
                for n, i in self.laws.items() if (not kind or i["kind"] == kind) and (not want or n == alias or want in self._flat_names[n])]
        return {"laws": rows, "total": len(self.laws), "kinds": self.law_kinds()}

    def law_kinds(self) -> list[dict]:
        """법률·대법원규칙처럼 종류마다 몇 개를 실었는지, 많은 것부터."""
        kinds: dict[str, int] = {}
        for i in self.laws.values():
            kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
        return [{"kind": k, "count": n} for k, n in sorted(kinds.items(), key=lambda x: -x[1])]

    # ── 이어 읽기 ───────────────────────────────────────────
    def stream(self, law: str, start: int, end: int, limit: int = 20, back: bool = False) -> dict | None:
        """start 부터 end 까지의 조문을 차례대로 limit 개. back 이면 end 에서 거슬러 올라간다(돌려주는 순서는 같다)."""
        info = self.laws.get(law)
        if not info:
            return None
        t, order = self.today(), "DESC" if back else "ASC"
        law_id = info["law_id"]
        with self._ix.get() as c:
            rows = c.execute(f"SELECT * FROM articles WHERE law_id=? AND sort BETWEEN ? AND ? AND effective_from<=? "
                             f"AND (effective_to IS NULL OR effective_to>?) ORDER BY sort {order} LIMIT ?",
                             (law_id, start, end, t, t, limit + 1)).fetchall()
            more, rows = len(rows) > limit, rows[:limit]
            if back:
                rows.reverse()
            items = []
            for r in rows:
                n = c.execute("SELECT cases FROM stats WHERE law_id=? AND sort=?", (law_id, r["sort"])).fetchone()
                items.append({"law": law, "sort": r["sort"], "article": r["article"], "title": r["title"],
                              "deleted": bool(DELETED.match(r["body"])), "effective_from": r["effective_from"], "lapsed_on": self._lapsed(r),
                              "place": self.place(law_id, r["sort"]), "paras": self._paras(c, info, r), "reviews": self._reviews(c, law, r),
                              "heads": [{"level": s[1], "label": s[2]} for s in self._sections.get(law_id, ()) if s[4] == r["sort"]],
                              "linked": n[0] if n else 0, **self._stats(c, law_id, r["sort"])})
        edge = (rows[0] if back else rows[-1])["sort"] if more else None
        return {"law": law, "items": items, "next": None if back else edge and edge + 1, "prev": edge and edge - 1 if back else None}

    # ── 이 조문을 부르는 조문 ─────────────────────────────────
    def backrefs(self, law: str, sort: int, cursor: str | None = None, limit: int = 20) -> dict | None:
        """준용하는 조문을 앞에, 그다음 인용하는 조문. 부르는 대목은 그 조문의 글에서 오려 낸 그대로다."""
        info = self.laws.get(law)
        if not info:
            return None
        plain, after, t = 0, 0, self.today()
        if cursor and re.fullmatch(r"[01]\.\d{1,9}", cursor):
            plain, after = (int(x) for x in cursor.split("."))
        with self._ix.get() as c:
            rows = c.execute("SELECT x.plain, x.rid, x.p, x.s, x.e, a.sort, a.article, a.title, a.body, a.lapses_on, l.name law " + _CALLERS +
                             " AND (x.plain, x.rid)>(?,?) ORDER BY x.plain, x.rid LIMIT ?",
                             (info["law_id"], sort, t, t, plain, after, limit + 1)).fetchall()
        items = []
        for r in rows[:limit]:
            parts = split_article(r["article"], r["title"], r["body"])
            text, s, e = parts[r["p"]]["text"], r["s"], r["e"]
            a, b = max(0, s - 50), min(len(text), e + 70)
            marks = [p["mark"] for p in parts[:r["p"] + 1] if para_number(p)][-1:]
            items.append({"law": r["law"], "sort": r["sort"], "article": r["article"], "title": r["title"], "apply": not r["plain"], "lapsed_on": self._lapsed(r),
                          "mark": marks[0] if marks else "", "quote": [
                              {"t": ("…" if a else "") + text[a:s]}, {"t": text[s:e], "hit": True}, {"t": text[e:b] + ("…" if b < len(text) else "")}]})
        nxt = f'{rows[limit - 1]["plain"]}.{rows[limit - 1]["rid"]}' if len(rows) > limit else None
        return {"items": items, "next": nxt}

    # ── 개정 이력 ────────────────────────────────────────────
    def history(self, law: str, sort: int, old: str | None = None) -> dict | None:
        """이 조문의 모든 판(새것부터)과, 고른 옛 판(old, 시행일)을 지금 글에 대어 본 신·구조문."""
        info = self.laws.get(law)
        if not info or not self.has_article(law, sort) and not self.article(law, sort, brief=True):
            return None
        if not self.archive_path.exists():
            return {"versions": [], "diff": None, "archive_missing": True}
        with self._archive() as a:
            have = {r[1] for r in a.execute("PRAGMA table_info(statute_versions)")}
            day = "promulgated_on" if "promulgated_on" in have else "NULL"
            rows = [dict(zip(("effective_from", "effective_to", "promulgated_on", "law_no", "revision_kind", "title", "body"), r)) for r in a.execute(
                "SELECT effective_from, effective_to, " + day + ", law_no, revision_kind, title, body FROM statute_versions "
                "WHERE statute_id=? AND article=? AND sort=? ORDER BY effective_from DESC", (info["law_id"], article_name(*divmod(sort, 100)), sort))]
        t = self.today()
        now = next((v for v in rows if v["effective_from"] <= t), None)
        turns = real_changes(now, [v for v in reversed(rows) if v["effective_from"] > t])
        rows = [v for v in rows if v["effective_from"] <= t or any(v is x for x in turns)]
        for v in rows:
            del v["title"]
            v["state"] = "now" if v is now else "future" if v["effective_from"] > t else "past"
            v["lapsed"] = v is now and v["effective_to"] is not None and v["effective_to"] <= t
        base = next((v for v in rows if v["effective_from"] == old and v is not now), None) if old else None
        base = base or next((v for v in rows if v["state"] == "past"), None) or next((v for v in rows if v is not now), None)
        diff = None
        if now and base:
            first, second = (now, base) if base["state"] == "future" else (base, now)
            diff = {"old": first["effective_from"], "new": second["effective_from"], "rows": compare(first["body"], second["body"])}
        return {"versions": rows, "diff": diff}

    # ── 검색 ────────────────────────────────────────────────
    def search(self, raw: str, default_law: str | None = None, scope: str = "all") -> dict:
        """조문 번호·사건번호·법 이름이면 그것을, 낱말이면 조문과 판례를 찾는다.

        낱말은 모두 든 것부터 찾는다(색인 그대로). 용어 사전이 짚는 조문은 따로 표시해 함께 준다.
        모두 든 것이 하나도 없을 때만 넓혀 찾고, 그때는 relaxed 에 어떻게 넓혔는지 적는다.
        """
        q, found, rest = self._understand(raw, default_law if default_law in self.laws else None)
        out: dict = {"kind": q.kind, "law": q.law, "articles": [], "decisions": [], "next": None}
        statute, case = scope in ("all", "statute"), scope in ("all", "case")
        if found:
            out["concepts"] = [{"name": t.name, "law": bool(t.law)} for t in found]
        if q.kind == "article":
            out["label"] = f"{q.law} {q.article}" + (f" 제{q.para}항" if q.para else "")
            hit = self.article(q.law, q.sort, brief=True)
            if hit:
                hit["para"] = q.para
                out["direct"] = hit
            else:
                out["near"] = self._near(q)
        elif q.kind == "case":
            out["label"] = q.case_no
            out["decisions"], out["exact"] = self._case(q.case_no)
        elif q.kind == "law":
            out["law_hit"] = {"law": q.law, "articles": self.laws[q.law]["articles"]}
            if found and statute:
                out["articles"] = self._term_articles(found)
            if found and case:
                self._find_cases(out, raw, scope)
        elif q.kind == "keyword":
            terms = [t for t in q.terms if len(t) > 1] or []
            out["terms"] = terms
            if not terms:
                out["too_short"] = True
                if len((raw or "").strip()) > 1:            # 'ㅅㄱ' 처럼 글자가 되지 않은 것
                    out["suggest"] = self._suggest(raw, terms, False)
                return out
            if statute:
                exact, told = self._search_articles(terms, q.law), self._term_articles([t for t in found if not t.law or t.law != q.law] or found, q.law)
                # 물음 전체가 사전의 말이면 그 조문부터, 다른 낱말이 섞였으면 낱말이 모두 든 조문부터
                first, then = (exact, told) if rest and exact else (told, exact)
                # 남은 낱말이 사전이 짚은 조문의 법 이름이나 제목에 다 들어 있으면('상가 대항력') 그 조문이 바로 찾는 것이다.
                # 법을 이미 골라 물었으면 그 이름은 조문을 가르지 못하므로 제목만 본다('김영란법 금품')
                sure = [x for x in told if rest and all(w in squash(("" if q.law else x["law"]) + (x["title"] or "")) for w in rest)]
                sure.sort(key=lambda x: not all(w in squash(x["title"] or "") for w in rest))      # 제목이 맞는 것이 이름만 맞는 것보다 먼저
                near = {(x["law"], x["sort"]) for x in sure}
                first = sure + [x for x in first if (x["law"], x["sort"]) not in near]
                seen = {(x["law"], x["sort"]) for x in first}
                out["articles"] = (first + [x for x in then if (x["law"], x["sort"]) not in seen])[:20]
                out["law_names"] = [n for n, flat in self._flat_names.items() if q.law is None and "".join(terms) in flat][:5]
                if not out["articles"]:
                    out["articles"], how = self._wider_articles(rest or terms, q.law)
                    if how:
                        out.setdefault("relaxed", {})["articles"] = how
            if case:
                self._find_cases(out, raw, scope)
            if not found and (out.get("relaxed") or not (out["articles"] or out["decisions"] or out.get("law_names"))):
                out["suggest"] = self._suggest(raw, terms, bool(out["articles"] or out["decisions"]))
        return out

    # ── 용어 사전과 넓혀 찾기 ───────────────────────────────────
    def _understand(self, raw: str, default_law: str | None = None) -> tuple[Query, list, list[str]]:
        """물음을 가르고, 그 안의 사전 말과 거기 들지 않은 낱말을 함께 준다."""
        formal, nick = self.terms.formal(raw or "")
        q = parse_query(formal, self.names, default_law)
        if q.kind == "law":
            t = nick or self.terms.of(raw) or self.terms.of_law.get(q.law)
            return q, [t] if t else [], []
        if q.kind != "keyword":
            return q, [], []
        whole = self.terms.of(raw) if q.law and not nick else None
        if whole:                                                 # '어음 수표' 의 앞말은 법 이름이 아니라 용어의 일부다
            return replace(q, law=None, terms=[w for w in map(squash, raw.split()) if w]), [whole], []
        found, rest = self.terms.match(" ".join(q.terms))
        return q, [nick, *found][:2] if nick else found, rest

    def _term_articles(self, found: list, law: str | None = None) -> list[dict]:
        """사전이 짚는 조문. 아직 시행 전이면 그 날짜를 함께 준다."""
        out, t = [], self.today()
        with self._ix.get() as c:
            for name, sort in dict.fromkeys(ref for term in found for ref in term.refs):
                if law and name != law:
                    continue
                law_id = self.laws[name]["law_id"]
                r = self._row(c, law_id, sort) or c.execute(
                    "SELECT * FROM articles WHERE law_id=? AND sort=? AND effective_from>? ORDER BY effective_from LIMIT 1", (law_id, sort, t)).fetchone()
                if r is None or DELETED.match(r["body"]):
                    continue
                text = " ".join(f'{p["mark"]}{p["text"]}' for p in split_article(r["article"], r["title"], r["body"]))
                out.append({"law": name, "sort": sort, "article": r["article"], "title": r["title"], "lapsed": bool(self._lapsed(r)), "told": True,
                            "not_yet": r["effective_from"] if r["effective_from"] > t else None, "review": constitutional.badge(name, sort, r["body"], t),
                            "snippet": snippet(text, [])})
        return out

    def _known(self, c, table: str, word: str, memo: dict) -> bool:
        if word not in memo:
            memo[word] = c.execute(_PROBE[table], (fts_query([word]),)).fetchone() is not None
        return memo[word]

    def _pieces(self, c, table: str, words: list[str]) -> list[str]:
        """색인에 있는 낱말은 그대로, 없는 낱말은 있는 조각으로."""
        memo: dict[str, bool] = {}
        out = [p for w in words for p in ([w] if self._known(c, table, w, memo) else legal_terms.pieces(w, lambda x: self._known(c, table, x, memo)))]
        return list(dict.fromkeys(out))[:6]

    @staticmethod
    def _some_of(words: list[str]) -> list[str]:
        """낱말을 하나씩 덜 갖춘 식을 많이 갖춘 것부터. 마지막은 하나라도 든 것이다."""
        return [" OR ".join(f"({fts_query(list(x))})" for x in combinations(words, k)) for k in range(len(words) - 1, 0, -1)]

    def _wider_articles(self, words: list[str], law: str | None) -> tuple[list[dict], dict | None]:
        """낱말이 모두 든 조문이 없을 때. 붙여 친 말을 나눠 보고, 그래도 없으면 일부만 든 것을 맞는 정도 순으로."""
        with self._ix.get() as c:
            parts = self._pieces(c, "articles", words)
        if not parts:
            return [], None
        got = self._search_articles(parts, law)
        if got:
            return got, {"how": "pieces", "words": [parts]}
        for expr in self._some_of(parts):
            got = self._search_articles(parts, law, 10, expr)
            if got:
                return got, {"how": "any", "words": [[x] for x in parts]}
        return [], None

    def _find_cases(self, out: dict, raw: str, scope: str) -> None:
        out["decisions"], out["next"], how = self.find_decisions(raw, limit=10 if scope == "all" else 20)
        if how:
            out.setdefault("relaxed", {})["decisions"] = how

    def _case_stages(self, c, found: list, rest: list[str], terms: list[str]) -> list[tuple[str, list, str]]:
        """넓혀 찾는 차례: (방식, 화면에 보일 낱말 묶음, FTS 식)."""
        out = []
        if found:
            words = [list(w) for t in found for w in t.words]
            told = " AND ".join("(" + " OR ".join(f"({fts_query(list(w))})" for w in t.words) + ")" for t in found)
            if rest:
                out.append(("terms", [*words, rest], f"{told} AND {fts_query(rest)}"))
            else:
                out.append(("terms", words, told))
        parts = self._pieces(c, "decisions", rest if not found and rest else terms)
        if parts and parts != terms:
            out.append(("pieces", [parts], fts_query(parts)))
        if found and rest:
            out.append(("terms", words, told))
        out += [("any", [[x] for x in parts], expr) for expr in self._some_of(parts)]
        return out

    def find_decisions(self, raw: str, cursor: str | None = None, limit: int = 20, en_banc: bool = False) -> tuple[list[dict], str | None, dict | None]:
        """물음에 맞는 판례. 낱말이 모두 든 것이 없을 때만 넓혀 찾고, 그때는 셋째 값에 방식을 적는다."""
        q, found, rest = self._understand(raw)
        terms = [squash(q.law)] if q.kind == "law" else [t for t in q.terms if len(t) > 1]
        if q.kind not in ("law", "keyword") or not terms:
            return [], None, None
        if q.kind == "keyword" and q.law and any(t.law == q.law for t in found):
            terms = [squash(q.law), *terms]                 # 별명으로 부른 법은 판례에서도 그 법의 이름과 함께 찾는다
        m = re.fullmatch(r"w(\d{1,2})\.(\d{1,9})(?:\.(\d{1,9}))?", cursor or "")
        if not m:
            items, nxt = self.search_decisions(terms, cursor, limit, en_banc)
            if items or cursor or (en_banc and self.search_decisions(terms, limit=1)[0]):
                return items, nxt, None
        with self._ix.get() as c:
            stages = self._case_stages(c, found, rest, terms)
        for i, (how, words, expr) in enumerate(stages):
            if m and i != int(m[1]):
                continue
            hits = list(dict.fromkeys(w for g in words for w in g))
            if how == "any":
                start = int(m[2]) if m else 0
                items, more = self._ranked_decisions(expr, hits, start, limit, en_banc)
                nxt = f"w{i}.{start + limit}" if more else None
            else:
                items, nxt = self.search_decisions(hits, f"{m[2]}.{m[3] or 0}" if m else None, limit, en_banc, expr)
                nxt = nxt and f"w{i}.{nxt}"
            if items or m:
                return items, nxt, {"how": how, "words": words}
        return [], None, None

    def _ranked_decisions(self, expr: str, hits: list[str], start: int, limit: int, en_banc: bool) -> tuple[list[dict], bool]:
        """낱말의 일부만 든 판례를 맞는 정도 순으로. 뒤로 갈수록 멀어지므로 100건에서 끊는다."""
        cap = self._last_en_banc if en_banc else 1 << 60
        limit = min(limit, 100 - start)
        if limit <= 0:
            return [], False
        with self._ix.get() as c:
            rows = c.execute("SELECT d.* FROM (SELECT rowid AS hit, bm25(decisions_fts, 4.0, 3.0, 1.0) AS far FROM decisions_fts WHERE decisions_fts MATCH ? AND rowid<=? "
                             "ORDER BY far, rowid LIMIT ? OFFSET ?) JOIN decisions d ON d.rid=hit ORDER BY far, hit", (expr, cap, limit + 1, start)).fetchall()
            return self._cards(c, rows[:limit], hits), len(rows) > limit and start + limit < 100

    def _suggest(self, raw: str, terms: list[str], some: bool) -> dict:
        """맞는 것이 없을 때 눌러 볼 말. 비슷한 용어, 비슷한 이름의 법, 하나씩은 찾아지는 낱말."""
        want = "".join(terms)
        near = {flat: n for n, flat in self._flat_names.items()}
        laws = [near[x] for x in difflib.get_close_matches(want, near, 3, 0.72)] if 3 <= len(want) <= 40 else []
        with self._ix.get() as c:
            alone = [t for t in terms if len(terms) > 1 and any(self._known(c, x, t, {}) for x in _PROBE)]
        return {"terms": self.terms.close(raw), "laws": laws, "words": alone[:4],
                "examples": [] if some else [x for x in ("신의칙", "소멸시효", "정당방위") if self.terms.of(x)]}

    def _near(self, q: Query) -> list[dict]:
        info = self.laws[q.law]
        with self._ix.get() as c:
            sorts = self._step(c, info["law_id"], q.sort, -1)[:1] + self._step(c, info["law_id"], q.sort, 1)[:1]
            return [{"law": q.law, **self._mini(c, info, s)} for s in sorts]

    def _search_articles(self, terms: list[str], law: str | None, limit: int = 20, ranked: str | None = None) -> list[dict]:
        """terms 가 모두 든 조문. 제목에 든 것을 앞에 둔다. ranked 를 주면 그 식에 맞는 것을 맞는 정도 순으로.

        지금 시행 중인 글이 있으면 그것만 보고, 앞으로 시행될 글만 있는 조문은 시행일을 달아 함께 준다.
        """
        t, out, seen = self.today(), [], set()
        lo, hi = self._rid_range.get(self.laws[law]["law_id"], (0, -1)) if law else (0, 1 << 60)
        with self._ix.get() as c:
            for expr in [ranked] if ranked else [fts_query(terms, "title"), fts_query(terms)]:
                rows = c.execute(
                    "SELECT a.*, l.name law FROM articles_fts f JOIN articles a ON a.rid=f.rowid JOIN laws l USING(law_id) "
                    "WHERE articles_fts MATCH ? AND f.rowid BETWEEN ? AND ? ORDER BY "
                    + ("bm25(articles_fts, 5.0, 1.0), f.rowid LIMIT ?" if ranked else "f.rowid LIMIT ?"), (expr, lo, hi, limit * 3))
                for r in rows:
                    current = r["effective_from"] <= t and (r["effective_to"] is None or r["effective_to"] > t)
                    if r["rid"] in seen or not current and r["effective_from"] <= t:
                        continue
                    seen.add(r["rid"])
                    if not current and c.execute(
                            "SELECT 1 FROM articles WHERE law_id=? AND sort=? AND (effective_to IS NULL OR effective_to>?) AND effective_from<?",
                            (r["law_id"], r["sort"], t, r["effective_from"])).fetchone():
                        continue                                   # 시행 중인 글이나 더 먼저 시행될 글이 따로 있다
                    text = " ".join(f'{p["mark"]}{p["text"]}' for p in split_article(r["article"], r["title"], r["body"]))
                    out.append({"law": r["law"], "sort": r["sort"], "article": r["article"], "title": r["title"],
                                "lapsed": bool(self._lapsed(r)), "not_yet": None if current else r["effective_from"],
                                "review": constitutional.badge(r["law"], r["sort"], r["body"], t), "snippet": snippet(text, terms)})
                    if len(out) == limit:
                        return out
        return out

    def search_decisions(self, terms: list[str], cursor: str | None = None, limit: int = 20,
                         en_banc: bool = False, expr: str | None = None) -> tuple[list[dict], str | None]:
        """사건명·판시사항에 맞는 것부터, 그다음 판결요지에만 맞는 것. 각각 중요한 순서다.

        expr 을 주면 terms 가 모두 든 것 대신 그 식에 맞는 것을 찾고, terms 는 맞은 글자를 짚는 데만 쓴다.
        """
        phase, after = 0, 0
        if cursor and re.fullmatch(r"[01]\.\d{1,9}", cursor):
            phase, after = (int(x) for x in cursor.split("."))
        whole = expr or fts_query(terms)
        if whole is None:
            return [], None
        head = f"{{name issues}} : ({whole})"
        exprs = [head, f"({whole}) NOT ({head})"]
        cap = self._last_en_banc if en_banc else 1 << 60
        out: list = []
        with self._ix.get() as c:
            while phase < 2:
                rows = c.execute(
                    "SELECT d.* FROM decisions_fts f JOIN decisions d ON d.rid=f.rowid WHERE decisions_fts MATCH ? "
                    "AND f.rowid>? AND f.rowid<=? ORDER BY f.rowid LIMIT ?",
                    (exprs[phase], after, cap, limit + 1 - len(out))).fetchall()
                for r in rows:
                    if len(out) == limit:
                        return self._cards(c, out, terms), f"{phase}.{after}"
                    out.append(r)
                    after = r["rid"]
                phase, after = phase + 1, 0
            return self._cards(c, out, terms), None

    def _case(self, case_no: str) -> tuple[list[dict], bool]:
        with self._ix.get() as c:
            rows = c.execute("SELECT d.* FROM case_nos n JOIN decisions d USING(rid) WHERE n.case_no=? ORDER BY rid",
                             (case_no,)).fetchall()
            exact = bool(rows)
            if not rows:
                rows = c.execute("SELECT DISTINCT d.* FROM case_nos n JOIN decisions d USING(rid) WHERE n.case_no>=? "
                                 "AND n.case_no<? ORDER BY d.rid LIMIT 10", (case_no, case_no + ":")).fetchall()
            return self._cards(c, rows, []), exact

    def _nos(self, r) -> list[str]:
        """한 판례에 붙은 사건번호 모두."""
        return self._joined.get(r["rid"]) or [r["case_no"]]

    def _by_src(self, c, src: int):
        """원본의 decision_id 로 색인의 판례 한 줄."""
        rid = self._rid_of[src] if 0 <= src < len(self._rid_of) else 0
        return c.execute("SELECT * FROM decisions WHERE rid=?", (rid,)).fetchone() if rid else None

    def _meant(self, no: str, by: str, text: str) -> list[tuple[dict, bool]]:
        """여럿이 함께 쓰는 번호를 by 날짜의 글이 불렀을 때 가리킬 수 있는 판결과, 모호한지.

        그 글보다 나중에 난 판결은 뺀다. 글에 선고일이 적혀 있으면 그 날짜로 고른다.
        """
        live = [t for t in self._twins[no] if t["decided"] <= by]
        if len(live) < 2:
            return [(t, False) for t in live]
        said = quoted_dates(text, no)
        hit = [t for t in live if t["decided"] in said]
        return [(t, not hit or sum(x["decided"] == t["decided"] for x in hit) > 1) for t in hit or live]

    def _changed(self, c, r) -> list[dict]:
        """이 판례를 바꾸거나 폐기한 판결. 폐기를 앞에 둔다."""
        nos, out = self._nos(r), {}
        for x in c.execute("SELECT x.case_no no, x.how, x.note, d.rid, d.court, d.case_no, d.decided date, d.en_banc FROM changed x "
                           f"JOIN decisions d ON d.rid=x.by_rid WHERE x.case_no IN ({','.join('?' * len(nos))}) ORDER BY x.how DESC, d.rid", nos):
            maybe = False
            if x["date"] < r["decided"]:
                continue
            if x["no"] in self._twins:
                fit = [m for t, m in self._meant(x["no"], x["date"], x["note"] or "") if t["rid"] == r["rid"]]
                if not fit:
                    continue
                maybe = fit[0]
            out.setdefault((x["rid"], x["how"]), {**{k: x[k] for k in ("court", "case_no", "date", "en_banc", "how", "note")}, "maybe": maybe})
        if r["court"] == constitutional.COURT:                       # 색인이 놓친 헌법재판소의 판례 변경(constitutional.py)
            for x in (x for no in nos for x in constitutional.REVERSED.get(no, ())):
                d = self._ruling(c, x["case_no"], x["date"])
                if d and x["date"] >= r["decided"]:
                    out.setdefault((d["rid"], "변경"), {"court": d["court"], "case_no": d["case_no"], "date": d["decided"], "en_banc": d["en_banc"], "how": "변경",
                                                       "note": x["note"], "maybe": False})
        return list(out.values())

    @staticmethod
    def _ruling(c, case_no: str, date: str):
        """헌법재판소 결정 하나. 사건번호와 선고일이 모두 맞아야 한다."""
        return c.execute("SELECT d.rid, d.court, d.case_no, d.decided, d.en_banc FROM case_nos n JOIN decisions d USING(rid) WHERE n.case_no=? AND d.court=? AND d.decided=?",
                         (case_no, constitutional.COURT, date)).fetchone()

    def _card(self, c, r) -> dict:
        nos = self._nos(r)
        chg = self._changed(c, r)
        # 번호가 겹치는 판례는 색인의 인용 수가 여러 판결의 합이라 보이지 않는다
        cited = 0 if any(n in self._twins for n in nos) else r["cited"]
        return {"court": r["court"], "case_no": r["case_no"], "date": r["decided"], "name": r["case_name"],
                "en_banc": bool(r["en_banc"]), "gazette": bool(r["gazette"]), "cited": cited,
                "unverified": bool(r["unverified"]), "changed": chg[0]["how"] if chg else None}

    def _cards(self, c, rows: list, terms: list[str], questions: list | None = None) -> list[dict]:
        """목록에 보일 판례들. brief 는 원문에서 오려 낸 카드다(case_card.py)."""
        full = self._sources(rows)
        out = []
        for r, ask in zip(rows, questions or [None] * len(rows)):
            result, units = full.get(r["src_id"], (None, None))
            if not units:
                # 색인에는 판시사항(없으면 요지)의 첫머리만 있다. 요지는 물음 없이 '다.' 로 끝나는 문장이다
                said = case_card.split_items(r["issue"])
                asks = bool(re.search(r"여부|것인지|는지|[(（][^()（）]*(?:적극|소극)[)）]", r["issue"] or "")) or not re.search(r"다\.", r["issue"] or "")
                units = [{"question": x if asks else None, "holding": None if asks else x} for x in said]
            brief = case_card.make(r["case_name"], result, units, terms, ask)
            for k in ("issue", "holding"):
                brief[k] = snippet(brief[k], terms, len(brief[k])) if brief[k] else None
            out.append({**self._card(c, r), "snippet": snippet(r["issue"] or "", terms), "brief": brief})
        return out

    def _sources(self, rows: list) -> dict[int, tuple[dict | None, list[dict]]]:
        """원본에서 결론과 쟁점을. 원본이 없거나 내보낼 수 없는 출처면 빠진다.

        다른 원본을 이어 두면 같은 번호가 다른 사건일 수 있다. 법원·사건번호·선고일이 색인과 다르면 쓰지 않는다.
        """
        want = {r["src_id"]: (r["court"], r["case_no"], r["decided"]) for r in rows}
        nos = list(want)
        out: dict[int, tuple[dict | None, list[dict]]] = {}
        if not nos or not self.archive_path.exists():
            return out
        with self._archive() as a:
            units: dict[int, dict[int, dict]] = {}
            for d, no, question, holding in a.execute(
                    f"SELECT decision_id, item_no, question, holding FROM issue_units WHERE decision_id IN ({','.join('?' * len(nos))}) AND aligned=1 "
                    "ORDER BY decision_id, item_no, opinion_type NOT IN ('법정의견','다수의견'), issue_id", nos):
                units.setdefault(d, {}).setdefault(no, {"question": question, "holding": holding})
            for r in a.execute(f"SELECT decision_id, disposition, CASE WHEN coalesce(disposition,'')='' THEN body END, raw_sha256, issues, holdings, court, case_no, decision_date FROM decisions WHERE decision_id IN ({','.join('?' * len(nos))})", nos):
                if tuple(r[6:9]) != want[r[0]] or not self._may_serve(a, r[3]):
                    continue
                mine = list(units.get(r[0], {}).values())
                if not mine and (r[4] or r[5]):
                    asks, says = case_card.split_items(r[4]), case_card.split_items(r[5])
                    mine = [{"question": x, "holding": y} for x, y in zip(asks, says)] if len(asks) == len(says) else [
                        *({"question": x, "holding": None} for x in asks), *({"question": None, "holding": y} for y in says)]
                out[r[0]] = (case_card.outcome(r[1], r[2]), mine)
        return out

    # ── 관련 판례 ───────────────────────────────────────────
    def linked(self, law: str, sort: int, cursor: str | None = None, limit: int = 8) -> dict | None:
        info = self.laws.get(law)
        if not info:
            return None
        moved, after = 0, 0
        if cursor and re.fullmatch(r"[01]\.\d{1,9}", cursor):
            moved, after = (int(x) for x in cursor.split("."))
        with self._ix.get() as c:
            rows = c.execute(
                "SELECT d.*, l.moved, l.old, l.question FROM links l JOIN decisions d USING(rid) WHERE l.law_id=? AND l.sort=? "
                "AND (l.moved, l.rid)>(?,?) AND d.unverified=0 ORDER BY l.moved, l.rid LIMIT ?",
                (info["law_id"], sort, moved, after, limit + 1)).fetchall()
            cards = self._cards(c, rows[:limit], [], [r["question"] for r in rows[:limit]])
            items = [{**x, "question": r["question"], "moved": bool(r["moved"]), "old": bool(r["old"])} for x, r in zip(cards, rows)]
            hidden = c.execute("SELECT count(*) FROM links JOIN decisions d USING(rid) WHERE law_id=? AND sort=? AND d.unverified=1",
                               (info["law_id"], sort)).fetchone()[0]
        nxt = f'{rows[limit-1]["moved"]}.{rows[limit-1]["rid"]}' if len(rows) > limit else None
        return {"items": items, "next": nxt, "hidden_unverified": hidden}

    # ── 판례 ────────────────────────────────────────────────
    def find_decision(self, court: str, case_no: str, date: str) -> sqlite3.Row | None:
        with self._ix.get() as c:
            first = case_no.split(",")[0].strip()
            for r in c.execute("SELECT d.* FROM case_nos n JOIN decisions d USING(rid) WHERE n.case_no=?", (first,)):
                if (r["court"], r["case_no"], r["decided"]) == (court, case_no, date):
                    return r
            return c.execute("SELECT * FROM decisions WHERE case_no=? AND court=? AND decided=?",
                             (case_no, court, date)).fetchone()

    def decision_brief(self, court: str, case_no: str, date: str, law: str | None, sort: int | None) -> dict | None:
        """펼친 판례에 보일 판시사항과 요지. 조문을 주면 그 조문을 인용한 쟁점만 고른다."""
        found = self.find_decision(court, case_no, date)
        if found is None:
            return None
        if not self.archive_path.exists():
            # 색인만 있을 때: 색인에 든 판시사항 첫머리만 보인다
            return {"units": [], "total_units": 0, "issues": found["issue"], "holdings": None,
                    "issues_refs": [], "holdings_refs": [], "archive_missing": True}
        with self._archive() as a:
            d = a.execute("SELECT decision_id, issues, holdings, raw_sha256 FROM decisions WHERE court=? AND case_no=? AND decision_date=?",
                          (court, case_no, date)).fetchone()
            if not d or not self._may_serve(a, d[3]):
                return None
            units, total = [], 0
            rows = a.execute("SELECT issue_id, item_no, question, holding, opinion_type, aligned FROM issue_units "
                             "WHERE decision_id=? ORDER BY item_no", (d[0],)).fetchall()
            total = len({r[1] for r in rows})
            info = self.laws.get(law) if law else None
            if info and sort is not None:
                want = article_name(*divmod(sort, 100))
                hit = {r[0] for r in rows if a.execute(
                    "SELECT 1 FROM issue_articles WHERE issue_id=? AND statute_id=? AND article=?",
                    (r[0], info["law_id"], want)).fetchone()}
                rows = [r for r in rows if r[0] in hit] or rows
            aligned = all(r[5] for r in rows)
            for r in rows:
                units.append({"no": r[1], "question": r[2], "holding": r[3], "opinion": r[4]})
        with self._ix.get() as c:
            row = self.find_decision(court, case_no, date)
            link = self._linker(c, set(self._nos(row)) if row else {case_no}, date)
            if units and aligned and any(u["holding"] for u in units):
                for u in units:
                    for k in ("question", "holding"):
                        u[f"{k}_refs"] = link(u[k] or "")
                        to_utf16(u[k] or "", u[f"{k}_refs"])
                return {"units": units, "total_units": total}
            out = {"units": [], "issues": d[1], "holdings": d[2], "total_units": total,
                   "issues_refs": link(d[1] or ""), "holdings_refs": link(d[2] or "")}
            for k in ("issues", "holdings"):
                to_utf16(out[k] or "", out[f"{k}_refs"])
            return out

    def _linker(self, c, own: set[str], decided: str):
        """글에서 누를 수 있는 조문과 판례를 찾는 함수. 같은 판례 안에서는 찾은 것을 기억한다."""
        known: dict[str, bool] = {}
        # 판례가 난 뒤에 조문 번호가 통째로 바뀐 법이면 참조에 '옛 조문' 표시를 단다
        moved = {n for n, i in self.laws.items() if i["renumbered_on"] and decided < i["renumbered_on"]}

        def exists(no: str) -> bool:
            if no not in known:
                known[no] = no not in own and c.execute("SELECT 1 FROM case_nos WHERE case_no=? LIMIT 1", (no,)).fetchone() is not None
            return known[no]

        def link(text: str) -> list[dict]:
            refs = [x for x in (self._resolve_ref(c, f, 0) for f in find_refs(text, self.names, None)) if x]
            for x in refs:
                if x["law"] in moved:
                    x["old"] = True
            for x in find_cases(text):
                if exists(x["case_no"]):
                    one = self._meant(x["case_no"], decided, text) if x["case_no"] in self._twins else []
                    if len(one) == 1:                             # 어느 판결인지 날짜로 정해지면 시트가 그 판결을 바로 연다
                        x.update(self._card(c, c.execute("SELECT * FROM decisions WHERE rid=?", (one[0][0]["rid"],)).fetchone()))
                    refs.append(x)
            refs.sort(key=lambda x: x["s"])
            clean, end = [], 0
            for x in refs:
                if x["s"] >= end:
                    clean.append(x)
                    end = x["e"]
            return clean

        return link

    def decision(self, court: str, case_no: str, date: str) -> dict | None:
        r = self.find_decision(court, case_no, date)
        if r is None:
            return None
        with self._ix.get() as c:
            out = self._card(c, r)
            nos = self._nos(r)
            out["changed_by"] = self._changed(c, r)
            if not self.archive_path.exists():
                out.update(sections=[], missing_body=True, archive_missing=True)
                return out
            with self._archive() as a:
                row = a.execute("SELECT body, source_url, disposition, decision_type, gazette_ref, decision_id, raw_sha256 FROM decisions "
                                "WHERE court=? AND case_no=? AND decision_date=?", (court, case_no, date)).fetchone()
                if row is None or not self._may_serve(a, row[6]):
                    out["sections"], out["missing_body"] = [], True
                    return out
                opinions = a.execute("SELECT opinion_type, about, authors, start FROM decision_opinions WHERE decision_id=? ORDER BY ord",
                                     (row[5],)).fetchall()
                turned = a.execute("SELECT DISTINCT dst_case_no, edge_type FROM citation_edges WHERE src_id=? "
                                   "AND edge_type IN ('overrules','modifies') ORDER BY 1, 2 DESC", (row[5],)).fetchall()
                citing, hidden, earlier = self._citing(c, a, r)
            out.update(source_url=row[1], disposition=row[2], result=case_card.outcome(row[2], row[0]), dtype=row[3], gazette_ref=row[4])
            out["unsplit_opinions"] = not opinions and bool(row[0])      # 원본에 의견의 경계가 없다. 전원일치라는 뜻이 아니다
            out["cited_by"] = {"total": len(citing), "hidden": hidden, "earlier": earlier}
            if court == constitutional.COURT:                        # 바꾼 쪽에서도 같은 표를 보인다
                known = {x[0] for x in turned}
                turned = [*turned, *((old, "modifies") for no in nos for old in constitutional.REVERSES.get(no, ()) if old not in known)]
            out["changes"] = self._changes(c, turned, date, row[0])
            out.update(self._body(c, row[0], set(nos), date, opinions))
        return out

    def _changes(self, c, turned, decided: str, body: str) -> list[dict]:
        """이 판결이 바꾸거나 폐기한 옛 판례. 색인에 없으면 번호만 보인다."""
        out: dict[object, dict] = {}
        for no, how in turned:
            if no in self._twins:
                rows = self._meant(no, decided, body)
            else:
                rows = [(dict(d), False) for d in c.execute("SELECT d.rid, d.court, d.case_no, d.decided FROM case_nos n JOIN decisions d "
                                                           "USING(rid) WHERE n.case_no=? AND d.decided<=?", (no, decided))]
            word = "폐기" if how == "overrules" else "변경"
            for t, maybe in rows:
                out.setdefault(t["rid"], {"court": t["court"], "case_no": t["case_no"], "date": t["decided"], "how": word, "maybe": maybe})
            if not rows:
                out.setdefault(no, {"case_no": no, "how": word})
        return list(out.values())

    # ── 이 판례를 인용한 판례 ─────────────────────────────────
    def _citing(self, c, a, r) -> tuple[list[tuple[sqlite3.Row, bool]], int, int]:
        """인용한 판례를 중요한 순서(색인의 행 번호)로, 모호한지와 함께.

        뒤의 두 수는 출처를 확인 못 한 사본의 수와, 이 판례보다 먼저 나서 후속 판례가 아닌 것의 수다.
        """
        nos = self._nos(r)
        found: dict[int, tuple[sqlite3.Row, bool]] = {}
        early: set[int] = set()
        for src, no in a.execute(f"SELECT DISTINCT src_id, dst_case_no FROM citation_edges WHERE dst_case_no IN ({','.join('?' * len(nos))})", nos):
            d = self._by_src(c, src)
            if d is None or src == r["src_id"]:
                continue
            # 원본 DB 가 바뀌었을 수 있으니 법원·선고일을 맞춰 보고, 뺀 출처의 판례는 수로도 세지 않는다
            now = a.execute("SELECT court, decision_date, raw_sha256 FROM decisions WHERE decision_id=?", (src,)).fetchone()
            if not now or (now[0], now[1]) != (d["court"], d["decided"]) or not self._may_serve(a, now[2]):
                continue
            if d["decided"] == r["decided"] and set(self._nos(d)) & set(nos):
                continue                                       # 같은 판결이 두 번 실린 사본이다
            maybe = False
            if no in self._twins:
                body = a.execute("SELECT body FROM decisions WHERE decision_id=?", (src,)).fetchone()[0]
                fit = [m for t, m in self._meant(no, d["decided"], body) if t["rid"] == r["rid"]]
                if not fit and d["decided"] >= r["decided"]:
                    continue                                   # 번호가 같은 다른 판결을 인용했다
                maybe = bool(fit and fit[0])
            if d["decided"] < r["decided"]:
                early.add(src)
                continue
            found[src] = (d, maybe and found.get(src, (None, True))[1])
        rows = sorted((x for x in found.values() if not x[0]["unverified"]), key=lambda x: x[0]["rid"])
        return rows, len(found) - len(rows), len(early)

    def cited_by(self, court: str, case_no: str, date: str, order: str = "weight", start: int = 0, limit: int = 10) -> dict | None:
        """후속 판례 목록과, 그 판례가 이 판례를 끌어 쓴 문장. 문장은 원본에서 오려 낸 그대로다."""
        r = self.find_decision(court, case_no, date)
        if r is None:
            return None
        if not self.archive_path.exists():
            return {"items": [], "total": 0, "hidden": 0, "earlier": 0, "next": None, "archive_missing": True}
        with self._ix.get() as c, self._archive() as a:
            nos = self._nos(r)
            rows, hidden, earlier = self._citing(c, a, r)
            if order == "new":
                rows.sort(key=lambda x: x[0]["decided"], reverse=True)
            items = []
            for d, maybe in rows[start:start + limit]:
                how = {t for (t,) in a.execute(f"SELECT edge_type FROM citation_edges WHERE src_id=? AND dst_case_no IN ({','.join('?' * len(nos))})", (d["src_id"], *nos))}
                said = a.execute(f"SELECT proposition, opinion_type FROM citation_contexts WHERE src_id=? AND dst_case_no IN ({','.join('?' * len(nos))}) "
                                 "ORDER BY opinion_type NOT IN ('법정의견','다수의견'), start", (d["src_id"], *nos)).fetchall()
                items.append({**self._card(c, d), "how": "폐기" if "overrules" in how else "변경" if "modifies" in how else None, "maybe": maybe,
                              "said": said[0][0] if said else None, "opinion": said[0][1] if said else None, "times": len(said)})
        return {"items": items, "total": len(rows), "hidden": hidden, "earlier": earlier,
                "next": start + limit if start + limit < len(rows) else None}

    # ── 판례 본문의 짜임 ──────────────────────────────────────
    def _body(self, c, body: str, own: set[str], decided: str, opinions: list) -> dict:
        sections = _split_body(body, opinions)
        link = self._linker(c, own, decided)
        outline: list[dict] = []
        many = sum(o[0] in LAW_OPINIONS for o in opinions) < len(opinions)
        units = holding_units([p["text"] for s in sections if s["kind"] == "holding" for p in s["paras"]])
        reasons = [(p, s["law"]) for s in sections if s["kind"] in ("reason", "opinion") for p in s["paras"]]
        for (p, _), keys in zip(reasons, match_keys(units, [(p["text"], law) for p, law in reasons])):
            if keys:
                p["keys"] = keys
        for i, s in enumerate(sections):
            heads = Outline()
            if s["kind"] == "opinion":
                outline.append({"t": "opinion", "lv": 0, "label": s["title"], "sec": i, "p": 0, "s": 0})
            for k, p in enumerate(s["paras"]):
                text = p["text"]
                p["refs"] = link(text)
                if s["kind"] in ("reason", "opinion", "holding"):
                    signs = find_signals(text)
                    if signs:
                        p["signs"] = signs
                veils = answer_veils(text) if s["kind"] == "issue" else predicate_veils(text) if s["kind"] == "holding" else None
                if veils:
                    p["veils"] = veils
                if s["kind"] not in ("reason", "opinion"):
                    continue
                head = heads.feed(text)
                if not opinions and (m := OPINION_HEAD.match(text)):
                    head = (head[0] if head else 0, m[0])                                   # 의견의 경계가 없는 결정도 목차에서 반대의견을 찾을 수 있게 한다
                if head and not (s["kind"] == "opinion" and k == 0):
                    outline.append({"t": "head", "lv": head[0] + (s["kind"] == "opinion"), "label": head[1], "sec": i, "p": k, "s": 0})
                zones = find_zones(text) if s["law"] else []
                if zones:
                    p["zones"] = zones
                    if head and zones[0]["s"] <= 8 and outline[-1]["t"] == "head":
                        outline[-1]["zone"] = zones[0]["k"]            # 제목 줄이 곧 원심 이야기면 한 줄로 합친다
                        zones = zones[1:]
                    outline += [{"t": z["k"], "lv": len(heads.stack), "label": head_label(text[z["s"]:z["e"]]), "sec": i, "p": k,
                                 "s": utf16_at(text, z["s"])} for z in zones]
        for s in sections:
            for p in s["paras"]:
                to_utf16(p["text"], [x for name in ("refs", "keys", "signs", "veils", "zones") for x in p.get(name, ())])
        return {"sections": sections, "outline": outline, "many_opinions": many,
                "units": [{"label": u["label"], "opinion": u["opinion"]} for u in units]}


# 헌법재판소 결정은 【이 유】 대신 [이 유] 로 적힌 것이 많다
_SECTION = re.compile(r"^(?:【\s*([^】]{1,40}?)\s*】|\[\s*(주\s*문|이\s*유)\s*\])\s*(.*)$", re.S)
_MIDLINE = re.compile(rf"(?<=[^\s“‘「『\"'])(?=【\s*(?:이\s*유|주\s*문)\s*】|{BRACKET_HEAD})")     # 줄 가운데 붙은 【이 유】
_KINDS = {"판시사항": "issue", "판결요지": "holding", "결정요지": "holding", "이유": "reason", "주문": "order"}


def _cut(raw: str) -> list[tuple[str, int]]:
    """한 줄을 (글, 원문에서 차지한 길이) 로. 보통은 그대로 하나다. 줄바꿈 없이 이어진 긴 글만 번호와 문장 끝에서 나눈다."""
    cuts = sorted({0, *(m.start() for m in _MIDLINE.finditer(raw)), *flat_cuts(raw), len(raw)})
    parts = [(raw[a:b], b - a) for a, b in zip(cuts, cuts[1:])] or [("", 0)]
    return parts[:-1] + [(parts[-1][0], parts[-1][1] + 1)]


def _split_body(body: str, opinions: list) -> list[dict]:
    """본문을 【제목】과 의견의 시작 자리에서 나눈다. 글은 앞뒤 빈칸만 뗀다.

    맨 앞의 '# 제목' 과 '출처:' 줄은 화면 머리에 따로 나오므로 뺀다. 본문 속에서 '# ' 로 시작하는 줄은 판결의 글이다.
    """
    starts = [o for o in opinions if o[0] not in LAW_OPINIONS]
    many = bool(starts)
    lead = next((o[0] for o in opinions if o[0] in LAW_OPINIONS), None)
    out: list[dict] = []
    now: dict = {"head": "", "kind": "", "law": True, "paras": []}

    def turn(head: str, kind: str, **more) -> None:
        nonlocal now
        if now["paras"]:
            out.append(now)
        now = {"head": head, "kind": kind, "law": True, "paras": [], **more}

    at, front = 0, True
    lines = [x for raw in body.split("\n") for x in _cut(raw)]
    for raw, step in lines:
        here, at = at, at + step
        line = raw.strip()
        if not line:
            continue
        if front and line.startswith(("# ", "출처: http")):
            front = line.startswith("# ")                    # 머리는 출처 줄에서 끝난다
            continue
        m = _SECTION.match(line)
        front = front and not m
        if m:
            head = re.sub(r"\s+", " ", m[1] or m[2])
            turn(head, _KINDS.get(head.replace(" ", ""), ""))
            line = m[3]
        while starts and here + len(raw) >= starts[0][3] + 1:
            kind, about, authors, _ = starts.pop(0)
            who = f"{about + '에 대한 ' if about else ''}{kind}"
            turn(kind, "opinion", title=who, authors=authors)
            now["law"] = False
        if line:
            now["paras"].append({"text": line})
    turn("", "")
    if not any(s["kind"] == "reason" for s in out):
        for s in out:
            if s["head"].replace(" ", "") == "전문" and len(s["paras"]) > 1:
                s["kind"] = "reason"
    if many and lead:
        for s in out:
            if s["kind"] == "reason":
                s["title"] = lead
                break
    return out


def heat(cases: int) -> int:
    """연결된 판례 수를 0–5 단계로. 1, 5, 25, 125, 625건에서 한 단계씩 오른다."""
    return sum(cases >= n for n in (1, 5, 25, 125, 625))


_LINE_MARK = re.compile(r"\s*([①-⑳㉑-㉟]|\d{1,3}(?:의\d+)?\.|[가-하]\.)")


def compare(old: str, new: str) -> list[dict]:
    """두 글을 줄(항·호)끼리 맞춘 뒤 바뀐 줄만 어절 단위로 대어 본다.

    조각의 t 를 이으면 원문 그대로다. 줄은 {'old': [...]|None, 'new': [...]|None}, 바뀐 조각에는 x 가 붙는다.
    """
    a, b = old.replace("\r", "").split("\n"), new.replace("\r", "").split("\n")
    out: list[dict] = []
    for op, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out += [{"old": [{"t": x}], "new": [{"t": x}]} for x in a[i:j]]
            continue
        left, right = a[i:j], b[k:m]
        while left or right:
            # 같은 번호를 단 줄끼리 맞춘다. 저쪽에 짝이 없으면 지운 줄이나 새 줄이다
            x, y = (_mark(side[0]) if side else None for side in (left, right))
            x_later, y_later = x in map(_mark, right), y in map(_mark, left)
            if left and right and (x == y or not (x_later or y_later)):
                out.append(_words(left.pop(0), right.pop(0)))
            elif left and not (right and x_later):
                out.append({"old": [{"t": left.pop(0), "x": True}], "new": None})
            else:
                out.append({"old": None, "new": [{"t": right.pop(0), "x": True}]})
    return out


def _mark(line: str) -> str | None:
    m = _LINE_MARK.match(line)
    return m[1] if m else None


def _words(old: str, new: str) -> dict:
    a, b = re.findall(r"\s*\S+|\s+$", old), re.findall(r"\s*\S+|\s+$", new)
    left, right = [], []
    for op, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        x, y = "".join(a[i:j]), "".join(b[k:m])
        if op == "replace":                                    # 조사나 숫자만 바뀌었으면 그 글자만 짚는다
            n = min(len(x), len(y))
            head = next((p for p in range(n) if x[p] != y[p]), n)
            tail = next((p for p in range(n - head) if x[-1 - p] != y[-1 - p]), n - head)
            for side, z in ((left, x), (right, y)):
                side += [{"t": z[:head]}, {"t": z[head:len(z) - tail], "x": True}, {"t": z[len(z) - tail:]}]
        else:
            left.append({"t": x, "x": True} if op == "delete" else {"t": x})
            right.append({"t": y, "x": True} if op == "insert" else {"t": y})
    return {"old": [p for p in left if p["t"]], "new": [p for p in right if p["t"]]}


def snippet(text: str, terms: list[str], width: int = 110) -> list[dict]:
    """맞은 곳 둘레를 잘라 {'t', 'hit'} 조각으로 준다. HTML 을 만들지 않는다."""
    pos = [i for i, ch in enumerate(text) if squash(ch)]
    flat = "".join(squash(text[i]) for i in pos)
    if len(flat) != len(pos):
        return [{"t": text[:width]}]
    spans = []
    for t in terms:
        at = flat.find(t)
        while at >= 0 and len(spans) < 40:
            spans.append((pos[at], pos[at + len(t) - 1] + 1))
            at = flat.find(t, at + len(t))
    if not spans:
        return [{"t": text[:width] + ("…" if len(text) > width else "")}]
    spans.sort()
    start = max(0, spans[0][0] - 24) if len(text) > width else 0
    end = min(len(text), start + width)
    out, at = [{"t": "…"}] if start else [], start
    for s, e in spans:
        if s < at or e > end:
            continue
        if s > at:
            out.append({"t": text[at:s]})
        out.append({"t": text[s:e], "hit": True})
        at = e
    out.append({"t": text[at:end] + ("…" if end < len(text) else "")})
    return out
