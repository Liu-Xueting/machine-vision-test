"""训练状态枚举（英文值入库/出参，前端负责映射中文）。

历史遗留：
  - 场景旧数据成功状态为 ``SUCCESS``；
  - 模型与当前 Python 训练成功状态为 ``COMPLETED``。
两者语义等价，前端统一显示“训练完成”，判断“可再次训练”时都要视为成功。
"""

from __future__ import annotations

from enum import Enum


class TrainingStatus(str, Enum):
    """训练状态。``str`` 混入便于直接拼 SQL / JSON。"""

    IDLE = "IDLE"              # 场景：未训练
    NOT_TRAINED = "NOT_TRAINED"  # 模型：未训练
    PENDING = "PENDING"        # 排队中
    RUNNING = "RUNNING"        # 训练中
    PAUSED = "PAUSED"          # 已暂停（可续训）
    SUCCESS = "SUCCESS"        # 场景历史成功状态
    COMPLETED = "COMPLETED"    # 模型/当前训练成功状态
    FAILED = "FAILED"          # 训练失败

    @classmethod
    def active(cls) -> tuple[str, ...]:
        """正在训练（不可删除/修改）的状态。"""
        return (cls.PENDING.value, cls.RUNNING.value)

    @classmethod
    def success(cls) -> tuple[str, ...]:
        """训练成功的状态（含历史别名）。"""
        return (cls.SUCCESS.value, cls.COMPLETED.value)

    @classmethod
    def restartable(cls) -> tuple[str, ...]:
        """可以发起（重新）训练的状态。"""
        return (cls.IDLE.value, cls.NOT_TRAINED.value, cls.SUCCESS.value, cls.COMPLETED.value, cls.FAILED.value)
