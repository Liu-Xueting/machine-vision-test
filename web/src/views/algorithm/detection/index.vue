<template>
  <div class="algorithm-detection-page">
    <div class="search-panel">
      <el-form v-show="showSearch" ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="视频源" prop="videoId">
          <el-select v-model="queryParams.videoId" clearable placeholder="全部视频源" class="search-select">
            <el-option v-for="item in videoOptions" :key="String(item.id)" :label="item.name" :value="String(item.id)" />
          </el-select>
        </el-form-item>
        <el-form-item label="类别" prop="labelName">
          <el-input v-model="queryParams.labelName" clearable placeholder="类别名称包含" class="search-input" @keyup.enter="handleQuery" />
        </el-form-item>
        <el-form-item label="时间" prop="range">
          <el-date-picker
            v-model="timeRange"
            type="datetimerange"
            value-format="YYYY-MM-DD HH:mm:ss"
            range-separator="至"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            class="search-range"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" icon="Search" @click="handleQuery">搜索</el-button>
          <el-button icon="Refresh" @click="resetQuery">重置</el-button>
        </el-form-item>
      </el-form>
    </div>

    <div class="table-panel">
      <div class="toolbar">
        <div class="toolbar-actions">
          <el-button type="primary" icon="Upload" :disabled="!selectedIds.length" @click="openImport">导入数据集</el-button>
          <el-button type="danger" icon="Delete" :disabled="!selectedIds.length" @click="handleDelete()">删除</el-button>
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table v-loading="loading" :data="records" row-key="id" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="50" align="center" />
        <el-table-column label="画面" width="170" align="center">
          <template #default="{ row }">
            <el-image
              :src="imageUrl(row.id)"
              fit="cover"
              class="record-thumb"
              :preview-src-list="[imageUrl(row.id)]"
              preview-teleported
            />
          </template>
        </el-table-column>
        <el-table-column label="视频源" prop="videoName" min-width="140" show-overflow-tooltip />
        <el-table-column label="目标数" prop="targetCount" width="90" align="center" />
        <el-table-column label="类别" prop="labelNames" min-width="160" show-overflow-tooltip />
        <el-table-column label="检测时间" prop="detectedAt" width="180" align="center" />
        <el-table-column label="操作" width="150" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">查看</el-button>
            <el-button link type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无检测记录" /></template>
      </el-table>
      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="importDialog.visible" title="导入数据集" width="560px" append-to-body>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="检测框会自动转成数据集标注，导入后可直接用于训练；已导入过的记录会自动跳过。"
        class="import-tip"
      />
      <el-form label-width="100px">
        <el-form-item label="导入方式">
          <el-radio-group v-model="importForm.mode">
            <el-radio value="existing">追加到已有数据集</el-radio>
            <el-radio value="new">新建数据集</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="importForm.mode === 'existing'" label="目标数据集">
          <el-select v-model="importForm.datasetId" filterable placeholder="请选择数据集" class="full-width">
            <el-option v-for="item in datasetOptions" :key="String(item.id)" :label="item.name" :value="String(item.id)" />
          </el-select>
        </el-form-item>
        <el-form-item v-else label="数据集名称">
          <el-input v-model="importForm.datasetName" maxlength="100" placeholder="例如：鼠标-检测回流-20261127" />
        </el-form-item>
        <el-form-item label="导入后训练">
          <el-checkbox v-model="importForm.train">立即触发场景全量训练</el-checkbox>
        </el-form-item>
        <el-form-item v-if="importForm.train" label="训练场景">
          <el-select v-model="importForm.sceneId" filterable placeholder="请选择场景" class="full-width">
            <el-option v-for="item in sceneOptions" :key="String(item.id)" :label="item.name" :value="String(item.id)" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button type="primary" :loading="importLoading" @click="submitImport">确 定</el-button>
        <el-button @click="importDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="detail.visible" title="检测详情" width="760px" append-to-body>
      <div v-if="detail.row" class="detail-body">
        <div class="detail-image-wrap">
          <img v-if="detailImage" :src="detailImage" class="detail-image" alt="检测画面" />
          <canvas ref="detailCanvasRef" class="detail-canvas" />
        </div>
        <el-descriptions :column="2" border size="small" class="detail-meta">
          <el-descriptions-item label="视频源">{{ detail.row.videoName || '—' }}</el-descriptions-item>
          <el-descriptions-item label="检测时间">{{ detail.row.detectedAt }}</el-descriptions-item>
          <el-descriptions-item label="分辨率">{{ detail.row.imageWidth }} × {{ detail.row.imageHeight }}</el-descriptions-item>
          <el-descriptions-item label="目标数">{{ detail.row.targetCount }}</el-descriptions-item>
        </el-descriptions>
        <el-table :data="detailTargets" size="small" max-height="220">
          <el-table-column label="类别" prop="labelName" min-width="120">
            <template #default="{ row }">{{ row.labelName || row.labelId }}</template>
          </el-table-column>
          <el-table-column label="置信度" width="100" align="center">
            <template #default="{ row }">{{ Math.round(Number(row.confidence ?? 0) * 100) }}%</template>
          </el-table-column>
          <el-table-column label="中心坐标" width="150" align="center">
            <template #default="{ row }">
              {{ Number(row.centerX ?? 0).toFixed(3) }}, {{ Number(row.centerY ?? 0).toFixed(3) }}
            </template>
          </el-table-column>
          <el-table-column label="宽高" width="150" align="center">
            <template #default="{ row }">
              {{ Number(row.boxWidth ?? 0).toFixed(3) }} × {{ Number(row.boxHeight ?? 0).toFixed(3) }}
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts" name="AlgorithmDetection">
import { getCurrentInstance, nextTick, onMounted, reactive, ref } from 'vue';
import type { ComponentInternalInstance } from 'vue';
import type { FormInstance } from 'element-plus';
import { delDetectionRecord, getDetectionRecord, importDetectionToDataset, listDetectionRecord } from '@/api/algorithm/detection';
import type { DetectionQuery, DetectionRecordVO, DetectionTargetVO } from '@/api/algorithm/detection/types';
import { listVideoSourceOptions } from '@/api/algorithm/video';
import type { VideoSourceVO } from '@/api/algorithm/video/types';
import { listYoloDatasetOptions } from '@/api/algorithm/dataset';
import type { YoloDatasetVO } from '@/api/algorithm/dataset/types';
import { listSceneOptions, startSceneTraining } from '@/api/algorithm/scene';
import type { SceneOptionVO } from '@/api/algorithm/scene/types';
import { getToken } from '@/utils/auth';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;

