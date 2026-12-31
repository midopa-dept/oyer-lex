#!/usr/bin/env python3
"""legal_archive.db(읽기 전용) → data/law_search.local.sqlite.

담는 것: 오늘 시행 중이거나 앞으로 시행될 조문, 판례의 목록 정보와 두 글자 색인, 조문 → 판례 연결,
변경 판결 표시. 판례 본문은 옮기지 않고 볼 때마다 원본에서 읽는다.

결정의 행 번호는 우선순위 순서다(전원합의체, 공보 게재, 인용 수). 그래서 검색이 행 번호 순으로
흐르기만 하면 중요한 것이 먼저 나온다.

public-clean(기본값): 재배포 조건이 확인된 출처(PUBLIC_SOURCES)의 원문이 없는 판례는 넣지 않는다.
그런 판례에서 나온 인용 수, 조문 연결, 변경 표시도 넣지 않는다.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import time
import zlib
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path

import config
import pair_swap
from legal_outline import CORE_OUTLINES, build_sections, read_headings
from legal_text import (CORE_LAWS, DELETED, RENUMBERED_ON, SUB_LIMIT, LawNames, article_sort, bigrams, find_refs,
                        law_key, mark_applies, para_number, split_article)

SCHEMA_VERSION = "7"
UNVERIFIED_SOURCE = "hf/prec"   # 데이터셋 표기가 openrail 이라 재배포 조건이 확인되지 않았다
# public-clean 에 넣을 수 있는 원문 출처. 여기 없는 출처는 모두 뺀다(모르면 빼는 쪽).
PUBLIC_SOURCES = frozenset({
    "law.go.kr", "law.go.kr/prec", "law.go.kr/detc", "law.go.kr/prec-list", "law.go.kr/detc-list",
    "law.go.kr/law", "law.go.kr/law-list",
    "legacy/base/prec", "legacy/sc_bulk", "legacy/cc_bulk",        # 국가법령정보센터에서 받은 옛 수집본
    "legacy/base/law", "legacy/extra/law",
    "legacy/legalize-kr-prec",                                     # 판결문은 공공저작물, 구조·메타데이터는 MIT
    "hf/detc",                                                     # CC-BY-4.0
})

SCHEMA = """
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE laws(law_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
  repealed_on TEXT, renumbered_on TEXT, rank INTEGER NOT NULL, articles INTEGER NOT NULL DEFAULT 0);
