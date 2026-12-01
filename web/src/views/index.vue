<template>
  <div class="camera-page">
    <el-card shadow="never" class="camera-card">
      <template #header>
        <div class="card-header">
          <div class="card-title">
            <span>模拟摄像头实时检测</span>
            <el-tag size="small" type="info" effect="plain">浏览器画面 → 后端 YOLO 推理</el-tag>
          </div>
          <div class="header-status">
            <el-tag v-if="detectionBusy" size="small" type="warning">推理中…</el-tag>
            <el-tag v-if="cameraActive" size="small" type="success" effect="dark">摄像头运行中</el-tag>
            <el-tag v-else size="small" type="info">摄像头未开启</el-tag>
          </div>
        </div>
      </template>

      <el-alert
        v-if="!canInfer"
        class="page-alert"
        type="error"
        show-icon
        :closable="false"
        title="当前账号没有推理权限（algorithm:model:infer）"
        description="请联系管理员分配权限后再使用实时检测。"
      />
      <el-alert
        v-if="algorithmOptions.length > 0 && inferableAlgorithmOptions.length === 0"
        class="page-alert"
        type="warning"
        show-icon
        :closable="false"
        title="没有已绑定场景的算法配置"
        description="算法必须先绑定场景才能推理，未绑定的配置不会出现在「绑定算法」下拉里。请到 算法配置 页面为算法选择场景后再回来。"
      />
      <el-alert
        v-if="!boundAlgorithmIds.length && inferableAlgorithmOptions.length > 0"
        class="page-alert"
        type="warning"
        show-icon
        :closable="false"
        title="请先在「绑定算法」中选择至少一个算法"
        description="未选择算法时不会提交推理请求（推理至少需要一个算法），摄像头画面会保持运行。"
      />
      <el-alert
        v-if="sceneConflict"
        class="page-alert"
        type="error"
        show-icon
        :closable="false"
        title="所选算法绑定了不同场景，一次只能推理一个场景"
        description="请只保留同一场景下的算法后再进行推理。"
      />
      <el-alert
        v-if="labelFilterWarning"
        class="page-alert"
        type="warning"
        show-icon
        :closable="false"
        title="无法解析所选算法的类别，已展示后端返回的全部检测结果"
        description="所选算法未配置类别（labelIds）或类别已失效，结果过滤以服务端返回为准。"
      />

      <div class="camera-layout">
        <section class="preview-panel">
          <div class="camera-stage" :class="{ 'is-active': cameraActive }">
            <video v-show="!isRtspSource" ref="videoRef" class="camera-video" autoplay muted playsinline @loadedmetadata="handleVideoMeta" />
            <!-- 摄像头取流：图片流常驻打底，HLS 播放器叠加在上层；切换时不再改变布局，避免闪烁 -->
            <template v-if="isRtspSource">
              <img
                v-if="cameraActive"
                ref="imageRef"
                class="camera-video"
                :src="streamUrl"
                alt="实时视频"
                @load="drawOverlay"
                @error="handleStreamError"
              />
              <video
                v-show="cameraActive && useHls && !hlsFailed"
                ref="rtspVideoRef"
                class="camera-video camera-video-overlay"
                autoplay
                muted
                playsinline
              />
            </template>
            <!-- 检测框由 canvas 叠加在实时画面上，结果随推理更新 -->
            <canvas ref="overlayRef" class="camera-overlay" />
            <div v-if="!cameraActive" class="camera-placeholder">
              <svg-icon icon-class="monitor" class="placeholder-icon" />
              <p class="placeholder-title">摄像头未开启</p>
              <p class="placeholder-tip">选择视频源后开始取流。摄像头取流由服务端拉流并按抽帧间隔推理；本地摄像头由浏览器采集并逐帧提交推理。</p>
            </div>
          </div>

          <div class="control-bar">
            <div class="control-item">
              <span class="control-label">视频源</span>
              <el-select v-model="selectedVideoId" size="small" class="video-select" placeholder="请选择视频源" :disabled="cameraActive" @change="handleVideoSourceChange">
                <el-option v-for="item in videoSourceOptions" :key="String(item.id)" :label="`${item.name}（${streamLabel(item)}）`" :value="item.id" />
              </el-select>
              <span v-if="!videoSourceOptions.length" class="muted bind-empty-hint">暂无视频源，请先在「视频管理」中添加</span>
            </div>
            <el-button
              v-if="!cameraActive"
              type="primary"
              icon="VideoCamera"
              :loading="cameraStarting"
              :disabled="!canInfer || !selectedVideo"
              @click="startSelectedSource"
            >
              {{ isRtspSource ? '开始取流' : '开启摄像头' }}
            </el-button>
            <el-button v-else type="danger" icon="SwitchButton" @click="handleStopButton">{{ isRtspSource ? '停止取流' : '关闭摄像头' }}</el-button>
            <el-button v-if="!isRtspSource" icon="Camera" :disabled="!cameraActive || detectionBusy" @click="captureAndInfer(true)">单帧检测</el-button>
            <div v-if="!isRtspSource" class="control-item">
              <span class="control-label">自动检测</span>
              <el-switch v-model="autoDetect" :disabled="!cameraActive" @change="restartDetectLoop" />
            </div>
            <div class="control-item">
              <span class="control-label">抽帧间隔</span>
              <span class="interval-text">{{ selectedVideo ? `${frameIntervalMs} 毫秒` : '—' }}</span>
              <span class="muted bind-empty-hint">（在「视频管理」中配置）</span>
            </div>
            <div class="control-item algorithm-bind-item">
              <span class="control-label">绑定算法</span>
              <el-select
                v-model="boundAlgorithmIds"
                multiple
                filterable
                clearable
                collapse-tags
                collapse-tags-tooltip
                placeholder="选择算法进行过滤"
                size="small"
                class="algorithm-select"
              >
                <el-option v-for="alg in inferableAlgorithmOptions" :key="String(alg.id)" :label="alg.name" :value="alg.id" />
              </el-select>
              <span v-if="!inferableAlgorithmOptions.length" class="muted bind-empty-hint">暂无可选算法，请先在「算法配置」中绑定场景</span>
            </div>
          </div>

          <el-alert v-if="cameraError" class="camera-error" type="error" show-icon :closable="false" :title="cameraError" />
          <p class="camera-hint">
            采集分辨率：{{ frameSize || '—' }}<span v-if="lowResolution">（当前码流分辨率较低，建议在「视频管理」改用主码流）</span>
            · 提交尺寸上限宽 {{ maxCaptureWidth }}px · 抽帧间隔 {{ frameIntervalMs }}ms（约
            {{ estimatedFps }} fps）· 检测框坐标为归一化结果，按画面比例绘制
          </p>
          <p v-if="isRtspSource && cameraActive" class="camera-hint stream-status">
            画面：{{ useHls ? 'HLS 播放中' : hlsFailed ? '图片流（HLS 不可用）' : 'HLS 连接中…' }}
            <span v-if="hlsHint">· {{ hlsHint }}</span>
            <span v-else-if="!frameSize">· 正在等待服务端画面…</span>
            <span v-if="hlsEncoder">· 编码 {{ hlsEncoder }}</span>
          </p>
        </section>

        <aside class="side-panel">
          <el-card shadow="never" class="side-card">
            <template #header>
              <div class="side-title"><span>本次会话统计</span></div>
            </template>
            <div class="stats-grid">
              <div class="stat-item">
                <span class="stat-value">{{ stats.frames }}</span>
                <span class="stat-label">已提交帧</span>
              </div>
              <div class="stat-item">
                <span class="stat-value">{{ stats.succeeded }}</span>
                <span class="stat-label">成功</span>
              </div>
              <div class="stat-item">
                <span class="stat-value danger">{{ stats.failed }}</span>
                <span class="stat-label">失败</span>
              </div>
              <div class="stat-item">
                <span class="stat-value">{{ stats.lastLatency }}<em>ms</em></span>
                <span class="stat-label">最近耗时</span>
              </div>
              <div class="stat-item">
                <span class="stat-value">{{ stats.avgLatency }}<em>ms</em></span>
                <span class="stat-label">平均耗时</span>
              </div>
              <div class="stat-item">
                <span class="stat-value">{{ stats.fps }}<em>fps</em></span>
                <span class="stat-label">提交频率</span>
              </div>
            </div>
            <p class="stats-footnote">最近一次成功推理：{{ stats.lastSuccessAt || '—' }}</p>
          </el-card>

          <el-card shadow="never" class="side-card detections-card">
            <template #header>
              <div class="side-title">
                <span>实时检测结果</span>
                <el-tag size="small" type="success" effect="plain">{{ visibleDetections.length }} 个目标</el-tag>
              </div>
            </template>
            <el-table :data="visibleDetections" size="small" height="260" empty-text="暂无检测结果">
              <el-table-column label="类别" min-width="96">
                <template #default="{ row }">
                  <span class="label-cell">
                    <i class="label-dot" :style="{ backgroundColor: labelColor(row.labelId) }" />
                    {{ row.labelName || `label_${row.labelId}` }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="场景" prop="modelName" min-width="90" show-overflow-tooltip />
              <el-table-column label="置信度" width="86" align="center">
                <template #default="{ row }">
                  <el-tag size="small" :type="confidenceTagType(row.confidence)">{{ Math.round(row.confidence * 100) }}%</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="归一化框 (cx, cy, w, h)" min-width="170">
                <template #default="{ row }">
                  <span class="box-cell">
                    {{ row.centerX.toFixed(3) }}, {{ row.centerY.toFixed(3) }}, {{ row.boxWidth.toFixed(3) }}, {{ row.boxHeight.toFixed(3) }}
                  </span>
                </template>
              </el-table-column>
            </el-table>
          </el-card>
        </aside>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts" name="AlgorithmCamera">
import { computed, getCurrentInstance, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import type { ComponentInternalInstance } from 'vue';
import { inferYoloAlgorithmFrame } from '@/api/algorithm/model';
import type { YoloModelDetectionVO } from '@/api/algorithm/model/types';
import { listSceneOptions } from '@/api/algorithm/scene';
import { listAlgorithmConfigOptions } from '@/api/algorithm/algorithm';
import type { AlgorithmConfigVO } from '@/api/algorithm/algorithm/types';
import { getVideoState, listVideoSourceOptions, startVideoDetect, stopVideoDetect } from '@/api/algorithm/video';
import { getToken } from '@/utils/auth';
import Hls from 'hls.js';
import type { VideoSourceVO } from '@/api/algorithm/video/types';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;

/** 采集帧的最大宽度（像素），过大只会增加上传耗时 */
const maxCaptureWidth = 640;
const FALLBACK_COLORS = ['#409eff', '#67c23a', '#e6a23c', '#f56c6c', '#9254de', '#13c2c2', '#fa8c16'];

/** ======================== 视频源（取流方式与抽帧间隔在「视频管理」中配置） ======================== */
const DEFAULT_FRAME_INTERVAL_MS = 600;
const STATE_POLL_MS = 300;
const videoSourceOptions = ref<VideoSourceVO[]>([]);
const selectedVideoId = ref<string>('');
const selectedVideo = computed(() => videoSourceOptions.value.find((item) => String(item.id) === String(selectedVideoId.value)));
const isRtspSource = computed(() => selectedVideo.value?.sourceType === 'rtsp');
const frameIntervalMs = computed(() => selectedVideo.value?.frameIntervalMs ?? DEFAULT_FRAME_INTERVAL_MS);
const estimatedFps = computed(() => (frameIntervalMs.value > 0 ? Number((1000 / frameIntervalMs.value).toFixed(1)) : 0));
/** 当前画面宽度低于该值时提示改用主码流（子码流常见 640×360，放大会明显发糊） */
const lowResolution = computed(() => {
  const width = Number((frameSize.value.split('×')[0] || '0').trim());
  return Boolean(width) && width < 900;
});

const streamLabel = (item: VideoSourceVO) => {
  if (item.sourceType === 'local') return '本地摄像头';
  return item.streamType === 'sub' ? '摄像头·子码流' : '摄像头·主码流';
};

const videoRef = ref<HTMLVideoElement>();
const imageRef = ref<HTMLImageElement>();
/** 服务端取流的实时视频地址（MJPEG 回退）；token 作为查询参数，因为 <img> 无法携带认证头 */
const streamUrl = ref('');
/** HLS 播放状态：useHls 为真时用 <video>，否则回退 MJPEG */
const rtspVideoRef = ref<HTMLVideoElement>();
const useHls = ref(false);
const hlsFailed = ref(false);
/** 播放模式：摄像头取流固定使用 HLS（<video>），图片流仅作为加载中/失败时的兜底画面 */

/** 正在服务端取流的视频源 ID（与下拉选中项解耦，避免选中变化导致播放器地址变空） */
const runningVideoId = ref('');
/** HLS 瞬时状态提示（重连中/未安装 ffmpeg 等） */
const hlsHint = ref('');
/** 服务端实际使用的视频编码器（h264_nvenc 或回退后的 libx264） */
const hlsEncoder = ref('');
const hlsUrl = computed(() => {
  if (!runningVideoId.value) return '';
  const base = import.meta.env.VITE_APP_BASE_API;
  return `${base}/algorithm/video/${runningVideoId.value}/hls/index.m3u8?token=${encodeURIComponent(getToken() ?? '')}`;
});
let hlsPlayer: Hls | null = null;
/** 当前正在服务端取流的视频源 ID（为空表示没有服务端取流任务） */
let statePollTimer: ReturnType<typeof setInterval> | undefined;
const overlayRef = ref<HTMLCanvasElement>();

const cameraActive = ref(false);
const cameraStarting = ref(false);
const cameraError = ref('');
const frameSize = ref('');
const autoDetect = ref(true);
const detectionBusy = ref(false);
const detections = ref<YoloModelDetectionVO[]>([]);
const labelColors = ref<Record<string, string>>({});
const algorithmOptions = ref<AlgorithmConfigVO[]>([]);
const boundAlgorithmIds = ref<Array<number | string>>([]);

const canInfer = computed(() => {
  const auth = (proxy as any)?.$auth;
  return auth ? auth.hasPermi('algorithm:model:infer') : true;
});

const stats = reactive({
  frames: 0,
  succeeded: 0,
  failed: 0,
  lastLatency: 0,
  avgLatency: 0,
  fps: 0,
  lastSuccessAt: ''
});

let mediaStream: MediaStream | null = null;
let captureTimer: ReturnType<typeof setInterval> | undefined;
let captureCanvas: HTMLCanvasElement | null = null;
let detectionStartedAt = 0;
let totalLatency = 0;
let sessionToken = 0;

const algorithmMap = computed(() => {
  const map: Record<string, AlgorithmConfigVO> = {};
  algorithmOptions.value.forEach((item) => {
    map[String(item.id)] = item;
  });
  return map;
});

/** 未绑定场景的算法无法推理，不下发到下拉，避免选中后每帧请求都报错 */
const inferableAlgorithmOptions = computed(() => algorithmOptions.value.filter((item) => item.sceneId));

/** 当前选中的算法（下拉里的算法顺序无关，以选中 id 为准）。 */
const selectedAlgorithms = computed(() =>
  boundAlgorithmIds.value.map((id) => algorithmMap.value[String(id)]).filter((alg): alg is AlgorithmConfigVO => !!alg)
);

/** 允许类别 = 选中算法 labelIds 的并集；为空表示无法在前端解析（以后端结果为准）。 */
const allowedLabelIds = computed(() => {
  const ids = new Set<string>();
  selectedAlgorithms.value.forEach((alg) => (alg.labelIds ?? []).forEach((id) => ids.add(String(id))));
  return ids;
});

/** 选中算法涉及的场景；多于一个说明跨场景推理，需要拦截。 */
const selectedSceneIds = computed(() => {
  const ids = new Set<string>();
  selectedAlgorithms.value.forEach((alg) => {
    if (alg.sceneId !== undefined && alg.sceneId !== null && alg.sceneId !== '') ids.add(String(alg.sceneId));
  });
  return ids;
});

const sceneConflict = computed(() => selectedSceneIds.value.size > 1);
const labelFilterWarning = computed(() => selectedAlgorithms.value.length > 0 && allowedLabelIds.value.size === 0);

const visibleDetections = computed(() => {
  // 无法解析类别时直接展示后端返回结果（后端为最终判定方），并在页面上提示
  if (!allowedLabelIds.value.size) return detections.value;
  return detections.value.filter((item) => allowedLabelIds.value.has(String(item.labelId)));
});

const confidenceTagType = (confidence: number) => {
  if (confidence >= 0.8) return 'success';
  if (confidence >= 0.5) return 'primary';
  return 'info';
};

const hashCode = (value: string) => {
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) {
    hash = (hash * 31 + value.charCodeAt(i)) | 0;
  }
  return Math.abs(hash);
};

const labelColor = (labelId: number | string) => {
  const key = String(labelId);
  const configured = labelColors.value[key];
  if (configured) return configured;
  return FALLBACK_COLORS[hashCode(key) % FALLBACK_COLORS.length];
};

/** ======================== 结果绘制 ======================== */

const drawOverlay = () => {
  const canvas = overlayRef.value;
  const media = isRtspSource.value
    ? useHls.value
      ? rtspVideoRef.value
      : imageRef.value
    : videoRef.value;
  if (!canvas || !media) return;
  const width = media.clientWidth;
  const height = media.clientHeight;
  if (!width || !height) return;

  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const items = visibleDetections.value;
  if (!items.length) return;

  const lineWidth = Math.max(2, Math.round(width / 320));
  const fontSize = Math.max(12, Math.round(width / 60));
  ctx.font = `600 ${fontSize}px "Helvetica Neue", Arial, sans-serif`;
  ctx.textBaseline = 'middle';

  items.forEach((item) => {
    const boxWidth = Math.max(0, Math.min(1, Number(item.boxWidth)));
    const boxHeight = Math.max(0, Math.min(1, Number(item.boxHeight)));
    const centerX = Math.max(0, Math.min(1, Number(item.centerX)));
    const centerY = Math.max(0, Math.min(1, Number(item.centerY)));

    const x = (centerX - boxWidth / 2) * width;
    const y = (centerY - boxHeight / 2) * height;
    const w = boxWidth * width;
    const h = boxHeight * height;
    const color = labelColor(item.labelId);

    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth;
    ctx.strokeRect(x, y, w, h);

    const text = `${item.labelName || `label_${item.labelId}`} ${Math.round(Number(item.confidence) * 100)}%`;
    const textWidth = ctx.measureText(text).width;
    const textHeight = fontSize + 6;
    const textX = Math.max(0, Math.min(x, width - textWidth - 10));
    const textY = y - textHeight >= 0 ? y - textHeight : y;

    ctx.fillStyle = color;
    ctx.fillRect(textX, textY, textWidth + 10, textHeight);
    ctx.fillStyle = '#ffffff';
    ctx.fillText(text, textX + 5, textY + textHeight / 2);
  });
};

const clearOverlay = () => {
  const canvas = overlayRef.value;
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
};

const handleVideoMeta = () => {
  const video = videoRef.value;
  if (!video) return;
  frameSize.value = `${video.videoWidth} × ${video.videoHeight}`;
  void nextTick(drawOverlay);
};

const handleWindowResize = () => drawOverlay();

/** ======================== 摄像头 ======================== */

const describeCameraError = (error: any): string => {
  const name = String(error?.name ?? '');
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return '摄像头权限被拒绝。请在浏览器地址栏的权限设置中允许本站使用摄像头后重试。';
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return '未检测到可用的摄像头设备，请确认设备已连接。';
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return '摄像头被其他程序占用或硬件读取失败，请关闭占用摄像头的应用后重试。';
  }
  if (name === 'OverconstrainedError') {
    return '当前摄像头不支持所请求的分辨率，请更换设备后重试。';
  }
  if (name === 'SecurityError') {
    return '浏览器安全策略阻止了摄像头访问，请通过 HTTPS 或 localhost 访问本页面。';
  }
  return error?.message ? `摄像头启动失败：${error.message}` : '摄像头启动失败，请检查浏览器权限与设备状态。';
};

