-- oyer-harness 의 legal_archive.db 스키마 가운데 oyer-lex 가 읽고 쓰는 표(AGPL-3.0-or-later).

CREATE TABLE sources(
  source_id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
  base_url TEXT, license_note TEXT) STRICT;

CREATE TABLE fetch_runs(
  run_id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, collector TEXT NOT NULL, code_sha256 TEXT NOT NULL,
  policy_sha256 TEXT NOT NULL,
  call_budget INTEGER NOT NULL, calls INTEGER NOT NULL DEFAULT 0, stopped_reason TEXT) STRICT;

CREATE TABLE raw_documents(
  raw_id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources, source_seq TEXT NOT NULL,
  raw_sha256 TEXT NOT NULL, raw_zlib BLOB NOT NULL, raw_bytes INTEGER NOT NULL, fetched_at TEXT NOT NULL,
  run_id INTEGER REFERENCES fetch_runs,
  provenance TEXT NOT NULL CHECK(provenance IN ('api_response','legacy_parsed','hf_parquet')),
  UNIQUE(source_id, source_seq, raw_sha256)) STRICT;

CREATE TRIGGER raw_no_update BEFORE UPDATE ON raw_documents BEGIN SELECT RAISE(ABORT, 'raw_documents 는 고치지 않는다'); END;

CREATE TRIGGER raw_no_delete BEFORE DELETE ON raw_documents BEGIN SELECT RAISE(ABORT, 'raw_documents 는 지우지 않는다'); END;

CREATE TABLE statutes(
  statute_id INTEGER PRIMARY KEY, law_id TEXT UNIQUE,
  name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, tier INTEGER NOT NULL DEFAULT 1, repealed_on TEXT) STRICT;

CREATE TABLE statute_names(
  alias_key TEXT PRIMARY KEY, statute_id INTEGER NOT NULL REFERENCES statutes, valid_from TEXT, valid_to TEXT) STRICT, WITHOUT ROWID;

CREATE TABLE statute_versions(
  version_id INTEGER PRIMARY KEY, statute_id INTEGER NOT NULL REFERENCES statutes, article TEXT NOT NULL, sort INTEGER NOT NULL,
  title TEXT, body TEXT NOT NULL, body_sha256 TEXT NOT NULL,
  promulgated_on TEXT, law_no TEXT, revision_kind TEXT,
  effective_from TEXT NOT NULL, effective_to TEXT, raw_sha256 TEXT NOT NULL,
  CHECK(effective_to IS NULL OR effective_from < effective_to), UNIQUE(statute_id, article, effective_from)) STRICT;

CREATE INDEX statute_versions_asof ON statute_versions(statute_id, article, effective_from, effective_to);

CREATE TABLE decisions(
  decision_id INTEGER PRIMARY KEY, court TEXT NOT NULL CHECK(court IN ('대법원','헌법재판소')),
  case_no TEXT NOT NULL, case_name TEXT, decision_date TEXT NOT NULL CHECK(decision_date GLOB '[12][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'),
  decision_type TEXT, panel TEXT CHECK(panel IN ('전원합의체','소부','전원재판부','지정재판부') OR panel IS NULL),
  is_en_banc INTEGER NOT NULL DEFAULT 0 CHECK(is_en_banc IN (0,1)), disposition TEXT,
  in_gazette INTEGER CHECK(in_gazette IN (0,1)), gazette_basis TEXT CHECK(gazette_basis IN ('cited_tail','summary_proxy') OR gazette_basis IS NULL),
  in_reporter INTEGER CHECK(in_reporter IN (0,1)), reporter_basis TEXT, gazette_ref TEXT,
  opinion_structure TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(opinion_structure)),
  issues TEXT, holdings TEXT, reasoning TEXT, referenced_articles TEXT, referenced_cases TEXT, target_articles TEXT,
  body TEXT NOT NULL, source_url TEXT NOT NULL, raw_sha256 TEXT NOT NULL, fetched_at TEXT NOT NULL, parser_version TEXT NOT NULL,
  UNIQUE(court, case_no, decision_date),
  CHECK((in_gazette IS NULL) = (gazette_basis IS NULL)), CHECK(in_reporter IS NULL OR reporter_basis IS NOT NULL)) STRICT;

CREATE INDEX decisions_day ON decisions(decision_date, decision_id);

CREATE TABLE decision_case_nos(
  case_no TEXT NOT NULL, decision_id INTEGER NOT NULL REFERENCES decisions ON DELETE CASCADE, PRIMARY KEY(case_no, decision_id)) STRICT, WITHOUT ROWID;

CREATE TABLE decision_opinions(
  decision_id INTEGER NOT NULL REFERENCES decisions ON DELETE CASCADE, ord INTEGER NOT NULL,
  opinion_type TEXT NOT NULL CHECK(opinion_type IN ('법정의견','다수의견','별개의견','보충의견','반대의견','소수의견')),
  about TEXT, authors TEXT, label_raw TEXT, start INTEGER NOT NULL, stop INTEGER NOT NULL CHECK(start < stop),
  is_law INTEGER NOT NULL CHECK(is_law = (opinion_type IN ('법정의견','다수의견'))),
  PRIMARY KEY(decision_id, ord)) STRICT, WITHOUT ROWID;

CREATE TABLE issue_units(
  issue_id INTEGER PRIMARY KEY, decision_id INTEGER NOT NULL REFERENCES decisions ON DELETE CASCADE, item_no INTEGER NOT NULL,
  question TEXT NOT NULL, holding TEXT, polarity TEXT CHECK(polarity IN ('적극','소극','혼합') OR polarity IS NULL), polarity_raw TEXT,
  opinion_type TEXT NOT NULL DEFAULT '법정의견', aligned INTEGER NOT NULL CHECK(aligned IN (0,1)),
  UNIQUE(decision_id, item_no, opinion_type)) STRICT;

CREATE TABLE issue_articles(
  issue_id INTEGER NOT NULL REFERENCES issue_units ON DELETE CASCADE, statute_key TEXT NOT NULL,
  statute_id INTEGER REFERENCES statutes, article TEXT NOT NULL, old_law_before TEXT, raw TEXT NOT NULL,
  PRIMARY KEY(issue_id, statute_key)) STRICT, WITHOUT ROWID;

CREATE TABLE citation_edges(
  src_id INTEGER NOT NULL REFERENCES decisions ON DELETE CASCADE, dst_case_no TEXT NOT NULL,
  edge_type TEXT NOT NULL CHECK(edge_type IN ('cites','overrules','modifies','distinguishes','affirms')),
  item_no INTEGER NOT NULL DEFAULT 0, opinion_type TEXT NOT NULL DEFAULT '법정의견',
  basis TEXT NOT NULL CHECK(basis IN ('참조판례','본문','변경표시','변경문장','구별문장','사람확인')),
  start INTEGER, stop INTEGER, scope_note TEXT, verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0,1)),
  PRIMARY KEY(src_id, dst_case_no, edge_type, item_no, basis),
  CHECK(edge_type NOT IN ('overrules','modifies') OR opinion_type IN ('법정의견','다수의견'))) STRICT, WITHOUT ROWID;

CREATE INDEX citation_edges_dst ON citation_edges(dst_case_no, edge_type);

CREATE TABLE citation_contexts(
  src_id INTEGER NOT NULL REFERENCES decisions ON DELETE CASCADE, dst_case_no TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL,
  proposition TEXT NOT NULL, opinion_type TEXT NOT NULL, PRIMARY KEY(src_id, dst_case_no, start)) STRICT, WITHOUT ROWID;

CREATE INDEX citation_contexts_dst ON citation_contexts(dst_case_no);
