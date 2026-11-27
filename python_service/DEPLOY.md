# Python 算法服务 —— 离线部署指南

目标：**离线服务器上零 `pip install`、零联网**。所有 `pip download` / `pip install` 操作
**全部在你手头那台能联网的本地电脑上完成**，把装好的 `vendor/` 打成压缩包传到离线服务器，解压即用。

文中有两个角色，务必分清：

- **本地机** = 你面前这台**能联网**的 Windows/Linux 电脑。所有 `pip download`、`pip install` 命令在它上面执行。
- **离线服务器** = 真正跑服务的那台 GPU 机器，**不能联网、不执行任何 pip**。它只做：解压 → 设 `PYTHONPATH` → 启动。

服务本身是一个常驻 Flask HTTP 服务（默认 8080 端口），同时提供：
GSAM 预标注、YOLO 推理/预标注、图片去重（visualdedup）、图片质量筛选（BRISQUE）。

---

## 0. 核心原则（务必先读）

1. **离线服务器不执行任何 `pip`，也不联网。** 所有下载/安装都在【本地机】完成，结果拷过去。
2. **本地机必须与离线服务器"三一致"**：操作系统、CPU 架构、Python 版本。
   因为 `torch / numpy / opencv / onnxruntime / libsvm-official` 都是**平台相关的二进制包**。
   - ⚠️ **最易踩的坑**：如果本地机是 **Windows**、离线服务器是 **Linux**，那么本地下载的 wheel
     **全部不能给服务器用**（`.whl` 平台不兼容），到服务器启动会直接报错。
     这种情况下，必须用一台**与服务器同 OS/架构的联网机器**（或在本地装 Linux 虚拟机/WSL/Docker）来做下载。
   - 若两边都是 Windows x86_64 / Python 3.12.8，则按本文档直接操作即可（本开发机即此组合）。
3. 采用 **vendor 目录**方案：把所有 Python 包装进一个 `vendor/` 文件夹，
   离线服务器通过设置 `PYTHONPATH` 指向它来运行。vendor 是纯文件夹，无绝对路径依赖，拷到哪里都能用。

整体流程（左侧联网，右侧离线）：

```
【本地机 · 能联网】                          【离线服务器 · 不能联网】
──────────────────                          ──────────────────────
装同版本 Python（同 OS/架构）               装同版本 Python（官方离线安装包）
   │                                          │
pip download → wheelhouse（下载所有 wheel）      │
   │                                          │
pip install --target vendor（从本地 wheel 装）   │
   │                                          │
拷入 groundingdino / segment_anything 源码      │
拷入权重 / 配置 / 模型                           │
   │                                          │
打包 zip ────（U盘/内网传输）──────────────→  解压
                                              PYTHONPATH=vendor python -m python_service
                                              （全程无 pip、无联网）
```

---

## 1. 本地机准备（联网，有 pip）

### 1.1 安装与目标机一致的 Python

以 **3.12.8** 为例（离线机也必须是 3.12.8）。确认版本：

```bash
python --version   # Python 3.12.8
```

### 1.2 取部署包与依赖清单

