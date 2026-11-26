<template>
  <div v-if="annotationDataset" class="annotation-page">
    <header class="annotation-header">
      <div class="annotation-header-brand">
        <el-button class="back-button" :disabled="annotationSaving" icon="ArrowLeft" circle @click="handleAnnotationBack" />
        <div class="brand-copy">
          <strong>数据标注</strong>
          <span>{{ annotationDataset.name }}</span>
        </div>
      </div>
      <div class="annotation-header-main">
        <div class="annotation-selection">
          <el-select v-model="selectedLabelId" filterable placeholder="选择标签" class="annotation-label-select">
            <el-option v-for="label in annotationDataset.labels" :key="label.id" :label="label.name" :value="label.id">
              <span class="label-option">
                <i :style="{ backgroundColor: label.color || '#35d5ff' }" />
                {{ label.name }}
              </span>
            </el-option>
          </el-select>
          <el-button class="quick-next" :disabled="annotationSaving || !currentImage" icon="Plus" title="标注当前图片" @click="enableDrawing" />
          <div class="annotation-page-nav">
            <el-button
              class="nav-button"
              :disabled="(imagePage - 1) * imagePageSize + currentImageIndex <= 0 || imagesLoading || annotationSaving"
              icon="ArrowLeft"
              @click="moveImage(-1)"
            >
              上一张
            </el-button>
            <span>{{ imageTotal ? (imagePage - 1) * imagePageSize + currentImageIndex + 1 : 0 }} / {{ imageTotal }}</span>
            <el-button
              class="nav-button"
              :disabled="(imagePage - 1) * imagePageSize + currentImageIndex >= imageTotal - 1 || imagesLoading || annotationSaving"
              icon="ArrowRight"
              @click="moveImage(1)"
            >
              下一页
            </el-button>
          </div>
        </div>
        <div class="annotation-header-actions">
          <el-button class="icon-action" :disabled="!currentImage" title="刷新当前图片" icon="Refresh" @click="reloadCurrentImage" />
          <el-tooltip content="根据所选标签进行开放词汇检测；结果添加到当前草稿，不会自动保存">
            <el-button
              v-hasPermi="['algorithm:dataset:edit']"
              class="ai-action"
              type="primary"
              icon="MagicStick"
              :disabled="
                !currentImage || !annotationDataset.labels.length || preannotationLoading || annotationSaving || imageLoading || annotationLoading
              "
              :loading="preannotationLoading"
              @click="runAiPreannotation"
            >
              AI预标注
            </el-button>
          </el-tooltip>
          <el-tooltip content="只把未标注的图片提交给 AI 逐图预标注并直接保存，已标注图片不传输也不处理，数据集较大时耗时较长">
            <el-button
              v-hasPermi="['algorithm:dataset:edit']"
              class="ai-action"
              type="primary"
              icon="Files"
              :disabled="!annotationDataset.labels.length || batchPreannotationLoading || preannotationLoading || annotationSaving || imagesLoading"
              :loading="batchPreannotationLoading"
              @click="runBatchAiPreannotation"
            >
              批量预标注
            </el-button>
          </el-tooltip>
          <el-button
            v-hasPermi="['algorithm:dataset:edit']"
            class="save-action"
            type="primary"
            icon="Check"
            :disabled="!annotationsDirty || annotationSaving"
            :loading="annotationSaving"
            @click="saveAnnotations()"
          >
            保存
          </el-button>
        </div>
      </div>
    </header>

    <div class="annotation-content">
      <aside ref="imageListRef" v-loading="imagesLoading" class="annotation-image-list">
        <div
          v-for="(image, index) in images"
          :key="image.imagePath"
          class="image-list-item-wrap"
          :class="{ 'has-selection': selectedImagePaths.includes(image.imagePath) }"
        >
          <button
            type="button"
            :disabled="annotationSaving"
            class="image-list-item"
            :class="{ active: currentImage?.imagePath === image.imagePath }"
            @click="selectImage(image)"
          >
            <span class="image-list-index">{{ (imagePage - 1) * imagePageSize + index + 1 }}</span>
            <span class="thumbnail-frame" :data-image-path="image.imagePath">
              <img v-if="thumbnailUrls[image.imagePath]" :src="thumbnailUrls[image.imagePath]" :alt="image.name" />
              <span v-else class="thumbnail-placeholder">IMG</span>
            </span>
            <span class="image-list-copy">
              <span class="image-list-name" :title="image.name">{{ image.name }}</span>
              <span class="image-list-status" :class="{ annotated: getImageAnnotationCount(image) > 0 }">{{ getImageAnnotationStatus(image) }}</span>
            </span>
            <span class="image-list-progress"><i /></span>
          </button>
          <!-- 删除控件浮层：绝对定位，不占用原列表项的网格列 -->
          <div class="image-list-actions">
            <el-checkbox
              class="image-list-check"
              :model-value="selectedImagePaths.includes(image.imagePath)"
              @change="(val: boolean) => toggleImageSelection(image.imagePath, val)"
            />
            <el-button
              class="image-list-delete"
              link
              type="danger"
              :disabled="annotationSaving || imageDeleting"
              title="删除此图片"
              @click="deleteSingleImage(image)"
            >
              <el-icon><Delete /></el-icon>
            </el-button>
          </div>
        </div>
        <el-empty v-if="!imagesLoading && !images.length" description="数据集内没有图片" :image-size="80" />
        <el-pagination
          v-if="imageTotal > imagePageSize"
          small
          layout="prev, pager, next"
          :current-page="imagePage"
          :page-size="imagePageSize"
          :total="imageTotal"
          :disabled="annotationSaving"
          @current-change="changeImagePage"
        />
      </aside>

      <main v-loading="imageLoading || annotationLoading" class="annotation-main">
        <div class="annotation-toolbar">
          <div class="annotation-tools-left">
            <el-tooltip content="撤销 (Ctrl+Z)">
              <el-button class="canvas-tool" :disabled="!canUndo || annotationSaving" icon="RefreshLeft" @click="undoAnnotation" />
            </el-tooltip>
            <el-tooltip content="重做 (Ctrl+Shift+Z)">
              <el-button class="canvas-tool" :disabled="!canRedo || annotationSaving" icon="RefreshRight" @click="redoAnnotation" />
            </el-tooltip>
            <span class="toolbar-divider" />
            <el-button
              v-hasPermi="['algorithm:dataset:edit']"
              class="draw-action"
              :class="{ active: drawingMode }"
              :disabled="!annotationDataset.labels.length || selectedLabelId === undefined || annotationSaving"
              icon="Crop"
              @click="toggleDrawingMode"
            >
              {{ drawingMode ? '标注中' : '标注' }}
            </el-button>
            <el-button
              v-hasPermi="['algorithm:dataset:edit']"
              class="canvas-tool"
              :disabled="selectedAnnotationId === undefined || annotationSaving"
              icon="Delete"
              title="删除选中标注"
              @click="removeSelectedAnnotation"
            />
            <span class="toolbar-divider" />
            <el-tooltip :content="selectedImagePaths.length ? `删除选中的 ${selectedImagePaths.length} 张图片` : '先在左侧勾选要删除的图片'">
              <el-button
                v-hasPermi="['algorithm:dataset:edit']"
                class="canvas-tool"
                :disabled="selectedImagePaths.length === 0 || annotationSaving || imageDeleting"
                icon="Remove"
                @click="batchDeleteImages"
              />
            </el-tooltip>
            <span class="annotation-hint">{{ drawingMode ? '在图片上拖动绘制，拖动控制点调整' : '选择标签后绘制目标框' }}</span>
          </div>
          <div class="annotation-tools-right">
            <span class="zoom-label">缩放</span>
            <el-button class="canvas-tool zoom-step" :disabled="imageZoom <= 0.5" title="缩小" @click="changeImageZoom(-0.1)">−</el-button>
            <el-button class="canvas-tool zoom-step" :disabled="imageZoom >= 1.5" title="放大" @click="changeImageZoom(0.1)">+</el-button>
            <span class="zoom-percent">{{ Math.round(imageZoom * 100) }}%</span>
            <el-button class="fit-action" @click="imageZoom = 0.75">适应</el-button>
          </div>
        </div>

        <div
          ref="imageStageRef"
          class="annotation-image-stage"
          :class="{ 'drawing-active': drawingMode }"
          @pointermove="handleStagePointerMove"
          @pointerleave="stagePointerPosition = undefined"
          @wheel.prevent="handleStageWheel"
        >
          <img
            v-if="imageUrl && currentImage"
            :key="currentImage.imagePath"
            :src="imageUrl"
            class="annotation-image"
            alt="待标注图片"
            draggable="false"
            @load="handleImageLoad"
          />
          <div v-if="drawingMode" class="coordinate-readout">
            ID: {{ (imagePage - 1) * imagePageSize + currentImageIndex + 1 }}, W: {{ imageWidth }}, H: {{ imageHeight }}, X:
            {{ stagePointerPosition?.imageX ?? '--' }}, Y: {{ stagePointerPosition?.imageY ?? '--' }}, Z: {{ Math.round(imageZoom * 100) }}%
          </div>
          <div v-if="drawingMode && stagePointerPosition" class="annotation-crosshair" aria-hidden="true">
            <span class="crosshair-line crosshair-vertical" :style="{ left: `${stagePointerPosition.stageX}px` }" />
            <span class="crosshair-line crosshair-horizontal" :style="{ top: `${stagePointerPosition.stageY}px` }" />
          </div>
          <div v-if="drawingMode" class="draw-overlay-hint">点击起点，移动预览区域，再次点击确定标注框</div>
          <div
            v-for="annotation in annotationLabelOverlays"
            :key="annotation.id"
            class="annotation-label-badge"
            :style="{ left: `${annotation.left}px`, top: `${annotation.top}px`, '--annotation-label-color': annotation.color }"
          >
            {{ annotation.label }}
          </div>
          <div v-if="!currentImage && !imagesLoading" class="empty-stage">
            <el-empty description="请导入包含图片的 ZIP 压缩包" />
          </div>
          <div class="canvas-watermark">YOLO DATA ANNOTATION</div>
        </div>

        <footer class="annotation-statusbar">
          <div class="status-image-count">
            <span>图片</span>
            <strong>{{ imageTotal ? (imagePage - 1) * imagePageSize + currentImageIndex + 1 : 0 }} / {{ imageTotal }}</strong>
          </div>
          <span class="status-divider" />
          <span
            ><i class="status-dot marked" /> 当前图片标注框 <strong>{{ currentAnnotations.length }}</strong></span
          >
          <span class="image-dimensions">{{ imageWidth }} × {{ imageHeight }}</span>
          <span class="status-spacer" />
          <span v-if="annotationsDirty" class="unsaved-status">有未保存的更改</span>
          <span v-else class="saved-status">标注已同步</span>
        </footer>
      </main>
    </div>
  </div>

  <div v-else class="algorithm-data-page">
    <div v-show="showSearch" class="search-panel">
      <el-form ref="queryFormRef" :model="queryParams" inline>
        <el-form-item label="标签" prop="labelId">
          <el-select v-model="queryParams.labelId" clearable filterable placeholder="请选择标签" class="search-select">
            <el-option v-for="label in labelOptions" :key="label.id" :label="label.name" :value="label.id" />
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
          <el-button v-hasPermi="['algorithm:dataset:add']" type="primary" icon="Plus" @click="handleAdd">新增</el-button>
          <el-button v-hasPermi="['algorithm:dataset:edit']" type="success" icon="Edit" :disabled="single" @click="handleUpdate()"> 修改 </el-button>
          <el-button v-hasPermi="['algorithm:dataset:remove']" type="danger" icon="Delete" :disabled="multiple" @click="handleDelete()">
            删除
          </el-button>
          <el-button v-hasPermi="['algorithm:dataset:import']" type="primary" plain icon="Upload" @click="openImport()">导入</el-button>
          <el-dropdown v-hasPermi="['algorithm:dataset:export']" @command="handleExport">
            <el-button type="warning" plain icon="Download"
              >导出<el-icon class="el-icon--right"><ArrowDown /></el-icon
            ></el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="selected" :disabled="multiple">导出选中</el-dropdown-item>
                <el-dropdown-item command="all">导出全部</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <right-toolbar v-model:show-search="showSearch" @query-table="getList" />
      </div>

      <el-table ref="tableRef" v-loading="loading" :data="datasetList" row-key="id" @selection-change="handleSelectionChange">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="dataset-detail">
              <span><strong>图片总数：</strong>{{ row.imageCount }}</span>
              <span><strong>描述：</strong>{{ row.description || '暂无描述' }}</span>
              <span><strong>ZIP：</strong>{{ row.imageCount > 0 ? '已导入' : '未导入' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column type="selection" width="56" align="center" />
        <el-table-column label="显示排序" prop="orderNum" width="100" />
        <el-table-column label="名称" prop="name" min-width="180" show-overflow-tooltip />
        <el-table-column label="描述" prop="description" min-width="180" show-overflow-tooltip />
        <el-table-column label="标签" min-width="200">
          <template #default="{ row }">
            <div class="tag-list">
              <el-tag v-for="label in row.labels" :key="label.id" effect="dark" :style="{ backgroundColor: label.color, borderColor: label.color }">
                {{ label.name }}
              </el-tag>
              <span v-if="!row.labels?.length" class="empty-labels">未设置</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="总数" prop="imageCount" width="90" align="center" />
        <el-table-column label="素材类型" width="110" align="center">
          <template #default="{ row }">
            <el-tag effect="plain" :type="row.dataType === 'large' ? 'success' : 'primary'">
              {{ row.dataType === 'large' ? '大模型' : '小模型' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" min-width="340" align="center" fixed="right">
          <template #default="{ row }">
            <el-button v-hasPermi="['algorithm:dataset:edit']" link type="primary" icon="Edit" @click="handleUpdate(row)">修改</el-button>
            <el-button v-hasPermi="['algorithm:dataset:remove']" link type="primary" icon="Delete" @click="handleDelete(row)">删除</el-button>
            <el-button v-hasPermi="['algorithm:dataset:import']" link type="primary" icon="Upload" @click="openImport(row)">导入</el-button>
            <el-button v-hasPermi="['algorithm:dataset:edit']" link type="primary" icon="PriceTag" @click="openLabels(row)">标签替换</el-button>
            <el-button v-hasPermi="['algorithm:dataset:query']" link type="primary" icon="DArrowRight" @click="openAnnotation(row)">详情</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无训练数据" />
        </template>
      </el-table>

      <pagination v-show="total > 0" v-model:page="queryParams.pageNum" v-model:limit="queryParams.pageSize" :total="total" @pagination="getList" />
    </div>

    <el-dialog v-model="formDialog.visible" :title="formDialog.title" width="680px" append-to-body @closed="resetForm">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="100px">
        <el-form-item label="名称" prop="name" required>
          <el-input v-model="form.name" maxlength="100" show-word-limit placeholder="请输入数据集名称" />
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
            <el-option v-for="label in labelOptions" :key="label.id" :label="label.name" :value="label.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="数据类型" prop="dataType" required>
          <el-select v-model="form.dataType" class="full-width">
            <el-option label="小模型" value="small" />
            <el-option label="大模型" value="large" />
          </el-select>
        </el-form-item>
        <el-form-item label="描述" prop="description">
          <el-input v-model="form.description" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="请输入描述" />
        </el-form-item>
        <el-form-item label="显示顺序" prop="orderNum" required>
          <el-input-number v-model="form.orderNum" :min="0" :max="9999" controls-position="right" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :loading="buttonLoading" type="primary" @click="submitForm">确 定</el-button>
        <el-button @click="formDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="importDialog.visible" title="导入数据集" width="680px" append-to-body @closed="resetImport">
      <el-form label-width="120px">
        <el-form-item label="导入方式">
          <el-select model-value="zip" disabled class="import-mode">
            <el-option label="直接上传压缩包（ZIP）" value="zip" />
          </el-select>
        </el-form-item>
        <el-form-item label="导入到指定数据集">
          <el-switch v-model="importForm.toExisting" />
        </el-form-item>
        <el-form-item v-if="importForm.toExisting" label="指定数据集" required>
          <el-select v-model="importForm.datasetId" filterable placeholder="请选择数据集" class="full-width">
            <el-option v-for="dataset in datasetOptions" :key="dataset.id" :label="dataset.name" :value="dataset.id" />
          </el-select>
        </el-form-item>
        <template v-else>
          <el-form-item label="新数据集名称" required>
            <el-input v-model="importForm.name" maxlength="100" placeholder="选择 ZIP 后自动填入文件名" />
          </el-form-item>
          <el-form-item label="数据类型" required>
            <el-select v-model="importForm.dataType" class="full-width">
              <el-option label="小模型" value="small" />
              <el-option label="大模型" value="large" />
            </el-select>
          </el-form-item>
          <el-form-item label="标签">
            <el-select v-model="importForm.labelIds" multiple filterable clearable collapse-tags class="full-width" placeholder="可选">
              <el-option v-for="label in labelOptions" :key="label.id" :label="label.name" :value="label.id" />
            </el-select>
          </el-form-item>
        </template>
        <el-form-item label="导入文件" required>
          <el-upload
            ref="uploadRef"
            v-model:file-list="uploadFiles"
            :auto-upload="false"
            :limit="1"
            accept=".zip,application/zip"
            drag
            :on-change="handleFileChange"
            :on-remove="handleFileRemove"
          >
            <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
            <div class="el-upload__text">将 ZIP 压缩包拖到此处，或<em>点击选择文件</em></div>
            <template #tip>
              <div class="el-upload__tip">仅支持 ZIP 格式，最大 1 GB；压缩包内需包含图片文件。</div>
            </template>
          </el-upload>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :loading="importLoading || dedupLoading" type="primary" @click="submitImport">确 定</el-button>
        <el-button @click="importDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>

    <!-- 重复图片检测：平铺展示重复图片，勾选要剔除的图片后导入 -->
    <el-dialog
      v-model="dedupDialog.visible"
      class="dedup-dialog"
      title="检测到重复图片"
      width="880px"
      append-to-body
      :close-on-click-modal="false"
      @closed="dedupResult = null"
    >
      <div v-if="dedupResult" class="dedup-summary">
        发现 <strong class="dedup-warn">{{ dedupResult.duplicateCount }}</strong> 张重复图片，勾选要删除的（默认全选）。
        <div class="dedup-batch-actions">
          <el-button link type="primary" @click="dedupSelectAll">全选</el-button>
          <el-button link @click="dedupSelectNone">全不选</el-button>
        </div>
      </div>
      <el-checkbox-group v-if="dedupItems.length" v-model="dedupSelected" class="dedup-items">
        <el-checkbox v-for="item in dedupItems" :key="item.path" :value="item.path" class="dedup-item">
          <div class="dedup-item-card">
            <div class="dedup-item-img-wrap">
              <img v-if="item.thumb" class="dedup-item-img" :src="item.thumb" :alt="item.path" />
              <span v-else class="dedup-item-img-empty">无预览</span>
            </div>
            <div class="dedup-item-name" :title="item.path">{{ item.path }}</div>
          </div>
        </el-checkbox>
      </el-checkbox-group>
      <el-empty v-else description="未发现重复图片" :image-size="60" />
      <template #footer>
        <span class="dedup-footer-tip">已选择删除 {{ dedupSelected.length }} / {{ dedupAllPaths.length }} 张</span>
        <el-button @click="dedupDialog.visible = false">取消导入</el-button>
        <el-button :loading="qualityLoading" type="primary" @click="confirmDedupImport">下一步：质量筛选</el-button>
      </template>
    </el-dialog>

    <!-- 图片质量筛选：分数超阈值的低质量图片，勾选要从导入中剔除的 -->
    <el-dialog
      v-model="qualityDialog.visible"
      class="dedup-dialog"
      title="低质量图片筛选"
      width="880px"
      append-to-body
      :close-on-click-modal="false"
      @closed="qualityResult = null"
    >
      <div v-if="qualityResult" class="dedup-summary">
        共扫描 <strong>{{ qualityResult.totalScanned }}</strong> 张图片，使用 BRISQUE 阈值 <strong>{{ qualityResult.threshold }}</strong
        >，发现 <strong class="dedup-warn">{{ qualityResult.lowCount }}</strong> 张低质量（模糊/失真/噪点高）图片，勾选要剔除的（默认全选）。
        <div class="dedup-batch-actions">
          <el-button link type="primary" @click="qualitySelectAll">全选</el-button>
          <el-button link @click="qualitySelectNone">全不选</el-button>
        </div>
      </div>
      <el-checkbox-group v-if="qualityResult?.images?.length" v-model="qualitySelected" class="dedup-items">
        <el-checkbox v-for="item in qualityResult.images" :key="item.path" :value="item.path" class="dedup-item">
          <div class="dedup-item-card">
            <div class="dedup-item-img-wrap">
              <img v-if="item.thumb" class="dedup-item-img" :src="item.thumb" :alt="item.path" />
              <span v-else class="dedup-item-img-empty">无预览</span>
            </div>
            <div class="dedup-item-name" :title="item.path">{{ item.path }}</div>
            <div class="dedup-item-meta">质量分数 {{ item.score }}</div>
          </div>
        </el-checkbox>
      </el-checkbox-group>
      <el-empty v-else description="未发现低质量图片" :image-size="60" />
      <template #footer>
        <span class="dedup-footer-tip">已选择剔除 {{ qualitySelected.length }} 张</span>
        <el-button @click="qualityDialog.visible = false">取消导入</el-button>
        <el-button :loading="importLoading" type="primary" @click="confirmQualityImport">确认导入</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="labelsDialog.visible" title="标签替换" width="560px" append-to-body>
      <el-form label-width="80px">
        <el-form-item label="数据集">{{ labelsDialog.datasetName }}</el-form-item>
        <el-form-item label="标签">
          <el-select v-model="labelsDialog.labelIds" multiple filterable clearable class="full-width" placeholder="请选择标签">
            <el-option v-for="label in labelOptions" :key="label.id" :label="label.name" :value="label.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :loading="buttonLoading" type="primary" @click="submitLabels">确 定</el-button>
        <el-button @click="labelsDialog.visible = false">取 消</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from 'vue';
import { createImageAnnotator, ShapeType } from '@annotorious/annotorious';
import type { Color, ImageAnnotation, ImageAnnotator, Rectangle } from '@annotorious/annotorious';
import '@annotorious/annotorious/annotorious.css';
import { ElLoading } from 'element-plus';
import type { UploadFile, UploadFiles, UploadInstance, TableInstance } from 'element-plus';
import {
  addYoloDataset,
  deleteYoloDatasetImages,
  deleteYoloDatasets,
  detectDatasetDuplicates,
  detectDatasetLowQuality,
  getYoloDatasetAnnotations,
  getYoloDatasetImage,
  getYoloDataset,
  importYoloDataset,
  listYoloDatasetOptions,
  listYoloDatasets,
  listYoloDatasetImages,
  gsamPreannotateYoloDatasetImage,
  gsamPreannotateYoloDatasetBatch,
  replaceYoloDatasetLabels,
  saveYoloDatasetAnnotations,
  updateYoloDataset
} from '@/api/algorithm/dataset';
import type {
  DatasetDedupVO,
  DatasetQualityVO,
  YoloDatasetAnnotationVO,
  YoloDatasetForm,
  YoloDatasetImageVO,
  YoloDatasetQuery,
  YoloDatasetVO
} from '@/api/algorithm/dataset/types';
import { listTargetLabelOptions } from '@/api/algorithm/label';
import type { TargetLabelVO } from '@/api/algorithm/label/types';

const { proxy } = getCurrentInstance() as ComponentInternalInstance;
const showSearch = ref(true);
const loading = ref(false);
const buttonLoading = ref(false);
const importLoading = ref(false);
const dedupLoading = ref(false);
const dedupDialog = reactive({ visible: false });
const dedupResult = ref<DatasetDedupVO | null>(null);
const dedupSelected = ref<string[]>([]);
// 质量筛选（重复检测之后）
const qualityDialog = reactive({ visible: false });
const qualityLoading = ref(false);
const qualityResult = ref<DatasetQualityVO | null>(null);
const qualitySelected = ref<string[]>([]);
/** 重复检测阶段已决定剔除的路径（进入质量筛选时作为已排除传入） */
const pendingExcluded = ref<string[]>([]);
/**
 * 点击“确定”时固定的导入快照（文件 + 表单）。导入弹窗会在提交后立即关闭，
 * 关闭会触发 resetImport 清空 uploadFile/importForm，所以后续流程只读这份快照。
 */
type ImportSnapshot = { file: File; form: typeof importForm };
let pendingImport: ImportSnapshot | null = null;
/** 全屏 loading：处理期间阻止重复操作，并告知用户正在处理 */
let processingLoading: ReturnType<typeof ElLoading.service> | null = null;
const showProcessing = (text: string) => {
  processingLoading?.close();
  processingLoading = ElLoading.service({ lock: true, text, background: 'rgba(0, 0, 0, 0.6)' });
};
const hideProcessing = () => {
  processingLoading?.close();
  processingLoading = null;
};
/** 所有重复图片路径（新数据集里的图），用于全选/全不选与统计。 */
const dedupAllPaths = computed(() => dedupResult.value?.discardPaths ?? []);
/** 平铺所有分组里的重复图片，弹窗用一个网格直接展示。 */
const dedupItems = computed(() => (dedupResult.value?.groups ?? []).flatMap((group) => group.duplicates ?? []));
const dedupSelectAll = () => {
  dedupSelected.value = [...dedupAllPaths.value];
};
const dedupSelectNone = () => {
  dedupSelected.value = [];
};
const qualityAllPaths = computed(() => qualityResult.value?.lowQualityPaths ?? []);
const qualitySelectAll = () => {
  qualitySelected.value = [...qualityAllPaths.value];
};
const qualitySelectNone = () => {
  qualitySelected.value = [];
};
/** 图片删除：多选路径、单张删除、批量删除 */
const selectedImagePaths = ref<string[]>([]);
const imageDeleting = ref(false);
const single = ref(true);
const multiple = ref(true);
const total = ref(0);
const datasetList = ref<YoloDatasetVO[]>([]);
const datasetOptions = ref<YoloDatasetVO[]>([]);
const labelOptions = ref<TargetLabelVO[]>([]);
const selectedIds = ref<Array<number | string>>([]);
const queryFormRef = ref<ElFormInstance>();
const formRef = ref<ElFormInstance>();
const uploadRef = ref<UploadInstance>();
const tableRef = ref<TableInstance>();
const annotationDataset = ref<YoloDatasetVO | null>(null);
const images = ref<YoloDatasetImageVO[]>([]);
const currentImage = ref<YoloDatasetImageVO>();
const currentAnnotations = ref<YoloDatasetAnnotationVO[]>([]);
const annotationCounts = reactive<Record<string, number>>({});
const thumbnailUrls = reactive<Record<string, string>>({});
const imageUrl = ref('');
const selectedLabelId = ref<number | string>();
const selectedAnnotationId = ref<number | string>();
const imagePage = ref(1);
const imagePageSize = 30;
const imageTotal = ref(0);
const imageWidth = ref(0);
const imageHeight = ref(0);
const imageZoom = ref(0.75);
const stagePointerPosition = ref<{ stageX: number; stageY: number; imageX: number; imageY: number }>();
const imagesLoading = ref(false);
const imageLoading = ref(false);
const annotationLoading = ref(false);
const annotationSaving = ref(false);
const preannotationLoading = ref(false);
const batchPreannotationLoading = ref(false);
const drawingMode = ref(false);
const imageStageRef = ref<HTMLElement>();
const imageListRef = ref<HTMLElement>();
const imageAnnotator = shallowRef<ImageAnnotator>();
const stageLayoutVersion = ref(0);
const annotationSnapshot = ref('');
const undoStack = ref<YoloDatasetAnnotationVO[][]>([]);
const redoStack = ref<YoloDatasetAnnotationVO[][]>([]);
const canUndo = computed(() => undoStack.value.length > 0);
const canRedo = computed(() => redoStack.value.length > 0);
let stageResizeObserver: ResizeObserver | undefined;
let thumbnailObserver: IntersectionObserver | undefined;
const thumbnailRequests = new Set<string>();
let ignoreAnnotatorEvents = false;
let imageLoadSequence = 0;
const uploadFiles = ref<UploadFiles>([]);
const uploadFile = ref<File>();
const queryParams = reactive<YoloDatasetQuery>({ pageNum: 1, pageSize: 10, labelId: undefined });
const formDialog = reactive<DialogOption>({ visible: false, title: '' });
const importDialog = reactive({ visible: false });
const labelsDialog = reactive({ visible: false, datasetId: '' as number | string, datasetName: '', labelIds: [] as Array<number | string> });
const form = reactive<YoloDatasetForm>({
  name: '',
  description: '',
  dataType: 'small',
  orderNum: 0,
  labelIds: []
});
const importForm = reactive({
  toExisting: false,
  datasetId: undefined as number | string | undefined,
  name: '',
  dataType: 'small' as 'small' | 'large',
  labelIds: [] as Array<number | string>
});
const rules: ElFormRules = {
  name: [{ required: true, message: '请输入数据集名称', trigger: 'blur' }],
  dataType: [{ required: true, message: '请选择数据类型', trigger: 'change' }],
  orderNum: [{ required: true, message: '请输入显示顺序', trigger: 'change' }]
};
const currentImageIndex = computed(() => images.value.findIndex((image) => image.imagePath === currentImage.value?.imagePath));
const annotationsDirty = computed(() => JSON.stringify(currentAnnotations.value) !== annotationSnapshot.value);
const annotationLabelOverlays = computed(() => {
  const layoutVersion = stageLayoutVersion.value;
  const image = imageAnnotator.value?.element.querySelector<HTMLImageElement>('img.annotation-image');
  const stage = imageStageRef.value;
  if (!image || !stage) return [];
  const imageBounds = image.getBoundingClientRect();
  const stageBounds = stage.getBoundingClientRect();
  if (!imageBounds.width || !imageBounds.height) return [];
  return currentAnnotations.value.flatMap((annotation) => {
    const label = getLabel(annotation.labelId);
    if (!label) return [];
    const left = imageBounds.left - stageBounds.left + (annotation.centerX - annotation.boxWidth / 2) * imageBounds.width;
    const top = imageBounds.top - stageBounds.top + (annotation.centerY - annotation.boxHeight / 2) * imageBounds.height;
    return [
      {
        id: `${annotation.id}-${layoutVersion}`,
        label: label.name,
        color: getLabelColor(annotation.labelId),
        left,
        top
      }
    ];
  });
});
const getList = async () => {
  loading.value = true;
  try {
    const res = await listYoloDatasets(queryParams);
    datasetList.value = res.rows;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
};

const changeImageZoom = (change: number) => {
  imageZoom.value = Math.min(1.5, Math.max(0.5, Math.round((imageZoom.value + change) * 10) / 10));
};

const updateActiveAnnotationColor = () => {
  const annotator = imageAnnotator.value;
  if (!annotator || selectedLabelId.value === undefined) return;
  annotator.element.style.setProperty('--active-annotation-color', getLabelColor(selectedLabelId.value));
};

const handleStageWheel = (event: WheelEvent) => {
  if (!imageUrl.value || !imageWidth.value || !imageHeight.value) return;
  const scaleFactor = event.deltaY < 0 ? 1.1 : 0.9;
  imageZoom.value = Math.min(1.5, Math.max(0.5, Math.round(imageZoom.value * scaleFactor * 100) / 100));
};

const handleStagePointerMove = (event: PointerEvent) => {
  if (!drawingMode.value || !imageStageRef.value || !imageAnnotator.value) {
    stagePointerPosition.value = undefined;
    return;
  }
  const image = imageAnnotator.value.element.querySelector<HTMLImageElement>('img.annotation-image');
  if (!image) {
    stagePointerPosition.value = undefined;
    return;
  }
  const imageBounds = image.getBoundingClientRect();
  if (
    event.clientX < imageBounds.left ||
    event.clientX > imageBounds.right ||
    event.clientY < imageBounds.top ||
    event.clientY > imageBounds.bottom
  ) {
    stagePointerPosition.value = undefined;
    return;
  }
  const stageBounds = imageStageRef.value.getBoundingClientRect();
  stagePointerPosition.value = {
    stageX: event.clientX - stageBounds.left,
    stageY: event.clientY - stageBounds.top,
    imageX: Math.round(((event.clientX - imageBounds.left) / imageBounds.width) * imageWidth.value),
    imageY: Math.round(((event.clientY - imageBounds.top) / imageBounds.height) * imageHeight.value)
  };
};

const loadOptions = async () => {
  const [labelsRes, datasetsRes] = await Promise.all([listTargetLabelOptions(), listYoloDatasetOptions()]);
  labelOptions.value = labelsRes.data;
  datasetOptions.value = datasetsRes.data;
};

const handleQuery = () => {
  queryParams.pageNum = 1;
  void getList();
};

const resetQuery = () => {
  queryFormRef.value?.resetFields();
  handleQuery();
};

const handleSelectionChange = (selection: YoloDatasetVO[]) => {
  selectedIds.value = selection.map((item) => item.id);
  single.value = selection.length !== 1;
  multiple.value = selection.length === 0;
};

const resetForm = () => {
  formRef.value?.resetFields();
  Object.assign(form, { id: undefined, name: '', description: '', dataType: 'small', orderNum: 0, labelIds: [] });
};

const handleAdd = async () => {
  resetForm();
  await loadOptions();
  formDialog.title = '添加数据集';
  formDialog.visible = true;
};

const handleUpdate = async (row?: YoloDatasetVO) => {
  const id = row?.id ?? selectedIds.value[0];
  if (id === undefined) return;
  resetForm();
  await loadOptions();
  const res = await getYoloDataset(id);
  Object.assign(form, res.data);
  formDialog.title = '修改数据集';
  formDialog.visible = true;
};

const submitForm = async () => {
  if (!formRef.value) return;
  await formRef.value.validate(async (valid) => {
    if (!valid) return;
    buttonLoading.value = true;
    try {
      const editing = form.id !== undefined;
      if (editing) await updateYoloDataset(form);
      else await addYoloDataset(form);
      proxy?.$modal.msgSuccess(editing ? '修改成功' : '新增成功');
      formDialog.visible = false;
      await getList();
    } finally {
      buttonLoading.value = false;
    }
  });
};

const handleDelete = async (row?: YoloDatasetVO) => {
  const ids = row ? [row.id] : selectedIds.value;
  if (!ids.length) return;
  try {
    await proxy?.$modal.confirm(`是否确认删除选中的 ${ids.length} 个数据集及其 ZIP 文件？`);
  } catch {
    return;
  }
  try {
    await deleteYoloDatasets(ids);
    proxy?.$modal.msgSuccess('删除成功');
    await getList();
  } catch (e: any) {
    proxy?.$modal.alertWarning(e?.message || '删除失败，请稍后重试');
  }
};

const openImport = async (row?: YoloDatasetVO) => {
  await loadOptions();
  resetImport();
  if (row) {
    importForm.toExisting = true;
    importForm.datasetId = row.id;
  }
  importDialog.visible = true;
};

const resetImport = () => {
  uploadRef.value?.clearFiles();
  uploadFiles.value = [];
  uploadFile.value = undefined;
  Object.assign(importForm, { toExisting: false, datasetId: undefined, name: '', dataType: 'small', labelIds: [] });
};

const handleFileChange = (file: UploadFile, files: UploadFiles) => {
  uploadFiles.value = files;
  uploadFile.value = file.raw;
  if (!importForm.name && file.name.toLowerCase().endsWith('.zip')) {
    importForm.name = file.name.replace(/\.zip$/i, '');
  }
};

const handleFileRemove = (_file: UploadFile, files: UploadFiles) => {
  uploadFiles.value = files;
  uploadFile.value = undefined;
};

/** 构造导入用的 FormData（不含 excludePaths）。 */
const buildImportForm = (snapshot: ImportSnapshot): FormData => {
  const { file, form } = snapshot;
  const body = new FormData();
  body.append('file', file);
  if (form.toExisting) {
    body.append('datasetId', String(form.datasetId));
  } else {
    body.append(
      'dataset',
      new Blob(
        [
          JSON.stringify({
            name: form.name.trim(),
            description: '',
            dataType: form.dataType,
            orderNum: 0,
            labelIds: form.labelIds
          })
        ],
        { type: 'application/json' }
      )
    );
  }
  return body;
};

/** 真正执行导入；excludePaths 为用户确认剔除的图片相对路径。导入成功后进入数据集详情。 */
const doImport = async (snapshot: ImportSnapshot, excludePaths: string[]) => {
  const body = buildImportForm(snapshot);
  body.append('excludePaths', JSON.stringify(excludePaths));
  importLoading.value = true;
  showProcessing('正在导入数据集，图片较多时需要一些时间，请勿关闭页面…');
  let datasetId: string | number | undefined;
  try {
    const res = await importYoloDataset(body);
    datasetId = res?.data?.id;
    proxy?.$modal.msgSuccess(excludePaths.length ? `导入成功，已剔除 ${excludePaths.length} 张图片` : '导入成功');
    importDialog.visible = false;
    dedupDialog.visible = false;
    qualityDialog.visible = false;
    pendingImport = null;
    await getList();
    await loadOptions();
  } catch (error) {
    // 自己吞掉导入异常，避免被 runQualityCheck 的 catch 误报成“图片质量筛选失败”
    proxy?.$modal.msgError('数据集导入失败，请稍后重试');
    return;
  } finally {
    importLoading.value = false;
    hideProcessing();
  }
  // 进入详情（标注页）放在 try 之外，其失败不应被误报为“导入失败”
  if (datasetId) await openAnnotation({ id: datasetId } as YoloDatasetVO).catch(() => undefined);
};

const submitImport = async () => {
  if (!uploadFile.value) {
    proxy?.$modal.msgError('请选择 ZIP 压缩包');
    return;
  }
  if (importForm.toExisting && importForm.datasetId === undefined) {
    proxy?.$modal.msgError('请选择要导入的数据集');
    return;
  }
  if (!importForm.toExisting && !importForm.name.trim()) {
    proxy?.$modal.msgError('请输入新数据集名称');
    return;
  }
  // 点击确定：固定快照、关闭导入弹窗，用全屏 loading 告知用户正在处理
  pendingImport = {
    file: uploadFile.value,
    form: { ...importForm, labelIds: [...importForm.labelIds] }
  };
  importDialog.visible = false;
  // 第一层：检测重复图片
  dedupLoading.value = true;
  showProcessing('正在检测重复图片，大文件可能需要数分钟，请勿关闭页面…');
  try {
    const detectBody = new FormData();
    detectBody.append('file', pendingImport.file);
    if (pendingImport.form.toExisting) detectBody.append('datasetId', String(pendingImport.form.datasetId));
    const res = await detectDatasetDuplicates(detectBody);
    const data = res.data;
    // 无论有没有重复，都展示第一层结果，由用户点「下一步」进入质量筛选
    dedupResult.value = data;
    dedupSelected.value = [...(data.discardPaths ?? [])];
    dedupDialog.visible = true;
  } catch {
    proxy?.$modal.msgError('重复图片检测失败，请稍后重试');
  } finally {
    dedupLoading.value = false;
    hideProcessing();
  }
};

/** 重复弹窗点「下一步」：记下要剔除的重复图片，进入质量筛选。 */
const confirmDedupImport = async () => {
  pendingExcluded.value = [...dedupSelected.value];
  dedupDialog.visible = false;
  await runQualityCheck(pendingExcluded.value);
};

/** 第二层：质量筛选（在重复检测之后），excludePaths 为已决定剔除的图片。 */
const runQualityCheck = async (excludePaths: string[]) => {
  if (!pendingImport) return;
  qualityLoading.value = true;
  showProcessing('正在进行图片质量筛选（逐张计算评分），图片较多时需要较长时间，请勿关闭页面…');
  try {
    const qualityBody = new FormData();
    qualityBody.append('file', pendingImport.file);
    if (excludePaths.length) qualityBody.append('excludePaths', JSON.stringify(excludePaths));
    const res = await detectDatasetLowQuality(qualityBody);
    const data = res.data;
    // 无论有没有低质量图片，都展示第二层结果；只有用户点「确认导入」才真正导入
    qualityResult.value = data;
    qualitySelected.value = [...(data.lowQualityPaths ?? [])];
    qualityDialog.visible = true;
  } catch {
    proxy?.$modal.msgError('图片质量筛选失败，请稍后重试');
  } finally {
    qualityLoading.value = false;
    hideProcessing();
  }
};

/** 质量弹窗确认：合并两层要剔除的图片后导入。 */
const confirmQualityImport = async () => {
  if (!pendingImport) return;
  const excluded = Array.from(new Set([...pendingExcluded.value, ...qualitySelected.value]));
  await doImport(pendingImport, excluded);
};

const openLabels = (row: YoloDatasetVO) => {
  labelsDialog.datasetId = row.id;
  labelsDialog.datasetName = row.name;
  labelsDialog.labelIds = [...(row.labelIds ?? [])];
  labelsDialog.visible = true;
};

const submitLabels = async () => {
  buttonLoading.value = true;
  try {
    await replaceYoloDatasetLabels(labelsDialog.datasetId, labelsDialog.labelIds);
    proxy?.$modal.msgSuccess('标签已更新');
    labelsDialog.visible = false;
    await getList();
  } finally {
    buttonLoading.value = false;
  }
};

const openAnnotation = async (row: YoloDatasetVO) => {
  const res = await getYoloDataset(row.id);
  annotationDataset.value = res.data;
  selectedLabelId.value = res.data.labels?.[0]?.id;
  drawingMode.value = false;
  clearThumbnails();
  Object.keys(annotationCounts).forEach((path) => delete annotationCounts[path]);
  await loadImagePage(1);
};

const loadImagePage = async (page: number) => {
  if (!annotationDataset.value) return;
  if (annotationsDirty.value) await saveAnnotations(false);
  clearThumbnails();
  imagesLoading.value = true;
  imagePage.value = page;
  try {
    const res = await listYoloDatasetImages(annotationDataset.value.id, { pageNum: page, pageSize: imagePageSize });
    images.value = res.rows;
    imageTotal.value = res.total;
    await nextTick();
    startThumbnailObserver();
    if (images.value.length) await loadImage(images.value[0]);
    else {
      currentImage.value = undefined;
      currentAnnotations.value = [];
      annotationSnapshot.value = JSON.stringify([]);
      clearImageUrl();
    }
  } finally {
    imagesLoading.value = false;
  }
};

const loadImage = async (image: YoloDatasetImageVO) => {
  if (!annotationDataset.value) return;
  const sequence = ++imageLoadSequence;
  const datasetId = annotationDataset.value.id;
  currentImage.value = image;
  stagePointerPosition.value = undefined;
  selectedAnnotationId.value = undefined;
  currentAnnotations.value = [];
  annotationSnapshot.value = JSON.stringify([]);
  imageWidth.value = 0;
  imageHeight.value = 0;
  imageLoading.value = true;
  annotationLoading.value = true;
  clearImageUrl();
  try {
    const [imageRes, annotationsRes] = await Promise.all([
      getYoloDatasetImage(datasetId, image.imagePath),
      getYoloDatasetAnnotations(datasetId, image.imagePath)
    ]);
    if (sequence !== imageLoadSequence) return;
    imageUrl.value = URL.createObjectURL(imageRes);
    currentAnnotations.value = annotationsRes.data;
    annotationCounts[image.imagePath] = annotationsRes.data.length;
    annotationSnapshot.value = JSON.stringify(annotationsRes.data);
    clearAnnotationHistory();
  } finally {
    if (sequence === imageLoadSequence) {
      imageLoading.value = false;
      annotationLoading.value = false;
    }
  }
};

const selectImage = async (image: YoloDatasetImageVO) => {
  if (image.imagePath === currentImage.value?.imagePath) return;
  if (annotationsDirty.value) await saveAnnotations(false);
  await loadImage(image);
};

const reloadCurrentImage = async () => {
  if (!currentImage.value) return;
  if (annotationsDirty.value) await saveAnnotations(false);
  await loadImage(currentImage.value);
};

/** 切换某张图片的勾选状态（多选）。 */
const toggleImageSelection = (imagePath: string, checked: boolean) => {
  const set = new Set(selectedImagePaths.value);
  if (checked) set.add(imagePath);
  else set.delete(imagePath);
  selectedImagePaths.value = [...set];
};

/** 执行删除：paths 为要删除的图片相对路径集合。 */
const performDeleteImages = async (paths: string[], message: string) => {
  const dataset = annotationDataset.value;
  if (!dataset || imageDeleting.value || !paths.length) return;
  imageDeleting.value = true;
  try {
    const deleted = (await deleteYoloDatasetImages(dataset.id, paths)).data;
    proxy?.$modal.msgSuccess(`${message}，成功删除 ${deleted ?? paths.length} 张`);
    // 清理被删图片的缩略图缓存与选中态
    paths.forEach((path) => {
      if (thumbnailUrls[path]) {
        URL.revokeObjectURL(thumbnailUrls[path]);
        delete thumbnailUrls[path];
      }
      delete annotationCounts[path];
    });
    const deletedSet = new Set(paths);
    selectedImagePaths.value = selectedImagePaths.value.filter((path) => !deletedSet.has(path));
    // 当前图片若被删除，重新加载当前页（loadImagePage 会加载第一张）
    const currentDeleted = currentImage.value && deletedSet.has(currentImage.value.imagePath);
    await loadImagePage(imagePage.value);
    if (!currentDeleted && currentImage.value) {
      const restored = images.value.find((image) => image.imagePath === currentImage.value?.imagePath);
      if (restored) await loadImage(restored);
    }
    await getList();
  } finally {
    imageDeleting.value = false;
  }
};

/** 单张删除（列表项 hover 按钮）。 */
const deleteSingleImage = async (image: YoloDatasetImageVO) => {
  try {
    await proxy?.$modal.confirm(`确认删除图片「${image.name}」及其标注吗？此操作不可恢复。`);
  } catch {
    return;
  }
  await performDeleteImages([image.imagePath], '删除成功');
};

/** 批量删除（工具栏多选框选中项）。 */
const batchDeleteImages = async () => {
  if (!selectedImagePaths.value.length) {
    proxy?.$modal.msgWarning('请先勾选要删除的图片');
    return;
  }
  try {
    await proxy?.$modal.confirm(`确认删除选中的 ${selectedImagePaths.value.length} 张图片及其标注吗？此操作不可恢复。`);
  } catch {
    return;
  }
  await performDeleteImages([...selectedImagePaths.value], '批量删除成功');
};

const runAiPreannotation = async () => {
  const dataset = annotationDataset.value;
  const image = currentImage.value;
  if (!dataset || !image || preannotationLoading.value) return;
  if (selectedLabelId.value === undefined) {
    proxy?.$modal.msgWarning('请先选择要检测的标签');
    return;
  }
  preannotationLoading.value = true;
  try {
    const res = await gsamPreannotateYoloDatasetImage(dataset.id, image.imagePath, selectedLabelId.value);
    if (annotationDataset.value?.id !== dataset.id || currentImage.value?.imagePath !== image.imagePath) {
      proxy?.$modal.msgWarning('图片已切换，预标注结果未应用');
      return;
    }
    if (!res.data.length) {
      proxy?.$modal.msgInfo('当前图片未检测到目标');
      return;
    }
    const nextAnnotations = [...copyAnnotations(currentAnnotations.value), ...res.data];
    undoStack.value.push(copyAnnotations(currentAnnotations.value));
    if (undoStack.value.length > 100) undoStack.value.shift();
    redoStack.value = [];
    setAnnotatorAnnotations(nextAnnotations);
    proxy?.$modal.msgSuccess(`已添加 ${res.data.length} 个预标注目标，请检查后保存`);
  } finally {
    preannotationLoading.value = false;
  }
};

/**
 * 整包批量预标注：数据集 ZIP 整体提交 Python 服务逐图处理并直接入库（默认跳过已有标注的图片）。
 * 结果直接写库，完成后刷新图片列表的标注状态并重新加载当前图片。
 */
const runBatchAiPreannotation = async () => {
  const dataset = annotationDataset.value;
  if (!dataset || batchPreannotationLoading.value) return;
  if (selectedLabelId.value === undefined) {
    proxy?.$modal.msgWarning('请先选择要检测的标签');
    return;
  }
  try {
    await proxy?.$modal.confirm(
      '将只把未标注的图片提交 AI 批量预标注并直接保存结果：已标注图片不传输也不处理，未检测到目标的图片保持未标注。图片较多时可能耗时较长，是否继续？'
    );
  } catch {
    return;
  }
  batchPreannotationLoading.value = true;
  try {
    const res = await gsamPreannotateYoloDatasetBatch(dataset.id, { labelId: selectedLabelId.value });
    const data = res.data;
    const previousPath = currentImage.value?.imagePath;
    // 刷新左侧列表的标注状态，并回到原来正在标注的图片
    await loadImagePage(imagePage.value);
    const target = images.value.find((image) => image.imagePath === previousPath);
    if (target && currentImage.value?.imagePath !== previousPath) await loadImage(target);
    if (data.failed > 0) {
      proxy?.$modal.msgWarning(
        `批量预标注完成：处理 ${data.processed} 张，新增 ${data.objects} 个目标，跳过 ${data.skipped} 张，失败 ${data.failed} 张`
      );
      if (data.failures?.length) proxy?.$modal.msgError(`失败明细：${data.failures.slice(0, 5).join('；')}`);
    } else {
      proxy?.$modal.msgSuccess(
        `批量预标注完成：处理 ${data.processed} 张，新增 ${data.objects} 个目标（${data.edgeObjects} 个含边缘点），跳过 ${data.skipped} 张`
      );
    }
  } finally {
    batchPreannotationLoading.value = false;
  }
};

const enableDrawing = () => {
  if (!annotationDataset.value?.labels.length || selectedLabelId.value === undefined) {
    proxy?.$modal.msgError('请先选择标注标签');
    return;
  }
  drawingMode.value = true;
  imageAnnotator.value?.setDrawingEnabled(true);
};

const copyAnnotations = (annotations: YoloDatasetAnnotationVO[]) => JSON.parse(JSON.stringify(annotations)) as YoloDatasetAnnotationVO[];

const clearAnnotationHistory = () => {
  undoStack.value = [];
  redoStack.value = [];
};

const undoAnnotation = () => {
  const previous = undoStack.value.pop();
  if (!previous || !imageAnnotator.value) return;
  redoStack.value.push(copyAnnotations(currentAnnotations.value));
  setAnnotatorAnnotations(previous);
};

const redoAnnotation = () => {
  const next = redoStack.value.pop();
  if (!next || !imageAnnotator.value) return;
  undoStack.value.push(copyAnnotations(currentAnnotations.value));
  setAnnotatorAnnotations(next);
};

const setAnnotatorAnnotations = (annotations: YoloDatasetAnnotationVO[]) => {
  const annotator = imageAnnotator.value;
  if (!annotator) return;
  ignoreAnnotatorEvents = true;
  try {
    annotator.setAnnotations(annotations.map(toImageAnnotation));
    currentAnnotations.value = mapAnnotatorAnnotations();
    if (currentImage.value) annotationCounts[currentImage.value.imagePath] = currentAnnotations.value.length;
    selectedAnnotationId.value = undefined;
  } finally {
    ignoreAnnotatorEvents = false;
  }
};

const getImageAnnotationCount = (image: YoloDatasetImageVO) => annotationCounts[image.imagePath] ?? 0;

const getImageAnnotationStatus = (image: YoloDatasetImageVO) => {
  if (Object.prototype.hasOwnProperty.call(annotationCounts, image.imagePath)) {
    return getImageAnnotationCount(image) > 0 ? `${getImageAnnotationCount(image)} 个标注` : '待标注';
  }
  return '未查看';
};

const startThumbnailObserver = () => {
  thumbnailObserver?.disconnect();
  if (typeof IntersectionObserver === 'undefined' || !imageListRef.value) return;
  thumbnailObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          thumbnailObserver?.unobserve(entry.target);
          void loadThumbnail(entry.target as HTMLElement);
        }
      });
    },
    { root: imageListRef.value, rootMargin: '100px' }
  );
  imageListRef.value.querySelectorAll<HTMLElement>('.thumbnail-frame[data-image-path]').forEach((element) => thumbnailObserver?.observe(element));
};

