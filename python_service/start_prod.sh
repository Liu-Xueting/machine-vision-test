#!/usr/bin/env bash
# 在线 GPU 服务器启动脚本：加载 prod.env 中的生产参数，激活 .venv，然后启动服务。
# 用法（在项目根目录 ~/sj-fs/algorithm-service 下）：
#   bash python_service/start_prod.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="$(cd "$HERE/.." && pwd)"

# 激活项目 venv（存在时），避免用到系统 python 导致 flask 等依赖找不到
if [ -f "$BASE/.venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source "$BASE/.venv/bin/activate"
fi

if ! python -c "import flask, pymysql, bcrypt, jwt" >/dev/null 2>&1; then
  echo "错误：当前 python（$(command -v python)）缺少依赖。" >&2
  echo "请执行：python -m pip install -r python_service/requirements.txt" >&2
  exit 1
fi

# 加载生产参数（set -a 使 source 的变量自动 export）
set -a
# shellcheck disable=SC1091
source "$HERE/prod.env"
set +a

# GSAM 源码（groundingdino / segment_anything 无 setup.py，不能 pip install，直接加入 PYTHONPATH）
export PYTHONPATH="$HERE/third_party/GroundingDINO:$HERE/third_party/segment-anything${PYTHONPATH:+:$PYTHONPATH}"

# 数据目录不存在则创建，失败直接退出
mkdir -p "$DATASET_STORAGE_PATH" "$YOLO_SCENE_STORAGE_PATH" "$YOLO_MODEL_STORAGE_PATH" "$TMPDIR"

cd "$BASE"
echo "[算法服务] python: $(command -v python)"
echo "[算法服务] 数据目录: /root/sj-fs/data"
exec python -m python_service --host 0.0.0.0 --port 8080 --device cuda --preload gsam
