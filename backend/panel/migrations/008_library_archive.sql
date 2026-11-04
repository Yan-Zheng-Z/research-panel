-- 资料库归档区（计划 2026-11-04-briefing-delete-archive.md，决定 A1）。
-- 通用表：本次只放晨报（kind='briefing'，ref=日期）；第 5 阶段公告、访谈、尽调、
-- 行业分析也放这里。归档内容不得含未核实数字（A3，由写入方保证）。
CREATE TABLE library_archive (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL,
  title TEXT NOT NULL, archived_at TEXT NOT NULL, payload_json TEXT NOT NULL,
  UNIQUE (kind, ref));
