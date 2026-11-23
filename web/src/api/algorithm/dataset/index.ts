import request from '@/utils/request';
import type { AxiosPromise } from 'axios';
import type {
  DatasetDedupVO,
  DatasetQualityVO,
  GsamBatchPreannotationVO,
  YoloDatasetAnnotationForm,
  YoloDatasetAnnotationVO,
  YoloDatasetForm,
  YoloDatasetImageVO,
  YoloDatasetQuery,
  YoloDatasetVO
} from './types';

export const listYoloDatasets = (query: YoloDatasetQuery): AxiosPromise<YoloDatasetVO[]> =>
  request({ url: '/algorithm/dataset/list', method: 'get', params: query });

export const listYoloDatasetOptions = (): AxiosPromise<YoloDatasetVO[]> => request({ url: '/algorithm/dataset/options', method: 'get' });

export const listYoloDatasetImages = (id: number | string, query: PageQuery): AxiosPromise<YoloDatasetImageVO[]> =>
  request({ url: `/algorithm/dataset/${id}/images`, method: 'get', params: query });

export const getYoloDatasetImage = (id: number | string, imagePath: string): Promise<Blob> =>
  request<Blob, Blob>({ url: `/algorithm/dataset/${id}/image`, method: 'get', params: { path: imagePath }, responseType: 'blob' });

/** 删除数据集中的图片（单张或批量）：从 ZIP 移除并删除其标注。 */
export const deleteYoloDatasetImages = (id: number | string, imagePaths: Array<string>) => {
  const query = imagePaths.map((path) => `imagePaths=${encodeURIComponent(path)}`).join('&');
  return request({ url: `/algorithm/dataset/${id}/images?${query}`, method: 'delete' });
};

export const getYoloDatasetAnnotations = (id: number | string, imagePath: string): AxiosPromise<YoloDatasetAnnotationVO[]> =>
  request({ url: `/algorithm/dataset/${id}/annotations`, method: 'get', params: { imagePath } });

export const gsamPreannotateYoloDatasetImage = (
  id: number | string,
  imagePath: string,
  labelId: number | string,
  params?: { textPrompt?: string; boxThreshold?: number; textThreshold?: number; maxPoints?: number }
): AxiosPromise<YoloDatasetAnnotationVO[]> =>
  request({ url: `/algorithm/dataset/${id}/gsam-pre-annotations`, method: 'post', params: { imagePath, labelId, ...params } });

/**
 * GSAM 整包批量预标注：数据集 ZIP 整体交给 Python 服务逐图处理并直接入库。
 * 默认跳过已有标注的图片；timeout:0 关闭前端超时（服务端按 batch-timeout-seconds 控制）。
 */
export const gsamPreannotateYoloDatasetBatch = (
  id: number | string,
  params: { labelId: number | string; textPrompt?: string; boxThreshold?: number; textThreshold?: number; maxPoints?: number; overwrite?: boolean }
): AxiosPromise<GsamBatchPreannotationVO> =>
  request({ url: `/algorithm/dataset/${id}/gsam-pre-annotations/batch`, method: 'post', params, timeout: 0 });

export const saveYoloDatasetAnnotations = (id: number | string, data: YoloDatasetAnnotationForm) =>
  request({ url: `/algorithm/dataset/${id}/annotations`, method: 'put', data });

export const getYoloDataset = (id: number | string): AxiosPromise<YoloDatasetVO> => request({ url: `/algorithm/dataset/${id}`, method: 'get' });

export const addYoloDataset = (data: YoloDatasetForm) => request({ url: '/algorithm/dataset', method: 'post', data });

export const updateYoloDataset = (data: YoloDatasetForm) => request({ url: '/algorithm/dataset', method: 'put', data });

export const replaceYoloDatasetLabels = (id: number | string, labelIds: Array<number | string>) =>
  request({ url: `/algorithm/dataset/${id}/labels`, method: 'put', data: labelIds });

export const deleteYoloDatasets = (ids: Array<number | string>) => request({ url: `/algorithm/dataset/${ids.join(',')}`, method: 'delete' });

/** 导入前重复图片检测：去重较慢，关闭前端超时由服务端控制。 */
export const detectDatasetDuplicates = (data: FormData): AxiosPromise<DatasetDedupVO> =>
  request({ url: '/algorithm/dataset/import/detect-duplicates', method: 'post', data, timeout: 0, headers: { repeatSubmit: false } });

/** 图片质量筛选：BRISQUE 分数超阈值的低质量图片，供确认后剔除。 */
export const detectDatasetLowQuality = (data: FormData): AxiosPromise<DatasetQualityVO> =>
  request({ url: '/algorithm/dataset/import/detect-low-quality', method: 'post', data, timeout: 0, headers: { repeatSubmit: false } });

export const importYoloDataset = (data: FormData) =>
  request({ url: '/algorithm/dataset/import', method: 'post', data, headers: { repeatSubmit: false } });
