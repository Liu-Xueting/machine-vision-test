"""认证与路由模块（承接 RuoYi /auth/*、/system/user/getInfo、/system/menu/getRouters）。

- 登录读现有 sys_user 表，BCrypt 校验密码（兼容现有账号）。
- 签发生成 JWT（PyJWT），后续请求用 Authorization: Bearer <token> 校验。
- 权限简化：登录后拥有全部权限（permissions 返回 ['*:*:*']）。
- 菜单：返回写死的路由树，只含首页 / 算法 / 算仓，前端无需改页码。

配置（环境变量）：
  JWT_SECRET   默认 change-me-in-prod
  JWT_EXPIRE_H 默认 24（小时）
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from flask import Blueprint, current_app, g, jsonify, request

from .db import query_one
from .response import fail, ok

bp = Blueprint("backend_auth", __name__)

SECRET = os.environ.get(
    "JWT_SECRET",
    "algorithm-platform-jwt-secret-change-this-in-production-2026",
)
EXPIRE_HOURS = int(os.environ.get("JWT_EXPIRE_H", "24"))
ALL_PERMISSIONS = ["*:*:*"]


# --------------------------------------------------------------------------- #
# JWT 工具
# --------------------------------------------------------------------------- #
def sign_token(user_id: str, username: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "userName": username,
        "iat": now,
        "exp": now + timedelta(hours=EXPIRE_HOURS),
    }
    return jwt.encode(payload, SECRET, algorithm="HS256")


def decode_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, SECRET, algorithms=["HS256"])
    except Exception:
        return None


def current_user() -> dict[str, Any] | None:
    """从请求头解析当前用户；结果缓存在 flask.g。"""
    if hasattr(g, "_current_user"):
        return g._current_user
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    payload = decode_token(token) if token else None
    g._current_user = payload
    return payload


# --------------------------------------------------------------------------- #
# 路由
# --------------------------------------------------------------------------- #
@bp.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return fail("用户名或密码不能为空", 400)

    try:
        row = query_one(
            "SELECT user_id, user_name, nick_name, password, status, del_flag "
            "FROM sys_user WHERE user_name=%s AND del_flag='0'",
            (username,),
        )
    except Exception as exc:  # noqa: BLE001
        # 数据库连接/查询失败时给出明确提示，避免裸 500
        current_app.logger.exception("登录查询数据库失败")
        return fail("无法连接用户数据库，请检查 MYSQL_HOST/MYSQL_PORT/MYSQL_USER/MYSQL_PASSWORD/MYSQL_DB 配置：" + str(exc), 500)

    if not row:
        return fail("用户名或密码错误", 400)
    if str(row.get("status")) != "0":
        return fail("账号已停用", 400)

    stored = row.get("password") or ""
    try:
        matched = bcrypt.checkpw(password.encode("utf-8"), stored.encode("utf-8"))
    except Exception:
        matched = False
    if not matched:
        return fail("用户名或密码错误", 400)

    token = sign_token(str(row["user_id"]), row["user_name"])
    return ok({"access_token": token})


@bp.post("/auth/logout")
def logout():
    # JWT 无服务端状态，前端清 token 即可
    return ok()


@bp.post("/auth/register")
def register():
    return fail("系统未开放注册", 400)


@bp.get("/auth/code")
def code():
    # 简单登录关闭验证码
    return ok({"captchaEnabled": False})


@bp.get("/auth/tenant/list")
def tenant_list():
    return ok({"tenantEnabled": False, "voList": []})


@bp.get("/system/user/getInfo")
def get_info():
    user = current_user()
    if not user:
        return fail("未登录", 401)
    row = query_one(
        "SELECT user_id, user_name, nick_name, avatar, phonenumber, email, sex, status "
        "FROM sys_user WHERE user_id=%s AND del_flag='0'",
        (user.get("sub"),),
    )
    if not row:
        return fail("用户不存在", 401)
    vo = {
        "userId": str(row["user_id"]),
        "userName": row["user_name"],
        "nickName": row["nick_name"],
        "avatar": row.get("avatar") or "",
        "phonenumber": row.get("phonenumber") or "",
        "email": row.get("email") or "",
        "sex": row.get("sex") or "0",
        "status": row.get("status") or "0",
        "admin": True,
    }
    return ok({"user": vo, "roles": ["admin"], "permissions": ALL_PERMISSIONS})


# --------------------------------------------------------------------------- #
# 写死菜单（只保留首页 / 算法 / 算仓）
# --------------------------------------------------------------------------- #
def _menu() -> list[dict[str, Any]]:
    return [
        {
            "name": "AlgorithmData",
            "path": "/algorithm",
            "component": "Layout",
            "redirect": "/algorithm/dataset",
            "meta": {"title": "算法平台", "icon": "monitor", "alwaysShow": True},
            "children": [
                {
                    "name": "AlgorithmDataset",
                    "path": "dataset",
                    "component": "algorithm/dataset/index",
                    "meta": {"title": "训练数据", "icon": "documentation"},
                },
                # {
                #     "name": "AlgorithmModel",
                #     "path": "model",
                #     "component": "algorithm/model/index",
                #     "meta": {"title": "算法模型", "icon": "tree"},
                # },
                {
                    "name": "AlgorithmScene",
                    "path": "scene",
                    "component": "algorithm/scene/index",
                    "meta": {"title": "场景管理", "icon": "guide"},
                },
                {
                    "name": "AlgorithmTarget",
                    "path": "target",
                    "component": "algorithm/target/index",
                    "meta": {"title": "目标标签", "icon": "peoples"},
                },
                {
                    "name": "AlgorithmGroup",
                    "path": "group",
                    "component": "algorithm/group/index",
                    "meta": {"title": "标签组", "icon": "tree-table"},
                },
                {
                    "name": "AlgorithmVideo",
                    "path": "video",
                    "component": "algorithm/video/index",
                    "meta": {"title": "视频管理", "icon": "video-camera"},
                },
                {
                    "name": "AlgorithmDetection",
                    "path": "detection",
                    "component": "algorithm/detection/index",
                    "meta": {"title": "检测历史", "icon": "list"},
                },
            ],
        },
        {
            "name": "Strategy",
            "path": "/strategy",
            "component": "Layout",
            "redirect": "/strategy/algorithm",
            "meta": {"title": "算仓管理", "icon": "shopping", "alwaysShow": True},
            "children": [
                {
                    "name": "AlgorithmCamera",
                    "path": "algorithm",
                    "component": "strategy/algorithm",
                    "meta": {"title": "算法配置", "icon": "setting"},
                },
            ],
        },
    ]


@bp.get("/system/menu/getRouters")
def get_routers():
    if not current_user():
        return fail("未登录", 401)
    return ok(_menu())
