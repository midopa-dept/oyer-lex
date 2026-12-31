"""한국 법령 글자 처리: 검색어 해석, 조문 나누기, 참조 조문 찾기, 가림막 어구 찾기.

DB 를 모른다. 법 이름을 푸는 일은 `LawNames` 를 받아서 한다.
span 의 시작과 끝은 파이썬 글자 위치다. 화면(JS)은 UTF-16 위치를 쓰지만 법령 글에는
보조 평면 글자가 없어 같다. 색인을 만들 때 이를 확인한다(build_index.py).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# 줄임말 → 정식 이름. 정식 이름이 색인에 없으면 그 줄은 쓰이지 않는다.
ALIASES: dict[str, str] = {
    "민": "민법", "민소": "민사소송법", "민집": "민사집행법", "상": "상법", "형": "형법",
    "형소": "형사소송법", "헌": "대한민국헌법", "헌법": "대한민국헌법", "헌재": "헌법재판소법",
    "행소": "행정소송법", "행절": "행정절차법", "행기": "행정기본법", "행심": "행정심판법",
    "행집": "행정대집행법", "대집행": "행정대집행법",
    "국배법": "국가배상법", "행소법": "행정소송법", "행절법": "행정절차법", "헌재법": "헌법재판소법",
    "부등법": "부동산등기법", "민소법": "민사소송법", "형소법": "형사소송법",
    "산재": "산업재해보상보험법", "산재법": "산업재해보상보험법",
    "국배": "국가배상법", "부등": "부동산등기법", "주임": "주택임대차보호법", "주임법": "주택임대차보호법",
    "상임": "상가건물 임대차보호법", "상임법": "상가건물 임대차보호법", "상가임대차법": "상가건물 임대차보호법",
    "어음": "어음법", "어": "어음법", "수표": "수표법", "수": "수표법",
    "가소": "가사소송법", "가소법": "가사소송법",
    "채회": "채무자 회생 및 파산에 관한 법률", "회생": "채무자 회생 및 파산에 관한 법률",
    "회생법": "채무자 회생 및 파산에 관한 법률",
    "도산": "채무자 회생 및 파산에 관한 법률", "도산법": "채무자 회생 및 파산에 관한 법률",
    "채무자회생법": "채무자 회생 및 파산에 관한 법률",
    "공탁": "공탁법", "집건": "집합건물의 소유 및 관리에 관한 법률",
    "집합건물법": "집합건물의 소유 및 관리에 관한 법률",
    "가담": "가등기담보 등에 관한 법률", "가담법": "가등기담보 등에 관한 법률",
    "부실": "부동산 실권리자명의 등기에 관한 법률", "부실법": "부동산 실권리자명의 등기에 관한 법률",
    "부동산실명법": "부동산 실권리자명의 등기에 관한 법률",
    "부동산실명": "부동산 실권리자명의 등기에 관한 법률",
    "이자": "이자제한법", "이자제한": "이자제한법", "약관": "약관의 규제에 관한 법률",
    "약관법": "약관의 규제에 관한 법률", "약관규제법": "약관의 규제에 관한 법률",
    "신탁": "신탁법", "신원": "신원보증법", "보증": "보증인 보호를 위한 특별법",
    "보증인보호법": "보증인 보호를 위한 특별법", "실화": "실화책임에 관한 법률",
    "실화책임법": "실화책임에 관한 법률", "제조물": "제조물 책임법",
    "자배": "자동차손해배상 보장법", "자배법": "자동차손해배상 보장법",
    "소촉": "소송촉진 등에 관한 특례법", "소촉법": "소송촉진 등에 관한 특례법",
    "소액": "소액사건심판법", "비송": "비송사건절차법", "가족등록": "가족관계의 등록 등에 관한 법률",
    "법조": "법원조직법", "법조법": "법원조직법", "검찰": "검찰청법",
    "국사": "국제사법", "상등": "상업등기법", "자본": "자본시장과 금융투자업에 관한 법률",
    "자본시장법": "자본시장과 금융투자업에 관한 법률",
    "공정": "독점규제 및 공정거래에 관한 법률", "공정거래법": "독점규제 및 공정거래에 관한 법률",
    "근기": "근로기준법", "근기법": "근로기준법", "노조": "노동조합 및 노동관계조정법",
    "노조법": "노동조합 및 노동관계조정법",
    "특가": "특정범죄 가중처벌 등에 관한 법률", "특가법": "특정범죄 가중처벌 등에 관한 법률",
    "특경": "특정경제범죄 가중처벌 등에 관한 법률", "특경법": "특정경제범죄 가중처벌 등에 관한 법률",
    "폭처": "폭력행위 등 처벌에 관한 법률", "폭처법": "폭력행위 등 처벌에 관한 법률",
    "성폭": "성폭력범죄의 처벌 등에 관한 특례법", "성폭법": "성폭력범죄의 처벌 등에 관한 특례법",
    "아청": "아동ㆍ청소년의 성보호에 관한 법률", "아청법": "아동ㆍ청소년의 성보호에 관한 법률",
    "교특": "교통사고처리 특례법", "교특법": "교통사고처리 특례법", "도교": "도로교통법", "도교법": "도로교통법",
    "통비": "통신비밀보호법", "통비법": "통신비밀보호법", "부수": "부정수표 단속법", "부수법": "부정수표 단속법",
    "정통망": "정보통신망 이용촉진 및 정보보호 등에 관한 법률",
    "정통망법": "정보통신망 이용촉진 및 정보보호 등에 관한 법률",
    "정보공개": "공공기관의 정보공개에 관한 법률", "정보공개법": "공공기관의 정보공개에 관한 법률",
    "개보": "개인정보 보호법", "개보법": "개인정보 보호법", "집시": "집회 및 시위에 관한 법률",
    "집시법": "집회 및 시위에 관한 법률", "공선": "공직선거법", "공선법": "공직선거법",
    "국공": "국가공무원법", "국공법": "국가공무원법", "지공": "지방공무원법", "지자": "지방자치법",
    "지자법": "지방자치법", "국토": "국토의 계획 및 이용에 관한 법률",
    "국토계획법": "국토의 계획 및 이용에 관한 법률",
    "토상": "공익사업을 위한 토지 등의 취득 및 보상에 관한 법률",
    "토지보상법": "공익사업을 위한 토지 등의 취득 및 보상에 관한 법률",
    "도정": "도시 및 주거환경정비법", "도정법": "도시 및 주거환경정비법",
    "질서": "질서위반행위규제법", "행조": "행정조사기본법",
    "민소규": "민사소송규칙", "민집규": "민사집행규칙", "형소규": "형사소송규칙", "부등규": "부동산등기규칙",
}

# 화면과 검색 순위에서 앞에 두는 법
CORE_LAWS = ["민법", "상법", "민사소송법", "형법", "형사소송법", "대한민국헌법", "행정소송법", "민사집행법",
             "주택임대차보호법", "상가건물 임대차보호법", "부동산등기법", "행정기본법", "행정절차법",
             "헌법재판소법", "국가배상법", "행정심판법", "어음법", "수표법", "가사소송법",
             "채무자 회생 및 파산에 관한 법률", "공탁법", "집합건물의 소유 및 관리에 관한 법률",
             "가등기담보 등에 관한 법률", "부동산 실권리자명의 등기에 관한 법률", "이자제한법",
             "약관의 규제에 관한 법률"]

# 조문 번호가 통째로 바뀐 시행일. 이보다 먼저 난 판례가 인용한 번호는 지금 조문이 아닐 수 있다.
# 색인 DB 에 '전부개정' 으로 남은 것은 build_index.py 가 더하고, 여기에는 DB 이력보다 오래된 것만 둔다.
RENUMBERED_ON = {"민사소송법": "2002-07-01", "대한민국헌법": "1988-02-25",
                 "근로기준법": "2007-04-11", "지방자치법": "2022-01-13"}


def law_key(name: str) -> str:
    """띄어쓰기와 가운뎃점 차이를 없앤 비교용 이름."""
    s = unicodedata.normalize("NFC", name)
    return re.sub(r"[\s·ㆍ‧・「」『』\"'“”‘’]", "", s)


@dataclass
class LawNames:
    """정식 이름과 별칭을 정식 이름으로 푼다."""
    by_key: dict[str, str] = field(default_factory=dict)

    @classmethod
    def build(cls, names: list[str], extra: list[tuple[str, str]] = ()) -> "LawNames":
        have = set(names)
        table = {law_key(n): n for n in names}
        for k, n in extra:
            if n in have:
                table.setdefault(law_key(k), n)
        for k, n in ALIASES.items():
            if n in have:
                table.setdefault(law_key(k), n)
        return cls(table)

    def resolve(self, name: str) -> str | None:
        return self.by_key.get(law_key(name))


# ── 검색어 해석 ────────────────────────────────────────────────

CASE_MARKS = ("헌가 헌나 헌다 헌라 헌마 헌바 헌사 헌아 "
              "다카 다 나 가합 가단 가소 가 도 노 고합 고단 고정 고 두 누 구합 구단 구 "
              "후 허 마카 마 라 그 모 므 르 드합 드단 드 느합 느단 느 스 브 으 즈합 즈단 즈기 즈 "
              "감도 전도 전오 보도 치도 추 무 재두 재다카 재다 재누 재도 재마 재후 재나 "
              "카합 카단 카기 카담 카확 카허 카 초기 초 오 우 수 수흐 부 사 아 주 푸 트 프 "
              "민상 형상 행상 민재항 형재항 민항 형항 행항 형비상 비상 특상 민재 형재 인마 정모 정스").split()
_MARK = "|".join(sorted(CASE_MARKS, key=len, reverse=True))
CASE_RE = re.compile(rf"(?<!\d)(\d{{2,4}})\s?({_MARK})\s?(\d{{1,7}})(?![\d조항]|의\d)")

_CIRCLED = {chr(0x2460 + i): i + 1 for i in range(20)} | {chr(0x3251 + i): i + 21 for i in range(15)}
_ART_Q = re.compile(
    r"^(?:제\s*)?(\d{1,4})\s*(?:조)?\s*(?:(?:의|-)\s*(\d{1,3})(?:\s*조)?)?"
    r"(?:\s*(?:제\s*)?(\d{1,2})\s*항|\s*([①-⑳㉑-㉟]))?"
    r"(?:\s*(?:제\s*)?(\d{1,2})(?:의\s*\d+)?\s*호)?"
    r"(?:\s*(?:본문|단서|전단|후단))?$")


def article_name(num: int, sub: int | None = None) -> str:
    return f"제{num}조" + (f"의{sub}" if sub else "") if num else "전문"      # 조문 번호가 없는 짧은 법은 전문 하나뿐이다


DELETED = re.compile(r"^제\d+조(?:의\d+)?\s*삭제")
SUB_LIMIT = 100          # 번호*100+가지번호로 줄 세우므로 가지번호가 100 이면 다음 조문과 겹친다


def article_sort(num: int, sub: int | None = None) -> int:
    return num * 100 + (sub or 0)


@dataclass
class Query:
    kind: str                      # empty | article | case | law | keyword
    law: str | None = None
    num: int | None = None
    sub: int | None = None
    para: int | None = None
    item: int | None = None
    case_no: str | None = None
    terms: list[str] = field(default_factory=list)

    @property
    def article(self) -> str | None:
        return article_name(self.num, self.sub) if self.num else None

    @property
    def sort(self) -> int | None:
        return article_sort(self.num, self.sub) if self.num else None


def parse_query(raw: str, names: LawNames, default_law: str | None = None) -> Query:
    """`민752`, `상335의3`, `민법 제107조 제1항`, `2000다38718`, `소멸시효 중단` 을 가른다."""
    # NFKC 는 ① 을 1 로 바꾸므로 전각 숫자와 전각 빈칸만 직접 편다.
    text = unicodedata.normalize("NFC", raw or "")[:200]
    text = text.translate({0xFF10 + i: str(i) for i in range(10)} | {0x3000: " ", 0xFF0D: "-", 0x2013: "-"})
    text = re.sub(r"[「」『』\"'“”‘’]", "", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.")
    if not text:
        return Query("empty")

    m = CASE_RE.search(text)
    if m:
        return Query("case", case_no="".join(m.groups()))

    m = _ART_Q.match(text)
    if m:
        law = default_law or "민법"
        return _article_query(law, m)

    # 숫자(또는 '제' + 숫자) 앞까지를 법 이름으로 본다.
    m = re.search(r"\s*(?:제\s*)?\d", text)
    if m and m.start() > 0:
        law = names.resolve(text[:m.start()])
        rest = _ART_Q.match(text[m.start():].strip())
        if law and rest:
            return _article_query(law, rest)

    law = names.resolve(text)
    if law:
        return Query("law", law=law)

    parts = text.split(" ")
    for cut in range(len(parts) - 1, 0, -1):
        law = names.resolve(" ".join(parts[:cut]))
        terms = _terms(parts[cut:])
        if law and any(len(t) > 1 for t in terms):
            return Query("keyword", law=law, terms=terms)
    if all(len(p) == 1 for p in parts):        # '상 계' 처럼 띄어 쓴 낱말
        parts = ["".join(parts)]
    return Query("keyword", terms=_terms(parts))


def _article_query(law: str, m: re.Match) -> Query:
    num, sub, para, circ, item = m.groups()
    if int(num) == 0:
        return Query("keyword", law=law, terms=[num])
    if int(sub or 0) >= SUB_LIMIT:
        return Query("keyword", law=law, terms=[f"{num}조의{sub}"])
    return Query("article", law=law, num=int(num), sub=int(sub) if sub else None,
                 para=int(para) if para else _CIRCLED.get(circ), item=int(item) if item else None)


def _terms(parts: list[str]) -> list[str]:
    out: list[str] = []
    for p in parts:
        t = squash(p)
        if t and t not in out:
            out.append(t)
    return out[:8]


# ── 두 글자 색인 ──────────────────────────────────────────────
# 법률 용어에는 취소, 해제, 상계처럼 두 글자가 많다. FTS5 trigram 은 세 글자 미만을 찾지 못해
# 두 글자씩 겹쳐 자른 뒤 unicode61 로 넣는다. 띄어쓰기를 없애고 자르므로 '법률행위의취소' 와
# '법률행위의 취소' 가 같은 것으로 걸린다.

def squash(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣一-龥]", "", unicodedata.normalize("NFC", s)).lower()


def bigrams(s: str) -> str:
    """문장부호와 줄바꿈에서는 끊고, 띄어쓰기에서는 끊지 않는다."""
    out: list[str] = []
    for run in re.split(r"[^0-9A-Za-z가-힣一-龥 \t]+", unicodedata.normalize("NFC", s).lower()):
        t = run.replace(" ", "").replace("\t", "")
        if len(t) == 1:
            out.append(t)
        out.extend(t[i:i + 2] for i in range(len(t) - 1))
    return " ".join(out)


def fts_query(terms: list[str], column: str | None = None) -> str | None:
    """terms 를 모두 담은 글을 찾는 FTS5 식. 글자·숫자만 들어가므로 식이 깨지지 않는다."""
    phrases = []
    for t in terms:
        t = squash(t)
        if len(t) == 1:
            phrases.append(f'"{t}"*')
        elif t:
            phrases.append('"' + " ".join(t[i:i + 2] for i in range(len(t) - 1)) + '"')
    if not phrases:
        return None
    q = " AND ".join(phrases)
    return f"{column} : ({q})" if column else q


# ── 조문 나누기 ───────────────────────────────────────────────

_TAG_RE = re.compile(r"\s*[<\[](?:개정|신설|본조신설|전문개정|단서신설|시행일|종전|제목개정|삭제|타법개정|본항신설)[^>\]]*[>\]]")
_HEAD_REST = re.compile(r"(?:의\d+)?\s*")
_BOX = "│┌┐└┘├┤┬┴┼─━┃|"


def split_article(article: str, title: str | None, body: str) -> list[dict]:
    """조문 본문을 항·호·목 줄로 나눈다. {'mark','level','text','tags'} 의 목록."""
    text = body.replace("\r", "").replace("\\.", ".")
    if article != "전문" and text.startswith(article):                     # 조문마다 식을 새로 만들면 법이 많을 때 색인이 느려진다
        text = text[_HEAD_REST.match(text, len(article)).end():]
    if title and text.startswith(f"({title})"):
        text = text[len(title) + 2:]
    out: list[dict] = []
    table: list[str] = []

    def flush() -> None:
        if table:
            out.append({"mark": "", "level": 0, "text": "\n".join(table), "tags": "", "table": True})
            table.clear()

    for line in text.split("\n"):
        if line.strip() and (line.strip()[0] in _BOX):
            table.append(line.rstrip())
            continue
        flush()
        line = line.strip()
        if not line:
            continue
        tags = "".join(t.strip() for t in _TAG_RE.findall(line) if not t.strip().startswith("<삭제"))
        plain = _TAG_RE.sub(lambda m: m.group(0) if m.group(0).strip().startswith("<삭제") else "", line).strip()
        mark, level = "", 0
        m = re.match(r"([①-⑳㉑-㉟])\s*|(\d{1,3}(?:의\d+)?)\.\s*|([가-하])\.\s+|(\d{1,2}\))\s*|([가-하]\))\s*", plain)
        if m:
            circ, num, ga, sub, subga = m.groups()
            mark = circ or (f"{num}." if num else None) or (f"{ga}." if ga else None) or sub or subga
            level = 0 if circ else 1 if num else 2 if ga else 3
            plain = plain[m.end():]
        if not plain and not mark and not tags:
            continue
        out.append({"mark": mark, "level": level, "text": plain, "tags": tags})
    flush()
    if not out:
        out.append({"mark": "", "level": 0, "text": "", "tags": ""})
    return out


def para_number(p: dict) -> int | None:
    return _CIRCLED.get(p["mark"])


# ── 참조 조문 찾기 ────────────────────────────────────────────

_ART = r"제\s?(\d{1,4})\s?조(?:\s?의\s?(\d{1,3}))?"
_TAIL = r"(?:\s?제\s?(\d{1,2})\s?항)?(?:\s?제\s?\d{1,3}\s?호(?:의\s?\d+)?)?"
_REF_RE = re.compile(
    rf"(?P<art>{_ART}{_TAIL})"
    r"|(?P<prev>전\s?(?P<prevn>[2-9])?\s?조)(?!합|직|정|세|건|선|약)"
    r"|(?P<prevp>전\s?(?P<prevpn>[2-9])?\s?항)(?!소|고|구)"
    r"|(?P<selfp>제\s?(?P<selfpn>\d{1,2})\s?항)")
_ART_ONLY = re.compile(rf"(?P<art>{_ART}{_TAIL})")      # 판례 글에는 '전조' 나 홀로 선 '제2항' 을 이을 조문이 없다
_RANGE_JOIN = re.compile(r"^\s?(?:내지|부터|에서|∼|~|-)\s?$")
_LIST_JOIN = re.compile(
    r"^(?:\s|,|、|ㆍ|·|및|또는|와|과|이나|나|내지|부터|까지|의|규정|단서|본문|전단|후단|각\s?호|제\s?\d+\s?[항호](?:의\s?\d+)?|\([^()]{0,40}\))*$")
_LAW_BEFORE = re.compile(r"(?:「(?P<q>[^」]{1,60})」|(?P<b>[가-힣ㆍ·]+(?:법률|법|령|규칙|규정|헌법)))"
                         r"(?P<par>\s?\((?:[^()]|\([^()]*\)){0,160}\))?\s?$")
_OLD = re.compile(r"구\s?「?$")
_PARTICLE_HEAD = re.compile(r"^(?:및|또는|그|이|의|와|과|은|는|을|를|에|로)+(?=[가-힣])")


@dataclass
class _Ctx:
    law: str | None
    known: bool
    old: bool


def find_refs(text: str, names: LawNames, home_law: str | None,
              home_sort: int | None = None, home_para: int | None = None) -> list[dict]:
    """본문에서 다른 조문을 가리키는 곳을 찾는다.

    type: 'article'(law, sort, 있으면 to_sort·para) | 'prev'(전조, n 개) | 'para'(같은 조문의 항).
    법 이름을 읽었지만 색인에 없는 법이면 잇지 않는다. 엉뚱한 법으로 잇는 것보다 낫다.
    """
    refs: list[dict] = []
    last: dict | None = None       # 바로 앞에서 본 조문 참조(잇지 못한 것 포함)
    named: _Ctx | None = None      # 마지막으로 이름을 부른 다른 법
    for m in (_REF_RE if home_sort is not None else _ART_ONLY).finditer(text):
        s, e = m.span()
        if m.group("art"):
            num, sub, para = (int(g) if g else None for g in m.groups()[1:4])
            if num == 0 or (sub or 0) >= SUB_LIMIT:
                last = None
                continue
            ctx, start = _law_context(text, s, names, home_law, last, named)
            while text[start] == " ":
                start += 1
            if ctx.law != home_law or not ctx.known:
                named = ctx
            ref = {"s": start, "e": e, "type": "article", "law": ctx.law, "sort": article_sort(num, sub),
                   "para": para, "old": ctx.old, "known": ctx.known, "_a": s}
            if last and last["type"] == "article" and last["law"] == ref["law"] and ref["known"] \
                    and start == s and _RANGE_JOIN.match(text[last["e"]:s]) and ref["sort"] > last["sort"] \
                    and "to_sort" not in last:
                last["to_sort"], last["e"] = ref["sort"], e + (2 if text.startswith("까지", e) else 0)
                continue
            if ctx.known and ctx.law:
                refs.append(ref)
            last = ref
        elif m.group("prev"):
            if home_law and home_sort and (s == 0 or not _hangul(text[s - 1])):
                refs.append({"s": s, "e": e, "type": "prev", "law": home_law, "n": int(m.group("prevn") or 1)})
                last = None
        elif m.group("prevp"):
            if home_para and home_para > 1 and (s == 0 or not _hangul(text[s - 1])):
                n = int(m.group("prevpn") or 1)
                refs.append({"s": s, "e": e, "type": "para", "law": home_law, "sort": home_sort,
                             "para": max(1, home_para - n), "to_para": home_para - 1})
        elif home_sort:
            # 조문 번호 뒤에 이어지는 '제2항' 은 그 조문의 항이다.
            if last and _LIST_JOIN.match(text[last["e"]:s]) and last["type"] == "article":
                if last["known"] and last["law"]:
                    refs.append({**last, "s": s, "e": e, "para": int(m.group("selfpn"))})
                    refs[-1].pop("to_sort", None)
                last = {**last, "e": e}
            elif not re.search(r"(?:동조|같은\s?조|본조)\s?$", text[:s]) or not last:
                refs.append({"s": s, "e": e, "type": "para", "law": home_law, "sort": home_sort,
                             "para": int(m.group("selfpn"))})
            elif last["type"] == "article" and last["known"]:
                refs.append({**last, "s": s, "e": e, "para": int(m.group("selfpn"))})
                refs[-1].pop("to_sort", None)
    out = []
    for r in refs:
        r.pop("_a", None)
        r.pop("known", None)
        if not r.get("old"):
            r.pop("old", None)
        out.append({k: v for k, v in r.items() if v is not None})
    return out


def _hangul(ch: str) -> bool:
    return "가" <= ch <= "힣"


def _law_context(text: str, s: int, names: LawNames, home: str | None,
                 last: dict | None, named: _Ctx | None) -> tuple[_Ctx, int]:
    before = text[max(0, s - 260):s]
    off = s - len(before)
    m = re.search(r"(이\s?법|본법)\s?$", before)
    if m and home:
        return _Ctx(home, True, False), s
    m = re.search(r"(?<![가-힣])(같은\s?법|동법|위\s?법|같은\s?법률)\s?$", before)
    if m:
        if named:
            return named, off + m.start()
        return _Ctx(home, bool(home), False), off + m.start()
    if re.search(r"(?<![가-힣])(?:같은|동|위)\s?(?:법\s?)?(?:시행령|시행규칙|규칙|령)\s?$", before):
        return _Ctx(None, False, False), s
    m = _LAW_BEFORE.search(before)
    if m:
        old_note = bool(m.group("par") and re.search(r"개정되기 전|폐지되기 전|이전의 것|전의 것", m.group("par")))
        if m.group("q") is not None:
            name, st = m.group("q"), m.start()
            law = names.resolve(name)
        else:
            name, st = m.group("b"), m.start("b")
            law, st = _longest_law(before[:m.end("b")], m.end("b"), names)
            if law is None:
                if name == "법" and home:
                    # 규칙과 시행령에서 '법 제3조' 는 모법이다. 모법이 무엇인지 여기서는 모른다.
                    parent = re.sub(r"\s?(?:시행령|시행규칙|규칙)$", "", home)
                    law = names.resolve(parent) if parent != home else None
                st = m.start("b")
        old = old_note or bool(_OLD.search(before[:st]))
        return _Ctx(law, law is not None, old), off + st
    if last and last["type"] == "article" and _LIST_JOIN.match(text[last["e"]:s]):
        return _Ctx(last["law"], last["known"], bool(last.get("old"))), s
    return _Ctx(home, bool(home), False), s


def _longest_law(before: str, end: int, names: LawNames) -> tuple[str | None, int]:
    """이름이 여러 낱말일 수 있어 뒤에서부터 낱말을 하나씩 늘리며 가장 긴 것을 고른다."""
    best: tuple[str | None, int] = (None, end)
    starts = [0] + [m.end() for m in re.finditer(r"[\s(\[,]", before[:end])]
    for st in reversed(starts[-14:]):
        chunk = before[st:end]
        law = names.resolve(chunk) if len(law_key(chunk)) >= 2 else None
        if law:
            best = (law, st)
    if best[0] is None:
        word_st = starts[-1]
        m = _PARTICLE_HEAD.match(before[word_st:end])
        if m:
            law = names.resolve(before[word_st + m.end():end])
            if law:
                return law, word_st + m.end()
    return best


_DATE = re.compile(r"(\d{4})\s?\.\s?(\d{1,2})\s?\.\s?(\d{1,2})(?!\d)")
_RULING = re.compile(r"판결|결정")


def quoted_dates(text: str, case_no: str) -> set[str]:
    """글이 이 사건번호를 부르면서 함께 적은 선고일. `대법원 2005. 3. 10. 선고 2001도3495 판결` 이면 2005-03-10."""
    out = set()
    for m in re.finditer(rf"(?<!\d){re.escape(case_no)}(?!\d)", text):
        near = text[max(0, m.start() - 90):m.start()]
        last = None
        for last in _DATE.finditer(near):
            pass
        if last and not _RULING.search(near, last.end()):          # 앞 판결의 날짜를 끌어오지 않는다
            y, mo, d = last.groups()
            out.add(f"{y}-{int(mo):02}-{int(d):02}")
    return out


# ── 글자 자리 ─────────────────────────────────────────────────
# 파이썬은 글자를, 브라우저는 UTF-16 단위를 센다. '𠀀' 같은 보충 평면 글자는 브라우저에서 두 자리다.
# 주고받는 자리는 모두 UTF-16 단위로 맞춘다.

_ASTRAL = re.compile("[\U00010000-\U0010ffff]")


def utf16_at(text: str, n: int) -> int:
    """text[:n] 의 길이를 UTF-16 단위로."""
    return n + sum(1 for _ in _ASTRAL.finditer(text, 0, n))


def to_utf16(text: str, spans) -> None:
    """찾은 자리들의 s, e 를 그 자리에서 UTF-16 단위로 바꾼다."""
    if _ASTRAL.search(text):
        for x in spans:
            x["s"], x["e"] = utf16_at(text, x["s"]), utf16_at(text, x["e"])


def cut_utf16(text: str, s: int, e: int) -> str:
    """UTF-16 단위로 잰 자리에서 글을 자른다. 글자 하나를 반으로 가르면 빈 글이다."""
    if not _ASTRAL.search(text):
        return text[s:e]
    try:
        return text.encode("utf-16-le")[2 * s:2 * e].decode("utf-16-le")
    except UnicodeDecodeError:
        return ""


def find_cases(text: str) -> list[dict]:
    """본문 속 사건번호. `2000다38718, 38725` 에서는 앞의 것만 잇는다."""
    return [{"s": m.start(), "e": m.end(), "type": "case", "case_no": "".join(m.groups())}
            for m in CASE_RE.finditer(text)]


# ── 가림막 ───────────────────────────────────────────────────
# 결론을 가르는 어구만 가린다. 문장 전체에 빈칸을 뚫으면 조사만 보고 맞히게 된다.

_NUM = r"(?:\d+|[일이삼사오육칠팔구십]+)"
_VEIL = [
    ("기간", re.compile(rf"(?<![\d제조항호.])\d{{1,3}}\s?(?:년|개월|월|주일|주간|주|일|시간)(?=간|이내|내|을|를|이|의|전|후|\s|,|\.|부터|까지|동안|$)간?"
                       r"|(?<=[가-힣\s])(?:상당한 기간)")),
    ("비율", re.compile(r"\d+분의\s?\d+|연\s?\d+푼|\d+할|100분의\s?\d+")),
    ("추정·간주", re.compile(r"추정(?:한다|된다|하지 아니한다)|(?:것으로\s?)?(?:본다|보지 아니한다)|간주(?:한다|된다)")),
    ("대항", re.compile(r"대항(?:하지 못한다|할 수 없다|할 수 있다|하지 못하며)")),
    ("효력", re.compile(r"(?:무효(?:로\s?(?:한다|하며)|이다)?|취소(?:할 수 있다|하지 못한다|할 수 없다)"
                       r"|효력(?:이\s?(?:없다|있다|생긴다|생기지 아니한다|발생한다)|을\s?(?:잃는다|상실한다|가진다)))")),
    ("소급", re.compile(r"소급(?:하여|한다|하지 아니한다)?|장래(?:에 향하여|를 향하여|에 대하여)?|처음부터|그 ?때(?:로)?부터|행위시에")),
    ("주관", re.compile(r"선의(?:이며|이고|로|의|인)?|악의(?:의|인|로)?|중대한 과실|중과실|고의(?:나|또는| 또는)? ?과실|과실 ?없(?:이|는|음)|알았거나 (?:이를 )?알 수 있었을|정당한 이유")),
    ("예외", re.compile(r"그러하지 아니하다|제한을 받지 아니한다")),
    ("의무·재량", re.compile(r"(?:하여야|이어야|있어야|받아야|얻어야|주어야)\s?한다|책임(?:이 있다|을 진다|을 면하지 못한다|이 없다|을 면한다)|의무(?:가 있다|를 진다|가 없다)"
                          r"|(?<=[가-힣])(?:할|받을|될) 수 (?:있다|없다)|하지 못한다|아니할 수 있다|청구하지 못한다")),
]


def find_veils(text: str) -> list[dict]:
    spans: list[dict] = []
    for kind, rx in _VEIL:
        for m in rx.finditer(text):
            s, e = m.span()
            while s < e and text[s] == " ":
                s += 1
            # '가[하여야 한다]' 처럼 한 글자만 남으면 그 글자까지 가린다
            if kind == "의무·재량" and s and _hangul(text[s - 1]) and (s == 1 or not _hangul(text[s - 2])):
                s -= 1
            if e > s and all(e <= x["s"] or s >= x["e"] for x in spans):
                spans.append({"s": s, "e": e, "kind": kind})
    return sorted(spans, key=lambda x: x["s"])


# ── 준용, 같은 조문의 호, 단서와 숫자 ──────────────────────────────
# 셋 다 원문의 자리만 짚는다. 글자를 바꾸거나 더하지 않는다.

_APPLY = re.compile(r"준용")
_OBJECT = re.compile(r"^(?:까지)?(?:\s*제\s?\d+\s?[항호](?:의\s?\d+)?|\s*[및와과,ㆍ·]|\s*(?:본문|단서|전단|후단|각\s?호))*"
                     r"\s*(?:의\s?(?:각\s?)?규정|의\s?예|규정)?\s*(?:만|도)?(?:을|를|은|는|이|가|도)(?![가-힣])")
_PARENS = re.compile(r"\([^()]*\)")
_SENTENCE_END = re.compile(r"다\.|\n")


def mark_applies(text: str, refs: list[dict]) -> None:
    """'제○조를 준용한다' 처럼 준용의 대상인 참조에 apply 를 단다.

    '제○조에 따라 준용되는' 의 제○조와, 괄호 속 '제○조는 제외한다' 의 제○조는 대상이 아니다.
    """
    for m in _APPLY.finditer(text):
        begin = text.rfind("(", 0, m.start()) + 1
        if text.find(")", begin, m.start()) >= 0:            # 괄호가 이미 닫혔으면 괄호 밖의 '준용' 이다
            begin = 0
        for end in _SENTENCE_END.finditer(text, begin, m.start()):
            begin = end.end()
        flat = _PARENS.sub(lambda x: " " * len(x[0]), text[:m.start()])
        mine = [r for r in refs if begin <= r["s"] and r["e"] <= m.start() and flat[r["e"] - 1] != " "]
        at = next((i for i in range(len(mine) - 1, -1, -1) if _OBJECT.match(flat[mine[i]["e"]:])), None)
        while at is not None:
            mine[at]["apply"] = True
            at = at - 1 if at and _LIST_JOIN.match(flat[mine[at - 1]["e"]:mine[at]["s"]]) else None


_ITEM = re.compile(r"제\s?(\d{1,3})\s?호(?:의\s?(\d{1,2}))?(?!\s?(?:서식|법률|의\d))")
_NOT_MINE = re.compile(r"(?:같은|동|별표|법|령|법률|규칙|훈령|고시|조약|공포)\s?(?:조|항)?\s?$")


def find_items(text: str, refs: list[dict], law: str, sort: int, para: int | None, have: set) -> list[dict]:
    """같은 조문의 호를 가리키는 곳. have 에 있는 (항, 호) 만 잇는다. '제1항제2호' 는 앞의 항 참조에 호를 붙인다."""
    out: list[dict] = []
    last: dict | None = None
    for m in _ITEM.finditer(text):
        s, e = m.span()
        if any(r["s"] <= s < r["e"] for r in refs) or _NOT_MINE.search(text[max(0, s - 8):s]):
            last = None
            continue
        item = m[1] + (f"의{m[2]}" if m[2] else "")
        near = max((r for r in refs if r["e"] <= s), key=lambda r: r["e"], default=None)
        joined = near and _LIST_JOIN.match(text[near["e"]:s])
        if joined and near["type"] != "para":
            last = None                              # 다른 조문의 호다
            continue
        if joined and not text[near["e"]:s].strip() and "item" not in near and "to_para" not in near and (near["para"], item) in have:
            near["e"], near["item"] = e, item
            last = near
            continue
        at = near["para"] if joined else last["para"] if last and _LIST_JOIN.match(text[last["e"]:s]) else para
        if (at, item) not in have:
            last = None
            continue
        last = {"s": s, "e": e, "type": "para", "law": law, "sort": sort, "para": at, "item": item}
        out.append(last)
    return out


_BUT = re.compile(r"(?:(?<=[.\s])|^)(?:다만|단),")
_CUE_NUM = re.compile(
    r"\d+\s?분의\s?\d+(?:\s?(?:이상|이하|미만|초과|이내))?"
    r"|(?<![\d제.,조항호])(?:\d{1,3}(?:,\d{3})+|\d+)\s?(?:년|개월|월|주일|주|일|시간|세|퍼센트|배|명|인|회|억\s?원|[천백십]*만\s?원|원)"
    r"(?![차년도째]|\s?\d+\s?[월일])(?:\s?(?:이상|이하|미만|초과|이내))?"
    r"|(?<![가-힣\d])[일이삼사오육칠팔구십]{1,3}\s?(?:년|개월|월|주일|주간)(?=\s?(?:이상|이하|미만|초과|이내|내|간|을|를|의|전|후|\s|,|\.))(?:\s?(?:이상|이하|미만|초과|이내))?")
_CALENDAR = re.compile(r"\d{4}\s?년(?:\s?\d{1,2}\s?월)?(?:\s?\d{1,2}\s?일)?|\d{1,2}\s?월\s?\d{1,2}\s?일")


def find_cues(text: str) -> list[dict]:
    """단서('다만,')와 기간·비율·수량. 달력 날짜와 조문 번호는 뺀다."""
    dates = [m.span() for m in _CALENDAR.finditer(text)]
    out = [{"s": m.start(), "e": m.end(), "k": "but"} for m in _BUT.finditer(text)]
    out += [{"s": m.start(), "e": m.end(), "k": "num"} for m in _CUE_NUM.finditer(text)
            if not any(a < m.end() and m.start() < b for a, b in dates)]
    return sorted(out, key=lambda x: x["s"])
