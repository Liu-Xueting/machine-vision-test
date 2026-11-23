# YOLO 模型训练平台

基于 RuoYi-Vue-Plus 5.X 搭建的前后端分离管理平台基础框架。提供登录鉴权、验证码、用户/角色权限、动态菜单和系统管理入口；算法训练模块当前实现训练数据集及逐图片手动标注、目标标签与标签分组管理，其他训练页面作为后续扩展入口。

## 技术栈

- 前端：Vue 3、TypeScript、Vite、Element Plus
- 后端：Java 17、Spring Boot 3.5、Sa-Token
- 数据存储：MySQL 8、Redis 7

## 本地启动

前置环境：JDK 17、Maven 3.9+、Node.js 20.19+、pnpm 10+、本机 MySQL 8 和 Redis 7。请先确保本机 MySQL、Redis 服务已启动，并已创建 `ry_vue` 数据库。

1. 初始化本机数据库（首次执行时）：

   ```powershell
   cd server
   mysql -uroot -proot -e 'CREATE DATABASE IF NOT EXISTS `ry_vue` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;'
   cmd /c 'mysql -uroot -proot ry_vue < script\sql\ry_vue_5.X.sql'
   cmd /c 'mysql -uroot -proot ry_vue < script\sql\algorithm_training.sql'
   cmd /c 'mysql -uroot -proot ry_vue < script\sql\algorithm_labels.sql'
   cmd /c 'mysql -uroot -proot ry_vue < script\sql\algorithm_dataset.sql'
   ```

   如 MySQL 用户名或密码不同，请相应调整命令；各 SQL 文件首次按顺序导入。已有基础表和标签模块时，重新执行 `algorithm_dataset.sql` 会补建图片标注表。

2. 启动后端：

   ```powershell
   cd server
   mvn -pl ruoyi-admin -am -DskipTests package
   java -jar ruoyi-admin\target\ruoyi-admin.jar --spring.profiles.active=dev
   ```

   默认连接 `localhost:3306/ry_vue`（用户名 `root`、密码 `root`）和无密码的 `localhost:6379`。本机账号或地址不同时，在启动前设置对应环境变量，例如：

   ```powershell
   $env:DB_HOST = "localhost"
   $env:DB_PORT = "3306"
   $env:DB_NAME = "ry_vue"
   $env:DB_USERNAME = "root"
   $env:DB_PASSWORD = "你的MySQL密码"
   $env:REDIS_HOST = "localhost"
   $env:REDIS_PORT = "6379"
   $env:REDIS_PASSWORD = "你的Redis密码"
   ```

   API 地址：`http://localhost:8080`

3. 安装并启动前端：

   ```powershell
   cd web
   pnpm install
   pnpm dev
   ```

   按 Vite 启动输出访问前端（默认 `http://localhost`）。

4. 使用初始化账号登录：`admin` / `admin123`。首次进入后请立即修改默认密码，并按需调整用户角色和菜单授权。

## GSAM 预标注服务

数据集标注页的“AI预标注”“批量预标注”按钮使用 `gsam_cpu` 中的 GroundingDINO + SAM 分割方案：Python 侧以独立
HTTP 服务提供 `POST /api/preannotate`（单图）与 `POST /api/preannotate-zip`（整包批处理）接口，取回每个目标的
**归一化边缘轮廓点**（0-1，`pointsPixel` 已移除）后返回前端绘制为多边形标注并随标注保存。

> **统一 Python 服务（推荐）**：YOLO 与 GSAM 已合并为单进程、单端口的服务 `python_service`
> （`python -m python_service --port 8080`），路由按 `/api/yolo/*`、`/api/gsam/*` 分组，
> 并保留 `/api/preannotate`、`/api/preannotate-zip` 等旧路径，Java 端配置无需改动。
> 详见 [python_service/README.md](python_service/README.md)；服务器部署见 [python_service/DEPLOY.md](python_service/DEPLOY.md)。

- **中文标签自动翻译**：GroundingDINO 文本编码器不支持中文（实测中文置信度 0.36~0.45，英文 0.958）。Java 侧按
  “显式 `textPrompt` > 标签英文别名 `prompt_en`（标签管理页可编辑） > 标签名经内置中英词典 `GsamPromptTranslator` 翻译”
  解析提示词；词典未命中则原样传入并记警告日志。
- **批量预标注**：`POST /algorithm/dataset/{id}/gsam-pre-annotations/batch?labelId=&overwrite=` 把数据集 ZIP 整个
  分块上传给 Python 服务逐图处理并**直接入库**（默认跳过已有标注的图片，`overwrite=true` 覆盖）。同步执行，前端
  `timeout:0` 长超时等待，服务端超时由 `algorithm.gsam.batch-timeout-seconds`（默认 3600 秒）控制。
