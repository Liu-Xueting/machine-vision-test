#!/usr/bin/env bash
# 在【与离线服务器同 OS/架构的 Linux 联网机】上执行，下载全部依赖并打包。
# 产物 algorithm-service-offline.tar.gz 拷到离线服务器解压即用（离线服务器零 pip、零联网）。
#
# 前置条件：本机 python3 为 3.12.x（与离线服务器一致）、已装 pip、能联网。
#           非 PyPI 包（groundingdino / segment_anything）需提前按 third_party/README.md
#           从 Windows 下载好并放到 python_service/third_party/ 下（脚本不访问 GitHub）。
#
# 用法（在 python_service 的【父目录】执行，或传 PYVER/_WORK 环境变量）：
#   bash python_service/download_offline.sh            # CPU 版 torch
#   bash python_service/download_offline.sh cu130      # GPU：CUDA 13.0（驱动需 ≥13.0）
#   bash python_service/download_offline.sh cu124      # GPU：CUDA 12.4（驱动需 ≥12.4）
#   bash python_service/download_offline.sh cu121      # GPU：CUDA 12.1（驱动需 ≥12.1）
#
# CUDA 版本按离线服务器 `nvidia-smi` 显示的最高 CUDA 选（向下兼容，见 DEPLOY.md 1.3 节）。
# 可用环境变量 WORK 指定输出目录，默认 $PWD/algorithm-service-build。

set -uo pipefail          # 不用 -e：下面多处自检失败只告警，不中断打包

CUDA="${1:-cpu}"          # cpu | cu130 | cu124 | cu121
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 工作目录默认放在 python_service 的【父目录】，避免打包时把 build 目录拷进包里
WORK="${WORK:-$(dirname "$SCRIPT_DIR")/algorithm-service-build}"
PKG="$WORK/package"
WHEELS="$WORK/wheelhouse"
VENDOR="$PKG/vendor"

echo "===== CUDA 模式: $CUDA ====="
echo "源码目录: $SCRIPT_DIR"
echo "工作输出: $WORK"

# 0) 前置检查
python3 --version || { echo "错误：找不到 python3"; exit 1; }
python3 -c 'import sys; assert sys.version_info[:2]==(3,12), "请用 Python 3.12（与离线服务器一致）"' || exit 1

# 保留已下载的 wheelhouse（断网重跑时不必重下几 GB）；仅清理 vendor/package 产物。
# 切换 CUDA 版本（如 cu124 → cpu）时需手动删除 $WHEELS，避免混入旧 wheel。
rm -rf "$VENDOR" "$PKG" "$WORK/requirements.txt"
mkdir -p "$WHEELS" "$VENDOR" "$PKG"

# 1) 依赖清单：复制一份，GPU 模式替换 torch/torchvision 为 CUDA 版
REQ="$WORK/requirements.txt"
cp "$SCRIPT_DIR/requirements-offline.txt" "$REQ"
if [ "$CUDA" != "cpu" ]; then
  case "$CUDA" in
    cu130) TORCH=2.14.1; TVISION=0.29.1 ;;
    cu124) TORCH=2.6.0;  TVISION=0.21.0 ;;
    cu121) TORCH=2.5.1;  TVISION=0.20.1 ;;
    *) echo "未知 CUDA: $CUDA（可选 cpu/cu130/cu124/cu121）"; exit 1 ;;
  esac
  # 关键：必须带 +cuXXX 本地版本后缀！否则 pip 会从主 PyPI 源拿到 CPU 版
  # （PyPI 上 torch 2.6.0 是 CPU 版，+cu124 版只在 PyTorch index 上）。
  sed -i -E "s/^torch==[^ #]+.*/torch==${TORCH}+${CUDA}/" "$REQ"
  sed -i -E "s/^torchvision==[^ #]+.*/torchvision==${TVISION}+${CUDA}/" "$REQ"
  echo "GPU: torch==${TORCH}+${CUDA} torchvision==${TVISION}+${CUDA} ($CUDA)"
fi

