[한국어](README.md)

# oyer-lex

A free law book for reading Korean statutes and court decisions on your own computer.

> **Rent on Public Law Is Prohibited.**<br>
> Law is law only when it can be read. [Read the manifesto →](MANIFESTO.en.md)

## Get started in 3 steps

1. **Install Python.** Press the yellow button at [python.org](https://www.python.org/downloads/). On Windows, tick **Add python.exe to PATH** if the first screen of the installer shows it.
2. **Get oyer-lex.** Press the green **Code → Download ZIP** button at the top of this page and unzip the file.
3. **Double-click to start.** Use `start-mac.command` on a Mac or `start-windows.bat` on Windows. The first launch downloads the law database (704 MB) for you.

## What you see when it works

A black window shows `받는 중 / Downloading 100%` and then `받았습니다. / Done`. Your browser opens by itself. Type `민750` (Civil Act, article 750) in the search box at the top and press Enter to open the article. On a wide screen, choose a related decision to read it alongside, as below.

![oyer-lex showing Civil Act article 750 beside related decisions](docs/screenshot.png)

From then on, step 3 is all you need, even without internet. Close the black window when you are done. The app itself is in Korean.

## If you get stuck

| What you see | What to do |
|---|---|
| "Python 3.11 이상이 필요합니다" (Python is missing or too old) | Repeat step 1. On Windows, run the installer again and tick **Add python.exe to PATH** if it is shown. |
| Mac says the file can't be opened or verified | First make sure you downloaded it from this GitHub page. If so, open **System Settings → Privacy & Security**, scroll to the bottom and press **Open Anyway**. |
| "Windows protected your PC" | First make sure you downloaded it from this GitHub page. If so, press **More info → Run anyway**. |
| "Download failed" | Check your internet connection and double-click again. The download picks up where it stopped. |
| "자료 파일이 공개한 것과 달라" (a data file differs from the published one) | In the `data` folder inside oyer-lex, move the file named on screen somewhere else and double-click again. A fresh copy is downloaded. |
| No browser window | Leave the black window open and type `127.0.0.1:8796` in the address bar. |
| "다른 프로그램이 이 포트를 쓰고 있어" (another program is using the port) | Restart the computer and repeat step 3. |
| No search results | Use fewer words or add spaces. Everyday phrases and nicknames of laws work too. |

Still stuck? Paste the text from the black window into a new [issue](https://github.com/midopa-dept/oyer-lex/issues). Issues are public, so remove your user name, folder locations and computer addresses first.

---

That is all you need to use it. The rest is for the curious and for developers.

- Using it: [Search and review](#search-and-review), [Read the statutes](#read-the-statutes), [Read full rulings](#read-full-rulings)
- Running it: [Data download](#data-download), [Run from a terminal](#run-from-a-terminal), [Managing data](#managing-data), [Configuration](#configuration), [Tests](#tests)
- Good to know: [License](#license), [Related Repositories](#related-repositories), [Notes and Limitations](#notes-and-limitations)

## Search and review

- **Articles:** `민750` or `상335의3` opens an article. A bare number means the Civil Act.
- **Decisions:** Enter a case number such as `2000다38718`.
- **Words:** `소멸시효 중단` searches statutes and decisions together. For nicknames of laws and doctrines such as `김영란법`, `신의칙` or `독수독과`, the matching articles come first, marked 관련 조문 (related article).
- **Wider search:** If nothing contains every word, the app tries equivalent legal terms and then some of the words. It says so with a 넓혀 찾음 (widened) label.
- **Decision cards:** The first line gives the case title, number and outcome. The issue and the start of the holding follow. Title, issue and holding are cut verbatim from public records. None of it is a newly written summary. The outcome is either the value in the source or a label read from the order by fixed rules.
- **Review:** Highlight passages, add notes and hide text to test your recall. Export your records as Markdown.

## Read the statutes

- **Contents:** Browse each act by part, chapter, section and subsection. Darker bands mark articles with more linked decisions. For 1,951 acts the headings are the ones in the law itself. Long acts without headings are grouped by article number.
- **Continuous reading:** Scroll through a chapter or a whole act. The app remembers your place, and you can jump to any article number.
- **Cross-references:** Select 준용 대조 to open the articles a provision applies *mutatis mutandis*, right where you are reading. You can also list the articles that refer to the one on screen.
- **Constitutional review:** When a provision was struck down (위헌) or found incompatible with the Constitution (헌법불합치) but its text is still in the statute book, the article opens with the decision, its date, any deadline and the affected part. Criminal Act article 269 is an example. Earlier decisions that the Constitutional Court has since overruled are marked too.
- **Amendments:** Compare an earlier version with the current text side by side. An upcoming amendment is announced only when the text of that article really changes. This needs the archive.
- **Display:** Choose a dark, paper or light theme, a serif or sans-serif typeface, text size and line spacing. Provisos and time limits can be lightly marked.

## Read full rulings

The index you get at first launch holds every article, plus the title and the opening of the issues for each decision. For full rulings, holdings, outcome labels and amendment history you also need `legal_archive.public-clean.db` (2.4 GB).

- **In a browser:** Download `legal_archive.public-clean.db` from [oyer-lex-db](https://huggingface.co/datasets/midopa-dept/oyer-lex-db/tree/main/v1.1.0), put it in the `data` folder inside oyer-lex without renaming it, and start again.
- **In a terminal:** Use `--with-archive`, described in [Data download](#data-download).

## Data download

**Upgrading from an earlier version** — Your notes and review records are in `data/study_state.sqlite`. Leave that file, and any file whose name starts with `study_state.sqlite`, where it is.

1. Close the app.
2. Move only `law_search.sqlite` and `legal_archive.public-clean.db` out of `data`. If you have a `law_search.local.sqlite` or `legal_archive.db` of your own, move those too. If they stay, the app keeps using the old data and doesn't download the new files.
3. Start the app to download the new index. Add `--with-archive` to get the full-text archive again.
4. Run `python3 -B download.py --verify` to check that you have the new files.

`download.py` fetches the files from [oyer-lex-db](https://huggingface.co/datasets/midopa-dept/oyer-lex-db) using only the standard library. Addresses, sizes and SHA-256 hashes are pinned in the file. It accepts HTTPS only, and connects to the exact IP address it checked, only if that address is public. A file gets its final name only after the SHA-256 matches, and existing files are never overwritten or removed. If a file with the same name appears during a download, it stays as it is and the download is kept as `.part`. An interrupted download resumes from the `.part` file. On a network that only allows a proxy and cannot resolve names, the address can't be checked, so download the files in a browser and put them in `data/`.

Files already in `data/` under the names `law_search.sqlite` and `legal_archive.public-clean.db` are checked for size and SHA-256 before use. The result is kept in a `.verified` file, and the check runs again if the file changes. If a file differs from the published one, the app doesn't start and leaves the file as it is. The build date written inside a file is not taken as proof.

**Windows** — v1.0.1 can reject an intact file on Python 3.12 and later. v1.0.2 compares timestamps from open file handles. On systems that report creation time in place of change time, including Python 3.11 on Windows, an in-place edit of the same length can go unnoticed if the modification time is restored. If in doubt, close the app, delete just the corresponding `.verified` file and restart to check SHA-256 again. An empty `.part.lock` stays for reuse. Closing the window releases the lock.

An index you build on this computer with `build_index.py` or `tools/refresh_db.py` goes to `data/law_search.local.sqlite`. The app uses it when there is no `law_search.sqlite`; if both exist, it uses the published one. To choose your own, run `python3 server.py --index data/law_search.local.sqlite` or set `OYER_LEX_INDEX_DB`. If an earlier version left your own index at `law_search.sqlite`, rename it to `law_search.local.sqlite`.

| Command | What it does |
|---|---|
| `python3 -B download.py` | Gets the search index `law_search.sqlite`. |
| `python3 -B download.py --with-archive` | Gets the full-text archive as well. `start-mac.command`, `start-windows.bat` and `server.py` take the same option. |
| `python3 -B download.py --verify` | Downloads nothing and checks your files against the published hashes. |
| `python3 -B download.py --trust` | Records the archive `legal_archive.public-clean.db` in `data/` as one you refreshed yourself, so the app uses it as it is. Run it again if the file changes. It doesn't apply to the index. |

On Windows, use `py -3` instead of `python3`.

For air-gapped machines and automated tests, set `OYER_NO_AUTO_DOWNLOAD=1` or pass `--no-download` (both launchers accept it), and place `law_search.sqlite` in `data/` yourself. The app doesn't fetch the index if `data/` already has an index or an archive, or if `OYER_LEX_INDEX_DB` points elsewhere.

## Run from a terminal

In the project folder, run `python3 server.py` on macOS or `python server.py` on Windows. With no data it downloads the index. With only the archive it builds the index instead of downloading it. It also rebuilds an index from before schema 7. Without the archive, download the latest `law_search.sqlite` instead.

To add 2,280 true/false questions to article and case pages, copy `oyer_ox_v2.jsonl` from [oyer-bench](https://github.com/midopa-dept/oyer-bench) to `data/cards.jsonl`. You can also point the server at the file directly.

```sh
python3 server.py --cards ../oyer-bench/data/oyer_ox_v2.jsonl
```

## Managing data

### Build an archive

Install `oyer-harness` and obtain credentials for the Korean National Law Information Center Open API. Run these commands in a macOS shell.

```sh
export OYER_DATA_ROOT="$PWD/data/harness"
oyer init --public-clean --exam bar16
export OYER_LEX_ARCHIVE_DB="$OYER_DATA_ROOT/archive/legal_archive.db"
python3 server.py
```

`--public-clean` skips `hf/prec` (openrail), whose redistribution terms are unconfirmed. Start in a new folder. A data folder built without this option cannot be reused.

The default index excludes cases available only from `hf/prec` (openrail). An archive built with `oyer init` may lack cases from `legalize-kr` in the published index. Use the Open API to add Supreme Court decisions. Keep any index built with `python3 build_index.py --no-public-clean` private.

### Export a copy for distribution

`export_clean_archive.py` opens the original read-only, copies rows from approved sources and checks database integrity and references. Include [DATA_LICENSE.md](DATA_LICENSE.md) with the exported file.

```sh
python3 tools/export_clean_archive.py --archive data/legal_archive.db --out data/export/legal_archive.public-clean.db
```

### Refresh the index and archive

On macOS or Linux, run `python3 tools/refresh_db.py` to rebuild the index. The new index goes to `data/law_search.local.sqlite`, and a downloaded `law_search.sqlite` stays as it is. Once the checks pass, the tool saves the index you built before as `law_search.local.sqlite.prev`. With the default paths, restore the backup with `mv data/law_search.local.sqlite.prev data/law_search.local.sqlite`.

You can add new decisions to the archive through the Open API. **Statutes are not updated this way.** Articles amended together can take effect on different dates, and unless each effective date is fetched and checked, text that is not yet in force ends up among current articles. For statutes, switch to the next published data release. The refresh tool shipped with 1.0.x also fetches statutes, so don't use it on the new data.

Before fetching decisions, stop other programs that write to the archive and make room for a copy. Supply your Open API credential through a file with mode `0600` or the `OPENLAW_OC` environment variable. Keep it off the command line.

```sh
(umask 077 && ${EDITOR:-nano} data/openlaw.oc)
python3 tools/refresh_db.py --fetch-openlaw --oc-file data/openlaw.oc
python3 tools/refresh_db.py --fetch-openlaw --oc-file data/openlaw.oc --execute
```

Without `--execute` the tool previews the plan offline. With it, the tool adds decisions to a copy and checks the new index before replacing both files. If interrupted during replacement, the next run uses a transaction log to recover. If you updated `legal_archive.public-clean.db`, run `python3 -B download.py --trust` once before starting the app.

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `OYER_LEX_ARCHIVE_DB` | `data/legal_archive.db`, or `data/legal_archive.public-clean.db` if absent | Full rulings |
| `OYER_LEX_INDEX_DB` | `data/law_search.sqlite`, or `data/law_search.local.sqlite` if that is missing | Search index. Other locations aren't compared with the published file. Same as `server.py --index`. |
| `OYER_LEX_STUDY_DB` | `data/study_state.sqlite` | Study records |
| `OYER_LEX_CARDS` | `data/cards.jsonl` | Optional O/X deck |
| `OYER_LEX_PORT` | `8796` | Launcher port |
| `OYER_NO_AUTO_DOWNLOAD` | unset | `1` turns off automatic downloads |
| `OYER_LEX_SOURCE_URL` | `https://github.com/midopa-dept/oyer-lex` | Source link in the app |

When starting the server directly, use `--port` to set the port. `--verbose` logs request paths without search terms. Read the [deployment guide](deploy/README_DEPLOY.md) before using `--allow-host`.

## Tests

```sh
python3 -IB -W default -m unittest discover -s tests -v
```

Tests never go online. Tests against real records require the archive and index. They check specific case numbers and excluded decisions. For the full run, set `OYER_LEX_ARCHIVE_DB` to the complete source archive first.

```sh
T="$(mktemp -d)"
python3 -B build_index.py --archive "$OYER_LEX_ARCHIVE_DB" --out "$T/ix.sqlite"
OYER_LEX_INDEX_DB="$T/ix.sqlite" OYER_LEX_OXV2=../oyer-bench/data/oyer_ox_v2.jsonl python3 -IB -W default -m unittest discover -s tests -v
```

UI tests need Node.js or `jsc` on macOS. Some launcher tests run only on macOS.

## License

The code uses [AGPL-3.0-or-later](LICENSE). The [manifesto](MANIFESTO.en.md) states what the project stands for. It is not a license, and LICENSE governs where the two differ. See [NOTICE](NOTICE). If you serve a modified version, set `OYER_LEX_SOURCE_URL` to its source code. See [DATA_LICENSE.md](DATA_LICENSE.md) for the terms for each data source and the O/X deck.

## Related Repositories

| Repository | Use |
|---|---|
| [oyer-lex](https://github.com/midopa-dept/oyer-lex) | Search Korean statutes and read linked court decisions offline. |
| [oyer-harness](https://github.com/midopa-dept/oyer-harness) | Ask legal questions and verify citations in a local web app or CLI. |
| [oyer-bench](https://github.com/midopa-dept/oyer-bench) | Score model answers on national exams and O/X questions. The questions are also on [Hugging Face](https://huggingface.co/datasets/midopa-dept/oyer-bench). |
| [Hugging Face · oyer-lex-db & Models](https://huggingface.co/midopa-dept) | [oyer-lex-db](https://huggingface.co/datasets/midopa-dept/oyer-lex-db) hosts the full-text archive `legal_archive.public-clean.db`, the search index `law_search.sqlite` and the prebuilt `oyer-harness` index `legal_search_20270101-c.db`. `oyer-lex` uses only the first two. |

## Notes and Limitations

- The published index (public-clean) covers 5,574 acts, decrees and rules, 203,486 articles in force, 5,332 article versions not yet in force and 93,010 decisions, as of 31 December 2026. Acts, decrees and ministerial ordinances were fetched by effective date. 253 other items, such as court rules, were fetched by promulgation date and may mix in amendments that are not yet in force.
- Legal data and study records stay in SQLite files on your device. There are no ads or accounts. The app goes online only to fetch its data.
- This is a search and study tool, not legal advice. Check the National Law Information Center for the text currently in force.
- The server listens only on `127.0.0.1`. Anyone who can reach it can read and edit study records without signing in.
- The term dictionary covers common searches only. A related article is a place to start reading, not a complete list.
- Outcome labels come from the source data for the Constitutional Court. For the Supreme Court they are read from the order by fixed rules and left out when the order is unclear or splits by party or claim.
- Constitutional review marks and overruled Constitutional Court decisions come from a table made from records up to 31 December 2026. New decisions are not added automatically, and articles recorded as amended after the decision are left out. No mark does not mean a provision was upheld.
- An article that shows only 시행 예정 (not yet in force) has no current text in the index. An earlier text may exist, so check the National Law Information Center.
- Cross-references are found by matching the wording of the statutes included here. Unusual phrasing may be missed, and acts outside the collection don't appear.
- The home screen shows the statute date and the latest decision date for each court. For exams or professional use, verify the official text applicable on the relevant date.
- When an article's period has ended and no newer version is in the archive, the app keeps the last text and marks it "시행일 경과 · 최신 원문 확인" (period ended, check the official text).
- Most Constitutional Court decisions have no opinion boundaries in the source. The "의견 구간 미분리" badge means a dissent may be mixed into the text.
- Open API updates add decisions only. Decisions added this way lack overruling flags, dissent boundaries and citation excerpts.
