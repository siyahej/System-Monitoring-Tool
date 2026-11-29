import json
import os
import platform
import subprocess
import threading
import time
from collections import deque
from datetime import datetime

import customtkinter as ctk
import psutil

try:
    import GPUtil
    HAS_GPU = True
except ImportError:
    HAS_GPU = False


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

HISTORY_CAP = 90
ICON_FILE = "app_icon.ico"
CONFIG_FILE = "vortex_config.json"

BG_ROOT = "#070b14"
BG_PANEL = "#0e1525"
BG_PANEL_2 = "#151f35"
BG_CANVAS = "#090e1a"
BORDER_LINE = "#1e2d4a"
BORDER_GLOW = "#2c426b"

COL_CYAN = "#00e5ff"
COL_BLUE = "#3b82f6"
COL_PURPLE = "#a855f7"
COL_PINK = "#ec4899"
COL_GREEN = "#10b981"
COL_AMBER = "#f59e0b"
COL_RED = "#f43f5e"

TXT_BRIGHT = "#f8fafc"
TXT_SOFT = "#94a3b8"
TXT_MUTED = "#64748b"


def fmt_speed(bps: float) -> str:
    val = max(0.0, bps)
    if val < 1024:
        return f"{val:.0f} B/s"
    kb = val / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB/s"
    mb = kb / 1024.0
    if mb < 1024:
        return f"{mb:.2f} MB/s"
    return f"{mb / 1024.0:.2f} GB/s"


def fmt_gb(num_bytes: float) -> str:
    return f"{num_bytes / (1024 ** 3):.1f} GB"


def severity_color(pct: float) -> str:
    if pct < 55:
        return COL_GREEN
    if pct < 82:
        return COL_AMBER
    return COL_RED


def temp_color(temp_c: float | None) -> str:
    if temp_c is None:
        return TXT_MUTED
    if temp_c < 65:
        return COL_GREEN
    if temp_c < 82:
        return COL_AMBER
    return COL_RED


def ps_cmd(command: str, timeout: int = 8) -> str:
    kw = {}
    if platform.system() == "Windows":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            **kw,
        )
        return res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


