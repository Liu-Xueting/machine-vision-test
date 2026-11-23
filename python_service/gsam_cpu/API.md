# GSAM 预标注服务接口文档

GroundingDINO + SAM 预标注 HTTP 服务（`gsam_service.py`），供 Java 后端调用。
输入图片与动态参数，输出目标检测框与边缘点（归一化坐标），Java 解析后转发前端绘制标注。

- 传输协议：HTTP（REST，JSON / multipart）
- 默认监听：`http://127.0.0.1:8080`
- 服务框架：Flask（`threaded=True`，CORS 已开启）

---

## 1. 启动与配置

```powershell
cd gsam_cpu
$env:HF_HUB_OFFLINE = "1"   # 离线环境建议设置，跳过 HuggingFace 联网检查
python gsam_service.py --host 127.0.0.1 --port 8080 --device auto
```

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址 |
| `--port` | `8080` | 监听端口 |
| `--device` | `auto` | 推理设备：`auto` / `cpu` / `cuda` / `mps` |
| `--use-sam` | 关闭 | 是否启用 SAM 分割输出多边形轮廓点；**默认关闭，只输出矩形 4 角点** |
| `--dino-config` | `config/groundingdino_swint_ogc.py` | GroundingDINO 配置路径 |
| `--dino-weights` | `weights/groundingdino_swint_ogc.pth` | GroundingDINO 权重路径 |
| `--sam-checkpoint` | `weights/sam_vit_b_01ec64.pth` | SAM 权重路径 |
| `--box-threshold` | `0.25` | 检测置信度默认值（请求可逐次覆盖） |
| `--text-threshold` | `0.25` | 文本匹配阈值默认值（请求可逐次覆盖） |
| `--max-points` | `64` | 边缘点数上限默认值（请求可逐次覆盖） |

> 启动时一次性加载模型（幂等、线程安全）。`--device auto` 时 CUDA 可用则用 GPU，否则 CPU；
> 指定 `cuda`/`mps` 但环境不可用会在启动时直接报错。

---

## 2. 通用约定

- 所有成功响应均为 HTTP 200，JSON 带 `success: true`。
- 所有失败响应带 `success: false` 与 `message` 说明，HTTP 状态码 400（参数错误）或 500（执行错误）。
- **坐标只有归一化（0~1）一种形式**：`box` 为 YOLO cxcywh，`points` 为归一化 `{x, y}` 点集（6 位小数）。前端按图片宽高换算成像素。
- 支持图片格式：`.jpg .jpeg .png .bmp .webp .tif .tiff`。
- **文本提示必须为英文**：GroundingDINO 文本编码器为 bert-base-uncased，中文会被切成 `[UNK]`。
  多个词用 `.` 分隔（如 `"bone. fracture."`），缺省结尾 `.` 会自动补全。
- 推理串行执行（引擎内部有锁），并发请求会排队。

---

## 3. 接口列表

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 / 探活 |
| POST | `/api/preannotate` | 单图预标注（JSON，`imageBase64` 或 `imagePath`） |
| POST | `/api/preannotate-zip` | 整包批量预标注（multipart 上传 ZIP） |

---

## 4. GET /api/health

健康检查，Java 可用于探活，返回实际推理设备与 SAM 开关状态。

**响应示例**

```json
{
  "success": true,
  "status": "ok",
  "modelLoaded": true,
  "device": "cpu",
  "useSam": false
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `success` | boolean | 是否正常 |
| `status` | string | 固定 `ok` |
| `modelLoaded` | boolean | 模型是否已加载 |
| `device` | string | 实际推理设备（`cpu` / `cuda` / `mps`） |
| `useSam` | boolean | 是否启用了 SAM 分割 |

---

## 5. POST /api/preannotate（单图预标注）

**请求**

- Content-Type：`application/json;charset=UTF-8`
- 图片通过 `imagePath` 或 `imageBase64` 二选一提供（**Java 侧使用 `imageBase64`**）。

```json
{
  "imageBase64": "图片字节的 Base64 编码（允许带 data:image/...;base64, 前缀）",
  "textPrompt": "bone.",
  "boxThreshold": 0.25,
  "textThreshold": 0.25,
  "maxPoints": 64
}
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `imagePath` | string | 二选一 | — | 服务端本地图片路径 |
| `imageBase64` | string | 二选一 | — | 图片 Base64（≤50 MB） |
| `textPrompt` | string | 是 | — | 英文文本提示，非空 |
| `boxThreshold` | number | 否 | `0.25` | 检测阈值，0~1 |
| `textThreshold` | number | 否 | `0.25` | 文本匹配阈值，0~1 |
| `maxPoints` | number | 否 | `64` | 单目标边缘点数上限，3~1000 |

**成功响应（HTTP 200）**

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
      "label": "bone",
      "score": 0.871234,
      "box": {
        "centerX": 0.5,
        "centerY": 0.55,
        "boxWidth": 0.4,
        "boxHeight": 0.35
      },
      "points": [
        { "x": 0.3, "y": 0.375 },
        { "x": 0.7, "y": 0.375 },
        { "x": 0.7, "y": 0.725 },
        { "x": 0.3, "y": 0.725 }
      ]
    }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `success` | boolean | 是否成功 |
| `imageWidth` | number | 图片像素宽 |
| `imageHeight` | number | 图片像素高 |
| `elapsedMs` | number | 服务端推理耗时（毫秒） |
| `device` | string | 推理设备 |
| `objects` | array | 检测到的目标列表，未检测到目标时为空数组 |

