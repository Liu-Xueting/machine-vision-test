"""算仓 / 算法配置接口（迁移自 YoloAlgorithmConfigController）。

路径：/algorithm/config/*
策略列表、labelIds、labelGroupIds 以 JSON 文本存于 yolo_algorithm_config。
"""

from __future__ import annotations

import json
from typing import Any

from flask import Blueprint, request

from .auth import current_user
from .common import fmt_time, like, next_id, page_args, tenant_id
from .db import execute, get_db, query_all, query_one
from .response import fail, ok, page

bp = Blueprint("backend_configs", __name__)

VALID_STRATEGY = {"SCORE", "DURATION", "COUNT", "OVERLAP"}


def _require_login():
    return None if current_user() else fail("未登录", 401)


def _jload(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value) if isinstance(value, str) else default
    except Exception:
        return default


def _jdump(value: Any) -> str:
    if value is None:
        return "[]"
    return json.dumps(value, ensure_ascii=False)


def _config_vo(row: dict[str, Any]) -> dict[str, Any]:
    label_ids = _jload(row.get("label_ids"), [])
    group_ids = _jload(row.get("label_group_ids"), [])
    strategies = _jload(row.get("strategies"), [])
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "description": row.get("description"),
        "sceneId": str(row["scene_id"]) if row.get("scene_id") else None,
        "confidence": row.get("confidence"),
        "iou": row.get("iou"),
        "imgsz": row.get("imgsz"),
        "labelIds": [str(x) for x in label_ids] if isinstance(label_ids, list) else [],
        "labelGroupIds": [str(x) for x in group_ids] if isinstance(group_ids, list) else [],
        "allRegion": bool(row.get("all_region")),
        "conditionType": row.get("condition_type") or "ANY",
        "strategies": strategies if isinstance(strategies, list) else [],
        "status": row.get("status") or "0",
        "orderNum": row.get("order_num") or 0,
        "createTime": fmt_time(row.get("create_time")),
    }


def _attach_details(vos: list[dict[str, Any]]) -> None:
    if not vos:
        return
    group_ids = {str(x) for v in vos for x in v["labelGroupIds"]}
    scene_ids = {str(v["sceneId"]) for v in vos if v.get("sceneId")}
    gnames: dict[str, str] = {}
    snames: dict[str, str] = {}
    if group_ids:
        ph = ",".join(["%s"] * len(group_ids))
        for g in query_all(f"SELECT id,name FROM yolo_label_group WHERE id IN ({ph})", tuple(group_ids)):
            gnames[str(g["id"])] = g.get("name") or ""
    if scene_ids:
        ph = ",".join(["%s"] * len(scene_ids))
        for s in query_all(f"SELECT id,name FROM yolo_scene WHERE id IN ({ph})", tuple(scene_ids)):
            snames[str(s["id"])] = s.get("name") or ""
    for v in vos:
        v["labelGroupNames"] = [gnames[x] for x in v["labelGroupIds"] if x in gnames]
        v["sceneName"] = snames.get(v["sceneId"]) if v.get("sceneId") else None


def _validate(data: dict[str, Any], exclude_id: str | None = None) -> str | None:
    name = (data.get("name") or "").strip()
    if not name:
        return "算法名称不能为空"
    dup = query_one("SELECT id FROM yolo_algorithm_config WHERE name=%s AND id<>%s", (name, exclude_id or ""))
    if dup:
        return "算法名称已存在"
    scene_id = data.get("sceneId")
    if not scene_id:
        return "请先绑定场景"
    scene = query_one("SELECT id,class_label_ids FROM yolo_scene WHERE id=%s", (scene_id,))
    if not scene:
        return "场景不存在或无权访问"
    label_ids = data.get("labelIds") or []
    if not label_ids:
        return "请选择该场景下的类别"
    scene_labels = {str(x) for x in _jload(scene.get("class_label_ids"), [])}
    for lid in label_ids:
        if str(lid) not in scene_labels:
            return f"标签 {lid} 不属于所绑定场景，请重新选择"
    imgsz = data.get("imgsz")
    try:
        if imgsz is not None and int(imgsz) < 320:
            return "推理尺寸不能小于 320"
    except (TypeError, ValueError):
        return "推理尺寸必须为数字"
    cond = str(data.get("conditionType") or "ANY").upper()
    if cond not in {"ANY", "ALL"}:
        return "满足条件仅支持 ANY 或 ALL"
    for s in data.get("strategies") or []:
        if not isinstance(s, dict):
            continue
        t = str(s.get("type") or "").upper()
        if t not in VALID_STRATEGY:
            return "策略类型无效，仅支持 SCORE/DURATION/COUNT/OVERLAP"
    return None


