/**
 * 训练状态统一枚举（英文值与后端一致，中文用于展示）。
 *
 * 历史约定：场景旧数据成功状态为 SUCCESS，模型与当前 Python 训练为 COMPLETED，
 * 两者语义等价，统一显示“训练完成”。页面展示一律走 trainingStatusLabel，
 * 禁止直接把后端的英文状态拼到界面上。
 */
export enum TrainingStatus {
  /** 未训练（场景） */
  IDLE = 'IDLE',
  /** 未训练（模型） */
  NOT_TRAINED = 'NOT_TRAINED',
  /** 排队中 */
  PENDING = 'PENDING',
  /** 训练中 */
  RUNNING = 'RUNNING',
  /** 已暂停 */
  PAUSED = 'PAUSED',
  /** 训练完成（场景历史值） */
  SUCCESS = 'SUCCESS',
  /** 训练完成（模型/当前值） */
  COMPLETED = 'COMPLETED',
  /** 训练失败 */
  FAILED = 'FAILED'
}

/** 英文状态 -> 中文名称（含历史别名，二者都映射到“训练完成”）。 */
export const TRAINING_STATUS_LABELS: Record<string, string> = {
  [TrainingStatus.IDLE]: '未训练',
  [TrainingStatus.NOT_TRAINED]: '未训练',
  [TrainingStatus.PENDING]: '排队中',
  [TrainingStatus.RUNNING]: '训练中',
  [TrainingStatus.PAUSED]: '已暂停',
  [TrainingStatus.SUCCESS]: '训练完成',
  [TrainingStatus.COMPLETED]: '训练完成',
  [TrainingStatus.FAILED]: '训练失败'
};

/** 英文状态 -> el-tag 类型。 */
export const TRAINING_STATUS_TAG_TYPES: Record<string, 'info' | 'warning' | 'primary' | 'success' | 'danger'> = {
  [TrainingStatus.IDLE]: 'info',
  [TrainingStatus.NOT_TRAINED]: 'info',
  [TrainingStatus.PENDING]: 'warning',
  [TrainingStatus.RUNNING]: 'primary',
  [TrainingStatus.PAUSED]: 'warning',
  [TrainingStatus.SUCCESS]: 'success',
  [TrainingStatus.COMPLETED]: 'success',
  [TrainingStatus.FAILED]: 'danger'
};

/** 取中文名称；未知状态统一显示“未知状态”，绝不回显英文。 */
export function trainingStatusLabel(status?: string | null): string {
  if (!status) return TRAINING_STATUS_LABELS[TrainingStatus.IDLE];
  return TRAINING_STATUS_LABELS[status] ?? '未知状态';
}

/** 取 el-tag 类型；未知状态给 info。 */
export function trainingStatusTagType(status?: string | null): 'info' | 'warning' | 'primary' | 'success' | 'danger' {
  if (!status) return 'info';
  return TRAINING_STATUS_TAG_TYPES[status] ?? 'info';
}

/** 是否训练成功（兼容 SUCCESS / COMPLETED）。 */
export function isTrainingSuccess(status?: string | null): boolean {
  return status === TrainingStatus.SUCCESS || status === TrainingStatus.COMPLETED;
}

/** 是否正在训练（排队/运行）。 */
export function isTrainingActive(status?: string | null): boolean {
  return status === TrainingStatus.PENDING || status === TrainingStatus.RUNNING;
}

/** 是否可发起（重新）训练。 */
export function canStartTraining(status?: string | null): boolean {
  return (
    status === TrainingStatus.IDLE ||
    status === TrainingStatus.NOT_TRAINED ||
    status === TrainingStatus.SUCCESS ||
    status === TrainingStatus.COMPLETED ||
    status === TrainingStatus.FAILED
  );
}
