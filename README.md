[English](README.en.md)

# oyer-lex

한국의 법 조문과 판례를 내 컴퓨터에서 바로 찾아 읽는 무료 법전입니다.

> **법전과 판례에 월세를 금한다.**<br>
> 법은 읽을 수 있을 때 비로소 법이다. [선언문 전문 →](MANIFESTO.md)

## 3단계로 시작하기

1. **Python을 설치하세요.** [python.org](https://www.python.org/downloads/)에서 노란 단추를 눌러 받습니다. Windows는 설치 첫 화면에 **Add python.exe to PATH** 칸이 보이면 꼭 체크하세요.
2. **oyer-lex를 받으세요.** 이 페이지 위쪽의 초록색 **Code → Download ZIP**을 누르고, 받은 파일의 압축을 푸세요.
3. **두 번 클릭하세요.** 맥은 `start-mac.command`, Windows는 `start-windows.bat`입니다. 처음 한 번은 법령·판례 자료(704 MB)를 저절로 받습니다.

## 이렇게 보이면 성공입니다

검은 창에 `받는 중 / Downloading 100%`와 `받았습니다. / Done`이 차례로 나온 뒤 브라우저가 저절로 열립니다. 맨 위 검색창에 `민750`을 치고 Enter를 누르면 조문이 열립니다. 넓은 화면에서 관련 판례를 고르면 아래처럼 나란히 보입니다.

![oyer-lex에서 민법 제750조와 관련 판례를 연 화면](docs/screenshot.png)

다음부터는 3번만 하면 바로 열립니다. 인터넷이 없어도 됩니다. 끝낼 때는 검은 창을 닫으세요.

## 막혔을 때

| 이런 화면이 나오면 | 이렇게 하세요 |
|---|---|
| “Python 3.11 이상이 필요합니다” | 1번을 다시 하세요. Windows는 설치 파일을 다시 열어 **Add python.exe to PATH** 칸이 보이면 체크합니다. |
| 맥에서 “열 수 없습니다”, “확인할 수 없습니다” | 파일을 이 GitHub 페이지에서 받았는지 먼저 확인하세요. 맞으면 **시스템 설정 → 개인정보 보호 및 보안**을 맨 아래까지 내려 **그래도 열기**를 누르세요. |
| Windows에서 “PC를 보호했습니다” | 파일을 이 GitHub 페이지에서 받았는지 먼저 확인하세요. 맞으면 **추가 정보 → 실행**을 누르세요. |
| “자료를 받지 못했습니다” | 인터넷을 확인하고 다시 두 번 클릭하세요. 받은 데부터 이어집니다. |
| “자료 파일이 공개한 것과 달라” | oyer-lex 폴더 안 `data` 폴더에서 화면에 나온 이름의 파일을 다른 곳으로 옮기고 다시 두 번 클릭하세요. 새로 받습니다. |
| 브라우저가 열리지 않음 | 검은 창은 그대로 두고 주소창에 `127.0.0.1:8796`을 치세요. |
| “다른 프로그램이 이 포트를 쓰고 있어” | 컴퓨터를 다시 켠 뒤 3번을 하세요. |
| 찾는 말이 안 나옴 | 낱말을 줄이거나 띄어 써 보세요. 일상의 말(`보증금 안 돌려줌`)과 법의 별명(`김영란법`)도 됩니다. |

그래도 안 되면 검은 창에 나온 글을 [Issues](https://github.com/midopa-dept/oyer-lex/issues)에 붙여 주세요. 누구나 보는 곳이니 사용자 이름, 폴더 위치, 컴퓨터 주소가 보이면 지우고 올리세요.

---

여기까지가 쓰는 데 필요한 전부입니다. 아래는 더 알고 싶은 사람과 개발자를 위한 내용입니다.

- 쓰는 법: [검색과 복습](#검색과-복습), [법전 읽기](#법전-읽기), [판결문 전문까지 읽기](#판결문-전문까지-읽기)
- 다루는 법: [자료 받기](#자료-받기), [터미널에서 실행](#터미널에서-실행), [자료 관리](#자료-관리), [설정](#설정), [테스트](#테스트)
- 알아 둘 것: [라이선스](#라이선스), [관련 저장소](#관련-저장소), [참고 및 한계](#참고-및-한계)

## 검색과 복습

- **조문:** `민750`이나 `상335의3`을 치면 조문이 열립니다. 숫자만 치면 민법입니다.
- **판례:** `2000다38718`처럼 사건번호를 치세요.
- **낱말:** `소멸시효 중단`처럼 치면 조문과 판례를 함께 찾습니다. `김영란법`, `신의칙`, `독수독과`처럼 법의 별명과 줄여 부르는 법리를 치면 해당 조문을 ‘관련 조문’으로 맨 위에 둡니다.
- **넓혀 찾기:** 친 낱말이 모두 든 것이 없으면 같은 뜻의 법률 용어나 낱말의 일부로 다시 찾고, ‘넓혀 찾음’이라고 밝힙니다.
- **판례 카드:** 첫 줄에 사건명·사건번호·결론이, 그 아래에 쟁점과 요지의 첫머리가 나옵니다. 사건명과 쟁점, 요지는 공개 원문에서 자른 그대로이며 새로 쓴 요약이 아닙니다. 결론은 원본에 적힌 값이거나, 주문을 규칙으로 읽어 붙인 이름표입니다.
- **복습:** 구절에 밑줄을 긋고 메모를 남기세요. 복습할 때는 구절을 가리고 떠올립니다. 기록은 마크다운으로 내보낼 수 있습니다.

## 법전 읽기

- **차례:** 편·장·절·관을 펼쳐 조문을 찾으세요. 띠의 색이 짙을수록 연결된 판례가 많습니다. 1,951개 법령은 법령에 적힌 제목 그대로 보여 주고, 제목이 없는 긴 법령은 조문 번호로 나눕니다.
- **연속 통독:** 한 장이나 법 전체를 스크롤로 이어 읽으세요. 읽던 자리를 기억하며, 조문 번호를 입력해 바로 이동할 수 있습니다.
- **준용과 인용:** ‘준용 대조’를 누르면 준용되는 조문이 그 자리에 펼쳐집니다. ‘이 조문을 부르는 조문’에서는 반대로 이 조문을 준용하거나 인용한 조문을 볼 수 있습니다.
- **위헌·헌법불합치 표시:** 위헌이나 헌법불합치로 결정됐는데 법전의 글에 그대로 남은 부분이 있으면, 조문 맨 위에 결정과 날짜, 시한, 해당 부분을 보여 줍니다. 형법 제269조가 그 예입니다. 헌법재판소가 스스로 변경한 옛 결정에도 표시가 붙습니다.
- **개정 이력:** 옛 조문과 지금 조문을 나란히 놓고 바뀐 글자를 확인하세요. 앞으로의 개정은 그 조문의 글이 실제로 바뀔 때만 ‘부터 바뀌는 조문’으로 알립니다. 원본 DB가 필요합니다.
- **보기 설정:** 다크·종이·밝음 바탕, 명조와 고딕, 글자 크기와 줄 간격을 고르세요. 단서와 기간을 옅게 표시할 수도 있습니다.

## 판결문 전문까지 읽기

처음에 받는 색인에는 조문 전부와 판례의 사건명, 판시사항 첫머리가 들어 있습니다. 판결문 전문, 판결요지, 결론 표시, 개정 이력까지 보려면 `legal_archive.public-clean.db`(2.4 GB)가 더 필요합니다.

- **브라우저로:** [oyer-lex-db](https://huggingface.co/datasets/midopa-dept/oyer-lex-db/tree/main/v1.1.0)에서 `legal_archive.public-clean.db`를 받아 이름을 바꾸지 말고 oyer-lex 폴더 안의 `data` 폴더에 넣은 뒤 다시 켜세요.
- **터미널로:** 아래 [자료 받기](#자료-받기)의 `--with-archive`를 쓰세요.

## 자료 받기

**이전 판에서 올라올 때** — 메모와 복습 기록은 `data/study_state.sqlite`에 있습니다. 이 파일과 이름이 `study_state.sqlite`로 시작하는 파일은 그대로 두세요.

1. 앱을 끕니다.
2. `data`에서 `law_search.sqlite`와 `legal_archive.public-clean.db`만 다른 폴더로 옮깁니다. 직접 만든 `law_search.local.sqlite`나 `legal_archive.db`가 있으면 그것도 옮기세요. 남아 있으면 앱이 옛 자료를 쓰고 새 자료를 받지 않습니다.
3. 앱을 켜면 새 색인을 받습니다. 판결문 원본까지 다시 받으려면 `--with-archive`를 붙여 켜세요.
4. `python3 -B download.py --verify`로 새 자료인지 확인합니다.

`download.py`가 [oyer-lex-db](https://huggingface.co/datasets/midopa-dept/oyer-lex-db)에서 받습니다. 표준 라이브러리만 쓰고, 주소·크기·SHA-256은 파일 안에 박혀 있습니다. HTTPS로만 받고, Hugging Face 이름이 공인 IP를 가리킬 때만 확인한 그 IP에 연결합니다. SHA-256이 맞아야 제 이름으로 바꾸며, 이미 있는 파일은 덮지도 지우지도 않습니다. 받는 사이에 같은 이름의 파일이 생기면 그 파일은 두고, 받은 것은 `.part`로 남깁니다. 끊기면 `.part` 파일부터 이어 받습니다. 프록시로만 나가고 이름을 풀 수 없는 통신망에서는 IP를 확인할 수 없어 받지 않으니, 브라우저로 받아 `data/`에 넣으세요.

이미 `data/`에 있는 `law_search.sqlite`와 `legal_archive.public-clean.db`도 쓰기 전에 크기와 SHA-256을 확인합니다. 한 번 확인한 결과는 `.verified` 파일에 적어 두고, 파일이 바뀌면 다시 확인합니다. 공개한 것과 다르면 켜지 않고 파일은 그대로 둡니다. 파일 안에 적힌 만든 때는 근거로 삼지 않습니다.

**Windows에서 주의할 점** — v1.0.1은 Python 3.12 이상에서 정상 파일도 바뀌었다며 거절할 수 있습니다. v1.0.2는 파일을 열어 같은 방식으로 시각을 비교합니다. Python 3.11처럼 변경 시각 대신 만든 시각을 주는 환경에서는 같은 파일에 같은 길이로 덮어쓴 뒤 수정 시각을 되돌리면 변경을 놓칠 수 있습니다. 의심되면 프로그램을 끄고 해당 파일 옆의 `.verified`만 지운 뒤 다시 켜서 SHA-256을 확인하세요. 빈 `.part.lock`은 다음에 다시 쓰며, 창을 닫으면 잠금은 풀립니다.

`build_index.py`나 `tools/refresh_db.py`로 이 컴퓨터에서 만든 색인은 `data/law_search.local.sqlite`에 따로 둡니다. `law_search.sqlite`가 없으면 이것을 쓰고, 둘 다 있으면 공개한 색인을 씁니다. 만든 색인을 골라 쓰려면 `python3 server.py --index data/law_search.local.sqlite`로 켜거나 `OYER_LEX_INDEX_DB`로 자리를 알려 주세요. 이전 판에서 직접 만들어 `law_search.sqlite`로 둔 색인은 이름을 `law_search.local.sqlite`로 바꾸면 됩니다.

| 명령 | 하는 일 |
|---|---|
| `python3 -B download.py` | 검색 색인 `law_search.sqlite`만 받습니다. |
| `python3 -B download.py --with-archive` | 판결문 원본까지 받습니다. `start-mac.command`, `start-windows.bat`, `server.py`에도 같은 옵션이 있습니다. |
| `python3 -B download.py --verify` | 받지 않고, 있는 파일이 공개한 것과 같은지 확인합니다. |
| `python3 -B download.py --trust` | `data/`의 원본 DB `legal_archive.public-clean.db`를 직접 갱신한 것으로 적어 두고 그대로 쓰게 합니다. 파일이 바뀌면 다시 실행하세요. 색인에는 쓸 수 없습니다. |

Windows에서는 `python3` 대신 `py -3`를 쓰세요.

인터넷이 막힌 곳이나 자동 시험에서는 `OYER_NO_AUTO_DOWNLOAD=1`이나 `--no-download`로 자동 내려받기를 끄세요. 두 실행기도 `--no-download`를 받습니다. 이때는 `law_search.sqlite`를 직접 `data/`에 넣습니다. `data/`에 색인이나 원본이 이미 있거나 `OYER_LEX_INDEX_DB`로 자리를 바꿔 두었으면 색인을 받지 않습니다.

## 터미널에서 실행

저장소 폴더에서 macOS는 `python3 server.py`, Windows는 `python server.py`를 실행하세요. 자료가 없으면 색인을 받고, 원본 DB만 있으면 받지 않고 색인을 만듭니다. 색인이 이전 버전의 형식(schema 7 이전)이면 원본에서 다시 만듭니다. 원본이 없다면 새 `law_search.sqlite`를 받으세요.

[oyer-bench](https://github.com/midopa-dept/oyer-bench)의 O/X 2,280문항을 조문과 판례에 연결하려면 `oyer_ox_v2.jsonl`을 `data/cards.jsonl`로 복사하세요. 파일 경로를 직접 지정해도 됩니다.

```sh
python3 server.py --cards ../oyer-bench/data/oyer_ox_v2.jsonl
```

## 자료 관리

### 원본 DB 만들기

직접 수집하려면 `oyer-harness`를 설치하고 국가법령정보센터 Open API 인증값을 준비하세요. 아래 예시는 macOS 셸에서 실행합니다.

```sh
export OYER_DATA_ROOT="$PWD/data/harness"
oyer init --public-clean --exam bar16
export OYER_LEX_ARCHIVE_DB="$OYER_DATA_ROOT/archive/legal_archive.db"
python3 server.py
```

`--public-clean`은 재배포 조건이 확인되지 않은 `hf/prec`(openrail) 자료를 처음부터 받지 않습니다. 이 옵션 없이 만든 폴더에는 이어서 쓸 수 없으니 새 폴더에서 시작하세요.

기본 색인은 원문 출처가 `hf/prec`(openrail)뿐인 판례를 제외합니다. `oyer init`으로 만든 DB에는 공개용 색인에 쓰인 `legalize-kr` 판례가 모두 들어 있지 않을 수 있습니다. 대법원 판례를 더 받으려면 Open API를 사용하세요. 개인용 `python3 build_index.py --no-public-clean`으로 만든 색인은 재배포하지 마세요.

### 배포용 사본 만들기

`export_clean_archive.py`는 원본을 읽기 전용으로 열고 출처를 확인한 행만 복사합니다. 무결성과 참조 관계를 검사한 뒤 사본을 저장합니다. 배포할 때 [DATA_LICENSE.md](DATA_LICENSE.md)를 함께 제공하세요.

```sh
python3 tools/export_clean_archive.py --archive data/legal_archive.db --out data/export/legal_archive.public-clean.db
```

### 색인과 원본 갱신

`tools/refresh_db.py`는 macOS와 Linux에서 실행합니다. `python3 tools/refresh_db.py`로 원본에서 색인을 다시 만드세요. 새 색인은 `data/law_search.local.sqlite`에 놓이고, 받은 `law_search.sqlite`는 그대로입니다. 전에 만든 색인은 검사에 통과한 뒤 `law_search.local.sqlite.prev`로 보관합니다. 기본 경로에서 되돌리려면 `mv data/law_search.local.sqlite.prev data/law_search.local.sqlite`를 실행하세요.

새 판례는 Open API로 원본에 더할 수 있습니다. **법령은 이 방법으로 갱신하지 않습니다.** 한 번에 공포된 개정도 조문마다 시행일이 달라서, 시행일별로 받아 맞춰 보지 않으면 아직 시행되지 않은 글이 현행 조문에 섞입니다. 법령은 새로 공개하는 자료로 바꾸세요. 1.0.x에 들어 있던 갱신 도구는 법령까지 받으므로 새 자료에 쓰지 마세요.

판례를 받으려면 원본에 쓰는 다른 프로그램을 종료하고 사본을 만들 공간을 확보하세요. 인증값은 권한이 `0600`인 파일이나 `OPENLAW_OC` 환경 변수로 전달하세요. 명령행에 직접 입력하지 마세요.

```sh
(umask 077 && ${EDITOR:-nano} data/openlaw.oc)
python3 tools/refresh_db.py --fetch-openlaw --oc-file data/openlaw.oc
python3 tools/refresh_db.py --fetch-openlaw --oc-file data/openlaw.oc --execute
```

`--execute`가 없으면 네트워크에 접속하지 않고 계획만 표시합니다. 실행하면 사본에 판례를 추가하고 검사를 거쳐 원본과 색인을 교체합니다. 교체 중 중단되면 다음 실행 때 작업 일지로 복구합니다. `legal_archive.public-clean.db`를 갱신했다면 켜기 전에 `python3 -B download.py --trust`를 한 번 실행하세요.

## 설정

| 환경 변수 | 기본값 | 용도 |
|---|---|---|
| `OYER_LEX_ARCHIVE_DB` | `data/legal_archive.db`, 없으면 `data/legal_archive.public-clean.db` | 판결문 원본 |
| `OYER_LEX_INDEX_DB` | `data/law_search.sqlite`, 없으면 `data/law_search.local.sqlite` | 검색 색인. 다른 자리를 적으면 공개한 것과 대조하지 않습니다. `server.py --index`와 같습니다. |
| `OYER_LEX_STUDY_DB` | `data/study_state.sqlite` | 개인 학습 기록 |
| `OYER_LEX_CARDS` | `data/cards.jsonl` | 선택 사항인 O/X 문항 |
| `OYER_LEX_PORT` | `8796` | 더블클릭 실행기의 포트 |
| `OYER_NO_AUTO_DOWNLOAD` | 없음 | `1`이면 자료를 스스로 받지 않습니다 |
| `OYER_LEX_SOURCE_URL` | `https://github.com/midopa-dept/oyer-lex` | 화면에 표시할 소스 코드 주소 |

서버를 직접 실행할 때는 `--port`로 포트를 지정하세요. `--verbose`는 검색어를 빼고 요청 경로를 기록합니다. `--allow-host`를 사용하기 전에 [배포 안내](deploy/README_DEPLOY.md)를 확인하세요.

## 테스트

```sh
python3 -IB -W default -m unittest discover -s tests -v
```

시험은 인터넷에 가지 않습니다. 실제 자료 검사는 원본과 색인이 있을 때 실행합니다. 특정 사건번호와 제외된 판례까지 확인하므로 전체 원본이 필요합니다. 아래 명령은 `OYER_LEX_ARCHIVE_DB`가 전체 원본을 가리킬 때 사용하세요.

```sh
T="$(mktemp -d)"
python3 -B build_index.py --archive "$OYER_LEX_ARCHIVE_DB" --out "$T/ix.sqlite"
OYER_LEX_INDEX_DB="$T/ix.sqlite" OYER_LEX_OXV2=../oyer-bench/data/oyer_ox_v2.jsonl python3 -IB -W default -m unittest discover -s tests -v
```

화면 테스트에는 Node.js 또는 macOS의 `jsc`가 필요합니다. 일부 실행기 테스트는 macOS에서만 실행합니다.

## 라이선스

코드에는 [AGPL-3.0-or-later](LICENSE)를 적용합니다. [선언문](MANIFESTO.md)은 프로젝트의 뜻을 적은 글이며 라이선스가 아닙니다. 둘이 다르면 LICENSE를 따릅니다. [저작권 고지](NOTICE)를 확인하세요. 수정한 버전을 서비스하면 `OYER_LEX_SOURCE_URL`을 해당 소스 코드 주소로 바꾸세요. 법률 자료와 O/X 문항의 출처별 조건은 [DATA_LICENSE.md](DATA_LICENSE.md)에서 확인하세요.

## 관련 저장소

| 저장소 | 용도 |
|---|---|
| [oyer-lex](https://github.com/midopa-dept/oyer-lex) | 한국 법령과 판례를 검색하고 읽습니다. |
| [oyer-harness](https://github.com/midopa-dept/oyer-harness) | 로컬 웹 앱이나 CLI에서 법률 질문을 하고 인용을 확인합니다. |
| [oyer-bench](https://github.com/midopa-dept/oyer-bench) | 국가시험 기출과 O/X 문항으로 모델의 답을 채점합니다. 문항은 [Hugging Face](https://huggingface.co/datasets/midopa-dept/oyer-bench)에도 있습니다. |
| [Hugging Face · oyer-lex-db & Models](https://huggingface.co/midopa-dept) | [oyer-lex-db](https://huggingface.co/datasets/midopa-dept/oyer-lex-db)에서 판결문 원본 `legal_archive.public-clean.db`, 검색 색인 `law_search.sqlite`, 미리 만든 `oyer-harness` 색인 `legal_search_20270101-c.db`를 받으세요. 앞의 두 파일만 `oyer-lex`에서 씁니다. |

## 참고 및 한계

- 공개용 색인(public-clean)에는 등록 법령 5,574개, 시행 중인 조문 203,486개, 시행일이 아직 오지 않은 조문의 판 5,332개와 판례 93,010건이 들어 있습니다(2026년 12월 31일 기준). 법률과 시행령, 시행규칙은 시행일 기준으로 받은 글이고, 대법원규칙과 헌법재판소규칙 등 253개는 공포일 기준으로 받은 글이라 시행 전인 개정이 섞여 있을 수 있습니다.
- 법률 자료와 학습 기록은 모두 내 기기의 SQLite 파일에 있습니다. 광고와 회원 가입이 없고, 처음에 자료를 받을 때만 인터넷을 씁니다.
- 원문 검색·학습 도구이며 법률 자문이 아닙니다. 최신 효력은 국가법령정보센터 원문을 확인하세요.
- 서버는 `127.0.0.1`에서만 수신합니다. 로그인 절차가 없어 접속할 수 있는 사람은 누구나 학습 기록을 읽고 수정할 수 있습니다.
- 용어 사전은 자주 찾는 말만 담았습니다. ‘관련 조문’은 읽기 시작할 자리를 짚은 것이며, 그 조문이 전부라는 뜻이 아닙니다.
- 판례 카드의 결론은 헌법재판소 결정은 원본에 적힌 값을, 대법원 판결은 주문을 규칙으로 읽은 값입니다. 당사자나 청구마다 결론이 갈렸거나 분명히 읽히지 않으면 표시하지 않습니다.
- 위헌·헌법불합치 표시와 헌법재판소의 판례 변경 표시는 2026년 12월 31일까지의 자료로 만든 표에서 나옵니다. 새 결정은 저절로 들어오지 않고, 결정 뒤에 고쳤다고 적힌 조문은 뺐습니다. 표시가 없다고 합헌이라는 뜻은 아닙니다.
- ‘시행 예정’만 있는 조문은 지금 시행 중인 글이 색인에 없는 것입니다. 앞의 글이 따로 있을 수 있으니 국가법령정보센터에서 확인하세요.
- 준용과 인용 관계는 수록한 법령의 문장에서 글자로 찾습니다. 표현에 따라 빠지는 것이 있을 수 있으며, 수록하지 않은 법령은 나오지 않습니다.
- 첫 화면에서 법령 기준일과 대법원·헌법재판소의 마지막 선고일을 확인하세요. 시험이나 실무에 인용할 때는 해당 날짜의 공식 원문과 대조하세요.
- 시행 기간이 끝났는데 새 판이 수록되지 않은 조문에는 ‘시행일 경과 · 최신 원문 확인’ 표시가 붙습니다. 글은 마지막으로 받은 판입니다.
- 헌법재판소 결정 대부분은 원본에 의견의 경계가 없습니다. ‘의견 구간 미분리’ 표시가 있으면 반대의견이 본문에 섞여 있을 수 있습니다.
- Open API 갱신은 판례만 더합니다. 이렇게 더한 판례에는 폐기·변경 표시, 반대의견 구간과 인용 문장이 없습니다.