# 2) 下载全部 wheel（含传递依赖）
#    CPU：从 PyPI；GPU：加 PyTorch CUDA index。不加 --no-deps，让 pip 自动补齐传递依赖。
echo "===== 下载 wheel 到 $WHEELS（较慢，请等待）====="
if [ "$CUDA" != "cpu" ]; then
  python3 -m pip download --dest "$WHEELS" --timeout 300 --retries 10 --extra-index-url "https://download.pytorch.org/whl/$CUDA" -r "$REQ"
else
  python3 -m pip download --dest "$WHEELS" --timeout 300 --retries 10 -r "$REQ"
fi
if [ $? -ne 0 ]; then
  echo "错误：pip download 失败。检查网络 / 某包是否无 Linux wheel / 磁盘空间（GPU wheel 数 GB）。"
  exit 1
fi

# 3) 从本地 wheel 安装到 vendor（不联网）
echo "===== 安装 wheel 到 vendor ====="
python3 -m pip install \
  --no-index --find-links "$WHEELS" \
  --target "$VENDOR" \
  -r "$REQ"
if [ $? -ne 0 ]; then
  echo "错误：pip install 到 vendor 失败。通常是依赖没下全，回到第 2 步核对 wheelhouse。"
  exit 1
fi

# 4) 非 PyPI 包：从 Windows 本地机下载好、随源码传上来的 third_party/ 目录拷贝（不访问 GitHub）
#    目录约定见 third_party/README.md：
#      third_party/GroundingDINO/groundingdino/
#      third_party/segment-anything/segment_anything/
echo "===== 从 third_party/ 拷贝非 PyPI 包（不联网）====="
TP="$SCRIPT_DIR/third_party"
GD_SRC="$TP/GroundingDINO/groundingdino"
SA_SRC="$TP/segment-anything/segment_anything"

[ -d "$GD_SRC" ] || { echo "错误：缺 $GD_SRC"; echo "请按 third_party/README.md 在 Windows 下载 GroundingDINO 源码并放到该目录"; exit 1; }
[ -d "$SA_SRC" ] || { echo "错误：缺 $SA_SRC"; echo "请按 third_party/README.md 在 Windows 下载 segment-anything 源码并放到该目录"; exit 1; }

rm -rf "$VENDOR/groundingdino" "$VENDOR/segment_anything"
cp -r "$GD_SRC" "$VENDOR/groundingdino"
cp -r "$SA_SRC" "$VENDOR/segment_anything"
echo "已拷入：$GD_SRC -> vendor/groundingdino"
echo "已拷入：$SA_SRC -> vendor/segment_anything"

# 5) 关键文件核对（缺了直接报错，别到离线服务器才发现）
echo "===== 核对关键项 ====="
[ -f "$SCRIPT_DIR/gsam_cpu/config/groundingdino_swint_ogc.py" ] || { echo "错误：缺 gsam_cpu/config/groundingdino_swint_ogc.py"; exit 1; }
[ -f "$SCRIPT_DIR/gsam_cpu/weights/groundingdino_swint_ogc.pth" ] || { echo "错误：缺权重 groundingdino_swint_ogc.pth"; exit 1; }
[ -f "$SCRIPT_DIR/gsam_cpu/weights/sam_vit_b_01ec64.pth" ] || { echo "错误：缺权重 sam_vit_b_01ec64.pth"; exit 1; }
[ -d "$VENDOR/groundingdino" ] || { echo "错误：groundingdino 未拷入 vendor"; exit 1; }
[ -d "$VENDOR/segment_anything" ] || { echo "错误：segment_anything 未拷入 vendor"; exit 1; }
if [ "$CUDA" != "cpu" ]; then
  # GPU 方案必须确认下到的是 CUDA 版（版本号带 +cuXXX）而非 CPU 版
  PYTHONPATH="$VENDOR" python3 -c "import torch; v=torch.__version__; print('torch', v); assert '+cu' in v, '下成了 CPU 版 torch，检查 --extra-index-url'" || {
    echo "错误：torch 不是 CUDA 版，GPU 部署会失败"; exit 1; }
  ls "$VENDOR" | grep -qiE 'nvidia|cuda' || echo "警告：vendor 下没看到 nvidia/cuda 目录，请人工确认 GPU 运行库已装全"
