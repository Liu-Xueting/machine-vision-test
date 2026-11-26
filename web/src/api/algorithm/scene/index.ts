import request from '@/utils/request';
import type { AxiosPromise } from 'axios';
import type { LabelAnalysisForm, LabelAnalysisVO, SceneForm, SceneOptionVO, SceneQuery, SceneTrainingForm, SceneVO } from './types';

/** 场景分页列表 */
export const listScene = (query: SceneQuery): AxiosPromise<SceneVO[]> => request({ url: '/algorithm/scene/list', method: 'get', params: query });

/** 场景下拉选项（含类别数与是否已有权重） */
export const listSceneOptions = (): AxiosPromise<SceneOptionVO[]> => request({ url: '/algorithm/scene/options', method: 'get' });

/** 场景详情（含 labels 类别列表） */
export const getScene = (id: number | string): AxiosPromise<SceneVO> => request({ url: `/algorithm/scene/${id}`, method: 'get' });

/** 新增场景（DEFAULT / COPY） */
export const addScene = (data: SceneForm) => request({ url: '/algorithm/scene', method: 'post', data });

/** 修改场景 */
export const updateScene = (data: SceneForm) => request({ url: '/algorithm/scene', method: 'put', data });

/** 删除场景（逗号分隔） */
export const delScene = (ids: Array<number | string>, unbind = false) =>
  request({ url: `/algorithm/scene/${ids.join(',')}`, method: 'delete', params: { unbind: unbind ? 1 : 0 } });

/** 开始/追加训练 */
export const startSceneTraining = (id: number | string, data: SceneTrainingForm) =>
  request({ url: `/algorithm/scene/${id}/train`, method: 'post', data });

/** 暂停训练（落 PAUSED + resume_checkpoint_path） */
export const stopSceneTraining = (id: number | string) => request({ url: `/algorithm/scene/${id}/train/stop`, method: 'post' });

/** 从暂停点继续训练 */
export const resumeSceneTraining = (id: number | string) => request({ url: `/algorithm/scene/${id}/train/resume`, method: 'post' });

/** 全部标签分析配置 */
export const listLabelAnalysis = (): AxiosPromise<LabelAnalysisVO[]> => request({ url: '/algorithm/label-analysis/list', method: 'get' });

/** 批量 upsert 标签分析配置 */
export const batchSaveLabelAnalysis = (list: LabelAnalysisForm[]) => request({ url: '/algorithm/label-analysis/batch', method: 'put', data: list });