把整个 `python_service/` 源码目录拷到本地机的构建目录，例如 `D:\build\algorithm-service\`：

```
D:\build\algorithm-service\
├── python_service\          # 源码（含 requirements-offline.txt、DEPLOY.md）
│   ├── app.py ...
│   ├── gsam_cpu\config\, weights\
│   └── yolo\
└── (wheelhouse\, vendor\ 将在下面生成)
```

### 1.3 ★ GPU 场景：先定 CUDA 版本（最关键，先做这步）

本地机与离线服务器都是 GPU + 已装驱动。**GPU 版 torch 的 CUDA 版本必须 ≤ 离线服务器驱动支持的最高 CUDA**，
否则部署后 `torch.cuda.is_available()` 为 False 或直接报错。

**第 1 步：在离线服务器上查驱动支持的最高 CUDA**（`nvidia-smi` 是本地命令，不需要联网，可直接在服务器上执行）：

```bash
nvidia-smi
# 右上角会显示 "CUDA Version: 12.4" 之类 —— 这是该驱动支持的最高 CUDA 版本
```

**第 2 步：按驱动版本选择 CUDA 版本**（向下兼容，选 ≤ 驱动版本的）：

| 离线机驱动支持 CUDA | 建议选用 CUDA | torch 版本 | 下载源 |
| --- | --- | --- | --- |
| ≥ 13.0 | cu130 | 2.14.1（cu130 最新） | PyTorch cu130 index |
| ≥ 12.4 | cu124 | 2.6.0（cu124 最新） | PyTorch cu124 index |
| ≥ 12.1 | cu121 | 2.5.x | PyTorch cu121 index |
| 驱动太老（< 12.1） | — | — | 升级驱动或退回 CPU 版 |

> **本次目标服务器实测配置**（2026-11-20 核对）：
> - `nvidia-smi`：Driver **550.107.02**，CUDA Version **12.4**，GPU **RTX 4090 D（24GB）**
> - Python **3.12.3**
> - ✅ **结论：选 `cu124`**，即跑 `bash python_service/download_offline.sh cu124`（torch 2.6.0+cu124 / torchvision 0.21.0+cu124，cp312 Linux wheel 已核实存在）。
> - Python 3.12.3 与各 cp312 wheel 兼容（3.12.x 同 ABI），无需刻意升到 3.12.8。

> 注意：锁定清单里的 `torch==2.15.0` 在 PyPI 上（Linux）依赖 **CUDA 13.2**，要求驱动很新（≥580），
> 且 PyTorch 官方 CUDA index 最高只到 cu130 的 **2.14.1**。因此**用 GPU 时不要照搬锁文件里的 torch 版本**，
> 按上表选一个与离线机驱动匹配的组合。

**第 3 步：在本地机上准备一份 GPU 版依赖清单**（复制一份再改，别动原文件）：

```powershell
copy python_service\requirements-offline.txt requirements-gpu.txt
```

编辑 `requirements-gpu.txt`，把其中两行：

```
torch==2.15.0
torchvision==0.29.2
```

改成与你选的 CUDA 匹配的版本，**torch 与 torchvision 必须成对**（对照 PyTorch 官网 "Previous Versions"）：

```
# 例：cu130（驱动支持 CUDA 13.0 时）
torch==2.14.1
torchvision==0.29.1
```

常用配对（cp312 / win_amd64 或 manylinux_x86_64，均在上述 CUDA index 中存在）：

| CUDA | torch | torchvision |
| --- | --- | --- |
| cu130 | 2.14.1 | 0.29.1 |
| cu130 | 2.14.0 | 0.29.0 |
| cu130 | 2.13.0 | 0.28.0 |
| cu124 | 2.6.0 | 0.21.0 |

### 1.4 下载全部 wheel 到 wheelhouse（仅本地机联网）

> ⚠️ 以下命令在**本地机（能联网）**执行。**离线服务器不要执行任何 pip 命令**，它只负责解压和运行。

```powershell
cd D:\build\algorithm-service
mkdir wheelhouse

# 【CPU 方案】直接用锁定清单：
python -m pip download --dest wheelhouse -r python_service\requirements-offline.txt

# 【GPU 方案】用上一步改好的 GPU 清单，且 torch/torchvision 要从 PyTorch CUDA index 取：
python -m pip download --dest wheelhouse `
  --extra-index-url https://download.pytorch.org/whl/cu130 `
  -r requirements-gpu.txt