fi
PYTHONPATH="$VENDOR" python3 -c "import flask, numpy, cv2, yaml; print('基础依赖 OK')" || echo "警告：基础依赖自检未通过，请检查 vendor"

# 6) 项目源码 + 权重 + 配置 打包进 package（连同已装好的 vendor）
echo "===== 组装 package ====="
cp -r "$SCRIPT_DIR" "$PKG/python_service"

# 迁移后 Python 是完整后端，必须带上原 Java 侧的数据目录和前端构建产物：
#   server/data/datasets          训练数据 ZIP（图片/标注来源）
#   server/data/scenes            场景权重与训练输出
#   server/data/algorithm-models  模型权重
#   server/data/replay-memory     记忆库（数据集/场景/模型 ZIP）
#   web/dist                      前端静态文件（生产环境由 nginx 托管）
# 基础权重随 python_service/ 一起交付（cp -r "$SCRIPT_DIR" 已包含），
# 放在 python_service/yolo/yolo26n.pt，与 yolo_train.py 同目录；服务器上无 Java server/ 目录。
REPO="$(dirname "$SCRIPT_DIR")"
BASE_PT="$SCRIPT_DIR/yolo/yolo26n.pt"
if [ -f "$BASE_PT" ]; then
  echo "基础权重已就位（随 python_service 打包）: python_service/yolo/yolo26n.pt"
else
  echo "警告：未找到 python_service/yolo/yolo26n.pt！场景首次训练在离线环境会因无法下载权重而失败。"
fi
for SUB in datasets scenes algorithm-models replay-memory; do
  SRC="$REPO/server/data/$SUB"
  if [ -d "$SRC" ]; then
    mkdir -p "$PKG/server/data"
    cp -r "$SRC" "$PKG/server/data/"
    echo "已拷入数据目录: server/data/$SUB"
  else
    echo "警告：缺 $SRC（若离线机已有该目录可忽略，否则数据集/场景功能会为空）"
  fi
done
if [ -d "$REPO/web/dist" ]; then
  mkdir -p "$PKG/web"
  cp -r "$REPO/web/dist" "$PKG/web/dist"
  echo "已拷入前端产物: web/dist"
else
  echo "警告：缺 web/dist，请先在本地执行 yarn build"
fi

find "$PKG" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true

# 6.1) 新后端依赖自检（pymysql / bcrypt / PyJWT 已在 requirements-offline.txt 中）
PYTHONPATH="$VENDOR" python3 -c "import pymysql, bcrypt, jwt, flask; print('后端依赖自检 OK')" \
  || { echo "错误：后端依赖缺失，请确认 requirements-offline.txt 已含 pymysql/bcrypt/PyJWT"; exit 1; }

# 7) 打包（package/ 里是 python_service/ + vendor/ + server/data/ + web/dist/）
#    注意：不用 gzip（-z）！vendor 里的 whl/权重本身已压缩，gzip 几乎压不动还要耗几分钟~几十分钟。
#    直接用 tar 归档（秒级完成），体积与 .tar.gz 几乎一样。
echo "===== 打包（不压缩，秒级）====="
tar -cf "$WORK/algorithm-service-offline.tar" -C "$PKG" .
echo "完成: $WORK/algorithm-service-offline.tar"
echo "（该文件未 gzip 压缩——里面的 whl/pth 本身已压缩，加 -z 收益极小但极慢）"
echo ""
echo "拷贝到离线服务器后："
echo "  tar -xf algorithm-service-offline.tar -C /opt/algorithm-service"
echo "  编辑 python_service/start_offline.sh 里的 MYSQL_PASSWORD（必改）"
echo "  bash python_service/start_offline.sh          # 已内置 PYTHONPATH/MySQL/8080 端口/设备"
echo "  curl http://127.0.0.1:8080/api/health"
echo "详见 DEPLOY.md 第 2 节与第 7 节（Python 完整后端部署）。"
