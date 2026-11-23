"""目标标签 / 标签分组接口（迁移自 YoloTargetLabelController + YoloTargetLabelGroupController）。

路径与前端一致：/algorithm/label/*、/algorithm/group/*
"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, request

from .auth import current_user
from .common import fmt_time, like, next_id, page_args, tenant_id
from .db import execute, execute_many, get_db, query_all, query_one
from .response import fail, ok, page

bp = Blueprint("backend_labels", __name__)


def _require_login():
    if not current_user():
        return fail("未登录", 401)
    return None


# --------------------------------------------------------------------------- #
# 目标标签
# --------------------------------------------------------------------------- #
def _label_vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "promptEn": row.get("prompt_en"),
        "value": row.get("value") or "",
        "color": row.get("color") or "",
        "orderNum": row.get("order_num") or 0,
        "createTime": fmt_time(row.get("create_time")),
    }


def _attach_primary_group(labels: list[dict[str, Any]]) -> None:
    """给标签挂上主分组（最早的一条关联）的 groupId / groupName。"""
    if not labels:
        return
    ids = [x["id"] for x in labels]
    ph = ",".join(["%s"] * len(ids))
    rels = query_all(
        f"SELECT id, group_id, label_id FROM yolo_label_group_relation "
        f"WHERE label_id IN ({ph}) ORDER BY id ASC",
        tuple(ids),
    )
    primary: dict[str, str] = {}
    for r in rels:
        primary.setdefault(str(r["label_id"]), str(r["group_id"]))
    gids = list(dict.fromkeys(primary.values()))
    gnames: dict[str, str] = {}
    if gids:
        gh = ",".join(["%s"] * len(gids))
        for g in query_all(f"SELECT id, name FROM yolo_label_group WHERE id IN ({gh})", tuple(gids)):
            gnames[str(g["id"])] = g.get("name") or ""
    for label in labels:
        gid = primary.get(str(label["id"]))
        label["groupId"] = gid
        label["groupName"] = gnames.get(gid) if gid else None


@bp.get("/algorithm/label/list")
def label_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    name = request.args.get("name") or ""
    value = request.args.get("value") or ""
    where, params = ["tenant_id=%s"], [tenant_id()]
    if name:
        where.append("name LIKE %s")
        params.append(like(name))
    if value:
        where.append("value=%s")
        params.append(value)
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_target_label WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_target_label WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    vos = [_label_vo(r) for r in rows]
    _attach_primary_group(vos)
    return page(vos, total)


@bp.get("/algorithm/label/options")
def label_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_target_label WHERE tenant_id=%s ORDER BY order_num ASC, name ASC",
        (tenant_id(),),
    )
    vos = [_label_vo(r) for r in rows]
    _attach_primary_group(vos)
    return ok(vos)


@bp.get("/algorithm/label/<label_id>")
def label_get(label_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_target_label WHERE id=%s", (label_id,))
    if not row:
        return fail("标签不存在或已删除", 400)
    vo = _label_vo(row)
    _attach_primary_group([vo])
    return ok(vo)


@bp.post("/algorithm/label")
def label_add():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    value = (data.get("value") or "").strip()
    if not name or not value:
        return fail("标签名称和值不能为空", 400)
    lid = next_id()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO yolo_target_label(id,tenant_id,name,prompt_en,value,color,order_num,create_by,create_time) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                (lid, tenant_id(), name, data.get("promptEn"), value,
                 data.get("color") or "rgba(27, 212, 186, 0.5)", int(data.get("orderNum") or 0),
                 (current_user() or {}).get("sub")),
            )
            gid = data.get("groupId")
            if gid:
                cur.execute(
                    "INSERT INTO yolo_label_group_relation(id,tenant_id,group_id,label_id) VALUES(%s,%s,%s,%s)",
                    (next_id(), tenant_id(), gid, lid),
                )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/label")
def label_update():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    lid = data.get("id")
    if not lid:
        return fail("标签ID不能为空", 400)
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE yolo_target_label SET name=%s,prompt_en=%s,value=%s,color=%s,order_num=%s,update_by=%s,update_time=NOW() WHERE id=%s",
                (data.get("name"), data.get("promptEn"), data.get("value"), data.get("color"),
                 int(data.get("orderNum") or 0), (current_user() or {}).get("sub"), lid),
            )
            gid = data.get("groupId")
            # 主分组变化：删最早一条，插入新的
            first = query_one("SELECT id,group_id FROM yolo_label_group_relation WHERE label_id=%s ORDER BY id ASC LIMIT 1", (lid,))
            if first and str(first.get("group_id") or "") != str(gid or ""):
                cur.execute("DELETE FROM yolo_label_group_relation WHERE id=%s", (first["id"],))
                if gid:
                    cur.execute(
                        "INSERT INTO yolo_label_group_relation(id,tenant_id,group_id,label_id) VALUES(%s,%s,%s,%s)",
                        (next_id(), tenant_id(), gid, lid),
                    )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.delete("/algorithm/label/<ids>")
def label_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("标签ID不能为空", 400)
    ph = ",".join(["%s"] * len(id_list))
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM yolo_label_group_relation WHERE label_id IN ({ph})", tuple(id_list))
            cur.execute(f"DELETE FROM yolo_target_label WHERE id IN ({ph})", tuple(id_list))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


# --------------------------------------------------------------------------- #
# 标签分组
# --------------------------------------------------------------------------- #
def _group_vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "orderNum": row.get("order_num") or 0,
        "labels": [],
        "labelIds": [],
        "createTime": fmt_time(row.get("create_time")),
    }


def _attach_labels(groups: list[dict[str, Any]]) -> None:
    if not groups:
        return
    gids = [g["id"] for g in groups]
    gh = ",".join(["%s"] * len(gids))
    rels = query_all(
        f"SELECT group_id, label_id FROM yolo_label_group_relation WHERE group_id IN ({gh}) ORDER BY id ASC",
        tuple(gids),
    )
    ids_by_group: dict[str, list[str]] = {}
    label_ids = []
    for r in rels:
        gid, lid = str(r["group_id"]), str(r["label_id"])
        ids_by_group.setdefault(gid, []).append(lid)
        label_ids.append(lid)
    labels_by_id: dict[str, dict[str, Any]] = {}
    if label_ids:
        lh = ",".join(["%s"] * len(label_ids))
        for row in query_all(
            f"SELECT * FROM yolo_target_label WHERE id IN ({lh}) ORDER BY order_num ASC, name ASC",
            tuple(label_ids),
        ):
            labels_by_id[str(row["id"])] = _label_vo(row)
    for g in groups:
        gids_for = ids_by_group.get(str(g["id"]), [])
        g["labelIds"] = gids_for
        g["labels"] = [labels_by_id[x] for x in gids_for if x in labels_by_id]


@bp.get("/algorithm/group/list")
def group_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    name = request.args.get("name") or ""
    where, params = ["tenant_id=%s"], [tenant_id()]
    if name:
        where.append("name LIKE %s")
        params.append(like(name))
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_label_group WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_label_group WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    vos = [_group_vo(r) for r in rows]
    _attach_labels(vos)
    return page(vos, total)


@bp.get("/algorithm/group/options")
def group_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_label_group WHERE tenant_id=%s ORDER BY order_num ASC, name ASC",
        (tenant_id(),),
    )
    vos = [_group_vo(r) for r in rows]
    _attach_labels(vos)
    return ok(vos)


@bp.get("/algorithm/group/<group_id>")
def group_get(group_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_label_group WHERE id=%s", (group_id,))
    if not row:
        return fail("标签组不存在或已删除", 400)
    vo = _group_vo(row)
    _attach_labels([vo])
    return ok(vo)


def _replace_group_labels(conn, gid: str, label_ids: list) -> None:
    selected = [str(x) for x in (label_ids or []) if x is not None]
    selected = list(dict.fromkeys(selected))
    with conn.cursor() as cur:
        if selected:
            ph = ",".join(["%s"] * len(selected))
            cnt = query_one(f"SELECT COUNT(*) AS c FROM yolo_target_label WHERE id IN ({ph})", tuple(selected))["c"]
            if cnt != len(selected):
                raise ValueError("所选标签不存在或无权访问")
        # 删除不再选中的关联
        if selected:
            ph = ",".join(["%s"] * len(selected))
            cur.execute(
                f"DELETE FROM yolo_label_group_relation WHERE group_id=%s AND label_id NOT IN ({ph})",
                tuple([gid] + selected),
            )
            existing = {
                str(r["label_id"]) for r in query_all(
                    f"SELECT label_id FROM yolo_label_group_relation WHERE group_id=%s AND label_id IN ({ph})",
                    tuple([gid] + selected),
                )
            }
        else:
            cur.execute("DELETE FROM yolo_label_group_relation WHERE group_id=%s", (gid,))
            existing = set()
        for lid in selected:
            if lid not in existing:
                cur.execute(
                    "INSERT INTO yolo_label_group_relation(id,tenant_id,group_id,label_id) VALUES(%s,%s,%s,%s)",
                    (next_id(), tenant_id(), gid, lid),
                )


@bp.post("/algorithm/group")
def group_add():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return fail("标签组名称不能为空", 400)
    gid = next_id()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO yolo_label_group(id,tenant_id,name,order_num,create_by,create_time) VALUES(%s,%s,%s,%s,%s,NOW())",
                (gid, tenant_id(), name, int(data.get("orderNum") or 0), (current_user() or {}).get("sub")),
            )
        _replace_group_labels(conn, str(gid), data.get("labelIds"))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/group")
def group_update():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    gid = data.get("id")
    if not gid:
        return fail("标签组ID不能为空", 400)
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE yolo_label_group SET name=%s,order_num=%s,update_by=%s,update_time=NOW() WHERE id=%s",
                (data.get("name"), int(data.get("orderNum") or 0), (current_user() or {}).get("sub"), gid),
            )
        _replace_group_labels(conn, str(gid), data.get("labelIds"))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.delete("/algorithm/group/<ids>")
def group_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("标签组ID不能为空", 400)
    ph = ",".join(["%s"] * len(id_list))
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM yolo_label_group_relation WHERE group_id IN ({ph})", tuple(id_list))
            cur.execute(f"DELETE FROM yolo_label_group WHERE id IN ({ph})", tuple(id_list))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()
