# GSAM 预标注服务（GroundingDINO + SAM）

将 GroundingDINO 检测 + SAM 分割封装为 HTTP 接口，供 Java 后端调用。输入参数全部由调用方动态传入，
输出为每个目标的**边缘轮廓点**（外边界多边形点集），Java 转发给前端后在图片上绘制目标标注。

## 启动服务

```powershell
cd gsam_cpu
# 离线环境建议设置 HF_HUB_OFFLINE=1，跳过 HuggingFace 联网检查（首次加载可快数十秒）
$env:HF_HUB_OFFLINE = "1"
python gsam_service.py --host 127.0.0.1 --port 8080
```

启动时一次性加载 DINO/SAM 权重（CPU 下约十几秒），之后请求直接推理，无需重复加载。
默认权重路径为本目录 `weights/`，可用 `--dino-config / --dino-weights / --sam-checkpoint` 覆盖。

常用参数（也可作为默认值，请求体可逐次覆盖）：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址 |
| `--port` | `8080` | 监听端口 |
| `--box-threshold` | `0.25` | 检测置信度阈值 |
| `--text-threshold` | `0.25` | 文本匹配阈值 |
| `--max-points` | `64` | 单目标边缘点数上限 |
| `--device` | `auto` | 推理设备：`auto`（CUDA 可用则用 GPU，否则 CPU）/ `cpu` / `cuda` / `mps` |

部署到 GPU 服务器时直接 `python gsam_service.py --device auto`（或显式 `--device cuda`）；
指定 CUDA 但环境不可用会在启动时直接报错。`/api/health` 会返回实际使用的 `device`。

## 接口

### GET /api/health

```json
{ "success": true, "status": "ok", "modelLoaded": true, "device": "cpu" }
```

### POST /api/preannotate（单图）

请求（`imagePath` 与 `imageBase64` 二选一，Java 侧传 base64）：

