<template>
  <div class="algorithm-video-page">
    <div class="search-panel">
      <el-form v-show="showSearch" ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="视频源名称" prop="name">
          <el-input v-model="queryParams.name" clearable placeholder="请输入视频源名称" class="search-input" @keyup.enter="handleQuery" />
        </el-form-item>
        <el-form-item label="状态" prop="status">
          <el-select v-model="queryParams.status" clearable placeholder="全部状态" class="search-select">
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
          <el-button v-hasPermi="['algorithm:video:add']" type="primary" icon="Plus" @click="handleAdd">新增</el-button>
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table v-loading="loading" :data="videoList" row-key="id">
        <el-table-column label="显示排序" prop="orderNum" width="90" align="center" />
        <el-table-column label="视频源名称" prop="name" min-width="140" show-overflow-tooltip />
        <el-table-column label="取流方式" width="130" align="center">
          <template #default="{ row }">
            <el-tag :type="row.sourceType === 'rtsp' ? 'primary' : 'success'">{{ sourceTypeLabel(row.sourceType) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="取流码流" width="110" align="center">
          <template #default="{ row }">
            <span v-if="row.sourceType === 'rtsp'">{{ row.streamType === 'sub' ? '子码流' : '主码流' }}</span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="取流地址" min-width="260" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.sourceType === 'rtsp'">{{ activeUrl(row) }}</span>
            <span v-else class="muted">首页浏览器摄像头</span>
          </template>
        </el-table-column>
        <el-table-column label="抽帧间隔" width="120" align="center">
          <template #default="{ row }">{{ formatInterval(row.frameIntervalMs) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="row.status === '0' ? 'success' : 'info'">{{ row.status === '0' ? '正常' : '停用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-hasPermi="['algorithm:video:edit']" link type="primary" @click="handleUpdate(row)">编辑</el-button>
            <el-button v-hasPermi="['algorithm:video:remove']" link type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无视频源" /></template>
      </el-table>
      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="dialog.visible" :title="dialog.title" width="620px" append-to-body @closed="resetForm">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="110px">
        <el-form-item label="视频源名称" prop="name">
          <el-input v-model="form.name" maxlength="100" placeholder="请输入视频源名称" />
        </el-form-item>
        <el-form-item label="取流方式" prop="sourceType">
          <el-radio-group v-model="form.sourceType">
            <el-radio value="rtsp">摄像头取流（RTSP）</el-radio>
            <el-radio value="local">本地摄像头取流</el-radio>
          </el-radio-group>
        </el-form-item>

        <template v-if="form.sourceType === 'rtsp'">
          <el-form-item label="主码流地址" prop="mainUrl">
            <el-input v-model="form.mainUrl" placeholder="rtsp://账号:密码@IP/Streaming/Channels/101（也支持 rtmp:// 或 http(s):// 中转地址）" />
          </el-form-item>
          <el-form-item label="子码流地址" prop="subUrl">
            <el-input v-model="form.subUrl" placeholder="rtsp://账号:密码@IP/Streaming/Channels/102（也支持 rtmp:// 或 http(s):// 中转地址）" />
          </el-form-item>
          <el-form-item label="实际取流" prop="streamType">
            <el-radio-group v-model="form.streamType">
              <el-radio value="sub">子码流（分辨率低，推理更快）</el-radio>
              <el-radio value="main">主码流（分辨率高，细节更清晰）</el-radio>
            </el-radio-group>
          </el-form-item>
        </template>
        <el-alert v-else type="info" :closable="false" show-icon class="local-hint">
          本地摄像头由首页浏览器直接取流，服务端只保存抽帧间隔等配置。
        </el-alert>

        <el-form-item label="抽帧间隔" prop="frameIntervalMs">
          <el-input-number v-model="form.frameIntervalMs" :min="100" :max="60000" :step="100" controls-position="right" />
          <span class="muted interval-hint">毫秒（约 {{ formatFps(form.frameIntervalMs) }} 帧/秒推理）</span>
        </el-form-item>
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
  </div>
</template>

<script setup lang="ts" name="AlgorithmVideo">
import { getCurrentInstance, onMounted, reactive, ref } from 'vue';
import type { ComponentInternalInstance } from 'vue';
import type { FormInstance, FormRules } from 'element-plus';
import { addVideoSource, delVideoSource, listVideoSource, updateVideoSource } from '@/api/algorithm/video';
import type { VideoSourceForm, VideoSourceQuery, VideoSourceType, VideoSourceVO } from '@/api/algorithm/video/types';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;

const showSearch = ref(true);
const loading = ref(false);
const buttonLoading = ref(false);
const total = ref(0);
const videoList = ref<VideoSourceVO[]>([]);
const queryFormRef = ref<FormInstance>();
const formRef = ref<FormInstance>();

const queryParams = reactive<VideoSourceQuery>({ pageNum: 1, pageSize: 10, name: undefined, status: undefined });

const defaultForm = (): VideoSourceForm => ({
  name: '',
  sourceType: 'rtsp',
  mainUrl: '',
  subUrl: '',
  streamType: 'sub',
  frameIntervalMs: 200,
  orderNum: 0
});
const form = ref<VideoSourceForm>(defaultForm());
const dialog = reactive({ visible: false, title: '' });

const rules: FormRules = {
  name: [{ required: true, message: '请输入视频源名称', trigger: 'blur' }],
  sourceType: [{ required: true, message: '请选择取流方式', trigger: 'change' }],
  frameIntervalMs: [{ required: true, message: '请设置抽帧间隔', trigger: 'change' }]
};

const sourceTypeLabel = (type: VideoSourceType) => (type === 'rtsp' ? '摄像头取流' : '本地摄像头');
const activeUrl = (row: VideoSourceVO) => (row.streamType === 'sub' ? row.subUrl : row.mainUrl) || '—';
const formatInterval = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(ms % 1000 === 0 ? 0 : 1)} 秒` : `${ms} 毫秒`);
const formatFps = (ms: number) => (ms > 0 ? (1000 / ms).toFixed(1) : '0');

const getList = async () => {
  loading.value = true;
  try {
    const res = await listVideoSource(queryParams);
    videoList.value = res.rows;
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
  handleQuery();
};

const resetForm = () => {
  form.value = defaultForm();
  formRef.value?.clearValidate();
};

const handleAdd = () => {
  resetForm();
  dialog.title = '新增视频源';
  dialog.visible = true;
};

const handleUpdate = (row: VideoSourceVO) => {
  form.value = {
    id: row.id,
    name: row.name,
    sourceType: row.sourceType,
    mainUrl: row.mainUrl ?? '',
    subUrl: row.subUrl ?? '',
    streamType: row.streamType ?? 'sub',
    frameIntervalMs: row.frameIntervalMs,
    orderNum: row.orderNum,
    status: row.status
  };
  dialog.title = '编辑视频源';
  dialog.visible = true;
};

const submitForm = async () => {
  const valid = await formRef.value?.validate().catch(() => false);
  if (!valid) return;
  buttonLoading.value = true;
  try {
    if (form.value.id !== undefined) {
      await updateVideoSource(form.value);
      proxy?.$modal.msgSuccess('修改成功');
    } else {
      await addVideoSource(form.value);
      proxy?.$modal.msgSuccess('新增成功');
    }
  } catch {
    return; // 业务错误已由请求拦截器提示，保留表单内容便于修改
  } finally {
    buttonLoading.value = false;
  }
  dialog.visible = false;
  await getList();
};

const handleDelete = async (row: VideoSourceVO) => {
  try {
    await proxy?.$modal.confirm(`确认删除视频源“${row.name}”吗？正在取流的视频源将被停止。`);
  } catch {
    return;
  }
  try {
    await delVideoSource([row.id]);
  } catch {
    return; // 业务错误已由请求拦截器提示
  }
  proxy?.$modal.msgSuccess('删除成功');
  await getList();
};

onMounted(() => {
  void getList();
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
  width: 160px;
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

.local-hint {
  margin-bottom: 18px;
}

.interval-hint {
  margin-left: 12px;
}
</style>
