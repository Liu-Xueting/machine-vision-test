-- 检测历史：保存命中目标时的画面与目标信息
CREATE TABLE IF NOT EXISTS yolo_detection_record (
  id bigint NOT NULL COMMENT '主键',
  tenant_id varchar(20) NOT NULL DEFAULT '000000' COMMENT '租户ID',
  video_source_id bigint NULL COMMENT '视频源ID',
  video_name varchar(100) NULL COMMENT '视频源名称（快照）',
  image_path varchar(500) NOT NULL COMMENT '图片相对路径',
  image_width int NOT NULL DEFAULT 0,
  image_height int NOT NULL DEFAULT 0,
  target_count int NOT NULL DEFAULT 0 COMMENT '目标数量',
  label_names varchar(500) NULL COMMENT '涉及类别名称，逗号分隔',
  detections longtext NULL COMMENT '检测结果 JSON',
  algo_ids varchar(500) NULL COMMENT '推理使用的算法ID，逗号分隔',
  detected_at datetime NOT NULL COMMENT '检测时间',
  create_time datetime NULL,
  PRIMARY KEY (id),
  KEY idx_detection_time (tenant_id, detected_at),
  KEY idx_detection_video (video_source_id)
) COMMENT='检测历史记录';
