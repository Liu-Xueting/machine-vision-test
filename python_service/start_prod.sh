#!/usr/bin/env bash
# 在线 GPU 服务器启动脚本：加载 prod.env 中的生产参数，激活 .venv，然后启动服务。
# 用法（在项目根目录 ~/sj-fs/algorithm-service 下）：
#   bash python_service/start_prod.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
BASE="$(cd "$HERE/.." && pwd)"

# 部署路径自检：BASE 解析错误会导致 python 用到错误的解释器、甚至在错误目录启动
if [ ! -d "$BASE/python_service" ]; then
  echo "错误：无法定位项目根目录（解析结果 BASE=$BASE）" >&2
  echo "请确认脚本位于 <项目根>/python_service/start_prod.sh 后重新执行" >&2
  exit 1
fi
echo "[算法服务] 项目根目录: $BASE"

# 激活项目 venv（存在时）；找不到就用显式路径，避免误用系统 python
PY=""
if [ -x "$BASE/.venv/bin/python" ]; then
  PY="$BASE/.venv/bin/python"
elif [ -x "/venv/bin/python" ]; then
  PY="/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PY="$(command -v python)"
else
  echo "错误：未找到可用的 python 解释器" >&2
  exit 1
fi

if ! "$PY" -c "import flask, pymysql, bcrypt, jwt" >/dev/null 2>&1; then
  echo "错误：$PY 缺少依赖（flask/pymysql/bcrypt/PyJWT）。" >&2
  echo "请执行：$PY -m pip install -r $BASE/python_service/requirements.txt" >&2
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
echo "[算法服务] python: $PY"
echo "[算法服务] 数据目录: ${DATASET_STORAGE_PATH:-}"
# -u 关闭输出缓冲：卡住时也能看到进行到哪一步
exec "$PY" -u -m python_service --host 0.0.0.0 --port 8080 --device cuda --preload gsam
