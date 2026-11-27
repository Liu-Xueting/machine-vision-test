-- 视频管理：视频源（本地摄像头 / RTSP 摄像头）
-- 执行前可先确认表不存在：SHOW TABLES LIKE 'yolo_video_source';

CREATE TABLE IF NOT EXISTS yolo_video_source (
  id bigint NOT NULL COMMENT '主键',
  tenant_id varchar(20) NOT NULL DEFAULT '000000' COMMENT '租户ID',
  name varchar(100) NOT NULL COMMENT '视频源名称',
  source_type varchar(20) NOT NULL COMMENT '取流方式：rtsp=摄像头取流，local=本地摄像头取流',
  main_url varchar(500) NULL COMMENT '主码流 RTSP 地址',
  sub_url varchar(500) NULL COMMENT '子码流 RTSP 地址',
  stream_type varchar(10) NULL COMMENT '实际使用的码流：main=主码流，sub=子码流',
  frame_interval_ms int NOT NULL DEFAULT 600 COMMENT '抽帧间隔（毫秒）',
  status char(1) NOT NULL DEFAULT '0' COMMENT '状态：0 正常 1 停用',
  order_num int NOT NULL DEFAULT 0 COMMENT '显示顺序',
  create_by bigint NULL,
  create_time datetime NULL,
  update_by bigint NULL,
  update_time datetime NULL,
  PRIMARY KEY (id),
  KEY idx_video_source_tenant (tenant_id)
) COMMENT='视频源';
