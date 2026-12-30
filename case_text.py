"""판례 글의 짜임 찾기: 요지와 같은 대목, 신호어, 결론 가림막, 차례, 원심과 대법원의 구간.

모두 규칙으로 찾고 위치(시작, 끝)만 돌려준다. 원문을 고치거나 새 글을 짓지 않는다. DB 를 모른다.
"""
from __future__ import annotations

import re

_KEEP = re.compile(r"[^0-9A-Za-z가-힣一-龥]+")
_KEEP_ONE = re.compile(r"[0-9A-Za-z가-힣一-龥]")
_SENT_END = re.compile(r"(?:(?<=[가-힣][다까음함임])|(?<=[^\d]\)))[.?](?=\s|$|[가-힣“‘\"'(])")

LAW_OPINIONS = ("법정의견", "다수의견")
_OPINION = re.compile(r"^(?:\[\d{1,2}\]\s*)?[\[(]([^\])]{0,120}?(다수의견|반대의견|별개의견|보충의견|소수의견)[^\])]{0,60})[\])]")
_ISSUE_NO = re.compile(r"^(\[\d{1,2}\]|[가-하]\.(?=\s))")


def sentences(text: str) -> list[tuple[int, int]]:
    """문장의 (시작, 끝). '가. 나. 다.' 와 날짜의 점에서는 끊지 않는다."""
    out, at = [], 0
    for m in _SENT_END.finditer(text):
        out.append((at, m.end()))
        at = m.end()
        while at < len(text) and text[at] == " ":
            at += 1
    if at < len(text):
        out.append((at, len(text)))
    return out


# ── 줄바꿈 없이 이어진 긴 글 나누기 ───────────────────────────────

FLAT_MIN = 1500       # 이보다 긴 줄만 나눈다. 보통의 문단은 원문 그대로 둔다
FLAT_PIECE = 500      # 표지가 없는 대목은 이쯤에서 가장 가까운 문장 끝까지 묶는다
BRACKET_HEAD = r"\[\s*(?:주\s*문|이\s*유)\s*\]"
_FLAT_HEAD = re.compile(rf"(?<![“‘「『\"'])(?={BRACKET_HEAD})")
# 문장이 끝난 바로 뒤의 '1. / 가. / (1) / (가)'. 뒤에 숫자가 오면 날짜이므로 뺀다
_FLAT_MARK = re.compile(r"(?:(?<=[다음함임됨까]\.)|(?<=[다음함임됨까]\.\))|(?<=[가-힣]\)\.)|(?<=[\]】]))\s*(?=(?:\d{1,2}\.|[가-하]\.(?=\s)|\(\d{1,2}\)|\([가-하]\))\s*[가-힣“‘「『\[(]"
                        r"|재판관\s+[가-힣]{2,4}\s+[가-힣]{2,4}(?:\s|$))")
# 제목에 바로 붙은 첫 하위 번호: '1. 사건개요가. 청구인은', '나. 판단(1) 이 사건'
_FLAT_SUB = re.compile(r"(?:(?:\d{1,2}|[가-하])\.|\(\d{1,2}\))\s*[^.\n“‘(]{1,40}?[^\s.는인은던을할](?=가\.\s*[가-힣“‘]|\((?:1|가)\)\s*[가-힣“‘])")
# '7. 재판관 …의 반대의견우리는' 처럼 의견의 제목에 글이 붙은 자리
OPINION_HEAD = re.compile(r"(?:(?:\d{1,2}|[가-하])\.\s*)?재판관[^.\n]{2,120}?(?:반대|별개|보충|소수|다수|법정|각하|기각|인용|위헌|합헌|헌법불합치)의견(?![은는이가을를과와에의도으및,)])")
# 문장이 끝나지 않는 표와 이름 목록은 쉼표·칸·글머리에서라도 끊는다
_FLAT_LIST = re.compile(r"(?<=,)\s|\s{2,}|(?=[○●■□◇※│┃├┌])|(?=[【\[]\s*별\s*[지표])")
FLAT_MAX = 3000
_OPENS, _CLOSES = "(“‘「『[", ")”’」』]"


