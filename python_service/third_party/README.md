# 第三方源码包存放目录（groundingdino / segment_anything）

这两个包**不在 PyPI**，`pip download` 下不到。但**开发机（Windows）跑这个项目时已经装过它们了**，
直接把已安装的版本拷过来即可，**不用重新下载**。

已安装位置（开发机验证过，纯 Python、无 `.so`，可直接给 Linux 用）：

```
D:\progrem\Python\Lib\site-packages\groundingdino\       # groundingdino-py 0.4.0
D:\progrem\Python\Lib\site-packages\segment_anything\     # segment-anything 1.0
```

按下面的目录结构拷到 `third_party/` 下，然后连同 `python_service/` 一起上传到 Linux 联网机。
部署脚本 `download_offline.sh` 会从这里拷进 `vendor/`，**不再访问 GitHub**。

> 只有开发机上没装这两个包时，才需要按文末"Windows 本地机怎么下载"从 GitHub 下源码。

## 需要的目录结构

```
python_service/
└── third_party/
    ├── GroundingDINO/                        # 容器目录（名字固定，脚本按此找）
    │   └── groundingdino/                    # ← 从开发机 site-packages 拷来的包目录（脚本要拷的就是它）
    │       ├── __init__.py
    │       ├── datasets/
    │       ├── models/
    │       └── util/
    └── segment-anything/                     # 容器目录（名字固定，脚本按此找）
        └── segment_anything/                 # ← 从开发机 site-packages 拷来的包目录（脚本要拷的就是它）
            ├── __init__.py
            ├── predictor.py
            └── automatic_mask_generator.py
```

> 脚本实际要拷的是 **`GroundingDINO/groundingdino/`** 和 **`segment-anything/segment_anything/`**
> 这两个子目录。如果你下载的是仓库 zip，解压后目录名可能是 `GroundingDINO-main/`、
> `segment-anything-main/`，请重命名为上面写的名字，或保证里面的 `groundingdino/`、
> `segment_anything/` 子目录存在。

## 方法一（推荐）：从开发机已安装的包直接拷贝（无需下载）

在 Windows PowerShell 里执行（把源路径换成你开发机实际的 site-packages 位置）：

```powershell
# 目标：python_service\third_party\ 下（在 python_service 目录里执行）
$dst = ".\third_party"
New-Item -ItemType Directory -Force -Path "$dst\GroundingDINO", "$dst\segment-anything" | Out-Null

# 拷 groundingdino（整个包目录）
Copy-Item -Recurse -Force "D:\progrem\Python\Lib\site-packages\groundingdino" "$dst\GroundingDINO\groundingdino"

# 拷 segment_anything（整个包目录）
Copy-Item -Recurse -Force "D:\progrem\Python\Lib\site-packages\segment_anything" "$dst\segment-anything\segment_anything"

# 验证
Get-ChildItem "$dst\GroundingDINO\groundingdino\__init__.py"
Get-ChildItem "$dst\segment-anything\segment_anything\__init__.py"
```

拷完确认目录结构符合上面约定即可。**这一步不用联网、不用 git。**

> 注意：如果拷过去后目录里带 `__pycache__`，脚本打包时会自动清理，不影响。

## 方法二：开发机没装时才需要——Windows 本地机下载源码

在 Windows 上下载这两个仓库的源码 zip（任选一种方式）：

```powershell
# 方式 A：浏览器下载
#   https://github.com/IDEA-Research/GroundingDINO  -> Code -> Download ZIP
#   https://github.com/facebookresearch/segment-anything  -> Code -> Download ZIP

# 方式 B：git（如果本地装了 git）
git clone https://github.com/IDEA-Research/GroundingDINO.git
git clone https://github.com/facebookresearch/segment-anything.git
```

下载后把两个仓库目录分别放到：

```
<你的构建目录>\python_service\third_party\GroundingDINO\
<你的构建目录>\python_service\third_party\segment-anything\
```

（即分别对应上面目录结构里的两个仓库目录，里面必须含 `groundingdino\` 和 `segment_anything\` 子目录。）

## 版本说明

- groundingdino-py：开发机验证的是 **0.4.0**；官方仓库无 v0.4.0 tag，用默认 main 分支即可
  （`gsam_core.py` 用到的 `datasets.transforms` / `util.inference` 接口长期稳定）。
- segment-anything：开发机验证的是 **1.0**，用默认 main 分支即可。

两者都是**纯 Python，无编译产物（无 .so）**，Windows 下载的源码可直接拷到 Linux 用。

## 依赖提醒

groundingdino 依赖 `addict / yapf / timm / transformers / scipy / supervision / pycocotools` 等，
这些已在 `requirements-offline.txt` 里；segment-anything 依赖 `matplotlib / numpy / Pillow / cv2` 也在清单里。