const startCamera = async () => {
  if (cameraActive.value || cameraStarting.value) return;
  cameraError.value = '';
  if (!window.isSecureContext) {
    cameraError.value = '当前页面不是安全上下文（HTTPS 或 localhost），浏览器会禁止访问摄像头。';
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    cameraError.value = '当前浏览器不支持 getUserMedia，请使用最新版 Chrome / Edge / Firefox 访问。';
    return;
  }
  cameraStarting.value = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'environment' },
      audio: false
    });
    const video = videoRef.value;
    if (!video) {
      stream.getTracks().forEach((track) => track.stop());
      cameraError.value = '页面尚未渲染完成，请稍后重试。';
      return;
    }
    mediaStream = stream;
    sessionToken += 1;
    video.srcObject = stream;
    await video.play();
    cameraActive.value = true;
    resetStats();
    restartDetectLoop();
  } catch (error) {
    cameraError.value = describeCameraError(error);
  } finally {
    cameraStarting.value = false;
  }
};

const stopCamera = (reason = 'code') => {
  // 排查用：每次停止都记录原因，便于确认是哪条路径触发了服务端 stop
  console.info(`[video] stop reason=${reason}`);
  sessionToken += 1;
  stopDetectLoop();
  if (mediaStream) {
    mediaStream.getTracks().forEach((track) => track.stop());
    mediaStream = null;
  }
  const video = videoRef.value;
  if (video) {
    video.pause();
    video.srcObject = null;
  }
  cameraActive.value = false;
  detectionBusy.value = false;
  frameSize.value = '';
  detections.value = [];
  clearOverlay();
  stopServerSource(reason);
};

