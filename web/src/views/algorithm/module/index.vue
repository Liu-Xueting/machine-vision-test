<template>
  <div class="algorithm-page">
    <header class="page-heading">
      <div>
        <p class="eyebrow">YOLO MODEL WORKSPACE</p>
        <h1>{{ title }}</h1>
        <p class="description">{{ description }}</p>
      </div>
      <el-tag effect="dark" type="info">框架已就绪</el-tag>
    </header>

    <section class="overview-grid">
      <article v-for="item in overview" :key="item.label" class="overview-card">
        <span class="card-index">{{ item.index }}</span>
        <p>{{ item.label }}</p>
        <strong>待接入</strong>
      </article>
    </section>

    <section class="workspace-card">
      <div class="section-heading">
        <div>
          <h2>{{ title }}工作区</h2>
          <p>登录、角色权限和动态菜单由平台基础框架提供。</p>
        </div>
        <el-tag effect="plain" type="warning">业务需求待确认</el-tag>
      </div>
      <el-empty description="页面骨架已创建，具体业务流程将在需求明确后接入" :image-size="112" />
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useRoute } from 'vue-router';

const route = useRoute();

const descriptions: Record<string, string> = {
  算法模型: '集中管理训练模型与版本，后续可接入 YOLO 模型配置。',
  训练数据: '为训练流程预留数据集、数据版本与标注管理入口。',
  目标标签: '为目标类别和标注规范预留统一管理入口。',
  标签分组: '按项目或训练场景组织目标标签。',
  大模型训练: '为训练参数配置、任务调度与结果追踪预留工作区。'
};

const title = computed(() => String(route.meta.title ?? '算法训练'));
const description = computed(() => descriptions[title.value] ?? 'YOLO 模型训练平台工作区。');
const overview = [
  { index: '01', label: '模型配置' },
  { index: '02', label: '训练数据' },
  { index: '03', label: '训练流程' }
];
</script>

<style scoped lang="scss">
.algorithm-page {
  min-height: calc(100vh - 116px);
  padding: 28px;
  color: #e6f4ff;
  background:
    radial-gradient(ellipse at 86% 0%, rgb(10 111 176 / 22%), transparent 34%), linear-gradient(145deg, #061936 0%, #08244a 58%, #071b39 100%);
  border: 1px solid rgb(42 144 205 / 28%);
  border-radius: 10px;
}

.page-heading,
.section-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
}

.eyebrow {
  margin: 0 0 10px;
  color: #46c7f5;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.18em;
}

h1,
h2,
p {
  margin-top: 0;
}

h1 {
  margin-bottom: 8px;
  font-size: 28px;
}

.description,
.section-heading p {
  margin-bottom: 0;
  color: #91b5d3;
}

.overview-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  margin: 28px 0;
}

.overview-card,
.workspace-card {
  background: rgb(14 48 83 / 78%);
  border: 1px solid rgb(54 132 183 / 36%);
  border-radius: 8px;
}

.overview-card {
  position: relative;
  min-height: 126px;
  padding: 20px;
}

.card-index {
  color: #42c8f7;
  font-size: 12px;
  letter-spacing: 0.08em;
}

.overview-card p {
  margin: 14px 0 6px;
  color: #a7c7df;
}

.overview-card strong {
  font-size: 18px;
  font-weight: 600;
}

.workspace-card {
  min-height: 300px;
  padding: 24px;
}

.section-heading {
  align-items: center;
}

.section-heading h2 {
  margin-bottom: 8px;
  font-size: 18px;
}

:deep(.el-empty__description p) {
  color: #91b5d3;
}

@media (max-width: 760px) {
  .algorithm-page {
    padding: 18px;
  }

  .overview-grid {
    grid-template-columns: 1fr;
  }

  .section-heading {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