def _write_fields(data: dict[str, Any], cid: str | None, is_new: bool) -> None:
    cond = str(data.get("conditionType") or "ANY").upper()
    def num(key):
        v = data.get(key)
        return None if v in (None, "") else v
    params = (
        (data.get("name") or "").strip(), data.get("description"),
        data.get("sceneId"), num("confidence"), num("iou"), num("imgsz"),
        _jdump([x for x in dict.fromkeys(data.get("labelIds") or []) if x is not None]),
        _jdump([str(x) for x in dict.fromkeys(data.get("labelGroupIds") or []) if x is not None]),
        1 if data.get("allRegion") else 0, cond,
        _jdump(data.get("strategies") or []),
        data.get("status") or "0", int(data.get("orderNum") or 0),
        (current_user() or {}).get("sub"),
    )
    if is_new:
        execute(
            "INSERT INTO yolo_algorithm_config(id,tenant_id,name,description,scene_id,confidence,iou,imgsz,"
            "label_ids,label_group_ids,all_region,condition_type,strategies,status,order_num,create_by,create_time) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
            (cid, tenant_id()) + params,
        )
    else:
        execute(
            "UPDATE yolo_algorithm_config SET name=%s,description=%s,scene_id=%s,confidence=%s,iou=%s,imgsz=%s,"
            "label_ids=%s,label_group_ids=%s,all_region=%s,condition_type=%s,strategies=%s,status=%s,order_num=%s,"
            "update_by=%s,update_time=NOW() WHERE id=%s",
            params + (cid,),
        )


@bp.get("/algorithm/config/list")
def config_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    name, status = request.args.get("name") or "", request.args.get("status") or ""
    where, params = ["tenant_id=%s"], [tenant_id()]
    if name:
        where.append("name LIKE %s")
        params.append(like(name))
    if status:
        where.append("status=%s")
        params.append(status)
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_algorithm_config WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_algorithm_config WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    vos = [_config_vo(r) for r in rows]
    _attach_details(vos)
    return page(vos, total)


@bp.get("/algorithm/config/options")
def config_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_algorithm_config WHERE tenant_id=%s AND status='0' ORDER BY order_num ASC, name ASC",
        (tenant_id(),),
    )
    vos = [_config_vo(r) for r in rows]
    _attach_details(vos)
    return ok(vos)


@bp.get("/algorithm/config/<cid>")
def config_get(cid: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_algorithm_config WHERE id=%s", (cid,))
    if not row:
        return fail("算法配置不存在或已删除", 400)
    vo = _config_vo(row)
    _attach_details([vo])
    return ok(vo)


@bp.post("/algorithm/config")
def config_add():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    if err := _validate(data):
        return fail(err, 400)
    cid = str(next_id())
    try:
        _write_fields(data, cid, True)
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/config")
def config_update():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    cid = data.get("id")
    if not cid:
        return fail("算法配置ID不能为空", 400)
    if err := _validate(data, str(cid)):
        return fail(err, 400)
    try:
        _write_fields(data, str(cid), False)
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


@bp.delete("/algorithm/config/<ids>")
def config_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("算法配置ID不能为空", 400)
    ph = ",".join(["%s"] * len(id_list))
    try:
        execute(f"DELETE FROM yolo_algorithm_config WHERE id IN ({ph})", tuple(id_list))
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()
