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
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import quote

PLAYLIST = "index.m3u8"
INIT_SEGMENT = "init.mp4"
SEGMENT_SECONDS = float(os.environ.get("YOLO_HLS_SEGMENT_SECONDS", "1"))
LIST_SIZE = int(os.environ.get("YOLO_HLS_LIST_SIZE", "6"))
MAX_WIDTH = int(os.environ.get("YOLO_HLS_MAX_WIDTH", "1280"))
RESTART_SECONDS = 2
START_TIMEOUT_SECONDS = int(os.environ.get("YOLO_HLS_START_TIMEOUT_SECONDS", "12"))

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


def _encoder_args(fps: int) -> list[str]:
    """编码参数：强制每秒一个关键帧，保证 1 秒分片成为可能。"""
    encoder = os.environ.get("YOLO_HLS_ENCODER", "libx264").strip() or "libx264"
    gop = max(1, int(round(fps * SEGMENT_SECONDS)))
    common = ["-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-b:v", "1500k",
              "-maxrate", "1800k", "-bufsize", "3000k"]
    if encoder == "h264_nvenc":
        # p1=最快，ll=低延迟，cbr 保证码率稳定
        return ["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-rc", "cbr", *common]
    return ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", *common]


class HlsProcess:
    """单个视频源的 HLS 产物管理：启动 ffmpeg、监控退出并自动重启、暴露播放列表路径。"""

    def __init__(self, source_id: str, url: str) -> None:
        self._source_id = str(source_id)
        self._url = url
        self._dir = hls_root() / self._source_id
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._stderr: deque[str] = deque(maxlen=20)
        self._fatal: str | None = None
        self._thread: threading.Thread | None = None
        self._ready_cache = (0.0, False)

    @property
    def directory(self) -> Path:
        return self._dir

    def start(self) -> None:
        ffmpeg = resolve_ffmpeg()
        if ffmpeg is None:
            self._fatal = "未找到 ffmpeg，请安装或在环境中设置 FFMPEG_BIN"
            return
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
            # 重启前清空旧产物，避免旧分片与新媒体序列号混在一起
            for old in self._dir.glob("*"):
                try:
                    old.unlink()
                except OSError:
                    pass
            try:
                proc = subprocess.Popen(
                    cmd, cwd=str(self._dir), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                )
            except Exception as exc:  # noqa: BLE001
                self._fatal = f"启动 ffmpeg 失败：{exc}"
                return
            with self._lock:
                self._proc = proc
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
            for line in proc.stderr or []:  # type: ignore[union-attr]
                if self._stop.is_set():
                    break
                line = line.strip()
                if line:
                    self._stderr.append(line)
            proc.wait()
            with self._lock:
                self._proc = None
            if self._stop.is_set():
                return
            # 异常退出（网络中断、摄像头重启）后自动重连
            self._stop.wait(RESTART_SECONDS)

    def _build_cmd(self, ffmpeg: str) -> list[str]:
        # 全部使用相对文件名，配合 cwd=输出目录：ffmpeg 会把 fMP4 的 init 段写到进程工作目录，
        # 用相对名 + cwd 才能保证 init.mp4 与分片落在同一目录，且播放列表里的 URI 保持相对。
        return [
            ffmpeg, "-hide_banner", "-loglevel", "error",
            "-rtsp_transport", "tcp",
            "-i", self._url,
            "-an",
            # 分辨率上限（子码流本来较小，不做放大）
            "-vf", f"scale='min({MAX_WIDTH},iw)':-2",
            *_encoder_args(25),
            "-f", "hls",
            "-hls_time", str(SEGMENT_SECONDS),
            "-hls_list_size", str(LIST_SIZE),
            "-hls_segment_type", "fmp4",
            "-hls_fmp4_init_filename", INIT_SEGMENT,
            "-hls_flags", "delete_segments+independent_segments+omit_endlist",
            "-hls_segment_filename", "seg_%05d.m4s",
            PLAYLIST,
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
        return {
            "hlsReady": self.ready(),
            "hlsFatal": bool(self._fatal),
            "hlsError": self._fatal or (self._stderr[-1] if self._stderr else None),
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
    has_start = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if 'URI="' in line:
                line = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{_with_token(m.group(1), token)}"', line)
            if line.startswith("#EXT-X-START"):
                has_start = True
            lines.append(line)
        else:
            lines.append(_with_token(line, token))
    if not has_start and lines and lines[0].startswith("#EXTM3U"):
        # 提示播放器从直播边缘前 2 秒开始，减少首帧等待
        lines.insert(1, "#EXT-X-START:TIME-OFFSET=-2.0")
    return "\n".join(lines) + "\n"
