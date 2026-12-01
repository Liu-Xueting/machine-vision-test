"""视频管理（/algorithm/video/*）。

视频源两种取流方式：
- rtsp：服务端用 OpenCV 拉取摄像头码流（主码流或子码流），按抽帧间隔采样并用算法推理；
  浏览器无法直接播放 RTSP，因此首页通过 /state 轮询服务端的最新画面与检测结果。
- local：本地摄像头，由首页通过浏览器 getUserMedia 取流，服务端只保存配置。
"""

from __future__ import annotations

import os
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import numpy as np
from flask import Blueprint, Response, current_app, request, send_file

from .auth import current_user, decode_token
from .common import fmt_time, like, next_id, page_args, tenant_id
from .db import execute, get_db, query_all, query_one
from .models import run_inference
from .response import fail, ok, page
from . import detection
from . import video_hls

bp = Blueprint("backend_video", __name__)

# OpenCV 默认可能用 UDP 传输 RTP，经 SSH/端口隧道（只有 TCP）时会失败；统一强制 TCP。
# RTSP over TCP 只需一条 TCP 连接，因此可穿透裸 TCP 转发。
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

SOURCE_TYPES = ("rtsp", "local")
# 服务器能访问到的地址均可：直连摄像头 RTSP，或经中转的 RTMP / HLS(HTTP) 地址
ALLOWED_URL_PREFIXES = ("rtsp://", "rtmp://", "http://", "https://")
STREAM_TYPES = ("main", "sub")
MIN_INTERVAL_MS = 100
MAX_INTERVAL_MS = 60000
RECONNECT_SECONDS = 3
DISPLAY_MAX_WIDTH = 1280
JPEG_QUALITY = 80
MJPEG_BOUNDARY = "frame"
# 连接与读取超时：避免不可达地址让取流线程阻塞 30 秒且无任何提示
OPEN_TIMEOUT_MS = int(os.environ.get("YOLO_VIDEO_OPEN_TIMEOUT_MS", "5000"))
READ_TIMEOUT_MS = int(os.environ.get("YOLO_VIDEO_READ_TIMEOUT_MS", "5000"))
CONNECT_WATCHDOG_SECONDS = int(os.environ.get("YOLO_VIDEO_CONNECT_WATCHDOG_SECONDS", "10"))
# 取流错误恢复所需的连续正常帧数（避免单帧成功就清除错误）
STREAM_RECOVER_FRAMES = 15


def _require_login():
    return None if current_user() else fail("未登录", 401)


def _vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "sourceType": row.get("source_type"),
        "mainUrl": row.get("main_url"),
        "subUrl": row.get("sub_url"),
        "streamType": row.get("stream_type"),
        "frameIntervalMs": int(row.get("frame_interval_ms") or 0),
        "status": row.get("status") or "0",
        "orderNum": row.get("order_num") or 0,
        "createTime": fmt_time(row.get("create_time")),
    }


def _stream_url(source: dict[str, Any]) -> str:
    """按配置的码流类型返回实际取流地址。"""
    if source.get("stream_type") == "sub":
        return source.get("sub_url") or ""
    return source.get("main_url") or ""


