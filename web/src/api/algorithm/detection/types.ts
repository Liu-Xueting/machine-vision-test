export interface DetectionTargetVO {
  labelId?: string | number;
  labelName?: string;
  confidence?: number;
  centerX?: number;
  centerY?: number;
  boxWidth?: number;
  boxHeight?: number;
  modelName?: string;
  classIndex?: number;
  className?: string | null;
}

export interface DetectionRecordVO {
  id: string;
  videoSourceId?: string | null;
  videoName?: string;
  imagePath?: string;
  imageWidth?: number;
  imageHeight?: number;
  targetCount?: number;
  labelNames?: string;
  detectedAt?: string;
  detections?: DetectionTargetVO[];
}

export interface DetectionQuery {
  pageNum: number;
  pageSize: number;
  videoId?: string;
  labelName?: string;
  beginTime?: string;
  endTime?: string;
}
