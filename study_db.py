"""내 학습 기록: 표시, 메모, 북마크, 복습, 최근 본 것, 읽던 자리. SQLite WAL 한 파일.

조문과 판례는 색인의 행 번호가 아니라 이름으로 가리킨다. 색인을 다시 만들어도 기록이 그대로 붙는다.
  조문  a:<법 이름>:<번호*100+가지번호>      예) a:민법:10700, a:상법:33503
  판례  p:<법원>:<사건번호>:<선고일>
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import config
from legal_text import cut_utf16, utf16_at

HIGHLIGHT_KINDS = ("요건", "효과", "예외", "함정")
GRADES = ("again", "unsure", "sure")     # 다시 보기, 애매함, 확실함
REASONS = ("주의", "오답")
SESSION_SIZE = 12        # 한 번에 5분 안팎
DAILY_CAP = 30           # 밀린 것이 많아도 하루에 내는 상한
LEECH_LAPSES = 4         # 네 번 놓치면 되풀이를 멈추고 따로 모은다
MAX_INTERVAL = 180
HISTORY_KEEP = 300
MAX_NOTE, MAX_QUOTE, MAX_CUE = 20_000, 2_000, 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS highlights(id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL, para INTEGER NOT NULL,
  s INTEGER NOT NULL, e INTEGER NOT NULL, whole INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL CHECK(kind IN ('요건','효과','예외','함정')), quote TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(ref, para, s, e));
CREATE INDEX IF NOT EXISTS highlights_ref ON highlights(ref);
CREATE TABLE IF NOT EXISTS notes(ref TEXT PRIMARY KEY, body TEXT NOT NULL, updated_at TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS bookmarks(ref TEXT PRIMARY KEY, created_at TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS review_items(ref TEXT PRIMARY KEY, reason TEXT NOT NULL CHECK(reason IN ('주의','오답')),
  cue TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL, due_on TEXT NOT NULL, interval_days INTEGER NOT NULL DEFAULT 1,
  growth REAL NOT NULL DEFAULT 2.2, reps INTEGER NOT NULL DEFAULT 0, lapses INTEGER NOT NULL DEFAULT 0,
  last_day TEXT, paused INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS review_due ON review_items(paused, due_on);
CREATE TABLE IF NOT EXISTS review_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT NOT NULL, grade TEXT NOT NULL, day TEXT NOT NULL,
  at TEXT NOT NULL, before TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS review_log_day ON review_log(day);
CREATE TABLE IF NOT EXISTS history(ref TEXT PRIMARY KEY, at TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS reading(ref TEXT PRIMARY KEY, sec INTEGER NOT NULL, para INTEGER NOT NULL, quote TEXT NOT NULL,
  at TEXT NOT NULL) WITHOUT ROWID;
"""

_REF = re.compile(r"^(?:a:(?P<law>[^:\n]{1,200}):(?P<sort>0|1|\d{3,7})|p:(?P<court>대법원|헌법재판소):(?P<no>[^:\n]{3,200}):(?P<date>\d{4}-\d\d-\d\d))\Z")


class StudyError(ValueError):
    pass


class Conflict(StudyError):
    def __init__(self, current: dict | None):
        super().__init__("다른 기기에서 먼저 바뀐 메모입니다.")
        self.current = current


def parse_ref(ref: str) -> dict:
    m = _REF.match(ref) if isinstance(ref, str) else None
    if not m:
        raise StudyError("ref 형식이 틀립니다.")
    if m["law"]:
        return {"type": "article", "law": m["law"], "sort": int(m["sort"])}
    return {"type": "decision", "court": m["court"], "case_no": m["no"], "date": m["date"]}


