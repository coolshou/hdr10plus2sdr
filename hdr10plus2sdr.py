#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QSignalBlocker, Qt, QThread, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QIcon, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".m4v", ".ts", ".m2ts", ".webm"}
MAX_CONCURRENT_CONVERSIONS = 4

GPU_ENCODER_SPECS = [
    ("h264_nvenc", "NVIDIA NVENC (h264_nvenc)"),
    ("h264_qsv", "Intel QSV (h264_qsv)"),
    ("h264_amf", "AMD AMF (h264_amf)"),
    ("h264_vaapi", "VAAPI (h264_vaapi)"),
    ("h264_videotoolbox", "Apple VideoToolbox (h264_videotoolbox)"),
]

PREFERRED_TONEMAP_ORDER = [
    "bt2390",
    "hable",
    "mobius",
    "reinhard",
    "linear",
    "gamma",
    "clip",
]


def get_resource_path(relative_path: str) -> Path:
    """Resolve bundled or workspace resource path."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass))
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent)
    candidates.append(Path(__file__).resolve().parent)
    candidates.append(Path.cwd())

    for base in candidates:
        candidate = base / relative_path
        if candidate.is_file():
            return candidate
    return candidates[0] / relative_path


def get_app_icon() -> QIcon:
    """Load the application icon, preferring the Windows .ico on win32."""
    icon_paths = (
        ("image/hdr10p2sdr.ico", "image/hdr10p2sdr.png")
        if sys.platform == "win32"
        else ("image/hdr10p2sdr.png", "image/hdr10p2sdr.ico")
    )
    for rel_path in icon_paths:
        path = get_resource_path(rel_path)
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


def _set_windows_app_id(app_id: str) -> None:
    """Set Windows AppUserModelID so the taskbar uses the app's custom icon."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def get_ffmpeg_executable(name: str) -> str:
    """Resolve ffmpeg/ffprobe path, using ffmpeg/bin/ on Windows."""
    if sys.platform == "win32":
        app_dir = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent
        )
        exe_name = name if name.lower().endswith(".exe") else f"{name}.exe"
        for base in (app_dir, Path.cwd()):
            candidate = base / "ffmpeg" / "bin" / exe_name
            if candidate.is_file():
                return str(candidate)
        return str(app_dir / "ffmpeg" / "bin" / exe_name)
    return name


