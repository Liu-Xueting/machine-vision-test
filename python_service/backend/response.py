"""RuoYi 风格统一响应封装，保持与前端约定一致。

前端 request.ts 约定：
  - 业务响应 {code, msg, data}，code==200 为成功
  - 分页响应 {code, msg, rows, total}
"""

from __future__ import annotations

from typing import Any

from flask import jsonify


def ok(data: Any = None, msg: str = "操作成功") -> Any:
    return jsonify({"code": 200, "msg": msg, "data": data})


def fail(msg: str = "操作失败", code: int = 500) -> Any:
    return jsonify({"code": code, "msg": msg, "data": None}), code


def page(rows: list, total: int, msg: str = "查询成功") -> Any:
    return jsonify({"code": 200, "msg": msg, "rows": rows, "total": total})
