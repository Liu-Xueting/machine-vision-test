-- 类别配置（检测类型 / 识别阈值）改为按场景隔离
--
-- 执行前检查索引（注意：KEY_NAME = PRIMARY 是主键 id，不能删除，也不是要找的唯一索引）：
--   SELECT INDEX_NAME, NON_UNIQUE, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS COLUMNS
--   FROM information_schema.STATISTICS
--   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'yolo_label_analysis_config'
--   GROUP BY INDEX_NAME, NON_UNIQUE;
-- 目标是 NON_UNIQUE = 0 且 COLUMNS = 'label_id' 的那一行（文档中名为 uk_label）。
-- 若其名称不是 uk_label，把下面 DROP INDEX 后面的名字换成查询结果中的 INDEX_NAME。
-- 不要删除 PRIMARY。

ALTER TABLE yolo_label_analysis_config
  ADD COLUMN scene_id bigint NULL COMMENT '所属场景ID' AFTER label_id,
  DROP INDEX uk_label,
  ADD UNIQUE KEY uk_scene_label (scene_id, label_id);

-- 旧的全局记录 scene_id 为 NULL，代码不再读取，场景需要在「类别配置」中重新设置阈值。
-- 确认不需要回滚后可清理：
-- DELETE FROM yolo_label_analysis_config WHERE scene_id IS NULL;