# --------------------------------------------------------------------------- #
# 取流与推理线程
# --------------------------------------------------------------------------- #
class VideoWorker:
    """单个 RTSP 视频源的取流 + 抽帧推理。

    - 采集线程：持续读取最新帧（只保留最新一帧，避免积压延迟），断线后自动重连；
    - 推理线程：每隔 interval 取一帧做多算法推理，结果与该帧的显示图一起发布。
    """

    def __init__(self, app, source_id: str, url: str, interval_ms: int, algo_ids: list[str],
                 hls=None, tenant: str = "000000", source_name: str = "") -> None:
        self._app = app
        self._source_id = source_id
        self._url = url
        self._hls = hls  # 有值时复用 ffmpeg 的帧（单路 RTSP）；为 None 时自己用 OpenCV 取流
        self._tenant = tenant
        self._source_name = source_name
        # 命中目标时写入检测历史的节流：默认 5 秒最多一条，避免 10fps 推理写爆数据库/磁盘
        self._save_interval = float(os.environ.get("YOLO_DETECT_SAVE_INTERVAL_SECONDS", "5"))
        self._last_save = 0.0
        self._interval = max(MIN_INTERVAL_MS, interval_ms) / 1000.0
        self._algo_ids = algo_ids
        # 启动配置指纹：用于判断重复启动是否可以直接复用
        self.key = (url, int(interval_ms), tuple(sorted(str(x) for x in algo_ids)))
        self._stop = threading.Event()
        self._frame_lock = threading.Lock()
        self._latest: np.ndarray | None = None
        # 复用 ffmpeg 帧时直接缓存原始 JPEG 供显示，省一次编码
        self._last_jpeg: bytes | None = None
        # 每采集一帧递增，用于判断画面是否有新内容，避免重复编码同一帧
        self._frame_seq = 0
        self._frame_cond = threading.Condition(self._frame_lock)
        self._state_lock = threading.Lock()
        self._state: dict[str, Any] = {
            "running": True,
            "error": None,
            "inferError": None,
            "detections": [],
            "frameWidth": 0,
            "frameHeight": 0,
            "updatedAt": None,
            "inferCount": 0,
        }
        self._threads = [
            threading.Thread(target=self._capture_loop, name=f"video-capture-{source_id}", daemon=True),
            threading.Thread(target=self._infer_loop, name=f"video-infer-{source_id}", daemon=True),
            threading.Thread(target=self._connect_watchdog, name=f"video-watchdog-{source_id}", daemon=True),
        ]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._frame_cond:
            self._frame_cond.notify_all()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            return dict(self._state)

    def _set_error(self, message: str | None) -> None:
        with self._state_lock:
            self._state["error"] = message

    def _capture_loop(self) -> None:
        if self._hls is not None:
            self._capture_from_hls()
            return
        import cv2

        cap = None
        ok_streak = 0
        while not self._stop.is_set():
            if cap is None:
                ok_streak = 0
                # 必须显式设置连接/读取超时：OpenCV 默认在不可达地址上阻塞约 30 秒，
                # 期间既无画面也无错误，界面会长时间空白。
                cap = cv2.VideoCapture(
                    self._url,
                    cv2.CAP_FFMPEG,
                    [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, OPEN_TIMEOUT_MS, cv2.CAP_PROP_READ_TIMEOUT_MSEC, READ_TIMEOUT_MS],
                )
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                if not cap.isOpened():
                    cap.release()
                    cap = None
                    self._set_error(
                        f"无法打开视频流（{OPEN_TIMEOUT_MS // 1000} 秒内未连上）：请确认运行服务的机器能直接访问 "
                        f"该 RTSP 地址与端口（默认 554），检查账号密码与网络连通性"
                    )
                    self._stop.wait(RECONNECT_SECONDS)
                    continue
            ok_read, frame = cap.read()
            if not ok_read or frame is None:
                cap.release()
                cap = None
                ok_streak = 0
                self._set_error("视频流中断，正在重连")
                self._stop.wait(RECONNECT_SECONDS)
                continue
            with self._frame_cond:
                self._latest = frame
                self._frame_seq += 1
                self._frame_cond.notify_all()
            # 连续读到一段正常画面后才清除取流错误，避免偶发成功让错误状态反复翻转
            ok_streak += 1
            if ok_streak == STREAM_RECOVER_FRAMES and self._state.get("error"):
                self._set_error(None)
        if cap is not None:
            cap.release()

    def _capture_from_hls(self) -> None:
        """复用 ffmpeg 输出的 JPEG 帧：只占用一路 RTSP，避免双路取流导致丢包与解码错误。"""
        import cv2

        last_seq = -1
        ok_streak = 0
        while not self._stop.is_set():
            seq, jpeg = self._hls.wait_jpeg(last_seq, timeout=1.0)
            if jpeg is None or seq == last_seq:
                continue
            last_seq = seq
            frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                continue
            with self._frame_cond:
                self._latest = frame
                self._frame_seq += 1
                # 直接把抓到的那一帧 JPEG 交给显示，避免重复编码
                self._last_jpeg = jpeg
                self._frame_cond.notify_all()
            ok_streak += 1
            if ok_streak == STREAM_RECOVER_FRAMES and self._state.get("error"):
                self._set_error(None)

    def _connect_watchdog(self) -> None:
        """启动后若迟迟收不到画面，给出明确原因，避免界面空白且无提示。"""
        if self._stop.wait(CONNECT_WATCHDOG_SECONDS):
            return
        with self._frame_lock:
            got_frame = self._frame_seq > 0
        if not got_frame:
            self._set_error(
                f"已启动取流，但 {CONNECT_WATCHDOG_SECONDS} 秒内未收到任何画面："
                "通常是运行服务的机器无法访问该 RTSP 地址（不在同一网络或被防火墙拦截）"
            )

    def mjpeg_frames(self):
        """MJPEG 视频流：每采集到一帧就输出一帧（由采集线程唤醒，不靠定时轮询，避免跳帧）。

        推流速度由摄像头帧率决定，STREAM_FPS 仅作为上限；浏览器断开或取流停止时结束输出。
        """
        last_seq = -1
        while not self._stop.is_set():
            with self._frame_cond:
                self._frame_cond.wait_for(
                    lambda: self._stop.is_set() or self._frame_seq != last_seq, timeout=1.0
                )
                if self._stop.is_set():
                    break
                seq = self._frame_seq
                frame = self._latest
                cached_jpeg = self._last_jpeg
            if frame is None or seq == last_seq:
                continue
            last_seq = seq
            jpeg = cached_jpeg or _encode_display_jpeg(frame)
            if jpeg is None:
                continue
            yield (
                f"--{MJPEG_BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                + jpeg
                + b"\r\n"
            )

    def _infer_loop(self) -> None:
        while not self._stop.wait(self._interval):
            with self._frame_lock:
                frame = None if self._latest is None else self._latest.copy()
            if frame is None:
                continue
            try:
                with self._app.app_context():
                    detections = run_inference(self._algo_ids, frame)
            except Exception as exc:  # noqa: BLE001 - 单次推理失败不停止取流
                traceback.print_exc()
                # 推理错误与取流错误分开记录：推理成功不能清掉取流错误，否则错误会每轮翻转、界面闪烁
                with self._state_lock:
                    self._state["inferError"] = f"推理失败：{exc}"
                continue
            height, width = frame.shape[:2]
            with self._state_lock:
                self._state.update(
                    inferError=None,
                    detections=detections,
                    frameWidth=int(width),
                    frameHeight=int(height),
                    updatedAt=time.strftime("%Y-%m-%d %H:%M:%S"),
                    inferCount=self._state["inferCount"] + 1,
                )
            # 命中目标时保存这一帧与目标信息（节流，避免每条推理都落库）
            if detections:
                now = time.monotonic()
                if now - self._last_save >= self._save_interval:
                    self._last_save = now
                    jpeg = None
                    with self._frame_lock:
                        jpeg = self._last_jpeg
                    if jpeg is None:
                        jpeg = _encode_display_jpeg(frame)
                    if jpeg:
                        try:
                            with self._app.app_context():
                                detection.save_record(
                                    self._tenant, self._source_id, self._source_name, jpeg,
                                    int(width), int(height), detections, self._algo_ids,
                                )
                        except Exception:  # noqa: BLE001 - 记录失败不影响取流
                            traceback.print_exc()