```

`pip download` 会把所有依赖**及其传递依赖**（GPU 方案会包含 `nvidia-*-cuXX`、`cuda-toolkit` 等，
体积数 GB）下载到 `wheelhouse\`。

> 若某些包没有预编译 wheel 而需源码构建，`pip download` 会下 `.tar.gz`，本地机需有编译工具
> （Windows 用 VS Build Tools，Linux 用 gcc/python3-devel）。下载后核对 `wheelhouse\` 是否齐全。

### 1.5 从本地 wheel 安装到 vendor 目录（仍不联网）

用 `--no-index` 强制只从本地 wheelhouse 取包，安装到独立的 `vendor\` 文件夹：

```powershell
# CPU 方案
python -m pip install --no-index --find-links wheelhouse --target vendor `
  -r python_service\requirements-offline.txt

# GPU 方案（同一份 wheelhouse）
python -m pip install --no-index --find-links wheelhouse --target vendor `
  -r requirements-gpu.txt
```

安装后 `vendor\` 里就是全部 Python 包（flask、numpy、torch、ultralytics、brisque、visualdedup……，
GPU 方案还含 `nvidia\` 等），可直接拷到离线机。**GPU 方案务必确认 `vendor\nvidia\` 目录已生成**（见 1.8 核对）。

### 1.6 放入两个非 PyPI 包（关键，pip 下载不到）

`groundingdino` 和 `segment_anything` 不在 PyPI，**在 Windows 本地机下载源码 zip**，
按 [`third_party/README.md`](third_party/README.md) 的目录结构放到 `python_service/third_party/` 下，
随源码一起上传到 Linux 联网机。部署脚本 `download_offline.sh` 会从这里拷进 `vendor/`，**不访问 GitHub**。

需要的目录结构（在 Linux 联网机上，随源码上传后应是这样）：

```
python_service/third_party/
├── GroundingDINO/groundingdino/          # Windows 下载 GroundingDINO 仓库 zip 解压后
└── segment-anything/segment_anything/    # Windows 下载 segment-anything 仓库 zip 解压后
```

> 脚本实际拷的是 `GroundingDINO/groundingdino/` 和 `segment-anything/segment_anything/` 两个子目录，
> 缺任何一个脚本会直接报错。两者都是纯 Python、无 `.so`，Windows 下载的源码可直接给 Linux 用。
> GroundingDINO 依赖 `addict/yapf/timm/transformers/scipy/pycocotools` 等，已在 requirements 锁定清单里。

### 1.7 确认权重 / 配置 / 模型齐全

```
python_service\gsam_cpu\config\groundingdino_swint_ogc.py
python_service\gsam_cpu\weights\groundingdino_swint_ogc.pth
python_service\gsam_cpu\weights\sam_vit_b_01ec64.pth
```

YOLO 模型（训练产出）放在模型目录，例如 `server\data\algorithm-models\`（离线机对应位置），
或部署后用 `--storage-path` 指定。若离线机没有训练模型，可只部署 GSAM/去重/质量能力，
YOLO 引擎缺失时接口返回 503，不影响进程启动。

### 1.8 本地机自检（先验证能跑再打包）

```powershell
$env:PYTHONPATH = "D:\build\algorithm-service\vendor"
cd D:\build\algorithm-service
python -m python_service --host 127.0.0.1 --port 8080
# 另开窗口：curl http://127.0.0.1:8080/api/health
# 确认 gsam/yolo/dedup/quality 的 available 符合预期（缺模型的可为 false，但进程要能起）
```

**GPU 方案额外核对**（在本地机上）：

```powershell
# 1) 确认装的是 GPU 版 torch（版本号带 +cuXXX，不是 +cpu）
python -c "import torch; print(torch.__version__)"
#    应输出类似 2.14.1+cu130 —— 关键是带 +cu130 而非 +cpu

# 2) 确认 nvidia 运行库已随 wheel 装进 vendor（不依赖系统安装的 CUDA Toolkit）
Get-ChildItem vendor\nvidia | Select-Object -First 10 -ExpandProperty Name
#    应看到 nvidia_cuda_runtime_cu13 / nvidia_cudnn_cu13 等目录（按所选 CUDA 版本）

