# Java 后端 → Python 全量迁移方案（草案）

> 状态：**方案阶段，不改代码**。本文评估可行性、范围、接口清单、工作量与风险，供决策。

---

## 0. 目标（按当前确认）

1. **删除 Java 后端**，所有后端接口用 Python 重写，并入 `python_service/`（一个 Flask 进程）。
2. 删除系统管理相关功能，**只保留 3 块**：
   - 首页
   - 算法（训练相关：模型 / 场景 / 数据集 / 标签 / 配置 / 训练）—— 即现有 `algorithm/*`
   - **算仓管理**：`/strategy/algorithm` 路由下的 `web/src/views/strategy/algorithm.vue`（当前路由被注释，对应后端 `/algorithm/config` 算法配置管理）
3. **保留简单登录**（Python 实现账号密码登录，前端保留登录页）。
4. 前端相应删减：去掉 system / monitor / tool / workflow / demo 页面，只留首页 + algorithm + strategy。

---

## 1. 现状规模（迁移工作量底座）

### 1.1 Java 后端
- 框架：RuoYi-Vue-Plus（Spring Boot 3.5 + Sa-Token + MyBatis-Plus + MySQL + Redis + Kafka）。
- `ruoyi-demo` 模块 **139 个 Java 文件**，核心 Controller 与接口数：
  | Controller | 接口数 | 说明 |
  | --- | --- | --- |
  | YoloDatasetController | 19 | 数据集导入/图片/标注/去重/质量/删除 |
  | YoloSceneController | 9 | 场景 CRUD + 场景训练 |
  | YoloAlgorithmModelController | 10 | 模型 CRUD + 模型训练 |
  | YoloAlgorithmConfigController | 6 | **算仓**（策略算法配置 CRUD） |
  | YoloTargetLabelController | 6 | 标签 CRUD |
  | YoloTargetLabelGroupController | 6 | 标签组 CRUD |
  | YoloLabelAnalysisConfigController | 2 | 标签分析配置 |
  合计 **58 个接口**（不含登录/菜单/上传下载等公共接口）。
- 支撑逻辑：数据集装配（从 ZIP + MySQL 标注生成训练集）、两套训练服务（模型/场景，本地进程 + 进度推送）、记忆库、文件存储、权限注解。

### 1.2 前端
- `web/src/api` 6 大类（system / monitor / tool / workflow / demo / algorithm），需裁剪到 algorithm + strategy + 登录。
- 登录链路：`/auth/login`（Sa-Token）+ 动态菜单 `/system/menu/getRouters` + token 请求头 + `v-hasPermi` 权限指令。
- 路由：`web/src/router/index.ts` 里大部分页面是**后端动态菜单**驱动（constantRoutes 只有首页/登录等少数）。

### 1.3 数据库
- MySQL `ry_vue`，算法相关表：`yolo_dataset` / `yolo_dataset_image_annotation` / `yolo_target_label` / `yolo_target_label_group` / `yolo_scene` / `yolo_algorithm_model` / `yolo_algorithm_config` / `yolo_label_analysis_config` 等。
- 系统表（`sys_user` / `sys_menu` / `sys_role` ...）登录要用。

---

## 2. 总体架构（迁移后）

```
浏览器(前端 Vue, 裁剪版)
   │  HTTP(/api/**), Bearer token
   ▼
python_service (Flask, 单进程)
   ├─ 认证模块: /api/auth/login, JWT 签发校验
   ├─ 首页: /api/home/*
   ├─ 算法模块: /api/algorithm/dataset, /scene, /model, /label, /config...
   ├─ 算仓模块: /api/algorithm/config (策略算法)
   ├─ 训练模块: 起训练进程(本机GPU), SSE/轮询进度
   ├─ 已有: /api/gsam, /api/yolo, /api/dedup, /api/quality
   ▼
MySQL( pymysql / SQLAlchemy )  +  本地文件存储  +  GPU(训练/推理)
```