def _outside(text: str, spots: list[int]) -> list[int]:
    """괄호나 따옴표 안에 든 자리를 뺀다. 짝이 맞지 않는 글에서는 200자가 지나면 닫힌 것으로 본다."""
    out, open_at, k = [], [], 0
    for i, ch in enumerate(text):
        while k < len(spots) and spots[k] == i:
            if not any(i - at < 200 for at in open_at):
                out.append(i)
            k += 1
        if ch in _OPENS:
            open_at.append(i)
        elif ch in _CLOSES and open_at:
            open_at.pop()
    return out


def flat_cuts(text: str) -> list[int]:
    """긴 한 줄을 나눌 자리. 원문의 글자는 하나도 바꾸지 않으므로 조각을 이으면 그대로 원문이다."""
    if len(text) < FLAT_MIN:
        return []
    strong = {m.end() for m in _FLAT_MARK.finditer(text)} | {m.start() for m in _FLAT_HEAD.finditer(text)}
    heads = sorted({0, *strong})
    for a in heads:
        for rx in (_FLAT_SUB, OPINION_HEAD):
            m = rx.match(text, a)
            if m and m.end() < len(text):
                strong.add(m.end())
                m = _FLAT_SUB.match(text, m.end())                 # '3. 판단가. 쟁점(1) 이 사건' 처럼 겹쳐 붙은 것
                if m:
                    strong.add(m.end())
    ends = [e for _, e in sentences(text)]
    weak = set(_outside(text, sorted(e for e in ends if e < len(text) and text[e] not in "\"'”’")))     # '…한다."라고' 는 끊지 않는다
    strong = set(_outside(text, sorted(strong)))
    out, last = [], 0
    for at in sorted(strong | weak):
        if at in strong and at > last or at - last >= FLAT_PIECE and len(text) - at > 40:
            out.append(at)
            last = at
    for a, b in zip([0, *out], [*out, len(text)]):
        last = a
        if b - a > FLAT_MAX:
            for m in _FLAT_LIST.finditer(text, a + 1, b - 40):
                if m.end() - last >= FLAT_PIECE * 2:
                    out.append(m.end())
                    last = m.end()
    return sorted(out)


# ── 요지와 같은 대목 ──────────────────────────────────────────

GRAM, STRIDE = 8, 3
MIN_RUN = 40          # 이보다 짧게 겹치면 흔한 말버릇일 수 있다
MIN_DENSITY = 0.6
MAX_GAP = 26


def holding_units(paras: list[str]) -> list[dict]:
    """판결요지를 쟁점 번호와 의견별로 나눈다. {'label','law','text'}"""
    out: list[dict] = []
    label = ""
    for t in paras:
        no, op = _ISSUE_NO.match(t), _OPINION.match(t)
        if no:
            label = no[1]
        if no or op or not out:
            out.append({"label": label, "opinion": op[2] if op else None, "law": not op or op[2] in LAW_OPINIONS, "text": t})
        else:
            out[-1]["text"] += "\n" + t
    return out


_CITE = re.compile(r"(?:대법원|헌법재판소|헌재)?\s*\d{4}\. ?\d{1,2}\. ?\d{1,2}\.\s?(?:자|선고)?\s*\S+(?:\s전원(?:합의체|재판부))?\s(?:판결|결정)?|\(이하[^()]*\)"
                   r"|\d{2,4}[가-힣]{1,3}\d+(?:,\s?\d+)*(?:\s전원합의체)?\s?(?:판결|결정)[^.]{0,20}참조")


def match_keys(units: list[dict], paras: list[tuple[str, bool]]) -> list[list[dict]]:
    """이유의 문단마다 요지와 글자가 겹치는 구간을 찾는다. paras 는 (글, 법정의견인가).

    글자만 남겨 8글자씩 잘라 견준다. 겹친 조각이 40글자 넘게 촘촘히 이어질 때만 같은 대목으로 본다.
    한 문장의 60% 넘게 겹치면 문장 전체를, 아니면 겹친 부분만 돌려준다. 판결 이름만 겹친 것은 뺀다.
    """
    grams: dict[bool, dict[str, int]] = {True: {}, False: {}}
    for i, u in enumerate(units):
        t = _KEEP.sub("", u["text"])
        table = grams[u["law"]]
        for k in range(len(t) - GRAM + 1):
            table.setdefault(t[k:k + GRAM], i)
    out = []
    for text, law in paras:
        table = grams[law]
        found: list[dict] = []
        if table and len(text) >= MIN_RUN:
            t = _KEEP.sub("", text)
            hits = [(k, table[g]) for k in range(0, len(t) - GRAM + 1, STRIDE) if (g := t[k:k + GRAM]) in table]
            if len(hits) * STRIDE >= MIN_RUN * MIN_DENSITY:
                found = _runs(text, hits)
        out.append(found)
    return out


