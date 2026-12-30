"""판례 목록에 보일 카드. 사건명·결론·쟁점·요지를 공개 원문에서 규칙으로 오려 낸다.

첫 줄은 '사건명 · 사건번호 · 결론', 쟁점이 여럿이거나 길면 쟁점 한 줄, 그다음 요지 첫머리다.
사건명·쟁점·요지는 원문에서 그대로 자른 것이고, 자른 자리에는 '…' 를 둔다. 새로 짓거나 줄여 쓴 문장은 없다.
결론만은 주문을 읽어 붙인 이름표다('파기환송', '일부 파기환송'). 분명히 읽히지 않으면 붙이지 않는다.
"""
from __future__ import annotations

import re

from legal_text import squash

_CHARGE_END = re.compile(r"(?:위반|죄|치상|치사|상해|폭행|사기|횡령|배임|절도|강도|강간|추행|살인|미수|방해|위조|변조|행사|기재|손괴|협박|침입|감금|모욕|훼손|도박|방화|"
                         r"수재|증재|은닉|도피|교사|방조|공여|수수|수뢰|알선|음모|예비|공갈|무고|위증|유기|취득|면탈|간음|사용|남용|확인|취소|청구|이의|반환|인도|말소|등기|금|등|\))$")
_NOTE = re.compile(r"[{｛][^{}｛｝]*[}｝]|\[[^\[\]]*\]")
_ORDER = re.compile(r"[【\[]\s*주\s*문\s*[】\]]\s*(.{2,1500}?)(?=[【\[]\s*(?:이\s*유|청\s*구|참\s*조|판\s*시|재\s*판)|\Z)", re.S)
_ASKED = re.compile(r"(상고|재항고|특별항고|항고|재심청구|재심의\s*소|소송수계신청|신청|이의신청|비약적상고|청구|(?<![가-힣])소)\s*(?:를|을|는|은)?\s*(?:(?:모두|각각|각|전부|이를)\s*){0,3}(기각|각하)\s*(?:한다|하고|하며)")
# 이번 주문의 명령. 띄어쓰기를 없앤 글에서 찾는다
_DO = re.compile(r"(파기|파훼|환송|이송|기각|각하|취소|변경|인용|선고|경정|확정|인가|허가)(?:한다|하다(?=[.。])|하고|하며|하여|함(?=$|[.。,]))")
_PAST = re.compile(r"(?:파기)?환송(?:전|후|판결|받은)(?:의)?(?:원심|당심|항소심)?(?:판결|결정)?|(?:취소|변경|파기|경정|확정)하여(?:달라|줄것)")
_AIM = re.compile(r"【?\s*(?:(?:준?재심|상고|항고|신청|청구)\s*){1,3}(?:의\s*)?취지")       # 주문 뒤에 붙어 온 청구취지는 명령이 아니다
_OWN = re.compile(r"추징한다|몰수한다|지급하라|이행하라|인도하라|처한다|무죄(?:[.。]|$|임|를선고)|면소(?:[.。]|$|한다)|확인한다|형을면제|선고를유예|공소를기각")
_LOST = re.compile(r"(?:상고|재항고|특별항고)(?:를|을|는|은)?(?:모두|각각|각|전부|이를){0,3}(?:기각|각하)(?:한다|하고|하며|하여|함)")
# 물음 끝의 답: (적극), (소극), (원칙적 적극), (한정 소극), (무효) …
_ANSWER = re.compile(r"\s*[(（]\s*((?:[^()（）]{0,14}\s)?(?:적극|소극)|유효|무효|긍정|부정|합헌|위헌|헌법불합치|한정합헌|한정위헌|각하|기각|인용)\s*[)）]\s*[.。]?\s*$")
_ITEM = re.compile(r"(?:^|(?<=[\s)）.]))(?:\[\d{1,2}\]|[가-하]\.(?=\s)|\d{1,2}\.(?=\s[^\d]))\s*")
_LEAD = re.compile(r"^\s*(?:(?:\[\d{1,2}\]|[가-하]\.\s|\d{1,2}\.\s|\[(?:다수의견|법정의견|전원일치)\]|\((?:다수의견|법정의견)\))\s*)+")
_TURN = re.compile(r"파기|위헌|헌법불합치|인용|취소|한정|해산|파면")


def short_name(name: str | None, width: int = 48) -> tuple[str, int]:
    """(보일 사건명, 뒤에 더 있는 죄명·청구의 수). 죄명이 줄줄이 이어진 사건명은 첫 죄명만 남긴다."""
    text = _NOTE.sub("", name or "").strip()
    text = text or (name or "").strip()
    if not text:
        return "", 0
    parts, depth, at = [], 0, 0
    for i, ch in enumerate(text):
        depth += (ch in "(（") - (ch in ")）")
        # '음반·비디오물', '표시·광고' 처럼 이름 속의 가운뎃점은 나누지 않는다
        if ch in "·ㆍ" and depth <= 0 and _CHARGE_END.search(text[at:i]):
            parts.append(text[at:i])
            at = i + 1
    parts.append(text[at:])
    if len(text) <= 24:
        return text, 0
    head = parts[0].strip()
    return (head if len(head) <= width else head[:width].rstrip() + "…"), len(parts) - 1


