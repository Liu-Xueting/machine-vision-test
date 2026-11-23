# 离线部署：需要下载的东西清单

适用场景：**本地机 Windows 不能直接用**（wheel 平台不兼容），已有一台**与离线服务器同 OS/架构的 Linux 联网机**。
所有下载都在这台 Linux 联网机上做，产物打包拷到离线服务器；**离线服务器零 pip、零联网**。

流程：先在 Windows 下载 C 项的源码放到 `python_service/third_party/`（见 `third_party/README.md`），
连同源码上传到这台 Linux 联网机，再跑 [`download_offline.sh`](download_offline.sh)：脚本负责 B 项下载 + A/C 项组装打包。
**A 项 Python 解释器需单独在离线服务器安装，脚本不负责。**
下面是"到底下了哪些东西"的清单，供核对。

---

## A. Python 解释器（离线服务器要装）

- **Python 3.12.x**（与联网机一致，建议 3.12.8）的 Linux 安装包/源码。
  从 python.org 下载 `Python-3.12.8.tgz` 源码编译，或对应发行版的离线安装包。
  离线服务器必须装同版本 Python（这是运行服务的解释器，不走 pip）。

---

## B. Python 依赖 wheel（pip download，自动含传递依赖）

来源文件：`requirements-offline.txt`（CPU）或改过的 `requirements-gpu.txt`（GPU）。
`pip download` 会**自动把传递依赖一起下下来**，所以你只需按这个文件下，最终 `wheelhouse/` 里会有几十~上百个 `.whl`。

主要包（直接依赖，传递依赖由 pip 自动补）：

| 类别 | 包 |
| --- | --- |
| Web | Flask, flask-cors, Werkzeug, Jinja2, MarkupSafe, click, itsdangerous, blinker |
| 数值/图像 | numpy, pillow, opencv-python, PyYAML, requests, packaging, tqdm, psutil, scipy, scikit-image, pandas, matplotlib, seaborn, shapely |
| 去重 | visualdedup, rich |
| 质量筛选 | brisque, libsvm-official |
| YOLO | ultralytics, ultralytics-thop, ultralytics-platform, onnxruntime, onnx, onnxslim, thop |
| GSAM | torch, torchvision, timm, transformers, tokenizers, huggingface_hub, safetensors, addict, yapf, supervision, **pycocotools** |
| typing | typing_extensions, typing-inspection |

### GPU 额外依赖（按离线服务器驱动选一个 CUDA）

`torch` / `torchvision` 要换成 CUDA 版，用 PyTorch  CUDA index 下载：

| CUDA（驱动需支持） | torch（带 local 后缀） | torchvision（带 local 后缀） | 下载源 |
| --- | --- | --- | --- |
| cu130（≥13.0） | `2.14.1+cu130` | `0.29.1+cu130` | `https://download.pytorch.org/whl/cu130` |
| cu124（≥12.4） | `2.6.0+cu124` | `0.21.0+cu124` | `https://download.pytorch.org/whl/cu124` |
| cu121（≥12.1） | `2.5.1+cu121` | `0.20.1+cu121` | `https://download.pytorch.org/whl/cu121` |

> ⚠️ **torch/torchvision 必须写带 `+cuXXX` 的完整版本号**。如果只写 `torch==2.6.0`，
> pip 会从你的主 PyPI 镜像（如清华源）下载 **CPU 版**（`torch-2.6.0-...whl`），
> 因为 CPU 版不带后缀也满足 `==2.6.0`；CUDA 版只在 PyTorch index 上、带 `+cu124` 后缀。
> 脚本 `download_offline.sh` 已自动加好后缀。
>
> ⚠️ **不要手动锁定 sympy 版本**：torch 2.6.0 要求 `sympy==1.13.1`，与旧锁文件的 1.14.0 冲突。
> 已从 `requirements-offline.txt` 移除 sympy 固定版本，交给 pip 随 torch 自动解析。