def _runs(text: str, hits: list[tuple[int, int]]) -> list[dict]:
    groups: list[list[tuple[int, int]]] = []
    for h in hits:
        if groups and h[0] - groups[-1][-1][0] <= MAX_GAP:
            groups[-1].append(h)
        else:
            groups.append([h])
    groups = [g for g in groups if g[-1][0] + GRAM - g[0][0] >= MIN_RUN
              and len(g) * STRIDE / (g[-1][0] - g[0][0] + STRIDE) >= MIN_DENSITY]
    if not groups:
        return []
    pos = [m.start() for m in _KEEP_ONE.finditer(text)]
    sents = sentences(text)
    out: list[dict] = []
    for g in groups:
        a, b = pos[g[0][0]], pos[g[-1][0] + GRAM - 1] + 1
        for s, e in sents:
            lo, hi = max(a, s), min(b, e)
            if hi - lo < min(MIN_RUN, e - s) * 0.5:
                continue
            part = [u for k, u in g if s <= pos[k] < e]
            if not part:
                continue
            unit = max(sorted(set(part)), key=part.count)
            if (hi - lo) / (e - s) >= 0.6:
                lo, hi = s, e
            else:
                lo, hi = _snap(text, lo, hi, s, e)
                # 문장 처음이나 끝이 코앞이면 거기까지 읽게 한다
                lo, hi = (s if lo - s <= 12 else lo), (e if e - hi <= 24 else hi)
            if len(_KEEP.sub("", _CITE.sub("", text[lo:hi]))) < 20:
                continue
            if out and out[-1]["u"] == unit and lo - out[-1]["e"] <= 2:
                out[-1]["e"] = max(hi, out[-1]["e"])
            elif not out or lo >= out[-1]["e"]:
                out.append({"s": lo, "e": hi, "u": unit})
    return out


_VERB_END = re.compile(r" (?:한다|된다|있다|없다|아니한다|않는다|것이다|할 것이다)(?=[.(\s]|$)")


def _snap(text: str, a: int, b: int, s: int, e: int) -> tuple[int, int]:
    """낱말 가운데에서 시작하거나 끝나지 않게 넓힌다."""
    while a > s and text[a - 1] not in " \n":
        a -= 1
    while b < e and text[b] not in " \n,.(":
        b += 1
    tail = _VERB_END.match(text, b, e)                   # '…돌려주어야' 에서 끊기면 '한다' 까지
    if tail:
        b = tail.end()
    if b < e and text[b] in ",.":
        b += 1
    return a, b


# ── 신호어 ───────────────────────────────────────────────────
# 긴 결정은 30만 자가 넘는다. 먼저 글자 그대로 후보를 찾고, 그 자리에서만 앞뒤를 따진다.

_HINT = re.compile("그러나|다만|그런데|그렇지만|그럼에도|반면|이와 달리|예외적으로|특별한 사정|특단의 사정|따라서|그러므로|그렇다면|결국|요컨대"
                   "| 수|야 한다|야 할 것이다|해당|봄이|보는 것이|해석함이|해석하는 것이|증명책임|입증책임|주장|추정"
                   "|파기|환송|상고를|법리|심리|수긍할|위법이|잘못이")
