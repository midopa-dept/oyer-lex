# 늘 켜 두기와 폰에서 열기 · Deployment

목차: [구조](#구조) · [맥](#늘-켜-두기-macos) · [리눅스](#늘-켜-두기-linux) · [폰에서 열기](#폰에서-열기) · [백업](#백업) · [안 될 때](#안-될-때)

## 구조

```
폰 → (내 사설망, HTTPS 8456) → 같은 기기의 앞단 → 127.0.0.1:8796 → server.py
```

- `server.py` 는 루프백 주소에만 연다.
- **로그인이 없다.** 이 주소에 닿는 기기는 모두 메모를 읽고 고칠 수 있다. 내 기기만 닿게 막는다.
- 인터넷 전체에 열지 않는다(`tailscale funnel` 같은 기능을 쓰지 않는다).

아래 줄의 `@APP@` 는 이 저장소 폴더, `@ARCHIVE@` 는 원본 DB, `<your-host>` 는 내 기기 이름이다.

## 늘 켜 두기 (macOS)

```sh
APP="$PWD"
ARCHIVE="$APP/data/legal_archive.db"
HOST="<your-host>.ts.net"
OUT="$HOME/Library/LaunchAgents/local.oyer-lex.plist"
sed -e "s|@APP@|${APP}|g" -e "s|@ARCHIVE@|${ARCHIVE}|g" -e "s|@HOST@|${HOST}|g" -e "s|@PYTHON@|$(command -v python3.13)|g" deploy/local.oyer-lex.plist.template > "$OUT"
plutil -lint "$OUT"
launchctl bootstrap "gui/$(id -u)" "$OUT"
```

내리기: `launchctl bootout "gui/$(id -u)/local.oyer-lex"`

## 늘 켜 두기 (Linux)

색인을 먼저 만든다(`python3.13 -B build_index.py`).

```sh
APP="$PWD"
ARCHIVE="$APP/data/legal_archive.db"
HOST="<your-host>.ts.net"
mkdir -p ~/.config/systemd/user
sed -e "s|@APP@|${APP}|g" -e "s|@ARCHIVE@|${ARCHIVE}|g" -e "s|@HOST@|${HOST}|g" -e "s|@PYTHON@|$(command -v python3.13)|g" deploy/oyer-lex.service.template > ~/.config/systemd/user/oyer-lex.service
systemctl --user daemon-reload
systemctl --user enable --now oyer-lex.service
```

로그아웃한 뒤에도 돌게 하려면 `loginctl enable-linger` 가 필요하다. 내리기: `systemctl --user disable --now oyer-lex.service`

## 폰에서 열기

Tailscale 을 쓰는 예다.

```sh
tailscale serve --bg --https=8456 http://127.0.0.1:8796
tailscale serve status
tailscale serve --https=8456 off
```

`status` 에 tailnet 전용이라고 나오는지 본다. `--allow-host` 값은 폰 주소창의 이름과 포트(`<your-host>.ts.net:8456`)와 같아야 한다. 다르면 모든 요청이 421 로 거절된다.

연 적 있는 조문과 판례는 연결이 없어도 다시 열린다. 메모와 복습 판정은 연결이 있을 때만 저장된다.

## 백업

지킬 파일은 `data/study_state.sqlite` 하나다. 색인은 언제든 다시 만든다. 서버가 켜진 채로는 SQLite 백업 기능을 쓴다.

```sh
python3.13 -c 'import sqlite3; a=sqlite3.connect("data/study_state.sqlite"); b=sqlite3.connect("data/study_backup.sqlite"); a.backup(b); b.close()'
```

## 안 될 때

| 보이는 것 | 까닭 | 할 일 |
|---|---|---|
| 421 "허용하지 않은 주소 이름" | `--allow-host` 가 주소창과 다르다 | 이름과 포트를 맞춘다 |
| 403 "다른 출처" | 앞단이 Host 를 바꿔 보낸다 | 앞단의 대상이 `http://127.0.0.1:8796` 인지 본다 |
| "검색 색인이 없다" | 색인과 원본 DB 가 없다 | README 의 "자료 관리" 절 |
| 첫 화면 "원본 DB가 바뀌었습니다" | 색인이 원본보다 오래됐다 | `python3.13 -B tools/refresh_db.py` |