const loadThumbnail = async (element: HTMLElement) => {
  const imagePath = element.dataset.imagePath;
  const datasetId = annotationDataset.value?.id;
  if (!imagePath || datasetId === undefined || thumbnailUrls[imagePath] || thumbnailRequests.has(imagePath)) return;
  thumbnailRequests.add(imagePath);
  try {
    const blob = await getYoloDatasetImage(datasetId, imagePath);
    if (annotationDataset.value?.id === datasetId && images.value.some((image) => image.imagePath === imagePath)) {
      thumbnailUrls[imagePath] = URL.createObjectURL(blob);
    }
  } catch (error) {
    proxy?.$modal.msgError(`图片缩略图加载失败：${imagePath}`);
    console.error('Failed to load dataset image thumbnail', error);
  } finally {
    thumbnailRequests.delete(imagePath);
  }
};

const clearThumbnails = () => {
  thumbnailObserver?.disconnect();
  thumbnailObserver = undefined;
  Object.values(thumbnailUrls).forEach((url) => URL.revokeObjectURL(url));
  Object.keys(thumbnailUrls).forEach((path) => delete thumbnailUrls[path]);
  thumbnailRequests.clear();
};

const changeImagePage = async (page: number) => {
  await loadImagePage(page);
};

const moveImage = async (direction: -1 | 1) => {
  const nextIndex = currentImageIndex.value + direction;
  if (nextIndex >= 0 && nextIndex < images.value.length) {
    await selectImage(images.value[nextIndex]);
  } else {
    await loadImagePage(imagePage.value + direction);
  }
};