def detect_gpu_encoders() -> list[tuple[str, str]]:
    """Detect working FFmpeg GPU H.264 hardware encoders on the current machine."""
    ffmpeg_exe = get_ffmpeg_executable("ffmpeg")
    try:
        enc_res = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        supported_output = enc_res.stdout
    except Exception:
        return []

    available: list[tuple[str, str]] = []
    for enc_id, label in GPU_ENCODER_SPECS:
        if enc_id not in supported_output:
            continue

        if enc_id == "h264_vaapi":
            if not os.path.exists("/dev/dri/renderD128"):
                continue
            probe_cmd = [
                ffmpeg_exe,
                "-hide_banner",
                "-loglevel",
                "error",
                "-vaapi_device",
                "/dev/dri/renderD128",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.1",
                "-frames:v",
                "1",
                "-vf",
                "format=nv12,hwupload",
                "-c:v",
                enc_id,
                "-f",
                "null",
                "-",
            ]
        else:
            probe_cmd = [
                ffmpeg_exe,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.1",
                "-frames:v",
                "1",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                enc_id,
                "-f",
                "null",
                "-",
            ]

        try:
            probe_res = subprocess.run(
                probe_cmd,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if probe_res.returncode == 0:
                available.append((enc_id, label))
        except Exception:
            continue

    return available


def _sort_tonemap_algos(algos: list[str]) -> list[str]:
    order_index = {name: idx for idx, name in enumerate(PREFERRED_TONEMAP_ORDER)}
    return sorted(
        dict.fromkeys(algos),
        key=lambda name: (order_index.get(name, len(order_index)), name),
    )


def parse_tonemap_filter_algorithms(filter_name: str) -> list[str]:
    """Query FFmpeg filter help to list supported tonemap algorithm names."""
    ffmpeg_exe = get_ffmpeg_executable("ffmpeg")
    try:
        res = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-h", f"filter={filter_name}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return []
    except Exception:
        return []

    algos: list[str] = []
    in_tonemap_enum = False
    for line in res.stdout.splitlines():
        if re.match(r"^\s{1,4}tonemap\s+<", line):
            in_tonemap_enum = True
            continue
        if in_tonemap_enum:
            if re.match(r"^\s{5,}[a-zA-Z0-9_]+\s+\d+", line):
                name = line.strip().split()[0]
                if name != "none" and name not in algos:
                    algos.append(name)
            elif line.strip():
                break
    return algos


def detect_tonemap_support(has_qsv: bool = False) -> dict:
    """Detect supported tonemap curves for CPU filter and OpenCL+QSV."""
    cpu_algos = _sort_tonemap_algos(parse_tonemap_filter_algorithms("tonemap"))
    opencl_algos = _sort_tonemap_algos(
        parse_tonemap_filter_algorithms("tonemap_opencl")
    )

    opencl_qsv_ok = False
    if has_qsv and opencl_algos:
        ffmpeg_exe = get_ffmpeg_executable("ffmpeg")
        probe_algo = "bt2390" if "bt2390" in opencl_algos else opencl_algos[0]
        probe_cmd = [
            ffmpeg_exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-init_hw_device",
            "qsv=hw",
            "-filter_hw_device",
            "hw",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=256x256:d=0.1",
            "-frames:v",
            "1",
            "-vf",
            (
                "format=nv12,hwupload=extra_hw_frames=64,"
                "hwmap=derive_device=opencl,"
                f"tonemap_opencl=tonemap={probe_algo}:desat=0:t=bt709:m=bt709:p=bt709:r=tv:format=nv12,"
                "hwmap=derive_device=qsv:reverse=1"
            ),
            "-c:v",
            "h264_qsv",
            "-f",
            "null",
            "-",
        ]
        try:
            res = subprocess.run(
                probe_cmd,
                capture_output=True,
                text=True,
                timeout=5,
            )
            opencl_qsv_ok = res.returncode == 0
        except Exception:
            opencl_qsv_ok = False

    return {
        "cpu": cpu_algos,
        "opencl": opencl_algos,
        "opencl_qsv_ok": opencl_qsv_ok,
    }


def probe_video_hdr10plus(filepath: str) -> tuple[bool, float, str]:
    """
    Uses ffprobe to check if a video is HDR10+ and retrieves its duration.
    Returns: (is_hdr10plus, duration_sec, reason_or_details)
    """
    cmd = [
        get_ffmpeg_executable("ffprobe"),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-show_frames",
        "-read_intervals",
        "%+#1",  # Read only the first frame to inspect side_data quickly
        filepath,
    ]
    # print("cmd: %s" % ' '.join(cmd))
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, check=True, timeout=15
        )
        data = json.loads(result.stdout)
    except Exception as exc:
        return False, 0.0, f"ffprobe error: {exc}"

    duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    streams = data.get("streams", [])
    video_stream = next(
        (s for s in streams if s.get("codec_type") == "video"), None
    )
    if not video_stream:
        return False, duration, "No video stream"

    color_transfer = video_stream.get("color_transfer", "")
    color_primaries = video_stream.get("color_primaries", "")

    # Check stream-level and first-frame side_data for HDR10+ (SMPTE ST 2094-40)
    side_data_sources = list(video_stream.get("side_data_list", []))
    for frame in data.get("frames", []):
        side_data_sources.extend(frame.get("side_data_list", []))

    has_hdr10plus_metadata = False
    for sd in side_data_sources:
        sd_type = str(sd.get("side_data_type", "")).lower()
        if "hdr10+" in sd_type or "2094-40" in sd_type or "dynamic hdr" in sd_type:
            has_hdr10plus_metadata = True
            break

    is_pq_bt2020 = (
        color_transfer == "smpte2084" and color_primaries == "bt2020"
    )

    if has_hdr10plus_metadata:
        return True, duration, f"HDR10+ ({color_primaries}/{color_transfer})"
    if is_pq_bt2020:
        # Some containers store HDR10+ SEI only on keyframe IDR packets beyond frame 0
        return False, duration, "HDR10 (PQ/BT.2020, no HDR10+ side data)"

    return False, duration, f"SDR/Other ({color_primaries or 'unknown'})"


