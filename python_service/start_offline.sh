#!/usr/bin/env bash
# 离线服务器启动脚本（Python 已作为完整后端，承接原 Java 全部接口）
# 放在 python_service/start_offline.sh，部署包解压后直接：
#   bash /opt/algorithm-service/python_service/start_offline.sh
#
# 只需修改下面【MySQL 密码】一处；其余保持默认即可（与部署包目录结构对应）。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="$(cd "$HERE/.." && pwd)"          # 部署根目录，例如 /opt/algorithm-service

# ---------- 运行环境（离线，零 pip） ----------
export PYTHONPATH="$BASE/vendor${PYTHONPATH:+:$PYTHONPATH}"
export HF_HUB_OFFLINE=1                  # 禁止 HuggingFace 联网检查，否则启动卡住
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1

# 启动前依赖自检：vendor 必须存在且包含后端依赖，否则明确报错而不是抛 Python 堆栈
if [ ! -d "$BASE/vendor" ]; then
  echo "错误：依赖目录不存在：$BASE/vendor" >&2
  echo "请把离线包的 vendor/ 解压/拷贝到部署根目录（与 python_service 同级）。" >&2
  exit 1
fi
if ! PYTHONPATH="$BASE/vendor" python3 -c "import flask, pymysql, bcrypt, jwt" >/dev/null 2>&1; then
  echo "错误：$BASE/vendor 中缺少依赖（flask / pymysql / bcrypt / PyJWT）。" >&2
  echo "请确认离线包的 vendor/ 已完整部署。" >&2
  exit 1
fi

# ---------- MySQL ----------
# 不在这里写死默认值：直接沿用 backend/db.py 里的配置（你已改过的那一份）。
# 如服务器环境需要覆盖，在启动前 export，例如：
#   export MYSQL_HOST=39.96.125.124 MYSQL_PORT=33306 MYSQL_USER=root MYSQL_PASSWORD=xxx MYSQL_DB=xt_train_yolo_261120
# 注意：脚本里若写死旧默认值，会覆盖 db.py 的正确配置，导致登录/列表报 500。

# ---------- JWT（建议改成随机长字符串） ----------
export JWT_SECRET="${JWT_SECRET:-algorithm-platform-jwt-secret-change-this-in-production-2026}"

# ---------- 数据目录（固定，不做多路径兜底） ----------
# 统一放在 /root/sj-fs/data；目录不存在则创建，创建失败直接退出，
# 避免服务静默写到别处。上传临时 ZIP 也放同一块盘下的 tmp。
DATA_ROOT="/root/sj-fs/data"
export DATASET_STORAGE_PATH="$DATA_ROOT/datasets"
export YOLO_MODEL_STORAGE_PATH="$DATA_ROOT/algorithm-models"
export YOLO_SCENE_STORAGE_PATH="$DATA_ROOT/scenes"
export TMPDIR="$DATA_ROOT/tmp"

if ! mkdir -p "$DATASET_STORAGE_PATH" "$YOLO_MODEL_STORAGE_PATH" "$YOLO_SCENE_STORAGE_PATH" "$TMPDIR" 2>/dev/null; then
  echo "错误：无法创建数据目录 $DATA_ROOT，请确认 /root/sj-fs 已挂载且可写。" >&2
  exit 1
fi

# ---------- 推理设备：cuda / cpu ----------
DEVICE="${DEVICE:-cuda}"

cd "$BASE"
echo "[算法服务] 部署根目录: $BASE"
echo "[算法服务] MySQL: ${MYSQL_USER:-<db.py默认>}@${MYSQL_HOST:-<db.py默认>}:${MYSQL_PORT:-<db.py默认>}/${MYSQL_DB:-<db.py默认>}"
echo "[算法服务] 数据目录: $DATA_ROOT（datasets / scenes / algorithm-models）"
echo "[算法服务] 临时目录: ${TMPDIR:-<系统默认>}"
echo "[算法服务] 设备: $DEVICE，端口: 8080"
exec python3 -m python_service --host 0.0.0.0 --port 8080 --device "$DEVICE"