const saveAnnotations = async (notify = true) => {
  if (!annotationDataset.value || !currentImage.value || annotationSaving.value) return;
  annotationSaving.value = true;
  const seqAtSend = annotationEditSeq;
  const sent = copyAnnotations(currentAnnotations.value);
  try {
    await saveYoloDatasetAnnotations(annotationDataset.value.id, {
      datasetId: annotationDataset.value.id,
      imagePath: currentImage.value.imagePath,
      boxes: sent.map(({ labelId, centerX, centerY, boxWidth, boxHeight }) => ({
        labelId,
        centerX,
        centerY,
        boxWidth,
        boxHeight
      }))
    });
    if (annotationEditSeq !== seqAtSend) {
      // 保存期间用户又改了标注：画布保持最新内容，快照记为已保存的版本，仍显示未保存并继续自动保存
      annotationSnapshot.value = JSON.stringify(sent);
      annotationCounts[currentImage.value.imagePath] = sent.length;
      scheduleAutoSave();
      return;
    }
    const res = await getYoloDatasetAnnotations(annotationDataset.value.id, currentImage.value.imagePath);
    if (imageAnnotator.value) setAnnotatorAnnotations(res.data);
    else currentAnnotations.value = res.data;
    annotationCounts[currentImage.value.imagePath] = currentAnnotations.value.length;
    annotationSnapshot.value = JSON.stringify(currentAnnotations.value);
    clearAnnotationHistory();
    if (notify) proxy?.$modal.msgSuccess('标注保存成功');
  } finally {
    annotationSaving.value = false;
  }
};