- **导出 YOLO-seg**：训练数据导出的 ZIP 除原图片外附带 `labels/<与图片同构路径>.txt`
  （`class x1 y1 ...` 归一化多边形，无边缘点的框转四角点）与根目录 `classes.txt`（类别索引按标签 orderNum/name 升序）。
  平台内训练数据仍为 YOLO 框格式，detect 训练流程不变。

1. 启动统一 Python 服务（模型按需加载，首次加载 CPU 下约十几秒）：

   ```powershell
   cd D:\projects\machine-vision-test
   $env:HF_HUB_OFFLINE = "1"   # 离线环境跳过 HuggingFace 联网检查，可明显加快加载
   python -m python_service --host 127.0.0.1 --port 8080 --device auto
   ```

   `--device` 可选 `auto`（默认，CUDA 可用则用 GPU 否则 CPU）/ `cpu` / `cuda`，部署 GPU 服务器时用
   `--device auto`（或显式 `--device cuda`）即可；`GET /api/health` 返回实际 `device`。服务器部署（gunicorn/systemd、
   模型目录、Java 对接地址）详见 [python_service/DEPLOY.md](python_service/DEPLOY.md)。

2. Java 侧地址与默认参数在 `server/ruoyi-admin/src/main/resources/application.yml` 的 `algorithm.gsam` 段配置
   （环境变量 `GSAM_SERVICE_URL`、`GSAM_BATCH_TIMEOUT_SECONDS` 等可覆盖）；接口协议、请求/响应字段详见
   [gsam_cpu/README.md](gsam_cpu/README.md)。

## 初始化已有数据库

如果数据库已经创建，按顺序导入：

```powershell
cd server
cmd /c 'mysql -uroot -proot ry_vue < script\sql\ry_vue_5.X.sql'
cmd /c 'mysql -uroot -proot ry_vue < script\sql\algorithm_training.sql'
cmd /c 'mysql -uroot -proot ry_vue < script\sql\algorithm_labels.sql'
cmd /c 'mysql -uroot -proot ry_vue < script\sql\algorithm_dataset.sql'
```

已按旧版 `algorithm_dataset.sql` / `algorithm_labels.sql` 建库的存量库，还需执行以下升级脚本（新库无需，建表时已包含）：

```powershell
cmd /c 'mysql -uroot -proot ry_vue < script\sql\update\algorithm_dataset_gsam_points.sql'   # 图片标注表补充边缘点列
cmd /c 'mysql -uroot -proot ry_vue < script\sql\update\algorithm_labels_prompt_en.sql'      # 目标标签表补充英文别名列
```

算法训练菜单包括算法模型、训练数据、目标标签、标签分组和大模型训练。`algorithm_labels.sql` 创建标签、标签分组及权限；`algorithm_dataset.sql` 创建训练数据集、标签关联、图片标注表及权限。导入顺序为基础 SQL、算法菜单、标签、训练数据。

算法模型页维护模型基础信息（名称、数据集、描述、显示顺序），配置弹窗用于设置运行模式、激活模型以及每个模型的分析类型与识别阈值；模型分析配置保存在 `yolo_model_analysis_config` 表，运行模式与激活模型保存在 `yolo_algorithm_runtime` 表。

训练数据支持 ZIP 导入和导出。ZIP 中只需包含 JPG、JPEG、PNG、BMP、WEBP、TIF 或 TIFF 图片；进入数据集详情后可逐张选择图片、选择标签并绘制边界框，标注以 YOLO 归一化坐标单独保存在数据库中，不需要修改原始 ZIP。数据文件默认保存在后端工作目录下的 `data/datasets`，可用 `YOLO_DATASET_STORAGE_PATH` 指定持久化目录；上传大小上限为 1 GB，解压后的 ZIP 内容上限为 10 GB。导入到已有数据集时会合并 ZIP 条目；若出现同名文件，导入会报错并保留原数据。导出多个数据集时生成一个 ZIP，内部每个数据集对应一个 ZIP 文件。

## 安全说明

开发环境数据库和 Redis 使用的默认凭据仅供本机开发。部署前请更换数据库/Redis 凭据、初始化账号密码及相关服务密钥，并通过 HTTPS 提供服务。API 请求/响应加密默认关闭：浏览器端不能安全保存响应解密私钥，前端加密也不能替代 HTTPS；如需启用，请使用环境专属的密钥管理方案配置服务端密钥。

前端、后端基于 MIT 许可的 RuoYi-Vue-Plus 项目构建，相关许可文件随各子项目保留。
