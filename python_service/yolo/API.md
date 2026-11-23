# YOLO ONNX 推理服务接口文档

YOLO 检测推理 HTTP 服务（`yolo_service.py`），与 `gsam_cpu/gsam_service.py`（GroundingDINO+SAM 预标注，8080）
并列部署，默认端口 **8200**。服务把「帧 → 预处理（letterbox+归一化）→ ONNX 推理 → 后处理（解码/NMS/去重）
→ 归一化结果」封装为接口，供 Java 后端 / 前端调用。

- 传输协议：HTTP（REST，JSON / multipart）
- 默认监听：`http://127.0.0.1:8200`
- 服务框架：Flask（`threaded=True`，CORS 已开启）
- 推理后端：ONNX Runtime（优先），`.pt` 权重无同名 `.onnx` 时回退 ultralytics

---

## 1. 启动与配置

```powershell
cd server\yolo
python -m pip install -r requirements.txt
python yolo_service.py --host 127.0.0.1 --port 8200 --storage-path D:\projects\machine-vision-test\server\data\algorithm-models --device auto
```

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址 |
| `--port` | `8200` | 监听端口（8080 留给 GSAM） |
| `--storage-path` | `<repo>/server/data/algorithm-models` | 模型目录，结构 `<模型ID>/<批次>/weights/best.pt|best.onnx` |
| `--model` | 无 | 默认权重，可重复；`.pt` 自动查找同名 `.onnx` |
| `--models-file` | 无 | 默认 models.json（Java 结构：`id/name/weights/labelIds`） |
| `--device` | `auto` | ONNX 设备：`auto` / `cpu` / `cuda` / `tensorrt` |
| `--confidence` | `0.25` | 默认置信度 |
| `--iou` | `0.7` | 默认 NMS IoU |
| `--imgsz` | `640` | 默认推理尺寸 |
| `--overlap` | `0.7` | 跨模型重叠去重阈值（对应参考实现 `filter_overlap`） |
| `--center-dist` | `50` | 跨模型中心距离去重阈值，像素（对应 `filter_center_dist_threshold`） |

> ONNX 文件缺失不会阻断推理：`.pt` 会走 ultralytics 回退。权重为 `.onnx` 时强制 ONNX。

---

## 2. 通用约定

- 成功响应 HTTP 200，JSON 带 `success: true`；失败带 `success: false` + `message`，HTTP 400（参数）/500（执行）。
- **坐标只有归一化（0~1）一种形式**：`centerX/centerY/boxWidth/boxHeight`（YOLO cxcywh），前端按宽高换算像素。
- `confidence` 取值 0~1；`labelId` 来自模型的 `labelIds` 映射（与 Java 标签表一致）。
- 推理串行使用 ONNX Runtime session（线程安全），session 按 `(模型路径, imgsz, 设备)` 缓存复用。
- 同类目标的去重规则：重叠率（交集/较小面积）`>= overlap` 或中心距离 `<= centerDistThreshold` 像素时，
  只保留置信度最高的一条；默认仅在不同模型之间去重（`crossModelOnly=false` 时同模型也去重）。
- 默认参数可被请求体同名字段逐次覆盖；**模型条目自带 `threshold` 时优先于请求级 `confidence`**。

---

## 3. 接口列表

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 / 探活 |
| GET | `/api/models` | 列出模型目录中可用权重 |
| POST | `/api/infer` | 单帧推理（JSON：本地路径 / base64） |
| POST | `/api/infer-upload` | 单帧推理（multipart 直接上传图片/帧） |
| POST | `/api/preannotate` | 单图预标注（响应与 GSAM 同形：objects + box/points） |
| POST | `/api/preannotate-zip` | 整包批量预标注（multipart ZIP，响应与 GSAM 同形） |
| POST | `/api/export` | PT -> ONNX 导出助手 |

---

## 4. GET /api/health

```json
{
  "success": true,
  "status": "ok",
  "service": "yolo-onnx",
  "modelLoaded": true,
  "loadedModels": 1,
  "defaultModels": [
    { "id": 1, "name": "demo", "weights": "D:\\...\\best.pt", "onnx": "D:\\...\\best.onnx", "labelIds": [10] }
  ],
  "device": "cpu",
  "storagePath": "D:\\...\\algorithm-models",
  "defaultConfidence": 0.25,
  "filterOverlap": 0.7,
  "filterCenterDistThreshold": 50.0
}
```

`device` 为 ONNX Runtime 实际启用的执行器（`cpu` / `cuda` / `tensorrt`）。

---

## 5. GET /api/models

扫描 `--storage-path` 下的 `best.pt` / `*.onnx`：

```json
{
  "success": true,
  "storagePath": "D:\\...\\algorithm-models",
  "total": 1,
  "models": [
    {
      "modelId": "1999453161454178304",
      "name": "20261116",
      "weights": "D:\\...\\weights\\best.pt",
      "onnx": "D:\\...\\weights\\best.onnx",
      "relativePath": "1999453161454178304\\20261116\\weights\\best.pt"
    }
  ]
}
```