关键决策：
- **训练改造**：Java 删掉后，训练直接在 Python 服务里起本机进程（GPU 在服务器 → 自然用上 GPU），进度用 SSE 或轮询，权重留服务器。这反而**解决了之前"Java 本地 + Python 服务器"训练远程化的难题**——因为现在只有一个进程、一台机器。
- **鉴权**：Sa-Token → Flask 自实现 JWT（PyJWT）+ 登录接口读 `sys_user` 表。
- **菜单**：不再动态从后端取，前端 `constantRoutes` 写死首页 + 算法 + 算仓。
- **数据库**：Python 用 `pymysql` 或 `SQLAlchemy` 直连现有 MySQL，复用现有表和数据。

---

## 3. 模块迁移清单

### 3.1 必须迁移的算法接口（58 个）
按 Controller 逐组迁（详见 1.1 表格）。每组含：CRUD + 业务（导入图片、读标注、导出、训练、去重、质量筛选）。

### 3.2 公共/系统接口（裁剪后仍需的最小集）
| 接口 | 用途 | Python 实现 |
| --- | --- | --- |
| `/auth/login` | 登录 | 读 `sys_user`，校验密码（兼容现有加密），签 JWT |
| `/auth/logout` | 登出 | 前端清 token 即可 |
| `/system/user/getInfo` | 当前用户信息 | JWT 解析 + 查 `sys_user` |
| `/system/menu/getRouters` | 菜单 | **改为前端写死**，此接口可保留返回固定路由或直接删 |
| 验证码 `/auth/code` | 登录验证码 | 可选，简单登录可去掉 |

### 3.3 权限指令
前端 `v-hasPermi` 依赖权限字符串。裁剪后可：
- 简化：所有登录用户拥有全部算法权限，前端指令恒真（改指令实现）；或
- 保留：JWT 里带 perm 列表，Python 接口校验。

建议先简化（保留登录但全权限），降低工作量。

---

## 4. 前端裁剪清单

- 删除目录：`web/src/api/{system,monitor,tool,workflow,demo}`、`web/src/views/{system,monitor,tool,workflow,demo}` 中相关页面。
- 保留：`web/src/api/algorithm/**`、`web/src/views/algorithm/**`、`web/src/views/strategy/algorithm.vue`、`web/src/views/index.vue`、登录页。
- 路由：把 `strategy/algorithm` 从注释中恢复；`constantRoutes` 写死首页 + 算法各页 + 算仓。
- 请求层：`web/src/utils/request.ts` 的 baseURL、token 头保持，后端地址指向 Python 服务。
- `v-hasPermi` 指令：改为恒真（简化）或读 JWT 权限。

---

## 5. 分步实施计划（建议顺序）

| 阶段 | 内容 | 产出 | 风险 |
| --- | --- | --- | --- |
| P0 | 数据库访问层 + JWT 登录 + 前端写死菜单 | 能登录进首页 | 中 |
| P1 | 标签 / 标签组 / 算法配置（算仓）CRUD（简单表，先跑通模式） | 算仓 + 标签管理可用 | 低 |
| P2 | 数据集模块（19 接口，含导入/图片/标注/删除） | 训练数据可用 | 中高 |
| P3 | 模型 / 场景 CRUD（19 接口） | 模型/场景管理可用 | 中 |
| P4 | 训练模块（两套训练迁到 Python 本机进程 + 进度推送） | 训练可用（GPU 生效） | 高 |
| P5 | 导出/去重/质量/预标注整合（已有 Python 接口接入） | 全功能 | 低（已有） |
| P6 | 前端裁剪 + 联调 + 旧 Java 归档 | 纯净前端 | 中 |

每阶段独立可验证，出问题可回退。

---

## 6. 关键技术点

