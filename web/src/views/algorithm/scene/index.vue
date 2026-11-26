<template>
  <div class="algorithm-scene-page">
    <div class="search-panel">
      <el-form v-show="showSearch" ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="场景名称" prop="name">
          <el-input v-model="queryParams.name" clearable placeholder="请输入场景名称" @keyup.enter="handleQuery" />
        </el-form-item>
        <el-form-item label="状态" prop="status">
          <el-select v-model="queryParams.status" clearable placeholder="全部状态">
            <el-option label="正常" value="0" />
            <el-option label="停用" value="1" />
          </el-select>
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
          <el-button v-hasPermi="['algorithm:scene:add']" type="primary" icon="Plus" @click="handleAdd">新增</el-button>
          <el-button v-hasPermi="['algorithm:scene:remove']" type="danger" icon="Delete" :disabled="!selectedIds.length" @click="handleDelete()"
            >删除</el-button
          >
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table v-loading="loading" :data="tableRows" row-key="id" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="50" align="center" />
        <el-table-column label="显示排序" prop="orderNum" width="90" align="center" />
        <el-table-column label="场景名称" prop="name" min-width="140" show-overflow-tooltip />
        <el-table-column label="描述" prop="description" min-width="160" show-overflow-tooltip />
        <el-table-column label="类别数" width="90" align="center">
          <template #default="{ row }">{{ row.classCount ?? 0 }}</template>
        </el-table-column>
        <el-table-column label="权重" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="sceneHasWeights(row) ? 'success' : 'info'" size="small">{{ sceneHasWeights(row) ? '有' : '无' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="训练状态" width="110" align="center">
          <template #default="{ row }">
            <el-tag :type="trainingTagType(row.trainingStatus)">{{ trainingStatusName(row.trainingStatus) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="170" align="center">
          <template #default="{ row }">
            <el-progress
              v-if="showProgress(row)"
              :percentage="row.trainingProgress || 0"
              :status="row.trainingStatus === TrainingStatus.FAILED ? 'exception' : undefined"
            />
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="330" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-if="canTrain(row)" v-hasPermi="['algorithm:scene:train']" link type="primary" @click="handleTrain(row)">训练</el-button>
            <el-button v-if="canPause(row)" v-hasPermi="['algorithm:scene:train']" link type="warning" @click="handlePause(row)">暂停</el-button>
            <el-button v-if="canResume(row)" v-hasPermi="['algorithm:scene:train']" link type="warning" @click="handleResume(row)">继续</el-button>
            <el-button link type="primary" @click="openAnalysisDialog(row)">类别配置</el-button>
            <el-button v-hasPermi="['algorithm:scene:edit']" link type="primary" :disabled="isTrainingScene(row)" @click="handleUpdate(row)"
              >编辑</el-button
            >
            <el-button v-hasPermi="['algorithm:scene:remove']" link type="danger" :disabled="isTrainingScene(row)" @click="handleDelete(row)"
              >删除</el-button
            >
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无场景" /></template>
      </el-table>
      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="dialog.visible" :title="dialog.title" width="560px" append-to-body @closed="resetForm">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="100px">
        <el-form-item label="场景名称" prop="name">
          <el-input v-model="form.name" maxlength="100" placeholder="请输入场景名称" />
        </el-form-item>
        <el-form-item label="描述" prop="description">
          <el-input v-model="form.description" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="请输入描述" />
        </el-form-item>
        <template v-if="form.id === undefined">
          <el-form-item label="初始化方式" prop="initType">
            <el-radio-group v-model="form.initType" @change="handleInitTypeChange">
              <el-radio value="DEFAULT">从默认模型创建</el-radio>
              <el-radio value="COPY">复制已有场景</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="form.initType === 'COPY'" label="来源场景" prop="sourceSceneId">
            <el-select v-model="form.sourceSceneId" filterable placeholder="请选择要复制的场景" class="full-width">
              <el-option
                v-for="item in copyableScenes"
                :key="String(item.id)"
                :label="`${item.name}（${item.classCount ?? 0} 类）`"
                :value="item.id"
              />
              <template #empty>
                <span class="muted">暂无可复制的已训练场景</span>
              </template>
            </el-select>
          </el-form-item>
        </template>
        <el-form-item label="显示顺序" prop="orderNum">
          <el-input-number v-model="form.orderNum" :min="0" :max="9999" controls-position="right" />
        </el-form-item>
        <el-form-item v-if="form.id !== undefined" label="状态" prop="status">
          <el-radio-group v-model="form.status">
            <el-radio value="0">正常</el-radio>
            <el-radio value="1">停用</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button type="primary" :loading="buttonLoading" @click="submitForm">确 定</el-button>
        <el-button @click="dialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="trainDialog.visible" :title="trainDialog.title" width="680px" append-to-body @closed="resetTrainForm">
      <el-form label-width="100px">
        <el-form-item label="训练数据集" required>
          <div class="train-dataset-block">
            <el-select
              v-model="trainForm.datasetIds"
              multiple
              filterable
              clearable
              collapse-tags
              collapse-tags-tooltip
              class="full-width"
              placeholder="请选择训练数据集"
              @change="handleTrainDatasetsChange"
            >
              <el-option v-for="item in datasetOptions" :key="String(item.id)" :label="item.name" :value="item.id" />
              <template #empty>
                <span class="muted">暂无数据集，请先在“数据集管理”中创建</span>
              </template>
            </el-select>
            <template v-if="trainForm.datasetIds.length">
              <p v-if="trainClassSequence.length" class="muted class-order-hint">
                本次类别顺序（按场景类别顺序自动对齐，勿手工调整）：{{ trainClassSequence.join(' → ') }}
              </p>
              <el-table :data="trainClassRows" size="small" class="train-mapping-table">
                <el-table-column label="序号" type="index" width="60" align="center" />
                <el-table-column label="类别" min-width="150">
                  <template #default="{ row }">
                    <span class="label-option">
                      {{ row.labelName }}
                      <el-tag v-if="row.isNew" type="success" size="small">新增</el-tag>
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="类别下标" width="100" align="center">
                  <template #default="{ row }">{{ row.classIndex }}</template>
                </el-table-column>
                <el-table-column label="数据集" min-width="160" show-overflow-tooltip>
                  <template #default="{ row }">{{ row.datasetName }}</template>
                </el-table-column>
                <el-table-column label="图片数" width="90" align="center">
                  <template #default="{ row }">{{ row.imageCount ?? '-' }}</template>
                </el-table-column>
              </el-table>
            </template>
            <p v-else class="muted block-hint">至少选择一个数据集；多个数据集会合并成一次全量训练，类别下标由场景类别顺序决定。</p>
          </div>
        </el-form-item>
        <el-form-item label="本次标签" required>
          <el-select
            v-model="trainForm.labelIds"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            class="full-width"
            placeholder="请选择本次训练标签"
          >
            <el-option v-for="label in labelOptions" :key="String(label.id)" :label="label.name" :value="label.id">
              <span class="label-option">
                <i class="label-dot" :style="{ backgroundColor: label.color || '#409eff' }" />
                {{ label.name }}
              </span>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item label="训练轮数">
          <div class="train-epochs-block">
            <el-input-number v-model="trainForm.epochs" :min="1" :max="1000" :step="10" controls-position="right" class="epochs-input" />
            <span class="muted block-hint">训练轮数（epochs），默认 50；轮数越多训练越充分，但耗时也越长。</span>
          </div>
        </el-form-item>
        <el-form-item label="已有类别">
          <div class="existing-block">
            <div v-if="trainSceneLabels.length" class="existing-labels">
              <el-tag v-for="label in trainSceneLabels" :key="String(label.labelId)" size="small" type="info">{{ label.name }}</el-tag>
            </div>
            <span v-else class="muted">该场景暂无类别，本次训练将创建初始类别。</span>
            <p class="muted block-hint">本次所选标签将在场景已有类别的基础上追加，训练时按全量类别重训。</p>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button type="primary" :loading="trainLoading" @click="submitTrain">确 定</el-button>
        <el-button @click="trainDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="analysisDialog.visible" :title="analysisDialog.title" width="640px" append-to-body>
      <el-table v-loading="analysisLoading" :data="analysisRows" size="small" max-height="380" empty-text="该场景暂无类别，请先完成训练">
        <el-table-column label="类别" min-width="150">
          <template #default="{ row }">
            <span class="label-option">
              <i class="label-dot" :style="{ backgroundColor: row.color || '#409eff' }" />
              {{ row.name }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="检测类型" min-width="180">
          <template #default="{ row }">
            <el-input v-model="row.analysisType" maxlength="50" size="small" placeholder="标签ID或自定义类型" />
          </template>
        </el-table-column>
        <el-table-column label="阈值" width="170">
          <template #default="{ row }">
            <el-input-number v-model="row.threshold" :min="0" :max="1" :step="0.05" :precision="2" size="small" controls-position="right" />
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button type="primary" :loading="analysisSaving" :disabled="!analysisRows.length" @click="submitAnalysis">保 存</el-button>
        <el-button @click="analysisDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts" name="AlgorithmScene">
import { computed, getCurrentInstance, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import type { ComponentInternalInstance } from 'vue';
import type { FormInstance, FormRules } from 'element-plus';
import {
  batchSaveLabelAnalysis,
  delScene,
  getScene,
  listScene,
  listSceneOptions,
  resumeSceneTraining,
  startSceneTraining,
  stopSceneTraining,
  updateScene,
  addScene
} from '@/api/algorithm/scene';
import type { SceneForm, SceneLabelVO, SceneOptionVO, SceneQuery, SceneTrainingForm, SceneVO } from '@/api/algorithm/scene/types';
import { getYoloDataset, listYoloDatasetOptions } from '@/api/algorithm/dataset';
import type { YoloDatasetVO } from '@/api/algorithm/dataset/types';
import { listTargetLabelOptions } from '@/api/algorithm/label';
import { TrainingStatus, trainingStatusLabel, trainingStatusTagType, isTrainingActive, canStartTraining } from '@/enums/trainingStatus';
import type { TargetLabelVO } from '@/api/algorithm/label/types';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;

const showSearch = ref(true);
const loading = ref(false);
const buttonLoading = ref(false);
const total = ref(0);
const sceneList = ref<SceneVO[]>([]);
const sceneOptions = ref<SceneOptionVO[]>([]);
const selectedIds = ref<Array<number | string>>([]);
const queryFormRef = ref<FormInstance>();
const formRef = ref<FormInstance>();
const dialog = reactive<DialogOption>({ visible: false, title: '' });
const queryParams = reactive<SceneQuery>({ pageNum: 1, pageSize: 10, name: '', status: undefined });

const form = reactive<SceneForm>({
  name: '',
  description: '',
  initType: 'DEFAULT',
  sourceSceneId: undefined,
  orderNum: 1,
  status: '0'
});
const rules: FormRules = {
  name: [{ required: true, message: '请输入场景名称', trigger: 'blur' }],
  initType: [{ required: true, message: '请选择初始化方式', trigger: 'change' }],
  sourceSceneId: [{ required: true, message: '请选择要复制的场景', trigger: 'change' }],
  orderNum: [{ required: true, message: '请输入显示顺序', trigger: 'change' }]
};

/** ======================== 场景下拉 ======================== */
const copyableScenes = computed(() => sceneOptions.value.filter((item) => item.hasWeights && String(item.id) !== String(form.id ?? '')));

const loadSceneOptions = async () => {
  sceneOptions.value = (await listSceneOptions()).data ?? [];
};

/** ======================== 类别检测配置 ======================== */
const analysisDialog = reactive<DialogOption>({ visible: false, title: '编辑类别检测配置' });
const analysisLoading = ref(false);
const analysisSaving = ref(false);
const analysisRows = ref<Array<{ labelId: number | string; name: string; color?: string; analysisType: string; threshold?: number }>>([]);
// 当前编辑的场景：类别配置只属于该场景
const analysisSceneId = ref<number | string>('');

const openAnalysisDialog = async (row: SceneVO) => {
  analysisRows.value = [];
  analysisSceneId.value = row.id;
  analysisDialog.title = `编辑类别检测配置 - ${row.name}`;
  analysisDialog.visible = true;
  analysisLoading.value = true;
  try {
    const detail = await getScene(row.id);
    analysisRows.value = (detail.data?.labels ?? []).map((label) => ({
      labelId: label.labelId,
      name: label.name,
      color: label.color,
      analysisType: label.analysisType ?? '',
      threshold: label.threshold
    }));
  } catch {
    analysisRows.value = [];
  } finally {
    analysisLoading.value = false;
  }
};
const submitAnalysis = async () => {
  if (!analysisRows.value.length) return;
  analysisSaving.value = true;
  try {
    await batchSaveLabelAnalysis(
      analysisSceneId.value,
      analysisRows.value.map((row) => ({
        labelId: row.labelId,
        analysisType: row.analysisType || undefined,
        threshold: row.threshold
      }))
    );
    proxy?.$modal.msgSuccess('类别配置已保存');
    analysisDialog.visible = false;
  } finally {
    analysisSaving.value = false;
  }
};

/** ======================== 场景列表 ======================== */
let refreshTimer: ReturnType<typeof setInterval> | undefined;
const trainingSceneId = ref<number | string | undefined>(undefined);
/** 正在训练场景的实时数据（key: 场景 id），单行轮询，避免整表刷新抖动。 */
const liveSceneMap = reactive<Record<string, SceneVO>>({});

const tableRows = computed(() => {
  if (!Object.keys(liveSceneMap).length) return sceneList.value;
  return sceneList.value.map((row) => {
    const live = liveSceneMap[String(row.id)];
    return live ? { ...row, ...live } : row;
  });
});

const isTrainingScene = (scene: SceneVO) => isTrainingActive(scene.trainingStatus);
const sceneHasWeights = (scene: SceneVO) => !!(scene.hasWeights ?? scene.weightsPath);
const canTrain = (scene: SceneVO) => canStartTraining(scene.trainingStatus);
const canPause = (scene: SceneVO) => scene.trainingStatus === TrainingStatus.RUNNING;
const canResume = (scene: SceneVO) => scene.trainingStatus === TrainingStatus.PAUSED;
const showProgress = (scene: SceneVO) =>
  scene.trainingStatus === TrainingStatus.RUNNING || scene.trainingStatus === TrainingStatus.PAUSED;
const trainingStatusName = (status: string) => trainingStatusLabel(status);
const trainingTagType = (status: string) => trainingStatusTagType(status);

const clearTrainingPolling = () => {
  if (refreshTimer) clearInterval(refreshTimer);
  refreshTimer = undefined;
  trainingSceneId.value = undefined;
};

const pollTrainingProgress = async () => {
  const sceneId = trainingSceneId.value;
  if (sceneId === undefined || sceneId === null) return;
  try {
    // 只请求当前训练中的场景详情，更新该行，绝不整表刷新
    const res = await getScene(sceneId);
    const scene = res.data;
    if (scene) liveSceneMap[String(scene.id)] = scene;
    if (scene && !isTrainingScene(scene)) {
      clearTrainingPolling();
      await loadSceneOptions();
    }
  } catch {
    // 轮询失败保留当前展示，等待下轮重试
  }
};

const startTrainingPolling = (sceneId: number | string) => {
  trainingSceneId.value = sceneId;
  if (refreshTimer) clearInterval(refreshTimer);
  refreshTimer = setInterval(() => void pollTrainingProgress(), 3000);
};

const getList = async () => {
  loading.value = true;
  try {
    const res = await listScene(queryParams);
    sceneList.value = res.rows;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
  // 清理已不在训练中的实时缓存，避免旧的 RUNNING 覆盖刷新后的 PAUSED（导致不出现「继续」）
  sceneList.value.forEach((scene) => {
    if (!isTrainingScene(scene)) delete liveSceneMap[String(scene.id)];
  });
  const trainingRow = sceneList.value.find((scene) => isTrainingScene(scene));
  if (trainingRow) {
    if (!refreshTimer || String(trainingSceneId.value ?? '') !== String(trainingRow.id)) startTrainingPolling(trainingRow.id);
  } else if (refreshTimer) {
    clearTrainingPolling();
  }
};

const handleQuery = () => {
  queryParams.pageNum = 1;
  void getList();
};
const resetQuery = () => {
  queryFormRef.value?.resetFields();
  handleQuery();
};
const handleSelectionChange = (rows: SceneVO[]) => {
  selectedIds.value = rows.map((row) => row.id);
};

/** ======================== 新增 / 编辑 / 删除 ======================== */
const resetForm = () => {
  formRef.value?.resetFields();
  Object.assign(form, {
    id: undefined,
    name: '',
    description: '',
    initType: 'DEFAULT',
    sourceSceneId: undefined,
    orderNum: 1,
    status: '0'
  });
};
const handleInitTypeChange = () => {
  if (form.initType !== 'COPY') form.sourceSceneId = undefined;
};
const handleAdd = async () => {
  await loadSceneOptions();
  resetForm();
  dialog.title = '新增场景';
  dialog.visible = true;
};
const handleUpdate = async (row: SceneVO) => {
  await loadSceneOptions();
  resetForm();
  Object.assign(form, {
    id: row.id,
    name: row.name,
    description: row.description ?? '',
    orderNum: row.orderNum,
    status: row.status ?? '0'
  });
  dialog.title = '编辑场景';
  dialog.visible = true;
};
const submitForm = async () => {
  if (!formRef.value) return;
  await formRef.value.validate(async (valid) => {
    if (!valid) return;
    buttonLoading.value = true;
    try {
      if (form.id === undefined) {
        await addScene({
          name: form.name,
          description: form.description,
          initType: form.initType,
          sourceSceneId: form.initType === 'COPY' ? form.sourceSceneId : undefined,
          orderNum: form.orderNum
        });
      } else {
        await updateScene({
          id: form.id,
          name: form.name,
          description: form.description,
          orderNum: form.orderNum,
          status: form.status
        });
      }
      proxy?.$modal.msgSuccess(form.id === undefined ? '新增成功' : '修改成功');
      dialog.visible = false;
      await getList();
      await loadSceneOptions();
    } finally {
      buttonLoading.value = false;
    }
  });
};
const handleDelete = async (row?: SceneVO) => {
  const ids = row ? [row.id] : selectedIds.value;
  if (!ids.length) return;
  const names = row ? `场景“${row.name}”` : `选中的 ${ids.length} 个场景`;
  try {
    await proxy?.$modal.confirm(`删除${names}将同时删除其权重文件与训练历史数据，且不可恢复。是否确认删除？`);
  } catch {
    return; // 用户取消确认，不提示错误
  }
  try {
    const res: any = await delScene(ids);
    const bound: Array<{ id: string; name: string }> = res?.data?.boundConfigs ?? [];
    if (bound.length) {
      // 场景被算法配置引用：不报错，弹出绑定列表让用户确认是否解绑后再删除
      const configNames = bound.map((item) => `“${item.name || item.id}”`).join('、');
      try {
        await proxy?.$modal.confirm(
          `${names}正在被算法配置 ${configNames} 使用。是否解除这些算法配置的场景绑定并删除场景？解绑后，这些算法配置需要重新选择场景才能用于识别。`
        );
      } catch {
        return; // 用户取消，不做任何修改
      }
      await delScene(ids, true);
    }
    proxy?.$modal.msgSuccess('删除成功');
    await getList();
    await loadSceneOptions();
  } catch (e: any) {
    // 其余业务错误（如训练中）用弹窗明确提示
    proxy?.$modal.alertWarning(e?.message || '删除失败，请稍后重试');
  }
};

/** ======================== 训练 ======================== */
const trainDialog = reactive<DialogOption>({ visible: false, title: '' });
const trainLoading = ref(false);
const datasetOptions = ref<YoloDatasetVO[]>([]);
const labelOptions = ref<TargetLabelVO[]>([]);
const trainSceneLabels = ref<SceneLabelVO[]>([]);
/** 本次选中的数据集（已剔除读取失败项，labels 精简为 id/name）。 */
const selectedDatasets = ref<Array<{ id: number | string; name: string; imageCount?: number; labels: Array<{ id: number | string; name: string }> }>>([]);
/** 类别 ↔ 数据集 对照行，用于展示本次类别下标。 */
const trainClassRows = ref<
  Array<{
    key: string;
    labelId: number | string;
    labelName: string;
    classIndex: number;
    datasetName: string;
    imageCount?: number;
    isNew: boolean;
  }>
>([]);
const trainForm = reactive<SceneTrainingForm & { sceneId?: number | string }>({
  sceneId: undefined,
  datasetIds: [],
  labelIds: [],
  epochs: 50
});
/** 本次类别顺序（按场景类别顺序对齐后去重）。 */
const trainClassSequence = computed(() => {
  const names: string[] = [];
  trainClassRows.value.forEach((row) => {
    if (!names.includes(row.labelName)) names.push(row.labelName);
  });
  return names;
});

const loadDatasetOptions = async () => {
  datasetOptions.value = (await listYoloDatasetOptions()).data ?? [];
};
const loadLabelOptions = async () => {
  try {
    labelOptions.value = (await listTargetLabelOptions()).data ?? [];
  } catch {
    labelOptions.value = [];
  }
};
/** 兼容后端 lastDatasetIds（JSON 数组文本）与旧字段 lastDatasetId。 */
const resolveLastDatasetIds = (row: SceneVO): Array<number | string> => {
  const raw = row.lastDatasetIds;
  let parsed: Array<number | string> = [];
  if (Array.isArray(raw)) {
    parsed = raw;
  } else if (typeof raw === 'string' && raw.trim()) {
    try {
      const value = JSON.parse(raw);
      if (Array.isArray(value)) parsed = value as Array<number | string>;
    } catch {
      parsed = [];
    }
  }
  const ids = parsed.filter((id) => id !== null && id !== undefined && id !== '');
  if (ids.length) return ids;
  return row.lastDatasetId !== null && row.lastDatasetId !== undefined && row.lastDatasetId !== '' ? [row.lastDatasetId] : [];
};
const handleTrain = async (row: SceneVO) => {
  trainForm.sceneId = row.id;
  // 沿用最近一次训练的数据集（多数据集优先），随后统一做类别对齐
  trainForm.datasetIds = resolveLastDatasetIds(row);
  trainForm.labelIds = [];
  selectedDatasets.value = [];
  trainClassRows.value = [];
  trainSceneLabels.value = [];
  await Promise.all([loadDatasetOptions(), loadLabelOptions()]);
  try {
    const detail = await getScene(row.id);
    trainSceneLabels.value = detail.data?.labels ?? [];
  } catch {
    trainSceneLabels.value = [];
  }
  trainDialog.title = `训练场景 - ${row.name}`;
  trainDialog.visible = true;
  if (trainForm.datasetIds.length) await handleTrainDatasetsChange();
};
/**
 * 多数据集解析：读取全部数据集 -> 按场景类别下标对齐 -> 计算类别顺序与数据集顺序。
 * 数据集顺序按“其类别下标最小值”升序，保证展示顺序与提交顺序一致。
 */
const handleTrainDatasetsChange = async () => {
  // 去重并保留用户选择顺序（用于追加新类别下标）
  const selectionOrder: Array<number | string> = [];
  trainForm.datasetIds.forEach((id) => {
    if (id !== null && id !== undefined && id !== '' && !selectionOrder.some((item) => String(item) === String(id))) selectionOrder.push(id);
  });
  trainForm.labelIds = [];
  selectedDatasets.value = [];
  trainClassRows.value = [];
  if (!selectionOrder.length) return;

  // 并行读取数据集详情，单个失败不影响其余
  const results = await Promise.all(
    selectionOrder.map(async (id) => {
      try {
        const res = await getYoloDataset(id);
        return { id, data: res.data };
      } catch {
        return { id, data: undefined as YoloDatasetVO | undefined };
      }
    })
  );
  results.forEach((item) => {
    if (item.data) return;
    proxy?.$modal.msgWarning('数据集 ' + item.id + ' 读取失败，已从本次训练移除');
  });
  selectedDatasets.value = results
    .filter((item) => !!item.data)
    .map((item) => ({
      id: item.data!.id,
      name: item.data!.name,
      imageCount: item.data!.imageCount,
      labels: (item.data!.labels ?? []).map((label) => ({ id: label.id, name: label.name }))
    }));
  if (!selectedDatasets.value.length) {
    trainForm.datasetIds = [];
    return;
  }

  // 场景已有类别（按类别下标排序），作为类别顺序的基准
  let sceneLabels: SceneLabelVO[] = [];
  try {
    const detail = await getScene(trainForm.sceneId as number | string);
    sceneLabels = [...(detail.data?.labels ?? [])];
  } catch {
    sceneLabels = [...trainSceneLabels.value];
  }
  sceneLabels.sort((a, b) => (a.classIndex ?? 0) - (b.classIndex ?? 0));

  const classIndexMap = new Map<string, number>();
  const orderedClasses: Array<{ labelId: number | string; name: string; classIndex: number }> = [];
  let nextIndex = 0;
  sceneLabels.forEach((label, position) => {
    const key = String(label.labelId);
    if (classIndexMap.has(key)) return;
    const classIndex = typeof label.classIndex === 'number' ? label.classIndex : position;
    classIndexMap.set(key, classIndex);
    orderedClasses.push({ labelId: label.labelId, name: label.name, classIndex });
    nextIndex = Math.max(nextIndex, classIndex + 1);
  });
  // 场景中不存在的新类别，按数据集选择顺序追加到末尾
  selectionOrder.forEach((id) => {
    const dataset = selectedDatasets.value.find((item) => String(item.id) === String(id));
    dataset?.labels.forEach((label) => {
      const key = String(label.id);
      if (classIndexMap.has(key)) return;
      classIndexMap.set(key, nextIndex);
      orderedClasses.push({ labelId: label.id, name: label.name, classIndex: nextIndex });
      nextIndex += 1;
    });
  });

  // 数据集按其类别下标最小值稳定升序排序
  const datasetMinIndex = (labels: Array<{ id: number | string }>) => {
    const indexes = labels.map((label) => classIndexMap.get(String(label.id))).filter((index): index is number => index !== undefined);
    return indexes.length ? Math.min(...indexes) : Number.MAX_SAFE_INTEGER;
  };
  selectedDatasets.value = selectedDatasets.value
    .map((dataset, position) => ({ dataset, position }))
    .sort((a, b) => datasetMinIndex(a.dataset.labels) - datasetMinIndex(b.dataset.labels) || a.position - b.position)
    .map((item) => item.dataset);
  // 提交顺序与展示顺序保持一致（后端会按类别下标再次排序）
  trainForm.datasetIds = selectedDatasets.value.map((dataset) => dataset.id);

  // 本次训练类别 = 场景已有类别（全部保留）+ 选中数据集新增类别，按类别下标顺序。
  // 全量训练不能丢旧类别，所以这里不再只取本次数据集的标签并集。
  trainForm.labelIds = orderedClasses.map((item) => item.labelId);

  // 类别 ↔ 数据集 对照行：同一类别被多个数据集包含时各占一行；旧类别若不在本次
  // 选中的数据集中，标注为“历史数据”（后端会合并场景历史数据集一起训练）。
  const sceneLabelKeys = new Set(sceneLabels.map((label) => String(label.labelId)));
  const rows: typeof trainClassRows.value = [];
  orderedClasses.forEach((item) => {
    const containing = selectedDatasets.value.filter((dataset) =>
      dataset.labels.some((label) => String(label.id) === String(item.labelId))
    );
    if (containing.length) {
      containing.forEach((dataset) => {
        rows.push({
          key: `${String(item.labelId)}-${String(dataset.id)}`,
          labelId: item.labelId,
          labelName: item.name,
          classIndex: item.classIndex,
          datasetName: dataset.name,
          imageCount: dataset.imageCount,
          isNew: !sceneLabelKeys.has(String(item.labelId))
        });
      });
    } else {
      rows.push({
        key: `${String(item.labelId)}-history`,
        labelId: item.labelId,
        labelName: item.name,
        classIndex: item.classIndex,
        datasetName: '历史数据',
        imageCount: undefined,
        isNew: false
      });
    }
  });
  trainClassRows.value = rows;
};
const resetTrainForm = () => {
  trainForm.sceneId = undefined;
  trainForm.datasetIds = [];
  trainForm.labelIds = [];
  trainForm.epochs = 50;
  trainSceneLabels.value = [];
  selectedDatasets.value = [];
  trainClassRows.value = [];
};
const submitTrain = async () => {
  if (!trainForm.sceneId) return;
  if (!trainForm.datasetIds.length) {
    proxy?.$modal.msgWarning('请先选择训练数据集');
    return;
  }
  if (!trainForm.labelIds.length) {
    proxy?.$modal.msgWarning('请至少选择一个训练标签');
    return;
  }
  trainLoading.value = true;
  try {
    await startSceneTraining(trainForm.sceneId, {
      datasetIds: [...trainForm.datasetIds],
      labelIds: [...trainForm.labelIds],
      epochs: trainForm.epochs
    });
    proxy?.$modal.msgSuccess('训练任务已提交');
    trainDialog.visible = false;
    await getList();
  } finally {
    trainLoading.value = false;
  }
};
const handlePause = async (row: SceneVO) => {
  try {
    await proxy?.$modal.confirm(`确认暂停场景“${row.name}”的训练吗？`);
  } catch {
    return;
  }
  try {
    await stopSceneTraining(row.id);
    // 清掉轮询残留的 RUNNING 实时数据，否则会覆盖刷新后的 PAUSED，导致不出现「继续」按钮
    delete liveSceneMap[String(row.id)];
    clearTrainingPolling();
    proxy?.$modal.msgSuccess('已暂停训练');
    await getList();
  } catch (e: any) {
    proxy?.$modal.alertWarning(e?.message || '暂停训练失败，请稍后重试');
  }
};
const handleResume = async (row: SceneVO) => {
  try {
    await proxy?.$modal.confirm(`确认从暂停处继续训练场景“${row.name}”吗？`);
  } catch {
    return;
  }
  try {
    await resumeSceneTraining(row.id);
    delete liveSceneMap[String(row.id)];
    clearTrainingPolling();
    proxy?.$modal.msgSuccess('已继续训练');
    await getList();
  } catch (e: any) {
    proxy?.$modal.alertWarning(e?.message || '继续训练失败，请稍后重试');
  }
};

onMounted(async () => {
  await Promise.all([getList(), loadSceneOptions()]);
});
onBeforeUnmount(() => {
  clearTrainingPolling();
});
</script>

<style scoped lang="scss">
.algorithm-scene-page {
  padding: 18px;
}

.existing-block {
  width: 100%;
}

.block-hint {
  margin: 8px 0 0;
  font-size: 12px;
}

.train-dataset-block {
  width: 100%;
}

.train-epochs-block {
  width: 100%;
}

.epochs-input {
  width: 160px;
}

.class-order-hint {
  margin: 6px 0 0;
  font-size: 12px;
}

.train-mapping-table {
  margin-top: 6px;
}

.existing-labels {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.search-panel,
.table-panel {
  background: var(--el-bg-color);
  border-radius: 8px;
}

.search-panel {
  margin-bottom: 14px;
  padding: 18px 18px 0;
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

.full-width {
  width: 100%;
}

.muted {
  color: var(--el-text-color-secondary);
}

.label-option {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.label-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
</style>