**object 字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `index` | number | 目标序号（从 0 开始） |
| `label` | string | 匹配到的短语 |
| `score` | number | 置信度（0~1） |
| `box` | object | 归一化矩形框（YOLO cxcywh） |
| `box.centerX` / `centerY` | number | 框中心（0~1） |
| `box.boxWidth` / `boxHeight` | number | 框宽高（0~1） |
| `points` | array | 归一化点集 `{x, y}`（0~1） |

> **`points` 语义随 `--use-sam` 变化**：
> - `--use-sam` 关闭（默认）：矩形的 **4 个角点**，顺序为左上 → 右上 → 右下 → 左下。
> - `--use-sam` 开启：SAM 掩码外轮廓点（降采样至 `maxPoints` 个以内）；SAM 分割失败的目标退化为 `points` 为空数组、仅保留 `box`。

**失败响应**

| HTTP 状态码 | 示例 |
| --- | --- |
| 400（参数错误） | `{ "success": false, "message": "imagePath 与 imageBase64 只能提供一个" }` |
| 500（执行错误） | `{ "success": false, "message": "预标注执行失败：..." }` |

---

## 6. POST /api/preannotate-zip（整包批量预标注）

- Content-Type：`multipart/form-data`，字段名 `file`（ZIP 文件）。
- 服务端同步逐图处理，一次性返回全部结果（长耗时由调用方超时控制）。

**请求表单字段**

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `file` | file | 是 | — | 数据集 ZIP（≤8 GB） |
| `textPrompt` | string | 是 | — | 英文文本提示，非空 |
| `boxThreshold` | number | 否 | `0.25` | 检测阈值，0~1 |
| `textThreshold` | number | 否 | `0.25` | 文本匹配阈值，0~1 |
| `maxPoints` | number | 否 | `64` | 边缘点数上限，3~1000 |
| `paths` | string | 否 | 全部图片 | JSON 字符串数组，只处理指定图片（Java 用于跳过已有标注的图片） |

**成功响应（HTTP 200）**

```json
{
  "success": true,
  "total": 1200,
  "processed": 1180,
  "failed": 3,
  "failures": [
    { "path": "a/b.jpg", "message": "图片解码失败 ..." }
  ],
  "images": [
    {
      "path": "a/c.jpg",
      "imageWidth": 1280,
      "imageHeight": 853,
      "objects": [ { "label": "bone", "score": 0.9, "box": {}, "points": [] } ]
    }
  ],
  "device": "cuda",
  "elapsedMs": 356000
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `success` | boolean | 是否成功 |
| `total` | number | 参与处理的图片总数（含失败） |
| `processed` | number | 成功处理的图片数（含未检测到目标的图片） |
| `failed` | number | 处理失败的图片数 |
| `failures` | array | 失败明细 `{path, message}`，最多回传 50 条 |
| `images` | array | 逐图结果 `{path, imageWidth, imageHeight, objects[]}` |
| `device` | string | 推理设备 |
| `elapsedMs` | number | 服务端总耗时（毫秒） |

**失败响应**

| HTTP 状态码 | 说明 |
| --- | --- |
| 400 | ZIP 无效、缺少图片、参数错误、上传超限 |
| 500 | 批量执行异常 |

---

## 7. 限制与防护

| 项目 | 限制 |
| --- | --- |
| 单图大小 | ≤ 50 MB |
| ZIP 上传体 | ≤ 8 GB |
| ZIP 解压总量 | ≤ 10 GB |
| 边缘点数（单目标） | 3 ~ 1000 |
| 失败明细回传条数 | 批量最多 50 条 |
| ZIP 路径安全 | 规范化并拒绝 `..`、绝对路径，防止目录穿越 |
| 单图容错 | 批量中单张图片解码失败仅记入 `failures`，不影响其余图片 |

---

## 8. 与 Java 后端的对接关系

- 单图：Java 读取图片字节 → Base64 → `POST /api/preannotate`。
- 批量：Java 把数据集 ZIP 分块上传 → `POST /api/preannotate-zip`，结果逐图入库。
- Java 侧配置（`application.yml`）：
  - `algorithm.gsam.service-url`：本服务地址（默认 `http://127.0.0.1:8080`）
  - `algorithm.gsam.timeout-seconds`：单图调用超时（默认 300s）
  - `algorithm.gsam.batch-timeout-seconds`：批量调用超时（默认 3600s）

---

## 9. YOLO ONNX 推理服务（配套）

GSAM 负责零样本预标注；训练后的 YOLO 模型推理由并列部署的 `server/yolo/yolo_service.py` 提供
（默认 `http://127.0.0.1:8200`），接口契约详见 `server/yolo/API.md`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 探活，返回已加载模型数与 ONNX 设备 |
| POST | `/api/infer` | 帧推理：letterbox 预处理 -> ONNX 推理 -> NMS/去重 -> 归一化 cxcywh 结果 |
| POST | `/api/infer-upload` | multipart 上传帧推理 |
| POST | `/api/preannotate` | 单图预标注，响应与本文件第 5 节完全同形（`objects[].box/points`） |
| POST | `/api/preannotate-zip` | 整包批量预标注，响应与本文件第 6 节完全同形 |
| POST | `/api/export` | PT -> ONNX 导出助手 |

训练链路：`gsam_cpu/train.py`（或 Java 的 `yolo_train.py`）训练 PT 后自动导出同名 `best.onnx`，
Java 现有推理脚本 `yolo_infer.py` 会自动优先使用 ONNX，无需修改 Java 代码。
