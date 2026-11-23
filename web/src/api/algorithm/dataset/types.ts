import type { TargetLabelVO } from '@/api/algorithm/label/types';

export interface YoloDatasetVO {
  id: number | string;
  name: string;
  description?: string;
  dataType: 'small' | 'large';
  imageCount: number;
  orderNum: number;
  labelIds: Array<number | string>;
  labels: TargetLabelVO[];
  createTime?: string;
}

export interface YoloDatasetForm {
  id?: number | string;
  name: string;
  description?: string;
  dataType: 'small' | 'large';
  orderNum: number;
  labelIds: Array<number | string>;
}

export interface YoloDatasetQuery extends PageQuery {
  name?: string;
  dataType?: string;
  labelId?: number | string;
}

export interface YoloDatasetImageVO {
  imagePath: string;
  name: string;
}

export interface YoloDatasetAnnotationPointVO {
  x: number;
  y: number;
}

export interface YoloDatasetAnnotationVO {
  id?: number | string;
  labelId: number | string;
  centerX: number;
  centerY: number;
  boxWidth: number;
  boxHeight: number;
  /** 归一化边缘点（0-1），AI 分割预标注结果；无边缘点时缺省 */
  points?: YoloDatasetAnnotationPointVO[];
}

export interface YoloDatasetAnnotationForm {
  datasetId: number | string;
  imagePath: string;
  boxes: YoloDatasetAnnotationVO[];
}

/** 重复检测结果中的一张待删图片 */
export interface DatasetDedupItemVO {
  /** 新 ZIP 内相对路径（要排除的 entry 名） */
  path: string;
  /** 与哪张图重复 */
  matchedWith: string;
  /** 匹配类别：exact / near_duplicate 等 */
  matchType: string;
  /** 距离值（精确匹配为 0） */
  distance: number | null;
  /** 该图片（新 ZIP 内）缩略图 data URL */
  thumb?: string;
  /** 匹配说明 */
  reason: string;
}

/** 一组重复图片 */
export interface DatasetDedupGroupVO {
  groupId: string;
  /** old_dataset（与已有数据集重复）/ within_upload（压缩包内部重复） */
  matchType: string;
  /** 建议保留的图片相对路径 */
  keeperPath: string;
  /** old（旧数据集图片）/ new（新 ZIP 内图片） */
  keeperSource: string;
  /** keeper 缩略图 data URL（仅 keeper 为新图时有值） */
  keeperThumb?: string;
  reason: string;
  duplicates: DatasetDedupItemVO[];
}

/** 一张低质量图片 */
export interface DatasetQualityImageVO {
  path: string;
  /** BRISQUE 分数（越高越差） */
  score: number;
  /** 缩略图 data URL */
  thumb?: string;
}

/** 导入前图片质量检测结果 */
export interface DatasetQualityVO {
  success: boolean;
  message?: string;
  totalScanned: number;
  threshold: number;
  lowCount: number;
  lowQualityPaths: string[];
  images: DatasetQualityImageVO[];
  failures?: Array<{ path: string; message: string }>;
  elapsedMs: number;
}

/** 导入前重复图片检测结果 */
export interface DatasetDedupVO {
  success: boolean;
  message?: string;
  totalNew: number;
  totalOld: number;
  duplicateCount: number;
  groups: DatasetDedupGroupVO[];
  discardPaths: string[];
  hashType: string;
  threshold: number;
  indexType: string;
  elapsedMs: number;
}

/** GSAM 整包批量预标注结果摘要 */
export interface GsamBatchPreannotationVO {
  /** 数据集 ZIP 内图片总数 */
  total: number;
  /** 成功处理的图片数（含未检测到目标的图片） */
  processed: number;
  /** 跳过的图片数（已有标注且未开启覆盖） */
  skipped: number;
  /** 处理失败的图片数 */
  failed: number;
  /** 新增的标注目标总数 */
  objects: number;
  /** 新增标注中含边缘轮廓点的数量 */
  edgeObjects: number;
  /** 实际发送的英文文本提示 */
  prompt: string;
  /** Python 服务实际使用的推理设备 */
  device: string;
  /** Python 服务侧耗时（毫秒） */
  elapsedMs: number;
  /** 失败明细（path：原因），最多 20 条 */
  failures?: string[];
}
