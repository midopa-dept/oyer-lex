"""실제 원본 DB 와 색인으로 재는 걸린 시간(ms).

  python3 -m unittest tests.test_benchmark
  OYER_LEX_BENCH_OUT=파일.json 을 주면 숫자를 남긴다.

모두 HTTP 요청 한 번(연결 맺기, 검색, JSON 만들기, 받기)을 잰다. 같은 물음을 되풀이하면 SQLite 가
기억한 쪽만 읽게 되므로, 종류마다 서로 다른 물음을 한 번씩만 보낸다. 운영체제 파일 캐시는 비우지 못한다.
"""
import json
import os
import random
import sqlite3
import statistics
import time
import unittest

from support import ServerCase, config, needs_real

NAMED_EXACT = ["민752", "상152", "2000다38718", "민 752", "민법 제752조", "민법 752조 2항", "민752의2", "상335의3", "94다18249", "2013헌다1"]
WORDS = ("소멸시효 중단|채권자취소권|사해행위|대리권 남용|표현대리|명의신탁|동시이행|불법행위 손해배상|부당이득|상계|취소|해제|해지|무효|추인|시효|점유|등기|저당권|유치권|"
         "전세권|지상권|임대차|보증금|대항력|우선변제|연대보증|변제|공탁|경개|면제|혼동|채권양도|채무인수|이행불능|이행지체|위험부담|하자담보|도급|위임|"
         "조합|사용자책임|공작물책임|공동불법행위|과실상계|위자료|이혼|재산분할|상속|유류분|유언|상속포기|한정승인|친생자|후견|주주총회|이사회|신주발행|대표이사|"
         "기판력|당사자적격|소의 이익|재판상 자백|변론주의|처분권주의|일부청구|중복제소|처분성|재량권 일탈|신뢰보호|비례원칙|정당방위|공모공동정범|불능미수|횡령|배임|"
         "위법수집증거|전문증거|집합건물|구분소유|관습법|신의칙|권리남용|통정허위표시|착오|사기 강박").split("|")
COMMON = ["판결", "법원", "원고", "사건", "경우", "여부", "법률", "손해배상", "소송", "처분"]     # 가장 많이 걸리는 낱말


def table(ms: list[float]) -> dict:
    s = sorted(ms)
    pick = lambda q: s[min(len(s) - 1, int(len(s) * q))]
    return {"n": len(s), "p50": round(statistics.median(s), 1), "p95": round(pick(.95), 1), "max": round(s[-1], 1)}


@needs_real
class Benchmark(ServerCase):
    def timed(self, path: str, **params) -> float:
        t = time.perf_counter()
        r = self.get(path, **params)
        ms = (time.perf_counter() - t) * 1000
        self.assertEqual(r.status, 200, params)
        return ms

    def test_latency(self):
        rnd = random.Random(20261229)
        ix = sqlite3.connect(config.db_uri(config.INDEX_DB, "mode=ro"), uri=True)
        self.addCleanup(ix.close)
        arts = ix.execute("SELECT DISTINCT l.name, a.sort FROM articles a JOIN laws l USING(law_id) WHERE l.rank<26 ORDER BY 1,2").fetchall()
        dec = ix.execute("SELECT court, case_no, decided FROM decisions WHERE unverified=0 ORDER BY rid").fetchall()
        busy = ix.execute("SELECT l.name, k.sort FROM links k JOIN laws l USING(law_id) GROUP BY 1,2 ORDER BY count(*) DESC LIMIT 60").fetchall()
        some, cases = rnd.sample(arts, 300), rnd.sample(dec, 300)
        out = {
            "이름난 정확 찾기": table([self.timed("/api/search", q=q) for q in NAMED_EXACT]),
            "조문 정확 찾기": table([self.timed("/api/search", q=f"{law} {s // 100}조" + (f"의{s % 100}" if s % 100 else "")) for law, s in some]),
            "사건번호 정확 찾기": table([self.timed("/api/search", q=no.split(",")[0]) for _, no, _ in cases]),
            "낱말 찾기": table([self.timed("/api/search", q=w) for w in WORDS]),
            "아주 흔한 낱말": table([self.timed("/api/search", q=w) for w in COMMON]),
            "조문 화면": table([self.timed("/api/article", law=law, sort=s) for law, s in some]),
            "관련 판례(많은 조문 60개)": table([self.timed("/api/linked", law=law, sort=s) for law, s in busy]),
            "판례 전문": table([self.timed("/api/decision", court=c, no=n, date=d) for c, n, d in cases[:150]]),
        }
        print()
        for k, v in out.items():
            print(f"  {k}: n={v['n']} p50={v['p50']} p95={v['p95']} max={v['max']} ms")
        if os.environ.get("OYER_LEX_BENCH_OUT"):
            with open(os.environ["OYER_LEX_BENCH_OUT"], "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
        for k in ("이름난 정확 찾기", "조문 정확 찾기", "사건번호 정확 찾기"):
            self.assertLess(out[k]["p50"], 50, k)
            self.assertLess(out[k]["p95"], 100, k)
        for k in ("낱말 찾기", "아주 흔한 낱말"):
            self.assertLess(out[k]["p95"], 100, k)


if __name__ == "__main__":
    unittest.main()