class GpuDetectWorker(QObject):
    """Detects available GPU hardware encoders and tonemap support via FFmpeg."""

    detected = pyqtSignal(list, dict)  # list[tuple[str, str]], tonemap_info
    finished = pyqtSignal()

    @pyqtSlot()
    def run(self):
        try:
            encoders = detect_gpu_encoders()
            has_qsv = any(enc_id == "h264_qsv" for enc_id, _ in encoders)
            tonemap_info = detect_tonemap_support(has_qsv=has_qsv)
            self.detected.emit(encoders, tonemap_info)
        finally:
            self.finished.emit()


class ScanWorker(QObject):
    """Scans a folder recursively for video files and detects HDR10+ metadata."""

    item_found = pyqtSignal(str, float, str, bool)  # filepath, duration, info, is_hdr10plus
    status_update = pyqtSignal(str)
    scan_finished = pyqtSignal(int)
    finished = pyqtSignal()

    def __init__(self, folder_path: str, include_subdirs: bool = False):
        super().__init__()
        self.folder_path = folder_path
        self.include_subdirs = include_subdirs
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()

    @pyqtSlot()
    def run(self):
        found_count = 0
        try:
            for root, dirs, files in os.walk(self.folder_path):
                if not self.include_subdirs:
                    dirs.clear()
                else:
                    dirs[:] = [d for d in dirs if d.lower() != "hdr10p"]
                if self._cancel_event.is_set():
                    break
                for fname in sorted(files):
                    if self._cancel_event.is_set():
                        break
                    ext = Path(fname).suffix.lower()
                    if ext not in VIDEO_EXTENSIONS:
                        continue

                    full_path = os.path.join(root, fname)
                    self.status_update.emit(f"Scanning: {fname}")
                    is_hdr10p, duration, info = probe_video_hdr10plus(full_path)
                    if is_hdr10p:
                        found_count += 1
                    self.item_found.emit(full_path, duration, info, is_hdr10p)

            self.scan_finished.emit(found_count)
        finally:
            self.finished.emit()