_END = r"(?=[.(]|$)"
_SIGNAL_AT = re.compile(
    r"(?P<turn>(?:그러나|다만|그런데도?|그렇지만|그럼에도(?: 불구하고)?|반면에?|이와 달리|예외적으로)(?=[\s,])"
    r"|(?:특별한|특단의) 사정이 (?:없는 한|있는 경우|있다면|없다면|없으면))"
    r"|(?P<end>(?:따라서|그러므로|그렇다면|결국|요컨대)(?=[\s,])"
    rf"|해당(?:한다|된다|하지 (?:아니한다|않는다)|되지 (?:아니한다|않는다)){_END}"
    rf"|(?:봄이|보는 것이|해석함이|해석하는 것이) (?:상당|타당|옳|마땅)[가-힣]*{_END})"
    rf"|(?P<back> 수(?:는|도|가)? (?:있다|없다){_END}|야 (?:한다|할 것이다){_END})"
    r"|(?P<proof>(?:증명|입증)책임|주장[·ㆍ,]? ?(?:증명|입증)|추정(?:된다|한다|되지 (?:아니한다|않는다)|이 (?:번복|깨|복멸)[가-힣]*))"
    r"|(?P<rule>파기(?:하고|하며|한다|환송|자판|되어야)|환송(?:한다|하기로)|상고를 (?:모두 |각 )?기각(?:한다|하고|하기로)"
    r"|법리를 오해[가-힣]*|법리오해|심리를 다하지 (?:아니|않|못)[가-힣]*|심리미진"
    rf"|수긍할 수 (?:있다|없다)|(?:위법|잘못)이 (?:있다|없다){_END})")
_OPENERS = "그다반이예따결요"      # 이 글자로 시작하는 접속어는 낱말 첫머리에서만 신호로 본다


def find_signals(text: str) -> list[dict]:
    """전환·예외(turn), 결론(end), 증명책임(proof), 심판(rule) 을 알리는 말."""
    out: list[dict] = []
    done = 0
    for c in _HINT.finditer(text):
        s = c.start()
        m = _SIGNAL_AT.match(text, s) if s >= done else None
        if not m:
            continue
        kind = m.lastgroup
        if kind == "back":                      # '볼 수 없다', '보아야 한다' 는 앞 낱말까지 함께 본다
            kind, floor = "end", s
            while s > done and text[s - 1] not in " \n,(":
                s -= 1
            if s == floor and text[s] == " ":
                continue
        elif text[s] in _OPENERS and s and text[s - 1] not in " .(,)\n":
            continue
        out.append({"s": s, "e": m.end(), "k": kind})
        done = m.end()
    return out


# ── 결론 가림막 ───────────────────────────────────────────────

_ANSWER = re.compile(r"\(\s*(?:[가-힣]{1,8}\s?)?(?:적극|소극)\s*\)|\(\s*=[^()]{1,80}\)")
_PREDICATE = re.compile(
    r"(?:\S+\s)?\S+\s(?:할|볼|될|아니할|않을|없을|있을) 것(?:이다|이고|이며)$"
    r"|\S+ 수(?:는|도|가)? (?:있다|없다)(?:고 \S+(?: \S+)?)?$"
    r"|\S+(?:야|지) (?:한다|된다|아니한다|않는다|못한다|아니하다|않다|아니하였다)$"
    r"|\S+ (?:것이|것은|봄이|함이|것도) (?:상당|타당|옳|마땅|정당|아니)\S*$"
    r"|(?:\S+ )?(?:아니다|없다|있다|한다|된다)$|\S+$")


def answer_veils(text: str) -> list[dict]:
    """판시사항 끝의 (적극), (소극), (=답) 표지."""
    return [{"s": m.start(), "e": m.end(), "kind": "결론"} for m in _ANSWER.finditer(text)]


def predicate_veils(text: str) -> list[dict]:
    """요지에서 문장마다 맺는 말. '할 수 있다' 와 '할 수 없다' 가 갈리는 자리다."""
    out = []
    for s, e in sentences(text):
        body = re.sub(r"(?:\s*\([^()]*\))?[.?]?\s*$", "", text[s:e])
        if len(body) < 15 or not body.endswith("다"):
            continue
        m = _PREDICATE.search(body)
        if m:
            out.append({"s": s + m.start(), "e": s + m.end(), "kind": "맺는 말"})
    return out


# ── 차례 ─────────────────────────────────────────────────────

_GA = "가나다라마바사아자차카타파하"
_MARKS = [("1.", re.compile(r"(\d{1,2})\.(?!\s?\d)\s*")), ("가.", re.compile(rf"([{_GA}])\.\s+")),
          ("(1)", re.compile(r"\((\d{1,2})\)\s*")), ("(가)", re.compile(rf"\(([{_GA}])\)\s*")),
          ("1)", re.compile(r"(\d{1,2})\)\s*")), ("가)", re.compile(rf"([{_GA}])\)\s*")),
          ("Ⅰ", re.compile(r"([Ⅰ-Ⅻ])\.?\s*"))]
