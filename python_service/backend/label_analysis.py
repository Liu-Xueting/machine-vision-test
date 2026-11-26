"""场景类别配置接口（检测类型 / 识别阈值），按场景隔离。

同一个标签在不同场景中可以有不同的阈值；配置只对所属场景生效。
唯一键为 (scene_id, label_id)，见 python_service/migrations/2026-11-26_label_analysis_scene.sql。
路径：/algorithm/label-analysis/*
"""

from __future__ import annotations

import json
from typing import Any

from flask import Blueprint, request

from .auth import current_user
from .common import fmt_time, next_id, tenant_id
from .db import get_db, query_all, query_one
from .response import fail, ok

bp = Blueprint("backend_label_analysis", __name__)


def _require_login():
    return None if current_user() else fail("未登录", 401)


def _vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sceneId": str(row["scene_id"]),
        "labelId": str(row["label_id"]),
        "analysisType": row.get("analysis_type"),
        "threshold": float(row["threshold"]) if row.get("threshold") is not None else None,
        "createTime": fmt_time(row.get("create_time")),
    }


def _scene_class_ids(scene_id: str) -> list[str] | None:
    """场景存在则返回其类别标签 ID 列表，否则返回 None。"""
    row = query_one("SELECT class_label_ids FROM yolo_scene WHERE id=%s", (scene_id,))
    if row is None:
        return None
    raw = row.get("class_label_ids")
    try:
        return [str(x) for x in (json.loads(raw) if raw else [])]
    except (TypeError, ValueError):
        return []


@bp.get("/algorithm/label-analysis/list")
def label_analysis_list():
    if r := _require_login():
        return r
    scene_id = str(request.args.get("sceneId") or "").strip()
    if not scene_id:
        return fail("缺少 sceneId", 400)
    raw = request.args.get("labelIds", "")
    ids = [x for x in str(raw).split(",") if x.strip()]
    ids += [x for x in request.args.getlist("labelIds") if x.strip()]
    ids = list(dict.fromkeys(ids))
    where, params = ["tenant_id=%s", "scene_id=%s"], [tenant_id(), scene_id]
    if ids:
        ph = ",".join(["%s"] * len(ids))
        where.append(f"label_id IN ({ph})")
        params += ids
    w = " AND ".join(where)
    rows = query_all(f"SELECT * FROM yolo_label_analysis_config WHERE {w} ORDER BY label_id ASC", tuple(params))
    return ok([_vo(r) for r in rows])


@bp.put("/algorithm/label-analysis/batch")
def label_analysis_batch():
    if r := _require_login():
        return r
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return fail("请求体必须是 {sceneId, items} 对象", 400)
    scene_id = str(body.get("sceneId") or "").strip()
    items = body.get("items")
    if not scene_id:
        return fail("缺少 sceneId", 400)
    if not isinstance(items, list):
        return fail("items 必须是数组", 400)
    scene_classes = _scene_class_ids(scene_id)
    if scene_classes is None:
        return fail("场景不存在或已删除", 400)

    # 同批次以 labelId 去重，后者覆盖前者
    merged: dict[str, dict[str, Any]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        lid = it.get("labelId")
        if lid is None or str(lid).strip() == "":
            return fail("标签分析配置缺少平台标签ID", 400)
        thr = it.get("threshold")
        if thr not in (None, ""):
            try:
                f = float(thr)
            except (TypeError, ValueError):
                return fail("识别阈值必须为数字", 400)
            if f < 0 or f > 1:
                return fail("识别阈值必须在0到1之间", 400)
        merged[str(lid)] = it
    if not merged:
        return ok()

    # 只能配置本场景已有的类别，避免把其他场景的类别写进本场景
    outside = [lid for lid in merged if lid not in set(scene_classes)]
    if outside:
        return fail("以下类别不属于该场景：" + "、".join(outside), 400)

    conn = get_db()
    uid = (current_user() or {}).get("sub")
    try:
        with conn.cursor() as cur:
            for lid, it in merged.items():
                at = it.get("analysisType")
                at = at.strip() if isinstance(at, str) and at.strip() else None
                thr = it.get("threshold")
                thr = None if thr in (None, "") else float(thr)
                cur.execute(
                    "SELECT id FROM yolo_label_analysis_config WHERE scene_id=%s AND label_id=%s",
                    (scene_id, lid),
                )
                existing = cur.fetchone()
                if existing is None:
                    cur.execute(
                        "INSERT INTO yolo_label_analysis_config(id,scene_id,label_id,analysis_type,threshold,tenant_id,create_by,create_time) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,NOW())",
                        (next_id(), scene_id, lid, at, thr, tenant_id(), uid),
                    )
                else:
                    # 显式 set，允许清空为 NULL
                    cur.execute(
                        "UPDATE yolo_label_analysis_config SET analysis_type=%s,threshold=%s,update_by=%s,update_time=NOW() WHERE id=%s",
                        (at, thr, uid, existing["id"]),
                    )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()