GPU 版会自动下载额外的一批运行库（体积数 GB）：

- `nvidia-cuda-runtime-cuXX`、`nvidia-cudnn-cuXX`、`nvidia-cublas-cuXX`、`nvidia-nccl-cuXX` 等
- Linux 上可能是 `cuda-toolkit[cublas,cudart,...]==13.2.2`、`cuda-bindings`、`triton` 等

这些都在 `wheelhouse/` 里，`pip install --target vendor` 时会装进 `vendor/nvidia/`。
**离线服务器不需要另装 CUDA Toolkit**，只要有 NVIDIA 驱动 + 这些 wheel 里的运行库。

> 不要用地锁定清单里的 `torch==2.15.0`：PyPI 上它是 CUDA 13.2（要很新的驱动），
> 且 CUDA index 里没有 2.15.0。GPU 必须按上表选版本对。

---

## C. 非 PyPI 源码包（pip download 下不到，Windows 下载源码传上来）

这两个包**不在 PyPI**，但**开发机（Windows）跑这个项目时已经装过了**——直接把已安装的版本拷到
`python_service/third_party/`，随源码一起上传到 Linux 联网机即可，**不必重新下载**。
部署脚本从 `third_party/` 拷进 `vendor/`，**不访问 GitHub**。
拷贝命令（PowerShell）和目录结构见 [`third_party/README.md`](third_party/README.md)。

| 包 | Windows 下载来源 | 放置目录（Linux 机上，随源码上传） |
| --- | --- | --- |
| groundingdino-py | `https://github.com/IDEA-Research/GroundingDINO` → Download ZIP | `python_service/third_party/GroundingDINO/`（内含 `groundingdino/` 子目录） |
| segment-anything | `https://github.com/facebookresearch/segment-anything` → Download ZIP | `python_service/third_party/segment-anything/`（内含 `segment_anything/` 子目录） |

> 脚本要拷的是 `third_party/GroundingDINO/groundingdino/` 和 `third_party/segment-anything/segment_anything/`
> 这两个子目录，缺任何一个脚本会直接报错。两者都是纯 Python、无 `.so`，Windows 下载的源码可直接给 Linux 用。

---

## D. 项目自带文件（不是下载，是拷贝，但要一起打包）

这些在 `python_service/` 目录里，直接从项目拷，无需下载：

```
python_service/                      # 服务源码
  app.py, engines.py, common.py, *_routes.py, *_core.py, yolo_models.py, __init__.py, __main__.py
  gsam_cpu/config/groundingdino_swint_ogc.py
  gsam_cpu/weights/groundingdino_swint_ogc.pth
  gsam_cpu/weights/sam_vit_b_01ec64.pth
  yolo/                              # yolo_onnx.py / yolo_export.py（引擎实现，被服务按需导入）
```

另外，YOLO 训练/推理脚本 `yolo_train.py` / `yolo_infer.py` 若 Java 后端也要在离线服务器上调用，
一并带上；模型权重（训练产出 `best.pt` / `best.onnx`）按实际情况拷贝。

---

## E. 打包与传输

Linux 联网机上最终产物：

```
algorithm-service-offline.tar      # 未 gzip 压缩：whl/pth 本身已压缩，-z 收益极小但极慢
├── python_service/    # D 项源码 + 权重 + 配置
└── vendor/            # B 项全部 wheel + C 项两个非 PyPI 包
```

> 打包用 `tar -cf`（不压缩）秒级完成；旧版用 `tar -czf`（gzip）会卡在压缩几 GB 数据很久。

`wheelhouse/`（下载的原始 .whl）可选一并带上作备份（占空间较大）。

传输到离线服务器后用 `tar -xf` 解压，按 `DEPLOY.md` 第 2 节设 `PYTHONPATH=vendor`、
`HF_HUB_OFFLINE=1`，`python3 -m python_service --device cuda` 启动即可。
