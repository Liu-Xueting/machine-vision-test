import request from '@/utils/request';
import type { AxiosPromise } from 'axios';
import type { VideoSourceForm, VideoSourceQuery, VideoSourceVO, VideoStateVO } from './types';

/** 视频源分页列表 */
export const listVideoSource = (query: VideoSourceQuery): AxiosPromise<VideoSourceVO[]> =>
  request({ url: '/algorithm/video/list', method: 'get', params: query });

/** 视频源下拉选项（仅正常状态） */
export const listVideoSourceOptions = (): AxiosPromise<VideoSourceVO[]> =>
  request({ url: '/algorithm/video/options', method: 'get' });

export const getVideoSource = (id: number | string): AxiosPromise<VideoSourceVO> =>
  request({ url: `/algorithm/video/${id}`, method: 'get' });

export const addVideoSource = (data: VideoSourceForm) => request({ url: '/algorithm/video', method: 'post', data });

export const updateVideoSource = (data: VideoSourceForm) => request({ url: '/algorithm/video', method: 'put', data });

export const delVideoSource = (ids: Array<number | string>) =>
  request({ url: `/algorithm/video/${ids.join(',')}`, method: 'delete' });

/** 启动服务端取流推理（仅 rtsp 视频源） */
export const startVideoDetect = (id: number | string, algorithmIds: Array<number | string>) =>
  request({ url: `/algorithm/video/${id}/start`, method: 'post', data: { algorithmIds } });

export const stopVideoDetect = (id: number | string, reason = '') =>
  request({
    url: `/algorithm/video/${id}/stop`,
    method: 'post',
    // HTTP 头只允许 ISO-8859-1，原因必须用 ASCII 标记（button/unmount/code）
    headers: reason ? { 'X-Stop-Reason': reason.replace(/[^\x20-\x7e]/g, '') } : undefined
  });

/** 轮询取流推理状态（最新画面 + 检测结果） */
export const getVideoState = (id: number | string): AxiosPromise<VideoStateVO> =>
  request({ url: `/algorithm/video/${id}/state`, method: 'get' });
