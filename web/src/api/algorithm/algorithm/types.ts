export type AlgorithmStrategyType = 'SCORE' | 'DURATION' | 'COUNT' | 'OVERLAP';

/**
 * 算法策略配置（单条）
 */
export interface AlgorithmStrategyConfig {
  /** 策略类型：分数 / 持续时间 / 数量 / 区域重叠 */
  type: AlgorithmStrategyType;
  /** 阈值：分数阈值 / 数量阈值 / 重叠百分比（0~1） */
  threshold?: number;
  /** 持续时间（秒），仅 DURATION 策略使用 */
  durationSeconds?: number;
  /** 输出名称 */
  outputName?: string;
  /** 是否可配置 */
  configurable?: boolean;
}

export interface AlgorithmConfigVO {
  id: number | string;
  /** 算法名称 */
  name: string;
  /** 算法描述 */
  description?: string;
  /** 绑定场景ID */
  sceneId?: number | string;
  /** 绑定场景名称（列表回显） */
  sceneName?: string;
  /** 小模型置信度（0~1） */
  confidence?: number;
  /** 小模型 NMS IOU（0~1） */
  iou?: number;
  /** 小模型推理尺寸 */
  imgsz?: number;
  /** 关联类别（labelId）列表，来自绑定场景已训练类别 */
  labelIds: Array<number | string>;
  /** 关联标签组 id 列表（历史字段，仅兼容保留） */
  labelGroupIds?: Array<number | string>;
  /** 关联标签组名称列表 */
  labelGroupNames?: Array<string>;
  /** 是否全部区域 */
  allRegion: boolean;
  /** 满足条件：ANY 满足其一 / ALL 满足全部 */
  conditionType: 'ANY' | 'ALL';
  /** 策略列表 */
  strategies: AlgorithmStrategyConfig[];
  /** 状态：0 正常 / 1 停用 */
  status: string;
  /** 显示顺序 */
  orderNum: number;
}

export interface AlgorithmConfigForm {
  id?: number | string;
  name: string;
  description?: string;
  /** 绑定场景ID（必填） */
  sceneId?: number | string;
  /** 小模型置信度（0~1） */
  confidence?: number;
  /** 小模型 NMS IOU（0~1） */
  iou?: number;
  /** 小模型推理尺寸 */
  imgsz?: number;
  /** 关联类别（labelId）列表，来自绑定场景已训练类别（必填） */
  labelIds: Array<number | string>;
  /** 关联标签组 id 列表（历史字段，仅兼容保留） */
  labelGroupIds?: Array<number | string>;
  status: string;
  orderNum: number;
}

export interface AlgorithmConfigQuery extends PageQuery {
  name?: string;
  status?: string;
}