def _encode_display_jpeg(frame: np.ndarray) -> bytes | None:
    """显示用 JPEG 字节（超宽时缩小；检测框使用归一化坐标，缩放不影响叠加位置）。"""
    import cv2

    height, width = frame.shape[:2]
    if width > DISPLAY_MAX_WIDTH:
        scale = DISPLAY_MAX_WIDTH / width
        frame = cv2.resize(frame, (DISPLAY_MAX_WIDTH, max(1, int(height * scale))), interpolation=cv2.INTER_AREA)
    ok_encode, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return buffer.tobytes() if ok_encode else None


_WORKERS: dict[str, VideoWorker] = {}
_HLS: dict[str, video_hls.HlsProcess] = {}
_WORKERS_LOCK = threading.Lock()


def _start_worker(app, source: dict[str, Any], algo_ids: list[str]) -> bool:
    """启动取流任务。配置完全相同且仍在运行时直接复用（幂等），返回 False 表示复用了已有任务。"""
    source_id = str(source["id"])
    # 展示与推理共用 ffmpeg 的帧：摄像头只建立一路 RTSP 会话（同时开两路会丢包、解码错误）。
    # 没有 ffmpeg 时退回 OpenCV 单路取流（此时没有 HLS，只能用图片流）。
    hls = video_hls.HlsProcess(source_id, _stream_url(source)) if video_hls.resolve_ffmpeg() else None
    worker = VideoWorker(app, source_id, _stream_url(source), int(source["frame_interval_ms"]), algo_ids,
                         hls=hls, tenant=str(source.get("tenant_id") or "000000"),
                         source_name=str(source.get("name") or ""))
    with _WORKERS_LOCK:
        existing = _WORKERS.get(source_id)
        if existing is not None and existing.key == worker.key and not existing.stopping:
            return False
        previous_hls = _HLS.pop(source_id, None)
        previous = _WORKERS.pop(source_id, None)
        _WORKERS[source_id] = worker
        _HLS[source_id] = hls
    if previous is not None:
        previous.stop()
    if previous_hls is not None:
        previous_hls.stop()
    worker.start()
    hls.start()
    return True


