# 场景化单模型（Scene-as-Model）改造契约
> 目标：每帧只做 **1 次前向推理**，彻底去掉"激活多模型循环 + 跨模型去重"。

## 1. 概念

| 概念 | 职责 |
|---|---|
| 默认模型 | `algorithm.training.base-weights`（当前 `yolo26n.pt`），仅作为场景首次训练的预训练权重 |
| 场景 | 唯一模型单元：持有一个 `best.pt` + 有序类别映射（模型下标 → 平台 labelId） |
| 激活 | 全局：激活场景 + 该场景下的激活类别 |
| 算法配置 | 绑定场景 + 小模型推理参数（confidence/iou/imgsz）+ 策略（分数/数量/持续时间/区域重叠） |
| 摄像头 | 绑定一个或多个算法；推理用算法场景，只保留激活类别 |

**关键事实（已在 ultralytics 8.4.208 源码确认）**：训练时若数据集 `nc` 与权重不同，`_initialize_yolo_model` 会覆盖 `nc` 并重建检测头，只迁移 backbone/neck 预训练权重。因此：
- 场景从 `yolo26n.pt`（80 类 COCO）起步，首次训练"手机"→ 产物 `nc = 1`，**不会残留 COCO 类别**；
- 追加"纸巾"用该场景现有 `best.pt` 作 base，数据集含全部历史类别 → `nc = 2`；
- 类别积累依赖"数据集全量重训"，历史数据由场景级 replay memory 提供。

## 2. 数据模型

### 2.1 新表 `yolo_scene`

```sql
CREATE TABLE yolo_scene (
  id                    bigint       NOT NULL COMMENT '场景ID',
  name                  varchar(100) NOT NULL COMMENT '场景名称',
  description           varchar(500)          COMMENT '描述',
  weights_path          varchar(500)          COMMENT '当前 best.pt 绝对路径',
  base_weights          varchar(500)          COMMENT '首次训练使用的预训练权重',
  class_label_ids       text                  COMMENT '有序类别映射：下标 i -> 平台 labelId',
  last_dataset_id       bigint                COMMENT '最近一次训练使用的数据集',
  training_status       varchar(20)  DEFAULT 'IDLE' COMMENT 'IDLE/PENDING/RUNNING/PAUSED/SUCCESS/FAILED',
  training_progress     int          DEFAULT 0,
  training_message      varchar(1000),
  training_count        int          DEFAULT 0,
  current_run_dir       varchar(500)          COMMENT '最近一次训练输出目录',
  resume_checkpoint_path varchar(500)         COMMENT '暂停时的 last.pt',
  training_started_at   datetime,
  training_finished_at  datetime,
  status                char(1)      DEFAULT '0',
  order_num             int          DEFAULT 0,
  tenant_id             varchar(20),
  create_dept bigint, create_by bigint, create_time datetime,
  update_by bigint, update_time datetime,
  PRIMARY KEY (id)
);
```

### 2.2 `yolo_algorithm_runtime` 改造

```sql
ALTER TABLE yolo_algorithm_runtime
  ADD COLUMN active_scene_id bigint NULL COMMENT '激活场景ID' AFTER mode,
  ADD COLUMN active_label_ids text NULL COMMENT '激活类别 labelId JSON 数组' AFTER active_scene_id;
-- active_model_ids 保留但不再读写（迁移完可删）
```

### 2.3 `yolo_algorithm_config` 改造

```sql
ALTER TABLE yolo_algorithm_config
  ADD COLUMN scene_id bigint NULL COMMENT '绑定场景ID' AFTER description,
  ADD COLUMN confidence decimal(5,4) NULL COMMENT '小模型置信度' AFTER scene_id,
  ADD COLUMN iou decimal(5,4) NULL COMMENT '小模型 NMS IOU' AFTER confidence,
  ADD COLUMN imgsz int NULL COMMENT '小模型推理尺寸' AFTER iou;
```

### 2.4 新表 `yolo_label_analysis_config`（取代 `yolo_model_analysis_config`）

```sql
CREATE TABLE yolo_label_analysis_config (
  id bigint NOT NULL,
  label_id bigint NOT NULL COMMENT '平台标签ID',
  analysis_type varchar(50) NULL COMMENT '检测类型（原 model.analysisType 语义）',
  threshold decimal(5,4) NULL COMMENT '分数策略阈值（原 model.threshold 语义）',
  tenant_id varchar(20), create_dept bigint, create_by bigint, create_time datetime,
  update_by bigint, update_time datetime,
  PRIMARY KEY (id), UNIQUE KEY uk_label (label_id)
);
```

### 2.5 废弃

