#!/bin/bash
# oyer-lex 실행기 (macOS). Finder 에서 두 번 눌러 켠다. 끄려면 이 창에서 Ctrl+C 를 누르거나 창을 닫는다.
# 자료가 없으면 처음 한 번 스스로 받는다(download.py). 받는 주소와 SHA-256 은 그 파일에 박혀 있다.
# ./start-mac.command --check         : 켜지 않고 Python 과 자료 파일만 확인한다. 받지도 않는다.
# ./start-mac.command --with-archive  : 판결문 전문이 든 원본 DB(약 2.1 GB)까지 받고 켠다.
# ./start-mac.command --no-download   : 자료가 없어도 받지 않는다. OYER_NO_AUTO_DOWNLOAD=1 과 같다.
cd "$(dirname "$0")" || exit 1

CHECK=0
GET=(--auto)
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1; GET+=(--no-download) ;;
    --with-archive|--no-download) GET+=("$arg") ;;
    *) echo "모르는 인자입니다: $arg (쓸 수 있는 것: --check, --with-archive, --no-download)" >&2; exit 2 ;;
  esac
done

stop_with() {
  if [ "$CHECK" = 0 ] && [ -t 0 ]; then
    printf '\n아무 키나 누르면 닫습니다. '
    read -r -n 1 -s
    echo
  fi
  exit "$1"
}

PY=""
for c in python3 python3.14 python3.13 python3.12 python3.11; do
  command -v "$c" >/dev/null 2>&1 || continue
  if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then cat launch/nopython.txt >&2; stop_with 1; fi
if ! "$PY" -c 'import sqlite3; sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")' >/dev/null 2>&1; then
  echo "이 Python 의 SQLite 에는 전문 검색(FTS5)이 없습니다. python.org 의 Python 을 설치해 주세요." >&2
  stop_with 1
fi

PORT="${OYER_LEX_PORT:-8796}"
case "$PORT" in
  *[!0-9]*|??????*) echo "OYER_LEX_PORT 는 1–65535 사이의 숫자여야 합니다." >&2; stop_with 2 ;;
esac
if [ "$((10#$PORT))" -lt 1 ] || [ "$((10#$PORT))" -gt 65535 ]; then
  echo "OYER_LEX_PORT 는 1–65535 사이의 숫자여야 합니다." >&2
  stop_with 2
fi

# 없는 자료를 받는다. 3 은 받지 않기로 한 것이고, 그때는 어디에 무엇을 넣을지 알린다
"$PY" -B download.py "${GET[@]}"
got=$?
if [ "$got" -eq 130 ]; then exit 130; fi
if [ "$got" -eq 4 ]; then stop_with 1; fi        # 있는 자료가 공개한 것과 다르다. 까닭은 download.py 가 적었다

INDEX="${OYER_LEX_INDEX_DB:-data/law_search.sqlite}"
if [ -z "${OYER_LEX_INDEX_DB:-}" ] && [ ! -e "$INDEX" ] && [ -f data/law_search.local.sqlite ]; then INDEX=data/law_search.local.sqlite; fi
ARCHIVE="${OYER_LEX_ARCHIVE_DB:-data/legal_archive.db}"
if [ -z "${OYER_LEX_ARCHIVE_DB:-}" ] && [ ! -e "$ARCHIVE" ] && [ -f data/legal_archive.public-clean.db ]; then ARCHIVE=data/legal_archive.public-clean.db; fi
if [ ! -f "$INDEX" ] && [ ! -f "$ARCHIVE" ]; then
  if [ "$got" -ne 1 ]; then cat launch/nodata.txt >&2; fi
  stop_with 1
fi

if [ "$CHECK" = 1 ]; then
  if ! "$PY" -B server.py --help >/dev/null; then echo "서버 코드를 읽지 못했습니다." >&2; exit 1; fi
  echo "확인 완료: $("$PY" -V), 포트 ${PORT}"
  if [ -f "$ARCHIVE" ]; then echo "원본 DB: 있음"; else echo "원본 DB: 없음 (조문과 검색만 됩니다)"; fi
  if [ -f "$INDEX" ]; then echo "검색 색인: 있음"; else echo "검색 색인: 없음 (처음 켤 때 만듭니다)"; fi
  exit 0
fi

"$PY" -B tools/wait_ready.py "$PORT" --free
case $? in
  0) ;;
  10) echo "이미 켜져 있습니다. 브라우저를 엽니다."; open "http://127.0.0.1:${PORT}/"; exit 0 ;;
  *) cat launch/portbusy.txt >&2; stop_with 1 ;;
esac

if ! "$PY" -B build_index.py --if-needed; then echo "색인을 만들지 못했습니다. 위 오류를 확인해 주세요." >&2; stop_with 1; fi

HELPER=""
cleanup() {
  trap - EXIT
  if [ -n "$HELPER" ]; then kill "$HELPER" 2>/dev/null; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

echo "oyer-lex 를 켭니다. 끄려면 Ctrl+C 를 누르거나 이 창을 닫으세요."
# 서버가 답하면 브라우저를 여는 도우미만 뒤에 두고, 서버는 앞에서 돌린다
"$PY" -B tools/wait_ready.py "$PORT" --open &
HELPER=$!
"$PY" -B server.py --port "$PORT" --no-download
code=$?
if [ "$code" -ne 0 ] && [ "$code" -lt 128 ]; then
  echo "서버가 오류로 끝났습니다(코드 ${code}). 위 내용을 확인해 주세요." >&2
  stop_with "$code"
fi
exit 0
