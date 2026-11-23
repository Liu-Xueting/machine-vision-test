import request from '@/utils/request';
import type { AxiosPromise } from 'axios';
import type { YoloDatasetVO } from '@/api/algorithm/dataset/types';
import type {
  YoloAlgorithmModelForm,
  YoloAlgorithmModelQuery,
  YoloAlgorithmModelVO,
  YoloAlgorithmTrainingForm,
  YoloModelDetectionVO
} from './types';

export const listYoloAlgorithmModels = (query: YoloAlgorithmModelQuery): AxiosPromise<YoloAlgorithmModelVO[]> =>
  request({ url: '/algorithm/model/list', method: 'get', params: query });

export const listYoloAlgorithmModelOptions = (): AxiosPromise<YoloAlgorithmModelVO[]> => request({ url: '/algorithm/model/options', method: 'get' });

export const getYoloAlgorithmModel = (id: number | string): AxiosPromise<YoloAlgorithmModelVO> =>
  request({ url: `/algorithm/model/${id}`, method: 'get' });

export const addYoloAlgorithmModel = (data: YoloAlgorithmModelForm) => request({ url: '/algorithm/model', method: 'post', data });

export const updateYoloAlgorithmModel = (data: YoloAlgorithmModelForm) => request({ url: '/algorithm/model', method: 'put', data });

export const deleteYoloAlgorithmModels = (ids: Array<number | string>) => request({ url: `/algorithm/model/${ids.join(',')}`, method: 'delete' });

export const startYoloAlgorithmTraining = (id: number | string, data?: YoloAlgorithmTrainingForm) =>
  request({ url: `/algorithm/model/${id}/train`, method: 'post', data });

export const stopYoloAlgorithmTraining = (id: number | string) => request({ url: `/algorithm/model/${id}/train/stop`, method: 'post' });

export const resumeYoloAlgorithmTraining = (id: number | string) => request({ url: `/algorithm/model/${id}/train/resume`, method: 'post' });

export const listYoloTrainingDatasetOptions = (): AxiosPromise<YoloDatasetVO[]> => request({ url: '/algorithm/dataset/options', method: 'get' });

/**
 * 单帧图片推理（multipart/form-data，字段名 file）。
 * 摄像头模拟页面把每帧画面转成 JPEG Blob 后调用该接口。
 * timeout: 0 关闭前端超时，由后端 algorithm.inference.timeout-seconds 控制；
 * repeatSubmit: false 避免连续帧被前端的重复提交拦截。
 */
export const inferYoloAlgorithmFrame = (
  file: Blob,
  filename = 'frame.jpg',
  algorithmIds?: Array<number | string>
): AxiosPromise<YoloModelDetectionVO[]> => {
  const data = new FormData();
  data.append('file', file, filename);
  if (algorithmIds?.length) {
    data.append('algorithmIds', algorithmIds.join(','));
  }
  return request({ url: '/algorithm/model/inference', method: 'post', data, timeout: 0, headers: { repeatSubmit: false } });
};