const showSearch = ref(true);
const loading = ref(false);
const total = ref(0);
const records = ref<DetectionRecordVO[]>([]);
const videoOptions = ref<VideoSourceVO[]>([]);
const selectedIds = ref<Array<string>>([]);
const queryFormRef = ref<FormInstance>();
const timeRange = ref<[string, string] | null>(null);

const queryParams = reactive<DetectionQuery>({ pageNum: 1, pageSize: 10, videoId: undefined, labelName: undefined });

const detail = reactive<{ visible: boolean; row: DetectionRecordVO | null }>({ visible: false, row: null });const detailImage = ref('');
const detailTargets = ref<DetectionTargetVO[]>([]);
const detailCanvasRef = ref<HTMLCanvasElement>();

const importDialog = reactive({ visible: false });
const importLoading = ref(false);
const datasetOptions = ref<YoloDatasetVO[]>([]);
const sceneOptions = ref<SceneOptionVO[]>([]);
const importForm = reactive<{
  mode: 'existing' | 'new';
  datasetId?: string;
  datasetName: string;
  train: boolean;
  sceneId?: string;
}>({ mode: 'existing', datasetId: undefined, datasetName: '', train: false, sceneId: undefined });

/** 图片地址需带 token：<img>/el-image 无法携带 Authorization 头 */
const imageUrl = (id: string) =>
  `${import.meta.env.VITE_APP_BASE_API}/algorithm/detection/${id}/image?token=${encodeURIComponent(getToken() ?? '')}`;

