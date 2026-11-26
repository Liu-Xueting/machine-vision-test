"""MySQL 数据库访问层（pymysql，复用现有 ry_vue 库）。

连接参数从环境变量读取，与 Java application-dev.yml 对应：
  MYSQL_HOST     (默认 127.0.0.1)
  MYSQL_PORT     (默认 3306)
  MYSQL_USER     (默认 root)
  MYSQL_PASSWORD (默认 root)
  MYSQL_DB       (默认 ry_vue)
  MYSQL_POOL_SIZE (默认 10，连接池最大连接数)

连接通过进程内的线程安全连接池复用（纯标准库实现，离线部署无需额外依赖）：
- 请求线程：get_db() 从池中借出，请求结束（teardown）时归还；
- 后台线程（训练进程状态回写等）：使用 pooled_connection() 上下文管理器借还。
归还前会 rollback，结束未提交事务，避免长事务/旧快照读到过期数据。
"""

from __future__ import annotations

import os
import queue
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import pymysql
from flask import g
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


class ConnectionPool:
    """简单的线程安全连接池。

    - 空闲连接放在 LIFO 队列中（优先复用最近使用的连接，保持热连接）；
    - 连接数达到上限时，借用方最多等待 acquire_timeout 秒，超时抛出明确错误；
    - 借出前 ping(reconnect=True)，远程库因空闲断开时自动重连。
    """

    def __init__(self, cfg: dict[str, Any], max_size: int = 10, acquire_timeout: float = 30.0) -> None:
        self._cfg = dict(cfg)
        self._max = max(1, int(max_size))
        self._timeout = float(acquire_timeout)
        self._idle: queue.LifoQueue = queue.LifoQueue()
        self._lock = threading.Lock()
        self._created = 0

    def acquire(self):
        try:
            conn = self._idle.get_nowait()
        except queue.Empty:
            conn = None
        if conn is None:
            with self._lock:
                can_create = self._created < self._max
                if can_create:
                    self._created += 1
            if can_create:
                try:
                    conn = pymysql.connect(**self._cfg)
                except Exception:
                    with self._lock:
                        self._created -= 1
                    raise
            else:
                try:
                    conn = self._idle.get(timeout=self._timeout)
                except queue.Empty as exc:
                    raise RuntimeError("数据库连接池繁忙，请稍后重试") from exc
        try:
            conn.ping(reconnect=True)
        except Exception:
            # 空闲连接已失效且无法重连：丢弃后重新借（会新建连接）
            self._discard(conn)
            return self.acquire()
        return conn

    def release(self, conn) -> None:
        if not getattr(conn, "open", False):
            self._discard(conn)
            return
        try:
            conn.rollback()
        except Exception:
            self._discard(conn)
            return
        self._idle.put(conn)

    def _discard(self, conn) -> None:
        try:
            conn.close()
        except Exception:
            pass
        with self._lock:
            self._created -= 1

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"max": self._max, "created": self._created, "idle": self._idle.qsize()}


_POOL: ConnectionPool | None = None
_POOL_LOCK = threading.Lock()


def _pool_size() -> int:
    raw = os.environ.get("MYSQL_POOL_SIZE", "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else 10


def get_pool() -> ConnectionPool:
    """进程级连接池（惰性创建）。后台线程与请求线程共用。"""
    global _POOL
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                _POOL = ConnectionPool(default_db_config(), max_size=_pool_size())
    return _POOL


def init_db(app) -> None:
    """挂载数据库配置并（重新）创建连接池，不主动建连接。"""
    global _POOL
    cfg = default_db_config()
    app.extensions[CONFIG_KEY] = cfg
    with _POOL_LOCK:
        _POOL = ConnectionPool(cfg, max_size=_pool_size())
    app.teardown_appcontext(close_db)


@contextmanager
def pooled_connection() -> Iterator[Any]:
    """后台线程使用的连接：借出、用完归还（不依赖 Flask 上下文）。"""
    pool = get_pool()
    conn = pool.acquire()
    try:
        yield conn
    finally:
        pool.release(conn)


def get_db():
    """获取当前请求的数据库连接（从池中借出，请求结束时归还）。"""
    if "db" not in g:
        g.db = get_pool().acquire()
    return g.db


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        get_pool().release(conn)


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
