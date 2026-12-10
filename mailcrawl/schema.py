# SPDX-License-Identifier: MIT
"""SQLite tables for one account archive."""

USER_VERSION = 18
TEXT_RULE = 1
RECORD_SCHEMA = "mailcrawl.gmail-mcp.v0"

RETENTION_MS = 30 * 86_400 * 1000

TABLES = (
    "accounts",
    "labels",
    "senders",
    "threads",
    "messages",
    "headers",
    "message_labels",
    "attachments",
    "cursors",
    "import_runs",
    "ledger",
    "decisions",
    "sender_decisions",
    "thread_mutes",
    "msg_fts",
    "msg_trigram",
    "jev_answers",
    "jev_rerank",
)

HEADER_ALLOW = (
    "list-unsubscribe",
    "list-unsubscribe-post",
    "list-id",
    "precedence",
    "auto-submitted",
    "x-mailer",
    "feedback-id",
    "message-id",
    "in-reply-to",
    "references",
    "reply-to",
    "return-path",
    "authentication-results",
    "received-spf",
)

ALIAS_CHECK = "length(alias) BETWEEN 1 AND 32 AND alias GLOB '[a-z0-9]*' AND alias NOT GLOB '*[^a-z0-9_-]*'"

LEDGER_NO_UPDATE_SQL = """CREATE TRIGGER IF NOT EXISTS ledger_no_update
BEFORE UPDATE ON ledger
BEGIN
  SELECT RAISE(ABORT, 'ledger is append-only');
END;"""

