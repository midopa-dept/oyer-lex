# 자료의 이용 조건 · Data licenses

**이 저장소에는 법령, 판례, 문항의 자료 파일이 들어 있지 않다.** 다만 `constitutional.py` 의 표에는 위헌·헌법불합치 결정을
알리는 짧은 글이 있다. 국가법령정보센터의 조문 참고 글과 헌법재판소 결정에서 옮겼다. 코드(AGPL-3.0-or-later)와 아래 조건은 서로 다르다.
사용자가 자기 기기에 받아 만든 `law_search.sqlite` 에는 아래 출처의 자료가 들어간다.

*This repository ships no statute, case-law or quiz data files. The only quoted official text is the short table in `constitutional.py`. The terms below apply to the data you download and index yourself.*

## 법령과 판결: 저작권법 제7조

저작권법 제7조는 법령(제1호), 국가·지방자치단체의 고시·공고·훈령(제2호), 법원의 판결·결정(제3호)과,
국가나 지방자치단체가 이것들을 모으거나 옮긴 편집물·번역물(제4호)을 보호받지 못하는 저작물로 정한다. 법원과
헌법재판소가 판결문과 함께 내는 판시사항·요지는 제3호와 제4호에 기댄다. 다만 누가 모아 가공한 **묶음**(데이터베이스, 편집, 메타데이터)에는 별도의
권리나 이용 조건이 있을 수 있다. 그래서 아래처럼 받은 경로를 따로 본다.

## public-clean 색인에 들어갈 수 있는 출처

`build_index.py` 는 기본으로 `--public-clean` 이고, 아래 출처의 원문이 있는 판례만 넣는다. 목록에 없는 출처는 뺀다.

| 원본 DB 의 출처 코드 | 무엇 | 조건 |
|---|---|---|
| `law.go.kr/*` | 법제처 국가법령정보센터 Open API (<https://open.law.go.kr>) | 공공저작물. 인증값 신청과 이용약관은 제공처를 따른다 |
| `legacy/base/prec`, `legacy/base/law`, `legacy/extra/law`, `legacy/sc_bulk`, `legacy/cc_bulk` | 국가법령정보센터에서 앞서 받은 수집본 | 위와 같다. `legacy/extra/law` 가운데 법령 246건은 <https://github.com/legalize-kr/legalize-kr> (리비전 `9f6eee86c0bd`) 를 거쳤고, 그 저장소 구조·메타데이터는 MIT([고지](#legalize-kr-저장소-두-곳-mit)) |
| `legacy/legalize-kr-prec` | <https://github.com/legalize-kr/precedent-kr> (리비전 `9495fbb325e9`) 를 거친 판례 | 판결문은 공공저작물, 저장소 구조·메타데이터는 MIT([고지](#legalize-kr-저장소-두-곳-mit)) |
| `hf/detc` | <https://huggingface.co/datasets/mosshoon/korean-constitutional-decisions> (리비전 `18db5e910df7d214d549a72d7b58505027afa0a8`) 헌법재판소 결정 | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). 표시: "mosshoon/korean-constitutional-decisions, CC BY 4.0". 이 프로그램은 SQLite 로 옮기고 구조를 나눠 쓴다 |

## public-clean 에서 빼는 것

`hf/prec` (<https://huggingface.co/datasets/joonhok-exo-ai/korean_law_open_data_precedents>, 리비전
`0e2049bf3f3bae288b40e95a0553923d8d5246c0`)는 데이터셋 표기가 `openrail` 이고 재배포 조건이 확인되지 않았다.
**원문 출처가 `hf/prec` 뿐인 판례는 public-clean 색인에 0건이며**, 그런 판례에서 나온 인용 수, 조문 연결,
변경 판결 표시도 넣지 않는다. 원본 DB 를 통째로 연결해 두어도 서버는 그 글을 내보내지 않는다.

`--no-public-clean` 은 이 판례까지 넣는다. 내 기기에서만 볼 때의 선택지이며, 그렇게 만든 색인과 그 내용은
남에게 주지 말고, 데이터셋 페이지의 조건을 직접 확인한다.

## 원본 DB 를 남에게 줄 때

`tools/export_clean_archive.py` 는 위 표의 출처에 속한 원문과 거기에 딸린 행만 새 파일에 옮긴다. `hf/prec` 뿐인
판례와 그 판례의 구간·쟁점·인용 행, `legacy/base/rule` 은 옮기지 않는다. 만든 파일을 배포할 때는 이 문서를 함께
두어 CC BY 4.0 표시와 MIT 고지를 지킨다.

*`tools/export_clean_archive.py` builds a shareable archive holding only the sources listed above. Ship this file with it.*

## O/X 문항 (선택): oyer_ox_v2, CC BY 4.0

`oyer-bench` 의 `data/oyer_ox_v2.jsonl`(2,280문항)은 CC BY 4.0(<https://creativecommons.org/licenses/by/4.0/deed.ko>)이다.
화면의 문항 아래에 출처를 적는다. 이 저장소에는 복사하지 않는다. X 문항의 문장은 실제 조문·판시와 다르게 고친
것이므로 인용하지 않는다. 판례 문항의 원천별 고지(legalize-kr MIT 포함)는 `oyer-bench` 의 DATA_LICENSE.md 를 본다.

## legalize-kr 저장소 두 곳: MIT

`legalize-kr/precedent-kr` 은 판례가, `legalize-kr/legalize-kr` 은 공개 원본의 법령 246건이 거쳐 온 저장소다. 두 저장소의
README 는 원문을 대한민국 정부의 공공저작물로, 저장소 구조와 메타데이터를 MIT 로 적는다.
**리비전 `9495fbb325e9` 와 `9f6eee86c0bd` 에는 `LICENSE` 파일과 저작권 표시 줄(연도, 권리자)이 없다.** 그래서 권리자 이름을
지어 적지 않고 저장소를 출처로 밝힌다.

```text
MIT License

Source: legalize-kr/precedent-kr (https://github.com/legalize-kr/precedent-kr)
Source: legalize-kr/legalize-kr (https://github.com/legalize-kr/legalize-kr)
No copyright line is published upstream at revisions 9495fbb325e9 and 9f6eee86c0bd.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
