export interface YoloAlgorithmModelVO {
  id: number | string;
  name: string;
  description?: string;
  datasetId?: number | string;
  datasetName?: string;
  orderNum: number;
  status: string;
  trainingStatus: string;
  trainingCount: number;
  trainingProgress: number;
  trainingMessage?: string;
  trainingStartedAt?: string;
  trainingFinishedAt?: string;
  /** 训练产出的权重路径（相对模型存储根目录，如 "5/best.pt"），未训练完成时为空。 */
  weightsPath?: string;
  /** 暂停断点 checkpoint 路径（相对模型存储根目录），仅 PAUSED 状态有值。 */
  resumeCheckpointPath?: string;
}

export interface YoloAlgorithmModelForm {
  id?: number | string;
  name: string;
  description?: string;
  datasetId?: number | string;
  orderNum: number;
  status?: string;
}

export interface YoloAlgorithmModelQuery extends PageQuery {
  name?: string;
  datasetId?: number | string;
  status?: string;
  trainingStatus?: string;
}

/**
 * 训练参数（后端 YoloTrainingBo）；未传字段使用服务端 algorithm.training.* 默认值。
 */
export interface YoloAlgorithmTrainingForm {
  /** 本次训练使用的数据集；为空时沿用模型已绑定的数据集。 */
  datasetId?: number | string;
  /** 留空表示自动：已有历史 best.pt 时沿用该权重做全量训练。 */
  baseWeights?: string;
  epochs?: number;
  imgsz?: number;
  /** 冻结前 N 层，默认 10。 */
  freeze?: number;
  /** 初始学习率，默认 0.001。 */
  lr0?: number;
  /** 训练设备：cpu 或 GPU 序号。 */
  device?: string;
  exportOnnx?: boolean;
}

/**
 * 推理检测结果（后端 YoloModelDetectionVo）
 * 坐标为归一化值（0~1），以检测框中心点 + 宽高表示。
 */
export interface YoloModelDetectionVO {
  modelId: number | string;
  modelName?: string;
  labelId: number | string;
  labelName?: string;
  centerX: number;
  centerY: number;
  boxWidth: number;
  boxHeight: number;
  confidence: number;
}
