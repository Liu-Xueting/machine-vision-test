"""标签分析配置接口（迁移自 YoloLabelAnalysisConfigController）。

按 label_id 唯一键 upsert；analysis_type / threshold 允许为空表示不限制。
路径：/algorithm/label-analysis/*
"""

from __future__ import annotations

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
        "labelId": str(row["label_id"]),
        "analysisType": row.get("analysis_type"),
        "threshold": float(row["threshold"]) if row.get("threshold") is not None else None,
        "createTime": fmt_time(row.get("create_time")),
    }


@bp.get("/algorithm/label-analysis/list")
def label_analysis_list():
    if r := _require_login():
        return r
    raw = request.args.get("labelIds", "")
    ids = [x for x in str(raw).split(",") if x.strip()]
    # 也兼容重复参数 ?labelIds=1&labelIds=2
    ids += [x for x in request.args.getlist("labelIds") if x.strip()]
    ids = list(dict.fromkeys(ids))
    where, params = ["tenant_id=%s"], [tenant_id()]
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
    items = request.get_json(silent=True)
    if not isinstance(items, list):
        return fail("请求体必须是数组", 400)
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

    lids = list(merged.keys())
    ph = ",".join(["%s"] * len(lids))
    found = query_one(f"SELECT COUNT(*) AS c FROM yolo_target_label WHERE id IN ({ph}) AND tenant_id=%s",
                      tuple(lids + [tenant_id()]))["c"]
    if found != len(lids):
        return fail("部分标签不存在或无权访问", 400)

    conn = get_db()
    uid = (current_user() or {}).get("sub")
    try:
        with conn.cursor() as cur:
            for lid, it in merged.items():
                at = it.get("analysisType")
                at = at.strip() if isinstance(at, str) and at.strip() else None
                thr = it.get("threshold")
                thr = None if thr in (None, "") else float(thr)
                existing = query_one("SELECT id FROM yolo_label_analysis_config WHERE label_id=%s", (lid,))
                if existing is None:
                    cur.execute(
                        "INSERT INTO yolo_label_analysis_config(id,label_id,analysis_type,threshold,tenant_id,create_by,create_time) "
                        "VALUES(%s,%s,%s,%s,%s,%s,NOW())",
                        (next_id(), lid, at, thr, tenant_id(), uid),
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