HEAD_MAX = 48


def _ordinal(ch: str) -> int:
    if ch.isdigit():
        return int(ch)
    return _GA.index(ch) + 1 if ch in _GA else ord(ch) - 0x2160 + 1


class Outline:
    """`1. / 가. / (1)` 이 차례대로 이어질 때만 제목으로 본다. 날짜나 인용 속 숫자를 거른다."""

    def __init__(self) -> None:
        self.stack: list[list] = []        # [표지 종류, 마지막 번호]
        self.before = 0                    # 새 '1.' 이 나오기 전의 맨 위 번호. 인용한 법조문의 '1.' 뒤에 원래 번호가 이어질 때 쓴다

    def feed(self, text: str) -> tuple[int, str] | None:
        """제목 줄이면 (깊이, 보일 글). 보일 글은 원문의 앞부분이다."""
        for kind, rx in _MARKS:
            m = rx.match(text)
            if not m:
                continue
            n = _ordinal(m[1])
            depth = next((i for i, (k, _) in enumerate(self.stack) if k == kind), None)
            if depth is not None and n == self.stack[depth][1] + 1:
                del self.stack[depth + 1:]
                self.stack[depth][1] = n
            elif n == 1:
                if depth is not None:
                    self.before = self.stack[0][1] if depth == 0 else self.before
                    del self.stack[depth:]
                self.stack.append([kind, 1])
                depth = len(self.stack) - 1
            elif depth == 0 and self.before and n == self.before + 1:
                self.stack, self.before = [[kind, n]], 0
            else:
                return None
            return depth, head_label(text)
        return None


def head_label(text: str) -> str:
    if len(text) <= HEAD_MAX:
        return text
    cut = text.rfind(" ", 0, HEAD_MAX - 8)
    return text[:cut if cut > 12 else HEAD_MAX - 8] + "…"


# ── 원심과 대법원 ─────────────────────────────────────────────

_LOWER = re.compile(r"(?:^|[\s,])원심(?:판결)?(?:은|이)[\s,]")
_LOWER_END = re.compile(r"(?:판단|인정|배척|인용|기각|판시|설시|각하|선고|취소|유지|보았|하였|하고 있)[가-힣 ]{0,6}다(?:\s*\([^()]*\))?\.?\s*$")
_FINE = re.compile(r"정당하(?:다|고|여)|정당한 것으로|수긍할 수 있|수긍이 [가간]|수긍된다|옳(?:다|고|은)|(?:위법|잘못)(?:이|은|도)? ?없|"
                   r"(?:위법|잘못)이 있다(?:고|거나[^.]{0,40})? ?(?:할|볼|인정할) 수(?:는|도)? 없|(?:위법|잘못)을 (?:발견|찾아)[가-힣]* 수 없")
_WRONG = re.compile(r"수긍할 수 없|수긍하기 어렵|받아들(?:일 수 없|이기 어렵)|(?:위법|잘못)(?:이|을)? ?(?:있|저질|범)|(?:법리를 오해|심리를 다하지|그르)[^.]{0,80}(?:판결에|결론에|결과에) 영향을|"
                    r"파기(?:를 면할 수 없|되어야|하지 (?:않|아니))")
_COURT = re.compile(r"원심")


def judge_zone(sentence: str) -> str | None:
    """'lower' 원심이 판단한 내용, 'fine' 원심을 받아들인 평가, 'wrong' 원심이 잘못이라는 평가."""
    if not _COURT.search(sentence):
        return None
    tail = sentence[-160:]
    if _FINE.search(tail):
        return "fine"
    if _WRONG.search(tail):
        return "wrong"
    if _LOWER.search(sentence[:120]) and _LOWER_END.search(sentence):
        return "lower"
    return None


def find_zones(text: str) -> list[dict]:
    """문단 안에서 성격이 바뀌는 자리마다 하나씩."""
    if "원심" not in text:
        return []
    out: list[dict] = []
    for s, e in sentences(text):
        k = judge_zone(text[s:e])
        if k and (not out or out[-1]["k"] != k):
            out.append({"s": s, "e": e, "k": k})
        elif k:
            out[-1]["e"] = e
    return out