class ConvertWorker(QObject):
    """Converts a single HDR10+ video to Rec.709 SDR using FFmpeg."""

    row_status = pyqtSignal(int, str)  # row_index, status_text
    row_progress = pyqtSignal(int, int)  # row_index, percent (0-100)
    log_message = pyqtSignal(str)
    finished = pyqtSignal()

    TIME_REGEX = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")

    def __init__(
        self,
        row: int,
        input_path: str,
        duration: float,
        tonemap_algo: str = "hable",
        encoder: str = "libx264",
    ):
        super().__init__()
        self.row = row
        self.input_path = input_path
        self.duration = duration
        self.tonemap_algo = tonemap_algo
        self.encoder = encoder
        self._cancel_event = threading.Event()
        self._proc_lock = threading.Lock()
        self._current_proc: subprocess.Popen | None = None

    def cancel(self):
        self._cancel_event.set()
        with self._proc_lock:
            proc = self._current_proc
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def _build_output_path(self, input_path: str) -> str:
        p = Path(input_path)
        return str(p.parent / f"{p.stem}-sdr.mp4")

    def _archive_original(self) -> Path:
        """Move the converted source video into the sibling hdr10p directory."""
        src = Path(self.input_path)
        if src.parent.name.lower() == "hdr10p":
            return src
        archive_dir = src.parent / "hdr10p"
        archive_dir.mkdir(parents=True, exist_ok=True)
        dst = archive_dir / src.name
        try:
            os.replace(src, dst)
        except OSError:
            shutil.move(str(src), str(dst))
        return dst

    def _build_ffmpeg_cmd(self, dst: str) -> list[str]:
        """Build the FFmpeg command for the selected CPU/GPU encoder."""
        base_vf = (
            f"zscale=transfer=linear,"
            f"tonemap={self.tonemap_algo}:desat=0,"
            f"zscale=primaries=bt709:transfer=bt709:matrix=bt709:range=tv"
        )

        encoder_configs: dict[str, tuple[list[str], str, list[str]]] = {
            "libx264": (
                [],
                f"{base_vf},format=yuv420p",
                ["-c:v", "libx264", "-crf", "18", "-preset", "medium"],
            ),
            "h264_nvenc": (
                [],
                f"{base_vf},format=yuv420p",
                [
                    "-c:v",
                    "h264_nvenc",
                    "-rc",
                    "vbr",
                    "-cq",
                    "18",
                    "-b:v",
                    "0",
                    "-preset",
                    "medium",
                ],
            ),
            "h264_qsv": (
                [],
                f"{base_vf},format=nv12",
                ["-c:v", "h264_qsv", "-global_quality", "18", "-preset", "medium"],
            ),
            "h264_amf": (
                [],
                f"{base_vf},format=yuv420p",
                [
                    "-c:v",
                    "h264_amf",
                    "-rc",
                    "cqp",
                    "-qp_i",
                    "18",
                    "-qp_p",
                    "18",
                    "-quality",
                    "balanced",
                ],
            ),
            "h264_vaapi": (
                ["-vaapi_device", "/dev/dri/renderD128"],
                f"{base_vf},format=nv12,hwupload",
                ["-c:v", "h264_vaapi", "-qp", "18"],
            ),
            "h264_videotoolbox": (
                [],
                f"{base_vf},format=yuv420p",
                ["-c:v", "h264_videotoolbox", "-q:v", "65"],
            ),
        }

        pre_args, vf_chain, codec_args = encoder_configs.get(
            self.encoder, encoder_configs["libx264"]
        )

        if self.encoder == "h264_qsv" and self.tonemap_algo == "bt2390":
            pre_args = ["-hwaccel", "qsv", "-hwaccel_output_format", "qsv"]
            vf_chain = (
                "hwmap=derive_device=opencl,"
                "tonemap_opencl=tonemap=bt2390:desat=0:t=bt709:m=bt709:p=bt709:r=tv:format=nv12,"
                "hwmap=derive_device=qsv:reverse=1"
            )

        return [
            get_ffmpeg_executable("ffmpeg"),
            "-y",
            *pre_args,
            "-i",
            self.input_path,
            "-vf",
            vf_chain,
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            *codec_args,
            "-c:a",
            "copy",
            dst,
        ]

    @pyqtSlot()
    def run(self):
        if self._cancel_event.is_set():
            self.row_status.emit(self.row, "Cancelled")
            self.log_message.emit(f"Cancelled: {self.input_path}")
            self.finished.emit()
            return

        dst = self._build_output_path(self.input_path)
        self.row_status.emit(self.row, "Converting...")
        self.row_progress.emit(self.row, 0)

        cmd = self._build_ffmpeg_cmd(dst)
        self.log_message.emit(
            f"Starting [{self.encoder}]: {self.input_path} -> {dst}"
        )
        self.log_message.emit(
            f"##########\n{" ".join(cmd)}\n##########"
        )
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                universal_newlines=True,
            )
            with self._proc_lock:
                self._current_proc = proc

            if self._cancel_event.is_set() and proc.poll() is None:
                proc.terminate()

            assert proc.stderr is not None
            for line in proc.stderr:
                if self._cancel_event.is_set():
                    break
                match = self.TIME_REGEX.search(line)
                if match and self.duration > 0:
                    hrs, mins, secs = match.groups()
                    elapsed = (
                        int(hrs) * 3600 + int(mins) * 60 + float(secs)
                    )
                    pct = min(99, int((elapsed / self.duration) * 100))
                    self.row_progress.emit(self.row, pct)

            retcode = proc.wait()
            if self._cancel_event.is_set():
                self.row_status.emit(self.row, "Cancelled")
                self.log_message.emit(f"Cancelled: {self.input_path}")
            elif retcode == 0:
                self.row_progress.emit(self.row, 100)
                self.log_message.emit(f"Completed: {dst}")
                try:
                    archived_path = self._archive_original()
                    if archived_path != Path(self.input_path):
                        self.log_message.emit(
                            f"Moved original to: {archived_path}"
                        )
                    self.row_status.emit(self.row, "Done")
                except Exception as exc:
                    self.row_status.emit(self.row, "Done (move failed)")
                    self.log_message.emit(
                        f"Warning: failed to move original {self.input_path} to hdr10p: {exc}"
                    )
            else:
                self.row_status.emit(self.row, f"Failed (code {retcode})")
                self.log_message.emit(
                    f"Error converting {self.input_path} (exit code {retcode})"
                )
        except Exception as exc:
            self.row_status.emit(self.row, "Error")
            self.log_message.emit(f"Exception on {self.input_path}: {exc}")
        finally:
            with self._proc_lock:
                self._current_proc = None
            self.finished.emit()


