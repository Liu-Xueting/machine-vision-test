<template>
  <div class="algorithm-model-page">
    <el-alert
      class="page-alert"
      type="info"
      show-icon
      :closable="false"
      title="模型运行模式与激活模型配置已下线"
      description="推理改为按「算法配置」绑定的场景执行：类别检测类型/阈值在 场景管理 的「类别配置」中维护，摄像头页面选择算法后推理。"
    />

    <div class="search-panel">
      <el-form v-show="showSearch" ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="模型名称" prop="name">
          <el-input v-model="queryParams.name" clearable placeholder="请输入模型名称" @keyup.enter="handleQuery" />
        </el-form-item>
        <el-form-item label="训练状态" prop="trainingStatus">
          <el-select v-model="queryParams.trainingStatus" clearable placeholder="全部状态">
            <el-option label="未训练" :value="TrainingStatus.NOT_TRAINED" />
            <el-option label="排队中" :value="TrainingStatus.PENDING" />
            <el-option label="训练中" :value="TrainingStatus.RUNNING" />
            <el-option label="训练完成" :value="TrainingStatus.COMPLETED" />
            <el-option label="训练失败" :value="TrainingStatus.FAILED" />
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
          <el-button v-hasPermi="['algorithm:model:add']" type="primary" icon="Plus" @click="handleAdd">新增</el-button>
          <el-button
            v-hasPermi="['algorithm:model:edit']"
            type="success"
            icon="Edit"
            :disabled="selectedIds.length !== 1"
            @click="handleToolbarUpdate"
            >修改</el-button
          >
          <el-button icon="Upload" @click="handleImport">导入</el-button>
          <el-button icon="Download" @click="handleExport">导出</el-button>
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table v-loading="loading" :data="tableRows" row-key="id" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="50" align="center" />
        <el-table-column label="显示排序" prop="orderNum" width="90" align="center" />
        <el-table-column label="模型名称" prop="name" min-width="140" show-overflow-tooltip />
        <el-table-column label="描述" prop="description" min-width="160" show-overflow-tooltip />
        <el-table-column label="数据集" width="130" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.datasetName" type="info">{{ row.datasetName }}</el-tag>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="训练状态" width="110" align="center">
          <template #default="{ row }">
            <el-tag :type="trainingTagType(row.trainingStatus)">{{ trainingStatusName(row.trainingStatus) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="训练次数" prop="trainingCount" width="90" align="center" />
        <el-table-column label="训练进度" width="170" align="center">
          <template #default="{ row }">
            <el-progress :percentage="row.trainingProgress || 0" :status="row.trainingStatus === TrainingStatus.FAILED ? 'exception' : undefined" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="240" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-if="canStart(row)" v-hasPermi="['algorithm:model:train']" link type="primary" @click="handleTrain(row)">开始</el-button>
            <el-button v-if="canPause(row)" v-hasPermi="['algorithm:model:train']" link type="warning" @click="handlePause(row)">暂停</el-button>
            <el-button v-if="canResume(row)" v-hasPermi="['algorithm:model:train']" link type="warning" @click="handleResume(row)">继续</el-button>
            <el-button v-hasPermi="['algorithm:model:edit']" link type="primary" :disabled="isTraining(row)" @click="handleUpdate(row)"
              >修改</el-button
            >
            <el-button v-hasPermi="['algorithm:model:remove']" link type="danger" :disabled="isTraining(row)" @click="handleDelete(row)"
              >删除</el-button
            >
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无算法模型" /></template>
      </el-table>
      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="dialog.visible" :title="dialog.title" width="520px" append-to-body @closed="resetForm">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="90px">
        <el-form-item label="模型名称" prop="name"><el-input v-model="form.name" maxlength="100" placeholder="请输入模型名称" /></el-form-item>
        <el-form-item label="数据集" prop="datasetId">
          <el-select v-model="form.datasetId" filterable placeholder="请选择数据集" class="full-width">
            <el-option v-for="item in datasetOptions" :key="item.id" :label="item.name" :value="item.id" />
            <template #empty>
              <span class="muted">暂无数据集，请先在“数据集管理”中创建</span>
            </template>
          </el-select>
        </el-form-item>
        <el-form-item label="描述" prop="description">
          <el-input v-model="form.description" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="请输入描述" />
        </el-form-item>
        <el-form-item label="显示顺序" prop="orderNum"><el-input-number v-model="form.orderNum" :min="0" :max="9999" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button type="primary" :loading="buttonLoading" @click="submitForm">确 定</el-button>
        <el-button @click="dialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="trainDialog.visible" title="训练模型" width="640px" append-to-body @closed="resetTrainForm">
      <el-form label-width="90px">
        <el-form-item label="训练数据集" required>
          <el-select v-model="trainForm.datasetId" filterable class="full-width" placeholder="请选择训练数据集" @change="handleTrainDatasetChange">
            <el-option v-for="item in datasetOptions" :key="String(item.id)" :label="item.name" :value="item.id" />
            <template #empty>
              <span class="muted">暂无数据集，请先在“数据集管理”中创建</span>
            </template>
          </el-select>
        </el-form-item>
        <el-form-item label="基础模型" required>
          <el-select v-model="trainForm.baseWeights" class="full-width" placeholder="请选择基础模型">
            <el-option :label="`${DEFAULT_BASE_WEIGHTS}（默认）`" :value="DEFAULT_BASE_WEIGHTS" />
            <el-option-group v-if="trainedBaseModelOptions.length" label="已训练完成的模型">
              <el-option
                v-for="item in trainedBaseModelOptions"
                :key="String(item.id)"
                :label="`${item.name}（训练完成）`"
                :value="String(item.weightsPath)"
              />
            </el-option-group>
            <el-option label="自动（增量沿用 best.pt）" value="" />
          </el-select>
        </el-form-item>
        <el-form-item label="训练轮数" required>
          <el-input-number v-model="trainForm.epochs" :min="1" :max="100000" />
        </el-form-item>
      </el-form>
      <!-- <el-tabs>
        <el-tab-pane label="数据集" name="dataset">
          <el-form label-width="90px">
            <el-form-item label="训练标签">
              <el-checkbox-group v-model="trainForm.labelIds" disabled>
                <el-checkbox v-for="label in trainLabels" :key="String(label.id)" :value="label.id">{{ label.name }}</el-checkbox>
              </el-checkbox-group>
              <span v-if="!trainLabels.length" class="muted">数据集暂无标签</span>
            </el-form-item>
          </el-form>
        </el-tab-pane>
      </el-tabs> -->
      <template #footer>
        <el-button type="primary" :loading="trainLoading" @click="submitTrain">确 定</el-button>
        <el-button @click="trainDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import type { ComponentInternalInstance } from 'vue';
import type { FormInstance, FormRules } from 'element-plus';
import {
  addYoloAlgorithmModel,
  deleteYoloAlgorithmModels,
  getYoloAlgorithmModel,
  listYoloAlgorithmModelOptions,
  listYoloAlgorithmModels,
  listYoloTrainingDatasetOptions,
  startYoloAlgorithmTraining,
  stopYoloAlgorithmTraining,
  resumeYoloAlgorithmTraining,
  updateYoloAlgorithmModel
} from '@/api/algorithm/model';
import type { YoloAlgorithmModelForm, YoloAlgorithmModelQuery, YoloAlgorithmModelVO } from '@/api/algorithm/model/types';
import { getYoloDataset } from '@/api/algorithm/dataset';
import type { YoloDatasetVO } from '@/api/algorithm/dataset/types';
import type { TargetLabelVO } from '@/api/algorithm/label/types';
import {
  TrainingStatus,
  trainingStatusLabel,
  trainingStatusTagType,
  isTrainingActive,
  isTrainingSuccess,
  canStartTraining
} from '@/enums/trainingStatus';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;
const showSearch = ref(true);
const loading = ref(false);
const buttonLoading = ref(false);
const total = ref(0);
const modelList = ref<YoloAlgorithmModelVO[]>([]);
const modelOptions = ref<YoloAlgorithmModelVO[]>([]);
const datasetOptions = ref<YoloDatasetVO[]>([]);
const selectedIds = ref<Array<number | string>>([]);
const queryFormRef = ref<FormInstance>();
const formRef = ref<FormInstance>();
const dialog = reactive<DialogOption>({ visible: false, title: '' });
const queryParams = reactive<YoloAlgorithmModelQuery>({ pageNum: 1, pageSize: 10, name: '', trainingStatus: undefined });
const form = reactive<YoloAlgorithmModelForm>({
  name: '',
  description: '',
  datasetId: undefined,
  orderNum: 1
});
const rules: FormRules = {
  name: [{ required: true, message: '请输入模型名称', trigger: 'blur' }],
  datasetId: [{ required: true, message: '请选择数据集', trigger: 'change' }],
  orderNum: [{ required: true, message: '请输入显示顺序', trigger: 'change' }]
};
/** 训练默认基础模型：随项目附带的 yolo26n.pt。 */
const DEFAULT_BASE_WEIGHTS = 'yolo26n.pt';

const trainDialog = reactive<DialogOption>({ visible: false, title: '训练模型' });
const trainLoading = ref(false);
const trainLabels = ref<TargetLabelVO[]>([]);
const trainForm = reactive<{
  modelId?: number | string;
  datasetId?: number | string;
  baseWeights: string;
  epochs: number;
  labelIds: Array<number | string>;
}>({
  modelId: undefined,
  datasetId: undefined,
  baseWeights: DEFAULT_BASE_WEIGHTS,
  epochs: 50,
  labelIds: []
});

let refreshTimer: ReturnType<typeof setInterval> | undefined;
const trainingModelId = ref<number | string | undefined>(undefined);
/** 正在训练模型实时进度（key: 模型 id），轮询单个模型详情，避免整表刷新抖动。 */
const liveModelMap = reactive<Record<string, YoloAlgorithmModelVO>>({});

const clearTrainingPolling = () => {
  if (refreshTimer) clearInterval(refreshTimer);
  refreshTimer = undefined;
  trainingModelId.value = undefined;
};

const pollTrainingProgress = async () => {
  const modelId = trainingModelId.value;
  if (modelId === undefined) return;
  try {
    const res = await getYoloAlgorithmModel(modelId);
    const model = res.data;
    if (model) {
      liveModelMap[String(model.id)] = model;
    }
    if (model && !isTraining(model)) {
      clearTrainingPolling();
    }
  } catch {
    // 轮询失败时保留当前展示数据，等待下轮重试
  }
};

const activatableModels = computed(() => modelOptions.value.filter((model) => isTrainingSuccess(model.trainingStatus) && model.status === '0'));
/** 可作为训练基础模型的已训练完成模型（排除当前模型自身，自身增量训练走“自动”选项）。 */
const trainedBaseModelOptions = computed(() =>
  activatableModels.value.filter((model) => !!model.weightsPath && String(model.id) !== String(trainForm.modelId))
);

const tableRows = computed(() => {
  const list = modelList.value;
  const hasLive = Object.keys(liveModelMap).length > 0;
  if (!hasLive) return list;
  return list.map((row) => {
    const live = liveModelMap[String(row.id)];
    return live ? { ...row, ...live } : row;
  });
});

const getList = async () => {
  loading.value = true;
  try {
    const res = await listYoloAlgorithmModels(queryParams);
    modelList.value = res.rows;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
  const trainingRows = modelList.value.filter((model) => isTraining(model));
  if (trainingRows.length > 0 && !refreshTimer) {
    // 同一时间只有一个训练任务：只轮询该模型详情接口，避免整表刷新（loading 抖动）
    trainingModelId.value = trainingRows[0].id;
    if (!refreshTimer) {
      refreshTimer = setInterval(() => void pollTrainingProgress(), 2000);
    }
  } else if (trainingRows.length === 0 && refreshTimer) {
    clearTrainingPolling();
  }
};

const loadDatasetOptions = async () => {
  datasetOptions.value = (await listYoloTrainingDatasetOptions()).data;
};
const loadModelOptions = async () => {
  modelOptions.value = (await listYoloAlgorithmModelOptions()).data;
};
const loadOptions = () => Promise.all([loadDatasetOptions(), loadModelOptions()]);
const handleQuery = () => {
  queryParams.pageNum = 1;
  void getList();
};
const resetQuery = () => {
  queryFormRef.value?.resetFields();
  handleQuery();
};
const handleSelectionChange = (rows: YoloAlgorithmModelVO[]) => {
  selectedIds.value = rows.map((row) => row.id);
};
const isTraining = (model: YoloAlgorithmModelVO) => isTrainingActive(model.trainingStatus);
const canStart = (model: YoloAlgorithmModelVO) => canStartTraining(model.trainingStatus);
// 已暂停模型只显示“继续”，不显示“开始/暂停”（避免重复入口）
const canPause = (model: YoloAlgorithmModelVO) => isTrainingActive(model.trainingStatus);
const canResume = (model: YoloAlgorithmModelVO) => model.trainingStatus === TrainingStatus.PAUSED;
const trainingStatusName = (status: string) => trainingStatusLabel(status);
const trainingTagType = (status: string) => trainingStatusTagType(status);

const resetForm = () => {
  formRef.value?.resetFields();
  Object.assign(form, { id: undefined, name: '', description: '', datasetId: undefined, orderNum: 1 });
};
const handleAdd = async () => {
  // 每次打开都刷新数据集，避免数据集在其他页面新增后无法绑定
  await loadDatasetOptions();
  resetForm();
  dialog.title = '添加模型';
  dialog.visible = true;
};
const handleUpdate = async (row: YoloAlgorithmModelVO) => {
  await loadDatasetOptions();
  resetForm();
  Object.assign(form, { id: row.id, name: row.name, description: row.description ?? '', datasetId: row.datasetId, orderNum: row.orderNum });
  dialog.title = '修改模型';
  dialog.visible = true;
};
const handleToolbarUpdate = () => {
  const row = modelList.value.find((item) => String(item.id) === String(selectedIds.value[0]));
  if (!row) {
    proxy?.$modal.msgWarning('请选择一条记录');
    return;
  }
  void handleUpdate(row);
};
const submitForm = async () => {
  if (!formRef.value) return;
  await formRef.value.validate(async (valid) => {
    if (!valid) return;
    buttonLoading.value = true;
    try {
      const payload = { ...form };
      if (form.id === undefined) await addYoloAlgorithmModel(payload);
      else await updateYoloAlgorithmModel(payload);
      proxy?.$modal.msgSuccess(form.id === undefined ? '添加成功' : '修改成功');
      dialog.visible = false;
      await getList();
      await loadOptions();
    } finally {
      buttonLoading.value = false;
    }
  });
};
const handleDelete = async (row?: YoloAlgorithmModelVO) => {
  const ids = row ? [row.id] : selectedIds.value;
  if (!ids.length) return;
  try {
    await proxy?.$modal.confirm(`是否确认删除选中的${ids.length}个模型？`);
  } catch {
    return;
  }
  try {
    await deleteYoloAlgorithmModels(ids);
    proxy?.$modal.msgSuccess('删除成功');
    await getList();
    await loadOptions();
  } catch (e: any) {
    proxy?.$modal.alertWarning(e?.message || '删除失败，请稍后重试');
  }
};

const handleImport = () => proxy?.$modal.msgWarning('模型导入功能暂未实现');
const handleExport = () => proxy?.$modal.msgWarning('模型导出功能暂未实现');
const handlePause = async (row: YoloAlgorithmModelVO) => {
  await proxy?.$modal.confirm('确认停止当前模型训练吗？');
  await stopYoloAlgorithmTraining(row.id);
  proxy?.$modal.msgSuccess('已发送停止训练指令');
  await getList();
};
const handleResume = async (row: YoloAlgorithmModelVO) => {
  await proxy?.$modal.confirm('确认从暂停处继续训练吗？将从已训练的轮次接着训练。');
  await resumeYoloAlgorithmTraining(row.id);
  proxy?.$modal.msgSuccess('已发送继续训练指令');
  await getList();
};

const handleTrain = async (row: YoloAlgorithmModelVO) => {
  // 刷新模型与数据集选项，保证训练弹窗中的下拉框始终是最新数据
  await Promise.all([loadModelOptions(), loadDatasetOptions()]);
  trainForm.modelId = row.id;
  trainForm.datasetId = row.datasetId;
  trainForm.baseWeights = DEFAULT_BASE_WEIGHTS;
  trainForm.epochs = 50;
  await loadTrainLabels(row.datasetId);
  trainDialog.title = `训练模型 - ${row.name}`;
  trainDialog.visible = true;
};
/** 加载训练数据集关联的标签，用于弹窗内展示本次训练的类别。 */
const loadTrainLabels = async (datasetId?: number | string) => {
  trainLabels.value = [];
  trainForm.labelIds = [];
  if (!datasetId) return;
  try {
    const res = await getYoloDataset(datasetId);
    trainLabels.value = res.data.labels ?? [];
    trainForm.labelIds = trainLabels.value.map((label) => label.id);
  } catch {
    // 数据集详情加载失败时保持空标签列表
  }
};
const handleTrainDatasetChange = (datasetId: number | string) => {
  void loadTrainLabels(datasetId);
};
const resetTrainForm = () => {
  trainLabels.value = [];
  trainForm.labelIds = [];
  trainForm.datasetId = undefined;
  trainForm.modelId = undefined;
};
const submitTrain = async () => {
  if (!trainForm.modelId) return;
  if (!trainForm.datasetId) {
    proxy?.$modal.msgWarning('请选择训练数据集');
    return;
  }
  trainLoading.value = true;
  try {
    await startYoloAlgorithmTraining(trainForm.modelId, {
      datasetId: trainForm.datasetId,
      baseWeights: trainForm.baseWeights || undefined,
      epochs: trainForm.epochs
    });
    proxy?.$modal.msgSuccess('训练任务已提交');
    trainDialog.visible = false;
    await getList();
  } finally {
    trainLoading.value = false;
  }
};

onMounted(async () => {
  await Promise.all([getList(), loadOptions()]);
});
onBeforeUnmount(() => {
  if (refreshTimer) clearInterval(refreshTimer);
});
</script>

<style scoped lang="scss">
.algorithm-model-page {
  padding: 18px;
}

.page-alert {
  margin-bottom: 14px;
}

.toolbar,
.toolbar-actions {
  display: flex;
  align-items: center;
}

.toolbar {
  justify-content: space-between;
  margin-bottom: 12px;
}

.toolbar-actions {
  gap: 8px;
}

.full-width {
  width: 100%;
}

.muted {
  color: var(--el-text-color-secondary);
}
</style>
