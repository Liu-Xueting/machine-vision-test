import type { YoloModelDetectionVO } from '@/api/algorithm/model/types';

/** 取流方式：rtsp=摄像头取流（服务端拉流），local=本地摄像头取流（首页浏览器取流） */
export type VideoSourceType = 'rtsp' | 'local';
/** 实际使用的码流：main=主码流，sub=子码流 */
export type VideoStreamType = 'main' | 'sub';

export interface VideoSourceVO {
  id: string;
  name: string;
  sourceType: VideoSourceType;
  mainUrl?: string | null;
  subUrl?: string | null;
  streamType?: VideoStreamType | null;
  frameIntervalMs: number;
  status: string;
  orderNum: number;
  createTime?: string;
}

export interface VideoSourceForm {
  id?: string;
  name: string;
  sourceType: VideoSourceType;
  mainUrl?: string;
  subUrl?: string;
  streamType?: VideoStreamType;
  frameIntervalMs: number;
  status?: string;
  orderNum?: number;
}

export interface VideoSourceQuery {
  pageNum: number;
  pageSize: number;
  name?: string;
  status?: string;
}

/** 首页轮询到的服务端取流推理状态 */
export interface VideoStateVO {
  running: boolean;
  error: string | null;
  detections: YoloModelDetectionVO[];
  frameWidth: number;
  frameHeight: number;
  updatedAt: string | null;
  inferCount: number;
  /** 服务端 HLS 是否已可播放 */
  hlsReady?: boolean;
  /** HLS 出错原因（如未安装 ffmpeg） */
  hlsError?: string | null;
  /** 实际使用的视频编码器 */
  hlsEncoder?: string;
}
