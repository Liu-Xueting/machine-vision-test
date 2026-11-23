/** 场景下的类别（模型下标 -> 平台标签）。 */
export interface SceneLabelVO {
  /** 平台标签ID */
  labelId: number | string;
  /** 标签名称 */
  name: string;
  /** 标签颜色 */
  color?: string;
  /** 模型下标 */
  classIndex?: number;
  /** 检测类型（原算法模型 analysisType 语义） */
  analysisType?: string;
  /** 分数策略阈值 */
  threshold?: number;
}

/** 场景列表/详情（后端 YoloSceneVo）。 */
export interface SceneVO {
  id: number | string;
  name: string;
  description?: string;
  /** 当前 best.pt 路径，未训练时为空 */
  weightsPath?: string;
  /** 场景类别数量 */
  classCount?: number;
  /** 有序类别映射（按模型类别下标顺序） */
  classLabelIds?: Array<number | string>;
  /** 是否已有可用权重（下拉是否可选） */
  hasWeights?: boolean;
  /** 最近一次训练使用的数据集 */
  lastDatasetId?: number | string;
  /** 最近一次训练使用的数据集列表（JSON 数组文本，旧数据可能为空） */
  lastDatasetIds?: string | Array<number | string>;
  /** IDLE/PENDING/RUNNING/PAUSED/SUCCESS/FAILED */
  trainingStatus: string;
  trainingProgress?: number;
  trainingMessage?: string;
  trainingCount?: number;
  resumeCheckpointPath?: string;
  status: string;
  orderNum: number;
  createTime?: string;
  /** 详情接口返回的类别列表 */
  labels?: SceneLabelVO[];
}

/** 场景表单（新增需要 initType，修改可带 status）。 */
export interface SceneForm {
  id?: number | string;
  name: string;
  description?: string;
  /** DEFAULT=从默认模型初始化 / COPY=复制已有场景 */
  initType?: 'DEFAULT' | 'COPY';
  /** COPY 时的来源场景 */
  sourceSceneId?: number | string;
  orderNum: number;
  status?: string;
}

export interface SceneQuery extends PageQuery {
  name?: string;
  status?: string;
}

/** 场景下拉选项（算法配置、摄像头使用）。 */
export interface SceneOptionVO {
  id: number | string;
  name: string;
  classCount: number;
  /** 是否已有训练权重 */
  hasWeights: boolean;
  /** 该场景已训练的类别（算法配置选类别、摄像头类别配色使用） */
  labels?: Array<{ labelId: number | string; name: string; color?: string; classIndex?: number }>;
}

/** 场景训练参数（多数据集，按场景类别顺序对齐）。 */
export interface SceneTrainingForm {
  datasetIds: Array<number | string>;
  labelIds: Array<number | string>;
  /** 训练轮数（epochs）；不传则使用服务端默认值。 */
  epochs?: number;
}

/** 标签分析配置（检测类型 + 阈值）。 */
export interface LabelAnalysisVO {
  id?: number | string;
  labelId: number | string;
  analysisType?: string;
  threshold?: number;
}

export interface LabelAnalysisForm {
  labelId: number | string;
  analysisType?: string;
  threshold?: number;
}
