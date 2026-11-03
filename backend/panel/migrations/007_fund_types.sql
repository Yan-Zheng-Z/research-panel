-- 基金类型（来自代码表 fund_name_em），用于 T+0 / T+1 / 场外确认日标签。
-- 单独建表，不改 universe 的列，旧数据与旧测试不受影响。
CREATE TABLE fund_types (code TEXT PRIMARY KEY, fund_type TEXT);
-- 让代码表在下次刷新时重新下载，以便填上基金类型。
UPDATE source_status SET last_success_at = NULL WHERE source = 'universe';