class TemperatureReader:
    """CPU ve GPU sicakliklarini arka planda guvenli sekilde okur."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.cpu_temp: float | None = None
        self.gpu_temp: float | None = None
        self.source_info: str = "Sensör bekleniyor"

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def snapshot(self) -> tuple[float | None, float | None, str]:
        with self._lock:
            return self.cpu_temp, self.gpu_temp, self.source_info

    def _read_cpu_temp(self) -> tuple[float | None, str]:
        if hasattr(psutil, "sensors_temperatures"):
            try:
                temps = psutil.sensors_temperatures()
                if temps:
                    for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
                        entries = temps.get(key)
                        if entries:
                            vals = [e.current for e in entries if e.current is not None and e.current > 0]
                            if vals:
                                return round(max(vals), 1), f"psutil ({key})"
                    for key, entries in temps.items():
                        vals = [e.current for e in entries if e.current is not None and e.current > 0]
                        if vals:
                            return round(max(vals), 1), f"psutil ({key})"
            except Exception:
                pass

        if platform.system() == "Windows":
            cmd = (
                "try { "
                "$t = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | "
                "Select-Object -First 1 -ExpandProperty CurrentTemperature; "
                "if ($t) { [math]::Round(($t / 10.0) - 273.15, 1) } "
                "} catch {}"
            )
            out = ps_cmd(cmd, timeout=4)
            if out:
                try:
                    val = float(out.splitlines()[-1].strip().replace(",", "."))
                    if 10.0 <= val <= 125.0:
                        return val, "ACPI Thermal Zone"
                except ValueError:
                    pass

            ohm_cmd = (
                "try { "
                "$s = Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor -ErrorAction Stop | "
                "Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -like '*CPU*' } | "
                "Select-Object -First 1 -ExpandProperty Value; "
                "if ($s) { [math]::Round([double]$s, 1) } "
                "} catch {}"
            )
            out2 = ps_cmd(ohm_cmd, timeout=4)
            if out2:
                try:
                    val = float(out2.splitlines()[-1].strip().replace(",", "."))
                    if 10.0 <= val <= 125.0:
                        return val, "LHM WMI"
                except ValueError:
                    pass

        return None, "CPU sensörü yok"

    def _read_gpu_temp(self) -> float | None:
        if HAS_GPU:
            try:
                gpus = GPUtil.getGPUs()
                if gpus and gpus[0].temperature is not None:
                    t = float(gpus[0].temperature)
                    if 0.0 < t < 130.0:
                        return round(t, 1)
            except Exception:
                pass

        if platform.system() == "Windows":
            out = ps_cmd(
                "try { nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>$null } catch {}",
                timeout=3,
            )
            if out:
                try:
                    val = float(out.splitlines()[0].strip().replace(",", "."))
                    if 0.0 < val < 130.0:
                        return round(val, 1)
                except ValueError:
                    pass
        return None

    def _loop(self):
        while not self._stop.is_set():
            c_temp, src = self._read_cpu_temp()
            g_temp = self._read_gpu_temp()
            with self._lock:
                self.cpu_temp = c_temp
                self.gpu_temp = g_temp
                self.source_info = src
            self._stop.wait(1.5)


def collect_system_specs() -> dict:
    specs = {
        "os": f"{platform.system()} {platform.release()} ({platform.version().split('.')[0] if platform.version() else ''})".strip(),
        "host": platform.node(),
        "arch": platform.machine(),
        "cpu": platform.processor() or "Bilinmeyen İşlemci",
        "phys_cores": psutil.cpu_count(logical=False) or 0,
        "log_cores": psutil.cpu_count(logical=True) or 0,
        "ram_total": fmt_gb(psutil.virtual_memory().total),
        "board": "Bilinmiyor",
        "bios": "Bilinmiyor",
        "ram_modules": [],
        "drives": [],
    }

    if platform.system() != "Windows":
        for p in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(p.mountpoint)
                specs["drives"].append(f"{p.device} ({p.mountpoint}) — {fmt_gb(u.total)}")
            except PermissionError:
                continue
        return specs

    cpu = ps_cmd("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name")
    if cpu:
        specs["cpu"] = cpu

    board = ps_cmd(
        "Get-CimInstance Win32_BaseBoard | Select-Object -First 1 | "
        "ForEach-Object { \"$($_.Manufacturer) $($_.Product)\" }"
    )
    if board.strip():
        specs["board"] = board.strip()

    bios = ps_cmd(
        "Get-CimInstance Win32_BIOS | Select-Object -First 1 | "
        "ForEach-Object { \"$($_.Manufacturer) • $($_.SMBIOSBIOSVersion)\" }"
    )
    if bios.strip():
        specs["bios"] = bios.strip()

    ram_raw = ps_cmd(
        "Get-CimInstance Win32_PhysicalMemory | "
        "ForEach-Object { \"$($_.Manufacturer)|$($_.PartNumber)|$($_.Capacity)|$($_.Speed)\" }"
    )
    for line in ram_raw.splitlines():
        parts = line.split("|")
        if len(parts) >= 3:
            mfg = parts[0].strip()
            pn = parts[1].strip()
            cap = parts[2].strip()
            spd = parts[3].strip() if len(parts) > 3 else ""
            try:
                gb = f"{round(int(cap) / (1024 ** 3))} GB"
            except ValueError:
                gb = "?"
            spd_txt = f" @ {spd} MHz" if spd and spd != "0" else ""
            txt = f"{mfg} {pn} — {gb}{spd_txt}".strip(" —")
            specs["ram_modules"].append(txt or "RAM Modülü")

    disk_raw = ps_cmd(
        "Get-CimInstance Win32_DiskDrive | "
        "ForEach-Object { \"$($_.Model)|$($_.Size)|$($_.InterfaceType)\" }"
    )
    for line in disk_raw.splitlines():
        parts = line.split("|")
        if len(parts) >= 2:
            model = parts[0].strip()
            size = parts[1].strip()
            iface = parts[2].strip() if len(parts) > 2 else ""
            try:
                gb = f"{round(int(size) / (1024 ** 3))} GB"
            except ValueError:
                gb = "?"
            iface_txt = f" [{iface}]" if iface else ""
            specs["drives"].append(f"{model}{iface_txt} — {gb}")

    return specs


class ProGauge(ctk.CTkFrame):
    def __init__(self, master, label: str, accent: str):
        super().__init__(master, fg_color="transparent")
        self.accent = accent
        self.columnconfigure(1, weight=1)

        ctk.CTkLabel(
            self, text=label, width=105, anchor="w",
            font=ctk.CTkFont(size=13), text_color=TXT_SOFT,
        ).grid(row=0, column=0, padx=(0, 8), pady=3, sticky="w")

        self.bar = ctk.CTkProgressBar(
            self, height=10, corner_radius=6,
            fg_color=BG_PANEL_2, progress_color=accent,
        )
        self.bar.set(0)
        self.bar.grid(row=0, column=1, sticky="ew", pady=3)

        self.value_lbl = ctk.CTkLabel(
            self, text="--", width=122, anchor="e",
            font=ctk.CTkFont(size=13, weight="bold"), text_color=TXT_BRIGHT,
        )
        self.value_lbl.grid(row=0, column=2, padx=(10, 0), pady=3, sticky="e")

    def update_bar(self, pct: float, text: str, color: str | None = None):
        self.bar.set(max(0.0, min(1.0, pct / 100.0)))
        self.bar.configure(progress_color=color or self.accent)
        self.value_lbl.configure(text=text)


class AreaTelemetryChart(ctk.CTkFrame):
    def __init__(
        self,
        master,
        title: str,
        color: str,
        unit: str = "%",
        dynamic_scale: bool = False,
        max_fixed: float = 100.0,
        height: int = 135,
    ):
        super().__init__(
            master, fg_color=BG_PANEL, corner_radius=16,
            border_width=1, border_color=BORDER_LINE,
        )
        self.color = color
        self.unit = unit
        self.dynamic_scale = dynamic_scale
        self.max_fixed = max_fixed
        self.history: deque[float] = deque([0.0] * HISTORY_CAP, maxlen=HISTORY_CAP)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(12, 4))

        ctk.CTkLabel(
            top, text=title,
            font=ctk.CTkFont(size=14, weight="bold"), text_color=TXT_BRIGHT,
        ).pack(side="left")

        self.meta_lbl = ctk.CTkLabel(
            top, text="Ort: 0  •  Tepe: 0",
            font=ctk.CTkFont(size=12), text_color=TXT_MUTED,
        )
        self.meta_lbl.pack(side="left", padx=(14, 0))

        self.now_lbl = ctk.CTkLabel(
            top, text="0",
            font=ctk.CTkFont(size=16, weight="bold"), text_color=color,
        )
        self.now_lbl.pack(side="right")

        self.canvas = ctk.CTkCanvas(
            self, height=height, highlightthickness=0, bg=BG_CANVAS,
        )
        self.canvas.pack(fill="both", expand=True, padx=16, pady=(4, 14))
        self.canvas.bind("<Configure>", lambda _e: self._render())

    def _fmt_val(self, v: float) -> str:
        if self.unit == "%":
            return f"%{v:.0f}"
        if self.unit == "MB/s":
            return f"{v:.1f} MB/s"
        if self.unit == " °C":
            return f"{v:.1f} °C"
        return f"{v:.0f}{self.unit}"

    def push(self, raw_val: float):
        val = max(0.0, raw_val if self.dynamic_scale else min(self.max_fixed, raw_val))
        self.history.append(val)
        avg = sum(self.history) / len(self.history)
        peak = max(self.history)
        self.now_lbl.configure(text=self._fmt_val(val))
        self.meta_lbl.configure(text=f"Ort: {self._fmt_val(avg)}  •  Tepe: {self._fmt_val(peak)}")
        self._render()

    def _render(self):
        self.canvas.delete("all")
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 2 or h <= 2:
            return

        pad = 8
        inner_h = max(1, h - pad * 2)
        max_ref = max(max(self.history), 1.0) if self.dynamic_scale else self.max_fixed

        for frac in (0.25, 0.5, 0.75):
            y = pad + inner_h * (1.0 - frac)
            self.canvas.create_line(0, y, w, y, fill="#162238", dash=(2, 4))
            ref_val = max_ref * frac
            tag = f"{int(ref_val)}%" if (not self.dynamic_scale and self.unit == "%") else f"{ref_val:.0f}"
            self.canvas.create_text(
                8, y - 7, text=tag, anchor="w",
                fill=TXT_MUTED, font=("Segoe UI", 8),
            )

        n = len(self.history)
        step = w / (n - 1) if n > 1 else w
        pts = []
        for idx, v in enumerate(self.history):
            x = idx * step
            norm = min(1.0, v / max_ref)
            y = pad + inner_h * (1.0 - norm)
            pts.append((x, y))

        if len(pts) >= 2:
            flat = [c for p in pts for c in p]
            poly = flat + [w, h, 0, h]
            self.canvas.create_polygon(*poly, fill=self.color, stipple="gray12", outline="")
            self.canvas.create_line(*flat, fill=self.color, width=2.2, smooth=True)
            lx, ly = pts[-1]
            self.canvas.create_oval(
                lx - 4, ly - 4, lx + 4, ly + 4,
                fill=self.color, outline=TXT_BRIGHT, width=1.5,
            )


class MiniOverlayWindow(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("VORTEX HUD")
        self.geometry("275x120+40+40")
        self.resizable(False, False)
        self.configure(fg_color=BG_ROOT)
        try:
            self.attributes("-topmost", True)
            self.attributes("-alpha", 0.92)
        except Exception:
            pass

        frame = ctk.CTkFrame(
            self, fg_color=BG_PANEL, corner_radius=12,
            border_width=1, border_color=BORDER_GLOW,
        )
        frame.pack(fill="both", expand=True, padx=6, pady=6)

        ctk.CTkLabel(
            frame, text="VORTEX LIVE HUD",
            font=ctk.CTkFont(size=10, weight="bold"), text_color=COL_CYAN,
        ).pack(anchor="w", padx=10, pady=(6, 2))

        self.hud_stats = ctk.CTkLabel(
            frame, text="CPU --%  |  --°C\nGPU --%  |  --°C",
            justify="left", font=ctk.CTkFont(family="Consolas", size=12, weight="bold"),
            text_color=TXT_BRIGHT,
        )
        self.hud_stats.pack(anchor="w", padx=10, pady=(2, 6))

    def set_text(self, text: str):
        if self.winfo_exists():
            self.hud_stats.configure(text=text)


class VortexStudioApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        self.config_path = os.path.join(self.base_dir, CONFIG_FILE)
        self.cfg = self._load_config()

        self.title("VORTEX STUDIO // Sistem & Sıcaklık Merkezi")
        self.geometry("1040x770")
        self.minsize(820, 620)
        self.configure(fg_color=BG_ROOT)

        icon_path = os.path.join(self.base_dir, ICON_FILE)
        if os.path.exists(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

        self.poll_ms = self.cfg.get("poll_ms", 1000)
        self.alert_pct = self.cfg.get("alert_pct", 85)
        self.alert_temp = self.cfg.get("alert_temp", 82)
        self.gaming_mode = False
        self._active = True
        self._overlay: MiniOverlayWindow | None = None

        self._temp_reader = TemperatureReader()
        self._temp_reader.start()

        self._last_net = psutil.net_io_counters()
        self._last_ts = time.monotonic()
        self._core_labels: list[ctk.CTkLabel] = []

        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_top_header()
        self._build_alert_bar()
        self._build_main_tabs()
        self._build_bottom_bar()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._schedule_next()

    def _load_config(self) -> dict:
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass
        return {}

    def _save_config(self):
        payload = {
            "poll_ms": self.poll_ms,
            "alert_pct": self.alert_pct,
            "alert_temp": self.alert_temp,
            "mount": getattr(self, "mount_var", None).get() if hasattr(self, "mount_var") else None,
        }
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _build_top_header(self):
        hdr = ctk.CTkFrame(
            self, fg_color=BG_PANEL, corner_radius=16,
            border_width=1, border_color=BORDER_LINE,
        )
        hdr.grid(row=0, column=0, padx=18, pady=(14, 6), sticky="ew")
        hdr.grid_columnconfigure(1, weight=1)

        brand = ctk.CTkFrame(hdr, fg_color="transparent")
        brand.grid(row=0, column=0, padx=16, pady=12, sticky="w")
        ctk.CTkLabel(
            brand, text="VORTEX STUDIO",
            font=ctk.CTkFont(size=17, weight="bold"), text_color=COL_CYAN,
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand, text=f"{platform.system()} {platform.release()}  •  {platform.node()}",
            font=ctk.CTkFont(size=12), text_color=TXT_SOFT,
        ).pack(anchor="w")

        kpis = ctk.CTkFrame(hdr, fg_color="transparent")
        kpis.grid(row=0, column=1, padx=12, pady=12, sticky="e")

        self.kpi_cpu = self._make_kpi(kpis, "CPU", COL_CYAN)
        self.kpi_ram = self._make_kpi(kpis, "RAM", COL_BLUE)
        self.kpi_gpu = self._make_kpi(kpis, "GPU", COL_PURPLE)
        self.kpi_temp = self._make_kpi(kpis, "SICAKLIK", COL_AMBER)
        self.kpi_score = self._make_kpi(kpis, "SKOR", COL_GREEN)

        for k in (self.kpi_cpu, self.kpi_ram, self.kpi_gpu, self.kpi_temp, self.kpi_score):
            k.pack(side="left", padx=4)

        actions = ctk.CTkFrame(hdr, fg_color="transparent")
        actions.grid(row=0, column=2, padx=(4, 16), pady=12, sticky="e")

        self.btn_gaming = ctk.CTkButton(
            actions, text="Oyun Modu: Kapalı", width=135,
            fg_color=BG_PANEL_2, hover_color="#1f2e4d",
            border_width=1, border_color=BORDER_GLOW,
            command=self._toggle_gaming_mode,
        )
        self.btn_gaming.pack(side="top", pady=(0, 4))

        ctk.CTkButton(
            actions, text="Mini HUD Aç/Kapat", width=135,
            fg_color=BG_PANEL_2, hover_color="#1f2e4d",
            border_width=1, border_color=BORDER_LINE,
            command=self._toggle_overlay,
        ).pack(side="bottom")

    def _make_kpi(self, parent, title: str, accent: str) -> ctk.CTkFrame:
        box = ctk.CTkFrame(
            parent, fg_color=BG_PANEL_2, corner_radius=12,
            border_width=1, border_color=BORDER_LINE,
        )
        ctk.CTkLabel(box, text=title, font=ctk.CTkFont(size=10, weight="bold"), text_color=accent).pack(
            padx=11, pady=(5, 0)
        )
        lbl = ctk.CTkLabel(box, text="--", font=ctk.CTkFont(size=14, weight="bold"), text_color=TXT_BRIGHT)
        lbl.pack(padx=11, pady=(0, 5))
        box.val = lbl
        return box

    def _build_alert_bar(self):
        self.alert_label = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12, weight="bold"),
            text_color=TXT_BRIGHT, fg_color=COL_RED, corner_radius=10,
        )

    def _build_main_tabs(self):
        self.tabs = ctk.CTkTabview(
            self, corner_radius=16,
            fg_color=BG_PANEL_2,
            segmented_button_fg_color=BG_PANEL,
            segmented_button_selected_color=COL_BLUE,
            segmented_button_selected_hover_color="#2563eb",
            segmented_button_unselected_color=BG_PANEL,
            segmented_button_unselected_hover_color="#1b2842",
            text_color=TXT_BRIGHT,
        )
        self.tabs.grid(row=2, column=0, padx=18, pady=(4, 10), sticky="nsew")

        self.tab_overview = self.tabs.add("Genel Bakış")
        self.tab_graphs = self.tabs.add("Grafikler")
        self.tab_cores = self.tabs.add("Çekirdekler")
        self.tab_procs = self.tabs.add("Süreçler")
        self.tab_specs = self.tabs.add("Donanım")
        self.tab_settings = self.tabs.add("Ayarlar")

        self._init_overview()
        self._init_graphs()
        self._init_cores()
        self._init_procs()
        self._init_specs()
        self._init_settings()

    def _build_bottom_bar(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=3, column=0, padx=20, pady=(0, 12), sticky="ew")
        bar.grid_columnconfigure(0, weight=1)

        self.status_lbl = ctk.CTkLabel(
            bar, text="Telemetri hazır", font=ctk.CTkFont(size=11), text_color=TXT_MUTED,
        )
        self.status_lbl.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            bar, text="yapımcı: siyahej  •  VORTEX STUDIO",
            font=ctk.CTkFont(size=11), text_color=TXT_MUTED,
        ).grid(row=0, column=1, sticky="e")

    def _toggle_gaming_mode(self):
        self.gaming_mode = not self.gaming_mode
        if self.gaming_mode:
            self.poll_ms = 500
            self.alert_pct = min(self.alert_pct, 80)
            self.alert_temp = min(self.alert_temp, 78)
            self.btn_gaming.configure(
                text="Oyun Modu: AÇIK", fg_color=COL_GREEN, text_color=BG_ROOT, border_color=COL_GREEN
            )
            self.status_lbl.configure(
                text="Oyun Modu aktif: 0.5 sn örnekleme ve sıkı sıcaklık/yük eşiği.",
                text_color=COL_GREEN,
            )
        else:
            self.poll_ms = self.cfg.get("poll_ms", 1000)
            self.alert_pct = self.cfg.get("alert_pct", 85)
            self.alert_temp = self.cfg.get("alert_temp", 82)
            self.btn_gaming.configure(
                text="Oyun Modu: Kapalı", fg_color=BG_PANEL_2, text_color=TXT_BRIGHT, border_color=BORDER_GLOW
            )
            self.status_lbl.configure(text="Standart izleme moduna dönüldü.", text_color=TXT_MUTED)
        self._save_config()

    def _toggle_overlay(self):
        if self._overlay is not None and self._overlay.winfo_exists():
            self._overlay.destroy()
            self._overlay = None
        else:
            self._overlay = MiniOverlayWindow(self)

    def _init_overview(self):
        scroll = ctk.CTkScrollableFrame(self.tab_overview, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure((0, 1), weight=1)

        c_cpu = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        c_cpu.grid(row=0, column=0, padx=6, pady=6, sticky="nsew")
        ctk.CTkLabel(c_cpu, text="İşlemci (CPU)", font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_CYAN).pack(
            anchor="w", padx=16, pady=(14, 8)
        )
        self.ov_cpu = ProGauge(c_cpu, "Toplam Yük", COL_CYAN)
        self.ov_cpu.pack(fill="x", padx=16, pady=2)
        self.ov_freq = ProGauge(c_cpu, "Frekans", COL_BLUE)
        self.ov_freq.pack(fill="x", padx=16, pady=(2, 14))

        c_ram = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        c_ram.grid(row=0, column=1, padx=6, pady=6, sticky="nsew")
        ctk.CTkLabel(c_ram, text="Bellek (RAM)", font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_BLUE).pack(
            anchor="w", padx=16, pady=(14, 8)
        )
        self.ov_ram = ProGauge(c_ram, "Kullanım", COL_BLUE)
        self.ov_ram.pack(fill="x", padx=16, pady=2)
        self.ov_ram_sub = ctk.CTkLabel(
            c_ram, text="-- / --", anchor="w", font=ctk.CTkFont(size=12), text_color=TXT_SOFT
        )
        self.ov_ram_sub.pack(fill="x", padx=16, pady=(6, 14))

        c_gpu = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        c_gpu.grid(row=1, column=0, padx=6, pady=6, sticky="nsew")
        g_head = ctk.CTkFrame(c_gpu, fg_color="transparent")
        g_head.pack(fill="x", padx=16, pady=(14, 8))
        self.ov_gpu_title = ctk.CTkLabel(
            g_head, text="Ekran Kartı (GPU)", font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_PURPLE
        )
        self.ov_gpu_title.pack(side="left")

        gpu_names = ["GPU 0"]
        if HAS_GPU:
            gpus = GPUtil.getGPUs()
            if len(gpus) > 1:
                gpu_names = [f"GPU {i}" for i in range(len(gpus))]
        self.gpu_idx_var = ctk.StringVar(value=gpu_names[0])
        if len(gpu_names) > 1:
            ctk.CTkOptionMenu(
                g_head, values=gpu_names, variable=self.gpu_idx_var, width=85,
                fg_color=BG_PANEL_2, button_color="#1f2e4d",
            ).pack(side="right")

        self.ov_gpu = ProGauge(c_gpu, "GPU Yükü", COL_PURPLE)
        self.ov_gpu.pack(fill="x", padx=16, pady=2)
        self.ov_vram = ProGauge(c_gpu, "VRAM", COL_PINK)
        self.ov_vram.pack(fill="x", padx=16, pady=(2, 14))
        if not HAS_GPU:
            self.ov_gpu.value_lbl.configure(text="GPUtil yok")

        c_temp = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        c_temp.grid(row=1, column=1, padx=6, pady=6, sticky="nsew")
        ctk.CTkLabel(
            c_temp, text="Sıcaklık Sensörleri",
            font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_AMBER,
        ).pack(anchor="w", padx=16, pady=(14, 8))
        self.ov_cpu_temp = ctk.CTkLabel(
            c_temp, text="CPU Sıcaklığı: -- °C", anchor="w",
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TXT_MUTED,
        )
        self.ov_cpu_temp.pack(fill="x", padx=16, pady=(2, 2))
        self.ov_gpu_temp = ctk.CTkLabel(
            c_temp, text="GPU Sıcaklığı: -- °C", anchor="w",
            font=ctk.CTkFont(size=15, weight="bold"), text_color=TXT_MUTED,
        )
        self.ov_gpu_temp.pack(fill="x", padx=16, pady=(2, 4))
        self.ov_temp_sub = ctk.CTkLabel(
            c_temp, text="Sensör kaynağı taranıyor...", anchor="w",
            font=ctk.CTkFont(size=12), text_color=TXT_SOFT,
        )
        self.ov_temp_sub.pack(fill="x", padx=16, pady=(2, 14))

        c_disk = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        c_disk.grid(row=2, column=0, columnspan=2, padx=6, pady=6, sticky="ew")
        d_top = ctk.CTkFrame(c_disk, fg_color="transparent")
        d_top.pack(fill="x", padx=16, pady=(14, 8))
        ctk.CTkLabel(d_top, text="Depolama & Ağ", font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_AMBER).pack(
            side="left"
        )

        mounts = []
        for p in psutil.disk_partitions(all=False):
            if p.mountpoint not in mounts:
                mounts.append(p.mountpoint)
        if not mounts:
            mounts = ["C:\\" if platform.system() == "Windows" else "/"]

        saved_mount = self.cfg.get("mount")
        default_mount = saved_mount if saved_mount in mounts else mounts[0]
        self.mount_var = ctk.StringVar(value=default_mount)
        ctk.CTkOptionMenu(
            d_top, values=mounts, variable=self.mount_var, width=115,
            fg_color=BG_PANEL_2, button_color="#1f2e4d",
            command=lambda _v: self._save_config(),
        ).pack(side="right")

        self.ov_disk = ProGauge(c_disk, "Doluluk", COL_AMBER)
        self.ov_disk.pack(fill="x", padx=16, pady=(0, 4))
        self.ov_disk_sub = ctk.CTkLabel(
            c_disk, text="Boş: --  •  Ağ: ↓ -- / ↑ --", anchor="w", font=ctk.CTkFont(size=12), text_color=TXT_SOFT
        )
        self.ov_disk_sub.pack(fill="x", padx=16, pady=(4, 14))

    def _init_graphs(self):
        scroll = ctk.CTkScrollableFrame(self.tab_graphs, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure((0, 1), weight=1)

        self.gr_cpu = AreaTelemetryChart(scroll, "CPU Kullanımı", COL_CYAN, unit="%", height=130)
        self.gr_cpu.grid(row=0, column=0, padx=6, pady=6, sticky="ew")

        self.gr_ram = AreaTelemetryChart(scroll, "RAM Kullanımı", COL_BLUE, unit="%", height=130)
        self.gr_ram.grid(row=0, column=1, padx=6, pady=6, sticky="ew")

        self.gr_temp = AreaTelemetryChart(
            scroll, "CPU Sıcaklığı", COL_AMBER, unit=" °C", dynamic_scale=False, max_fixed=105.0, height=130
        )
        self.gr_temp.grid(row=1, column=0, padx=6, pady=6, sticky="ew")

        self.gr_gpu = (
            AreaTelemetryChart(scroll, "GPU Kullanımı", COL_PURPLE, unit="%", height=130)
            if HAS_GPU else None
        )
        if self.gr_gpu:
            self.gr_gpu.grid(row=1, column=1, padx=6, pady=6, sticky="ew")

    def _init_cores(self):
        scroll = ctk.CTkScrollableFrame(self.tab_cores, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        card = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        card.pack(fill="x", padx=6, pady=6)
        ctk.CTkLabel(
            card, text="Mantıksal Çekirdek Yükleri",
            font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_CYAN,
        ).pack(anchor="w", padx=16, pady=(14, 10))

        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=(0, 16))

        n_cores = psutil.cpu_count(logical=True) or 4
        cols = 4
        for c in range(cols):
            grid.grid_columnconfigure(c, weight=1)

        for idx in range(n_cores):
            r = idx // cols
            c = idx % cols
            tile = ctk.CTkFrame(
                grid, fg_color=BG_PANEL_2, corner_radius=10,
                border_width=1, border_color=BORDER_LINE,
            )
            tile.grid(row=r, column=c, padx=4, pady=4, sticky="ew")
            ctk.CTkLabel(
                tile, text=f"CPU #{idx}", font=ctk.CTkFont(size=11, weight="bold"), text_color=TXT_SOFT
            ).pack(pady=(6, 0))
            lbl = ctk.CTkLabel(
                tile, text="0%", font=ctk.CTkFont(size=14, weight="bold"), text_color=COL_GREEN
            )
            lbl.pack(pady=(0, 6))
            self._core_labels.append(lbl)

    def _init_procs(self):
        f = self.tab_procs
        f.grid_columnconfigure(0, weight=1)
        f.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(f, fg_color="transparent")
        bar.grid(row=0, column=0, padx=6, pady=(6, 8), sticky="ew")
        bar.grid_columnconfigure(0, weight=1)

        self.proc_search = ctk.CTkEntry(
            bar, placeholder_text="Süreç adına göre ara...",
            fg_color=BG_PANEL, border_color=BORDER_LINE,
        )
        self.proc_search.grid(row=0, column=0, padx=(0, 8), sticky="ew")

        self.proc_pid = ctk.CTkEntry(
            bar, placeholder_text="PID", width=85,
            fg_color=BG_PANEL, border_color=BORDER_LINE,
        )
        self.proc_pid.grid(row=0, column=1, padx=(0, 8))

        ctk.CTkButton(
            bar, text="Görevi Sonlandır", width=130,
            fg_color=COL_RED, hover_color="#e11d48",
            command=self._kill_proc,
        ).grid(row=0, column=2)

        self.proc_box = ctk.CTkTextbox(
            f, fg_color=BG_PANEL, text_color=TXT_BRIGHT,
            border_width=1, border_color=BORDER_LINE,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.proc_box.grid(row=1, column=0, padx=6, pady=(0, 6), sticky="nsew")
        self.proc_box.configure(state="disabled")

    def _kill_proc(self):
        raw = self.proc_pid.get().strip()
        if not raw.isdigit():
            self.status_lbl.configure(text="Geçerli bir sayısal PID girin.", text_color=COL_AMBER)
            return
        pid = int(raw)
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            proc.terminate()
            self.proc_pid.delete(0, "end")
            self.status_lbl.configure(text=f"Sonlandırıldı: {name} (PID {pid})", text_color=COL_GREEN)
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            self.status_lbl.configure(text=f"İşlem reddedildi: {exc}", text_color=COL_RED)

    def _init_specs(self):
        scroll = ctk.CTkScrollableFrame(self.tab_specs, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        self.specs_loading = ctk.CTkLabel(
            scroll, text="Sistem donanımı taranıyor...",
            font=ctk.CTkFont(size=13), text_color=TXT_SOFT,
        )
        self.specs_loading.pack(pady=24)
        threading.Thread(target=self._specs_thread, args=(scroll,), daemon=True).start()

    def _specs_thread(self, container):
        data = collect_system_specs()
        if self._active:
            self.after(0, lambda: self._specs_ui(container, data))

    def _specs_ui(self, container, data: dict):
        if not self._active:
            return
        self.specs_loading.destroy()

        groups = [
            ("Sistem & Anakart", [
                f"İşletim Sistemi: {data['os']} ({data['arch']})",
                f"Makine Adı: {data['host']}",
                f"Anakart: {data['board']}",
                f"BIOS: {data['bios']}",
            ]),
            ("İşlemci & Bellek", [
                f"CPU: {data['cpu']}",
                f"Çekirdek Yapısı: {data['phys_cores']} Fiziksel / {data['log_cores']} Mantıksal",
                f"Toplam RAM: {data['ram_total']}",
            ]),
            ("RAM Modülleri", data["ram_modules"] or ["Detaylı modül bilgisi okunamadı."]),
            ("Diskler", data["drives"] or ["Disk bilgisi bulunamadı."]),
        ]

        for heading, rows in groups:
            card = ctk.CTkFrame(container, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
            card.pack(fill="x", padx=6, pady=6)
            ctk.CTkLabel(card, text=heading, font=ctk.CTkFont(size=15, weight="bold"), text_color=COL_CYAN).pack(
                anchor="w", padx=16, pady=(14, 6)
            )
            for item in rows:
                ctk.CTkLabel(
                    card, text=f"• {item}", anchor="w", justify="left",
                    wraplength=860, font=ctk.CTkFont(size=13), text_color=TXT_BRIGHT,
                ).pack(anchor="w", padx=16, pady=2)
            ctk.CTkLabel(card, text="", height=6).pack()

    def _init_settings(self):
        card = ctk.CTkFrame(self.tab_settings, fg_color=BG_PANEL, corner_radius=16, border_width=1, border_color=BORDER_LINE)
        card.pack(fill="x", padx=8, pady=10)

        ctk.CTkLabel(card, text="Yenileme Hızı", font=ctk.CTkFont(size=15, weight="bold"), text_color=TXT_BRIGHT).pack(
            anchor="w", padx=18, pady=(16, 6)
        )
        rev_map = {500: "Ultra (0.5 sn)", 1000: "Standart (1 sn)", 2000: "Düşük Yük (2 sn)"}
        menu = ctk.CTkOptionMenu(
            card, values=["Ultra (0.5 sn)", "Standart (1 sn)", "Düşük Yük (2 sn)"],
            command=self._on_poll_change, fg_color=BG_PANEL_2, button_color="#1f2e4d",
        )
        menu.set(rev_map.get(self.poll_ms, "Standart (1 sn)"))
        menu.pack(anchor="w", padx=18, pady=(0, 14))

        ctk.CTkLabel(card, text="Yük Uyarı Eşiği (%)", font=ctk.CTkFont(size=15, weight="bold"), text_color=TXT_BRIGHT).pack(
            anchor="w", padx=18, pady=(4, 2)
        )
        self.alert_val_lbl = ctk.CTkLabel(
            card, text=f"%{self.alert_pct}", font=ctk.CTkFont(size=13, weight="bold"), text_color=COL_AMBER
        )
        self.alert_val_lbl.pack(anchor="w", padx=18)

        slider = ctk.CTkSlider(
            card, from_=50, to=99, number_of_steps=49,
            command=self._on_alert_change, progress_color=COL_AMBER, button_color=COL_CYAN,
        )
        slider.set(self.alert_pct)
        slider.pack(fill="x", padx=18, pady=(4, 14))

        ctk.CTkLabel(card, text="Sıcaklık Uyarı Eşiği (°C)", font=ctk.CTkFont(size=15, weight="bold"), text_color=TXT_BRIGHT).pack(
            anchor="w", padx=18, pady=(4, 2)
        )
        self.temp_alert_lbl = ctk.CTkLabel(
            card, text=f"{self.alert_temp} °C", font=ctk.CTkFont(size=13, weight="bold"), text_color=COL_RED
        )
        self.temp_alert_lbl.pack(anchor="w", padx=18)

        temp_slider = ctk.CTkSlider(
            card, from_=55, to=100, number_of_steps=45,
            command=self._on_temp_alert_change, progress_color=COL_RED, button_color=COL_AMBER,
        )
        temp_slider.set(self.alert_temp)
        temp_slider.pack(fill="x", padx=18, pady=(4, 18))

    def _on_poll_change(self, choice: str):
        self.poll_ms = {"Ultra (0.5 sn)": 500, "Standart (1 sn)": 1000, "Düşük Yük (2 sn)": 2000}.get(choice, 1000)
        self._save_config()

    def _on_alert_change(self, value: float):
        self.alert_pct = round(value)
        self.alert_val_lbl.configure(text=f"%{self.alert_pct}")
        self._save_config()

    def _on_temp_alert_change(self, value: float):
        self.alert_temp = round(value)
        self.temp_alert_lbl.configure(text=f"{self.alert_temp} °C")
        self._save_config()

    def _on_close(self):
        self._active = False
        self._temp_reader.stop()
        self._save_config()
        if self._overlay is not None and self._overlay.winfo_exists():
            self._overlay.destroy()
        self.destroy()

    def _schedule_next(self):
        if not self._active:
            return
        try:
            self._refresh_all()
        except Exception as exc:
            self.status_lbl.configure(text=f"Telemetri uyarısı: {exc}", text_color=COL_AMBER)
        if self._active:
            self.after(self.poll_ms, self._schedule_next)

    def _refresh_all(self):
        cpu_temp, gpu_temp_sensor, temp_src = self._temp_reader.snapshot()

        cpu_pct = psutil.cpu_percent(interval=None)
        per_cores = psutil.cpu_percent(interval=None, percpu=True)
        freq = psutil.cpu_freq()
        mhz = freq.current if freq else 0.0

        ram = psutil.virtual_memory()
        try:
            disk = psutil.disk_usage(self.mount_var.get())
        except OSError:
            disk = psutil.disk_usage("C:\\" if platform.system() == "Windows" else "/")

        net = psutil.net_io_counters()
        now = time.monotonic()
        dt = max(now - self._last_ts, 0.1)
        up_bps = (net.bytes_sent - self._last_net.bytes_sent) / dt
        down_bps = (net.bytes_recv - self._last_net.bytes_recv) / dt
        self._last_net = net
        self._last_ts = now

        gpu_obj = None
        gpu_pct = 0.0
        gpu_temp = gpu_temp_sensor
        if HAS_GPU:
            gpus = GPUtil.getGPUs()
            if gpus:
                idx = 0
                raw_sel = self.gpu_idx_var.get().replace("GPU", "").strip()
                if raw_sel.isdigit() and int(raw_sel) < len(gpus):
                    idx = int(raw_sel)
                gpu_obj = gpus[idx]
                gpu_pct = gpu_obj.load * 100.0
                if gpu_obj.temperature is not None:
                    gpu_temp = float(gpu_obj.temperature)

        peak_temp = max([t for t in (cpu_temp, gpu_temp) if t is not None], default=None)

        load_ref = max(cpu_pct, ram.percent, gpu_pct if gpu_obj else 0.0)
        temp_penalty = max(0.0, ((peak_temp or 45.0) - 65.0) * 0.5)
        score = max(0, min(100, round(100 - (load_ref * 0.60 + (cpu_pct + ram.percent) * 0.15 + temp_penalty))))

        self.kpi_cpu.val.configure(text=f"%{cpu_pct:.0f}", text_color=severity_color(cpu_pct))
        self.kpi_ram.val.configure(text=f"%{ram.percent:.0f}", text_color=severity_color(ram.percent))
        if gpu_obj:
            self.kpi_gpu.val.configure(text=f"%{gpu_pct:.0f}", text_color=severity_color(gpu_pct))
        else:
            self.kpi_gpu.val.configure(text="N/A", text_color=TXT_MUTED)

        if peak_temp is not None:
            self.kpi_temp.val.configure(text=f"{peak_temp:.0f}°C", text_color=temp_color(peak_temp))
        else:
            self.kpi_temp.val.configure(text="--°C", text_color=TXT_MUTED)

        self.kpi_score.val.configure(text=f"{score}", text_color=severity_color(100 - score))

        self.ov_cpu.update_bar(cpu_pct, f"%{cpu_pct:.0f}", severity_color(cpu_pct))
        self.ov_freq.update_bar(min(100.0, (mhz / 5200.0) * 100.0) if mhz else 0.0, f"{mhz:.0f} MHz" if mhz else "--", COL_BLUE)

        self.ov_ram.update_bar(ram.percent, f"%{ram.percent:.0f}", severity_color(ram.percent))
        self.ov_ram_sub.configure(text=f"{fmt_gb(ram.used)} / {fmt_gb(ram.total)} kullanımda")

        if gpu_obj:
            self.ov_gpu_title.configure(text=f"GPU — {gpu_obj.name}")
            self.ov_gpu.update_bar(gpu_pct, f"%{gpu_pct:.0f}", severity_color(gpu_pct))
            vram_pct = (gpu_obj.memoryUsed / max(gpu_obj.memoryTotal, 1)) * 100.0
            self.ov_vram.update_bar(vram_pct, f"{gpu_obj.memoryUsed:.0f}/{gpu_obj.memoryTotal:.0f} MB", severity_color(vram_pct))

        if cpu_temp is not None:
            self.ov_cpu_temp.configure(text=f"CPU Sıcaklığı: {cpu_temp:.1f} °C", text_color=temp_color(cpu_temp))
        else:
            self.ov_cpu_temp.configure(text="CPU Sıcaklığı: Sensör okunamadı", text_color=TXT_MUTED)

        if gpu_temp is not None:
            self.ov_gpu_temp.configure(text=f"GPU Sıcaklığı: {gpu_temp:.1f} °C", text_color=temp_color(gpu_temp))
        else:
            self.ov_gpu_temp.configure(text="GPU Sıcaklığı: -- °C", text_color=TXT_MUTED)

        self.ov_temp_sub.configure(text=f"Kaynak: {temp_src}  •  Eşik: {self.alert_temp} °C")

        self.ov_disk.update_bar(disk.percent, f"%{disk.percent:.1f}", severity_color(disk.percent))
        self.ov_disk_sub.configure(
            text=f"Boş: {fmt_gb(disk.free)}  •  Ağ: ↓ {fmt_speed(down_bps)} / ↑ {fmt_speed(up_bps)}"
        )

        self.gr_cpu.push(cpu_pct)
        self.gr_ram.push(ram.percent)
        self.gr_temp.push(cpu_temp if cpu_temp is not None else 0.0)
        if self.gr_gpu:
            self.gr_gpu.push(gpu_pct)

        if self.tabs.get() == "Çekirdekler":
            for i, c_pct in enumerate(per_cores):
                if i < len(self._core_labels):
                    self._core_labels[i].configure(text=f"%{c_pct:.0f}", text_color=severity_color(c_pct))

        if self.tabs.get() == "Süreçler":
            self._update_proc_table()

        if self._overlay is not None and self._overlay.winfo_exists():
            c_t_str = f"{cpu_temp:.0f}°C" if cpu_temp is not None else "--°C"
            g_t_str = f"{gpu_temp:.0f}°C" if gpu_temp is not None else "--°C"
            g_u_str = f"%{gpu_pct:.0f}" if gpu_obj else "N/A"
            self._overlay.set_text(
                f"CPU %{cpu_pct:.0f}  |  {c_t_str}\n"
                f"GPU {g_u_str}  |  {g_t_str}"
            )

        warns = []
        if cpu_pct >= self.alert_pct:
            warns.append(f"CPU %{cpu_pct:.0f}")
        if ram.percent >= self.alert_pct:
            warns.append(f"RAM %{ram.percent:.0f}")
        if gpu_obj and gpu_pct >= self.alert_pct:
            warns.append(f"GPU %{gpu_pct:.0f}")
        if cpu_temp is not None and cpu_temp >= self.alert_temp:
            warns.append(f"CPU {cpu_temp:.0f}°C")
        if gpu_temp is not None and gpu_temp >= self.alert_temp:
            warns.append(f"GPU {gpu_temp:.0f}°C")

        if warns:
            self.alert_label.configure(text="⚠ UYARI: " + "  •  ".join(warns))
            self.alert_label.grid(row=1, column=0, padx=18, pady=(0, 4), sticky="ew")
        else:
            self.alert_label.grid_remove()

        mode_tag = " [OYUN MODU]" if self.gaming_mode else ""
        t_stat = f"{peak_temp:.0f}°C" if peak_temp is not None else "--°C"
        self.status_lbl.configure(
            text=f"Güncellendi: {datetime.now().strftime('%H:%M:%S')}  •  Sıcaklık: {t_stat}  •  Skor: {score}/100{mode_tag}",
            text_color=TXT_MUTED,
        )

    def _update_proc_table(self):
        q = self.proc_search.get().strip().lower()
        rows = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
            try:
                info = p.info
                name = info.get("name") or "?"
                if q and q not in name.lower():
                    continue
                rows.append((
                    info.get("pid", 0),
                    name,
                    info.get("cpu_percent") or 0.0,
                    info.get("memory_percent") or 0.0,
                ))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        rows.sort(key=lambda x: x[2], reverse=True)
        lines = [f"{'PID':>7}  {'CPU':>6}  {'RAM':>6}  {'SÜREÇ ADI'}", "-" * 64]
        for pid, name, c, m in rows[:35]:
            lines.append(f"{pid:>7}  {c:>5.1f}%  {m:>5.1f}%  {name[:36]}")

        self.proc_box.configure(state="normal")
        self.proc_box.delete("1.0", "end")
        self.proc_box.insert("1.0", "\n".join(lines))
        self.proc_box.configure(state="disabled")


if __name__ == "__main__":
    VortexStudioApp().mainloop()