# 3) 若版本是 +cpu，说明下了 CPU 版，回到 1.3/1.4 用 GPU 清单重下
```

> **本地机自检只需确认版本正确**（带 `+cuXXX`、vendor 里有 `nvidia\`），**不必在本机跑通 GPU 推理**：
> 本机驱动可能较旧（如开发机 457.49 只支持到 CUDA 11.7），带不动 cu130。真正的 GPU 验证在离线服务器上做（见第 3 节）。
> CUDA 版本的选取依据是**离线服务器的驱动**（1.3 第 1 步），不是本地机驱动。
>
> 说明：GPU 版 torch 的 wheel 自带 CUDA 运行库（在 `nvidia\` 包里），**离线服务器无需安装 CUDA Toolkit**，
> 只需 NVIDIA 驱动版本满足 1.3 表格要求即可。

### 1.9 打包

把以下内容打成一个 zip（**不含 Python 解释器本体**，离线机需自备同版本 Python）：

```
algorithm-service-offline.zip
├── python_service\      # 源码 + 权重 + 配置
└── vendor\              # 全部 Python 依赖（含 groundingdino、segment_anything）
```

`wheelhouse\` 可一并打进包作为备份/重装依据（可选，占空间较大）。

---

## 2. 离线机部署（零 pip、零联网）

### 2.1 安装同版本 Python + 确认 GPU 驱动

在离线机安装 **Python 3.12.8**（与本地机完全一致），用官方离线安装包（`python-3.12.8-amd64.exe`
或 Linux 手动安装 tar.xz）。安装后确认 `python --version` 一致。

**GPU 方案额外确认**：

```bash
nvidia-smi    # 确认 GPU 可见、驱动正常，右上角 CUDA Version ≥ 1.3 所选版本
```

> 离线机不能联网，Python 安装包需从本地机提前拷贝过去。GPU 驱动必须已装好（服务本身不带驱动）。

### 2.2 解压部署包

```powershell
# Windows：解压到例如 C:\opt\algorithm-service
Expand-Archive algorithm-service-offline.zip -DestinationPath C:\opt\algorithm-service
```

解压后目录：

```
C:\opt\algorithm-service\
├── python_service\
└── vendor\
```

### 2.3 启动（无需 pip install）

用 `PYTHONPATH` 指向 vendor，直接用系统 python 启动。
**GPU 方案用 `--device cuda`**（`auto` 在有 CUDA 时也会自动用 GPU，但显式 `cuda` 更明确）：

```powershell
cd C:\opt\algorithm-service
$env:PYTHONPATH = "C:\opt\algorithm-service\vendor"
$env:HF_HUB_OFFLINE = "1"        # 关键：禁止 HuggingFace 联网检查，否则启动卡住
python -m python_service --host 0.0.0.0 --port 8080 --device cuda
```

Linux：

```bash
cd /opt/algorithm-service
export PYTHONPATH=/opt/algorithm-service/vendor
export HF_HUB_OFFLINE=1
python3 -m python_service --host 0.0.0.0 --port 8080 --device cuda
```

> CPU 方案把 `--device cuda` 改成 `--device cpu`。
> **完全不需要 `pip install`** —— 所有包（含 GPU 方案里的 `nvidia\` 运行库）都在 vendor 里，
> PYTHONPATH 让 Python 能找到它们；离线机无需安装 CUDA Toolkit。

### 2.4 开机自启（可选）

Windows：把上面 2.3 的命令做成 `.bat`，用「任务计划程序」设为开机启动。

Linux systemd（注意用 `Environment` 设置 PYTHONPATH 和 HF_HUB_OFFLINE）：

```ini
[Unit]
Description=Algorithm Python Service
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/algorithm-service
Environment=PYTHONPATH=/opt/algorithm-service/vendor
Environment=HF_HUB_OFFLINE=1
ExecStart=/usr/bin/python3 -m python_service --host 0.0.0.0 --port 8080 --device cuda
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload && systemctl enable --now algorithm-service
```

### 2.5 关于 WSGI 服务器（gunicorn/waitress）

离线环境**推荐直接用上面的 Flask 开发服务器**（无需额外依赖，单进程够用）。
若必须生产级 WSGI：在本地机步骤 1.3/1.4 额外下载并安装 `gunicorn` 或 `waitress` 到 vendor，
离线机同样用 `PYTHONPATH=vendor python -m gunicorn 'python_service.app:create_app_from_env()'`
启动。但这需要提前把它们加进 `requirements-offline.txt`；默认清单未包含。

---

## 3. 验证部署

```bash
# 合并健康检查：看各引擎 available
curl http://127.0.0.1:8080/api/health
# 子服务
curl http://127.0.0.1:8080/api/gsam/health
curl http://127.0.0.1:8080/api/dedup/health
curl http://127.0.0.1:8080/api/quality/health
```

任一引擎 `available: false` 时，看响应里的 `error` 字段（通常是缺包或缺模型）。
防火墙/安全组放行 8080 端口给 Java 服务器。

**GPU 方案验证**：

```bash
# 1) /api/health 里 gsam 的 device 应为 cuda
curl http://127.0.0.1:8080/api/gsam/health
#    expected: "device": "cuda" 且 "available": true