CREATE TABLE law_alias(alias TEXT PRIMARY KEY, name TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE articles(rid INTEGER PRIMARY KEY, law_id INTEGER NOT NULL, sort INTEGER NOT NULL,
  article TEXT NOT NULL, title TEXT, body TEXT NOT NULL, effective_from TEXT NOT NULL, effective_to TEXT,
  law_no TEXT, lapses_on TEXT, UNIQUE(law_id, sort, effective_from));
CREATE VIRTUAL TABLE articles_fts USING fts5(title, body, content='', tokenize='unicode61', detail='full');
CREATE TABLE sections(law_id INTEGER NOT NULL, ord INTEGER NOT NULL, level INTEGER NOT NULL, label TEXT NOT NULL,
  path TEXT NOT NULL, start_sort INTEGER NOT NULL, end_sort INTEGER NOT NULL, PRIMARY KEY(law_id, ord)) WITHOUT ROWID;
CREATE TABLE xrefs(law_id INTEGER NOT NULL, sort INTEGER NOT NULL, plain INTEGER NOT NULL, rid INTEGER NOT NULL,
  p INTEGER NOT NULL, s INTEGER NOT NULL, e INTEGER NOT NULL, PRIMARY KEY(law_id, sort, plain, rid)) WITHOUT ROWID;
CREATE TABLE stats(law_id INTEGER NOT NULL, sort INTEGER NOT NULL, cases INTEGER NOT NULL, refs INTEGER NOT NULL,
  versions INTEGER NOT NULL, PRIMARY KEY(law_id, sort)) WITHOUT ROWID;
CREATE TABLE decisions(rid INTEGER PRIMARY KEY, src_id INTEGER NOT NULL, court TEXT NOT NULL, case_no TEXT NOT NULL,
  case_name TEXT, decided TEXT NOT NULL, dtype TEXT, en_banc INTEGER NOT NULL, gazette INTEGER NOT NULL,
  cited INTEGER NOT NULL, unverified INTEGER NOT NULL, issue TEXT, has_text INTEGER NOT NULL);
CREATE TABLE case_nos(case_no TEXT NOT NULL, rid INTEGER NOT NULL, PRIMARY KEY(case_no, rid)) WITHOUT ROWID;
CREATE VIRTUAL TABLE decisions_fts USING fts5(name, issues, holdings, content='', tokenize='unicode61', detail='full');
CREATE TABLE links(law_id INTEGER NOT NULL, sort INTEGER NOT NULL, moved INTEGER NOT NULL, rid INTEGER NOT NULL,
  old INTEGER NOT NULL, question TEXT, PRIMARY KEY(law_id, sort, moved, rid)) WITHOUT ROWID;
CREATE TABLE changed(case_no TEXT NOT NULL, by_rid INTEGER NOT NULL, how TEXT NOT NULL, note TEXT,
  PRIMARY KEY(case_no, by_rid)) WITHOUT ROWID;
"""


def open_archive(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(config.db_uri(path, "mode=ro&immutable=1"), uri=True, check_same_thread=False)
    try:
        con.execute("PRAGMA query_only=1")
    except BaseException:
        con.close()
        raise
    return con


def public_hashes(con: sqlite3.Connection, exclude_ids=()) -> set[str]:
    """재배포할 수 있는 출처에 실려 있는 원문의 해시."""
    skip = {int(i) for i in exclude_ids}
    ok = [i for i, code in con.execute("SELECT source_id, code FROM sources") if code in PUBLIC_SOURCES and i not in skip]
    out: set[str] = set()
    for i in ok:
        out.update(h for (h,) in con.execute("SELECT raw_sha256 FROM raw_documents WHERE source_id=?", (i,)))
    return out


def stat_mark(path: Path) -> tuple[int, int, int]:
    """파일을 건드렸는지 보는 값. 만드는 동안 바뀌었는지, 연결을 다시 열지에 쓴다."""
    st = path.stat()
    return st.st_ino, st.st_size, st.st_mtime_ns


SAMPLE, SAMPLES = 1 << 16, 48


@functools.lru_cache(maxsize=16)
def _sampled(path: str, mark: tuple[int, int, int]) -> str:
    size = mark[1]
    h = hashlib.sha256(str(size).encode())
    with open(path, "rb") as f:
        if size <= SAMPLE * SAMPLES:
            h.update(f.read())
        else:
            for i in range(SAMPLES):
                f.seek((size - SAMPLE) * i // (SAMPLES - 1))
                h.update(f.read(SAMPLE))
    return f"{size}:{h.hexdigest()[:32]}"


def fingerprint(path: Path) -> str:
    """내용으로 만든 지문: 크기와, 머리부터 꼬리까지 고르게 뽑은 3MB 의 해시.

    복사하거나 내려받아 고친 시각만 달라진 파일은 같은 것으로 본다. SQLite 는 쓸 때마다 첫 쪽의 변경 횟수를 올리므로
    크기가 그대로인 수정도 머리에서 드러난다. 파일을 건드리지 않은 동안에는 다시 읽지 않는다.
    """
    return _sampled(str(Path(path).absolute()), stat_mark(path))


def outdated(index: Path) -> dict | None:
    """index 가 없거나 옛 형식이면 다시 만들 때 쓸 설정, 아니면 None. 옛 색인의 공개 범위를 그대로 잇는다.

    색인으로 읽히지 않는 파일은 무엇인지 모르므로 덮지 않는다(None). 까닭은 서버가 열 때 알린다.
    """
    if not index.exists():
        return {}
    with contextlib.closing(sqlite3.connect(config.db_uri(index, "mode=ro"), uri=True)) as con:
        try:
            meta = dict(con.execute("SELECT k, v FROM meta"))
        except sqlite3.Error:
            return None
    if "schema" not in meta or meta.get("schema") == SCHEMA_VERSION:
        return None
    return {"public_clean": meta.get("public_clean", "1") != "0",
            "exclude_source_ids": [int(x) for x in meta.get("excluded_source_ids", "").split(",") if x.isdigit()]}


def build(archive: Path, out: Path, today: str, say=print, public_clean: bool = True, exclude_source_ids=()) -> dict:
    """out 옆에 만든 뒤 한 번에 바꾼다. 실패하면 있던 out 은 그대로다."""
    config.check_distinct(원본=archive, 색인=out, 학습기록=config.STUDY_DB)
    pair_swap.recover(out, say)                  # 끊긴 갱신이 남긴 일지가 새 색인을 뒤늦게 덮지 않게 먼저 정리한다
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(f"{out}.building.{os.getpid()}")
    try:
        meta = build_into(archive, tmp, today, say, public_clean, exclude_source_ids)
        pair_swap.fsync_file(tmp)
        os.replace(tmp, out)
        pair_swap.fsync_dir(out.parent)
    finally:
        for p in (tmp, Path(f"{tmp}-journal")):
            p.unlink(missing_ok=True)
    return meta


def build_into(archive: Path, tmp: Path, today: str, say=print, public_clean: bool = True, exclude_source_ids=()) -> dict:
    """새 색인 파일 tmp 를 만든다. 바꿔 끼우는 일은 부른 쪽이 한다."""
    t0 = time.time()
    config.check_distinct(원본=archive, 임시색인=tmp)
    for p in (tmp, Path(f"{tmp}-journal")):
        p.unlink(missing_ok=True)
    exclude_source_ids = sorted({int(i) for i in exclude_source_ids})
    with contextlib.closing(open_archive(archive)) as src:
        before = stat_mark(archive)
        with contextlib.closing(sqlite3.connect(tmp)) as db:
            meta = _fill(src, db, fingerprint(archive), today, say, public_clean, exclude_source_ids, t0)
    if stat_mark(archive) != before:
        raise RuntimeError("색인을 만드는 동안 원본 DB 가 바뀌었다. 다시 돌린다.")
    meta["bytes"] = tmp.stat().st_size
    return meta


def _fill(src: sqlite3.Connection, db: sqlite3.Connection, mark: str, today: str, say, public_clean: bool,
          exclude_source_ids: list[int], t0: float) -> dict:
    db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-200000;" + SCHEMA)

    # 법과 조문
    core = {n: i for i, n in enumerate(CORE_LAWS)}
    renum = {n: d for n, d in src.execute(
        "SELECT s.name, max(v.effective_from) FROM statute_versions v JOIN statutes s USING(statute_id) "
        "WHERE v.revision_kind='전부개정' AND v.effective_from<=? GROUP BY 1", (today,))}
    renum = {**RENUMBERED_ON, **renum}
    laws = sorted(src.execute("SELECT statute_id, name, kind, repealed_on FROM statutes"),
                  key=lambda r: (core.get(r[1], 999), r[2] != "법률", r[1]))
    db.executemany("INSERT INTO laws(law_id,name,kind,repealed_on,renumbered_on,rank) VALUES(?,?,?,?,?,?)",
                   [(i, n, k, rep, renum.get(n), rank) for rank, (i, n, k, rep) in enumerate(laws)])
    db.executemany("INSERT INTO law_alias VALUES(?,?)", src.execute(
        "SELECT a.alias_key, s.name FROM statute_names a JOIN statutes s USING(statute_id)").fetchall())
    nicknames = _official_names(src, db, laws)
    law_rank = {i: rank for rank, (i, *_ ) in enumerate(laws)}
    # 폐지되지 않은 법인데 마지막 판이 어느 날로 닫히고, 그날 이후에 시작하는 판이 그 법에 하나도 없으면 새 판을 아직 받지 못한 것이다.
    # 닫힌 날을 effective_to 가 아니라 lapses_on 에 적어, 그날이 지나도 조문이 사라지지 않고 화면이 '시행일 경과' 를 붙이게 한다.
    # 그 법에 뒤의 판이 있는데 이 조문만 없으면 개정으로 없어진 조문이므로 되살리지 않는다.
    # 조문을 없애기만 한 개정은 새로 시작하는 조문이 없으므로, 받은 판의 시행일을 적은 표가 있으면 그것도 본다.
    received = " UNION ALL SELECT statute_id, effective_from FROM statute_editions" if _has_editions(src) else ""
    rows = src.execute(
        "WITH law AS (SELECT statute_id, max(effective_from) newest FROM (SELECT statute_id, effective_from FROM statute_versions" + received + ") GROUP BY 1), "
        "art AS (SELECT statute_id, sort, max(effective_from) last FROM statute_versions GROUP BY 1, 2), "
        "v AS (SELECT x.*, CASE WHEN s.repealed_on IS NULL AND x.effective_from=art.last AND law.newest<x.effective_to "
        "THEN x.effective_to END lapses_on FROM statute_versions x JOIN statutes s USING(statute_id) JOIN law USING(statute_id) "
        "JOIN art ON art.statute_id=x.statute_id AND art.sort=x.sort) "
        "SELECT statute_id, sort, article, title, body, effective_from, CASE WHEN lapses_on IS NULL THEN effective_to END, law_no, lapses_on "
        "FROM v WHERE effective_to IS NULL OR effective_to>? OR lapses_on IS NOT NULL", (today,)).fetchall()
    rows.sort(key=lambda r: (law_rank[r[0]], r[1], r[5]))
    astral = 0
    for rid, r in enumerate(rows, 1):
        title = None if not r[3] or r[3] == "None" else r[3]
        body = r[4]
        astral += any(ord(c) > 0xFFFF for c in body)
        db.execute("INSERT INTO articles VALUES(?,?,?,?,?,?,?,?,?,?)", (rid, r[0], r[1], r[2], title, body, *r[5:9]))
        text = "\n".join(p["text"] for p in split_article(r[2], title, body))
        db.execute("INSERT INTO articles_fts(rowid,title,body) VALUES(?,?,?)", (rid, bigrams(title or ""), bigrams(text)))
    db.execute("UPDATE laws SET articles=(SELECT count(DISTINCT sort) FROM articles a WHERE a.law_id=laws.law_id)")
    say(f"조문 {len(rows)}개, 법 {len(laws)}개 ({time.time()-t0:.1f}s)")

    outlines = _outlines(src, db, laws, rows, today)
    names = LawNames.build([n for _, n, *_ in laws], db.execute("SELECT alias, name FROM law_alias").fetchall())
    refs = _cross_refs(db, laws, rows, today, names)
    say(f"편·장·절이 있는 법 {outlines['outlined_laws']}개, 조문끼리의 참조 {refs}개 ({time.time()-t0:.1f}s)")

    # 판례: 우선순위를 정한 뒤 그 순서로 넣는다
    unverified = {h for (h,) in src.execute(
        "SELECT raw_sha256 FROM raw_documents WHERE source_id IN (SELECT source_id FROM sources WHERE code=?)",
        (UNVERIFIED_SOURCE,))}
    excluded: set[int] = set()
    excluded_openrail = 0
    if public_clean:
        ok = public_hashes(src, exclude_source_ids)
        for i, sha in src.execute("SELECT decision_id, raw_sha256 FROM decisions"):
            if sha not in ok:
                excluded.add(i)
                excluded_openrail += sha in unverified
        unverified = set()
    cited: dict[str, int] = {}
    for dst, i in src.execute("SELECT DISTINCT dst_case_no, src_id FROM citation_edges"):
        if i not in excluded:
            cited[dst] = cited.get(dst, 0) + 1
    nos: dict[int, list[str]] = {}
    for no, i in src.execute("SELECT case_no, decision_id FROM decision_case_nos"):
        if i not in excluded:
            nos.setdefault(i, []).append(no)
    dec = []
    for i, court, no, date, enb, gaz, panel, sha in src.execute(
            "SELECT decision_id, court, case_no, decision_date, is_en_banc, in_gazette, panel, raw_sha256 FROM decisions"):
        if i in excluded:
            continue
        n = max((cited.get(c, 0) for c in nos.get(i, [no])), default=0)
        full = panel == "전원재판부"
        dec.append((sha in unverified, not enb, not (gaz or full), -n, _desc(date), i, n))
    dec.sort()
    rid_of = {d[5]: k for k, d in enumerate(dec, 1)}
    info = {d[5]: (int(d[0]), d[6]) for d in dec}
    batch_d, batch_f = [], []
    for i, court, no, name, date, dtype, enb, gaz, issues, holdings in src.execute(
            "SELECT decision_id, court, case_no, case_name, decision_date, decision_type, is_en_banc, in_gazette, "
            "issues, holdings FROM decisions"):
        if i in excluded:
            continue
        rid, (unv, n) = rid_of[i], info[i]
        batch_d.append((rid, i, court, no, name, date, dtype, enb, int(gaz or 0), n, unv,
                        (issues or holdings or "")[:320] or None, int(bool(issues or holdings))))
        if not unv:
            batch_f.append((rid, bigrams(name or ""), bigrams(issues or ""), bigrams(holdings or "")))
    batch_d.sort()
    batch_f.sort()
    db.executemany("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", batch_d)
    db.executemany("INSERT INTO decisions_fts(rowid,name,issues,holdings) VALUES(?,?,?,?)", batch_f)
    db.executemany("INSERT OR IGNORE INTO case_nos VALUES(?,?)",
                   [(c, rid_of[i]) for i, cs in nos.items() for c in cs])
    say(f"판례 {len(batch_d)}건, 검색 대상 {len(batch_f)}건 ({time.time()-t0:.1f}s)")

    # 조문 → 판례. moved=1: 조문 번호가 통째로 바뀌기 전에 난 판례, old=1: 구법을 인용한 판례
    renum_id = {i: renum[n] for i, n, *_ in laws if n in renum}
    best: dict[tuple[int, int, int], tuple[int, int, str]] = {}
    for law_id, art, old, did, item, question in src.execute(
            "SELECT a.statute_id, a.article, a.old_law_before IS NOT NULL, u.decision_id, u.item_no, u.question "
            "FROM issue_articles a JOIN issue_units u USING(issue_id) WHERE a.statute_id IS NOT NULL"):
        srt = _sort_of(art)
        if srt is None or did in excluded:
            continue
        key = (law_id, srt, rid_of[did])
        cand = (int(old), item, question[:220])
        if key not in best or cand < best[key]:
            best[key] = cand
    db.executemany("INSERT INTO links VALUES(?,?,?,?,?,?)", sorted(
        (l, s, int(l in renum_id and -dec[r - 1][4] < int(renum_id[l].replace("-", ""))), r, o, q)
        for (l, s, r), (o, _, q) in best.items()))

    # 차례의 판례 밀도와 조문 머리의 건수. 화면에서 셀 때마다 묶지 않도록 미리 센다.
    # 부르는 조문의 수(refs)는 날마다 달라지므로 만든 날의 값만 남기고, 화면은 legal_db 가 그날로 다시 센다
    db.execute(
        "INSERT INTO stats SELECT a.law_id, a.sort, "
        "(SELECT count(*) FROM links l JOIN decisions d USING(rid) WHERE l.law_id=a.law_id AND l.sort=a.sort AND d.unverified=0), "
        "(SELECT count(*) FROM xrefs x JOIN articles v USING(rid) WHERE x.law_id=a.law_id AND x.sort=a.sort "
        "AND v.effective_from<=? AND (v.effective_to IS NULL OR v.effective_to>?)), 1 "
        "FROM (SELECT DISTINCT law_id, sort FROM articles) a", (today, today))
    db.executemany("UPDATE stats SET versions=? WHERE law_id=? AND sort=?", src.execute(
        "SELECT count(*), statute_id, sort FROM statute_versions GROUP BY statute_id, sort HAVING count(*)>1").fetchall())

    chg: dict[tuple[str, int], tuple[str, str | None]] = {}
    for did, dst, how, note in src.execute(
            "SELECT src_id, dst_case_no, edge_type, scope_note FROM citation_edges WHERE edge_type IN ('overrules','modifies')"):
        if did in excluded:
            continue
        key = (dst, rid_of[did])
        cur = chg.get(key)
        how = "폐기" if how == "overrules" or (cur and cur[0] == "폐기") else "변경"
        text = max([note or "", (cur[1] or "") if cur else ""], key=len)[:400]
        chg[key] = (how, text or None)
    db.executemany("INSERT INTO changed VALUES(?,?,?,?)", [(c, r, h, n) for (c, r), (h, n) in chg.items()])
    say(f"조문-판례 연결 {len(best)}개, 변경 표시 {len(chg)}개 ({time.time()-t0:.1f}s)")

    db.execute("INSERT INTO articles_fts(articles_fts) VALUES('optimize')")
    db.execute("INSERT INTO decisions_fts(decisions_fts) VALUES('optimize')")
    meta = {"schema": SCHEMA_VERSION, "built_on": today, "archive": mark, "articles": len(rows), "laws": len(laws),
            "decisions": len(batch_d), "searchable": len(batch_f), "links": len(best), "xrefs": refs, **outlines, "astral_articles": astral,
            "public_clean": int(public_clean), "excluded_openrail_decisions": excluded_openrail,
            "excluded_other_decisions": len(excluded) - excluded_openrail,
            "excluded_source_ids": ",".join(map(str, exclude_source_ids)),
            # 앞으로 시행될 조문의 날짜는 기준일이 아니다
            "statute_cutoff": max((r[5] for r in rows if r[5] <= today), default=""),
            "case_cutoff": max((d[5] for d in batch_d), default=""),
            "case_cutoffs": json.dumps(_court_cutoffs(batch_d), ensure_ascii=False),
            "official_nicknames": nicknames, "lapsing_articles": sum(r[8] is not None for r in rows),
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seconds": round(time.time() - t0, 1)}
    db.executemany("INSERT INTO meta VALUES(?,?)", [(k, str(v)) for k, v in meta.items()])
    db.execute("ANALYZE")
    db.commit()
    return meta


def _court_cutoffs(decisions: list) -> dict[str, str]:
    """법원마다 실린 가장 최근 선고일. 한 법원의 날짜가 다른 법원의 빈 달을 가리지 않게 따로 적는다."""
    last: dict[str, str] = {}
    for d in decisions:
        last[d[2]] = max(last.get(d[2], ""), d[5])
    return dict(sorted(last.items(), key=lambda x: (x[0] != "대법원", x[0] != "헌법재판소", x[0])))


_NICKNAME = re.compile(r"<법령명약칭>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</법령명약칭>", re.S)
_ENDS_LIKE_LAW = re.compile(r"(?:법|법률|령|규칙|규정|헌법|특례법)$")


def split_nicknames(text: str) -> list[str]:
    """'가법, 나법' 처럼 여럿을 적은 약칭을 나눈다. 가운뎃점은 나눈 조각이 모두 법 이름 꼴일 때만 나눈다."""
    out = []
    for part in re.split(r"[,/，]", html.unescape(text)):
        bits = [x.strip() for x in part.split("·")]
        out += bits if all(_ENDS_LIKE_LAW.search(x) for x in bits) else [part.strip()]
    return [re.sub(r"\s+", " ", x) for x in out if len(law_key(x)) > 1]


def _official_names(src: sqlite3.Connection, db: sqlite3.Connection, laws: list) -> int:
    """보관한 법령 원문의 <법령명약칭> 을 law_alias 에 더한다. 두 법이 같은 약칭을 쓰면 넣지 않는다."""
    if not all({"raw_sha256", "raw_zlib"} & {r[1] for r in src.execute(f"PRAGMA table_info({t})")} for t in ("statute_versions", "raw_documents")):
        return 0
    raw_of: dict[str, int] = {}
    for (source,) in src.execute("SELECT source_id FROM sources WHERE code='law.go.kr/law'").fetchall():
        raw_of.update((sha, i) for i, sha in src.execute("SELECT raw_id, raw_sha256 FROM raw_documents WHERE source_id=?", (source,)))
    name_of, seen = {i: n for i, n, *_ in laws}, set()
    want: dict[str, set[str]] = {}
    for law_id, sha in src.execute("SELECT statute_id, raw_sha256 FROM statute_versions GROUP BY 1, 2 ORDER BY 1, max(effective_from) DESC"):
        if law_id in seen or sha not in raw_of or law_id not in name_of:
            continue
        raw = src.execute("SELECT raw_zlib FROM raw_documents WHERE raw_id=?", (raw_of[sha],)).fetchone()[0]
        try:
            head = zlib.decompressobj().decompress(raw, 1 << 16).decode("utf-8", "ignore")       # 약칭은 맨 앞 <기본정보> 에 있다
        except zlib.error:
            continue
        m = _NICKNAME.search(head)
        if m and m[1].strip():
            seen.add(law_id)                                     # 이름이 바뀐 법은 새 원문의 약칭만 쓴다
            for nick in split_nicknames(m[1]):
                want.setdefault(law_key(nick), set()).add(name_of[law_id])
    real = {law_key(n) for n in name_of.values()}
    good = [(k, *names) for k, names in want.items() if len(names) == 1 and k not in real]
    before = db.total_changes
    db.executemany("INSERT OR IGNORE INTO law_alias VALUES(?,?)", good)
    return db.total_changes - before


def _outlines(src: sqlite3.Connection, db: sqlite3.Connection, laws: list, rows: list, today: str) -> dict:
    """법마다 오늘 시행 중인 가장 새 원문에서 편·장·절을 읽어 sections 에 넣는다."""
    newest: dict[int, dict[str, tuple]] = {}
    if all({"raw_sha256", "raw_zlib"} & {r[1] for r in src.execute(f"PRAGMA table_info({t})")} for t in ("statute_versions", "raw_documents")):
        for law_id, sha, start, rowid in src.execute(
                "SELECT statute_id, raw_sha256, max(effective_from), max(rowid) FROM statute_versions "
                "WHERE effective_from<=? GROUP BY statute_id, raw_sha256", (today,)):
            newest.setdefault(law_id, {})[sha] = (start, rowid)
        if _has_editions(src):      # 글이 그대로인 조문은 옛 원문을 가리키므로, 가장 새 판의 원문은 이 표에서 안다
            for law_id, sha, start in src.execute(
                    "SELECT statute_id, raw_sha256, max(effective_from) FROM statute_editions WHERE effective_from<=? GROUP BY 1, 2", (today,)):
                newest.setdefault(law_id, {})[sha] = max((start, 1 << 62), newest.get(law_id, {}).get(sha, ("", 0)))
    raw_of: dict[str, int] = {}
    if newest:
        # 출처별로 물으면 (source_id, source_seq, raw_sha256) 색인만 읽고, 큰 원문 칸은 건드리지 않는다
        for (source,) in src.execute("SELECT source_id FROM sources WHERE code LIKE '%/law'").fetchall():
            raw_of.update((sha, i) for i, sha in src.execute("SELECT raw_id, raw_sha256 FROM raw_documents WHERE source_id=?", (source,)))
    sorts: dict[int, list[int]] = {}
    for r in rows:
        sorts.setdefault(r[0], []).append(r[1])
    official = stored = 0
    for law_id, name, *_ in laws:
        found = []
        for sha in sorted(newest.get(law_id, {}), key=newest[law_id].get, reverse=True)[:8] if law_id in newest else ():
            if sha not in raw_of:
                continue
            raw = src.execute("SELECT raw_zlib FROM raw_documents WHERE raw_id=?", (raw_of[sha],)).fetchone()[0]
            try:
                found = build_sections(read_headings(zlib.decompress(raw).decode("utf-8")), sorts.get(law_id, []))
            except (zlib.error, UnicodeDecodeError):
                continue
            if found:
                official += 1
                break
        if not found and name in CORE_OUTLINES:
            found = build_sections(CORE_OUTLINES[name], sorts.get(law_id, []))
            stored += bool(found)
        db.executemany("INSERT INTO sections VALUES(?,?,?,?,?,?,?)", [(law_id, *row) for row in found])
    return {"outlined_laws": official + stored, "outlined_from_source": official,
            "sections": db.execute("SELECT count(*) FROM sections").fetchone()[0]}


def _cross_refs(db: sqlite3.Connection, laws: list, rows: list, today: str, names: LawNames) -> int:
    """조문이 부르는 다른 조문. 거꾸로 '이 조문을 부르는 조문' 을 묻기 위한 표다.

    앞으로 시행될 판까지 판마다 따로 적는다. 읽을 때 그날 시행 중인 판만 고르므로, 개정일이 지나도 목록과 건수가 함께 바뀐다.
    가리키는 조문은 부르는 판과 시행 기간이 하루라도 겹치는 것만 잇는다.
    """
    id_of, name_of = {n: i for i, n, *_ in laws}, {i: n for i, n, *_ in laws}
    have: dict[int, list[tuple[int, str, str, bool]]] = {}                # 법 → (번호, 시행일, 끝나는 날, 삭제) 를 번호 순으로
    for r in rows:
        have.setdefault(r[0], []).append((r[1], r[5], r[6] or "9999-12-31", bool(DELETED.match(r[4]))))
    alive: dict[tuple[int, str], list[int]] = {}

    def standing(law_id: int, day: str) -> list[int]:
        """그날 시행 중이고 삭제되지 않은 조문의 번호. '전조' 를 셀 때 쓴다."""
        if (law_id, day) not in alive:
            alive[law_id, day] = [s for s, a, b, gone in have.get(law_id, ()) if a <= day < b and not gone]
        return alive[law_id, day]

    found: dict[tuple[int, int, int], tuple[int, int, int, int]] = {}
    for rid, (law_id, sort, article, title, body, start, end, *_) in enumerate(rows, 1):
        home, start, end = None, max(start, today), end or "9999-12-31"
        for p, part in enumerate(split_article(article, None if title == "None" else title, body)):
            home = para_number(part) or home
            text = part["text"]
            if part.get("table") or ("조" not in text):
                continue
            refs = find_refs(text, names, name_of[law_id], sort, home)
            mark_applies(text, refs)
            for x in refs:
                if x["type"] == "para" or x.get("old"):
                    continue
                if x["type"] == "prev":
                    line = standing(law_id, start)
                    at = bisect_left(line, sort)
                    dst, hits = law_id, line[max(0, at - x["n"]):at]
                else:
                    dst = id_of.get(x["law"])
                    line = have.get(dst, [])
                    near = line[bisect_left(line, (x["sort"],)):bisect_left(line, (x.get("to_sort", x["sort"]) + 1,))]
                    hits = [s for s, a, b, _ in near if a < end and start < b]
                plain = int(not x.get("apply"))
                for hit in hits:
                    key = (dst, hit, rid)
                    if (dst, hit) != (law_id, sort) and (key not in found or plain < found[key][0]):
                        found[key] = (plain, p, x["s"], x["e"])
    db.executemany("INSERT INTO xrefs VALUES(?,?,?,?,?,?,?)",
                   sorted((d, s, v[0], rid, *v[1:]) for (d, s, rid), v in found.items()))
    return len(found)


def _desc(date: str) -> int:
    return -int(date.replace("-", ""))


def _has_editions(src: sqlite3.Connection) -> bool:
    return bool(src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='statute_editions'").fetchone())


def _sort_of(article: str) -> int | None:
    if article == "전문":
        return 1
    a = article.removeprefix("제")
    num, _, sub = a.partition("조")
    sub = sub.removeprefix("의")
    if not num.isdigit() or (sub and not sub.isdigit()) or int(sub or 0) >= SUB_LIMIT:
        return None
    return article_sort(int(num), int(sub or 0))


def unused(out: Path) -> str:
    """방금 만든 색인이 그냥 켜서는 쓰이지 않을 때 할 말."""
    if not config.same_path(out, config.local_index()) or config.same_path(config.default_index(), out):
        return ""
    return (f"공개한 색인({config.release_index().name})이 함께 있어 그냥 켜면 그것을 씁니다. 방금 만든 것을 쓰려면 "
            f"python3 server.py --index data/{out.name} 으로 켜거나, 공개한 색인을 data 밖으로 옮기세요.")


def main() -> int:
    ap = argparse.ArgumentParser(description="법령·판례 검색 색인을 만든다", allow_abbrev=False)
    ap.add_argument("--archive", type=Path, default=config.ARCHIVE_DB)
    ap.add_argument("--out", type=Path, default=None, help="만들 자리. 정하지 않으면 OYER_LEX_INDEX_DB 나 data/law_search.local.sqlite")
    ap.add_argument("--today", default=config.today_kst(), help="조문을 고르는 기준일(YYYY-MM-DD)")
    ap.add_argument("--public-clean", action=argparse.BooleanOptionalAction, default=True,
                    help="재배포 조건이 확인되지 않은 출처의 판례를 뺀다(기본값)")
    ap.add_argument("--exclude-source-id", type=int, action="append", default=[], metavar="N",
                    help="원본 DB 의 source_id N 을 추가로 뺀다(public-clean 일 때)")
    ap.add_argument("--if-needed", action="store_true", help="색인이 없거나 옛 형식일 때만 만든다(실행기가 쓴다)")
    a = ap.parse_args()
    if a.exclude_source_id and not a.public_clean:
        ap.error("--exclude-source-id 는 --no-public-clean 과 함께 쓸 수 없다")
    using, a.out = a.out or config.INDEX_DB, a.out or config.build_target()
    if config.same_path(a.out, config.release_index()):
        ap.error(f"{config.release_index().name} 은 공개한 색인의 자리라 만들지 않는다. --out 으로 다른 이름을 주거나 --out 을 뺀다")
    try:
        config.check_distinct(원본=a.archive, 색인=a.out, 학습기록=config.STUDY_DB)
    except config.PathCollision as e:
        print(e, file=sys.stderr)
        return 2
    if a.if_needed:
        again = outdated(using)
        if again is None or using.exists() and not a.archive.exists():
            return 0                                     # 옛 형식인데 원본이 없으면 서버가 까닭을 알린다
        a.public_clean = again.get("public_clean", a.public_clean)
        a.exclude_source_id = again.get("exclude_source_ids") or a.exclude_source_id
        print("검색 색인을 만듭니다. 처음 켤 때와 새 판으로 바꾼 뒤에 한 번만 하며, 몇 분 걸릴 수 있습니다.", flush=True)
    if not a.archive.exists():
        print(f"원본 DB 가 없다: {a.archive.name}", file=sys.stderr)
        return 2
    meta = build(a.archive, a.out, a.today, public_clean=a.public_clean, exclude_source_ids=a.exclude_source_id)
    print(json.dumps(meta, ensure_ascii=False))
    if hint := unused(a.out):
        print(hint, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
