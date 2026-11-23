"""MySQL 数据库访问层（pymysql，复用现有 ry_vue 库）。

连接参数从环境变量读取，与 Java application-dev.yml 对应：
  MYSQL_HOST     (默认 127.0.0.1)
  MYSQL_PORT     (默认 3306)
  MYSQL_USER     (默认 root)
  MYSQL_PASSWORD (默认 root)
  MYSQL_DB       (默认 ry_vue)

使用每请求一连接（Flask g），请求结束关闭。
"""

from __future__ import annotations

import os
from typing import Any

import pymysql
from flask import current_app, g
from pymysql.cursors import DictCursor

CONFIG_KEY = "backend_db_config"


def default_db_config() -> dict[str, Any]:
    return {
        "host": os.environ.get("MYSQL_HOST", "39.96.125.124"),
        "port": int(os.environ.get("MYSQL_PORT", "33306")),
        "user": os.environ.get("MYSQL_USER", "root"),
        "password": os.environ.get("MYSQL_PASSWORD", "root"),
        "database": os.environ.get("MYSQL_DB", "xt_train_yolo_261120"),
        "charset": "utf8mb4",
        "cursorclass": DictCursor,
        "autocommit": False,
        # 网络不通时快速失败（默认 socket 超时可能长达几十秒），避免每个请求都长时间挂起
        "connect_timeout": int(os.environ.get("MYSQL_CONNECT_TIMEOUT", "5")),
        "read_timeout": int(os.environ.get("MYSQL_READ_TIMEOUT", "30")),
        "write_timeout": int(os.environ.get("MYSQL_WRITE_TIMEOUT", "30")),
    }


def init_db(app) -> None:
    """把数据库配置挂到 app.extensions（不主动建连接）。"""
    cfg = default_db_config()
    app.extensions[CONFIG_KEY] = cfg
    app.teardown_appcontext(close_db)


def _connect():
    cfg = current_app.extensions.get(CONFIG_KEY, default_db_config())
    return pymysql.connect(**cfg)


def get_db():
    """获取当前请求的数据库连接（惰性创建）。"""
    if "db" not in g:
        g.db = _connect()
    return g.db


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def query_one(sql: str, params: tuple | dict | None = None) -> dict[str, Any] | None:
    with get_db().cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def query_all(sql: str, params: tuple | dict | None = None) -> list[dict[str, Any]]:
    with get_db().cursor() as cur:
        cur.execute(sql, params or ())
        return list(cur.fetchall())


def execute(sql: str, params: tuple | dict | None = None) -> int:
    """执行写操作并提交，返回 lastrowid。"""
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        conn.commit()
        return cur.lastrowid


def execute_many(sql: str, seq: list[tuple]) -> None:
    conn = get_db()
    with conn.cursor() as cur:
        cur.executemany(sql, seq)
        conn.commit()
