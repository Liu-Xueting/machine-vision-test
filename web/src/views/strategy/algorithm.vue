<template>
  <div class="algorithm-config-page">
    <div class="search-panel">
      <el-form v-show="showSearch" ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="算法名称" prop="name">
          <el-input v-model="queryParams.name" clearable placeholder="请输入算法名称" @keyup.enter="handleQuery" />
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
          <el-button v-hasPermi="['strategy:algorithm:add']" type="primary" icon="Plus" @click="handleAdd">新增</el-button>
          <el-button
            v-hasPermi="['strategy:algorithm:edit']"
            type="success"
            icon="Edit"
            :disabled="selectedIds.length !== 1"
            @click="handleToolbarUpdate"
            >修改</el-button
          >
          <el-button v-hasPermi="['strategy:algorithm:remove']" type="danger" icon="Delete" :disabled="!selectedIds.length" @click="handleDelete()">
            删除
          </el-button>
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table v-loading="loading" :data="configList" row-key="id" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="50" align="center" />
        <el-table-column label="显示排序" prop="orderNum" width="90" align="center" />
        <el-table-column label="算法名称" prop="name" min-width="140" show-overflow-tooltip />
        <el-table-column label="算法描述" prop="description" min-width="160" show-overflow-tooltip />
        <el-table-column label="绑定场景" width="140" align="center">
          <template #default="{ row }">{{ row.sceneName || '-' }}</template>
        </el-table-column>
        <el-table-column label="标签组" width="180" align="center">
          <template #default="{ row }">
            <div v-if="row.labelGroupNames?.length" class="tag-list">
              <el-tag v-for="(name, index) in row.labelGroupNames" :key="index" type="info" size="small" class="group-tag">{{ name }}</el-tag>
            </div>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="row.status === '0' ? 'success' : 'info'">{{ statusName(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="200" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-hasPermi="['strategy:algorithm:edit']" link type="primary" icon="Edit" @click="handleUpdate(row)">修改</el-button>
            <el-button v-hasPermi="['strategy:algorithm:remove']" link type="danger" icon="Delete" @click="handleDelete(row)">删除</el-button>
            <el-button
              v-if="row.status === '1'"
              v-hasPermi="['strategy:algorithm:edit']"
              link
              type="success"
              icon="CircleCheck"
              @click="handleStatusChange(row, '0')"
              >启用</el-button
            >
            <el-button v-else v-hasPermi="['strategy:algorithm:edit']" link type="warning" icon="CircleClose" @click="handleStatusChange(row, '1')"
              >停用</el-button
            >
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无算法配置" /></template>
      </el-table>

      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="dialog.visible" :title="dialog.title" width="900px" append-to-body @closed="resetForm">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="100px">
        <el-form-item label="绑定场景" prop="sceneId">
          <el-select v-model="form.sceneId" filterable clearable placeholder="请选择绑定场景" class="full-width" @change="handleSceneChange">
            <el-option
              v-for="scene in sceneOptions"
              :key="String(scene.id)"
              :label="`${scene.name}（${scene.classCount ?? 0} 类）`"
              :value="scene.id"
            />
            <template #empty>
              <span class="muted">暂无可绑定场景，请先在“场景管理”中完成训练</span>
            </template>
          </el-select>
        </el-form-item>
        <el-form-item label="类别" prop="labelIds">
          <el-select
            v-model="form.labelIds"
            multiple
            filterable
            clearable
            collapse-tags
            collapse-tags-tooltip
            placeholder="请选择该场景下的类别"
            class="full-width"
            :disabled="!form.sceneId"
          >
            <el-option v-for="label in sceneLabelOptions" :key="String(label.labelId)" :label="label.name" :value="label.labelId">
              <span class="label-option">
                <i class="label-dot" :style="{ backgroundColor: label.color || '#409eff' }" />
                {{ label.name }}
              </span>
            </el-option>
            <template #empty>
              <span class="muted">{{ form.sceneId ? '该场景暂无已训练类别' : '请先选择绑定场景' }}</span>
            </template>
          </el-select>
        </el-form-item>
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="置信度" prop="confidence">
              <el-input-number
                v-model="form.confidence"
                :min="0"
                :max="1"
                :step="0.05"
                :precision="2"
                controls-position="right"
                placeholder="默认"
                class="full-width"
              />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="IOU" prop="iou">
              <el-input-number
                v-model="form.iou"
                :min="0"
                :max="1"
                :step="0.05"
                :precision="2"
                controls-position="right"
                placeholder="默认"
                class="full-width"
              />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="推理尺寸" prop="imgsz">
              <el-select v-model="form.imgsz" class="full-width">
                <el-option v-for="size in imgszOptions" :key="size" :label="`${size}`" :value="size" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="输出算法名称" prop="name">
          <el-input v-model="form.name" maxlength="100" placeholder="请输入输出算法名称" />
        </el-form-item>
        <el-form-item label="显示顺序" prop="orderNum">
          <el-input-number v-model="form.orderNum" :min="0" :max="9999" controls-position="right" />
        </el-form-item>
        <el-form-item label="状态" prop="status">
          <el-radio-group v-model="form.status">
            <el-radio label="0">正常</el-radio>
            <el-radio label="1">停用</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="算法描述" prop="description">
          <el-input v-model="form.description" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="请输入算法描述" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button type="primary" :loading="buttonLoading" @click="submitForm">确 定</el-button>
        <el-button @click="dialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts" name="StrategyAlgorithm">
import { computed, getCurrentInstance, onMounted, reactive, ref } from 'vue';
import type { ComponentInternalInstance } from 'vue';
import type { FormInstance, FormRules } from 'element-plus';
import {
  addAlgorithmConfig,
  deleteAlgorithmConfigs,
  getAlgorithmConfig,
  listAlgorithmConfigs,
  updateAlgorithmConfig
} from '@/api/algorithm/algorithm';
import type { AlgorithmConfigForm, AlgorithmConfigQuery, AlgorithmConfigVO } from '@/api/algorithm/algorithm/types';
import { listSceneOptions } from '@/api/algorithm/scene';
import type { SceneOptionVO } from '@/api/algorithm/scene/types';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;

const showSearch = ref(true);
const loading = ref(false);
const buttonLoading = ref(false);
const total = ref(0);
const configList = ref<AlgorithmConfigVO[]>([]);
const sceneOptions = ref<SceneOptionVO[]>([]);
const selectedIds = ref<Array<number | string>>([]);
const queryFormRef = ref<FormInstance>();
const formRef = ref<FormInstance>();
const dialog = reactive<DialogOption>({ visible: false, title: '' });

const queryParams = reactive<AlgorithmConfigQuery>({ pageNum: 1, pageSize: 10, name: '', status: undefined });

const form = reactive<AlgorithmConfigForm>({
  name: '',
  description: '',
  sceneId: undefined,
  confidence: undefined,
  iou: undefined,
  imgsz: 640,
  labelIds: [],
  labelGroupIds: [],
  status: '0',
  orderNum: 1
});

const imgszOptions = [416, 512, 640, 960];

/** 类别选项只来自当前绑定场景已训练的类别。 */
const sceneLabelOptions = computed(() => sceneOptions.value.find((scene) => String(scene.id) === String(form.sceneId ?? ''))?.labels ?? []);

const rules: FormRules = {
  name: [{ required: true, message: '请输入输出算法名称', trigger: 'blur' }],
  sceneId: [{ required: true, message: '请选择绑定场景', trigger: 'change' }],
  labelIds: [{ type: 'array', required: true, message: '请选择该场景下的类别', trigger: 'change' }],
  orderNum: [{ required: true, message: '请输入显示顺序', trigger: 'change' }],
  status: [{ required: true, message: '请选择状态', trigger: 'change' }]
};

const statusName = (status: string) => ({ '0': '正常', '1': '停用' })[status] ?? status;

const getList = async () => {
  loading.value = true;
  try {
    const res = await listAlgorithmConfigs(queryParams);
    configList.value = res.rows;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
};

/** 只列出已完成训练（有 best.pt）的场景，供算法绑定。 */
const loadSceneOptions = async () => {
  try {
    const res = await listSceneOptions();
    sceneOptions.value = (res.data ?? []).filter((item) => item.hasWeights);
  } catch {
    sceneOptions.value = [];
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

const handleSelectionChange = (rows: AlgorithmConfigVO[]) => {
  selectedIds.value = rows.map((row) => row.id);
};

const resetForm = () => {
  formRef.value?.resetFields();
  Object.assign(form, {
    id: undefined,
    name: '',
    description: '',
    sceneId: undefined,
    confidence: undefined,
    iou: undefined,
    imgsz: 640,
    labelIds: [],
    labelGroupIds: [],
    status: '0',
    orderNum: 1
  });
};

/** 切换场景后清空已选类别，避免提交不属于该场景的 labelId。 */
const handleSceneChange = () => {
  form.labelIds = [];
  form.labelGroupIds = [];
};

const handleAdd = async () => {
  await loadSceneOptions();
  resetForm();
  dialog.title = '添加算法配置';
  dialog.visible = true;
};

const handleUpdate = async (row: AlgorithmConfigVO) => {
  await loadSceneOptions();
  resetForm();
  const res = await getAlgorithmConfig(row.id);
  const data = res.data;
  Object.assign(form, {
    id: data.id,
    name: data.name,
    description: data.description ?? '',
    sceneId: data.sceneId,
    confidence: data.confidence,
    iou: data.iou,
    imgsz: data.imgsz ?? 640,
    labelIds: [...(data.labelIds || [])],
    labelGroupIds: data.labelGroupIds || [],
    status: data.status,
    orderNum: data.orderNum
  });
  dialog.title = '修改算法配置';
  dialog.visible = true;
};

const handleToolbarUpdate = () => {
  const row = configList.value.find((item) => String(item.id) === String(selectedIds.value[0]));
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
      const payload = { ...form, labelIds: [...form.labelIds] };
      if (form.id === undefined) await addAlgorithmConfig(payload);
      else await updateAlgorithmConfig(payload);
      proxy?.$modal.msgSuccess(form.id === undefined ? '新增成功' : '修改成功');
      dialog.visible = false;
      await getList();
    } finally {
      buttonLoading.value = false;
    }
  });
};

const handleDelete = async (row?: AlgorithmConfigVO) => {
  const ids = row ? [row.id] : selectedIds.value;
  if (!ids.length) return;
  try {
    await proxy?.$modal.confirm(`是否确认删除选中的 ${ids.length} 个算法配置？`);
  } catch {
    return;
  }
  try {
    await deleteAlgorithmConfigs(ids);
    proxy?.$modal.msgSuccess('删除成功');
    await getList();
  } catch (e: any) {
    proxy?.$modal.alertWarning(e?.message || '删除失败，请稍后重试');
  }
};

const handleStatusChange = async (row: AlgorithmConfigVO, status: string) => {
  const action = status === '0' ? '启用' : '停用';
  await proxy?.$modal.confirm(`是否确认${action}算法配置“${row.name}”？`);
  await updateAlgorithmConfig({ ...row, status });
  proxy?.$modal.msgSuccess(`${action}成功`);
  await getList();
};

onMounted(() => {
  void getList();
  void loadSceneOptions();
});
</script>

<style scoped lang="scss">
.algorithm-config-page {
  padding: 18px;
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

.tag-list {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px;
}

.group-tag {
  margin: 0;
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

@media (max-width: 720px) {
  .algorithm-config-page {
    padding: 10px;
  }
}
</style>
