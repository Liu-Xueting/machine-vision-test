import request from '@/utils/request';
import { AxiosPromise } from 'axios';
import { TargetLabelForm, TargetLabelGroupForm, TargetLabelGroupQuery, TargetLabelGroupVO, TargetLabelQuery, TargetLabelVO } from './types';

export const listTargetLabels = (query: TargetLabelQuery): AxiosPromise<TargetLabelVO[]> =>
  request({ url: '/algorithm/label/list', method: 'get', params: query });

export const listTargetLabelOptions = (): AxiosPromise<TargetLabelVO[]> => request({ url: '/algorithm/label/options', method: 'get' });

export const getTargetLabel = (id: number | string): AxiosPromise<TargetLabelVO> => request({ url: `/algorithm/label/${id}`, method: 'get' });

export const addTargetLabel = (data: TargetLabelForm) => request({ url: '/algorithm/label', method: 'post', data });

export const updateTargetLabel = (data: TargetLabelForm) => request({ url: '/algorithm/label', method: 'put', data });

export const deleteTargetLabels = (ids: Array<number | string>) => request({ url: `/algorithm/label/${ids.join(',')}`, method: 'delete' });

export const listTargetLabelGroups = (query: TargetLabelGroupQuery): AxiosPromise<TargetLabelGroupVO[]> =>
  request({ url: '/algorithm/group/list', method: 'get', params: query });

export const listTargetLabelGroupOptions = (): AxiosPromise<TargetLabelGroupVO[]> => request({ url: '/algorithm/group/options', method: 'get' });

export const getTargetLabelGroup = (id: number | string): AxiosPromise<TargetLabelGroupVO> =>
  request({ url: `/algorithm/group/${id}`, method: 'get' });

export const addTargetLabelGroup = (data: TargetLabelGroupForm) => request({ url: '/algorithm/group', method: 'post', data });

export const updateTargetLabelGroup = (data: TargetLabelGroupForm) => request({ url: '/algorithm/group', method: 'put', data });

export const deleteTargetLabelGroups = (ids: Array<number | string>) => request({ url: `/algorithm/group/${ids.join(',')}`, method: 'delete' });
