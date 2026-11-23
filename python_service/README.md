# 算法 Python 统一服务（YOLO + GSAM）

把原先两个独立进程合并成一个可部署的 Flask 服务：

| 原服务 | 原端口 | 现状 |
| --- | --- | --- |
| `gsam_cpu/gsam_service.py` | 8080 | 合并进本服务，路由 `/api/gsam/*` |
| `server/yolo/yolo_service.py` | 8200 | 合并进本服务，路由 `/api/yolo/*` |

一个进程、一个端口，两组接口互不干扰；**实现代码仍是唯一一份**（`gsam_core.py`、`yolo_onnx.py`、
`yolo_export.py` 原地保留，本服务通过 sys.path 导入），训练/推理 CLI（`yolo_train.py`、`yolo_infer.py`）
继续由 Java 后端按原方式调用。

## 快速启动

```powershell
# 仓库根目录：D:\projects\machine-vision-test
python -m python_service --host 127.0.0.1 --port 8080 --device auto
```

常用参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址（服务器用 `0.0.0.0`；环境变量 `ALGORITHM_SERVICE_HOST`） |
| `--port` | `8080` | 监听端口（与原 GSAM 一致，Java 端不用改端口；环境变量 `ALGORITHM_SERVICE_PORT`） |
| `--device` | `auto` | 两个引擎共用的设备：`auto` / `cpu` / `cuda` |
| `--gsam-device` / `--yolo-device` | 跟随 `--device` | 单独覆盖某一引擎的设备 |
| `--gsam-dir` | `<repo>/python_service/gsam_cpu` | GSAM 实现目录（`gsam_core.py` 所在） |
| `--yolo-dir` | `<repo>/python_service/yolo` | YOLO 实现目录（`yolo_onnx.py` 所在） |
| `--storage-path` | `<repo>/server/data/algorithm-models` | 训练产出模型目录 |
| `--model` / `--models-file` | 空 | YOLO 默认推理权重 / Java 生成的 models.json |
| `--confidence` `--iou` `--imgsz` `--overlap` `--center-dist` | 0.25 / 0.7 / 640 / 0.7 / 50 | YOLO 默认推理参数（请求可覆盖） |
| `--box-threshold` `--text-threshold` `--max-points` | 0.25 / 0.25 / 64 | GSAM 默认参数（请求可覆盖） |
| `--use-sam` | 关闭 | GSAM 是否用 SAM 输出轮廓点（关闭时只输出矩形 4 角点） |
| `--preload` | 空 | 启动时预加载：`yolo` / `gsam` / `all`；默认首次请求时懒加载 |
| `--no-legacy-aliases` | 关闭 | 不注册无前缀历史路径，只保留 `/api/yolo/*`、`/api/gsam/*` |

```powershell
python -m python_service --port 8080 --preload gsam --use-sam
python -m python_service --host 0.0.0.0 --port 8080 --device cuda `
  --storage-path D:\data\algorithm-models --model D:\models\yolo26n.pt
```

## 接口

### 公共

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 服务信息 + 路由清单 + 模型目录 |
| GET | `/api/health` | 合并健康检查：`yolo`、`gsam`、`dedup`、`quality` 各自状态 |

`/api/health` 响应示例：

```json
{
  "success": true,
  "status": "ok",
  "service": "algorithm-python",
  "version": "1.0.0",
  "devices": { "yolo": "cpu", "gsam": "cpu" },
  "yolo": { "available": true, "loadedModels": 0, "storagePath": "...", "defaultModels": [] },
  "gsam": { "available": true, "loaded": false, "device": "cpu", "useSam": false }
}
```

### YOLO（`/api/yolo`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/yolo/health` | 已缓存模型数、默认模型、实际设备、模型目录 |
| GET | `/api/yolo/models` | 扫描 `<storage>/<模型ID>/<批次>/weights/**` 下的 `best.pt` / `*.onnx` |
| POST | `/api/yolo/infer` | JSON：`imagePath` / `imageBase64` / `frameBase64` + `models`/`modelPath`/`modelId` |
| POST | `/api/yolo/infer-upload` | multipart 字段 `file`，其余参数用表单字段 |
| POST | `/api/yolo/preannotate` | 与 GSAM 同形响应（`objects[].box/points`），类别由模型决定 |
| POST | `/api/yolo/preannotate-zip` | multipart 字段 `file`（ZIP）+ 可选 `paths`，批量预标注 |
| POST | `/api/yolo/export` | JSON：`ptPath` / `imgsz` / `opset` / `half` / `dynamic` |

`infer` 响应同时包含三种结构：`detections`（完整字段）、`javaDetections`（与 Java
`detections.json` 一致）、`objects`（与 GSAM 同形）。参数语义见
[`server/yolo/API.md`](../server/yolo/API.md)。