/** ======================== 服务端取流（rtsp 视频源） ======================== */

const HLS_MAX_RETRIES = 20;
const HLS_RETRY_MS = 2000;
let hlsRetries = 0;
let hlsRetryTimer: ReturnType<typeof setTimeout> | undefined;

/** 销毁当前 hls.js 实例与重试计时器（不改动 <video> 元素，避免布局闪动） */
const destroyHls = () => {
  if (hlsRetryTimer) {
    clearTimeout(hlsRetryTimer);
    hlsRetryTimer = undefined;
  }
  if (hlsPlayer) {
    hlsPlayer.destroy();
    hlsPlayer = null;
  }
};

/** 重置播放状态（开始/停止/切换视频源时调用） */
const resetHlsState = () => {
  destroyHls();
  hlsRetries = 0;
  hlsFailed.value = false;
  useHls.value = false;
};

/** HLS 致命错误（如服务端 ffmpeg 重启导致分片序号变化）：自动重建播放器，多次失败后才回退图片流 */
const scheduleHlsRetry = () => {
  hlsRetries += 1;
  if (hlsRetries > HLS_MAX_RETRIES) {
    destroyHls();
    hlsFailed.value = true;
    useHls.value = false;
    hlsHint.value = 'HLS 多次重连失败，已回退为图片流';
    return;
  }
  hlsHint.value = `视频流重连中（第 ${hlsRetries} 次）…`;
  hlsRetryTimer = setTimeout(() => {
    hlsRetryTimer = undefined;
    void startHlsPlayback();
  }, HLS_RETRY_MS);
};