const removeSelectedAnnotation = () => {
  const selected = imageAnnotator.value?.getSelected() ?? [];
  selected.forEach((annotation) => imageAnnotator.value?.removeAnnotation(annotation.id));
  selectedAnnotationId.value = undefined;
};

const toggleDrawingMode = () => {
  drawingMode.value = !drawingMode.value;
  stagePointerPosition.value = undefined;
  imageAnnotator.value?.setDrawingEnabled(drawingMode.value);
};

const handleImageLoad = (event: Event) => {
  const image = event.target as HTMLImageElement;
  imageWidth.value = image.naturalWidth;
  imageHeight.value = image.naturalHeight;
  void initializeImageAnnotator(image);
};

const initializeImageAnnotator = async (image: HTMLImageElement) => {
  await nextTick();
  if (!image.isConnected || !image.naturalWidth || !image.naturalHeight) return;
  destroyImageAnnotator();
  const annotator = createImageAnnotator(image, {
    drawingEnabled: drawingMode.value,
    drawingMode: 'click',
    theme: 'dark',
    // 未开启时，拖动/缩放框不会触发 updateAnnotation，页面感知不到几何变化，无法保存也无法自动保存
    autoSave: true,
    style: (annotation, state) => {
      const labelId = getAnnotationLabelId(annotation);
      const color = labelId === undefined ? '#29b6f6' : getLabelColor(labelId);
      const emphasized = Boolean(state?.selected || state?.hovered);
      return {
        fill: color,
        fillOpacity: emphasized ? 0.28 : 0.2,
        stroke: color,
        strokeOpacity: 1,
        strokeWidth: 2
      };
    }
  });
  imageAnnotator.value = annotator;
  annotator.element.classList.add('annotation-engine');
  updateActiveAnnotationColor();
  annotator.on('createAnnotation', handleCreateAnnotation);
  annotator.on('updateAnnotation', syncAnnotatorAnnotations);
  annotator.on('deleteAnnotation', syncAnnotatorAnnotations);
  annotator.on('selectionChanged', (selection) => {
    const selected = selection[0];
    selectedAnnotationId.value = selected?.id;
    const labelId = selected ? getAnnotationLabelId(selected) : undefined;
    if (labelId === undefined) annotator.element.style.removeProperty('--selected-annotation-color');
    else annotator.element.style.setProperty('--selected-annotation-color', getLabelColor(labelId));
  });
  ignoreAnnotatorEvents = true;
  try {
    annotator.setAnnotations(currentAnnotations.value.map(toImageAnnotation));
    currentAnnotations.value = mapAnnotatorAnnotations();
    annotationSnapshot.value = JSON.stringify(currentAnnotations.value);
  } finally {
    ignoreAnnotatorEvents = false;
  }
  updateAnnotatorViewport();
  if (imageStageRef.value && typeof ResizeObserver !== 'undefined') {
    stageResizeObserver = new ResizeObserver(updateAnnotatorViewport);
    stageResizeObserver.observe(imageStageRef.value);
  }
};