### GSAM（`/api/gsam`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/gsam/health` | `modelLoaded` / `device` / `useSam` |
| POST | `/api/gsam/preannotate` | JSON：`imagePath` / `imageBase64` + `textPrompt`（英文）+ 阈值 |
| POST | `/api/gsam/preannotate-zip` | multipart 字段 `file`（ZIP）+ `textPrompt` + 可选 `paths` |

字段与响应结构完全沿用 [`gsam_cpu/API.md`](../gsam_cpu/API.md)，Java 侧 `GsamPreannotationService`
无需改动。

### 图片去重（`/api/dedup`）

导入前重复图片检测（visualdedup）。详见 [`DEDUP.md`](DEDUP.md)。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/dedup/health` | visualdedup 是否可用 |
| POST | `/api/dedup/detect` | multipart：`file`（新 ZIP）+ 可选 `oldFile`（旧数据集 ZIP）/ `hashType` / `threshold` / `indexType` |

### 图片质量筛选（`/api/quality`）

去重之后的低质量图片（模糊/失真/噪点）检测（BRISQUE）。详见 [`QUALITY.md`](QUALITY.md)。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/quality/health` | brisque 是否可用 |
| POST | `/api/quality/detect` | multipart：`file`（新 ZIP）+ 可选 `threshold` / `excludePaths` |

### 兼容的历史路径（默认开启）

| 方法 | 路径 | 转发到 |
| --- | --- | --- |
| GET | `/api/models` | `/api/yolo/models` |
| POST | `/api/infer` | `/api/yolo/infer` |
| POST | `/api/infer-upload` | `/api/yolo/infer-upload` |
| POST | `/api/export` | `/api/yolo/export` |
| POST | `/api/preannotate` | `/api/gsam/preannotate`（Java 当前调用路径） |
| POST | `/api/preannotate-zip` | `/api/gsam/preannotate-zip`（Java 当前调用路径） |

> 旧版两个服务都有 `/api/preannotate`：合并后无前缀路径固定走 **GSAM**（保持 Java 后端兼容），
> YOLO 版本请改用 `/api/yolo/preannotate`。

## 与前端对接（Java 后端已移除）

Python 现在承接全部后端接口（`/auth/*`、`/system/*`、`/algorithm/*`），默认监听 **8080**：

```bash
python -m python_service --host 0.0.0.0 --port 8080 --device cuda
```

- 开发态：Vite proxy 把 `/dev-api` 转发到 `http://localhost:8080`（见 `web/vite.config.ts`）。
- 生产态：nginx 把 `/prod-api/` 反代到 `http://127.0.0.1:8080/`（见 `DEPLOY.md` 第 7.4 节）。
- 离线部署用 `start_offline.sh` / `start_offline.bat`，已内置端口 8080 与 MySQL 配置。

## 部署要点

1. Python 3.10+；`pip install -r python_service/requirements.txt`，GSAM 依赖见文件内注释。
2. 服务器部署目录结构：`python_service/`（统一服务本体内含 `gsam_cpu/`、`yolo/` 两个引擎子目录）；模型目录默认 `server/data/algorithm-models`，可用 `--storage-path` 指到持久化盘。
3. 只部署 YOLO 或只部署 GSAM 时，可以只装对应依赖：缺失的引擎会在健康检查里显示
   `available: false` 并附 `error`，相关接口返回 HTTP 503，进程本身不会启动失败。
4. 首次 GSAM 加载较慢（CPU 十几秒起），可加 `--preload gsam` 或在网关侧放宽健康检查超时；
   离线环境建议设置 `HF_HUB_OFFLINE=1`。
5. 生产环境建议用 gunicorn/waitress 托管 `python_service.app:create_app`，
   注意 GSAM 引擎内部串行、单进程更省显存，多 worker 会各自加载一份权重。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `app.py` | 入口：参数解析、应用装配、合并健康检查、兼容别名 |
| `engines.py` | 引擎装配：sys.path 注入、GSAM 延迟加载 holder、YOLO 状态摘要 |
| `yolo_routes.py` | YOLO 蓝图（`/api/yolo/*`） |
| `gsam_routes.py` | GSAM 蓝图（`/api/gsam/*`） |
| `yolo_models.py` | 模型目录扫描与请求级模型解析 |
| `common.py` | 共用图片读取、ZIP 解析、参数校验 |
| `dedup_core.py` / `dedup_routes.py` | 图片去重（visualdedup）核心与 `/api/dedup/*` 蓝图 |
| `quality_core.py` / `quality_routes.py` | 图片质量筛选（BRISQUE）核心与 `/api/quality/*` 蓝图 |
| `DEDUP.md` / `QUALITY.md` | 去重 / 质量筛选接口文档 |
| `DEPLOY.md` | 服务器部署指南（gunicorn/systemd、Java 对接地址） |
| `requirements.txt` | 合并依赖清单 |
| `__main__.py` | `python -m python_service` 入口 |
