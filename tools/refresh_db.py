#!/usr/bin/env python3
"""색인을 안전하게 새로 만들고, 원하면 국가법령정보센터 Open API 로 새 자료를 받아 온다. 표준 라이브러리만 쓴다.

Mode A (기본)
    python tools/refresh_db.py
    임시 파일에 만들고 점검한 뒤 한 번에 바꾼다. 어느 단계든 실패하면 쓰던 색인은 그대로다.
    바꾸기 전 색인은 <색인>.prev 하나로 남는다.

Mode B
    python tools/refresh_db.py --fetch-openlaw --oc-file <0600 파일>            # 계획만 보인다(망을 쓰지 않는다)
    python tools/refresh_db.py --fetch-openlaw --oc-file <0600 파일> --execute  # 받아서 반영한다
    원본 DB 는 고치지 않고 사본에 넣은 뒤, 색인까지 점검이 끝나면 함께 바꾼다(<원본>.prev 가 남는다).
    인증값(OC)은 --oc-file 이나 환경 변수 OPENLAW_OC 로만 받는다. 명령 인자로는 받지 않는다.

Mode B 는 뼈대다. 새 판례의 폐기·변경 표시와 반대의견 구간은 만들지 않는다. 그것까지 필요하면 oyer-harness 의
수집기를 쓰고 이 도구는 Mode A 로만 돌린다.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_index  # noqa: E402
import config  # noqa: E402
import pair_swap  # noqa: E402
from legal_db import LegalDB  # noqa: E402
from legal_text import LawNames, article_name, bigrams, find_cases, find_refs, squash  # noqa: E402

SMOKE_MS = 50.0
# 한 번에 사라진 조문이 이보다 많으면(개수와 비율 둘 다 넘으면) 응답이 잘린 것으로 보고 멈춘다
GONE_LIMIT = (20, 0.3)


class RefreshError(RuntimeError):
    pass


# ── Mode A: 만들고, 점검하고, 바꾼다 ──────────────────────────────

@contextlib.contextmanager
def _locked(out: Path):
    out.parent.mkdir(parents=True, exist_ok=True)
    with pair_swap.locked(out) as got:
        if not got:
            raise RefreshError("다른 갱신이 돌고 있다")
        yield


def _check_archive_quiet(archive: Path) -> None:
    if not archive.is_file():
        raise RefreshError("원본 DB 가 없다")
    wal = Path(f"{archive}-wal")
    if wal.exists() and wal.stat().st_size:
        raise RefreshError("원본 DB 에 아직 합쳐지지 않은 -wal 이 있다. 원본에 쓰는 프로그램을 끝내고 다시 돌린다")


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(config.db_uri(path, "mode=ro"), uri=True)


def _check_search_tables(ix: sqlite3.Connection, meta: dict) -> None:
    """전문 검색 표가 본문 표와 같은 행을 담고, 실제 MATCH 로 찾아지는지 본다."""
    for fts, table, where, columns in (
            ("articles_fts", "articles", "", "coalesce(title,''), body"),
            ("decisions_fts", "decisions", " WHERE unverified=0", "coalesce(case_name,''), coalesce(issue,'')")):
        want = [r for (r,) in ix.execute(f"SELECT rid FROM {table}{where} ORDER BY rid")]
        have = [r for (r,) in ix.execute(f"SELECT id FROM {fts}_docsize ORDER BY id")]
        if have != want or (table == "decisions" and int(meta.get("searchable", -1)) != len(want)):
            raise RefreshError(f"전문 검색 표가 본문 표와 맞지 않는다: {fts} {len(have)}/{len(want)}")
        checked = 0
        for rid in (*want[:1], *want[len(want) // 2:][:1], *want[-1:], *want):
            texts = ix.execute(f"SELECT {columns} FROM {table} WHERE rid=?", (rid,)).fetchone()
            tokens = next((t for t in (bigrams(x).split() for x in texts) if t), None)
            if not tokens:
                continue
            query = " OR ".join(f'"{t}"' for t in {*tokens[:8], *tokens[-8:]})
            if not ix.execute(f"SELECT 1 FROM {fts} WHERE {fts} MATCH ? AND rowid=?", (query, rid)).fetchone():
                raise RefreshError(f"전문 검색이 있는 글을 찾지 못한다: {fts}")
            checked += 1
            if checked == 3:
                break


def self_check(index: Path, archive: Path, today: str, public_clean: bool, exclude_source_ids=(), say=print) -> dict:
    """새 색인이 쓸 만한지 본다. 아니면 RefreshError."""
    with contextlib.closing(_ro(index)) as ix:
        if ix.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RefreshError("integrity_check 실패")
        meta = dict(ix.execute("SELECT k, v FROM meta"))
        counts = {t: ix.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("laws", "articles", "decisions")}
        if not all(counts.values()):
            raise RefreshError(f"빈 표가 있다: {counts}")
        _check_search_tables(ix, meta)
        ids = [i for (i,) in ix.execute("SELECT src_id FROM decisions")]
        first = ix.execute("SELECT case_no FROM decisions ORDER BY rid LIMIT 1").fetchone()[0]
        any_article = ix.execute("SELECT l.name, a.article FROM articles a JOIN laws l USING(law_id) "
                                 "WHERE a.effective_from<=? AND (a.effective_to IS NULL OR a.effective_to>?) "
                                 "ORDER BY a.rid LIMIT 1", (today, today)).fetchone()
    overlap = 0
    with contextlib.closing(build_index.open_archive(archive)) as ar:
        if public_clean:
            if meta.get("public_clean") != "1":
                raise RefreshError("색인에 public_clean 표시가 없다")
            ok = build_index.public_hashes(ar, exclude_source_ids)
            sha = dict(ar.execute("SELECT decision_id, raw_sha256 FROM decisions"))
            overlap = sum(sha.get(i) not in ok for i in ids)
            if overlap:
                raise RefreshError(f"재배포 조건이 확인되지 않은 판례가 {overlap}건 들어 있다")
        has_750 = ar.execute("SELECT 1 FROM statute_versions v JOIN statutes s USING(statute_id) WHERE s.name='민법' "
                             "AND v.article='제750조' AND v.effective_from<=? AND (v.effective_to IS NULL OR v.effective_to>?)",
                             (today, today)).fetchone()
    probes = [("민750", "민법", "제750조")] if has_750 else []
    if not probes and any_article:
        probes = [(f"{any_article[0]} {any_article[1]}", *any_article)]
    if not probes:
        raise RefreshError("오늘 시행 중인 조문이 하나도 없다")
    ms = {}
    db = LegalDB(index, archive, today=lambda: today)
    try:
        def timed(q: str) -> dict:
            best, got = float("inf"), None
            for _ in range(3):
                t = time.perf_counter()
                got = db.search(q)
                best = min(best, (time.perf_counter() - t) * 1000)
            ms[q] = round(best, 2)
            if best >= SMOKE_MS:
                raise RefreshError(f"확인 검색이 느리다: {q} {best:.1f}ms")
            return got

        for q, law, article in probes:
            hit = timed(q).get("direct")
            if not hit or (hit["law"], hit["article"]) != (law, article):
                raise RefreshError(f"확인 검색 실패: {q}")
        case = first.split(",")[0].strip()
        got = timed(case)
        if not got["decisions"] or case not in got["decisions"][0]["case_no"]:
            raise RefreshError(f"확인 검색 실패: {case}")
    finally:
        db.close()
    say(f"점검 통과: 법 {counts['laws']}, 조문 {counts['articles']}, 판례 {counts['decisions']}, 확인 검색(ms) {ms}")
    return {**counts, "openrail_overlap": overlap, "smoke_ms": ms}


def _keep_previous(path: Path) -> Path:
    prev = Path(f"{path}.prev")
    prev.unlink(missing_ok=True)
    try:
        os.link(path, prev)
    except OSError:
        shutil.copy2(path, prev)
    return prev


def _remove(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def refresh(archive: Path, out: Path, today: str, public_clean: bool = True, exclude_source_ids=(), say=print,
            new_archive: Path | None = None) -> dict:
    """색인을 다시 만들어 바꿔 끼운다. new_archive 를 주면 점검 뒤에 원본 DB 도 그것으로 바꾼다."""
    config.check_distinct(원본=archive, 색인=out, 학습기록=config.STUDY_DB)
    with _locked(out):
        pair_swap.recover_locked(out, say)
        _check_archive_quiet(archive)
        source = new_archive or archive
        mark = build_index.stat_mark(archive)
        tmp = Path(f"{out}.building.{os.getpid()}")
        try:
            meta = build_index.build_into(source, tmp, today, say, public_clean, exclude_source_ids)
            checked = self_check(tmp, source, today, public_clean, exclude_source_ids, say)
            if build_index.stat_mark(archive) != mark:
                raise RefreshError("만드는 동안 원본 DB 가 바뀌었다. 다시 돌린다")
            previous = _keep_previous(archive) if new_archive else None
            if out.exists():
                _keep_previous(out)
            pair_swap.fsync_file(tmp)
            if new_archive:
                pair_swap.begin(out, archive, new_archive, tmp)     # 여기부터 죽어도 일지를 보고 맞춘다
            try:
                if new_archive:
                    os.replace(new_archive, archive)
                    pair_swap.fsync_dir(archive.parent)
                os.replace(tmp, out)
                pair_swap.fsync_dir(out.parent)
            except BaseException:
                if new_archive and tmp.exists():                    # 색인이 아직 옛것이면 원본도 되돌린다
                    if not new_archive.exists():
                        os.replace(previous, archive)
                    pair_swap.end(out)
                raise
            if new_archive:
                pair_swap.end(out)
        finally:
            _remove(tmp)
    return {**meta, **checked}


# ── Mode B: 국가법령정보센터 Open API ─────────────────────────────

DRF = "https://www.law.go.kr/DRF/"
MAX_BYTES = 32 * 1024 * 1024
OC_ENV = "OPENLAW_OC"
_AUTH = re.compile(r"인증|검증에\s*실패|사용자\s*정보|등록되지|미등록|권한")
COURTS = (
    {"court": "대법원", "code": "law.go.kr/prec", "params": {"target": "prec", "curt": "대법원"}, "days": "prncYd",
     "list": "PrecSearch", "row": "prec", "item": "PrecService", "seq": "판례일련번호", "day": "선고일자",
     "gist": "판결요지", "text": "판례내용", "url": "https://www.law.go.kr/LSW/precInfoP.do?precSeq={}&mode=0"},
    {"court": "헌법재판소", "code": "law.go.kr/detc", "params": {"target": "detc"}, "days": "edYd",
     "list": "DetcSearch", "row": "detc", "item": "DetcService", "seq": "헌재결정례일련번호", "day": "종국일자",
     "gist": "결정요지", "text": "전문", "url": "https://www.law.go.kr/LSW/detcInfoP.do?detcSeq={}&mode=0"},
)


def load_oc(oc_file: Path | None) -> str:
    """인증값을 읽는다. 값은 어떤 출력에도 넣지 않는다."""
    if oc_file is None:
        value = os.environ.get(OC_ENV, "").strip()
        if not value:
            raise RefreshError(f"인증값이 없다. --oc-file 이나 환경 변수 {OC_ENV} 를 준다")
    else:
        try:
            st = os.stat(oc_file)
            if not stat.S_ISREG(st.st_mode):
                raise RefreshError("--oc-file 이 보통 파일이 아니다")
            if st.st_mode & 0o077:
                raise RefreshError("--oc-file 을 다른 사용자가 읽을 수 있다. chmod 600 한 뒤 다시 돌린다")
            value = Path(oc_file).read_text("utf-8").strip()
        except (OSError, UnicodeDecodeError):
            raise RefreshError("--oc-file 을 읽을 수 없다") from None
    if not re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", value):
        raise RefreshError("인증값의 꼴이 틀리다(빈칸이나 여러 줄이 아닌 값 하나)")
    return value


def _open_url(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "oyer-lex"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(MAX_BYTES + 1)


class OpenLaw:
    """표준 라이브러리 클라이언트. 요청 주소는 기록하지 않고, 받은 글에서도 인증값을 지운다."""

    def __init__(self, oc: str, opener=None, max_calls: int = 3000, sleep=time.sleep, gap: float = 0.5):
        self._oc, self._open, self._sleep, self._gap = oc, opener or _open_url, sleep, gap
        self.max_calls, self.calls = max_calls, 0

    def __repr__(self) -> str:
        return "OpenLaw(oc=***)"

    def _redact(self, raw: bytes) -> bytes:
        for v in {self._oc, urllib.parse.quote(self._oc, safe="")}:
            raw = raw.replace(f"OC={v}".encode(), b"OC=***")
            if len(v) >= 6:                              # 아주 짧은 값은 본문의 낱말과 겹칠 수 있다
                raw = raw.replace(v.encode(), b"***")
        return re.sub(rb"(OC=)[^&\s\"'<>\]]*", rb"\1***", raw)

    def get(self, endpoint: str, params: dict, root: str) -> tuple[ET.Element, bytes] | None:
        """(뿌리, 인증값을 가린 원문). 그런 글이 없다는 답이면 None."""
        url = f"{DRF}{endpoint}?" + urllib.parse.urlencode({"OC": self._oc, "type": "XML", **params})
        problem = ""
        for attempt in range(3):
            if self.calls >= self.max_calls:
                raise RefreshError(f"호출 상한 {self.max_calls}번에 닿았다. --max-calls 를 올리거나 --since 를 좁힌다")
            self._sleep(self._gap if attempt == 0 else 2 ** attempt)
            self.calls += 1
            try:
                raw = self._open(url)
                break
            except Exception as e:                       # 예외 글에 주소가 들어 있을 수 있어 종류만 남긴다
                code = getattr(e, "code", None)
                problem = f"HTTP {code}" if isinstance(code, int) else type(e).__name__
                if isinstance(code, int) and code < 500:
                    raise RefreshError(f"API 호출 실패: {problem}") from None
        else:
            raise RefreshError(f"API 호출 실패(재시도 끝): {problem}")
        if len(raw) > MAX_BYTES or b"<!ENTITY" in raw or b"<!DOCTYPE" in raw[:512]:
            raise RefreshError("읽지 않는 응답")
        raw = self._redact(raw)
        try:
            el = ET.fromstring(raw)
        except ET.ParseError:
            el = None
        if el is not None and el.tag == root:
            return el, raw
        plain = re.sub(r"<[^>]+>", " ", raw[:4000].decode("utf-8", "replace"))
        if _AUTH.search(plain):
            raise RefreshError("인증에 실패한 것으로 보인다. open.law.go.kr 의 신청 상태와 등록한 주소를 확인한다")
        if "일치하는" in plain:
            return None
        raise RefreshError("예상하지 못한 응답")

    def rows(self, params: dict, root: str, row: str) -> list[ET.Element]:
        """목록의 모든 쪽. 전체 건수만큼 받지 못하면 실패한다."""
        out: list[ET.Element] = []
        for page in range(1, 10_000):
            got = self.get("lawSearch.do", {**params, "display": 100, "page": page}, root)
            if got is None:
                return out
            found = [e for e in got[0] if e.tag.lower() == row]
            out += found
            total = (got[0].findtext("totalCnt") or "").strip()
            if not total.isdigit():
                raise RefreshError("목록에 전체 건수가 없다")
            if len(out) >= int(total):
                return out
            if not found:
                raise RefreshError("목록이 중간에 끊겼다")
        raise RefreshError("목록이 너무 길다")


def _iso(s: str | None) -> str | None:
    d = re.findall(r"\d+", s or "")
    if len(d) == 1 and len(d[0]) == 8:
        d = [d[0][:4], d[0][4:6], d[0][6:]]
    if len(d) != 3 or len(d[0]) != 4:
        return None
    try:
        return date(*map(int, d)).isoformat()
    except ValueError:
        return None


def _clean(s: str | None) -> str | None:
    t = re.sub(r"<br\s*/?>|</p\s*>|</div\s*>|</li\s*>", "\n", s or "", flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return "\n".join(x for x in (" ".join(y.split()) for y in t.splitlines()) if x) or None


def _case_list(case_no: str) -> list[str]:
    """`2000다1, 2` → ['2000다1', '2000다2']."""
    out: list[str] = []
    head = ""
    for part in re.sub(r"\s+", "", case_no).split(","):
        m = re.match(r"^(\d{2,4}[가-힣]+)\d+", part)
        if m:
            head = m[1]
        elif part.isdigit() and head:
            part = head + part
        if part:
            out.append(part)
    return out


def _source_id(db: sqlite3.Connection, code: str) -> int:
    row = db.execute("SELECT source_id FROM sources WHERE code=?", (code,)).fetchone()
    if row:
        return row[0]
    return db.execute("INSERT INTO sources(code, base_url, license_note) VALUES(?,?,?)",
                      (code, "https://www.law.go.kr/", "국가법령정보센터 Open API(공공저작물)")).lastrowid


def _store_raw(db: sqlite3.Connection, code: str, seq: str, raw: bytes, at: str) -> tuple[str, bool]:
    digest = hashlib.sha256(raw).hexdigest()
    sid = _source_id(db, code)
    if db.execute("SELECT 1 FROM raw_documents WHERE source_id=? AND source_seq=? AND raw_sha256=?", (sid, seq, digest)).fetchone():
        return digest, False
    db.execute("INSERT INTO raw_documents(source_id, source_seq, raw_sha256, raw_zlib, raw_bytes, fetched_at, provenance) "
               "VALUES(?,?,?,?,?,?,'api_response')", (sid, seq, digest, zlib.compress(raw), len(raw), at))
    return digest, True


# 법령

def _units(jo: ET.Element) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for u in jo.findall("조문단위"):
        t = lambda k: (u.findtext(k) or "").strip()  # noqa: E731
        num, branch = t("조문번호"), t("조문가지번호") or "0"
        if t("조문여부") != "조문" or not num.isdigit() or not branch.isdigit():
            continue
        body = "\n".join(x for el in u.iter() if el.tag in ("조문내용", "항내용", "호내용", "목내용") and el.text
                         for x in [html.unescape(el.text).strip()] if x)
        if not body:
            continue
        label = article_name(int(num), int(branch))
        eff = _iso(t("조문시행일자"))
        # 같은 조가 시행일을 달리해 두 번 오면 앞선 것을 먼저 넣는다
        out.setdefault(label, {"sort": int(num) * 100 + int(branch), "versions": []})["versions"].append(
            (eff, t("조문제목") or None, body))
    return out


def _same_text(a: str, b: str) -> bool:
    """띄어쓰기와 <개정 …> 같은 부기만 다른 글은 같은 글이다. 옛 수집본과 API 응답의 꼴 차이를 개정으로 보지 않는다."""
    strip = lambda s: "".join(re.sub(r"<(?!삭제)[^<>]{0,80}>", "", s).split())  # noqa: E731
    return strip(a) == strip(b)


def _put_version(db, sid: int, label: str, sort: int, start: str, title, body: str, doc: dict) -> bool:
    rows = db.execute("SELECT version_id, effective_from, effective_to, title, body FROM statute_versions "
                      "WHERE statute_id=? AND article=? ORDER BY effective_from", (sid, label)).fetchall()
    now = next((r for r in rows if r[1] <= start and (r[2] is None or r[2] > start)), None)
    if now and _same_text(now[4], body):
        return False
    later = next((r[1] for r in rows if r[1] > start), None)
    values = (title, body, hashlib.sha256(body.encode()).hexdigest(), doc["promulgated_on"], doc["law_no"],
              doc["revision_kind"], doc["raw_sha256"])
    if now and now[1] == start:
        db.execute("UPDATE statute_versions SET title=?, body=?, body_sha256=?, promulgated_on=?, law_no=?, "
                   "revision_kind=?, raw_sha256=? WHERE version_id=?", (*values, now[0]))
        return True
    end = min((x for x in (later, now[2] if now else None) if x), default=None)
    if now:
        db.execute("UPDATE statute_versions SET effective_to=? WHERE version_id=?", (start, now[0]))
    db.execute("INSERT INTO statute_versions(statute_id, article, sort, effective_from, effective_to, title, body, "
               "body_sha256, promulgated_on, law_no, revision_kind, raw_sha256) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (sid, label, sort, start, end, *values))
    return True


def fetch_statutes(db, client: OpenLaw, since: str, today: str, all_laws: bool, at: str, report: dict) -> None:
    known_id = dict(db.execute("SELECT law_id, statute_id FROM statutes WHERE law_id IS NOT NULL"))
    known_name = {squash(n): i for i, n in db.execute("SELECT statute_id, name FROM statutes")}
    rows = client.rows({"target": "law", "efYd": f"{since}~{today}".replace("-", "")}, "LawSearch", "law")
    for row in sorted(rows, key=lambda r: (r.findtext("시행일자") or "")):
        mst = (row.findtext("법령일련번호") or "").strip()
        law_id = (row.findtext("법령ID") or "").strip()
        name = html.unescape(row.findtext("법령명한글") or "").strip()
        sid = known_id.get(law_id) or known_name.get(squash(name))
        if not mst.isdigit() or not law_id or not name:
            report["skipped"] += 1
            continue
        if sid is None and not all_laws:
            continue
        got = client.get("lawService.do", {"target": "law", "MST": mst}, "법령")
        if got is None:
            report["skipped"] += 1
            continue
        root, raw = got
        info, jo = root.find("기본정보"), root.find("조문")
        units = _units(jo) if jo is not None else {}
        eff = _iso(info.findtext("시행일자")) if info is not None else None
        if not units or not eff:
            raise RefreshError(f"법령 본문에 조문이나 시행일자가 없다: MST {mst}")
        t = lambda k: (info.findtext(k) or "").strip() or None  # noqa: E731
        digest, _ = _store_raw(db, "law.go.kr/law", f"{law_id}@{mst}@{eff}", raw, at)
        doc = {"promulgated_on": _iso(t("공포일자")), "law_no": t("공포번호"), "revision_kind": t("제개정구분"),
               "raw_sha256": digest}
        if sid is None:
            sid = db.execute("INSERT INTO statutes(law_id, name, kind) VALUES(?,?,?)",
                             (law_id, name, t("법종구분") or (row.findtext("법령구분명") or "법률").strip())).lastrowid
            known_id[law_id] = known_name[squash(name)] = sid
            report["new_laws"] += 1
        db.execute("INSERT OR IGNORE INTO statute_names(alias_key, statute_id) VALUES(?,?)", (squash(name), sid))
        changed = 0
        for label, unit in units.items():
            for art_eff, title, body in sorted(unit["versions"], key=lambda v: v[0] or ""):
                start = art_eff if art_eff and art_eff > eff else eff
                changed += _put_version(db, sid, label, unit["sort"], start, title, body, doc)
        # 새 판에 없는 조는 그날부터 끝난 것으로 본다
        gone = db.execute("SELECT version_id, article FROM statute_versions WHERE statute_id=? AND effective_from<? "
                          "AND (effective_to IS NULL OR effective_to>?)", (sid, eff, eff)).fetchall()
        kind = doc["revision_kind"] or ""
        missing = [version_id for version_id, label in gone if label not in units]
        least, ratio = GONE_LIMIT
        if len(missing) > least and len(missing) > ratio * len(gone) and not re.search(r"전부개정|폐지", kind):
            raise RefreshError(f"법령 본문에서 조문 {len(missing)}개가 한꺼번에 사라졌다(MST {mst}). 응답을 확인한다")
        for version_id in missing:
            db.execute("UPDATE statute_versions SET effective_to=? WHERE version_id=?", (eff, version_id))
            changed += 1
        if kind.endswith("폐지"):
            db.execute("UPDATE statutes SET repealed_on=? WHERE statute_id=?", (eff, sid))
        report["article_changes"] += changed


# 판례

def _items(text: str | None) -> dict[int, str]:
    """`[1] 가 [2] 나` → {1: '가', 2: '나'}. 번호가 없으면 {0: 글}."""
    if not text:
        return {}
    parts = re.split(r"\[\s*(\d{1,2})\s*\]", text)
    if len(parts) == 1:
        return {0: text.strip()}
    out: dict[int, str] = {}
    for n, body in zip(parts[1::2], parts[2::2]):
        if body.strip(" /\n"):
            out.setdefault(int(n), body.strip(" /\n"))
    return out


def put_decision(db, c: dict, seq: str, el: ET.Element, raw: bytes, names: LawNames, at: str, old_id: int | None) -> bool:
    get = lambda k: _clean(el.findtext(k))  # noqa: E731
    day = _iso(el.findtext(c["day"]))
    case_no = re.sub(r"\s+", "", html.unescape(el.findtext("사건번호") or ""))
    content = get(c["text"])
    if not day or not case_no or not content:
        return False
    if c["court"] == "대법원" and " ".join((el.findtext("법원명") or "").split()) != "대법원":
        return False
    name = get("사건명") or case_no
    issues, gist = get("판시사항"), get(c["gist"])
    url = c["url"].format(seq)
    y, m, d = (int(x) for x in day.split("-"))
    kind = get("판결유형") or ("판결" if c["court"] == "대법원" else "결정")
    blocks = [f"# {name} [{c['court']} {y}. {m}. {d}. 선고 {case_no} {kind}]", f"출처: {url}"]
    for k, v in (("판시사항", issues), (c["gist"], gist), ("참조조문", get("참조조문")), ("참조판례", get("참조판례")),
                 ("전문", content)):
        if v:
            blocks += [f"【{k}】", v]
    body = "\n\n".join(blocks) + "\n"
    digest, _ = _store_raw(db, c["code"], seq, raw, at)
    if c["court"] == "대법원":
        panel = "전원합의체" if "전원합의체" in f"{kind} {content[:600]}" else None
    else:
        panel = {"430201": "전원재판부", "430202": "지정재판부"}.get((el.findtext("재판부구분코드") or "").strip())
    cols = {"court": c["court"], "case_no": case_no, "case_name": name, "decision_date": day, "decision_type": kind,
            "panel": panel, "is_en_banc": int(panel == "전원합의체"), "issues": issues, "holdings": gist, "body": body,
            "source_url": url, "raw_sha256": digest, "fetched_at": at, "parser_version": "oyer-lex-1/api_response"}
    if old_id is None:
        did = db.execute(f"INSERT INTO decisions({', '.join(cols)}) VALUES({','.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
    else:
        did = old_id
        db.execute("DELETE FROM issue_articles WHERE issue_id IN (SELECT issue_id FROM issue_units WHERE decision_id=?)", (did,))
        for table, key in (("decision_case_nos", "decision_id"), ("decision_opinions", "decision_id"),
                           ("issue_units", "decision_id"), ("citation_edges", "src_id"), ("citation_contexts", "src_id")):
            db.execute(f"DELETE FROM {table} WHERE {key}=?", (did,))
        db.execute(f"UPDATE decisions SET {', '.join(k + '=?' for k in cols)} WHERE decision_id=?", (*cols.values(), did))
    nos = _case_list(case_no)
    db.executemany("INSERT OR IGNORE INTO decision_case_nos(case_no, decision_id) VALUES(?,?)", [(n, did) for n in nos])

    holdings = _items(gist)
    units = {n: db.execute("INSERT INTO issue_units(decision_id, item_no, question, holding, opinion_type, aligned) "
                           "VALUES(?,?,?,?,'법정의견',?)", (did, n, q, holdings.get(n), int(n in holdings))).lastrowid
             for n, q in (_items(issues) or holdings).items()}
    for n, segment in _items(get("참조조문")).items():
        targets = [units[n]] if n in units else list(units.values()) if n == 0 else [units[0]] if 0 in units else []
        for ref in find_refs(segment, names, None):
            if ref.get("type") != "article":
                continue
            row = db.execute("SELECT statute_id FROM statutes WHERE name=?", (ref["law"],)).fetchone()
            label = article_name(*divmod(ref["sort"], 100))
            old = "구법" if re.search(rf"(?<![가-힣])구\s+{re.escape(ref['law'])}", segment) else None
            for iid in targets:
                db.execute("INSERT OR IGNORE INTO issue_articles(issue_id, statute_key, statute_id, article, old_law_before, raw) "
                           "VALUES(?,?,?,?,?,?)", (iid, f"{ref['law']} {label}", row and row[0], label, old, segment[:200]))
    for basis, text in (("참조판례", get("참조판례") or ""), ("본문", content)):
        for hit in find_cases(text):
            if hit["case_no"] not in nos:
                db.execute("INSERT OR IGNORE INTO citation_edges(src_id, dst_case_no, edge_type, basis) "
                           "VALUES(?,?,'cites',?)", (did, hit["case_no"], basis))
    return True


def fetch_decisions(db, client: OpenLaw, since: str, today: str, at: str, report: dict) -> None:
    names = LawNames.build([n for (n,) in db.execute("SELECT name FROM statutes")],
                           db.execute("SELECT a.alias_key, s.name FROM statute_names a JOIN statutes s USING(statute_id)").fetchall())
    public = build_index.public_hashes(db)
    for c in COURTS:
        params = {**c["params"], c["days"]: f"{since}~{today}".replace("-", "")}
        for row in client.rows(params, c["list"], c["row"]):
            seq = (row.findtext(c["seq"]) or "").strip()
            nos = _case_list(html.unescape(row.findtext("사건번호") or ""))
            day = _iso(row.findtext(c["day"]))
            if not seq.isdigit() or not nos or not day or not since <= day <= today:
                report["skipped"] += 1
                continue
            old = db.execute("SELECT d.decision_id, d.raw_sha256 FROM decision_case_nos n JOIN decisions d USING(decision_id) "
                             "WHERE n.case_no=? AND d.court=? AND d.decision_date=?", (nos[0], c["court"], day)).fetchone()
            if old and old[1] in public:
                continue                                 # 이미 있는 판례는 본문을 다시 받지 않는다
            got = client.get("lawService.do", {"target": c["params"]["target"], "ID": seq}, c["item"])
            if got is None or not put_decision(db, c, seq, got[0], got[1], names, at, old[0] if old else None):
                report["skipped"] += 1
                continue
            report["replaced_decisions" if old else "new_decisions"] += 1


def plan(index: Path, since: str | None, lookback_days: int, today: str) -> dict:
    """어느 날부터 받을지. 색인의 기준일에서 뒤로 조금 겹친다."""
    if since:
        if _iso(since) != since:
            raise RefreshError("--since 는 YYYY-MM-DD 다")
        return {"statute_since": since, "case_since": since}
    try:
        with contextlib.closing(_ro(index)) as ix:
            meta = dict(ix.execute("SELECT k, v FROM meta"))
        statute, case = meta["statute_cutoff"], meta["case_cutoff"]
        back = lambda d, n: (date.fromisoformat(min(d, today)) - timedelta(days=n)).isoformat()  # noqa: E731
        # 판례는 선고 뒤 한참 지나 공개되기도 해서 넉넉히 겹쳐 받는다. 이미 있는 것은 본문을 다시 받지 않는다.
        return {"statute_since": back(statute, 30), "case_since": back(case, lookback_days)}
    except (sqlite3.Error, KeyError, ValueError):
        raise RefreshError("색인에서 기준일을 읽을 수 없다. --since YYYY-MM-DD 를 준다") from None


def _copy_archive(src: Path, dst: Path) -> None:
    _remove(dst)
    with contextlib.closing(_ro(src)) as a, contextlib.closing(sqlite3.connect(dst)) as b:
        a.backup(b)
        b.execute("PRAGMA journal_mode=DELETE")


def fetch_and_refresh(archive: Path, out: Path, today: str, client: OpenLaw, since: dict, all_laws: bool = False,
                      public_clean: bool = True, exclude_source_ids=(), say=print) -> dict:
    config.check_distinct(원본=archive, 색인=out, 학습기록=config.STUDY_DB)
    pair_swap.recover(out, say)
    _check_archive_quiet(archive)
    mark = build_index.stat_mark(archive)
    work = Path(f"{archive}.building.{os.getpid()}")
    report = {"new_laws": 0, "article_changes": 0, "new_decisions": 0, "replaced_decisions": 0, "skipped": 0}
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        say("원본 DB 를 사본에 옮긴다")
        _copy_archive(archive, work)
        with contextlib.closing(sqlite3.connect(work)) as db:
            fetch_statutes(db, client, since["statute_since"], today, all_laws, at, report)
            fetch_decisions(db, client, since["case_since"], today, at, report)
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RefreshError("원본 사본의 quick_check 실패")
        report["calls"] = client.calls
        changed = sum(report[k] for k in ("new_laws", "article_changes", "new_decisions", "replaced_decisions"))
        if not changed:
            say("새로 반영할 것이 없다. 원본과 색인은 그대로다")
            return {**report, "swapped": False}
        if build_index.stat_mark(archive) != mark:
            raise RefreshError("받는 동안 원본 DB 가 바뀌었다. 다시 돌린다")
        meta = refresh(archive, out, today, public_clean, exclude_source_ids, say, new_archive=work)
    finally:
        _remove(work)
    return {**report, "swapped": True, "statute_cutoff": meta["statute_cutoff"], "case_cutoff": meta["case_cutoff"]}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        # 인증값을 인자로 잘못 주었을 때 그 값이 화면과 기록에 남지 않게 한다
        if message.startswith("unrecognized arguments"):
            message = "모르는 인자가 있다(값은 보이지 않는다). 인증값은 --oc-file 이나 OPENLAW_OC 로만 준다"
        super().error(message)


def main(argv=None, opener=None) -> int:
    ap = _Parser(description="색인을 안전하게 새로 만든다", allow_abbrev=False)
    ap.add_argument("--archive", type=Path, default=config.ARCHIVE_DB)
    ap.add_argument("--out", type=Path, default=None, help="색인을 놓을 자리. 정하지 않으면 OYER_LEX_INDEX_DB 나 data/law_search.local.sqlite")
    ap.add_argument("--today", default=config.today_kst())
    ap.add_argument("--public-clean", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--exclude-source-id", type=int, action="append", default=[], metavar="N")
    ap.add_argument("--fetch-openlaw", action="store_true", help="Open API 로 새 법령·판례를 받는다(Mode B)")
    ap.add_argument("--oc-file", type=Path, help="인증값 한 줄이 든 0600 파일")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="계획만 보인다(Mode B 의 기본값)")
    mode.add_argument("--execute", action="store_true", help="Mode B 를 실제로 돌린다")
    ap.add_argument("--since", help="이 날부터 받는다(YYYY-MM-DD)")
    ap.add_argument("--lookback-days", type=int, default=180)
    ap.add_argument("--all-laws", action="store_true", help="원본에 없는 법령도 받는다")
    ap.add_argument("--max-calls", type=int, default=3000)
    a = ap.parse_args(argv)
    if not a.fetch_openlaw and (a.oc_file or a.execute or a.since or a.all_laws):
        ap.error("--oc-file, --execute, --since, --all-laws 는 --fetch-openlaw 와 함께 쓴다")
    if a.exclude_source_id and not a.public_clean:
        ap.error("--exclude-source-id 는 --no-public-clean 과 함께 쓸 수 없다")
    a.out = a.out or config.build_target()
    if config.same_path(a.out, config.release_index()):
        ap.error(f"{config.release_index().name} 은 공개한 색인의 자리라 만들지 않는다. --out 으로 다른 이름을 주거나 --out 을 뺀다")

    def stop(*_):
        raise SystemExit(143)                            # finally 가 임시 파일을 치우게 한다

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        if not a.fetch_openlaw:
            result = refresh(a.archive, a.out, a.today, a.public_clean, a.exclude_source_id)
        else:
            since = plan(a.out if a.out.exists() else config.INDEX_DB, a.since, a.lookback_days, a.today)
            oc = load_oc(a.oc_file)
            if not a.execute:
                print(json.dumps({"dry_run": True, **since, "until": a.today, "targets": ["law", "prec", "detc"],
                                  "all_laws": a.all_laws, "max_calls": a.max_calls,
                                  "note": "망을 쓰지 않았고 아무것도 바꾸지 않았다. --execute 를 붙이면 돌린다"},
                                 ensure_ascii=False))
                return 0
            client = OpenLaw(oc, opener=opener, max_calls=a.max_calls)
            result = fetch_and_refresh(a.archive, a.out, a.today, client, since, a.all_laws,
                                       a.public_clean, a.exclude_source_id)
        print(json.dumps(result, ensure_ascii=False))
        if hint := build_index.unused(a.out) if a.out.exists() else "":
            print(hint, file=sys.stderr)
        if result.get("swapped") and a.archive.name == "legal_archive.public-clean.db":
            print("원본 DB 가 공개한 것과 달라졌습니다. 켜기 전에 python3 -B download.py --trust 를 한 번 실행하세요.", file=sys.stderr)
        return 0
    except (RefreshError, sqlite3.Error, OSError, RuntimeError) as e:
        print(f"갱신 실패, 쓰던 DB 는 그대로다: {e}", file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    sys.exit(main())
