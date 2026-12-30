"""원본 DB 와 색인을 함께 바꾸는 절차와, 그 중간에 끊겼을 때의 되살림. 표준 라이브러리만 쓴다.

파일 두 개를 한 번에 바꾸는 방법은 없다. 그래서 바꾸기 전에 일지(<색인>.refresh-tx.json)를 디스크에 남긴다.
원본만 바뀐 채 죽었으면 다음에 여는 쪽(서버, refresh_db.py, build_index.py)이 일지를 보고
이미 점검을 마친 새 색인을 마저 끼우거나, 그것이 없으면 둘 다 .prev 로 되돌린다.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import config

try:
    import fcntl
except ImportError:                                   # Windows. 갱신 도구는 POSIX 에서만 돈다
    fcntl = None

VERSION = 1


def journal_path(index: Path | str) -> Path:
    return Path(f"{index}.refresh-tx.json")


def fsync_file(path: Path | str) -> None:
    with open(path, "r+b" if os.name == "nt" else "rb") as f:          # 읽기 전용 원본도 내려 쓸 수 있게
        if hasattr(fcntl, "F_FULLFSYNC"):             # macOS 의 fsync 는 디스크 캐시까지 비우지 않는다
            with contextlib.suppress(OSError):
                fcntl.fcntl(f.fileno(), fcntl.F_FULLFSYNC)
                return
        os.fsync(f.fileno())


def fsync_dir(path: Path | str) -> None:
    """이름 바꾸기를 디스크에 남긴다. 폴더를 열 수 없는 운영체제에서는 넘어간다."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):
            os.fsync(fd)
    finally:
        os.close(fd)


def sha256(path: Path | str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except FileNotFoundError:
        return None


@contextlib.contextmanager
def locked(index: Path | str):
    """갱신 잠금. 잡았으면 True, 다른 쪽이 쥐고 있으면 False 를 준다."""
    if fcntl is None:
        raise RuntimeError("갱신 도구는 macOS 와 Linux 에서만 돈다")
    with open(f"{index}.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def begin(index: Path, archive: Path, new_archive: Path, new_index: Path) -> None:
    """두 파일을 바꾸기 직전에 부른다. 새 후보 둘과 .prev 둘이 이미 있어야 한다."""
    index, archive = Path(os.path.abspath(index)), Path(os.path.abspath(archive))   # os.replace 가 바꾸는 이름 그대로
    for p in (new_archive, new_index, Path(f"{archive}.prev")):
        fsync_file(p)
    old_index = sha256(index)
    if old_index:
        fsync_file(Path(f"{index}.prev"))
    record = {
        "version": VERSION,
        "archive": {"path": str(archive), "staged": Path(new_archive).name, "prev": f"{archive.name}.prev",
                    "old": sha256(archive), "new": sha256(new_archive)},
        "index": {"staged": Path(new_index).name, "prev": f"{index.name}.prev", "old": old_index, "new": sha256(new_index)},
    }
    part = Path(f"{journal_path(index)}.part")
    part.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
    fsync_file(part)
    os.replace(part, journal_path(index))
    for d in {index.parent, archive.parent}:
        fsync_dir(d)


def end(index: Path) -> None:
    index = Path(os.path.abspath(index))
    journal_path(index).unlink(missing_ok=True)
    fsync_dir(index.parent)


def _read(index: Path) -> tuple[Path, dict, dict]:
    rec = json.loads(journal_path(index).read_text("utf-8"))
    if rec["version"] != VERSION:
        raise ValueError("모르는 일지 판")
    a, i = rec["archive"], rec["index"]
    archive = Path(a["path"])
    config.check_distinct(원본=archive, 색인=index)
    for staged, base in ((a["staged"], archive.name), (i["staged"], index.name)):
        if not re.fullmatch(re.escape(base) + r"\.building\.\d+", staged):
            raise ValueError("일지의 임시 파일 이름이 틀리다")
    return archive, a, i


def _restore(path: Path, prev: Path, old: str) -> bool:
    if sha256(path) == old:
        return True
    if sha256(prev) != old:
        return False
    os.replace(prev, path)
    return True


def recover_locked(index: Path | str, say=print) -> str | None:
    """잠금을 쥔 채로 부른다. 남은 일지가 없으면 None."""
    index = Path(os.path.abspath(index))
    journal = journal_path(index)
    if not journal.exists():
        return None
    try:
        archive, a, i = _read(index)
    except (ValueError, KeyError, TypeError, config.PathCollision):
        return _set_aside(journal, say)
    new_archive, new_index = archive.with_name(a["staged"]), index.with_name(i["staged"])
    if not archive.exists():                      # 원본이 든 디스크가 빠져 있을 수 있다. 일지를 두고 다음에 본다
        say("원본 DB 가 없어 끊긴 갱신의 정리를 미룬다")
        return "deferred"
    have_a, have_i = sha256(archive), sha256(index)
    done = None
    # 두 파일이 모두 일지에 적힌 옛것이나 새것일 때만 손댄다. 그 밖은 누가 따로 바꾼 것이다
    if have_a == a["new"]:
        if have_i == i["new"]:
            done = "completed"
        elif have_i == i["old"]:
            if sha256(new_index) == i["new"]:
                os.replace(new_index, index)
                done = "rolled_forward"
            elif _restore(archive, archive.with_name(a["prev"]), a["old"]):
                done = "rolled_back"
    elif have_a == a["old"]:
        if have_i == i["old"]:
            done = "aborted"
        elif have_i == i["new"]:
            if sha256(new_archive) == a["new"]:
                os.replace(new_archive, archive)
                done = "rolled_forward"
            elif i["old"] and _restore(index, index.with_name(i["prev"]), i["old"]):
                done = "rolled_back"
    if done is None:
        return _set_aside(journal, say)
    for d in {index.parent, archive.parent}:
        fsync_dir(d)
    for p in (new_archive, new_index):
        p.unlink(missing_ok=True)
    end(index)
    say({"completed": "지난 갱신은 끝까지 되어 있었다", "rolled_forward": "끊긴 갱신을 마저 마쳤다",
         "rolled_back": "끊긴 갱신을 되돌렸다", "aborted": "바꾸기 전에 끊긴 갱신을 치웠다"}[done])
    return done


def _set_aside(journal: Path, say) -> str:
    """일지와 파일이 맞지 않으면(사람이 손댄 것 따위) DB 는 건드리지 않고 일지만 옆으로 치운다."""
    stale = journal.with_name(journal.name.replace(".refresh-tx.json", ".refresh-tx.stale.json"))
    os.replace(journal, stale)
    say(f"갱신 일지가 지금 파일과 맞지 않아 DB 는 그대로 두었다. 확인할 것: {stale.name}")
    return "stale"


def recover(index: Path | str, say=None) -> str | None:
    """일지가 남아 있고 갱신이 돌고 있지 않으면 정리한다. 여는 쪽에서 부르므로 실패해도 예외를 내지 않는다."""
    say = say or (lambda s: print(s, file=sys.stderr, flush=True))
    index = Path(os.path.abspath(index))
    if not journal_path(index).exists():
        return None
    try:
        with locked(index) as got:
            return recover_locked(index, say) if got else None
    except (OSError, RuntimeError) as e:
        say(f"끊긴 갱신을 정리하지 못했다: {type(e).__name__}")
        return None