```json
{
  "imageBase64": "Base64编码的图片字节",
  "textPrompt": "cat. dog.",
  "boxThreshold": 0.25,
  "textThreshold": 0.25,
  "maxPoints": 64
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `imagePath` | 二选一 | 服务端本地图片路径 |
| `imageBase64` | 二选一 | 图片 base64（允许带 `data:image/...;base64,` 前缀），≤50 MB |
| `textPrompt` | 是 | **英文**文本提示，多个词用 `.` 分隔，如 `"cat. dog."`（缺省结尾 `.` 会自动补） |
| `boxThreshold` | 否 | 检测阈值 0-1 |
| `textThreshold` | 否 | 文本阈值 0-1 |
| `maxPoints` | 否 | 单目标边缘点数上限 3-1000 |

> **文本提示必须是英文**：GroundingDINO 的文本编码器是 bert-base-uncased，中文会被切成 `[UNK]`。
> 实测同一张图 `dog.` 置信度 0.958，`狗` 仅 0.448 且匹配短语为空。因此 Java 侧会把中文标签
> 翻译成英文（标签英文别名 `prompt_en` 优先，其次内置中英词典）再调用本服务。

成功响应（HTTP 200）：

```json
{
  "success": true,
  "imageWidth": 1280,
  "imageHeight": 853,
  "elapsedMs": 3210,
  "device": "cpu",
  "objects": [
    {
      "index": 0,
      "label": "dog",
      "score": 0.871234,
      "box": { "centerX": 0.5, "centerY": 0.55, "boxWidth": 0.4, "boxHeight": 0.35 },
      "points": [{ "x": 0.31, "y": 0.28 }, { "x": 0.62, "y": 0.31 }]
    }
  ]
}
```

- `box`：YOLO 归一化框（cxcywh，0-1），由掩码外接矩形计算，可直接存为标注框。
- `points`：归一化边缘点（0-1，6 位小数），前端据此绘制目标边缘多边形。
  坐标只有归一化一种形式（`pointsPixel` 已移除，避免冗余网络数据）。
- 未检测到目标时 `objects` 为空数组；SAM 分割失败的目标退化为只有 `box`、`points` 为空。

失败响应：HTTP 400/500，`{ "success": false, "message": "原因" }`。

curl 示例：

```powershell
$body = @{
  imageBase64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes("images\dog.jpg"))
  textPrompt  = "dog."
} | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1:8080/api/preannotate -Method Post -Body $body -ContentType 'application/json'
```

### POST /api/preannotate-zip（整包批处理）

把整个数据集 ZIP 一次上传，服务端逐图检测+分割后一次性返回，供 GPU 服务器批量预标注使用。
`multipart/form-data`，字段名 `file`：

| 表单字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | ZIP 文件（≤8 GB） |
| `textPrompt` | 是 | **英文**文本提示 |
| `boxThreshold` / `textThreshold` / `maxPoints` | 否 | 同单图接口 |
| `paths` | 否 | JSON 字符串数组，只处理指定图片（Java 侧用于跳过已有标注的图片）；缺省处理 ZIP 内全部图片 |

响应：

```json
{
  "success": true,
  "total": 1200,
  "processed": 1180,
  "failed": 3,
  "failures": [{ "path": "a/b.jpg", "message": "图片解码失败 ..." }],
  "images": [
    { "path": "a/b.jpg", "imageWidth": 1280, "imageHeight": 853, "objects": [ { "label": "dog", "score": 0.9, "box": { }, "points": [ ] } ] }
  ],
  "device": "cuda",
  "elapsedMs": 356000
}
```

- 逐图独立容错：单张图片解码失败只记入 `failures`，不影响其余图片（`failures` 最多回传 50 条）。
- 解压总量防护 10 GB；路径与 Java 侧 `validateEntryName` 同规则规范化（拒绝 `..`、绝对路径）。
- 上传先落盘临时文件再解析（兼容分块传输），处理完成后自动删除。
- 服务同步处理，长耗时由调用方超时控制（Java 侧 `algorithm.gsam.batch-timeout-seconds`）。

## 与 Java 后端对接

`server/ruoyi-admin/src/main/resources/application.yml` 中的配置：

```yaml
algorithm:
  gsam:
    service-url: ${GSAM_SERVICE_URL:http://127.0.0.1:8080}  # 本服务地址
    box-threshold: ${GSAM_BOX_THRESHOLD:0.25}               # 默认检测阈值
    text-threshold: ${GSAM_TEXT_THRESHOLD:0.25}             # 默认文本阈值
    max-points: ${GSAM_MAX_POINTS:64}                       # 默认边缘点数上限
    timeout-seconds: ${GSAM_TIMEOUT_SECONDS:300}            # 单图调用超时
    batch-timeout-seconds: ${GSAM_BATCH_TIMEOUT_SECONDS:3600} # 批量调用超时
```

Java 侧入口：

- `GsamPreannotationService`：单图走 base64 + `/api/preannotate`；批量把数据集 ZIP 整个
  multipart（分块传输）发给 `/api/preannotate-zip`，结果逐图入库。
- `POST /algorithm/dataset/{id}/gsam-pre-annotations?imagePath=&labelId=`（可选 `textPrompt`、`boxThreshold`、`textThreshold`、`maxPoints`），
  不传 `textPrompt` 时依次取标签英文别名 `promptEn`、标签名经内置词典翻译。
- `POST /algorithm/dataset/{id}/gsam-pre-annotations/batch?labelId=&overwrite=`：
  整包批量预标注并**直接写入标注表**；默认跳过已有标注的图片，`overwrite=true` 覆盖。
  返回 `{total, processed, skipped, failed, objects, edgeObjects, prompt, device, elapsedMs, failures}`。
- **标签英文别名**：`yolo_target_label.prompt_en`（标签管理页可编辑，选填）；为空时由
  `GsamPromptTranslator` 内置中英词典兜底，仍未命中则原样传入并记警告日志。
  存量库执行 `script/sql/update/algorithm_labels_prompt_en.sql` 一次。
- 标注表 `yolo_dataset_image_annotation` 的 `points` 列保存边缘点 JSON（存量库执行
  `script/sql/update/algorithm_dataset_gsam_points.sql` 一次）。
- **导出 YOLO-seg**：`POST /algorithm/dataset/export` 导出的 ZIP 内，除原图片外还附带
  `labels/<与图片同构路径>.txt`（`class x1 y1 x2 y2 ...` 归一化多边形；无边缘点的框转四角点）
  与根目录 `classes.txt`（类别索引按数据集标签 orderNum/name 升序）。

前端"AI预标注"按钮调用单图接口，返回的边缘点在图片上绘制为多边形标注，随标注一起保存；
"批量预标注"按钮调用批量接口直接入库。平台内训练数据仍为 YOLO 框格式，不改变 detect 训练流程。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `gsam_core.py` | 核心逻辑：模型加载、DINO 检测、SAM 分割、边缘轮廓点提取 |
| `gsam_service.py` | Flask HTTP 服务（参数校验、错误处理、CORS） |
| `train.py` | YOLO 增量训练 + 自动导出 ONNX（`python train.py <data.yaml>`） |
| `run_gsam.py` / `run_gsam copy.py` | 原始单图调试脚本，保持不变 |
| `config/` `weights/` | DINO 配置与两个模型权重 |