def _stop_worker(source_id: str) -> bool:
    with _WORKERS_LOCK:
        worker = _WORKERS.pop(str(source_id), None)
        hls = _HLS.pop(str(source_id), None)
    if hls is not None:
        hls.stop()
    if worker is None:
        return False
    worker.stop()
    return True


# --------------------------------------------------------------------------- #
# 视频源 CRUD
# --------------------------------------------------------------------------- #
@bp.get("/algorithm/video/list")
def video_list():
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
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_video_source WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_video_source WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    return page([_vo(r) for r in rows], total)


@bp.get("/algorithm/video/options")
def video_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_video_source WHERE tenant_id=%s AND status='0' ORDER BY order_num ASC, name ASC",
        (tenant_id(),),
    )
    return ok([_vo(r) for r in rows])


@bp.get("/algorithm/video/<video_id>")
def video_get(video_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_video_source WHERE id=%s AND tenant_id=%s", (video_id, tenant_id()))
    if not row:
        return fail("视频源不存在", 400)
    return ok(_vo(row))


def _validate_source(data: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """校验并规范化视频源配置；返回 (规范化数据, 错误信息)。"""
    name = (data.get("name") or "").strip()
    if not name:
        return None, "视频源名称不能为空"
    source_type = (data.get("sourceType") or "").strip()
    if source_type not in SOURCE_TYPES:
        return None, "取流方式无效"
    try:
        interval = int(data.get("frameIntervalMs"))
    except (TypeError, ValueError):
        return None, "抽帧间隔必须为整数（毫秒）"
    if interval < MIN_INTERVAL_MS or interval > MAX_INTERVAL_MS:
        return None, f"抽帧间隔需在 {MIN_INTERVAL_MS}～{MAX_INTERVAL_MS} 毫秒之间"
    normalized: dict[str, Any] = {
        "name": name,
        "source_type": source_type,
        "frame_interval_ms": interval,
        "status": data.get("status") or "0",
        "order_num": int(data.get("orderNum") or 0),
        "main_url": None,
        "sub_url": None,
        "stream_type": None,
    }
    if source_type == "rtsp":
        main_url = (data.get("mainUrl") or "").strip()
        sub_url = (data.get("subUrl") or "").strip()
        stream_type = (data.get("streamType") or "").strip()
        if stream_type not in STREAM_TYPES:
            return None, "请选择取流的码流类型（主码流或子码流）"
        if not main_url and not sub_url:
            return None, "请至少填写主码流或子码流地址"
        if stream_type == "main" and not main_url:
            return None, "选择了主码流，但未填写主码流地址"
        if stream_type == "sub" and not sub_url:
            return None, "选择了子码流，但未填写子码流地址"
        for url in (main_url, sub_url):
            if url and not url.lower().startswith(ALLOWED_URL_PREFIXES):
                return None, "码流地址必须以 rtsp://、rtmp://、http:// 或 https:// 开头（中转/转发地址同样可用）"
        normalized.update(main_url=main_url or None, sub_url=sub_url or None, stream_type=stream_type)
    return normalized, None


@bp.post("/algorithm/video")
def video_add():
    if r := _require_login():
        return r
    data, error = _validate_source(request.get_json(silent=True) or {})
    if error:
        return fail(error, 400)
    if query_one("SELECT id FROM yolo_video_source WHERE name=%s AND tenant_id=%s", (data["name"], tenant_id())):
        return fail("视频源名称已存在", 400)
    execute(
        "INSERT INTO yolo_video_source(id,tenant_id,name,source_type,main_url,sub_url,stream_type,frame_interval_ms,"
        "status,order_num,create_by,create_time) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
        (next_id(), tenant_id(), data["name"], data["source_type"], data["main_url"], data["sub_url"],
         data["stream_type"], data["frame_interval_ms"], data["status"], data["order_num"],
         (current_user() or {}).get("sub")),
    )
    return ok()


@bp.put("/algorithm/video")
def video_update():
    if r := _require_login():
        return r
    body = request.get_json(silent=True) or {}
    video_id = str(body.get("id") or "")
    if not video_id or not query_one("SELECT id FROM yolo_video_source WHERE id=%s AND tenant_id=%s", (video_id, tenant_id())):
        return fail("视频源不存在", 400)
    data, error = _validate_source(body)
    if error:
        return fail(error, 400)
    if query_one("SELECT id FROM yolo_video_source WHERE name=%s AND tenant_id=%s AND id<>%s",
                 (data["name"], tenant_id(), video_id)):
        return fail("视频源名称已存在", 400)
    execute(
        "UPDATE yolo_video_source SET name=%s,source_type=%s,main_url=%s,sub_url=%s,stream_type=%s,"
        "frame_interval_ms=%s,status=%s,order_num=%s,update_by=%s,update_time=NOW() WHERE id=%s",
        (data["name"], data["source_type"], data["main_url"], data["sub_url"], data["stream_type"],
         data["frame_interval_ms"], data["status"], data["order_num"],
         (current_user() or {}).get("sub"), video_id),
    )
    # 配置变化后取流线程使用的是旧地址/间隔，直接停止，由首页重新启动
    _stop_worker(video_id)
    return ok()


@bp.delete("/algorithm/video/<ids>")
def video_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("视频源ID不能为空", 400)
    ph = ",".join(["%s"] * len(id_list))
    rows = query_all(f"SELECT id FROM yolo_video_source WHERE id IN ({ph}) AND tenant_id=%s", tuple(id_list + [tenant_id()]))
    if len(rows) != len(set(id_list)):
        return fail("部分视频源不存在或无权删除", 400)
    for source_id in id_list:
        _stop_worker(source_id)
    execute(f"DELETE FROM yolo_video_source WHERE id IN ({ph})", tuple(id_list))
    return ok()


# --------------------------------------------------------------------------- #
# 取流推理控制（仅 rtsp 视频源由服务端取流）
# --------------------------------------------------------------------------- #
@bp.post("/algorithm/video/<video_id>/start")
def video_start(video_id: str):
    if r := _require_login():
        return r
    source = query_one("SELECT * FROM yolo_video_source WHERE id=%s AND tenant_id=%s", (video_id, tenant_id()))
    if not source:
        return fail("视频源不存在", 400)
    if source.get("source_type") != "rtsp":
        return fail("本地摄像头由首页浏览器取流，无需服务端启动", 400)
    if not _stream_url(source):
        return fail("所选码流未配置地址", 400)
    body = request.get_json(silent=True) or {}
    algo_ids = [str(x) for x in (body.get("algorithmIds") or []) if str(x).strip()]
    if not algo_ids:
        return fail("请至少选择一个算法", 400)
    found = query_all(
        f"SELECT id FROM yolo_algorithm_config WHERE id IN ({','.join(['%s'] * len(algo_ids))})", tuple(algo_ids)
    )
    if not found:
        return fail("所选算法不存在", 400)
    _start_worker(current_app._get_current_object(), source, algo_ids)
    return ok()


@bp.post("/algorithm/video/<video_id>/stop")
def video_stop(video_id: str):
    if r := _require_login():
        return r
    # 记录调用来源，便于确认是页面卸载、按钮还是其他页面触发的停止
    reason = request.headers.get("X-Stop-Reason", "")
    print(
        f"[video] stop video_id={video_id} reason={reason or '未标记'} "
        f"ua={request.headers.get('User-Agent', '')[:60]} ref={request.headers.get('Referer', '')}",
        flush=True,
    )
    stopped = _stop_worker(video_id)
    return ok({"stopped": stopped})


@bp.get("/algorithm/video/<video_id>/state")
def video_state(video_id: str):
    if r := _require_login():
        return r
    with _WORKERS_LOCK:
        worker = _WORKERS.get(str(video_id))
        hls = _HLS.get(str(video_id))
    if worker is None:
        return ok({"running": False, "error": None, "inferError": None, "detections": [], "frameWidth": 0,
                   "frameHeight": 0, "updatedAt": None, "inferCount": 0, "hlsReady": False, "hlsFatal": False,
                   "hlsError": None})
    state = worker.snapshot()
    state.update(hls.status() if hls is not None else
                 {"hlsReady": False, "hlsFatal": True, "hlsError": "未启动 HLS"})
    return ok(state)


def _hls_authorized() -> bool:
    """<video>/hls.js 无法携带 Authorization 头，HLS 资源额外接受 ?token=。"""
    if current_user():
        return True
    token = request.args.get("token") or ""
    return bool(token and decode_token(token))


@bp.get("/algorithm/video/<video_id>/hls/<name>")
def video_hls_file(video_id: str, name: str):
    if not _hls_authorized():
        return fail("未登录", 401)
    # 只允许访问该视频源目录下的单个文件，防止路径穿越
    safe = Path(name).name
    if safe != name:
        return fail("文件名无效", 400)
    with _WORKERS_LOCK:
        hls = _HLS.get(str(video_id))
    if hls is None:
        return fail("该视频源未在取流", 400)
    path = hls.directory / safe
    if not path.is_file():
        return fail("分片不存在或已过期", 404)
    if safe.endswith(".m3u8"):
        text = path.read_text(encoding="utf-8", errors="replace")
        body = video_hls.rewrite_playlist(text, request.args.get("token") or "")
        return Response(body, mimetype=video_hls.media_type(safe), headers={"Cache-Control": "no-store"})
    return send_file(path, mimetype=video_hls.media_type(safe), conditional=True, max_age=5)


@bp.get("/algorithm/video/<video_id>/stream")
def video_stream(video_id: str):
    """MJPEG 实时画面。<img> 无法携带 Authorization 头，因此这里额外接受 ?token= 查询参数。"""
    token = request.args.get("token") or ""
    if not (current_user() or (token and decode_token(token))):
        return fail("未登录", 401)
    with _WORKERS_LOCK:
        worker = _WORKERS.get(str(video_id))
    if worker is None:
        return fail("该视频源未在取流", 400)
    return Response(
        worker.mjpeg_frames(),
        mimetype=f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}",
        headers={"Cache-Control": "no-store"},
    )
