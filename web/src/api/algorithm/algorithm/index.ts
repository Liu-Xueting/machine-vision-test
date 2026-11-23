import request from '@/utils/request';
import type { AxiosPromise } from 'axios';
import type { AlgorithmConfigForm, AlgorithmConfigQuery, AlgorithmConfigVO } from './types';

export const listAlgorithmConfigs = (query: AlgorithmConfigQuery): AxiosPromise<AlgorithmConfigVO[]> =>
  request({ url: '/algorithm/config/list', method: 'get', params: query });

export const listAlgorithmConfigOptions = (): AxiosPromise<AlgorithmConfigVO[]> => request({ url: '/algorithm/config/options', method: 'get' });

export const getAlgorithmConfig = (id: number | string): AxiosPromise<AlgorithmConfigVO> =>
  request({ url: `/algorithm/config/${id}`, method: 'get' });

export const addAlgorithmConfig = (data: AlgorithmConfigForm) => request({ url: '/algorithm/config', method: 'post', data });

export const updateAlgorithmConfig = (data: AlgorithmConfigForm) => request({ url: '/algorithm/config', method: 'put', data });

export const deleteAlgorithmConfigs = (ids: Array<number | string>) => request({ url: `/algorithm/config/${ids.join(',')}`, method: 'delete' });