/** 播放服务端生成的 HLS：Safari 原生支持，其他浏览器用 hls.js；失败则自动重连，多次失败才回退图片流 */
const startHlsPlayback = async () => {
  if (!isRtspSource.value || hlsPlayer || hlsRetryTimer || hlsFailed.value || !hlsUrl.value) return;
  useHls.value = true;
  await nextTick();
  const video = rtspVideoRef.value;
  if (!video) return; // <video> 常驻挂载，理论上不会为空；为空则等待下一次轮询
  if (video.canPlayType('application/vnd.apple.mpegurl')) {
    video.src = hlsUrl.value;
    void video.play().catch(() => undefined);
    return;
  }
  if (!Hls.isSupported()) {
    hlsFailed.value = true;
    useHls.value = false;
    cameraError.value = '当前浏览器不支持 HLS 播放，已回退为图片流';
    return;
  }
  const player = new Hls({
    // 直播：延迟与流畅折中。固定码率（单一清晰度）避免 ABR 切换造成卡顿
    lowLatencyMode: false,
    liveSyncDurationCount: 2,
    liveMaxLatencyDurationCount: 6,
    maxBufferLength: 4,
    maxMaxBufferLength: 8,
    backBufferLength: 10,
    manifestLoadingMaxRetry: 3,
    fragLoadingMaxRetry: 3,
    nudgeOffset: 0.2,
    nudgeMaxRetry: 10,
    abrEwmaDefaultEstimate: 3_000_000,
    capLevelToPlayerSize: false
  });
  player.on(Hls.Events.MANIFEST_PARSED, () => {
    // 只有一个清晰度，直接锁定，避免自动降码率导致画面变糊/抖动
    player.currentLevel = 0;
    player.loadLevel = 0;
  });
  hlsPlayer = player;
  player.on(Hls.Events.ERROR, (_event, data) => {
    if (!data.fatal || hlsPlayer !== player) return;
    console.warn('[HLS] fatal', data.type, data.details);
    player.destroy();
    hlsPlayer = null;
    scheduleHlsRetry();
  });
  player.on(Hls.Events.MANIFEST_PARSED, () => {
    hlsRetries = 0;
    hlsHint.value = '';
    void video.play().catch(() => undefined);
  });
  player.loadSource(hlsUrl.value);
  player.attachMedia(video);
};

