"""算法平台 Python 后端包。

逐步承接原 Java(RuoYi) 后端接口：认证、首页、算法（数据集/模型/场景/标签/配置）、算仓。
接口路径与响应结构与前端现有约定保持一致（{code, msg, data} / {rows, total}），使前端无需改动。
"""

from .db import close_db, get_db, init_db

__all__ = ["init_db", "get_db", "close_db"]