watch(selectedLabelId, updateActiveAnnotationColor);

const handleCreateAnnotation = (annotation: ImageAnnotation) => {
  if (selectedLabelId.value === undefined) {
    imageAnnotator.value?.removeAnnotation(annotation.id);
    proxy?.$modal.msgError('请先选择标注标签');
    return;
  }
  const labelId = String(selectedLabelId.value);
  imageAnnotator.value?.updateAnnotation({
    ...annotation,
    bodies: [
      ...annotation.bodies.filter((body) => body.purpose !== 'tagging'),
      { id: crypto.randomUUID(), annotation: annotation.id, purpose: 'tagging', value: labelId }
    ],
    properties: { ...annotation.properties, labelId }
  });
  syncAnnotatorAnnotations();
};

const syncAnnotatorAnnotations = () => {
  if (ignoreAnnotatorEvents) return;
  const nextAnnotations = mapAnnotatorAnnotations();
  if (JSON.stringify(nextAnnotations) === JSON.stringify(currentAnnotations.value)) return;
  undoStack.value.push(copyAnnotations(currentAnnotations.value));
  if (undoStack.value.length > 100) undoStack.value.shift();
  redoStack.value = [];
  currentAnnotations.value = nextAnnotations;
  if (currentImage.value) annotationCounts[currentImage.value.imagePath] = nextAnnotations.length;
  annotationEditSeq += 1;
  scheduleAutoSave();
};