1. **数据库访问**：`pymysql` 直连，或 SQLAlchemy。现有表结构不动，复用数据。
2. **密码兼容**：RuoYi 密码是 BCrypt（`sys_user.password`），Python 用 `bcrypt` 校验即可兼容现有账号。
3. **文件上传**：Flask `request.files`，复用现有 `data/datasets`、`data/scenes` 目录结构。
4. **训练进程与进度**：Python 内 `subprocess.Popen` 起 `yolo_train.py`，读 stdout 解析 epoch，用 SSE（`/api/train/stream`）推前端；或前端轮询 `/api/train/status`。
5. **SSE/Kafka**：现有 Java 用 Kafka 推训练进度，Python 可直接 SSE 推浏览器，去掉 Kafka 依赖。
6. **事务与并发**：Flask + SQLite/MySQL，注意会话管理。

---

## 7. 依赖清单（Python 新增）

```
flask, flask-cors, PyJWT, bcrypt, pymysql (或 SQLAlchemy),
python-dotenv, requests, sse (或 flask-sse), ...
```
（现有 torch/ultralytics/groundingdino/segment-anything/visualdedup/brisque 等已具备）

---

## 8. 风险与规避

| 风险 | 说明 | 规避 |
| --- | --- | --- |
| 工作量巨大 | 58 接口 + 训练 + 鉴权 + 前端裁剪，数千行 | 分阶段 P0~P6，每阶段可验证 |
| 密码/菜单兼容 | 现有账号、权限、动态菜单 | BCrypt 兼容 + 前端写死菜单 + 简化权限 |
| 训练改造 | 两套训练 + 进度推送 | 迁到 Python 本机进程，SSE 推，反而更简单 |
| 数据迁移 | 复用 MySQL 现有表，不动数据 | 只改访问层 |
| 回归不全 | 删功能多，易漏 | 每阶段对照接口清单逐项验证 |

---

## 9. 已确认决策（2026-11-20）

1. ✅ **算仓** = `/strategy/algorithm` = 算法配置管理（策略规则 CRUD）。
2. ✅ **算法训练全留**：模型 / 场景 / 数据集 / 标签 / 配置 全部保留。
3. ✅ **数据库**：继续用现有 MySQL（数据不丢）。
4. ✅ **简单登录**：用现有 `sys_user` 表，BCrypt 密码兼容现有账号。
5. ✅ **权限**：简化为"登录后全权限"（起步），不做 RBAC。

---

## 10. 当前进度

- [x] 方案文档完成
- [x] **P0**：数据库访问层（`pymysql`）+ JWT 登录 + `getInfo` / `getRouters` + 前端关闭 SSE/WebSocket
- [x] P1：标签 / 标签组 / 算法配置（算仓）/ 标签分析配置 CRUD
- [x] P2：数据集模块（list/options/get/图片/标注/导入/去重/质量/GSAM/删除/导出）
- [x] P3：模型 / 场景 CRUD（含 options / detail）
- [x] P4：训练模块（模型 / 场景，后台线程 + `yolo_train.py` 子进程，进度写入 DB 表轮询）
  - 说明：SSE/WebSocket 已从前端移除，进度改由前端轮询列表/详情字段 `trainingStatus` / `trainingProgress`
- [x] P5：已有 Python 接口（GSAM 单图/批量预标注、YOLO 推理、去重、质量）已接入数据集/模型路由
- [ ] P6：前端裁剪（删除 system/monitor/tool/workflow/demo 页面）+ 真机联调 + 旧 Java 归档

### 验证记录
- `python_service/backend/*.py` 全部通过 AST 解析；`create_app()` 可装配。
- 后端路由共 64 条（`/auth/*`、`/system/*`、`/algorithm/*`），前端算法页面调用的接口路径 100% 覆盖。
- 用假 MySQL 连接跑冒烟测试：所有路由返回 RuoYi 风格 JSON（`{code,msg,data}` / `{code,msg,rows,total}`），无 404 / 无裸 500 / 无运行时崩溃。
- 真实 MySQL 联调需在目标服务器设置 `MYSQL_HOST/PORT/USER/PASSWORD/DB` 后重启 Python 服务验证。
- 离线打包：用 `python_service/download_offline.sh`，包内需含 `python_service/`、`vendor/`、`server/data/`、`web/dist/`；启动用 `python_service/start_offline.sh`（详见 `DEPLOY.md` 第 7 节）。
