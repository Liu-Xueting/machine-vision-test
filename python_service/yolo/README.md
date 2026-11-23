# YOLO11 模型训练、ONNX 导出与推理服务

算法模型页通过 Java 后端在本机调用 Ultralytics 训练。首轮使用 CPU 训练 `yolo11n.pt`，固定参数为 100 epochs、
640 图片尺寸；训练所需预训练权重会在首次启动训练时下载。训练完成后自动导出 ONNX，推理链优先用 ONNX Runtime。

## Python 环境

```powershell
cd D:\projects\machine-vision-test\server\yolo
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --timeout 300 --retries 10 -r requirements.txt
```

启动 Java 后端时，可通过以下环境变量覆盖默认值：

```powershell
$env:YOLO_PYTHON_PATH = "D:\projects\machine-vision-test\server\cvat\.venv\Scripts\python.exe"
$env:YOLO_TRAINING_SCRIPT = "D:\projects\machine-vision-test\server\yolo\yolo_train.py"
$env:YOLO_INFERENCE_SCRIPT = "D:\projects\machine-vision-test\server\yolo\yolo_infer.py"
$env:YOLO_MODEL_STORAGE_PATH = "D:\projects\machine-vision-test\server\data\algorithm-models"
```

训练和推理必须使用安装了 `ultralytics` 的同一个 Python 环境；ONNX 推理还需要 `onnxruntime`
（GPU 环境可改装 `onnxruntime-gpu`）。训练默认显式使用 CPU，机器没有 CUDA 时也可运行，但训练耗时会更长；
有 GPU 时可给 `yolo_train.py` 传 `--device 0`。

## 完整链路

```
PT 训练 -> 导出 ONNX -> 推理（ONNX 优先，PT 回退） -> 帧 -> 预处理 -> 推理 -> 后处理 -> 结果
```

1. **训练**：`yolo_train.py`（Java 调用，CLI 不变）训练结束后自动把 `best.pt` 导出为同目录 `best.onnx`，
   打印 `EXPORTED_ONNX:<path>`；导出失败只打印警告，不影响训练成功状态。
   增量微调可用 `gsam_cpu/train.py`（`freeze=10, lr0=0.001, epochs=50`，同样自动导出 ONNX）。
2. **导出助手**：`yolo_export.py --pt best.pt [--imgsz 640] [--opset 12]`，或服务接口 `POST /api/export`。
3. **Java 推理**：`yolo_infer.py` 的 CLI 与 `detections.json` 契约保持不变；模型条目仍传 `best.pt`，
   脚本会自动优先加载同名 `best.onnx`，ONNX 缺失/加载失败时回退 ultralytics PT。
4. **帧推理服务**：`yolo_service.py`（Flask，默认 8200）提供
   `/api/infer`、`/api/infer-upload`、`/api/preannotate`、`/api/preannotate-zip`，
   内部完成 letterbox 预处理、ONNX 推理、解码 + NMS + 跨模型去重，输出归一化 cxcywh。
   接口细节见 [`API.md`](API.md)。

## 训练和推理流程（Java 页面）

1. 在“训练数据”中导入包含图片的数据集，并在标注页保存 YOLO 边界框标注。算法模型绑定的数据集必须至少有两张已标注图片，且数据集标签需要与算法模型标签组完全一致。
2. 在“算法模型”中创建模型配置并选择训练数据集。
3. 点击“配置”并切换到“训练模式”，再点击对应模型行的“开始训练”。后端从数据集 ZIP 和已保存标注生成 YOLO 检测格式的数据，按约 80/20 划分训练集和验证集。
4. 训练成功后，`best.pt`（以及自动导出的 `best.onnx`）保存在 `YOLO_MODEL_STORAGE_PATH\<模型ID>\<训练批次>\weights\`。
5. 再次打开“配置”，切换到“推理模式”，选择一个或多个已训练完成的模型并保存。训练期间不能切换到推理模式。
6. 推理接口为 `POST /algorithm/model/inference`（multipart 字段 `file`）；标注页的“AI预标注”也会调用当前激活模型，并按所选标签显示检测框。多个激活模型的检测结果会合并返回。
7. 批量预标注可把数据集 ZIP 直接发给 `yolo_service.py` 的 `/api/preannotate-zip`，响应与 GSAM 批量接口同形。

> 若训练失败，页面训练状态悬浮提示会显示失败原因。启动训练需要网络访问以下载 `yolo11n.pt`；
> 之后每次训练都会生成独立权重目录，不会覆盖既有批次文件。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `yolo_train.py` | 训练 CLI（Java 调用），默认训练后导出 ONNX |
| `yolo_export.py` | PT -> ONNX 导出 CLI / 可复用函数 |
| `yolo_infer.py` | Java 推理脚本（ONNX 优先、PT 回退，输出 detections.json） |
| `yolo_onnx.py` | 推理核心：letterbox、ONNX session 缓存、解码、NMS、去重过滤 |
| `yolo_service.py` | Flask 帧推理 / 预标注 / 批量 / 导出服务（默认 8200） |
| `yolo_preannotate.py` | 旧的 AI 预标注入口（保持不变） |
| `API.md` | HTTP 接口文档 |
