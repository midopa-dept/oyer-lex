"""O/X 카드(JSONL)를 읽기만 한다. 파일이 없으면 기능이 꺼진다.

두 가지 꼴을 읽는다. 한 파일에 섞여 있어도 된다.
- 개인 카드: {"kind": "ox", "card_id", "front", "answer", "back", "article" 또는 "all_articles", "source": {"law_as_of"}}
  조문 번호는 민법의 것이다.
- oyer-bench 의 oyer_ox_v2.jsonl (CC BY 4.0): {"format": "ox", "id", "statement", "gold", "source_type", ...}
  조문 문항은 그 법의 조문 화면에, 판례 문항은 그 판례 화면에 붙는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import config

_ART = re.compile(r"^제(\d+)조(?:의(\d+))?$")
_LAW_NAMES = {"헌법": "대한민국헌법"}
CREDIT = "oyer_ox_v2 (oyer-bench), CC BY 4.0"


def _sort(article) -> int | None:
    m = _ART.match(article) if isinstance(article, str) else None
    return int(m[1]) * 100 + int(m[2] or 0) if m else None


def _strings(c: dict, keys) -> bool:
    return all(isinstance(c.get(k), str) for k in keys)


class OxCards:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.CARDS_JSONL)
        self._mark: tuple | None = None
        self._articles: dict[tuple[str, int], list[dict]] = {}
        self._decisions: dict[tuple[str, str, str], list[dict]] = {}
        self._count = 0

    def _load(self) -> None:
        try:
            st = self.path.stat()
        except OSError:
            self._articles, self._decisions, self._count, self._mark = {}, {}, 0, None
            return
        mark = (st.st_size, st.st_mtime_ns)
        if mark == self._mark:
            return
        articles: dict = {}
        decisions: dict = {}
        ids = set()
        with self.path.open(encoding="utf-8") as f:
            for line in f:                                # splitlines() 는 글 속의 U+2028 에서도 끊는다
                try:
                    c = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(c, dict):
                    continue
                if c.get("kind") == "ox":
                    hit = _private(c, articles)
                elif c.get("format") == "ox":
                    hit = _public(c, articles, decisions)
                else:
                    continue
                if hit:
                    ids.add(hit)
        self._articles, self._decisions, self._count, self._mark = articles, decisions, len(ids), mark

    def for_article(self, law: str, sort: int) -> list[dict]:
        self._load()
        return self._articles.get((law, sort), [])

    def for_decision(self, court: str, case_no: str, date: str) -> list[dict]:
        self._load()
        return self._decisions.get((court, case_no, date), [])

    def count(self) -> int:
        self._load()
        return self._count


def _private(c: dict, articles: dict) -> str | None:
    if c.get("answer") not in ("O", "X") or not _strings(c, ("card_id", "front", "back")):
        return None
    hit = None
    source = c.get("source") if isinstance(c.get("source"), dict) else {}
    for art in c.get("all_articles") or [c.get("article")]:
        sort = _sort(art)
        if sort is not None:
            hit = c["card_id"]
            articles.setdefault(("민법", sort), []).append(
                {"id": c["card_id"], "front": c["front"], "answer": c["answer"], "back": c["back"],
                 "as_of": source.get("law_as_of")})
    return hit


def _public(c: dict, articles: dict, decisions: dict) -> str | None:
    if c.get("gold") not in ("O", "X") or not _strings(c, ("id", "statement", "original_sentence")):
        return None
    card = {"id": c["id"], "front": c["statement"], "answer": c["gold"], "back": f'{c["gold"]}. {c["original_sentence"]}',
            "as_of": c.get("law_as_of"), "credit": CREDIT}
    if c.get("source_type") == "statute" and _strings(c, ("law_name",)):
        sort = _sort(c.get("article"))
        if sort is None:
            return None
        articles.setdefault((_LAW_NAMES.get(c["law_name"], c["law_name"]), sort), []).append(card)
    elif c.get("source_type") == "precedent" and _strings(c, ("court", "case_no", "decided_on")):
        decisions.setdefault((c["court"], c["case_no"], c["decided_on"]), []).append(card)
    else:
        return None
    return c["id"]
