"""后端各模块共用的小工具：ID 生成、租户、行转 VO、分页参数。"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from flask import request

from .auth import current_user

_id_lock = threading.Lock()
_last_ts = 0
_seq = 0

TENANT_DEFAULT = "000000"


def tenant_id() -> str:
    """当前租户：优先 JWT，否则默认 000000。"""
    user = current_user()
    tid = (user or {}).get("tenantId")
    return str(tid) if tid else TENANT_DEFAULT


def next_id() -> int:
    """生成雪花风格的 bigint ID（时间毫秒 + 自增序列），单机唯一即可。"""
    global _last_ts, _seq
    with _id_lock:
        ts = int(time.time() * 1000)
        if ts == _last_ts:
            _seq += 1
            if _seq > 9999:
                time.sleep(0.001)
                ts = int(time.time() * 1000)
                _seq = 0
        else:
            _last_ts = ts
            _seq = 0
        return ts * 10000 + _seq


def fmt_time(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def page_args() -> tuple[int, int, int]:
    """返回 (pageNum, pageSize, offset)。"""
    try:
        pn = max(1, int(request.args.get("pageNum", 1)))
    except (TypeError, ValueError):
        pn = 1
    try:
        ps = max(1, min(1000, int(request.args.get("pageSize", 10))))
    except (TypeError, ValueError):
        ps = 10
    return pn, ps, (pn - 1) * ps


def like(value: str | None) -> str:
    return f"%{value}%" if value else ""