# 2) 直接确认 torch 能看到 GPU（离线机上）
PYTHONPATH=/opt/algorithm-service/vendor python3 -c \
  "import torch; print('cuda available:', torch.cuda.is_available(), 'version:', torch.version.cuda)"
#    GPU 方案应为 True 及对应 CUDA 版本；若为 False，核对驱动版本（1.3 表格）
#    与 vendor\nvidia\ 是否完整拷过来（1.6/1.8 核对）
```

---

## 4. Java 后端对接（历史方案，已废弃）

> **迁移后 Java 后端已移除**，本节仅作历史参考。现在请直接看第 7 节：前端代理指向 Python 8080 即可，无需 Java `service-url`。

离线机部署好后，在 Java 的 `application.yml`（或环境变量）把四个地址指向该服务器：

```yaml
algorithm:
  gsam:
    service-url: ${GSAM_SERVICE_URL:http://10.0.0.20:8080}
  inference:
    service-url: ${YOLO_INFERENCE_SERVICE_URL:http://10.0.0.20:8080}
  dedup:
    service-url: ${DEDUP_SERVICE_URL:http://10.0.0.20:8080}
  quality:
    service-url: ${QUALITY_SERVICE_URL:http://10.0.0.20:8080}
```

只改 host，路径/端口不动，重启 Java 后端。

> 若改了 Java 代码需重新打包：Windows 下先停掉运行中的 `ruoyi-admin.jar` 再 `mvn package`，
> 否则 jar 被占用会报 `Unable to rename ... to ruoyi-admin.jar.original`。

---

## 5. 参数与依赖说明

### 5.1 常用启动参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--host` / `--port` | `127.0.0.1` / `8080` | 离线机用 `0.0.0.0` 对外 |
| `--device` | `auto` | `auto`/`cpu`/`cuda`；**GPU 离线机用 `cuda`**，CPU 机器用 `cpu` |
| `--storage-path` | `server/data/algorithm-models` | YOLO 模型目录 |
| `--use-sam` | 关 | GSAM 输出 SAM 轮廓点（默认只输出矩形 4 角点） |
| `--preload` | 空 | 启动即加载 `gsam`/`yolo`/`all`，避免首次请求慢 |
| `--dedup-threshold` | `8` | 去重汉明距离阈值 |
| `--quality-threshold` | `50` | BRISQUE 质量阈值（越高越严格） |

### 5.2 依赖清单与兼容处理

- `requirements-offline.txt`：**精确版本锁定清单**（Python 3.12.8 验证），本地机据此下载/安装。
- BRISQUE 在 numpy>=2 下的兼容：`quality_core.py` 已内置 shim（patch `scale_features`），无需手动处理。
- **GSAM 文本编码器的离线处理**：GroundingDINO 默认用 `from_pretrained("bert-base-uncased")` 加载文本编码器，
  离线环境会尝试访问 huggingface.co 而失败。`gsam_cpu/bert-base-uncased/` 目录已内置 tokenizer/config 文件
  （config.json / vocab.txt / tokenizer.json / tokenizer_config.json，共 ~700KB）；`gsam_core.py` 在加载 DINO 前
  会自动 patch 为从该本地目录加载（bert 权重由 DINO checkpoint 覆盖，无需下载 440MB 的 pytorch_model.bin）。
  **该目录必须随 `python_service/` 一起部署**，否则离线预标注会报 "couldn't connect to huggingface.co"。
- `groundingdino` / `segment_anything` 非 PyPI，源码 zip 在 Windows 下载后放到 `python_service/third_party/`
  （见 1.6 与 `third_party/README.md`），部署脚本从那里拷进 vendor，不访问 GitHub。
- **GPU 方案**：脚本 `download_offline.sh cuXXX` 会自动把锁定清单里的 torch/torchvision 换成 CUDA 版，
  配合 `--extra-index-url https://download.pytorch.org/whl/cuXXX` 下载；锁定清单里的 2.15.0 不要直接用于 GPU。

---

## 6. 离线交付清单（Checklist）

交付给离线机前逐项确认：

- [ ] 离线机 Python 版本 = 本地机（如 3.12.8），OS/架构一致
- [ ] `python_service\` 源码完整（app.py、各 *_routes.py / *_core.py、engines.py、common.py 等）
- [ ] `python_service\third_party\GroundingDINO\groundingdino\` 已放好（Windows 下载的源码）
- [ ] `python_service\third_party\segment-anything\segment_anything\` 已放好
- [ ] `vendor\` 含 requirements-offline.txt 全部包
- [ ] `vendor\groundingdino\`、`vendor\segment_anything\` 已拷入（脚本自动完成）
- [ ] `gsam_cpu\weights\*.pth` 两个权重齐全
- [ ] `gsam_cpu\config\groundingdino_swint_ogc.py` 齐全
- [ ] `gsam_cpu\bert-base-uncased\` 目录齐全（config.json / vocab.txt / tokenizer.json / tokenizer_config.json，离线文本编码器必需）
- [ ] YOLO 模型目录（如需 YOLO 能力）
- [ ] 启动脚本已设 `PYTHONPATH=vendor`、`HF_HUB_OFFLINE=1`
- [ ] Java 四个 service-url 已指向离线机 IP
- [ ] 全程未在离线机执行任何 pip 命令

**GPU 方案追加确认**：

- [ ] 已在离线机 `nvidia-smi` 确认驱动版本，1.3 表格选的 CUDA ≤ 驱动支持版本
- [ ] 本地机用 `requirements-gpu.txt` + `--extra-index-url .../cuXXX` 下载（非锁定清单的 2.15.0）
- [ ] `torch` 是与 CUDA 匹配的版本（如 `2.14.1+cu130`），非 `+cpu`
- [ ] `vendor\nvidia\`（CUDA 运行库）已完整拷入离线机
- [ ] 离线机 `torch.cuda.is_available()` 返回 True，`/api/gsam/health` 的 `device: cuda`
- [ ] 启动参数用 `--device cuda`（或 `auto`）
- [ ] 离线机**无需安装 CUDA Toolkit**（运行库在 vendor 里），但 NVIDIA 驱动必须提前装好

---

## 7. ★ 迁移后：Python 作为完整后端（本次新增，优先看本节）

> Java 后端已移除，`python_service` 现在承接 `/auth/*`、`/system/*`、`/algorithm/*` 全部接口，
> 直接连 MySQL 的 `ry_vue` 库。原先「Python 只做 AI 辅助服务、Java 管数据库」的部署方式**不再适用**。

### 7.1 与旧方案的三处关键差异

| 项 | 旧方案 | 现在 |
| --- | --- | --- |
| 数据库 | Java 连 MySQL，Python 不连 | **Python 直连 MySQL**，必须设置 `MYSQL_*` 环境变量 |
| 部署包内容 | 只需 `python_service/` + `vendor/` | **必须再加 `server/data/`（数据集 ZIP / 场景 / 模型 / 记忆库）和 `web/dist/`** |
| 前端调用 | Java 服务地址 | Vite proxy / nginx 把 `/dev-api`、`/prod-api` 转发到 **Python 8080** |

### 7.2 打包（联网机，`download_offline.sh` 已更新）

脚本会自动把 `python_service/`、`vendor/`，以及 `server/data/{datasets,scenes,algorithm-models,replay-memory}`、
`web/dist/` 一起打进 `algorithm-service-offline.tar`。打包前确认本地这几项存在（缺数据集/场景会导致页面为空）：

```bash
bash python_service/download_offline.sh cu124     # 按服务器驱动选 cu124 / cu130 / cu121 / cpu
```

包内结构应为：

```
algorithm-service-offline.tar
├── python_service/      # 源码（含 backend/ 新后端模块）
│   └── yolo/yolo26n.pt  # 场景首次训练的基础权重（离线无法联网下载，必须随包）
├── vendor/              # 全部 Python 依赖（含 pymysql/bcrypt/PyJWT）
├── server/data/         # 数据集 ZIP、场景、模型、记忆库（无 Java 代码）
│   └── scenes/<场景ID>_<场景名>/   # 每个场景独立目录，便于人工辨认（旧纯 ID 目录仍兼容）
└── web/dist/            # 前端构建产物
```

> 基础权重不再依赖 Java 的 `server/` 目录：已放到 `python_service/yolo/yolo26n.pt`，训练引擎按
> `python_service/yolo → python_service → cwd → server(兼容旧布局)` 顺序解析为绝对路径。
> 若要用其它基础模型，把文件放进 `python_service/yolo/` 并设 `YOLO_BASE_WEIGHTS=<文件名>` 即可。

### 7.3 离线机启动（用新脚本，不再手敲长命令）

解压后**只改一处**：`python_service/start_offline.sh` 里的 `MYSQL_PASSWORD`（改成 `ry_vue` 库真实密码）。
其余 `MYSQL_HOST/PORT/USER/DB`、`JWT_SECRET`、存储目录均可通过环境变量覆盖。

> **数据目录固定为 `/root/sj-fs/data`**（不做多路径兜底）：
> 启动脚本会使用
> `DATASET_STORAGE_PATH=/root/sj-fs/data/datasets`、
> `YOLO_SCENE_STORAGE_PATH=/root/sj-fs/data/scenes`、
> `YOLO_MODEL_STORAGE_PATH=/root/sj-fs/data/algorithm-models`，
> 临时文件放 `/root/sj-fs/data/tmp`。
> 目录不存在会自动创建；创建失败（如未挂载）则**直接退出**并提示，不会悄悄写到别处。
> 若要把数据放到别的盘，直接改 `start_offline.sh` 里的 `DATA_ROOT` 一行即可。
> 注意：`/root/sj-data` 是只读挂载（`ro`），不能作为可写业务数据目录。

```bash
tar -xf algorithm-service-offline.tar -C /opt/algorithm-service
# 编辑 /opt/algorithm-service/python_service/start_offline.sh 的 MYSQL_PASSWORD
bash /opt/algorithm-service/python_service/start_offline.sh
```

Windows 离线机执行 `python_service\start_offline.bat`（同样先改里面的 `MYSQL_PASSWORD`）。

脚本已内置：`PYTHONPATH=vendor`、`HF_HUB_OFFLINE=1`、`PYTHONIOENCODING/PYTHONUTF8=utf-8`、
`DATASET_STORAGE_PATH` / `YOLO_MODEL_STORAGE_PATH` / `YOLO_SCENE_STORAGE_PATH`，
并以 `--host 0.0.0.0 --port 8080 --device cuda` 启动。**离线机全程零 pip、零联网。**

如需 systemd，参见 2.4，但 `Environment` 要补上 `MYSQL_HOST/PORT/USER/PASSWORD/DB` 与三个 `*_STORAGE_PATH`。

### 7.4 前端接入（两种选一）

- **开发态**：在离线机跑 `yarn dev`（Vite `host: 0.0.0.0`），其 proxy 已把 `VITE_APP_BASE_API`
  （`/dev-api`）转发到 `http://localhost:8080`，与 Python 同机即可，无需额外配置。
- **生产态**（推荐）：用 nginx 托管 `web/dist/`，把构建时的 `VITE_APP_BASE_API`（默认 `/prod-api`）反代到 Python：

```nginx
server {
    listen 80;
    root /opt/algorithm-service/web/dist;
    location / { try_files $uri $uri/ /index.html; }
    location /prod-api/ {
        proxy_pass http://127.0.0.1:8080/;   # 末尾斜杠去掉 /prod-api 前缀
        proxy_set_header Host $host;
        proxy_set_header Authorization $http_authorization;
        client_max_body_size 8g;             # 数据集 ZIP 可达数 GB
        proxy_read_timeout 3600s;            # GSAM 批量预标注/训练状态
    }
}
```

### 7.5 部署后验证

```bash
curl http://127.0.0.1:8080/api/health        # 引擎状态
curl -X POST http://127.0.0.1:8080/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin123","tenantId":"000000"}'
# 返回 {code:200, data:{access_token:...}} 即数据库连通、JWT 签发正常
```

再打开前端，确认：登录 → 算法训练各页有数据 → 算仓管理有数据 → 场景点「开始训练」进度能推进
（训练失败时看列表 `trainingMessage`，编码问题已修复为 UTF-8）。

### 7.6 排错速查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 登录报 500 且消息含 `MYSQL_*` | 数据库连不上 | 核对 `start_offline.sh` 的 MYSQL_* 与服务器 MySQL 账号/防火墙 |
| 数据集/场景列表为空 | 没带 `server/data/` | 重新打包或把数据目录拷到部署根目录下 |
| 前端接口 404 | 代理没指向 8080 或 Python 没重启 | 检查 nginx/Vite proxy；重启 Python 服务 |
| 训练立刻 FAILED，消息含 `codec`/`decode` | 旧代码 GBK 解码日志 | 已修复；确认离线包里 `backend/training.py` 是最新版后重启 |
| 训练 FAILED 显示真实 YOLO 错误 | 数据/权重/CUDA 问题 | 按 `trainingMessage` 具体处理（缺权重、标注不足、显存不足等） |

## 8. 视频管理（RTSP 摄像头）依赖 ffmpeg

视频管理 的摄像头取流使用浏览器可播放的 HLS：由 ffmpeg 把 RTSP 重编码为 HLS（1 秒分片、强制每秒关键帧），
前端用 hls.js 在 <video> 中播放，延迟约 2 秒。HLS 不可用时自动回退为 MJPEG 图片流。

- 安装：pt install -y ffmpeg（或使用自带静态包），确认 fmpeg -version 可用
- 自定义路径：export FFMPEG_BIN=/usr/local/bin/ffmpeg
- 编码器：export YOLO_HLS_ENCODER=h264_nvenc（GPU 机器可显著降低 CPU 占用，默认 libx264）
- 分片与延迟：YOLO_HLS_SEGMENT_SECONDS（默认 1）、YOLO_HLS_LIST_SIZE（默认 6）
- 分辨率上限：YOLO_HLS_MAX_WIDTH（默认 1280）
- 注意：推理线程与 ffmpeg 各占一路 RTSP 连接，摄像头需支持至少 2 路并发取流

失败排查：首页视频区会显示 hlsError（如“未找到 ffmpeg”）。HLS 目录在 ${TMPDIR}/video-hls/<视频源ID>/，
停止取流后自动清理。