const getList = async () => {
  loading.value = true;
  try {
    queryParams.beginTime = timeRange.value?.[0];
    queryParams.endTime = timeRange.value?.[1];
    const res = await listDetectionRecord(queryParams);
    records.value = res.rows;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
};

const handleQuery = () => {
  queryParams.pageNum = 1;
  void getList();
};

const resetQuery = () => {
  queryFormRef.value?.resetFields();
  timeRange.value = null;
  queryParams.videoId = undefined;
  queryParams.labelName = undefined;
  handleQuery();
};

const handleSelectionChange = (rows: DetectionRecordVO[]) => {
  selectedIds.value = rows.map((row) => row.id);
};

const handleDelete = async (row?: DetectionRecordVO) => {
  const ids = row ? [row.id] : selectedIds.value;
  if (!ids.length) return;
  try {
    await proxy?.$modal.confirm(`确认删除选中的 ${ids.length} 条检测记录吗？图片会一并删除。`);
  } catch {
    return;
  }
  try {
    await delDetectionRecord(ids);
  } catch {
    return; // 业务错误已由请求拦截器提示
  }
  proxy?.$modal.msgSuccess('删除成功');
  await getList();
};

const drawDetail = () => {
  const canvas = detailCanvasRef.value;
  const row = detail.row;
  if (!canvas || !row) return;
  const img = canvas.parentElement?.querySelector<HTMLImageElement>('img.detail-image');
  if (!img) return;
  const width = img.clientWidth;
  const height = img.clientHeight;
  if (!width || !height) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const fontSize = Math.max(12, Math.round(width / 60));
  ctx.font = `600 ${fontSize}px "Helvetica Neue", Arial, sans-serif`;
  ctx.textBaseline = 'middle';
  detailTargets.value.forEach((item) => {
    const bw = Math.max(0, Math.min(1, Number(item.boxWidth ?? 0)));
    const bh = Math.max(0, Math.min(1, Number(item.boxHeight ?? 0)));
    const cx = Math.max(0, Math.min(1, Number(item.centerX ?? 0)));
    const cy = Math.max(0, Math.min(1, Number(item.centerY ?? 0)));
    const x = (cx - bw / 2) * width;
    const y = (cy - bh / 2) * height;
    ctx.strokeStyle = '#409eff';
    ctx.lineWidth = Math.max(2, Math.round(width / 320));
    ctx.strokeRect(x, y, bw * width, bh * height);
    const text = `${item.labelName || item.labelId} ${Math.round(Number(item.confidence ?? 0) * 100)}%`;
    const textWidth = ctx.measureText(text).width;
    const textHeight = fontSize + 6;
    const textX = Math.max(0, Math.min(x, width - textWidth - 10));
    const textY = y - textHeight >= 0 ? y - textHeight : y;
    ctx.fillStyle = '#409eff';
    ctx.fillRect(textX, textY, textWidth + 10, textHeight);
    ctx.fillStyle = '#fff';
    ctx.fillText(text, textX + 5, textY + textHeight / 2);
  });
};

const openDetail = async (row: DetectionRecordVO) => {
  const res = await getDetectionRecord(row.id);
  detail.row = res.data;
  detailTargets.value = res.data.detections ?? [];
  detailImage.value = imageUrl(row.id);
  detail.visible = true;
  await nextTick();
  const img = detailCanvasRef.value?.parentElement?.querySelector<HTMLImageElement>('img.detail-image');
  if (img) {
    if (img.complete) drawDetail();
    else img.onload = () => drawDetail();
  }
};

const loadVideoOptions = async () => {
  try {
    videoOptions.value = (await listVideoSourceOptions()).data ?? [];
  } catch {
    videoOptions.value = [];
  }
};

const openImport = async () => {
  if (!selectedIds.value.length) return;
  if (!datasetOptions.value.length) {
    try {
      datasetOptions.value = (await listYoloDatasetOptions()).data ?? [];
    } catch {
      datasetOptions.value = [];
    }
  }
  if (!sceneOptions.value.length) {
    try {
      sceneOptions.value = (await listSceneOptions()).data ?? [];
    } catch {
      sceneOptions.value = [];
    }
  }
  importForm.mode = datasetOptions.value.length ? 'existing' : 'new';
  importForm.datasetName = '';
  importForm.train = false;
  importDialog.visible = true;
};

const submitImport = async () => {
  if (importForm.mode === 'existing' && !importForm.datasetId) {
    proxy?.$modal.msgWarning('请选择目标数据集');
    return;
  }
  if (importForm.mode === 'new' && !importForm.datasetName.trim()) {
    proxy?.$modal.msgWarning('请填写新数据集名称');
    return;
  }
  if (importForm.train && !importForm.sceneId) {
    proxy?.$modal.msgWarning('已勾选导入后训练，请选择训练场景');
    return;
  }
  importLoading.value = true;
  let result: any = null;
  try {
    const res = await importDetectionToDataset({
      ids: selectedIds.value,
      datasetId: importForm.mode === 'existing' ? importForm.datasetId : undefined,
      datasetName: importForm.mode === 'new' ? importForm.datasetName.trim() : undefined,
    });
    result = res.data;
  } catch {
    return; // 业务错误已由请求拦截器提示
  } finally {
    importLoading.value = false;
  }
  importDialog.visible = false;
  proxy?.$modal.msgSuccess(`已导入 ${result?.imported ?? 0} 张，跳过 ${result?.skipped ?? 0} 张`);

  if (importForm.train && importForm.sceneId) {
    try {
      // 复用场景训练接口：后端会把本次数据集与场景历史数据集合并后全量训练
      await startSceneTraining(importForm.sceneId, {
        datasetIds: [String(result?.datasetId ?? importForm.datasetId)],
        labelIds: result?.labelIds ?? []
      });
      proxy?.$modal.msgSuccess('训练任务已提交，可在「场景管理」查看进度');
    } catch {
      // 拦截器已提示错误
    }
  }
  await getList();
};

onMounted(() => {
  void Promise.all([getList(), loadVideoOptions()]);
});
</script>

<style scoped>
.search-panel,
.table-panel {
  background: var(--el-bg-color);
  border-radius: 8px;
}

.search-panel {
  margin-bottom: 14px;
  padding: 18px 18px 0;
}

/* 搜索区：统一控件宽度与间距，避免各输入框、按钮宽度不一导致错位 */
.search-panel :deep(.el-form-item) {
  margin-right: 18px;
  margin-bottom: 18px;
}

.search-input {
  width: 200px;
}

.search-select {
  width: 200px;
}

.search-range {
  width: 380px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px;
}

.toolbar-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.record-thumb {
  width: 120px;
  height: 68px;
  border-radius: 4px;
}

.detail-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.detail-image-wrap {
  position: relative;
  width: 100%;
  background: #101418;
  border-radius: 6px;
  overflow: hidden;
}

.detail-image {
  display: block;
  width: 100%;
  height: auto;
}

.detail-canvas {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.detail-meta {
  margin-top: 4px;
}

.import-tip {
  margin-bottom: 16px;
}
</style>