const pollVideoState = async () => {
  const id = runningVideoId.value;
  if (!id) return;
  try {
    const state = (await getVideoState(id)).data;
    if (id !== runningVideoId.value) return;
    cameraError.value = state.error ?? state.inferError ?? '';
    hlsEncoder.value = state.hlsEncoder ?? '';
    detections.value = state.detections ?? [];
    if (state.frameWidth) frameSize.value = `${state.frameWidth} × ${state.frameHeight}`;
    // 后端 HLS 就绪后切换到 <video> 播放；图片流在下方兜底
    if (state.hlsReady) {
      hlsHint.value = '';
      void startHlsPlayback();
    } else if (state.hlsFatal) {
      // 仅在无法恢复时（如未安装 ffmpeg）放弃 HLS，回退图片流
      hlsFailed.value = true;
      hlsHint.value = state.hlsError || 'HLS 不可用';
    } else if (state.hlsError) {
      // 瞬时错误（重连中）只提示，不放弃 HLS
      hlsHint.value = state.hlsError;
    }
    stats.frames = state.inferCount;
    stats.succeeded = state.inferCount;
    stats.lastSuccessAt = state.updatedAt ?? '';
    await nextTick();
    drawOverlay();
  } catch {
    // 网络抖动时忽略，下一轮轮询会重试
  }
};

