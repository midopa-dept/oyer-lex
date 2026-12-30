"""경로와 상수. 환경 변수(OYER_LEX_*)로 바꿀 수 있다."""
from __future__ import annotations

import os
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

VERSION = "1.0.2"
WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"


def default_archive(folder: Path = DATA_DIR) -> Path:
    """data/ 의 원본 DB. 내려받은 이름(legal_archive.public-clean.db) 그대로 두어도 찾는다."""
    plain, clean = folder / "legal_archive.db", folder / "legal_archive.public-clean.db"
    return clean if clean.is_file() and not plain.exists() else plain


STUDY_DB = Path(os.environ.get("OYER_LEX_STUDY_DB") or DATA_DIR / "study_state.sqlite")
CARDS_JSONL = Path(os.environ.get("OYER_LEX_CARDS") or DATA_DIR / "cards.jsonl")
# 화면에 보일 소스 코드 주소(AGPL 13조). 고쳐서 남에게 서비스하면 자기 저장소 주소로 바꾼다.
SOURCE_URL = os.environ.get("OYER_LEX_SOURCE_URL") or "https://github.com/midopa-dept/oyer-lex"
WEB_DIR = ROOT / "web"

KST = timezone(timedelta(hours=9))


def file_stat(path: Path) -> os.stat_result:
    """열린 파일과 견줄 값. Windows에서는 경로의 ctime과 손잡이의 ctime이 다를 수 있다."""
    if not WINDOWS:
        return path.stat()
    with open(path, "rb") as f:
        return os.fstat(f.fileno())


def db_uri(path: Path | str, query: str) -> str:
    """SQLite URI. 폴더 이름의 '#', '?', '%' 가 URI 기호로 읽히지 않게 감싸고, 윈도우 경로도 받는다."""
    p = quote(Path(path).absolute().as_posix(), safe="/:")
    return f"file:{p if p.startswith('/') else '/' + p}?{query}"


class PathCollision(RuntimeError):
    """원본·색인·학습 기록 가운데 둘이 같은 파일을 가리킨다."""


# 색인이나 원본 옆에 만들었다가 지우는 파일들의 이름 꼬리
_SIDE_FILES = re.compile(r"(?:\.prev|\.part|\.lock|\.aside-[^/\\]*|\.verified|\.building\.[^/\\]*|\.refresh-tx[^/\\]*|-wal|-shm|-journal)+")


def _spellings(path: Path | str) -> tuple[str, str]:
    """적힌 그대로의 절대 경로와 링크를 다 푼 경로. macOS·Windows 는 대소문자와 자모 분리를 가리지 않는다."""
    out = (os.path.abspath(path), str(Path(path).resolve(strict=False)))
    if sys.platform in ("darwin", "win32"):
        out = tuple(unicodedata.normalize("NFC", s).casefold() for s in out)
    return out


def same_path(a: Path | str, b: Path | str) -> bool:
    """폴더와 이름이 같은지. 상대 경로, 폴더의 링크, 대소문자를 가리지 않는 곳의 다른 표기도 같은 자리로 본다."""
    a, b = (_spellings(Path(p).parent.resolve(strict=False) / Path(p).name)[0] for p in (a, b))
    return a == b


def release_index() -> Path:
    """공개한 색인의 자리. 여기 있는 파일은 SHA-256 이 download.py 에 박힌 값과 같아야 쓴다."""
    return DATA_DIR / "law_search.sqlite"


def local_index() -> Path:
    """이 기기에서 만든 색인의 자리. 공개한 색인과 이름을 나눠 서로를 덮거나 대신하지 않게 한다."""
    return DATA_DIR / "law_search.local.sqlite"


def default_index() -> Path:
    """공개한 색인이 있으면 그것, 없을 때만 이 기기에서 만든 것."""
    return local_index() if local_index().is_file() and not os.path.lexists(release_index()) else release_index()


def build_target() -> Path:
    """색인을 새로 만들 자리. 사용자가 정한 자리가 없으면 local_index() 이고, 공개한 색인의 자리에는 만들지 않는다."""
    return local_index() if same_path(INDEX_DB, release_index()) else INDEX_DB


ARCHIVE_DB = Path(os.environ.get("OYER_LEX_ARCHIVE_DB") or default_archive())
INDEX_DB = Path(os.environ.get("OYER_LEX_INDEX_DB") or release_index())
if same_path(INDEX_DB, release_index()):
    INDEX_DB = default_index()


def same_file(a: Path | str, b: Path | str) -> bool:
    try:
        return os.path.samefile(a, b)                 # 둘 다 있으면 파일 자체를 본다(심볼릭·하드 링크 포함)
    except OSError:
        return _spellings(a)[1] == _spellings(b)[1]


def _is_side_file(path: Path | str, of: Path | str) -> bool:
    return any(x.startswith(y) and _SIDE_FILES.fullmatch(x[len(y):]) for x in _spellings(path) for y in _spellings(of))


def check_distinct(**paths: Path | str) -> None:
    """이름 붙인 경로들이 서로 다른 파일인지 본다. 무엇이든 만들거나 지우기 전에 부른다.

    같은 파일뿐 아니라, 한쪽이 다른 쪽의 임시·백업 파일 이름(.prev, .building.* 따위)인 것도 막는다.
    """
    named = list(paths.items())
    for i, (name_a, a) in enumerate(named):
        for name_b, b in named[i + 1:]:
            if same_file(a, b):
                raise PathCollision(f"{name_a} 와 {name_b} 가 같은 파일이다: {Path(a).name}")
            if _is_side_file(a, b) or _is_side_file(b, a):
                raise PathCollision(f"{name_a} 와 {name_b} 의 이름이 겹친다(한쪽이 다른 쪽의 임시·백업 파일이 된다): {Path(a).name}, {Path(b).name}")


def today_kst() -> str:
    """법령 시행일을 고를 때 쓰는 달력 날짜."""
    return datetime.now(KST).date().isoformat()


def study_day(now: datetime | None = None) -> date:
    """복습 날짜. 새벽 4시까지는 전날로 친다."""
    return ((now or datetime.now(KST)).astimezone(KST) - timedelta(hours=4)).date()
