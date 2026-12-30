#!/usr/bin/env python3
"""원본 DB 에서 재배포 조건이 확인된 출처의 글만 옮겨 담은 새 원본을 만든다. 들어온 원본은 읽기만 한다.

    python tools/export_clean_archive.py --archive data/legal_archive.db --out <새 파일>

지우는 방식이 아니라 새 파일에 필요한 표의 필요한 행만 옮긴다. 그래서 뺀 글이 파일의 빈 자리에 남지 않고,
여기 적지 않은 표는 따라가지 않는다. 출처는 build_index.PUBLIC_SOURCES 만 남긴다(모르면 뺀다).
남에게 줄 때는 DATA_LICENSE.md 를 함께 준다(CC BY 4.0 과 MIT 표시 의무).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_index  # noqa: E402
import config  # noqa: E402
import pair_swap  # noqa: E402

_KEPT_DECISION = "IN (SELECT decision_id FROM main.decisions)"
_KEPT_RAW = "IN (SELECT raw_sha256 FROM main.raw_documents)"
# (표, 남길 행). 앞에서 옮긴 표를 보고 거르므로 순서를 바꾸지 않는다
TABLES = (
    ("sources", "code IN (SELECT code FROM temp.public_codes)"),
    ("raw_documents", "source_id IN (SELECT source_id FROM main.sources)"),
    ("statutes", "1"),
    ("statute_names", "1"),
    ("statute_versions", f"raw_sha256 {_KEPT_RAW}"),
    ("article_lineage", "1"),
    ("decisions", f"raw_sha256 {_KEPT_RAW}"),
    ("decision_case_nos", f"decision_id {_KEPT_DECISION}"),
    ("decision_opinions", f"decision_id {_KEPT_DECISION}"),
    ("issue_units", f"decision_id {_KEPT_DECISION}"),
    ("issue_articles", "issue_id IN (SELECT issue_id FROM main.issue_units)"),
    ("citation_edges", f"src_id {_KEPT_DECISION}"),
    ("citation_contexts", f"src_id {_KEPT_DECISION}"),
)
OPTIONAL = {"article_lineage"}
EMPTY = ("fetch_runs",)         # 칸만 만든다. raw_documents.run_id 가 이 표를 가리킨다
# 옮긴 뒤 부모가 없는 행이 있으면 안 되는 관계: (자식, 칸, 부모, 칸)
LINKS = (
    ("raw_documents", "source_id", "sources", "source_id"),
    ("statute_names", "statute_id", "statutes", "statute_id"),
    ("statute_versions", "statute_id", "statutes", "statute_id"),
    ("statute_versions", "raw_sha256", "raw_documents", "raw_sha256"),
    ("decisions", "raw_sha256", "raw_documents", "raw_sha256"),
    ("decision_case_nos", "decision_id", "decisions", "decision_id"),
    ("decision_opinions", "decision_id", "decisions", "decision_id"),
    ("issue_units", "decision_id", "decisions", "decision_id"),
    ("issue_articles", "issue_id", "issue_units", "issue_id"),
    ("citation_edges", "src_id", "decisions", "decision_id"),
    ("citation_contexts", "src_id", "decisions", "decision_id"),
)


class ExportError(RuntimeError):
    pass


def license_note(code: str) -> str:
    """원본의 메모 칸은 옮기지 않고 출처 조건만 새로 적는다."""
    if code.startswith("law.go.kr"):
        return "국가법령정보센터 Open API(공공저작물)"
    if code == "legacy/legalize-kr-prec":
        return "판례 원문: 공공저작물 · 구조/메타: MIT (legalize-kr/precedent-kr rev 9495fbb325e9)"
    if code == "hf/detc":
        return "CC BY 4.0 · mosshoon/korean-constitutional-decisions (rev 18db5e910df7d214d549a72d7b58505027afa0a8)"
    return "국가법령정보센터에서 앞서 받은 수집본(법령·판결: 저작권법 제7조)"


def _copy(db: sqlite3.Connection) -> None:
    present = dict(db.execute("SELECT name, sql FROM src.sqlite_master WHERE type='table'"))
    missing = [t for t, _ in TABLES if t not in present and t not in OPTIONAL]
    if missing:
        raise ExportError(f"원본 DB 에 필요한 표가 없다: {', '.join(missing)}")
    names = [t for t, _ in TABLES if t in present] + [t for t in EMPTY if t in present]
    db.execute("CREATE TEMP TABLE public_codes(code TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO temp.public_codes VALUES(?)", [(c,) for c in build_index.PUBLIC_SOURCES])
    for name in names:
        db.execute(present[name])
    for name, keep in TABLES:
        if name not in present:
            continue
        columns = [r[1] for r in db.execute(f"PRAGMA src.table_info({name})")]
        values = ["NULL" if c in ("run_id", "license_note") else f'"{c}"' for c in columns]
        into = ", ".join(f'"{c}"' for c in columns)
        db.execute(f"INSERT INTO main.{name}({into}) SELECT {', '.join(values)} FROM src.{name} WHERE {keep}")
        if name == "sources" and "license_note" in columns:
            db.executemany("UPDATE main.sources SET license_note=? WHERE code=?",
                           [(license_note(c), c) for (c,) in db.execute("SELECT code FROM main.sources").fetchall()])
    # 색인과 방아쇠는 다 옮긴 뒤에 만든다
    for name, sql in db.execute("SELECT tbl_name, sql FROM src.sqlite_master WHERE type IN ('index','trigger') "
                                "AND sql IS NOT NULL").fetchall():
        if name in names:
            db.execute(sql)


def verify(db: sqlite3.Connection) -> dict:
    """새 원본에 빼야 할 글이나 끊긴 연결이 남아 있으면 ExportError."""
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ExportError("integrity_check 실패")
    public = build_index.public_hashes(db)
    outside = sum(c not in build_index.PUBLIC_SOURCES for (c,) in db.execute(
        "SELECT s.code FROM raw_documents r LEFT JOIN sources s USING(source_id)"))
    outside += sum(c not in build_index.PUBLIC_SOURCES for (c,) in db.execute("SELECT code FROM sources"))
    outside += sum(h not in public for (h,) in db.execute("SELECT raw_sha256 FROM decisions"))
    if outside:
        raise ExportError(f"재배포 조건이 확인되지 않은 행이 {outside}건 남았다")
    broken = 0
    for child, column, parent, key in LINKS:
        broken += db.execute(f"SELECT count(*) FROM {child} WHERE {column} IS NOT NULL AND {column} NOT IN "
                             f"(SELECT {key} FROM {parent} WHERE {key} IS NOT NULL)").fetchone()[0]
    if broken:
        raise ExportError(f"부모가 없는 행이 {broken}건 있다")
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("statutes", "statute_versions", "decisions", "raw_documents")}


def export(archive: Path, out: Path, say=print) -> dict:
    config.check_distinct(원본=archive, 출력=out, 색인=config.INDEX_DB, 학습기록=config.STUDY_DB)
    if not archive.is_file():
        raise ExportError("원본 DB 가 없다")
    wal = Path(f"{archive}-wal")
    if wal.exists() and wal.stat().st_size:
        raise ExportError("원본 DB 에 아직 합쳐지지 않은 -wal 이 있다. 원본에 쓰는 프로그램을 끝내고 다시 돌린다")
    if out.is_dir():
        raise ExportError("출력 자리에 폴더가 있다")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(f"{out}.building.{os.getpid()}")
    mark = build_index.stat_mark(archive)
    try:
        tmp.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(config.db_uri(tmp, "mode=rwc"), uri=True)) as db:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("ATTACH DATABASE ? AS src", (config.db_uri(archive, "mode=ro&immutable=1"),))
            total = db.execute("SELECT count(*) FROM src.decisions").fetchone()[0]
            say("공개할 수 있는 행만 옮긴다")
            _copy(db)
            db.commit()
            db.execute("DETACH DATABASE src")
            say("점검한다")
            counts = verify(db)
        if build_index.stat_mark(archive) != mark:
            raise ExportError("옮기는 동안 원본 DB 가 바뀌었다. 다시 돌린다")
        pair_swap.fsync_file(tmp)
        os.replace(tmp, out)
        pair_swap.fsync_dir(out.parent)
    finally:
        tmp.unlink(missing_ok=True)
    return {**counts, "excluded_decisions": total - counts["decisions"], "bytes": out.stat().st_size}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="재배포할 수 있는 글만 담은 원본 DB 를 만든다", allow_abbrev=False)
    ap.add_argument("--archive", type=Path, default=config.ARCHIVE_DB)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        result = export(a.archive, a.out, say=lambda s: print(s, file=sys.stderr, flush=True))
    except (ExportError, config.PathCollision, sqlite3.Error, OSError) as e:
        print(f"내보내지 못했다: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
