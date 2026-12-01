import request from '@/utils/request';
import type { AxiosPromise } from 'axios';
import type { DetectionQuery, DetectionRecordVO } from './types';

/** 检测历史分页列表 */
export const listDetectionRecord = (query: DetectionQuery): AxiosPromise<DetectionRecordVO[]> =>
  request({ url: '/algorithm/detection/list', method: 'get', params: query });

/** 单条记录（含目标明细） */
export const getDetectionRecord = (id: number | string): AxiosPromise<DetectionRecordVO> =>
  request({ url: `/algorithm/detection/${id}`, method: 'get' });

export const delDetectionRecord = (ids: Array<number | string>) =>
  request({ url: `/algorithm/detection/${ids.join(',')}`, method: 'delete' });

/** 把检测记录导入数据集（检测框自动转标注） */
export const importDetectionToDataset = (data: {
  ids: Array<number | string>;
  datasetId?: number | string;
  datasetName?: string;
}) => request({ url: '/algorithm/detection/import-dataset', method: 'post', data });