- `yolo_algorithm_model`、`yolo_model_analysis_config`：清空数据并停止使用（保留表结构以便回滚）。
- 目录：`server/data/algorithm-models/**`、`server/data/replay-memory/model-*` 清空。
- 新目录：`server/data/scenes/<sceneId>/best.pt`、`runs/<runId>/`、`server/data/replay-memory/scene-<sceneId>/`。

## 3. 接口契约

### 3.1 场景 `/algorithm/scene`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/list` | 分页：`pageNum/pageSize/name/status`；行含 `id,name,description,weightsPath,classCount,classLabelIds,lastDatasetId,lastDatasetIds,trainingStatus,trainingProgress,trainingMessage,trainingCount,resumeCheckpointPath,status,orderNum,createTime` |
| GET | `/options` | `[{id,name,classCount,hasWeights}]`，供算法配置/摄像头下拉 |
| GET | `/{id}` | 详情 + `labels:[{labelId,name,color,classIndex,analysisType,threshold}]` |
| POST | `/` | `{name,description,initType,sourceSceneId,orderNum}`；`initType`: `DEFAULT`（base=默认模型，类别为空）/ `COPY`（复制 sourceSceneId 的 best.pt + 类别映射，物理拷贝快照） |
| PUT | `/` | `{id,name,description,orderNum,status}` |
| DELETE | `/{ids}` | 逗号分隔 |
| POST | `/{id}/train` | `{datasetIds:[id1,id2], labelIds:[]}`；多个数据集合并成一次全量训练。`datasetIds` 顺序由后端按类别下标重排（旧 `datasetId` 单值仍兼容）；`labelIds` 仅作白名单校验。成功后 `lastDatasetIds` 落 JSON 数组供续训复用 |
| POST | `/{id}/train/stop` | 暂停（落 PAUSED + resume_checkpoint_path） |
| POST | `/{id}/train/resume` | 从暂停点继续 |

### 3.2 全局激活配置：已物理删除

- 删除表 `yolo_algorithm_runtime`，删除 `GET/PUT /algorithm/scene/runtime`、`GET/PUT /algorithm/model/runtime` 及相关的 Java 类/BO/VO/Mapper。
- 不再有 `mode`（TRAINING/INFERENCE）、`activeSceneId`、`activeLabelIds` 概念；场景训练也不再检查 mode。
- 标签检测配置（analysisType/threshold）仍在 `yolo_label_analysis_config`，入口改为场景列表的「类别配置」。

### 3.3 标签分析配置 `/algorithm/label-analysis`

- `GET /list` → 全部记录
- `PUT /batch` → `[{labelId, analysisType, threshold}]` 批量 upsert

### 3.4 推理（路径不变）

- `POST /algorithm/model/inference`（multipart `file`，**必须传 `algorithmIds`**，逗号分隔）
- 解析顺序：
  1. 未传 `algorithmIds` → 报错"请选择至少一个算法后再推理"；任一算法不存在/已停用 → 报错，不静默丢弃；
  2. 每个算法必须已绑定场景且场景存在、有 `weightsPath`；多个算法绑定不同场景 → 报错"所选算法绑定的场景不一致"（保持每帧一次前向）；
  3. `confidence/iou/imgsz` = 算法的推理参数（为空回退全局配置）；
  4. **只下发 1 个模型**给 Python（`models=[{id: sceneId, name, weights, labelIds: scene.classLabelIds}]`）；
  5. 生效类别 = 所有选中算法的 `labelIds` 并集 ∩ 该场景 `classLabelIds`（算法未配置 `labelIds` 时兼容回退：其 `labelGroupIds` 展开后 ∩ 场景类别）；为空则报错。Python 收 `activeLabelIds`，Java 再按同一集合兜底过滤。
- 保留 `filterByAnalysisType` / 策略判定 / Kafka 发布顺序。
- 算法配置 `/algorithm/config`：新增必填 `labelIds`（只能是所绑定场景已训练的标签），`labelGroupIds` 降级为历史兼容字段；`GET /algorithm/scene/options` 的每个场景附带 `labels:[{labelId,name,color,classIndex}]` 供表单与摄像头级联使用。

### 3.5 Python `/api/yolo/infer`

- 请求新增可选 `activeLabelIds: [..]`：映射后 labelId 不在集合内的检测直接丢弃（在 Python 侧丢弃，减少传输）。
- `models[i].labelIds` 语义不变（下标 → 平台 labelId）。
- 多模型能力保留（CLI 仍可用），但服务端只传 1 个模型。

## 4. 训练流程