def next_state(item: dict, grade: str, today: date) -> dict:
    """복습 결과로 다음 날짜를 정한다.

    '애매함' 은 통과가 아니다. 힌트를 보고 떠올린 것을 통과로 치면 간격만 늘고 기억은 남지 않는다.
    """
    if grade not in GRADES:
        raise StudyError("grade 는 again, unsure, sure 가운데 하나여야 합니다.")
    ivl, growth, lapses = item["interval_days"], item["growth"], item["lapses"]
    paused = 0
    same_day = item["last_day"] == today.isoformat()
    if grade == "again":
        ivl = 1
        if not same_day:
            lapses, growth = lapses + 1, max(1.3, growth - 0.2)
        paused = int(lapses >= LEECH_LAPSES)
    elif grade == "unsure":
        ivl = max(1, ivl // 2)
        growth = max(1.3, growth - 0.05)
    elif same_day:
        ivl = 1                                   # 방금 본 것을 바로 맞힌 것은 간격을 늘리지 않는다
    else:
        last = date.fromisoformat(item["last_day"]) if item["last_day"] else None
        slept = (today - last).days if last else ivl
        base = max(ivl, min(slept, ivl * 3))      # 늦게 봤는데도 떠올렸으면 그만큼 쳐 준다
        ivl = min(MAX_INTERVAL, max(ivl + 1, round(base * growth)))
        growth = min(2.6, growth + 0.05)
    return {"interval_days": ivl, "growth": round(growth, 2), "lapses": lapses, "paused": paused,
            "reps": item["reps"] + 1, "last_day": today.isoformat(),
            "due_on": (today + timedelta(days=ivl)).isoformat()}


class StudyDB:
    def __init__(self, path: Path | None = None, today=config.study_day):
        self.path, self.today = Path(path or config.STUDY_DB), today
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        for f in (self.path, *(self.path.with_name(self.path.name + x) for x in ("-wal", "-shm"))):
            if hasattr(os, "getuid") and f.exists() and f.stat().st_uid == os.getuid() and f.stat().st_mode & 0o077:
                f.chmod(0o600)                    # 전부터 있던 파일도 나만 읽게 한다
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        try:
            self._con.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA busy_timeout=3000;" + SCHEMA)
        except BaseException:
            self._con.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._con.close()

    @contextmanager
    def _tx(self):
        with self._lock:
            self._con.execute("BEGIN IMMEDIATE")
            try:
                yield self._con
                self._con.execute("COMMIT")
            except BaseException:
                self._con.execute("ROLLBACK")
                raise

    def _all(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._con.execute(sql, args)]

    def _one(self, sql: str, args=()) -> dict | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    @staticmethod
    def _now() -> str:
        return datetime.now(config.KST).isoformat(timespec="milliseconds")

    # ── 한 조문·판례에 붙은 것 ────────────────────────────────
    def mine(self, ref: str) -> dict:
        parse_ref(ref)
        item = self._one("SELECT reason, cue, due_on, paused FROM review_items WHERE ref=?", (ref,))
        return {"highlights": self._all("SELECT id, para, s, e, whole, kind, quote FROM highlights WHERE ref=? ORDER BY para, s", (ref,)),
                "note": self._one("SELECT body, updated_at FROM notes WHERE ref=?", (ref,)),
                "bookmarked": self._one("SELECT 1 x FROM bookmarks WHERE ref=?", (ref,)) is not None,
                "review": item}

    # ── 표시 ─────────────────────────────────────────────────
    def add_highlight(self, ref: str, para: int, s: int, e: int, kind: str, quote: str, whole: bool = False) -> dict:
        if parse_ref(ref)["type"] != "article":
            raise StudyError("표시는 조문에만 남길 수 있습니다.")
        if kind not in HIGHLIGHT_KINDS:
            raise StudyError("표시 종류가 틀립니다.")
        if not (0 <= para < 2000 and 0 <= s < e <= 200_000) or not quote or len(quote) > MAX_QUOTE:
            raise StudyError("표시 범위가 틀립니다.")
        with self._tx() as c:
            # 겹치는 표시는 새것이 대신한다
            c.execute("DELETE FROM highlights WHERE ref=? AND para=? AND s<? AND e>?", (ref, para, e, s))
            cur = c.execute("INSERT INTO highlights(ref,para,s,e,whole,kind,quote,created_at) VALUES(?,?,?,?,?,?,?,?)",
                            (ref, para, s, e, int(whole), kind, quote, self._now()))
            return {"id": cur.lastrowid}

    def delete_highlight(self, hid: int) -> bool:
        with self._tx() as c:
            return c.execute("DELETE FROM highlights WHERE id=?", (hid,)).rowcount > 0

    # ── 메모 ─────────────────────────────────────────────────
    def put_note(self, ref: str, body: str, base: str | None) -> dict | None:
        """base 는 화면이 읽었을 때의 updated_at. 그사이 바뀌었으면 덮지 않는다."""
        parse_ref(ref)
        if not isinstance(body, str) or len(body) > MAX_NOTE:
            raise StudyError(f"메모는 {MAX_NOTE:,}자까지 쓸 수 있습니다.")
        body = body.replace("\r\n", "\n").strip("\n")
        with self._tx() as c:
            cur = c.execute("SELECT body, updated_at FROM notes WHERE ref=?", (ref,)).fetchone()
            if (cur["updated_at"] if cur else None) != base and not (cur and cur["body"] == body):
                raise Conflict(dict(cur) if cur else None)
            if not body.strip():
                c.execute("DELETE FROM notes WHERE ref=?", (ref,))
                return None
            now = self._now()
            c.execute("INSERT INTO notes VALUES(?,?,?) ON CONFLICT(ref) DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at",
                      (ref, body, now))
            return {"body": body, "updated_at": now}

    # ── 북마크, 최근 ──────────────────────────────────────────
    def set_bookmark(self, ref: str, on: bool) -> None:
        parse_ref(ref)
        with self._tx() as c:
            if on:
                c.execute("INSERT OR IGNORE INTO bookmarks VALUES(?,?)", (ref, self._now()))
            else:
                c.execute("DELETE FROM bookmarks WHERE ref=?", (ref,))

    def touch(self, ref: str) -> None:
        parse_ref(ref)
        with self._tx() as c:
            c.execute("INSERT INTO history VALUES(?,?) ON CONFLICT(ref) DO UPDATE SET at=excluded.at", (ref, self._now()))
            c.execute("DELETE FROM history WHERE ref NOT IN (SELECT ref FROM history ORDER BY at DESC LIMIT ?)", (HISTORY_KEEP,))

    def history(self, kind: str | None = None, limit: int = 30) -> list[dict]:
        pre = {"article": "a:%", "decision": "p:%"}.get(kind, "%")
        return self._all("SELECT ref, at FROM history WHERE ref LIKE ? ORDER BY at DESC LIMIT ?", (pre, limit))

    # ── 읽던 자리 ─────────────────────────────────────────────
    def reading(self, ref: str) -> dict | None:
        return self._one("SELECT sec, para, quote, at FROM reading WHERE ref=?", (ref,))

    def put_reading(self, ref: str, sec: int, para: int, quote: str) -> None:
        """판례에서 읽던 문단. 문단 번호가 밀려도 찾도록 첫머리 글귀를 함께 적는다."""
        if parse_ref(ref)["type"] != "decision":
            raise StudyError("읽던 자리는 판례에만 남깁니다.")
        if not (0 <= sec < 500 and 0 <= para < 5000) or not isinstance(quote, str) or not 0 < len(quote) <= 80:
            raise StudyError("읽던 자리 값이 틀립니다.")
        with self._tx() as c:
            c.execute("INSERT INTO reading VALUES(?,?,?,?,?) ON CONFLICT(ref) DO UPDATE SET sec=excluded.sec, para=excluded.para, "
                      "quote=excluded.quote, at=excluded.at", (ref, sec, para, quote, self._now()))
            c.execute("DELETE FROM reading WHERE ref NOT IN (SELECT ref FROM reading ORDER BY at DESC LIMIT ?)", (HISTORY_KEEP,))

    def clear_reading(self, ref: str) -> bool:
        parse_ref(ref)
        with self._tx() as c:
            return c.execute("DELETE FROM reading WHERE ref=?", (ref,)).rowcount > 0

    def lists(self) -> dict:
        return {"notes": self._all("SELECT ref, body, updated_at FROM notes ORDER BY updated_at DESC"),
                "bookmarks": self._all("SELECT ref, created_at FROM bookmarks ORDER BY created_at DESC"),
                "highlights": self._all("SELECT id, ref, para, s, e, kind, quote, created_at FROM highlights ORDER BY id DESC")}

    # ── 복습 ─────────────────────────────────────────────────
    def add_review(self, ref: str, reason: str = "주의", cue: str | None = None) -> dict:
        parse_ref(ref)
        if reason not in REASONS or (cue is not None and (not isinstance(cue, str) or len(cue) > MAX_CUE)):
            raise StudyError("복습 항목 값이 틀립니다.")
        due = (self.today() + timedelta(days=1)).isoformat()    # 방금 읽은 것은 내일부터
        with self._tx() as c:
            c.execute("INSERT INTO review_items(ref,reason,cue,added_at,due_on) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(ref) DO UPDATE SET reason=excluded.reason, cue=CASE WHEN ? THEN excluded.cue ELSE cue END",
                      (ref, reason, (cue or "").strip(), self._now(), due, cue is not None))
        return self._one("SELECT * FROM review_items WHERE ref=?", (ref,))

    def remove_review(self, ref: str) -> bool:
        with self._tx() as c:
            return c.execute("DELETE FROM review_items WHERE ref=?", (ref,)).rowcount > 0

    def resume_review(self, ref: str) -> bool:
        """멈춘 항목을 다시 넣는다. 놓친 횟수는 0 부터."""
        due = (self.today() + timedelta(days=1)).isoformat()
        with self._tx() as c:
            return c.execute("UPDATE review_items SET paused=0, lapses=0, interval_days=1, growth=2.2, due_on=? WHERE ref=? AND paused=1",
                             (due, ref)).rowcount > 0

    def queue(self, extra: bool = False, opens=lambda ref: True, skip=()) -> dict:
        """오늘 볼 것. 밀렸으면 아직 기억이 남았을 것(간격에 비해 덜 늦은 것)부터 낸다.

        지금 자료로 열 수 없는 것(opens 가 거짓)은 개수와 하루 상한을 세기 전에 gone 으로 따로 뺀다. 기록은 지우지 않는다.
        이번 복습에서 펼치지 못해 건너뛴 것(skip)도 자리를 채우기 전에 빼서, 뒤의 것이 막히지 않게 한다. 판정은 남기지 않는다.
        """
        today = self.today()
        rows = self._all("SELECT * FROM review_items WHERE paused=0 AND due_on<=?", (today.isoformat(),))
        gone = [r for r in rows if not opens(r["ref"])]
        rows = [r for r in rows if r not in gone]
        skipped = sum(r["ref"] in skip for r in rows)
        rows = [r for r in rows if r["ref"] not in skip]
        rows.sort(key=lambda r: ((today - date.fromisoformat(r["due_on"])).days / r["interval_days"], r["due_on"], r["ref"]))
        done = self._one("SELECT count(DISTINCT ref) n FROM review_log WHERE day=?", (today.isoformat(),))["n"]
        room = SESSION_SIZE if extra else max(0, min(SESSION_SIZE, DAILY_CAP - done))
        later = self._all("SELECT ref, due_on FROM review_items WHERE paused=0 AND due_on>? ORDER BY due_on", (today.isoformat(),))
        nxt = next((r["due_on"] for r in later if opens(r["ref"])), None)
        paused = self._all("SELECT * FROM review_items WHERE paused=1 ORDER BY due_on DESC")
        gone += [r for r in paused if not opens(r["ref"])]
        total = self._one("SELECT count(*) n FROM review_items")["n"]
        return {"items": rows[:room], "due": len(rows), "done_today": done, "next_due": nxt, "total": total,
                "capped": bool(rows) and room == 0, "skipped": skipped, "gone": gone, "paused": [r for r in paused if r not in gone]}

    def grade(self, ref: str, grade: str) -> dict:
        today = self.today()
        with self._tx() as c:
            row = c.execute("SELECT * FROM review_items WHERE ref=?", (ref,)).fetchone()
            if row is None:
                raise StudyError("복습 목록에 없는 항목입니다.")
            new = next_state(dict(row), grade, today)
            log = c.execute("INSERT INTO review_log(ref,grade,day,at,before) VALUES(?,?,?,?,?)",
                            (ref, grade, today.isoformat(), self._now(), json.dumps(dict(row), ensure_ascii=False))).lastrowid
            c.execute("UPDATE review_items SET interval_days=:interval_days, growth=:growth, lapses=:lapses, paused=:paused, "
                      "reps=:reps, last_day=:last_day, due_on=:due_on WHERE ref=:ref", {**new, "ref": ref})
        return {**new, "log_id": log}

    def undo(self, log_id: int) -> bool:
        """잘못 누른 판정 하나를 되돌린다. 그 항목의 마지막 판정이고, 그 뒤에 뺐다가 다시 넣지 않았을 때만 된다."""
        with self._tx() as c:
            log = c.execute("SELECT * FROM review_log WHERE id=?", (log_id,)).fetchone()
            if log is None or c.execute("SELECT 1 FROM review_log WHERE ref=? AND id>?", (log["ref"], log_id)).fetchone():
                return False
            old = json.loads(log["before"])
            back = c.execute("UPDATE review_items SET interval_days=:interval_days, growth=:growth, lapses=:lapses, paused=:paused, "
                             "reps=:reps, last_day=:last_day, due_on=:due_on WHERE ref=:ref AND added_at=:added_at", old)
            if back.rowcount != 1:
                return False
            c.execute("DELETE FROM review_log WHERE id=?", (log_id,))
            return True

    def review_items(self) -> list[dict]:
        return self._all("SELECT * FROM review_items ORDER BY due_on, ref")


def _finds(text: str, quote: str) -> list[int]:
    """글귀가 나오는 자리 모두. 서로 겹쳐 나오는 것도 따로 센다."""
    out, at = [], text.find(quote)
    while at >= 0:
        out.append(at)
        at = text.find(quote, at + 1)
    return out


def reanchor(highlights: list[dict], paras: list[dict]) -> list[dict]:
    """개정으로 글이 바뀌었으면 인용한 글귀를 다시 찾는다. 한 곳으로 정해지지 않으면 lost 로 돌려준다."""
    out = []
    for h in highlights:
        h = dict(h)
        text = paras[h["para"]]["text"] if h["para"] < len(paras) else ""
        if cut_utf16(text, h["s"], h["e"]) != h["quote"]:
            spots = [(i, at) for i, p in enumerate(paras) for at in _finds(p["text"], h["quote"])]
            if len(spots) == 1:
                h["para"], at = spots[0]
                text = paras[h["para"]]["text"]
                h["s"], h["e"] = utf16_at(text, at), utf16_at(text, at + len(h["quote"]))
            else:
                h["lost"] = True
        out.append(h)
    return out