/** 检测框叠加层逐帧重绘：画面与叠加层同步刷新，图片尺寸变化时也能立即对齐 */
let overlayFrameId = 0;
const startOverlayLoop = () => {
  const tick = () => {
    drawOverlay();
    overlayFrameId = requestAnimationFrame(tick);
  };
  cancelAnimationFrame(overlayFrameId);
  overlayFrameId = requestAnimationFrame(tick);
};
const stopOverlayLoop = () => cancelAnimationFrame(overlayFrameId);

const stopServerSource = (stopReason = '未知') => {
  stopOverlayLoop();
  resetHlsState();
  hlsHint.value = '';
  if (statePollTimer) {
    clearInterval(statePollTimer);
    statePollTimer = undefined;
  }
  const id = runningVideoId.value;
  runningVideoId.value = '';
  streamUrl.value = '';
  if (id) void stopVideoDetect(id, stopReason).catch(() => undefined);
};

/** 正在服务端取流时使用的算法集合（用于判断绑定是否真的变化） */
let runningAlgorithmKey = '';
const algorithmKey = (ids: Array<number | string>) =>
  [...ids].map((id) => String(id)).sort().join(',');

const startRtspSource = async () => {
  const source = selectedVideo.value;
  if (!source || cameraActive.value || cameraStarting.value) return;
  if (!boundAlgorithmIds.value.length) {
    proxy?.$modal.msgWarning('请先在「绑定算法」中选择至少一个算法');
    return;
  }
  if (sceneConflict.value) {
    proxy?.$modal.msgWarning('所选算法绑定了不同场景，一次只能推理一个场景');
    return;
  }
  cameraError.value = '';
  cameraStarting.value = true;
  // 每次启动都重置播放器状态，重新尝试 HLS
  resetHlsState();
  try {
    await startVideoDetect(source.id, boundAlgorithmIds.value);
    runningAlgorithmKey = algorithmKey(boundAlgorithmIds.value);
    // 启动后让按钮失去焦点，避免键盘回车/空格再次触发“停止”
    (document.activeElement as HTMLElement | null)?.blur();
    startOverlayLoop();
    runningVideoId.value = String(source.id);
    streamUrl.value = `${import.meta.env.VITE_APP_BASE_API}/algorithm/video/${source.id}/stream?token=${encodeURIComponent(getToken() ?? '')}`;
    resetStats();
    cameraActive.value = true;
    statePollTimer = setInterval(() => void pollVideoState(), STATE_POLL_MS);
    void pollVideoState();
  } catch (error: any) {
    cameraError.value = error?.message || '视频源启动失败';
  } finally {
    cameraStarting.value = false;
  }
};

/** 算法绑定变化时重新下发启动请求：后端对配置不变的请求是幂等的，变化时才替换任务；不发送 stop、不清空播放器 */
const restartServerDetect = async () => {
  const source = selectedVideo.value;
  if (!source || !runningVideoId.value || !boundAlgorithmIds.value.length) return;
  try {
    await startVideoDetect(source.id, boundAlgorithmIds.value);
    runningAlgorithmKey = algorithmKey(boundAlgorithmIds.value);
  } catch (error: any) {
    cameraError.value = error?.message || '重新启动取流失败';
  }
};