/** 标注编辑序号：保存请求期间若又有修改，服务端返回不能覆盖画布上的新改动 */
let annotationEditSeq = 0;
const AUTO_SAVE_DELAY_MS = 1500;
let autoSaveTimer: ReturnType<typeof setTimeout> | undefined;

/** 每次编辑后延迟自动保存；连续拖动期间会不断重置计时，停止操作后才保存 */
const scheduleAutoSave = () => {
  if (autoSaveTimer) clearTimeout(autoSaveTimer);
  autoSaveTimer = setTimeout(() => {
    autoSaveTimer = undefined;
    if (annotationsDirty.value && !annotationSaving.value) {
      // 失败时 request 拦截器已弹出错误提示，标注仍保持“有未保存的更改”，可手动重试
      void saveAnnotations(false).catch(() => undefined);
    }
  }, AUTO_SAVE_DELAY_MS);
};

const mapAnnotatorAnnotations = (): YoloDatasetAnnotationVO[] => {
  if (!imageAnnotator.value || !imageWidth.value || !imageHeight.value) return [];
  return imageAnnotator.value.getAnnotations().flatMap((annotation) => {
    const labelId = getAnnotationLabelId(annotation);
    if (labelId === undefined) return [];
    const rectangle = getRectangle(annotation);
    if (!rectangle) return [];
    const geometry = rectangle.geometry;
    return {
      id: annotation.id,
      labelId,
      centerX: (geometry.x + geometry.w / 2) / imageWidth.value,
      centerY: (geometry.y + geometry.h / 2) / imageHeight.value,
      boxWidth: geometry.w / imageWidth.value,
      boxHeight: geometry.h / imageHeight.value
    };
  });
};

const getRectangle = (annotation: ImageAnnotation): Rectangle | undefined => {
  const selector = annotation.target.selector;
  return selector.type === ShapeType.RECTANGLE ? (selector as Rectangle) : undefined;
};

const toImageAnnotation = (box: YoloDatasetAnnotationVO): ImageAnnotation => {
  const id = String(box.id ?? crypto.randomUUID());
  const labelId = String(box.labelId);
  return {
    id,
    target: {
      annotation: id,
      selector: toRectangleSelector(box)
    },
    bodies: [{ id: `${id}-label`, annotation: id, purpose: 'tagging', value: labelId }],
    properties: { labelId }
  };
};

const toRectangleSelector = (box: YoloDatasetAnnotationVO): Rectangle => {
  const x = (box.centerX - box.boxWidth / 2) * imageWidth.value;
  const y = (box.centerY - box.boxHeight / 2) * imageHeight.value;
  const width = box.boxWidth * imageWidth.value;
  const height = box.boxHeight * imageHeight.value;
  return {
    type: ShapeType.RECTANGLE,
    geometry: {
      x,
      y,
      w: width,
      h: height,
      bounds: { minX: x, minY: y, maxX: x + width, maxY: y + height }
    }
  };
};

const getAnnotationLabelId = (annotation: ImageAnnotation): string | undefined => {
  const labelId = annotation.properties?.labelId ?? annotation.bodies.find((body) => body.purpose === 'tagging')?.value;
  return labelId === undefined ? undefined : String(labelId);
};

const updateAnnotatorViewport = () => {
  const annotator = imageAnnotator.value;
  const stage = imageStageRef.value;
  if (!annotator || !stage) return;
  const { width, height } = stage.getBoundingClientRect();
  if (!width || !height || !imageWidth.value || !imageHeight.value) return;
  const fitScale = Math.min(width / imageWidth.value, height / imageHeight.value);
  Object.assign(annotator.element.style, {
    position: 'absolute',
    top: '50%',
    left: '50%',
    width: `${imageWidth.value * fitScale}px`,
    height: `${imageHeight.value * fitScale}px`,
    transform: `translate(-50%, -50%) scale(${imageZoom.value})`,
    transformOrigin: 'center center'
  });
  stageLayoutVersion.value++;
};

watch(imageZoom, updateAnnotatorViewport);

const destroyImageAnnotator = () => {
  stageResizeObserver?.disconnect();
  stageResizeObserver = undefined;
  imageAnnotator.value?.destroy();
  imageAnnotator.value = undefined;
};

const getLabel = (id: number | string) => annotationDataset.value?.labels?.find((label) => String(label.id) === String(id));
const getLabelName = (id: number | string) => getLabel(id)?.name ?? '未知标签';
const getLabelColor = (id: number | string): Color => {
  const color = getLabel(id)?.color;
  return color && CSS.supports('color', color) ? (color as Color) : '#29b6f6';
};

