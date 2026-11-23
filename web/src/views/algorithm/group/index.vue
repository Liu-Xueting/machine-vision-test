<template>
  <div class="algorithm-data-page">
    <div v-show="showSearch" class="search-panel">
      <el-form ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="名称" prop="name">
          <el-input v-model="queryParams.name" clearable placeholder="请输入名称" @keyup.enter="handleQuery" />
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
          <el-button v-hasPermi="['algorithm:group:add']" type="primary" icon="Plus" @click="handleAdd">新增</el-button>
          <el-button v-hasPermi="['algorithm:group:edit']" type="success" icon="Edit" :disabled="single" @click="handleUpdate()"> 修改 </el-button>
          <el-button v-hasPermi="['algorithm:group:remove']" type="danger" icon="Delete" :disabled="multiple" @click="handleDelete()">
            删除
          </el-button>
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table v-loading="loading" :data="groupList" row-key="id" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="56" align="center" />
        <el-table-column label="显示排序" prop="orderNum" width="130" />
        <el-table-column label="名称" prop="name" min-width="180" />
        <el-table-column label="标签" min-width="400">
          <template #default="{ row }">
            <div class="tag-list">
              <el-tag
                v-for="label in row.labels"
                :key="label.id"
                class="label-chip"
                effect="dark"
                :style="{ backgroundColor: label.color, borderColor: label.color }"
              >
                {{ label.name }}
              </el-tag>
              <span v-if="!row.labels?.length" class="empty-labels">暂无关联标签</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-hasPermi="['algorithm:group:edit']" link type="primary" icon="Edit" @click="handleUpdate(row)">修改</el-button>
            <el-button v-hasPermi="['algorithm:group:remove']" link type="primary" icon="Delete" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无标签组数据" />
        </template>
      </el-table>

      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="dialog.visible" :title="dialog.title" width="680px" append-to-body @closed="resetForm">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="100px">
        <el-form-item label="名称" prop="name" required>
          <el-input v-model="form.name" maxlength="50" placeholder="请输入名称" />
        </el-form-item>
        <el-form-item label="标签" prop="labelIds">
          <el-select
            v-model="form.labelIds"
            multiple
            filterable
            clearable
            collapse-tags
            collapse-tags-tooltip
            placeholder="请选择标签"
            class="full-width"
          >
            <el-option v-for="label in availableLabels" :key="label.id" :label="label.name" :value="label.id">
              <span>{{ label.name }}</span>
              <el-tag class="option-chip" size="small" effect="dark" :style="{ backgroundColor: label.color, borderColor: label.color }">
                {{ label.value }}
              </el-tag>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item label="显示顺序" prop="orderNum" required>
          <el-input-number v-model="form.orderNum" :min="0" :max="9999" controls-position="right" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="dialog-footer">
          <el-button :loading="buttonLoading" type="primary" @click="submitForm">确 定</el-button>
          <el-button @click="dialog.visible = false">取 消</el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import {
  addTargetLabelGroup,
  deleteTargetLabelGroups,
  getTargetLabelGroup,
  listTargetLabelGroups,
  listTargetLabelOptions,
  updateTargetLabelGroup
} from '@/api/algorithm/label';
import type { TargetLabelGroupForm, TargetLabelGroupQuery, TargetLabelGroupVO, TargetLabelVO } from '@/api/algorithm/label/types';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;
const showSearch = ref(true);
const loading = ref(false);
const buttonLoading = ref(false);
const single = ref(true);
const multiple = ref(true);
const total = ref(0);
const groupList = ref<TargetLabelGroupVO[]>([]);
const availableLabels = ref<TargetLabelVO[]>([]);
const selectedIds = ref<Array<number | string>>([]);
const queryFormRef = ref<ElFormInstance>();
const formRef = ref<ElFormInstance>();
const dialog = reactive<DialogOption>({ visible: false, title: '' });
const queryParams = reactive<TargetLabelGroupQuery>({ pageNum: 1, pageSize: 10, name: '' });
const form = reactive<TargetLabelGroupForm>({ name: '', orderNum: 0, labelIds: [] });
const rules: ElFormRules = {
  name: [{ required: true, message: '请输入名称', trigger: 'blur' }],
  orderNum: [{ required: true, message: '请输入显示顺序', trigger: 'change' }]
};