const handleStopButton = async () => {
  try {
    await proxy?.$modal.confirm('确认停止取流吗？停止后画面与检测结果将结束。');
  } catch {
    return;
  }
  stopCamera('button');
};

const startSelectedSource = () => {
  if (isRtspSource.value) return startRtspSource();
  return startCamera();
};

/** 图片流加载失败（401/500/网络）时明确提示，避免画面空白且无信息 */
const handleStreamError = () => {
  cameraError.value = '视频流加载失败：请检查登录状态、后端服务与视频源取流状态（可查看浏览器网络面板中 /stream 请求的状态码）';
};

const handleVideoSourceChange = () => {
  streamUrl.value = '';
  detections.value = [];
  frameSize.value = '';
  cameraError.value = '';
  resetHlsState();
};

/** ======================== 采集 & 推理 ======================== */

const resetStats = () => {
  stats.frames = 0;
  stats.succeeded = 0;
  stats.failed = 0;
  stats.lastLatency = 0;
  stats.avgLatency = 0;
  stats.fps = 0;
  stats.lastSuccessAt = '';
  totalLatency = 0;
  detectionStartedAt = Date.now();
};

const captureFrame = (video: HTMLVideoElement): Promise<Blob | null> => {
  const sourceWidth = video.videoWidth;
  const sourceHeight = video.videoHeight;
  if (!sourceWidth || !sourceHeight) return Promise.resolve(null);
  if (!captureCanvas) captureCanvas = document.createElement('canvas');
  const scale = Math.min(1, maxCaptureWidth / sourceWidth);
  const width = Math.max(1, Math.round(sourceWidth * scale));
  const height = Math.max(1, Math.round(sourceHeight * scale));
  captureCanvas.width = width;
  captureCanvas.height = height;
  const ctx = captureCanvas.getContext('2d');
  if (!ctx) return Promise.resolve(null);
  ctx.drawImage(video, 0, 0, width, height);
  return new Promise((resolve) => {
    captureCanvas?.toBlob((blob) => resolve(blob), 'image/jpeg', 0.85);
  });
};

const captureAndInfer = async (manual = false) => {
  const video = videoRef.value;
  if (!video || !cameraActive.value || isRtspSource.value) return;
  // 推理至少需要一个算法；未选择时保持摄像头画面，不提交请求
  if (!boundAlgorithmIds.value.length) {
    if (manual) proxy?.$modal.msgWarning('请先在「绑定算法」中选择至少一个算法');
    return;
  }
  if (sceneConflict.value) {
    if (manual) proxy?.$modal.msgWarning('所选算法绑定了不同场景，一次只能推理一个场景');
    return;
  }
  if (detectionBusy.value) {
    if (manual) proxy?.$modal.msgWarning('上一帧仍在推理中，请稍后再试');
    return;
  }
  const blob = await captureFrame(video);
  if (!blob) {
    if (manual) proxy?.$modal.msgWarning('画面尚未准备好，请稍后再试');
    return;
  }

  const token = sessionToken;
  detectionBusy.value = true;
  stats.frames += 1;
  if (!detectionStartedAt) detectionStartedAt = Date.now();
  const startedAt = performance.now();
  try {
    const res = await inferYoloAlgorithmFrame(blob, `camera-frame-${Date.now()}.jpg`, boundAlgorithmIds.value);
    if (token !== sessionToken) return;
    const latency = Math.round(performance.now() - startedAt);
    detections.value = res.data ?? [];
    stats.succeeded += 1;
    stats.lastLatency = latency;
    totalLatency += latency;
    stats.avgLatency = Math.round(totalLatency / stats.succeeded);
    stats.fps = Number((stats.frames / Math.max(1, (Date.now() - detectionStartedAt) / 1000)).toFixed(1));
    stats.lastSuccessAt = new Date().toLocaleTimeString();
    await nextTick();
    drawOverlay();
    if (manual) proxy?.$modal.msgSuccess(`检测完成，共 ${detections.value.length} 个目标`);
  } catch (error: any) {
    if (token !== sessionToken) return;
    stats.failed += 1;
    if (manual) proxy?.$modal.msgError(error?.message || '推理请求失败');
  } finally {
    if (token === sessionToken) detectionBusy.value = false;
  }
};

const stopDetectLoop = () => {
  if (captureTimer) {
    clearInterval(captureTimer);
    captureTimer = undefined;
  }
};

const restartDetectLoop = () => {
  stopDetectLoop();
  // 服务端取流由后端按抽帧间隔推理，首页不再本地抽帧
  if (!cameraActive.value || !autoDetect.value || isRtspSource.value) return;
  detectionStartedAt = Date.now();
  captureTimer = setInterval(() => void captureAndInfer(false), frameIntervalMs.value);
};

/** ======================== 配置信息 ======================== */

const loadAlgorithmOptions = async () => {
  try {
    algorithmOptions.value = (await listAlgorithmConfigOptions()).data;
  } catch {
    algorithmOptions.value = [];
  }
};