1. base = `scene.weightsPath`（存在）否则 `scene.baseWeights`（默认模型）。
2. 标签集 = `scene.classLabelIds` 对应标签 ∪ 各所选数据集的标签（按数据集顺序追加），新标签追加到末尾，已有类别顺序绝不变；`labelIds` 只校验、不影响顺序。
3. 数据集 = 所有所选数据集的标注（每个数据集独立切分 `max(1, n/5)` 验证集，全局唯一文件名）+ 场景 replay memory（`scene-<id>/`）中历史图片/标签，全量重训；若某类别在合并后的 `images/train` 中一张都没有则直接报错，避免"训了但学不到"。
4. 输出目录 `data/scenes/<id>/runs/<runId>/`，成功后 `best.pt` 覆盖 `data/scenes/<id>/best.pt`，并导出 `best.onnx`（配置开启时）。
5. 成功后：`weightsPath`、`classLabelIds`、`trainingCount+1`、`trainingStatus=SUCCESS` 原子更新；replay memory 合并本次数据。

## 5. 前端

- 新增「场景管理」页 `/algorithm/scene`：列表（训练状态/进度/类别数）+ 新建（默认初始化 / 从已有场景复制）+ 训练（**多选数据集**，按场景类别顺序自动对齐并显示「类别 / 类别下标 / 数据集 / 图片数」对照表）+ 暂停/继续 + 删除。
- 场景列表每行「类别配置」：编辑该场景标签的 analysisType / 阈值（原激活面板入口已移除）。
- 算法配置弹窗：**先选场景**（必填，只列有训练权重的场景），再多选「类别」（选项来自该场景已训练标签）；置信度/IOU/推理尺寸保留。
- 摄像头页：可多选算法；未选算法时不提交推理并给出提示；所选算法跨不同场景时拒绝推理；生效类别为所选算法勾选类别的并集，其他类别全部过滤。
- 菜单：新增场景管理；下线「算法模型」菜单项（页面文件保留不删）。

## 6. 迁移顺序

1. 执行 DDL（幂等）。
2. 清空 `yolo_algorithm_model` / `yolo_model_analysis_config` 数据，删除旧权重与 replay 目录。
3. 创建一个空场景（可选，`DEFAULT` 初始化）。
4. 执行 `update/remove_global_activation.sql`（删运行时配置表 + 增加 `yolo_algorithm_config.label_ids`）；推理调用必须携带 `algorithmIds`。

## 7. 验收

- 单场景推理每帧 1 次前向；日志/Python 侧只出现 1 个 `weights`。
- 训练：手机 → `nc=1`；再加纸巾 → `nc=2`，旧类仍可检出。
- 场景隔离：公司场景 pt 与医院场景 pt 互相独立，复制后修改互不影响。
- 算法类别过滤生效：所选算法勾选类别的并集之外的类别不出现在结果里；未选算法时推理接口报错。

## 7.1 部署前置（权重与运行数据不入库）

`.gitignore` 已忽略 `server/data/`、`*.pt`、`*.onnx`、`*.pth`、`__pycache__/`。因此：

- GPU 服务器必须在 `server/yolo26n.pt` 放置默认基础权重（或用 `YOLO_BASE_WEIGHTS` 指到别处），
  否则「默认模型初始化」场景会报基础权重不存在；
- 场景权重、数据集 ZIP、replay memory、训练产物均需随部署单独拷贝（或重建后重训）。

## 8. 实测验收记录（2026-11-18，CPU 开发机）

场景 `2122927071029063681`（冒烟场景，`DEFAULT` 初始化，base=`server/yolo26n.pt`）：

| 步骤 | 结果 |
|---|---|
| 训练①（手机，1 类，2 epochs 冒烟） | SUCCESS；`data.yaml` `names:["手机"]`；`best.pt` `nc=1`、`names={0:'手机'}`（无 COCO 残留）；`best.onnx` 已导出 |
| 训练②（追加纸巾，30 epochs，中途暂停→续训） | 暂停：`PAUSED` + `resume_checkpoint_path=.../last.pt`（文件存在）；续训：从第 4 轮继续 → SUCCESS |
| 类别累积顺序 | `classLabelIds=[手机, 纸巾]`，`labels=[{classIndex:0,手机},{classIndex:1,纸巾}]`，`best.pt` `nc=2`、`names={0:'手机',1:'纸巾'}` |
| replay memory | `data/replay-memory/scene-<id>/` 10 张（纸巾 6 + 手机 4，哈希去重），全量重训 |
| 推理（手机图） | 17 条，全为手机，最高 0.682 |
| 推理（纸巾图） | 6 条，全为纸巾，最高 0.629 |
| 激活过滤 | 激活=[纸巾] → 手机图 0 条 / 纸巾图 6 条；激活=[手机] → 纸巾图 0 条 / 手机图 17 条 |
| 单帧耗时（端到端 HTTP） | 0.14–0.24s（CPU + ONNX，单次前向；含 Java↔Python 传输） |
| 摄像头实时检测（本机 Integrated Camera 640×480） | 浏览器 `getUserMedia` 采集 → 640px JPEG → `/algorithm/model/inference` → 画布绘制归一化框；单帧 p50 214ms / p95 247ms（含 Java↔Python）；页面实测可见框与标签名 |
| Kafka 事件通道 | 本期不接入（`YOLO_KAFKA_ENABLED=false`）：`train` / `analysis` / `saveMedia` 发布均为空操作，主链路走 HTTP |