const getList = async () => {
  loading.value = true;
  try {
    const res = await listTargetLabelGroups(queryParams);
    groupList.value = res.rows;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
};

const getLabelOptions = async () => {
  const res = await listTargetLabelOptions();
  availableLabels.value = res.data;
};

const handleQuery = () => {
  queryParams.pageNum = 1;
  void getList();
};

const resetQuery = () => {
  queryFormRef.value?.resetFields();
  handleQuery();
};

const handleSelectionChange = (selection: TargetLabelGroupVO[]) => {
  selectedIds.value = selection.map((item) => item.id);
  single.value = selection.length !== 1;
  multiple.value = selection.length === 0;
};

const resetForm = () => {
  formRef.value?.resetFields();
  Object.assign(form, { id: undefined, name: '', orderNum: 0, labelIds: [] });
};

const handleAdd = async () => {
  resetForm();
  await getLabelOptions();
  dialog.title = '添加标签组';
  dialog.visible = true;
};

const handleUpdate = async (row?: TargetLabelGroupVO) => {
  const id = row?.id ?? selectedIds.value[0];
  if (id === undefined) return;
  resetForm();
  await getLabelOptions();
  const res = await getTargetLabelGroup(id);
  Object.assign(form, res.data);
  dialog.title = '修改标签组';
  dialog.visible = true;
};

const submitForm = async () => {
  if (!formRef.value) return;
  await formRef.value.validate(async (valid) => {
    if (!valid) return;
    buttonLoading.value = true;
    try {
      if (form.id !== undefined) {
        await updateTargetLabelGroup(form);
      } else {
        await addTargetLabelGroup(form);
      }
      proxy?.$modal.msgSuccess(form.id === undefined ? '新增成功' : '修改成功');
      dialog.visible = false;
      await getList();
    } finally {
      buttonLoading.value = false;
    }
  });
};

const handleDelete = async (row?: TargetLabelGroupVO) => {
  const ids = row ? [row.id] : selectedIds.value;
  if (!ids.length) return;
  try {
    await proxy?.$modal.confirm(`是否确认删除选中的 ${ids.length} 个标签组？组内标签会保留并解除分组。`);
  } catch {
    return;
  }
  try {
    await deleteTargetLabelGroups(ids);
    proxy?.$modal.msgSuccess('删除成功');
    await getList();
  } catch (e: any) {
    proxy?.$modal.alertWarning(e?.message || '删除失败，请稍后重试');
  }
};

onMounted(() => {
  void getList();
});
</script>

<style scoped lang="scss">
.algorithm-data-page {
  min-height: calc(100vh - 116px);
  padding: 18px;
  color: #e6f4ff;
  border: 1px solid rgb(42 144 205 / 28%);
  border-radius: 8px;
}

.search-panel,
.table-panel {
  background: rgba(4, 29, 53, 0.78);
  border: 1px solid rgb(54 132 183 / 36%);
  border-radius: 6px;
}

.search-panel {
  margin-bottom: 14px;
  padding: 18px 18px 0;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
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
  gap: 8px;
  padding: 5px 0;
}

.label-chip {
  margin: 0;
}

.empty-labels {
  color: #91b5d3;
}

.full-width {
  width: 100%;
}

.option-chip {
  float: right;
  margin-top: 5px;
}

.table-panel :deep(.el-table),
.table-panel :deep(.el-table tr),
.table-panel :deep(.el-table th.el-table__cell) {
  color: #e6f4ff;
  background-color: #101826;
}

.table-panel :deep(.el-table td.el-table__cell),
.table-panel :deep(.el-table th.el-table__cell.is-leaf),
.table-panel :deep(.el-table--border .el-table__inner-wrapper::after) {
  border-color: rgb(75 155 201 / 32%);
}

.table-panel :deep(.el-table__body tr:hover > td.el-table__cell) {
  background-color: #285077;
}

@media (max-width: 720px) {
  .algorithm-data-page {
    padding: 10px;
  }

  .toolbar {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
