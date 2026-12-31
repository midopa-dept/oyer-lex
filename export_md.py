"""메모·표시·북마크·복습 목록을 마크다운 한 파일로 만든다."""
from __future__ import annotations

from datetime import datetime

import config
from legal_db import LegalDB
from legal_text import article_name
from study_db import StudyDB, parse_ref

KIND_ORDER = {"요건": 0, "효과": 1, "예외": 2, "함정": 3}
KIND_LABEL = {"요건": "요건", "효과": "효과", "예외": "예외·단서", "함정": "함정·주의"}


def _title(law_db: LegalDB, ref: str) -> tuple[tuple, str]:
    r = parse_ref(ref)
    if r["type"] == "article":
        rank = law_db.laws.get(r["law"], {}).get("rank", 9999)
        lab = law_db.label(r["law"], r["sort"])
        name = f"{r['law']} {article_name(*divmod(r['sort'], 100))}"
        if lab and lab["title"]:
            name += f"({lab['title']})"
        if lab and lab["not_yet"]:
            name += f" [{lab['not_yet']} 시행 예정]"
        if not lab:
            name += " [지금 자료에 없음]"
        return (0, rank, r["sort"]), name
    return (1, 0, -int(r["date"].replace("-", ""))), f"{r['court']} {r['date']} {r['case_no']}"


def export_markdown(law_db: LegalDB, study: StudyDB) -> str:
    data = study.lists()
    notes = {n["ref"]: n for n in data["notes"]}
    marks: dict[str, list[dict]] = {}
    for h in data["highlights"]:
        marks.setdefault(h["ref"], []).append(h)
    saved = {b["ref"] for b in data["bookmarks"]}
    review = {r["ref"]: r for r in study.review_items()}
    refs = sorted({*notes, *marks, *saved, *review}, key=lambda x: _title(law_db, x)[0])
    now = datetime.now(config.KST).strftime("%Y-%m-%d %H:%M")
    out = ["# 내 법전 기록", "", f"내보낸 때: {now} (한국 시각)",
           f"메모 {len(notes)}개, 표시 {len(data['highlights'])}개, 북마크 {len(saved)}개, 복습 {len(review)}개", ""]
    for ref in refs:
        out += [f"## {_title(law_db, ref)[1]}", ""]
        info = []
        if ref in saved:
            info.append("북마크")
        if ref in review:
            r = review[ref]
            info.append(f"복습({r['reason']}, " + ("멈춤" if r["paused"] else f"다음 {r['due_on']}") + ")")
        if info:
            out += [", ".join(info), ""]
        if ref in review and review[ref]["cue"]:
            out += [f"떠올릴 단서: {_line(review[ref]['cue'])}", ""]
        for h in sorted(marks.get(ref, []), key=lambda h: (KIND_ORDER[h["kind"]], h["para"], h["s"])):
            out.append(f"- **{KIND_LABEL[h['kind']]}** {_line(h['quote'])}")
        if ref in marks:
            out.append("")
        if ref in notes:
            out += [notes[ref]["body"], ""]
    if not refs:
        out.append("아직 남긴 기록이 없습니다.")
    return "\n".join(out).rstrip() + "\n"


def _line(s: str) -> str:
    return " ".join(s.split())