const clearImageUrl = () => {
  destroyImageAnnotator();
  if (imageUrl.value) URL.revokeObjectURL(imageUrl.value);
  imageUrl.value = '';
};

const handleAnnotationBack = async () => {
  if (annotationsDirty.value) await saveAnnotations(false);
  imageLoadSequence++;
  clearImageUrl();
  clearThumbnails();
  annotationDataset.value = null;
  currentImage.value = undefined;
  images.value = [];
  currentAnnotations.value = [];
  annotationSnapshot.value = '';
};

const handleExport = (command: 'selected' | 'all') => {
  if (command === 'selected' && !selectedIds.value.length) return;
  const ids = command === 'selected' ? selectedIds.value.join(',') : undefined;
  proxy?.download('/algorithm/dataset/export', ids ? { ids } : {}, `yolo_datasets_${Date.now()}.zip`);
};

onMounted(() => {
  void getList();
  void loadOptions();
});

onUnmounted(() => {
  clearImageUrl();
  clearThumbnails();
});
</script>

<style scoped lang="scss">
.annotation-page {
  display: flex;
  box-sizing: border-box;
  height: calc(100vh - 124px);
  height: calc(100dvh - 124px);
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  color: #e6f4ff;
  background: #071b39;
  border: 1px solid rgb(42 144 205 / 28%);
  border-radius: 8px;
}

.annotation-header,
.annotation-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  background: rgb(14 48 83 / 78%);
  border-bottom: 1px solid rgb(54 132 183 / 36%);
  flex: 0 0 auto;
}

.annotation-heading {
  display: flex;
  flex: 1;
  align-items: baseline;
  gap: 14px;
  min-width: 0;
}

.annotation-heading h2 {
  margin: 0;
  overflow: hidden;
  font-size: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotation-heading span,
.annotation-hint,
.annotation-page-nav,
.annotation-image-footer {
  color: #91b5d3;
  font-size: 13px;
}

.annotation-page-nav,
.annotation-tools-left,
.annotation-tools-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.annotation-tools-left {
  flex-wrap: wrap;
}

.annotation-label-select {
  width: 190px;
}

.label-option {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.label-option i {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.annotation-content {
  display: flex;
  min-height: 0;
  flex: 1;
  overflow: hidden;
}

.annotation-image-list {
  display: flex;
  width: 250px;
  flex: 0 0 250px;
  flex-direction: column;
  overflow-x: hidden;
  overflow-y: auto;
  background: rgb(14 48 83 / 55%);
  border-right: 1px solid rgb(54 132 183 / 36%);
}

.image-list-heading {
  padding: 16px;
  color: #e6f4ff;
  font-weight: 600;
}

.image-list-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 11px 14px;
  color: #bed6e9;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
}

.image-list-item:hover,
.image-list-item.active {
  color: #fff;
  background: #285077;
}

.image-list-index {
  width: 28px;
  color: #91b5d3;
  text-align: right;
}

.image-list-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotation-image-list :deep(.el-pagination) {
  justify-content: center;
  margin: auto 0 12px;
}

.annotation-main {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  overflow: hidden;
  padding: 16px;
}

.annotation-image-workspace {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
}

.annotation-image-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex: 0 0 auto;
  padding-bottom: 12px;
}

.annotation-image-title > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotation-image-controls {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
}

.annotation-zoom-slider {
  width: 110px;
  margin: 0 6px;
}

.zoom-percent {
  min-width: 38px;
  color: #91b5d3;
  font-size: 12px;
  text-align: center;
}

.annotation-image-stage {
  position: relative;
  display: flex;
  min-height: 0;
  flex: 1;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: #030d1d;
  border: 1px solid rgb(54 132 183 / 36%);
  border-radius: 4px;
}

.annotation-image-stage :deep(.annotation-engine) {
  position: absolute;
  top: 50%;
  left: 50%;
  overflow: visible;
  background: transparent;
}

.annotation-image-stage :deep(.annotation-engine > img.annotation-image) {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  user-select: none;
}

.annotation-image-stage :deep(.a9s-annotationlayer) {
  cursor: crosshair;
  touch-action: none;
}

.draw-overlay-hint {
  position: absolute;
  right: 12px;
  bottom: 12px;
  padding: 6px 10px;
  color: #fff;
  pointer-events: none;
  background: rgb(3 13 29 / 75%);
  border-radius: 4px;
}

.annotation-image-footer {
  display: flex;
  justify-content: space-between;
  flex: 0 0 auto;
  padding-top: 10px;
}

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

.search-select {
  width: 240px;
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
}

.empty-labels,
.dataset-detail {
  color: #91b5d3;
}

.dataset-detail {
  display: flex;
  flex-wrap: wrap;
  gap: 28px;
  padding: 8px 48px;
}

.dataset-detail strong {
  color: #e6f4ff;
}

.full-width {
  width: 100%;
}

.import-mode {
  width: 280px;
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
  .annotation-header,
  .annotation-toolbar {
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px;
  }

  .annotation-content {
    min-height: 0;
  }

  .annotation-image-list {
    width: 150px;
    flex-basis: 150px;
  }

  .annotation-main {
    padding: 8px;
  }

  .annotation-image-controls {
    gap: 0;
  }

  .annotation-zoom-slider {
    width: 70px;
  }

  .algorithm-data-page {
    padding: 10px;
  }

  .toolbar {
    align-items: flex-start;
    flex-direction: column;
  }
}

.annotation-page {
  color: #d7e7fa;
  background: #081426;
  border-color: #1c3049;
  border-radius: 6px;
}

.annotation-page :deep(.el-button) {
  --el-button-bg-color: #13263d;
  --el-button-border-color: #263d58;
  --el-button-text-color: #b7c8dc;
  --el-button-hover-bg-color: #1c3857;
  --el-button-hover-border-color: #3a78a6;
  --el-button-hover-text-color: #fff;
  --el-button-active-bg-color: #17314b;
}

.annotation-page :deep(.el-button.is-disabled) {
  color: #53677d;
  background: #101e30;
  border-color: #203047;
}

.annotation-header {
  min-height: 68px;
  flex: 0 0 68px;
  gap: 0;
  padding: 0 18px 0 14px;
  background: #0c192b;
  border-color: #1e324a;
}

.annotation-header-brand {
  display: flex;
  width: 204px;
  min-width: 204px;
  align-items: center;
  gap: 12px;
}

.back-button {
  width: 34px;
  height: 34px;
  color: #91a7c0;
  background: transparent !important;
  border-color: #273b54 !important;
}

.brand-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}

.brand-copy strong {
  color: #f1f6fc;
  font-size: 14px;
  font-weight: 650;
}

