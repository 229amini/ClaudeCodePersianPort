CREATE TABLE IF NOT EXISTS pings (
  day  TEXT NOT NULL,
  id   TEXT NOT NULL,
  ed   TEXT NOT NULL,
  v    TEXT NOT NULL,
  os   TEXT NOT NULL,
  mode TEXT NOT NULL,
  PRIMARY KEY (day, id, ed)
);
CREATE TABLE IF NOT EXISTS installs (
  id        TEXT PRIMARY KEY,
  first_day TEXT NOT NULL,
  last_day  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pings_day ON pings (day);
