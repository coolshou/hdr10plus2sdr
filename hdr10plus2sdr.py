#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
creationflags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0 )
import tempfile
import threading
import urllib.request
from pathlib import Path

from PyQt6.QtCore import (
    QObject,
    QSettings,
    QSignalBlocker,
    QStandardPaths,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
    pyqtSlot,
    QStandardPaths,
    QCoreApplication,
)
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
FFMPEG_DOWNLOAD_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-full.7z"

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
        ("image/hdr10plus2sdr.ico", "image/hdr10plus2sdr.png")
        if sys.platform == "win32"
        else ("image/hdr10plus2sdr.png", "image/hdr10plus2sdr.ico")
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


def get_app_dir() -> Path:
    """Return the directory containing the script or frozen executable."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def get_appdata_dir(roaming: bool = False) -> Path:
    """Return a writable per-user AppData folder for the app."""
    location = (
        QStandardPaths.StandardLocation.AppDataLocation
        if roaming
        else QStandardPaths.StandardLocation.AppLocalDataLocation
    )
    raw = QStandardPaths.writableLocation(location)
    if raw:
        path = Path(raw)
    else:
        # Fallback if QStandardPaths isn't initialized or returns empty
        base = os.environ.get("APPDATA" if roaming else "LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / ("Roaming" if roaming else "Local")
        # org = QCoreApplication.organizationName() or "MyOrg"
        app = QCoreApplication.applicationName() or "hdr10plus2sdr"
        path = root / app

    path.mkdir(parents=True, exist_ok=True)
    return path

def get_ffmpeg_executable(name: str) -> str:
    """Resolve ffmpeg/ffprobe path, using ffmpeg/bin/ on Windows."""
    if sys.platform == "win32":
        app_dir = get_appdata_dir()
        exe_name = name if name.lower().endswith(".exe") else f"{name}.exe"
        for base in (app_dir, Path.cwd()):
            candidate = base / "ffmpeg" / "bin" / exe_name
            if candidate.is_file():
                return str(candidate)
        return str(app_dir / "ffmpeg" / "bin" / exe_name)
    return name


def get_linux_ffmpeg_install_hint() -> str:
    """Return a package-manager install command hint for FFmpeg on Linux."""
    candidates = [
        ("apt", "sudo apt update && sudo apt install ffmpeg"),
        ("dnf", "sudo dnf install ffmpeg"),
        ("pacman", "sudo pacman -S ffmpeg"),
        ("zypper", "sudo zypper install ffmpeg"),
    ]
    for mgr, cmd in candidates:
        if shutil.which(mgr):
            return cmd
    return "sudo apt install ffmpeg  # or dnf / pacman / zypper"


def find_7z_executable() -> str | None:
    """Locate a 7-Zip executable on PATH or standard Windows install paths."""
    for name in ("7z", "7za"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def extract_ffmpeg_7z(archive_path: Path, target_bin_dir: Path) -> Path:
    """Extract ffmpeg.exe (and sibling bin/ tools) from a .7z archive into target_bin_dir."""
    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if sys.platform == "win32"
        else 0
    )

    with tempfile.TemporaryDirectory(prefix="hdr10p2sdr_extract_") as extract_tmp:
        extract_dir = Path(extract_tmp)
        extracted = False
        errors: list[str] = []

        # 1. Try py7zr if installed/bundled
        try:
            import py7zr  # type: ignore

            with py7zr.SevenZipFile(archive_path, mode="r") as archive:
                names = archive.getnames()
                bin_targets = [
                    name
                    for name in names
                    if "/bin/" in name.replace("\\", "/").lower()
                ]
                has_ffmpeg = any(
                    name.replace("\\", "/").lower().endswith("/bin/ffmpeg.exe")
                    for name in bin_targets
                )
                if bin_targets and has_ffmpeg:
                    archive.extract(path=extract_dir, targets=bin_targets)
                else:
                    archive.extractall(path=extract_dir)
            extracted = True
        except ImportError:
            pass
        except Exception as exc:
            errors.append(f"py7zr: {exc}")

        # 2. Fallback to 7z / 7za CLI
        if not extracted:
            seven_zip = find_7z_executable()
            if seven_zip:
                res = subprocess.run(
                    [seven_zip, "x", str(archive_path), f"-o{extract_dir}", "-y"],
                    capture_output=True,
                    text=True,
                    creationflags=creationflags,
                )
                if res.returncode == 0:
                    extracted = True
                else:
                    errors.append(f"7z: {res.stderr.strip() or res.stdout.strip()}")

        # 3. Fallback to Windows bsdtar (supports .7z on Windows 11 23H2+)
        if not extracted:
            tar_exe = shutil.which("tar")
            if tar_exe:
                res = subprocess.run(
                    [tar_exe, "-xf", str(archive_path), "-C", str(extract_dir)],
                    capture_output=True,
                    text=True,
                    creationflags=creationflags,
                )
                if res.returncode == 0:
                    extracted = True
                else:
                    errors.append(f"tar: {res.stderr.strip() or res.stdout.strip()}")

        if not extracted:
            detail = f" ({'; '.join(errors)})" if errors else ""
            raise RuntimeError(
                "No working .7z extractor found (install py7zr or 7-Zip)" + detail
            )

        candidates = list(extract_dir.rglob("ffmpeg.exe"))
        if not candidates:
            raise FileNotFoundError(
                "ffmpeg.exe was not found inside the downloaded archive."
            )

        ffmpeg_src = next(
            (p for p in candidates if p.parent.name.lower() == "bin"),
            candidates[0],
        )
        src_bin_dir = ffmpeg_src.parent
        target_bin_dir.mkdir(parents=True, exist_ok=True)
        for item in src_bin_dir.iterdir():
            if item.is_file():
                shutil.copy2(item, target_bin_dir / item.name)

    final_ffmpeg = target_bin_dir / "ffmpeg.exe"
    if not final_ffmpeg.is_file():
        raise FileNotFoundError(f"Failed to place ffmpeg.exe at {final_ffmpeg}")
    return final_ffmpeg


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
            creationflags=creationflags,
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
                creationflags=creationflags,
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
            creationflags=creationflags,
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
                creationflags=creationflags,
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
            cmd, capture_output=True, text=True, check=True, timeout=15, creationflags=creationflags,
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


class FfmpegDownloadWorker(QObject):
    """Downloads ffmpeg-release-full.7z and extracts bin/ into ffmpeg/bin/."""

    status_update = pyqtSignal(str)
    log_message = pyqtSignal(str)
    download_finished = pyqtSignal(bool, str)  # success, ffmpeg_path_or_error
    finished = pyqtSignal()

    def __init__(self, target_bin_dir: Path, url: str = FFMPEG_DOWNLOAD_URL):
        super().__init__()
        self.target_bin_dir = target_bin_dir
        self.url = url
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()

    @pyqtSlot()
    def run(self):
        try:
            self.status_update.emit("Downloading FFmpeg...")
            self.log_message.emit(f"[FFmpeg] Downloading {self.url} ...")

            with tempfile.TemporaryDirectory(prefix="hdr10p2sdr_dl_") as dl_tmp:
                archive_path = Path(dl_tmp) / "ffmpeg-release-full.7z"
                req = urllib.request.Request(
                    self.url,
                    headers={"User-Agent": "hdr10plus2sdr-converter"},
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    total_header = resp.headers.get("Content-Length")
                    total_size = int(total_header) if total_header and total_header.isdigit() else 0
                    downloaded = 0
                    last_pct = -1
                    last_mb_reported = -1

                    with open(archive_path, "wb") as fh:
                        while True:
                            if self._cancel_event.is_set():
                                self.download_finished.emit(False, "Cancelled")
                                return
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            downloaded += len(chunk)
                            dl_mb = downloaded / (1024 * 1024)
                            if total_size > 0:
                                pct = min(100, int(downloaded * 100 / total_size))
                                if pct != last_pct:
                                    last_pct = pct
                                    total_mb = total_size / (1024 * 1024)
                                    self.status_update.emit(
                                        f"Downloading FFmpeg: {pct}% ({dl_mb:.1f}/{total_mb:.1f} MB)"
                                    )
                            else:
                                mb_int = int(dl_mb)
                                if mb_int != last_mb_reported:
                                    last_mb_reported = mb_int
                                    self.status_update.emit(
                                        f"Downloading FFmpeg: {dl_mb:.1f} MB"
                                    )

                if self._cancel_event.is_set():
                    self.download_finished.emit(False, "Cancelled")
                    return

                self.status_update.emit("Extracting FFmpeg archive...")
                self.log_message.emit(
                    f"[FFmpeg] Extracting to {self.target_bin_dir} ..."
                )
                ffmpeg_path = extract_ffmpeg_7z(archive_path, self.target_bin_dir)
                self.download_finished.emit(True, str(ffmpeg_path))
        except Exception as exc:
            self.download_finished.emit(False, str(exc))
        finally:
            self.finished.emit()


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
                creationflags=creationflags,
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
        self.ffmpeg_thread: QThread | None = None
        self.ffmpeg_worker: FfmpegDownloadWorker | None = None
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

        self.settings = QSettings("hdr10p2sdr", "converter")
        self._default_folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.MoviesLocation
        )
        self._init_ui()
        last_folder = self.settings.value(
            "last_folder", self._default_folder, type=str
        )
        if last_folder and os.path.isdir(last_folder):
            self.folder_edit.setText(last_folder)
        if sys.platform == "win32" and not Path(get_ffmpeg_executable("ffmpeg")).is_file():
            self.start_ffmpeg_download()
        elif sys.platform.startswith("linux") and (
            not shutil.which("ffmpeg") or not shutil.which("ffprobe")
        ):
            self._handle_linux_ffmpeg_missing()
        else:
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

    def _handle_linux_ffmpeg_missing(self):
        missing = [
            tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)
        ]
        missing_str = ", ".join(missing)
        hint = get_linux_ffmpeg_install_hint()
        self.status_label.setText(f"Missing: {missing_str}")
        self.gpu_status_label.setText("GPU: FFmpeg missing")
        self.log_box.append(
            f"[FFmpeg] Not found ({missing_str}). Please install it: {hint}"
        )
        QTimer.singleShot(
            0,
            lambda: QMessageBox.warning(
                self,
                "FFmpeg Not Installed",
                (
                    f"Required tool(s) not found: {missing_str}\n\n"
                    f"Please install FFmpeg and try again:\n{hint}"
                ),
            ),
        )

    def start_ffmpeg_download(self):
        if self.ffmpeg_thread is not None and self.ffmpeg_thread.isRunning():
            return
        if sys.platform == "win32":
            app_dir = get_appdata_dir()
        else:
            app_dir = get_app_dir()
        target_bin_dir = app_dir / "ffmpeg" / "bin"
        self.btn_browse.setEnabled(False)
        self.btn_detect_gpu.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.gpu_status_label.setText("GPU: Waiting for FFmpeg...")

        self.ffmpeg_thread = QThread(self)
        self.ffmpeg_worker = FfmpegDownloadWorker(target_bin_dir)
        self.ffmpeg_worker.moveToThread(self.ffmpeg_thread)

        self.ffmpeg_thread.started.connect(self.ffmpeg_worker.run)
        self.ffmpeg_worker.status_update.connect(self.status_label.setText)
        self.ffmpeg_worker.log_message.connect(self.log_box.append)
        self.ffmpeg_worker.download_finished.connect(
            self.on_ffmpeg_download_finished
        )
        self.ffmpeg_worker.finished.connect(self.ffmpeg_thread.quit)
        self.ffmpeg_worker.finished.connect(self.ffmpeg_worker.deleteLater)
        self.ffmpeg_thread.finished.connect(self.ffmpeg_thread.deleteLater)
        self.ffmpeg_thread.finished.connect(self._clear_ffmpeg_refs)
        self.ffmpeg_thread.start()

    def _clear_ffmpeg_refs(self):
        self.ffmpeg_thread = None
        self.ffmpeg_worker = None

    def on_ffmpeg_download_finished(self, success: bool, message: str):
        self.btn_browse.setEnabled(True)
        self.btn_detect_gpu.setEnabled(True)
        self.btn_cancel.setEnabled(False)

        if success:
            self.status_label.setText("FFmpeg ready.")
            self.log_box.append(f"[FFmpeg] Ready: {message}")
            self.start_gpu_detection()
        elif message == "Cancelled":
            self.status_label.setText("FFmpeg download cancelled.")
            self.gpu_status_label.setText("GPU: FFmpeg missing")
            self.log_box.append("[FFmpeg] Download cancelled.")
        else:
            self.status_label.setText("FFmpeg setup failed.")
            self.gpu_status_label.setText("GPU: FFmpeg missing")
            self.log_box.append(f"[FFmpeg] Error: {message}")
            QMessageBox.warning(
                self,
                "FFmpeg Download Failed",
                (
                    f"Failed to download/extract FFmpeg:\n{message}\n\n"
                    f"Please extract {FFMPEG_DOWNLOAD_URL} manually to:\n"
                    f"{get_app_dir() / 'ffmpeg' / 'bin' / 'ffmpeg.exe'}"
                ),
            )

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
        current_folder = self.folder_edit.text().strip()
        saved_folder = self.settings.value(
            "last_folder", self._default_folder, type=str
        )
        start_dir = ""
        for candidate in (current_folder, saved_folder, self._default_folder):
            if candidate and os.path.isdir(candidate):
                start_dir = candidate
                break

        folder = QFileDialog.getExistingDirectory(
            self, "Select Video Folder", start_dir
        )
        if not folder:
            return

        self.folder_edit.setText(folder)
        self.settings.setValue("last_folder", folder)
        self.settings.sync()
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
            self.ffmpeg_worker is not None
            and self.ffmpeg_thread is not None
            and self.ffmpeg_thread.isRunning()
        ):
            self.ffmpeg_worker.cancel()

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
        if self.ffmpeg_thread is not None and self.ffmpeg_thread.isRunning():
            self.ffmpeg_thread.quit()
            self.ffmpeg_thread.wait(3000)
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