def order_of(body: str | None) -> str | None:
    """본문에서 주문만. 못 찾으면 None."""
    m = _ORDER.search(body or "")
    return m[1].strip() if m else None


def outcome(disposition: str | None, body: str | None = None) -> dict | None:
    """결론 딱지 {'t': 글, 'turn': 아래 판단이나 법률을 뒤집었는지}. 주문에서 분명히 읽히지 않으면 붙이지 않는다."""
    word = (disposition or "").strip() or read_order(order_of(body))
    return {"t": word[:24], "turn": bool(_TURN.search(word))} if word else None


def read_order(order: str | None) -> str | None:
    """주문이 이번에 명한 것만 읽어 결론의 이름을 준다. 섞였거나 분명하지 않으면 None 이고, 화면은 딱지 없이 원문을 보인다.

    띄어쓰기는 믿지 않는다('파기하 고'). '환송 전 원심판결' 처럼 지난 절차를 부르는 말은 먼저 지우고,
    '한다·하고·하며' 로 끝난 명령만 센다('기각한 부분', '환송받은' 은 명령이 아니다).
    """
    order = _AIM.split(order or "")[0]
    flat = _PAST.sub("", re.sub(r"\s+", "", order))
    done = list(_DO.finditer(flat))
    did, ends = {m[1] for m in done}, sum(m[1] in ("기각", "각하") for m in done)
    if did & {"파기", "파훼"}:
        what = [flat[flat.rfind("다.", 0, m.start()) + 1:m.start()] for m in done if m[1] in ("파기", "파훼")]
        some, lost = any(re.search(r"부분|(?:판결|결정|명령)중", x) for x in what), len(_LOST.findall(flat))
        own = ends > lost or "변경" in did or bool(_OWN.search(flat))      # 대법원이 직접 낸 결론이 있다
        back = did & {"환송", "이송"}
        if len(back) > 1 or back and own or not back and lost and not some:
            return None                                     # 당사자나 청구마다 결론이 갈렸다
        word = "파기" + (back.pop() if back else "자판" if own or "취소" in did else "")
        return ("일부 " if some or lost else "") + word
    asked = _ASKED.findall(re.sub(r"\s+", " ", order))
    if not asked or did - {"기각", "각하", "경정"} or _OWN.search(flat) or len(asked) != ends:
        return None                                         # 기각·각하 말고 다른 명령이 있거나, 무엇을 기각했는지 다 읽지 못했다
    said = {(re.sub(r"\s", "", a), b) for a, b in asked}
    if len(said) == 1:
        return "".join(next(iter(said)))
    words = {b for _, b in said}
    return words.pop() if len(words) == 1 else "기각·각하"


def split_items(text: str | None) -> list[str]:
    """'[1] … [2] …' 나 '가. … 나. …' 를 쟁점마다 나눈다."""
    text = text or ""
    marks = [m.start() for m in _ITEM.finditer(text)]
    if not marks or text[:marks[0]].strip():
        marks = [0, *marks]
    return [x for a, b in zip(marks, [*marks[1:], len(text)]) if (x := text[a:b].strip())]


def answer_of(question: str) -> tuple[str, str | None]:
    """물음과 그 끝에 적힌 답을 가른다."""
    m = _ANSWER.search(question)
    return (question[:m.start()].rstrip(), re.sub(r"\s+", " ", m[1].strip())) if m else (question, None)


def cut(text: str | None, width: int) -> str:
    """앞머리만. 문장이 끝나는 자리가 알맞게 있으면 거기서 자른다. 줄바꿈은 빈칸으로 편다."""
    text = re.sub(r"\s+", " ", _LEAD.sub("", text or "")).strip()
    if len(text) <= width:
        return text
    stop = [m.end() for m in re.finditer(r"다\.(?=\s)", text[:width])]
    return (text[:stop[-1]] if stop and stop[-1] >= width // 2 else text[:width].rstrip()) + " …"


def best(units: list[dict], terms: list[str], question: str | None = None) -> dict | None:
    """물음의 낱말이 가장 많이 든 쟁점. 조문에서 왔으면 그 조문을 다룬 쟁점."""
    if question:
        hit = next((u for u in units if u["question"] == question), None)
        if hit:
            return hit
    flat = [squash(f'{u["question"] or ""} {u["holding"] or ""}') for u in units]
    return max(enumerate(units), key=lambda x: (sum(t in flat[x[0]] for t in terms), -x[0]))[1] if units else None


def make(name: str | None, result: dict | None, units: list[dict], terms: list[str] = (), question: str | None = None) -> dict:
    """화면에 줄 카드. units 는 [{'question', 'holding'}]. holding 이 없으면 물음과 답만 보인다."""
    title, more = short_name(name)
    out = {"title": title, "more": more, "result": result, "units": len(units), "issue": None, "answer": None, "holding": None}
    u = best(units, list(terms), question)
    if u is None:
        return out
    ask, out["answer"] = answer_of(re.sub(r"\s+", " ", u["question"] or "").strip())
    out["holding"] = cut(u["holding"], 180) or None
    # 요지가 있고 쟁점이 하나뿐인 짧은 사건은 쟁점 줄을 빼고 바로 요지로 간다
    if ask and (not out["holding"] or len(units) > 1 or len(u["holding"]) > 180):
        out["issue"] = cut(ask, 110)
    return out