---

## 6. POST /api/infer（单帧推理）

**请求**（`application/json`）

```json
{
  "imageBase64": "图片字节 Base64（允许 data:image/... 前缀）",
  "models": [
    {
      "id": 1999453161454178304,
      "name": "工服识别",
      "weights": "D:\\...\\best.pt",
      "labelIds": [10, 11, 12],
      "threshold": 0.25,
      "imgsz": 640
    }
  ],
  "confidence": 0.25,
  "iou": 0.7,
  "imgsz": 640,
  "overlap": 0.7,
  "centerDistThreshold": 50,
  "crossModelOnly": true
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `imagePath` / `imageBase64` / `frameBase64` | 三选一 | 服务端本地图片路径或帧 Base64（≤50 MB） |
| `models` | 否 | 模型数组，字段同 Java `models.json`；`.pt` 自动优先同名 `.onnx` |
| `modelPath` / `weights` | 否 | 单模型简化写法 |
| `modelId` | 否 | 从 `--storage-path` 中按模型 ID 查找权重 |
| `labelIds` / `classNames` | 否 | 配合 `modelPath` 的单模型标签映射 / 类名覆盖 |
| `confidence` | 否 | 置信度阈值，默认取服务默认值 |
| `iou` | 否 | NMS IoU，默认 0.7 |
| `imgsz` | 否 | 推理尺寸，默认模型元数据（通常 640） |
| `overlap` / `centerDistThreshold` | 否 | 跨模型去重阈值，默认 0.7 / 50px |
| `crossModelOnly` | 否 | 默认 true，仅跨模型去重 |

`models`、`modelPath`、`modelId` 都为空时使用启动参数 `--model` / `--models-file` 的默认模型，
否则返回 400。

**成功响应**

```json
{
  "success": true,
  "imageWidth": 1280,
  "imageHeight": 720,
  "elapsedMs": 42,
  "device": "cpu",
  "models": [
    { "id": 1999453161454178304, "name": "工服识别", "weights": "D:\\...\\best.pt", "onnx": "D:\\...\\best.onnx", "labelIds": [10] }
  ],
  "total": 1,
  "detections": [
    {
      "centerX": 0.5,
      "centerY": 0.5,
      "boxWidth": 0.15625,
      "boxHeight": 0.277778,
      "confidence": 0.9,
      "modelId": 1999453161454178304,
      "modelName": "工服识别",
      "classIndex": 0,
      "className": "police-hei",
      "labelId": 10,
      "box": { "centerX": 0.5, "centerY": 0.5, "boxWidth": 0.15625, "boxHeight": 0.277778, "confidence": 0.9 },
      "pixelBox": { "left": 540.0, "top": 260.0, "right": 740.0, "bottom": 460.0 }
    }
  ],
  "javaDetections": [
    { "modelId": 1999453161454178304, "labelId": 10, "centerX": 0.5, "centerY": 0.5, "boxWidth": 0.15625, "boxHeight": 0.277778, "confidence": 0.9 }
  ],
  "objects": [
    {
      "index": 0,
      "label": "police-hei",
      "score": 0.9,
      "box": { "centerX": 0.5, "centerY": 0.5, "boxWidth": 0.15625, "boxHeight": 0.277778 },
      "points": [ { "x": 0.42, "y": 0.36 }, { "x": 0.58, "y": 0.36 }, { "x": 0.58, "y": 0.64 }, { "x": 0.42, "y": 0.64 } ]
    }
  ]
}
```

- `detections`：完整结果（含 model/label/class/像素框）；
- `javaDetections`：与 Java `yolo_infer.py` 的 `detections.json` **完全一致**的字段集合，可直接落盘；
- `objects`：与 `gsam_cpu/API.md` 同形的预标注对象（矩形 4 角点，`maxPoints` 对 YOLO 不生效）。

`modelId` / `labelId` 缺失的检测不会进入 `javaDetections`（Java 侧需要标签映射）。

---

## 7. POST /api/infer-upload（上传帧）

`multipart/form-data`：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 图片 / 帧文件（≤50 MB） |
| `models` / `modelsJson` | 否 | 同 `/api/infer` 的模型数组（JSON 字符串） |
| `modelPath` / `modelId` | 否 | 单模型写法 |
| `confidence` / `iou` / `imgsz` / `overlap` / `centerDistThreshold` | 否 | 同 `/api/infer` |

响应结构同 `/api/infer`。

---

## 8. POST /api/preannotate（单图预标注，GSAM 同形）

与 `gsam_cpu/API.md` 的 `/api/preannotate` **响应结构一致**，便于前端复用绘制逻辑：

```json
{
  "imageBase64": "图片 Base64",
  "textPrompt": "person",
  "boxThreshold": 0.25,
  "textThreshold": 0.25,
  "maxPoints": 64,
  "models": [{ "id": 1, "weights": "D:\\...\\best.pt", "labelIds": [10] }]
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `imagePath` / `imageBase64` | 二选一 | 同 GSAM |
| `textPrompt` | 否 | 接受但不参与检测（YOLO 类别由模型固定） |
| `boxThreshold` | 否 | 检测阈值，映射为 `confidence` |
| `textThreshold` / `maxPoints` | 否 | 仅做范围校验（兼容 GSAM 客户端） |
| `models` / `modelPath` / `modelId` | 否 | 同 `/api/infer`，缺省用默认模型 |

响应：

```json
{
  "success": true,
  "imageWidth": 1280,
  "imageHeight": 720,
  "elapsedMs": 42,
  "device": "cpu",
  "objects": [
    {
      "index": 0,
      "label": "police-hei",
      "score": 0.9,
      "box": { "centerX": 0.5, "centerY": 0.5, "boxWidth": 0.16, "boxHeight": 0.28 },
      "points": [ { "x": 0.42, "y": 0.36 }, { "x": 0.58, "y": 0.36 }, { "x": 0.58, "y": 0.64 }, { "x": 0.42, "y": 0.64 } ]
    }
  ]
}
```

`points` 恒为矩形 4 角点（左上→右上→右下→左下），归一化 6 位小数。

---

## 9. POST /api/preannotate-zip（整包批量，GSAM 同形）

`multipart/form-data`，字段名 `file`，其余与 GSAM 批量接口一致：

| 表单字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 数据集 ZIP（≤8 GB） |
| `textPrompt` | 否 | 兼容字段，不参与检测 |
| `boxThreshold` / `textThreshold` / `maxPoints` | 否 | 兼容字段（`boxThreshold` 生效） |
| `paths` | 否 | JSON 字符串数组，只处理指定图片 |
| `models` / `modelsJson` / `modelPath` / `modelId` | 否 | 同 `/api/infer` |

响应：

```json
{
  "success": true,
  "total": 1200,
  "processed": 1180,
  "failed": 3,
  "failures": [{ "path": "a/b.jpg", "message": "图片解码失败 ..." }],
  "images": [
    { "path": "a/c.jpg", "imageWidth": 1280, "imageHeight": 853, "objects": [ { "index": 0, "label": "person", "score": 0.9, "box": {}, "points": [] } ] }
  ],
  "device": "cpu",
  "elapsedMs": 356000
}
```

单图失败只记入 `failures`（最多 50 条），不影响其余图片；ZIP 路径规范化拒绝 `..` / 绝对路径。

---

## 10. POST /api/export（PT -> ONNX）

```json
{ "ptPath": "D:\\...\\weights\\best.pt", "imgsz": 640, "opset": 12, "half": false, "dynamic": false, "device": "cpu" }
```

响应：`{ "success": true, "ptPath": "...", "onnxPath": "D:\\...\\weights\\best.onnx", "elapsedMs": 3200 }`。

> 导出也可用 CLI：`python yolo_export.py --pt best.pt --imgsz 640 --opset 12`，
> 或训练时直接导出：`python yolo_train.py ...`（默认导出，`--no-export` 关闭）。

---

## 11. 与 Java 后端 / 训练链路的对接

完整链路：

```
PT 训练（yolo_train.py / gsam_cpu/train.py）
  -> 导出 best.onnx（自动或 /api/export、yolo_export.py）
  -> Java 推理（yolo_infer.py，ONNX 优先，PT 回退）
  -> Flask 服务（/api/infer：frame -> 预处理 -> 推理 -> 后处理 -> 结果）
```

**Java 侧无需改动**：`YoloAlgorithmRuntimeServiceImpl.infer` 仍把 `best.pt` 路径写进 `models.json`，
`yolo_infer.py` 检测到同目录 `best.onnx` 就自动走 ONNX，缺失时回退 ultralytics。脚本 CLI 与输出契约不变：

```powershell
python yolo_infer.py --image image.jpg --models models.json --confidence 0.25 --output detections.json
```

`detections.json`：

```json
[
  { "modelId": 1, "labelId": 10, "centerX": 0.5, "centerY": 0.5, "boxWidth": 0.16, "boxHeight": 0.28, "confidence": 0.9 }
]
```

新增可选参数（Java 不传也有默认值）：`--imgsz`、`--iou`、`--overlap`、`--center-dist`、
`--device auto|cpu|cuda`、`--no-onnx`、`--filter-scope models|all`。

---

## 12. 限制与防护

| 项目 | 限制 |
| --- | --- |
| 单图 / 单帧 | ≤ 50 MB |
| ZIP 上传体 | ≤ 8 GB |
| ZIP 解压总量 | ≤ 10 GB |
| `imgsz` | 32 ~ 4096 |
| `maxPoints` | 3 ~ 1000（YOLO 仅校验，不生效） |
| 失败明细 | 批量最多 50 条 |
| 模型缓存 | 按 (路径, imgsz, 设备) 缓存 ONNX session，进程内复用 |