class MainWindow(QMainWindow):
    _VERSION_ = "2026.12.11.0001"
    def __init__(self):
        super().__init__()
        self.setWindowTitle("HDR10+ to SDR Batch Converter")
        icon = get_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(900, 600)

        self.scan_thread: QThread | None = None
        self.scan_worker: ScanWorker | None = None
        self.gpu_thread: QThread | None = None
        self.gpu_worker: GpuDetectWorker | None = None
        self.convert_tasks: dict[int, tuple[QThread, ConvertWorker]] = {}
        self.pending_convert_items: list[dict] = []
        self._convert_tonemap: str = "hable"
        self._convert_encoder: str = "libx264"
        self._conversion_cancelled: bool = False
        self.video_items: list[dict] = []
        self.tonemap_info: dict = {
            "cpu": ["hable", "mobius", "reinhard"],
            "opencl": [],
            "opencl_qsv_ok": False,
        }

        self._init_ui()
        self.start_gpu_detection()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # 1. Folder selection bar
        top_bar = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Select a folder to scan for HDR10+ videos...")
        self.folder_edit.setReadOnly(True)

        self.btn_browse = QPushButton("Select Folder")
        self.btn_browse.clicked.connect(self.select_folder)

        self.chk_include_subdirs = QCheckBox("包含子目錄")

        top_bar.addWidget(QLabel("Folder:"))
        top_bar.addWidget(self.folder_edit)
        top_bar.addWidget(self.btn_browse)
        top_bar.addWidget(self.chk_include_subdirs)
        layout.addLayout(top_bar)

        # 2. Tone-mapping options & action buttons
        ctrl_bar = QHBoxLayout()
        ctrl_bar.addWidget(QLabel("Tone Mapping Curve:"))
        self.combo_tonemap = QComboBox()
        self.combo_tonemap.addItems(["hable", "mobius", "reinhard"])
        ctrl_bar.addWidget(self.combo_tonemap)

        ctrl_bar.addSpacing(12)
        ctrl_bar.addWidget(QLabel("Encoder:"))
        self.combo_encoder = QComboBox()
        self.combo_encoder.addItem("CPU (libx264)", "libx264")
        self.combo_encoder.currentIndexChanged.connect(self._refresh_tonemap_options)
        ctrl_bar.addWidget(self.combo_encoder)

        self.btn_detect_gpu = QPushButton("Detect GPU/Tonemap")
        self.btn_detect_gpu.clicked.connect(self.start_gpu_detection)
        ctrl_bar.addWidget(self.btn_detect_gpu)

        ctrl_bar.addStretch()

        self.btn_convert = QPushButton("Convert All to SDR")
        self.btn_convert.setEnabled(False)
        self.btn_convert.clicked.connect(self.start_conversion)

        self.btn_cancel = QPushButton("Stop")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_tasks)

        ctrl_bar.addWidget(self.btn_convert)
        ctrl_bar.addWidget(self.btn_cancel)
        layout.addLayout(ctrl_bar)

        # 3. Video table
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["File Name", "Format Info", "Progress", "Status"]
        )
        header = self.table.horizontalHeader()
        assert header is not None
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.setColumnWidth(0, 340)
        self.table.setColumnWidth(1, 260)
        self.table.setColumnWidth(2, 140)
        self.table.setColumnWidth(3, 120)
        self.table.itemChanged.connect(self._on_table_item_changed)
        layout.addWidget(self.table)

        # 4. Log console
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(140)
        layout.addWidget(self.log_box)

        self.status_label = QLabel("Ready")
        self.gpu_status_label = QLabel("GPU: Detecting...")
        self.statusBar().addWidget(self.status_label)
        self.statusBar().addPermanentWidget(self.gpu_status_label)

    def start_gpu_detection(self):
        if self.gpu_thread is not None and self.gpu_thread.isRunning():
            return

        self.btn_detect_gpu.setEnabled(False)
        self.gpu_status_label.setText("GPU: Detecting...")

        self.gpu_thread = QThread(self)
        self.gpu_worker = GpuDetectWorker()
        self.gpu_worker.moveToThread(self.gpu_thread)

        self.gpu_thread.started.connect(self.gpu_worker.run)
        self.gpu_worker.detected.connect(self.on_gpu_detected)
        self.gpu_worker.finished.connect(self.gpu_thread.quit)
        self.gpu_worker.finished.connect(self.gpu_worker.deleteLater)
        self.gpu_thread.finished.connect(self.gpu_thread.deleteLater)
        self.gpu_thread.finished.connect(self._clear_gpu_refs)
        self.gpu_thread.start()

    def _clear_gpu_refs(self):
        self.gpu_thread = None
        self.gpu_worker = None

    def _refresh_tonemap_options(self):
        encoder = self.combo_encoder.currentData() or "libx264"
        cpu_algos = self.tonemap_info.get("cpu") or ["hable", "mobius", "reinhard"]
        if encoder == "h264_qsv" and self.tonemap_info.get("opencl_qsv_ok"):
            options = _sort_tonemap_algos(
                list(self.tonemap_info.get("opencl", [])) + list(cpu_algos)
            )
        else:
            options = list(cpu_algos)

        prev = self.combo_tonemap.currentText()
        with QSignalBlocker(self.combo_tonemap):
            self.combo_tonemap.clear()
            self.combo_tonemap.addItems(options)
            if prev in options:
                self.combo_tonemap.setCurrentText(prev)
            else:
                self.combo_tonemap.setCurrentIndex(0)

    def on_gpu_detected(self, encoders: list, tonemap_info: dict):
        self.btn_detect_gpu.setEnabled(True)
        self.tonemap_info = tonemap_info
        prev_encoder = self.combo_encoder.currentData()

        with QSignalBlocker(self.combo_encoder):
            self.combo_encoder.clear()
            self.combo_encoder.addItem("CPU (libx264)", "libx264")
            for enc_id, label in encoders:
                self.combo_encoder.addItem(label, enc_id)

            if encoders:
                if prev_encoder and prev_encoder != "libx264":
                    idx = self.combo_encoder.findData(prev_encoder)
                    self.combo_encoder.setCurrentIndex(idx if idx >= 0 else 1)
                else:
                    self.combo_encoder.setCurrentIndex(1)

        if encoders:
            names = ", ".join(enc_id for enc_id, _ in encoders)
            self.gpu_status_label.setText(f"GPU: {names}")
            self.log_box.append(f"[GPU] Detected hardware encoder(s): {names}")
        else:
            self.combo_encoder.setCurrentIndex(0)
            self.gpu_status_label.setText("GPU: None (CPU libx264)")
            self.log_box.append(
                "[GPU] No compatible hardware encoder detected; using CPU (libx264)."
            )

        cpu_algos = tonemap_info.get("cpu") or []
        opencl_algos = tonemap_info.get("opencl") or []
        opencl_qsv_ok = bool(tonemap_info.get("opencl_qsv_ok"))
        self.log_box.append(
            f"[Tonemap] CPU filter: {', '.join(cpu_algos) if cpu_algos else 'none'}"
        )
        if opencl_algos:
            qsv_state = "available" if opencl_qsv_ok else "unavailable"
            self.log_box.append(
                f"[Tonemap] OpenCL filter: {', '.join(opencl_algos)} (QSV runtime: {qsv_state})"
            )
        else:
            self.log_box.append("[Tonemap] OpenCL filter: not available")

        self._refresh_tonemap_options()

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Video Folder")
        if not folder:
            return

        self.folder_edit.setText(folder)
        self.table.setRowCount(0)
        self.video_items.clear()
        self.log_box.clear()

        self.btn_browse.setEnabled(False)
        self.chk_include_subdirs.setEnabled(False)
        self.btn_convert.setEnabled(False)
        self.btn_cancel.setEnabled(True)

        self.scan_thread = QThread(self)
        self.scan_worker = ScanWorker(
            folder, include_subdirs=self.chk_include_subdirs.isChecked()
        )
        self.scan_worker.moveToThread(self.scan_thread)

        self.scan_thread.started.connect(self.scan_worker.run)
        self.scan_worker.item_found.connect(self.on_video_found)
        self.scan_worker.status_update.connect(self.status_label.setText)
        self.scan_worker.scan_finished.connect(self.on_scan_finished)
        self.scan_worker.finished.connect(self.scan_thread.quit)
        self.scan_worker.finished.connect(self.scan_worker.deleteLater)
        self.scan_thread.finished.connect(self.scan_thread.deleteLater)
        self.scan_thread.finished.connect(self._clear_scan_refs)
        self.scan_thread.start()

    def _clear_scan_refs(self):
        self.scan_thread = None
        self.scan_worker = None

    def _apply_row_gray_style(self, row: int, grayed: bool):
        brush = (
            self.table.palette().brush(
                QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text
            )
            if grayed
            else None
        )
        with QSignalBlocker(self.table):
            for col in (0, 1, 3):
                cell = self.table.item(row, col)
                if cell is not None:
                    if brush is not None:
                        cell.setForeground(brush)
                    else:
                        cell.setData(Qt.ItemDataRole.ForegroundRole, None)
        pbar = self.table.cellWidget(row, 2)
        if isinstance(pbar, QProgressBar):
            pbar.setEnabled(not grayed)

    def _on_table_item_changed(self, item: QTableWidgetItem):
        if item.column() != 0:
            return
        is_hdr10plus = bool(item.data(Qt.ItemDataRole.UserRole))
        if not is_hdr10plus:
            is_checked = item.checkState() == Qt.CheckState.Checked
            self._apply_row_gray_style(item.row(), grayed=not is_checked)

    def on_video_found(
        self, filepath: str, duration: float, info: str, is_hdr10plus: bool
    ):
        row = self.table.rowCount()
        self.table.insertRow(row)

        base_folder = self.folder_edit.text().strip()
        if base_folder:
            try:
                rel_path = os.path.relpath(filepath, base_folder)
                display_name = (
                    os.path.basename(filepath)
                    if rel_path.startswith("..")
                    else rel_path
                )
            except ValueError:
                display_name = os.path.basename(filepath)
        else:
            display_name = os.path.basename(filepath)

        name_item = QTableWidgetItem(display_name)
        name_item.setToolTip(filepath)
        name_item.setData(Qt.ItemDataRole.UserRole, is_hdr10plus)
        name_item.setFlags(
            (name_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            & ~Qt.ItemFlag.ItemIsEditable
        )
        name_item.setCheckState(
            Qt.CheckState.Checked if is_hdr10plus else Qt.CheckState.Unchecked
        )
        info_item = QTableWidgetItem(info)

        pbar = QProgressBar()
        pbar.setRange(0, 100)
        pbar.setValue(0)

        status_item = QTableWidgetItem("Queued" if is_hdr10plus else "Not HDR10+")

        with QSignalBlocker(self.table):
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, info_item)
            self.table.setCellWidget(row, 2, pbar)
            self.table.setItem(row, 3, status_item)

        if not is_hdr10plus:
            self._apply_row_gray_style(row, grayed=True)

        self.video_items.append(
            {"row": row, "path": filepath, "duration": duration}
        )
        tag = "Found HDR10+" if is_hdr10plus else "Non-HDR10+"
        self.log_box.append(f"[{tag}] {filepath} ({info})")

    def on_scan_finished(self, count: int):
        self.btn_browse.setEnabled(True)
        self.chk_include_subdirs.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_convert.setEnabled(len(self.video_items) > 0)
        self.status_label.setText(
            f"Scan complete. Found {count} HDR10+ video(s) ({len(self.video_items)} total)."
        )

    def start_conversion(self):
        if not self.video_items:
            return

        selected_items = [
            item
            for item in self.video_items
            if (name_item := self.table.item(item["row"], 0)) is not None
            and name_item.checkState() == Qt.CheckState.Checked
        ]
        if not selected_items:
            QMessageBox.information(
                self,
                "No Videos Selected",
                "Please check at least one video to convert.",
            )
            return

        self.btn_browse.setEnabled(False)
        self.btn_convert.setEnabled(False)
        self.combo_tonemap.setEnabled(False)
        self.combo_encoder.setEnabled(False)
        self.btn_detect_gpu.setEnabled(False)
        self.btn_cancel.setEnabled(True)

        self._convert_tonemap = self.combo_tonemap.currentText()
        self._convert_encoder = self.combo_encoder.currentData() or "libx264"
        self._conversion_cancelled = False
        self.convert_tasks.clear()
        self.pending_convert_items = list(selected_items)

        self._start_next_conversions()

    def _start_next_conversions(self):
        while (
            not self._conversion_cancelled
            and len(self.convert_tasks) < MAX_CONCURRENT_CONVERSIONS
            and self.pending_convert_items
        ):
            item = self.pending_convert_items.pop(0)
            row = item["row"]
            thread = QThread(self)
            worker = ConvertWorker(
                row=row,
                input_path=item["path"],
                duration=item["duration"],
                tonemap_algo=self._convert_tonemap,
                encoder=self._convert_encoder,
            )
            worker.moveToThread(thread)

            thread.started.connect(worker.run)
            worker.row_status.connect(self.update_row_status)
            worker.row_progress.connect(self.update_row_progress)
            worker.log_message.connect(self.log_box.append)
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(
                lambda r=row: self._on_convert_thread_finished(r)
            )
            self.convert_tasks[row] = (thread, worker)
            thread.start()

    def _on_convert_thread_finished(self, row: int):
        self.convert_tasks.pop(row, None)
        self._start_next_conversions()
        if not self.convert_tasks and not self.pending_convert_items:
            self.on_conversion_finished()

    def update_row_status(self, row: int, text: str):
        item = self.table.item(row, 3)
        if item:
            item.setText(text)

    def update_row_progress(self, row: int, percent: int):
        pbar = self.table.cellWidget(row, 2)
        if isinstance(pbar, QProgressBar):
            pbar.setValue(percent)

    def on_conversion_finished(self):
        self.btn_browse.setEnabled(True)
        self.btn_convert.setEnabled(True)
        self.combo_tonemap.setEnabled(True)
        self.combo_encoder.setEnabled(True)
        self.btn_detect_gpu.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.status_label.setText("All conversion tasks finished.")
        QMessageBox.information(
            self, "Finished", "Batch HDR10+ to SDR conversion completed."
        )

    def cancel_tasks(self):
        if (
            self.scan_worker is not None
            and self.scan_thread is not None
            and self.scan_thread.isRunning()
        ):
            self.scan_worker.cancel()

        self._conversion_cancelled = True
        for item in self.pending_convert_items:
            self.update_row_status(item["row"], "Cancelled")
            self.log_box.append(f"Cancelled: {item['path']}")
        self.pending_convert_items.clear()

        for thread, worker in list(self.convert_tasks.values()):
            if thread.isRunning():
                worker.cancel()
        self.btn_cancel.setEnabled(False)

    def closeEvent(self, event):
        self.cancel_tasks()
        if self.gpu_thread is not None and self.gpu_thread.isRunning():
            self.gpu_thread.quit()
            self.gpu_thread.wait(3000)
        if self.scan_thread is not None and self.scan_thread.isRunning():
            self.scan_thread.quit()
            self.scan_thread.wait(3000)
        for thread, _ in list(self.convert_tasks.values()):
            if thread.isRunning():
                thread.quit()
                thread.wait(3000)
        super().closeEvent(event)


if __name__ == "__main__":
    _set_windows_app_id("hdr10p2sdr.converter")
    app = QApplication(sys.argv)
    app_icon = get_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
