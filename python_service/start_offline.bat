@echo off
chcp 65001 >nul
REM 离线服务器启动脚本（Python 完整后端，承接原 Java 全部接口）
REM 放在 python_service\start_offline.bat，部署包解压后双击或命令行执行。

pushd "%~dp0.."
set "BASE=%CD%"
popd

REM ---------- 运行环境（离线，零 pip） ----------
set "PYTHONPATH=%BASE%\vendor;%PYTHONPATH%"
set "HF_HUB_OFFLINE=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

REM ---------- MySQL ----------
REM 不写死默认值：直接沿用 backend/db.py 里已改好的配置。
REM 如需覆盖，在启动前设置环境变量，例如：
REM   set MYSQL_HOST=39.96.125.124 && set MYSQL_PORT=33306 && set MYSQL_USER=root
REM   set MYSQL_PASSWORD=xxx && set MYSQL_DB=xt_train_yolo_261120
REM 注意：脚本里写死旧默认值会覆盖 db.py 的正确配置，导致 500。

REM ---------- JWT（建议改成随机长字符串） ----------
if "%JWT_SECRET%"=="" set "JWT_SECRET=algorithm-platform-jwt-secret-change-this-in-production-2026"

REM ---------- 数据目录（默认与部署包结构一致，一般不用改） ----------
if "%DATASET_STORAGE_PATH%"=="" set "DATASET_STORAGE_PATH=%BASE%\server\data\datasets"
if "%YOLO_MODEL_STORAGE_PATH%"=="" set "YOLO_MODEL_STORAGE_PATH=%BASE%\server\data\algorithm-models"
if "%YOLO_SCENE_STORAGE_PATH%"=="" set "YOLO_SCENE_STORAGE_PATH=%BASE%\server\data\scenes"

if "%DEVICE%"=="" set "DEVICE=cuda"

cd /d "%BASE%"
echo [算法服务] 部署根目录: %BASE%
echo [算法服务] MySQL: %MYSQL_USER%@%MYSQL_HOST%:%MYSQL_PORT%/%MYSQL_DB% （若为空则使用 db.py 默认值）
echo [算法服务] 设备: %DEVICE%，端口: 8080
python -m python_service --host 0.0.0.0 --port 8080 --device %DEVICE%
pause