/** 类别配色取自场景下拉选项中的已训练类别（同一 labelId 全局同色）。 */
const loadLabelColors = async () => {
  try {
    const scenes = (await listSceneOptions()).data ?? [];
    const colors: Record<string, string> = {};
    scenes.forEach((scene) => {
      (scene.labels ?? []).forEach((label) => {
        if (label.color) colors[String(label.labelId)] = label.color;
      });
    });
    labelColors.value = colors;
  } catch {
    labelColors.value = {};
  }
};

watch(
  boundAlgorithmIds,
  () => {
    // 服务端取流时后端使用的是启动时的算法：只有算法集合真的变化才重启，且不发送 stop（否则会清空正在播放的 HLS）
    if (cameraActive.value && isRtspSource.value && algorithmKey(boundAlgorithmIds.value) !== runningAlgorithmKey) {
      void restartServerDetect();
      return;
    }
    void nextTick(drawOverlay);
  },
  { deep: true }
);

/** 视频源下拉：默认选中第一个正常状态的视频源 */
const loadVideoSources = async () => {
  try {
    videoSourceOptions.value = (await listVideoSourceOptions()).data ?? [];
  } catch {
    videoSourceOptions.value = [];
  }
  if (!selectedVideoId.value && videoSourceOptions.value.length) {
    selectedVideoId.value = String(videoSourceOptions.value[0].id);
  }
};

onMounted(async () => {
  window.addEventListener('resize', handleWindowResize);
  await Promise.all([loadAlgorithmOptions(), loadLabelColors(), loadVideoSources()]);
});

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleWindowResize);
  stopCamera('unmount');
});
</script>

<style scoped lang="scss">
.camera-page {
  padding: 18px;
}

.camera-card {
  border-radius: 8px;
}

.card-header,
.card-title,
.header-status,
.side-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.card-header,
.side-title {
  justify-content: space-between;
}

.card-title {
  font-weight: 600;
}

.page-alert {
  margin-bottom: 12px;
}

.camera-layout {
  display: flex;
  align-items: flex-start;
  gap: 16px;
}

.preview-panel {
  flex: 1 1 auto;
  min-width: 0;
}

.side-panel {
  display: flex;
  flex: 0 0 380px;
  flex-direction: column;
  gap: 12px;
  width: 380px;
  max-width: 42%;
}

.side-card {
  border-radius: 8px;
}

.camera-stage {
  position: relative;
  display: block;
  width: 100%;
  /* 固定宽高比：无论图片流还是 HLS 视频，容器尺寸都不变，避免切换时页面跳动 */
  aspect-ratio: 16 / 9;
  overflow: hidden;
  background: #101418;
  border-radius: 8px;
}

.camera-stage.is-active {
  min-height: 0;
}

.camera-video {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: transparent;
}

/* HLS 视频叠加在图片流之上；加载中或失败时透出下层的图片流 */
.camera-video-overlay {
  z-index: 1;
}

/* 状态行固定单行，文字变化不会改变布局高度 */
.stream-status {
  height: 20px;
  line-height: 20px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.camera-overlay {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.camera-placeholder {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 24px;
  color: #a8b3bd;
  text-align: center;
  background: radial-gradient(circle at center, rgba(64, 158, 255, 0.12), transparent 70%);
}

.placeholder-icon {
  width: 46px;
  height: 46px;
  color: #4b9cf5;
}

.placeholder-title {
  margin: 12px 0 4px;
  font-size: 16px;
  font-weight: 600;
  color: #d5dde5;
}

.placeholder-tip {
  max-width: 420px;
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
}

.control-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px 18px;
  margin-top: 12px;
}

.control-item {
  display: flex;
  align-items: center;
  gap: 6px;
}

.control-label {
  font-size: 13px;
  color: var(--el-text-color-regular);
  white-space: nowrap;
}

.control-unit {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.video-select {
  width: 240px;
}

.interval-text {
  font-size: 13px;
  white-space: nowrap;
}

.algorithm-bind-item {
  flex: 1 1 auto;
  min-width: 180px;
}

.algorithm-select {
  width: 260px;
}

.bind-empty-hint {
  font-size: 12px;
  white-space: nowrap;
}

.camera-error {
  margin-top: 12px;
}

.camera-hint {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.stat-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 8px 4px;
  background: var(--el-fill-color-lighter);
  border-radius: 6px;
}

.stat-value {
  font-size: 18px;
  font-weight: 600;
  color: var(--el-text-color-primary);

  em {
    margin-left: 2px;
    font-size: 11px;
    font-style: normal;
    font-weight: 400;
    color: var(--el-text-color-secondary);
  }
}

.stat-value.danger {
  color: var(--el-color-danger);
}

.stat-label {
  margin-top: 2px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.stats-footnote {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.detections-card {
  flex: 1 1 auto;
}

.label-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.label-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.box-cell {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.muted {
  color: var(--el-text-color-secondary);
}

@media (max-width: 1200px) {
  .camera-layout {
    flex-direction: column;
  }

  .side-panel {
    flex: 1 1 auto;
    width: 100%;
    max-width: none;
  }
}
</style>