### 8.1 多数据集训练验收（场景 `2122957096969220098`）

| 步骤 | 结果 |
|---|---|
| 一次训练同时选「手机 + 纸巾」两个数据集（50 epochs） | SUCCESS；`data.yaml names:["手机","纸巾"]`；`lastDatasetIds=["2119987445171675137","2122560148374228994"]` |
| 合并后每类覆盖 | `images/train` 类别0(手机) 3 张 / 类别1(纸巾) 5 张；`images/val` 两类各 1 张；两个数据集各自切验证集，文件名全局唯一 |
| 推理回归 | 切到该激活场景后：手机原图 → 手机 0.857；纸巾原图 → 纸巾 0.730；运行时已恢复原配置 |
| 反序提交暂停/续训 | 故意按 `[纸巾, 手机]` 提交 → 后端重排为 `[手机, 纸巾]`；第 2 轮暂停（写入 `last.pt`）→ 续训 → SUCCESS；类别顺序与每类图片数保持一致 |

补充排查记录：另一场景「先训手机、后训纸巾后只识别手机」并非全量重训缺失——`best.pt` 两类均能以 0.86~0.97 检出纸巾原图；原因是所选算法 `smoke-alg` 的 `labelGroupIds` 只含「手机」标签组，`applyAlgorithmConfigs` 把纸巾整类过滤且不报错。改用同时包含两组标签的算法配置即可。另：replay memory 没有图片数量上限，每次训练整库合并（哈希去重），此前的 10 张只是该次测试数据总量。

### 8.2 删除全局激活 / 算法类别生效验收

| 步骤 | 结果 |
|---|---|
| `GET /algorithm/scene/options` | 每个场景附带 `labels`（监狱场景返回 手机 classIndex=0 / 纸巾 classIndex=1） |
| 推理不传 `algorithmIds` | `code=500`，`msg=请选择至少一个算法后再推理` |
| 算法只勾「手机」 | 手机原图 3 条（全为手机）；纸巾原图 0 条 |
| 算法只勾「纸巾」 | 纸巾原图 1 条（纸巾）；手机原图 0 条 |
| 同场景两个算法（手机 + 纸巾） | 手机图/纸巾图均返回对应类别，并集生效 |
| 两个算法绑定不同场景 | `code=500`，`msg=所选算法绑定的场景不一致，一次推理只能使用一个场景` |
| 运行时接口 | `/algorithm/scene/runtime`、`/algorithm/model/runtime` 映射已删除（旧 URL 落到 `{id}` 路由报参数类型错误） |
| DDL | `remove_global_activation.sql` 重复执行两次无报错；`yolo_algorithm_runtime` 已不存在，`yolo_algorithm_config.label_ids` 已存在 |

已知限制：`YoloPreannotationService`（数据集预标注）仍调用无算法上下文的 `infer(byte[])`，在新契约下会返回"请选择至少一个算法后再推理"；该接口目前没有前端调用方，如需恢复需给它增加 `algorithmIds` 参数。

联调中发现并修复的三个缺陷：

1. **续训类别丢失**：`classLabelIds` 只在训练成功时落库，暂停后续训按旧类别重建数据集 → 数据集标注不属于类别组而失败。修复：新增 `yolo_scene.pending_class_label_ids`，训练开始时写入本次类别顺序，续训优先用它，成功后清空。
2. **推理服务模型缓存不失效**：Python 侧 PT/ONNX 缓存键只有路径（ONNX 键为 路径+imgsz+device），重训覆盖同名 `best.pt/.onnx` 后仍返回旧模型（表现为重训后检测结果为空）。修复：缓存键加入文件 `mtime_ns + size`，并在换版本时清理同路径旧缓存。

3. **摄像头页列出不可用的算法**：下拉包含未绑定场景的算法配置，选中后其标签组会把结果全部滤掉，表现为"每帧 0 个目标"且无任何报错。修复：下拉只下发 `sceneId` 非空的配置，并在一个都没有时给出提示。

另：Java 下发 `crossModelOnly` 必须为 `true`（该参数语义是"只在跨模型之间去重"，单模型时等于不去重；置 `false` 会让 `filter_detections` 合并模型内部结果导致漏检）。