_SCHEMA_PREFIX = """
CREATE TABLE IF NOT EXISTS accounts (
  account_id INTEGER PRIMARY KEY,
  alias TEXT NOT NULL UNIQUE CHECK (""" + ALIAS_CHECK + """),
  email_hash TEXT NOT NULL,
  gog_account_hash TEXT,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS labels (
  account_id INTEGER NOT NULL REFERENCES accounts,
  gmail_label_id TEXT NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('system','user')),
  axis TEXT,
  in_catalogue INTEGER NOT NULL DEFAULT 0,
  catalogue_key TEXT,
  seen_at INTEGER NOT NULL,
  PRIMARY KEY (account_id, gmail_label_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS labels_name ON labels(account_id, name);

CREATE TABLE IF NOT EXISTS senders (
  sender_id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts,
  address_norm TEXT NOT NULL,
  domain TEXT NOT NULL,
  display_name TEXT,
  first_seen_at INTEGER,
  last_seen_at INTEGER,
  msg_count INTEGER NOT NULL DEFAULT 0,
  has_list_unsubscribe INTEGER NOT NULL DEFAULT 0,
  is_contact INTEGER NOT NULL DEFAULT 0,
  UNIQUE (account_id, address_norm)
);

CREATE TABLE IF NOT EXISTS threads (
  thread_pk INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts,
  gmail_thread_id TEXT NOT NULL,
  first_msg_at INTEGER,
  last_msg_at INTEGER,
  msg_count INTEGER NOT NULL DEFAULT 0,
  has_human_participant INTEGER,
  subject_norm TEXT,
  image_only INTEGER NOT NULL DEFAULT 0,
  change_seq INTEGER,
  derived_expires_at_ms INTEGER,
  UNIQUE (account_id, gmail_thread_id)
);

CREATE TABLE IF NOT EXISTS messages (
  msg_pk INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts,
  gmail_message_id TEXT NOT NULL,
  thread_pk INTEGER NOT NULL REFERENCES threads,
  gmail_history_id TEXT,
  internal_date INTEGER,
  rfc822_message_id TEXT,
  in_reply_to TEXT,
  references_hdr TEXT,
  sender_id INTEGER REFERENCES senders,
  from_hdr TEXT,
  to_hdr TEXT,
  cc_hdr TEXT,
  bcc_hdr TEXT,
  reply_to_hdr TEXT,
  subject TEXT,
  snippet TEXT,
  body_text_raw TEXT,
  body_text TEXT,
  text_rule INTEGER,
  lang TEXT,
  size_bytes INTEGER,
  is_from_me INTEGER NOT NULL DEFAULT 0,
  from_me_origin TEXT,
  date_trusted INTEGER NOT NULL DEFAULT 1,
  raw_path TEXT,
  raw_sha256 TEXT NOT NULL,
  raw_json TEXT,
  auth_results TEXT,
  provenance_hash TEXT NOT NULL,
  imported_at INTEGER NOT NULL,
  door TEXT,
  archive_key TEXT,
  raw_form TEXT NOT NULL DEFAULT 'mime' CHECK (raw_form IN ('mime','record')),
  UNIQUE (account_id, gmail_message_id)
);
CREATE INDEX IF NOT EXISTS msg_thread ON messages(thread_pk, internal_date);
CREATE INDEX IF NOT EXISTS msg_sender ON messages(sender_id);
CREATE INDEX IF NOT EXISTS msg_date ON messages(internal_date);

CREATE TABLE IF NOT EXISTS headers (
  msg_pk INTEGER NOT NULL REFERENCES messages ON DELETE CASCADE,
  name TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (msg_pk, name)
);

CREATE TABLE IF NOT EXISTS message_labels (
  msg_pk INTEGER NOT NULL REFERENCES messages ON DELETE CASCADE,
  account_id INTEGER NOT NULL,
  gmail_label_id TEXT NOT NULL,
  observed_at INTEGER NOT NULL,
  PRIMARY KEY (msg_pk, gmail_label_id),
  FOREIGN KEY (account_id, gmail_label_id) REFERENCES labels(account_id, gmail_label_id)
);

CREATE TABLE IF NOT EXISTS attachments (
  att_pk INTEGER PRIMARY KEY,
  msg_pk INTEGER NOT NULL REFERENCES messages ON DELETE CASCADE,
  filename TEXT,
  mime_type TEXT,
  size_bytes INTEGER,
  gmail_attachment_id TEXT,
  content_id TEXT,
  is_inline INTEGER NOT NULL DEFAULT 0,
  file_sha256 TEXT,
  stored_path TEXT,
  extract_status TEXT NOT NULL DEFAULT 'pending' CHECK (
    extract_status IN ('pending','ok','empty','error','skipped','unsupported')
  ),
  extract_method TEXT,
  extracted_text TEXT,
  ocr_status TEXT NOT NULL DEFAULT 'not_needed' CHECK (
    ocr_status IN ('not_needed','pending','ok','low_confidence','error')
  ),
  ocr_lang TEXT,
  ocr_conf REAL,
  page_count INTEGER,
  extracted_at INTEGER,
  parser_version TEXT
);
CREATE INDEX IF NOT EXISTS att_hash ON attachments(file_sha256);

CREATE TABLE IF NOT EXISTS cursors (
  account_id INTEGER NOT NULL,
  stream TEXT NOT NULL,
  value TEXT,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (account_id, stream)
);

CREATE TABLE IF NOT EXISTS import_runs (
  run_id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL,
  source TEXT NOT NULL,
  source_manifest_sha256 TEXT,
  started_at INTEGER,
  finished_at INTEGER,
  n_seen INTEGER,
  n_new INTEGER,
  n_dup INTEGER,
  n_error INTEGER,
  mailcrawl_version TEXT,
  raw_json TEXT
);

CREATE TABLE IF NOT EXISTS ledger (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  account_id INTEGER,
  ref TEXT,
  detail_json TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  row_hash TEXT NOT NULL
);
""" + LEDGER_NO_UPDATE_SQL + """
CREATE TRIGGER IF NOT EXISTS ledger_no_delete
BEFORE DELETE ON ledger
BEGIN
  SELECT RAISE(ABORT, 'ledger is append-only');
END;

"""

