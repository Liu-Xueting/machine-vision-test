export interface TargetLabelVO {
  id: number | string;
  name: string;
  /** 英文别名（GSAM 开放词汇提示，选填） */
  promptEn?: string | null;
  value: string;
  color: string;
  groupId?: number | string | null;
  groupName?: string;
  orderNum: number;
}

export interface TargetLabelForm {
  id?: number | string;
  name: string;
  promptEn?: string;
  value: string;
  color: string;
  groupId?: number | string | null;
  orderNum: number;
}

export interface TargetLabelQuery extends PageQuery {
  name?: string;
  groupId?: number | string;
}

export interface TargetLabelGroupVO {
  id: number | string;
  name: string;
  orderNum: number;
  labels: TargetLabelVO[];
  labelIds: Array<number | string>;
}

export interface TargetLabelGroupForm {
  id?: number | string;
  name: string;
  orderNum: number;
  labelIds: Array<number | string>;
}

export interface TargetLabelGroupQuery extends PageQuery {
  name?: string;
}