.brand-copy span {
  max-width: 160px;
  overflow: hidden;
  color: #7f94ad;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotation-header-main,
.annotation-selection,
.annotation-header-actions {
  display: flex;
  min-width: 0;
  align-items: center;
}

.annotation-header-main {
  flex: 1;
  justify-content: space-between;
  gap: 14px;
}

.annotation-selection {
  gap: 9px;
}

.annotation-label-select {
  width: 174px;
}

.annotation-page :deep(.annotation-label-select .el-select__wrapper) {
  min-height: 34px;
  background: #14253a;
  box-shadow: 0 0 0 1px #2b405b inset;
}

.quick-next {
  width: 34px;
  height: 34px;
  color: #35c9ee !important;
  border-color: #1e5570 !important;
}

.annotation-page-nav {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: 8px;
  color: #849ab3;
  font-size: 12px;
  white-space: nowrap;
}

.annotation-page-nav > span {
  min-width: 50px;
  color: #b9c9dc;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.nav-button {
  height: 32px;
  padding: 0 9px;
  font-size: 12px;
}

.annotation-header-actions {
  gap: 9px;
}

.icon-action {
  width: 34px;
  height: 34px;
  padding: 0;
}

.ai-action {
  color: #7d9bb8 !important;
  background: #152c44 !important;
  border-color: #294762 !important;
}

.save-action {
  min-width: 82px;
  height: 34px;
  color: #071b28 !important;
  font-weight: 650;
  background: #37c6ec !important;
  border-color: #37c6ec !important;
}

.save-action:hover:not(.is-disabled) {
  background: #6bd8f3 !important;
  border-color: #6bd8f3 !important;
}

.annotation-content {
  min-height: 0;
}

.annotation-image-list {
  width: 238px;
  min-width: 204px;
  flex: 0 0 238px;
  background: #0b1727;
  border-color: #1d3046;
}

.image-list-item-wrap {
  position: relative;
}

.image-list-item {
  position: relative;
  display: grid;
  min-height: 80px;
  grid-template-columns: 20px 76px minmax(0, 1fr);
  align-items: center;
  gap: 9px;
  padding: 10px 12px;
  color: #c3d1e2;
  border-bottom: 1px solid rgb(36 57 81 / 46%);
}

.image-list-item:hover {
  background: #112239;
}

.image-list-item.active {
  color: #fff;
  background: #142c43;
  box-shadow: inset 2px 0 #32c8ee;
}

.image-list-actions {
  position: absolute;
  top: 8px;
  right: 10px;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.15s;
}

.image-list-item-wrap:hover .image-list-actions,
.image-list-item-wrap.has-selection .image-list-actions {
  opacity: 1;
}

.image-list-check {
  height: 18px;
  margin-right: 0;

  :deep(.el-checkbox__label) {
    display: none;
  }
}

.image-list-delete {
  padding: 3px;
  font-size: 15px;
}

.image-list-index {
  width: auto;
  color: #748ba5;
  font-size: 11px;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.thumbnail-frame {
  display: flex;
  width: 76px;
  height: 54px;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: #111f31;
  border: 1px solid #263b53;
  border-radius: 4px;
}

.thumbnail-frame img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.thumbnail-placeholder {
  color: #536a84;
  font-size: 10px;
  letter-spacing: 1px;
}

.image-list-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
}

.image-list-name {
  color: #c8d6e7;
  font-size: 11px;
  line-height: 1.4;
}

.image-list-status {
  color: #71859d;
  font-size: 10px;
}

.image-list-status.annotated {
  color: #44c7a2;
}

.image-list-progress {
  position: absolute;
  right: 12px;
  bottom: 0;
  left: 12px;
  height: 1px;
  background: transparent;
}

.image-list-item.active .image-list-progress {
  background: #2ac4e8;
}

.annotation-image-list :deep(.el-pagination) {
  justify-content: center;
  margin: auto 0 12px;
  padding-top: 10px;
}

.annotation-image-list :deep(.el-pager li),
.annotation-image-list :deep(.btn-prev),
.annotation-image-list :deep(.btn-next) {
  color: #90a5bc;
  background: #101f32;
}

.annotation-main {
  padding: 0;
  background: #0b1727;
}

.annotation-toolbar {
  min-height: 52px;
  flex: 0 0 52px;
  gap: 12px;
  padding: 0 16px;
  background: #0e1c2f;
  border-color: #1d3046;
}

.annotation-tools-left,
.annotation-tools-right {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 7px;
}

.annotation-tools-left {
  flex: 1;
}

.canvas-tool {
  width: 32px;
  height: 32px;
  padding: 0;
  font-size: 14px;
}

.toolbar-divider,
.status-divider {
  width: 1px;
  height: 20px;
  margin: 0 4px;
  background: #293d54;
}

.draw-action {
  height: 32px;
  color: #9ab0c7;
}

.draw-action.active {
  color: #35d0f0 !important;
  background: #153247 !important;
  border-color: #27758e !important;
}

.annotation-hint {
  margin-left: 6px;
  overflow: hidden;
  color: #71869d;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.zoom-label {
  color: #8398b0;
  font-size: 11px;
}

.zoom-step {
  width: 27px;
  height: 28px;
  font-size: 16px;
}

.annotation-zoom-slider {
  width: 88px;
  margin: 0 3px;
}

.annotation-zoom-slider :deep(.el-slider__runway) {
  height: 3px;
  background: #2a3d54;
}

.annotation-zoom-slider :deep(.el-slider__bar) {
  height: 3px;
  background: #34c6e8;
}

.annotation-zoom-slider :deep(.el-slider__button) {
  width: 10px;
  height: 10px;
  border: 2px solid #35c9ec;
}

.zoom-percent {
  min-width: 38px;
  color: #9bb0c6;
  font-size: 11px;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.fit-action {
  height: 28px;
  padding: 0 8px;
  font-size: 11px;
}

.annotation-image-stage {
  cursor: default;
  border: 0;
  border-radius: 0;
  background-color: #0a1626;
  background-image:
    radial-gradient(ellipse at 50% 45%, rgb(28 59 88 / 26%) 0%, transparent 65%), linear-gradient(rgb(38 68 95 / 10%) 1px, transparent 1px),
    linear-gradient(90deg, rgb(38 68 95 / 10%) 1px, transparent 1px);
  background-position:
    center,
    center center,
    center center;
  background-size:
    auto,
    28px 28px,
    28px 28px;
}

.annotation-image-stage.drawing-active,
.annotation-image-stage.drawing-active :deep(.a9s-annotationlayer) {
  cursor: crosshair;
}

.annotation-image-stage:not(.drawing-active) :deep(.a9s-annotationlayer) {
  cursor: default;
}

.coordinate-readout {
  position: absolute;
  top: 0;
  left: 0;
  z-index: 3;
  padding: 5px 8px;
  color: #e4edf7;
  pointer-events: none;
  background: rgb(9 20 35 / 88%);
  font-family: Consolas, 'Courier New', monospace;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.annotation-crosshair {
  position: absolute;
  z-index: 2;
  overflow: hidden;
  pointer-events: none;
  inset: 0;
}

.crosshair-line {
  position: absolute;
  display: block;
  background: rgb(255 61 74 / 80%);
  box-shadow: 0 0 3px rgb(255 61 74 / 45%);
}

.crosshair-vertical {
  top: 0;
  bottom: 0;
  width: 1px;
}

.crosshair-horizontal {
  right: 0;
  left: 0;
  height: 1px;
}

.annotation-image-stage :deep(.annotation-engine) {
  box-shadow: 0 10px 36px rgb(0 0 0 / 28%);
}

// .annotation-image-stage :deep(.annotation-engine .a9s-shape-handle) {
//   fill: var(--selected-annotation-color, #35c9ee) !important;
//   fill-opacity: 0.3 !important;
//   stroke: transparent !important;
//   stroke-width: 0 !important;
// }

.annotation-image-stage :deep(.annotation-engine .a9s-rubberband .a9s-inner) {
  fill: var(--active-annotation-color, #35c9ee) !important;
  fill-opacity: 0.24 !important;
  stroke: var(--active-annotation-color, #35c9ee) !important;
  stroke-width: none !important;
}

.annotation-image-stage :deep(.annotation-engine .a9s-rubberband .a9s-outer) {
  display: block !important;
  fill: var(--active-annotation-color, #35c9ee) !important;
  stroke: var(--active-annotation-color, #35c9ee) !important;
}

.annotation-image-stage :deep(.annotation-engine .a9s-annotation.selected .a9s-outer) {
  display: none !important;
}

.draw-overlay-hint {
  bottom: 16px;
  left: 16px;
  right: auto;
  z-index: 1;
  padding: 7px 10px;
  color: #a7c4d9;
  background: rgb(9 22 37 / 86%);
  border: 1px solid #25445c;
  border-radius: 4px;
  font-size: 11px;
}

.dedup-summary {
  margin-bottom: 14px;
  color: #c7d7e8;
  font-size: 13px;
  line-height: 1.7;

  strong {
    color: #fff;
  }

  .dedup-warn {
    color: #f5a623;
  }
}

.dedup-batch-actions {
  margin-top: 4px;
}

/* 只保留弹窗 body 一处纵向滚动条，禁止任何横向滚动 */
.dedup-dialog {
  :deep(.el-dialog__body) {
    max-height: 68vh;
    overflow-y: auto;
    overflow-x: hidden;
  }
}

.dedup-items {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 12px;
  width: 100%;
  box-sizing: border-box;
}

.dedup-item {
  display: flex;
  align-items: flex-start;
  width: 100%;
  min-width: 0;
  height: auto;
  margin-right: 0;
  padding: 0;
  box-sizing: border-box;

  :deep(.el-checkbox__input) {
    flex: 0 0 auto;
    margin-top: 8px;
  }

  :deep(.el-checkbox__label) {
    flex: 1;
    min-width: 0;
    padding-left: 8px;
    box-sizing: border-box;
  }
}

.dedup-item-card {
  width: 100%;
  min-width: 0;
  overflow: hidden;
  background: #0a1626;
  border: 1px solid rgb(54 132 183 / 32%);
  border-radius: 6px;
  transition: border-color 0.15s;

  &:hover {
    border-color: rgb(84 160 214 / 70%);
  }
}

.dedup-item-img-wrap {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 130px;
  overflow: hidden;
  background: #071224;
}

.dedup-item-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.dedup-item-img-empty {
  color: #5f7891;
  font-size: 12px;
}

.dedup-item-name {
  overflow: hidden;
  padding: 6px 8px 0;
  color: #e6f4ff;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dedup-item-meta {
  padding: 2px 8px 6px;
  color: #f5a623;
  font-size: 11px;
}

.dedup-footer-tip {
  margin-right: auto;
  color: #91b5d3;
  font-size: 13px;
}

.annotation-label-badge {
  position: absolute;
  z-index: 1;
  max-width: 180px;
  overflow: hidden;
  padding: 1px 5px;
  color: #fff;
  pointer-events: none;
  border-radius: 2px 2px 2px 0;
  font-size: 14px;
  font-weight: 700;
  line-height: 18px;
  text-shadow: 0 1px 2px rgb(0 0 0 / 55%);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.empty-stage {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
}

.empty-stage :deep(.el-empty__description p) {
  color: #8297af;
}

.canvas-watermark {
  position: absolute;
  right: 16px;
  bottom: 14px;
  color: rgb(103 131 157 / 24%);
  font-size: 9px;
  letter-spacing: 2px;
  pointer-events: none;
}

.annotation-statusbar {
  display: flex;
  min-height: 36px;
  flex: 0 0 36px;
  align-items: center;
  gap: 16px;
  padding: 0 16px;
  color: #8297af;
  background: #0c192a;
  border-top: 1px solid #1d3046;
  font-size: 11px;
}

.status-image-count {
  display: flex;
  align-items: center;
  gap: 7px;
}

.status-image-count strong,
.annotation-statusbar strong {
  color: #c7d7e8;
  font-variant-numeric: tabular-nums;
}

.status-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-right: 4px;
  border-radius: 50%;
}

.status-dot.marked {
  background: #3ec8a3;
}

.status-spacer {
  flex: 1;
}

.image-dimensions {
  color: #71859d;
  font-variant-numeric: tabular-nums;
}

.unsaved-status {
  color: #efbd68;
}

.saved-status {
  color: #4abf9c;
}

.label-option {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.label-option i {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

@media (max-width: 1050px) {
  .annotation-header-brand {
    width: 160px;
    min-width: 160px;
  }

  .annotation-label-select {
    width: 140px;
  }

  .annotation-page-nav {
    gap: 4px;
    margin-left: 0;
  }

  .nav-button {
    padding: 0 6px;
  }

  .annotation-hint {
    display: none;
  }
}

@media (max-width: 720px) {
  .annotation-page {
    height: calc(100dvh - 88px);
  }

  .annotation-header {
    min-height: 104px;
    flex-basis: 104px;
    align-items: stretch;
    flex-direction: column;
    justify-content: center;
    gap: 8px;
    padding: 8px 10px;
  }

  .annotation-header-brand {
    width: auto;
    min-width: 0;
  }

  .brand-copy span {
    max-width: 220px;
  }

  .annotation-header-main {
    justify-content: space-between;
    gap: 6px;
  }

  .annotation-selection {
    gap: 5px;
  }

  .annotation-label-select {
    width: 116px;
  }

  .annotation-page-nav {
    gap: 3px;
    font-size: 10px;
  }

  .nav-button {
    width: 30px;
    padding: 0;
    overflow: hidden;
    font-size: 0;
  }

  .nav-button :deep(.el-icon) {
    font-size: 14px;
  }

  .annotation-header-actions {
    gap: 5px;
  }

  .ai-action {
    width: 34px;
    padding: 0;
    overflow: hidden;
    font-size: 0;
  }

  .ai-action :deep(.el-icon) {
    font-size: 14px;
  }

  .save-action {
    min-width: 58px;
    padding: 0 8px;
  }

  .annotation-image-list {
    width: 150px;
    min-width: 128px;
    flex-basis: 150px;
  }

  .image-list-item {
    min-height: 70px;
    grid-template-columns: 16px 52px minmax(0, 1fr);
    gap: 5px;
    padding: 8px 5px;
  }

  .thumbnail-frame {
    width: 52px;
    height: 42px;
  }

  .image-list-name {
    font-size: 10px;
  }

  .annotation-toolbar {
    min-height: 46px;
    flex-basis: 46px;
    flex-wrap: nowrap;
    gap: 5px;
    padding: 0 6px;
  }

  .annotation-tools-left,
  .annotation-tools-right {
    gap: 4px;
  }

  .canvas-tool {
    width: 28px;
    height: 28px;
  }

  .draw-action {
    padding: 0 6px;
    font-size: 11px;
  }

  .zoom-label,
  .annotation-zoom-slider,
  .fit-action {
    display: none;
  }

  .zoom-step {
    width: 25px;
  }

  .annotation-statusbar {
    gap: 8px;
    padding: 0 8px;
    font-size: 10px;
  }
}
</style>