V2_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS decisions (
  decision_id INTEGER PRIMARY KEY,
  thread_pk INTEGER NOT NULL REFERENCES threads,
  next_state TEXT NOT NULL CHECK (next_state IN (
    'reply','action','waiting','read_later','reference','noise','needs_review','resolved','screener'
  )),
  priority INTEGER CHECK (priority BETWEEN 0 AND 3),
  owner TEXT CHECK (owner IN ('me','other','none')),
  review_date INTEGER,
  due_date INTEGER,
  lane TEXT CHECK (lane IN ('imbox','feed','paper_trail','screened_out')),
  pinned_aside INTEGER NOT NULL DEFAULT 0,
  muted INTEGER NOT NULL DEFAULT 0,
  confidence REAL,
  source TEXT NOT NULL CHECK (source IN ('rule','embedding-cluster','llm','human','legacy-label')),
  origin TEXT NOT NULL CHECK (origin IN ('rule','knn','model','human')),
  source_detail TEXT NOT NULL,
  rule_id TEXT,
  rules_version TEXT NOT NULL,
  evidence TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  superseded_by INTEGER REFERENCES decisions(decision_id),
  CHECK (next_state <> 'waiting' OR review_date IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS decisions_current ON decisions(thread_pk) WHERE superseded_by IS NULL;

CREATE TABLE IF NOT EXISTS sender_decisions (
  sender_id INTEGER PRIMARY KEY REFERENCES senders,
  status TEXT NOT NULL CHECK (status IN ('legacy','pending','approved','denied')),
  route TEXT CHECK (route IN ('imbox','feed','paper_trail','read')),
  scope TEXT NOT NULL DEFAULT 'sender' CHECK (scope IN ('sender','domain')),
  bundle INTEGER NOT NULL DEFAULT 0,
  priority INTEGER,
  client_sla_days INTEGER,
  decided_by TEXT,
  decided_at INTEGER,
  note TEXT
);

CREATE TABLE IF NOT EXISTS thread_mutes (
  thread_pk INTEGER PRIMARY KEY REFERENCES threads,
  muted_at INTEGER NOT NULL,
  until INTEGER,
  reason TEXT
);
"""

FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(
  subject,
  body_text,
  from_hdr,
  attachment_text,
  content='',
  tokenize='unicode61 remove_diacritics 2',
  prefix='2 3'
);
"""

TRIGRAM_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS msg_trigram USING fts5(
  subject,
  body_text,
  from_hdr,
  attachment_text,
  content='',
  tokenize='trigram'
);
"""

JEV_SQL = """
CREATE TABLE IF NOT EXISTS jev_answers (
  thread_pk INTEGER NOT NULL REFERENCES threads,
  question_id TEXT NOT NULL,
  battery_version TEXT NOT NULL,
  model_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('noul','choice','score')),
  answer_json TEXT NOT NULL,
  PRIMARY KEY (thread_pk, question_id, battery_version, model_id)
);

CREATE TABLE IF NOT EXISTS jev_rerank (
  query_text TEXT NOT NULL,
  thread_pk INTEGER NOT NULL,
  question_id TEXT NOT NULL,
  model_id TEXT NOT NULL,
  question_version TEXT NOT NULL,
  value REAL NOT NULL,
  PRIMARY KEY (query_text, thread_pk, question_id, model_id, question_version)
);
"""

DOORS = ("owner-export", "agent-fetch")

_DOOR_LIST = ", ".join(f"'{door}'" for door in DOORS)

DOOR_SQL = f"""
CREATE TRIGGER IF NOT EXISTS messages_door_insert
BEFORE INSERT ON messages
WHEN NEW.door IS NULL OR NEW.door NOT IN ({_DOOR_LIST})
BEGIN SELECT RAISE(ABORT, 'unknown intake door'); END;
CREATE TRIGGER IF NOT EXISTS messages_door_update
BEFORE UPDATE OF door ON messages
WHEN NEW.door IS NULL OR NEW.door NOT IN ({_DOOR_LIST})
BEGIN SELECT RAISE(ABORT, 'unknown intake door'); END;
"""

FORM_SQL = """
CREATE TRIGGER IF NOT EXISTS messages_form_insert
BEFORE INSERT ON messages
WHEN NEW.raw_form = 'record' AND (NEW.raw_path IS NOT NULL OR NEW.raw_json IS NULL)
BEGIN SELECT RAISE(ABORT, 'a record message holds its record in raw_json and has no raw file'); END;
CREATE TRIGGER IF NOT EXISTS messages_form_update
BEFORE UPDATE OF raw_form, raw_path, raw_json ON messages
WHEN NEW.raw_form = 'record' AND (NEW.raw_path IS NOT NULL OR NEW.raw_json IS NULL OR OLD.raw_form = 'mime')
BEGIN SELECT RAISE(ABORT, 'a record message holds its record in raw_json and has no raw file, and original bytes never become a record'); END;
"""

_KEY_SHAPE ="NEW.archive_key IS NULL OR NEW.archive_key NOT GLOB '?*:?*/?*'"

KEY_SQL = f"""
CREATE UNIQUE INDEX IF NOT EXISTS msg_archive_key ON messages(archive_key);
CREATE TRIGGER IF NOT EXISTS messages_key_shape
BEFORE INSERT ON messages
WHEN NEW.archive_key IS NOT NULL AND NEW.archive_key NOT GLOB '?*:?*/?*'
BEGIN SELECT RAISE(ABORT, 'malformed archive key'); END;
CREATE TRIGGER IF NOT EXISTS messages_key_fill
AFTER INSERT ON messages
WHEN NEW.archive_key IS NULL
BEGIN
  UPDATE messages
  SET archive_key = 'gmail:' || (SELECT alias FROM accounts WHERE account_id = NEW.account_id)
    || '/' || NEW.gmail_message_id
  WHERE msg_pk = NEW.msg_pk;
END;
CREATE TRIGGER IF NOT EXISTS messages_key_update
BEFORE UPDATE OF archive_key ON messages
WHEN {_KEY_SHAPE}
BEGIN SELECT RAISE(ABORT, 'malformed archive key'); END;
"""

NEXT_CHANGE = "(SELECT coalesce(max(change_seq), 0) + 1 FROM threads)"
HAS_MESSAGES = "EXISTS (SELECT 1 FROM messages WHERE messages.thread_pk = threads.thread_pk)"

READ_COLUMNS = (
    "internal_date", "date_trusted", "rfc822_message_id", "in_reply_to", "references_hdr", "sender_id",
    "from_hdr", "to_hdr", "cc_hdr", "bcc_hdr", "reply_to_hdr", "subject", "snippet", "body_text_raw",
    "body_text", "lang", "size_bytes", "is_from_me", "from_me_origin", "raw_sha256", "raw_json",
    "auth_results", "door",
)

_CONTENT_CHANGED = " OR ".join(f"OLD.{column} IS NOT NEW.{column}" for column in READ_COLUMNS)

CHANGE_SQL = f"""
CREATE UNIQUE INDEX IF NOT EXISTS thread_change ON threads(change_seq);
CREATE TRIGGER IF NOT EXISTS threads_change_on_insert
AFTER INSERT ON messages
BEGIN
  UPDATE threads SET change_seq = {NEXT_CHANGE} WHERE thread_pk = NEW.thread_pk;
END;
CREATE TRIGGER IF NOT EXISTS threads_change_on_move
AFTER UPDATE OF thread_pk ON messages
WHEN OLD.thread_pk IS NOT NEW.thread_pk
BEGIN
  UPDATE threads SET change_seq = {NEXT_CHANGE} WHERE thread_pk = OLD.thread_pk;
  UPDATE threads SET change_seq = {NEXT_CHANGE} WHERE thread_pk = NEW.thread_pk;
END;
CREATE TRIGGER IF NOT EXISTS threads_change_on_edit
AFTER UPDATE ON messages
WHEN OLD.thread_pk IS NEW.thread_pk AND ({_CONTENT_CHANGED})
BEGIN
  UPDATE threads SET change_seq = {NEXT_CHANGE} WHERE thread_pk = NEW.thread_pk;
END;
"""

_EXPIRY = f"min(coalesce(derived_expires_at_ms, NEW.imported_at * 1000 + {RETENTION_MS}), NEW.imported_at * 1000 + {RETENTION_MS})"

RETENTION_SQL = f"""
CREATE INDEX IF NOT EXISTS thread_expiry ON threads(derived_expires_at_ms);
CREATE TRIGGER IF NOT EXISTS threads_expiry_on_insert
AFTER INSERT ON messages
WHEN NEW.door = 'agent-fetch'
BEGIN
  UPDATE threads SET derived_expires_at_ms = {_EXPIRY} WHERE thread_pk = NEW.thread_pk;
END;
CREATE TRIGGER IF NOT EXISTS threads_expiry_on_change
AFTER UPDATE OF door, thread_pk ON messages
WHEN NEW.door = 'agent-fetch'
BEGIN
  UPDATE threads SET derived_expires_at_ms = {_EXPIRY} WHERE thread_pk = NEW.thread_pk;
END;
"""

DERIVED_TABLES = ("jev_answers", "jev_rerank")

SCHEMA_SQL = _SCHEMA_PREFIX + DOOR_SQL + FORM_SQL + KEY_SQL + CHANGE_SQL + RETENTION_SQL + V2_TABLES_SQL + FTS_SQL + TRIGRAM_SQL + JEV_SQL
