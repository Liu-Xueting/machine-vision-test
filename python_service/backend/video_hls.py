"""RTSP -> HLS 转封装（ffmpeg 子进程 + hls.js 播放）。

为什么不用 `-c copy`：copy 只能在关键帧处切分，摄像头 GOP 常为 4 秒，导致每个分片 4 秒、
直播延迟 8 秒以上。这里改为重编码并强制每秒一个关键帧，分片稳定为 1 秒，延迟约 2 秒。

ffmpeg 路径：环境变量 FFMPEG_BIN > PATH 中的 ffmpeg。
编码器：环境变量 YOLO_HLS_ENCODER（默认 libx264；GPU 可用 h264_nvenc）。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import quote

PLAYLIST = "index.m3u8"
INIT_SEGMENT = "init.mp4"
SEGMENT_SECONDS = float(os.environ.get("YOLO_HLS_SEGMENT_SECONDS", "1"))
# 直播窗口：保留 20 个分片（约 20 秒历史）。窗口过小（如 6）时，播放器稍有落后
# 就会请求到已删除的分片，触发致命错误后黑屏。
LIST_SIZE = int(os.environ.get("YOLO_HLS_LIST_SIZE", "20"))
MAX_WIDTH = int(os.environ.get("YOLO_HLS_MAX_WIDTH", "1920"))
RESTART_SECONDS = 2
START_TIMEOUT_SECONDS = int(os.environ.get("YOLO_HLS_START_TIMEOUT_SECONDS", "12"))
# 供显示与推理共用的 JPEG 帧（从 ffmpeg 的 image2pipe 输出解析），避免为取帧再开一路 RTSP
FRAME_FPS = int(os.environ.get("YOLO_HLS_FRAME_FPS", "15"))
FRAME_WIDTH = int(os.environ.get("YOLO_HLS_FRAME_WIDTH", "1280"))

_MEDIA_TYPES = {
    ".m3u8": "application/vnd.apple.mpegurl",
    ".m4s": "video/iso.segment",
    ".mp4": "video/mp4",
    ".ts": "video/mp2t",
}


def hls_root() -> Path:
    base = os.environ.get("TMPDIR") or tempfile.gettempdir()
    return Path(base) / "video-hls"


def media_type(name: str) -> str:
    return _MEDIA_TYPES.get(Path(name).suffix.lower(), "application/octet-stream")


def resolve_ffmpeg() -> str | None:
    configured = os.environ.get("FFMPEG_BIN", "").strip()
    if configured:
        return configured if Path(configured).is_file() else None
    return shutil.which("ffmpeg")


def _encoder_args(encoder: str, fps: int) -> list[str]:
    """编码参数：每秒一个关键帧保证分片可切；用画质优先的设置，避免发糊。"""
    gop = max(1, int(round(fps * SEGMENT_SECONDS)))
    # 峰值码率上限：720p 建议 4000k～6000k，1080p 建议 6000k～8000k
    bitrate = os.environ.get("YOLO_HLS_BITRATE", "6000k")
    crf = os.environ.get("YOLO_HLS_CRF", "20")
    if encoder == "h264_nvenc":
        # p1 是 NVENC 最低画质档（会造成明显发糊），p4 起画质才正常；
        # vbr + cq 按质量编码，比 cbr 固定码率在静态画面清晰得多
        return [
            "-c:v", "h264_nvenc", "-preset", "p4", "-tune", "ll", "-rc", "vbr",
            "-cq", crf, "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", bitrate,
            "-g", str(gop), "-keyint_min", str(gop), "-profile:v", "high",
        ]
    return [
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
        "-crf", crf, "-maxrate", bitrate, "-bufsize", bitrate,
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
    ]


_ENCODER_CACHE: str | None = None
_ENCODER_WARN: str | None = None


def resolve_encoder() -> str:
    """解析实际使用的编码器：配置为 h264_nvenc 但本机不可用时自动回退 libx264。

    NVENC 初始化失败会让 ffmpeg 立刻退出并被监督线程反复重启，所以先在启动前做一次
    极短的试编码探测，避免整条 HLS 链路不可用。
    """
    global _ENCODER_CACHE, _ENCODER_WARN
    configured = os.environ.get("YOLO_HLS_ENCODER", "libx264").strip() or "libx264"
    if configured != "h264_nvenc":
        return configured
    if _ENCODER_CACHE is not None:
        return _ENCODER_CACHE
    ffmpeg = resolve_ffmpeg()
    usable = False
    if ffmpeg:
        try:
            # 用与正式启动完全相同的参数试编码：任何不支持的选项（如新旧版本 preset 差异）
            # 都会在这里暴露，而不是等到取流时才反复失败
            probe = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", "nullsrc=s=640x360:d=0.2", *_encoder_args("h264_nvenc", 25), "-f", "null", "-"],
                capture_output=True, timeout=25,
            )
            usable = probe.returncode == 0
        except Exception:  # noqa: BLE001
            usable = False
    _ENCODER_CACHE = "h264_nvenc" if usable else "libx264"
    if not usable:
        _ENCODER_WARN = "h264_nvenc 不可用（未检测到可用的 NVIDIA 编码器），已自动回退 libx264"
    return _ENCODER_CACHE


def encoder_warning() -> str | None:
    return _ENCODER_WARN


class HlsProcess:
    """单个视频源的 HLS 产物管理：启动 ffmpeg、监控退出并自动重启、暴露播放列表路径。"""

    def __init__(self, source_id: str, url: str) -> None:
        self._source_id = str(source_id)
        self._url = url
        # 每个实例使用独立目录：同一视频源被重复启动时，旧实例 stop() 不会删掉新实例的目录
        self._dir = hls_root() / f"{self._source_id}-{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._stderr: deque[str] = deque(maxlen=20)
        self._fatal: str | None = None
        self._thread: threading.Thread | None = None
        self._ready_cache = (0.0, False)
        # 最新一帧 JPEG（由 ffmpeg 的 image2pipe 输出解析），供画面显示与推理共用
        self._jpeg_lock = threading.Lock()
        self._jpeg_cond = threading.Condition(self._jpeg_lock)
        self._jpeg: bytes | None = None
        self._jpeg_seq = 0

    @property
    def directory(self) -> Path:
        return self._dir

    def start(self) -> None:
        ffmpeg = resolve_ffmpeg()
        if ffmpeg is None:
            self._fatal = "未找到 ffmpeg，请安装或在环境中设置 FFMPEG_BIN"
            return
        resolve_encoder()  # 提前确定编码器（必要时回退），避免启动后才失败
        warning = encoder_warning()
        if warning:
            self._stderr.append(warning)
        # 清理该视频源的历史目录（上次进程崩溃残留），只保留本实例使用的目录
        for old in hls_root().glob(f"{self._source_id}-*"):
            if old != self._dir:
                shutil.rmtree(old, ignore_errors=True)
        shutil.rmtree(self._dir, ignore_errors=True)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(target=self._supervise, args=(ffmpeg,),
                                         name=f"video-hls-{self._source_id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            proc = self._proc
        _terminate(proc)
        if self._thread is not None:
            self._thread.join(timeout=5)
        shutil.rmtree(self._dir, ignore_errors=True)

    def _supervise(self, ffmpeg: str) -> None:
        while not self._stop.is_set():
            cmd = self._build_cmd(ffmpeg)
            # 每轮都确保目录存在：目录可能被外部清理（磁盘清理、旧实例 rmtree），
            # 缺失时 Popen(cwd=...) 会直接报 ENOENT。
            self._dir.mkdir(parents=True, exist_ok=True)
            # 每次启动清空旧产物：ffmpeg 的序号总是从 0 开始，若保留旧分片会出现重名与重复条目，
            # 反倒让播放器状态错乱。重启期间的短暂中断由前端播放器自动重连恢复。
            for old in self._dir.glob("*"):
                try:
                    old.unlink()
                except OSError:
                    pass
            try:
                proc = subprocess.Popen(
                    cmd, cwd=str(self._dir), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    bufsize=0,
                )
                self._fatal = None  # 启动成功后清除历史错误，允许后续状态自愈
            except Exception as exc:  # noqa: BLE001
                # 不再永久放弃：记录原因后等待重试（如目录被清理、ffmpeg 临时不可用）
                self._fatal = f"启动 ffmpeg 失败：{exc}"
                self._stop.wait(RESTART_SECONDS)
                continue
            with self._lock:
                self._proc = proc
            # stdout 是 MJPEG 帧流（二进制），必须单独线程解析；stderr 是文本日志
            frame_reader = threading.Thread(
                target=self._read_frames, args=(proc.stdout,), name=f"hls-frames-{self._source_id}", daemon=True
            )
            log_reader = threading.Thread(
                target=self._read_logs, args=(proc.stderr,), name=f"hls-logs-{self._source_id}", daemon=True
            )
            frame_reader.start()
            log_reader.start()
            # 启动看门狗：RTSP 不可达时 ffmpeg 会长时间静默等待，这里超时即终止并重试，
            # 让界面能拿到明确原因，而不是永远“连接中”。
            stall_deadline = time.monotonic() + START_TIMEOUT_SECONDS
            while not self._stop.is_set() and proc.poll() is None:
                if self.ready():
                    break
                if time.monotonic() >= stall_deadline:
                    self._stderr.append(
                        f"连接视频流超时（{START_TIMEOUT_SECONDS} 秒内未产生画面）："
                        "请确认运行服务的机器能访问该地址"
                    )
                    _terminate(proc)
                    break
                self._stop.wait(0.5)
            log_reader.join(timeout=2)
            proc.wait()
            with self._lock:
                self._proc = None
            if self._stop.is_set():
                return
            # 异常退出（网络中断、摄像头重启）后自动重连
            self._stop.wait(RESTART_SECONDS)

    def latest_jpeg(self) -> tuple[int, bytes | None]:
        """返回 (帧序号, JPEG 字节)，供显示与推理读取。"""
        with self._jpeg_lock:
            return self._jpeg_seq, self._jpeg

    def wait_jpeg(self, last_seq: int, timeout: float = 1.0) -> tuple[int, bytes | None]:
        with self._jpeg_cond:
            self._jpeg_cond.wait_for(lambda: self._stop.is_set() or self._jpeg_seq != last_seq, timeout=timeout)
            return self._jpeg_seq, self._jpeg

    def _read_logs(self, stream) -> None:
        """读取 ffmpeg stderr（二进制），解码后写入环形缓冲，供界面显示原因。"""
        for raw in iter(stream.readline, b""):
            if self._stop.is_set():
                break
            line = raw.decode("utf-8", "replace").strip()
            if line:
                self._stderr.append(line)

    def _read_frames(self, stream) -> None:
        """从 ffmpeg stdout 解析 JPEG（SOI 0xFFD8 ... EOI 0xFFD9），只保留最新一帧。"""
        buf = b""
        while not self._stop.is_set():
            chunk = stream.read(65536)
            if not chunk:
                break
            buf += chunk
            while True:
                start = buf.find(b"\xff\xd8")
                if start < 0:
                    buf = b""
                    break
                end = buf.find(b"\xff\xd9", start + 2)
                if end < 0:
                    buf = buf[start:]
                    break
                jpeg = buf[start:end + 2]
                buf = buf[end + 2:]
                with self._jpeg_cond:
                    self._jpeg = jpeg
                    self._jpeg_seq += 1
                    self._jpeg_cond.notify_all()

    def _build_cmd(self, ffmpeg: str) -> list[str]:
        # 全部使用相对文件名，配合 cwd=输出目录：ffmpeg 会把 fMP4 的 init 段写到进程工作目录，
        # 用相对名 + cwd 才能保证 init.mp4 与分片落在同一目录，且播放列表里的 URI 保持相对。
        return [
            ffmpeg, "-hide_banner", "-loglevel", "error",
            "-rtsp_transport", "tcp",
            # 低延迟：关闭多余缓冲、减小探测与解码前的等待，减少首帧与整体延迟
            "-fflags", "nobuffer",
            "-flags", "low_delay",
            "-probesize", "32768",
            "-analyzeduration", "0",
            "-i", self._url,
            "-an",
            # 分辨率上限（子码流本来较小，不做放大）
            "-vf", f"scale='min({MAX_WIDTH},iw)':-2",
            *_encoder_args(resolve_encoder(), 25),
            "-f", "hls",
            "-hls_time", str(SEGMENT_SECONDS),
            "-hls_list_size", str(LIST_SIZE),
            "-hls_segment_type", "fmp4",
            "-hls_fmp4_init_filename", INIT_SEGMENT,
            "-hls_flags", "delete_segments+independent_segments+omit_endlist",
            "-hls_segment_filename", "seg_%05d.m4s",
            PLAYLIST,
            # 第二路输出：把同一路输入解码成低帧率 JPEG 写到 stdout，供页面显示与推理共用，
            # 这样摄像头只需要建立一路 RTSP 会话（同时开两路会导致丢包与解码错误）。
            "-map", "0:v",
            "-vf", f"fps={FRAME_FPS},scale='min({FRAME_WIDTH},iw)':-2",
            "-c:v", "mjpeg", "-q:v", "3",
            "-f", "image2pipe", "-",
        ]

    def ready(self) -> bool:
        """播放列表已生成且包含分片。带 200ms 缓存，供状态轮询频繁调用。"""
        now = time.monotonic()
        stamp, value = self._ready_cache
        if now - stamp < 0.2:
            return value
        playlist = self._dir / PLAYLIST
        try:
            text = playlist.read_text(encoding="utf-8", errors="replace") if playlist.is_file() else ""
            value = "seg_" in text
        except OSError:
            value = False
        self._ready_cache = (now, value)
        return value

    def status(self) -> dict[str, Any]:
        """hlsFatal 仅在无法恢复时（如未安装 ffmpeg）为真；瞬时 stderr 只作为提示。"""
        ready = self.ready()
        return {
            "hlsReady": ready,
            "hlsFatal": bool(self._fatal),
            # 已经出画面时不再把历史 stderr 当作错误，避免界面显示过期提示
            "hlsError": self._fatal or (None if ready else (self._stderr[-1] if self._stderr else None)),
            "hlsEncoder": resolve_encoder(),
        }


def _terminate(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _with_token(name: str, token: str) -> str:
    if not token:
        return name
    sep = "&" if "?" in name else "?"
    return f"{name}{sep}token={quote(token)}"


def rewrite_playlist(text: str, token: str) -> str:
    """给播放列表中的分片与 init 段追加 token。

    浏览器的 HLS 请求（hls.js 或 Safari 原生）无法携带 Authorization 头，且相对地址不会
    继承播放列表的查询参数，所以在这里把 token 写进每个子资源 URI。
    """
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if 'URI="' in line:
                line = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{_with_token(m.group(1), token)}"', line)
            lines.append(line)
        else:
            lines.append(_with_token(line, token))
    # 不要注入 EXT-X-START：它的 TIME-OFFSET 是“起播位置”，在直播列表里会让播放器
    # 每次刷新播放列表都往回跳，表现为反复请求旧分片、画面卡顿闪烁。
    return "\n".join(lines) + "\n"
