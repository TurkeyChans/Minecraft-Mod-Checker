import ctypes
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

try:
    import winreg
except ImportError:
    winreg = None


# Folders
DESKTOP_DIR = Path(r"C:\Users\louis\Desktop")
if not DESKTOP_DIR.exists():
    DESKTOP_DIR = Path.home() / "Desktop"

TEST_MODS_DIR = DESKTOP_DIR / "test_mods"
SESSIONS_DIR = TEST_MODS_DIR / "sessions"
WORKSPACES_DIR = TEST_MODS_DIR / "workspaces"
JAVA_DIR = TEST_MODS_DIR / "java_versions"
SKIP_DIRS = {"sessions", "workspaces", "java_versions", "__pycache__"}
OLD_SKIP_DIRS = {
    "saves",
    "logs",
    "assets",
    "libraries",
    "resourcepacks",
    "texturepacks",
    "mods",
    "src",
    "patches",
    "__pycache__",
    ".git",
    ".gradle",
}

APP_VERSION = "v11 - Auto-Runs Old Zips + Clean UI + Auto Close Log"
PATCH_START = "// --- MOD_TESTER_START ---"
PATCH_END = "// --- MOD_TESTER_END ---"
CONSOLE_LOG_NAME = "mod_tester_console.log"
DEOBF_DIR_NAME = "mod_tester_libs"
DEFAULT_GRADLE_RAM_GB = 4

REQUIRED_JAVAS = (8, 17, 21, 25)
OVERRIDE_CHOICES = ["Auto", "Java 8", "Java 17", "Java 21", "Java 25"]
ADOPTIUM_ZIP_URL = (
    "https://api.adoptium.net/v3/binary/latest/{ver}/ga/windows/x64/jdk/hotspot/normal/eclipse?project=jdk"
)

JAVA_NOTE_TAG_RE = re.compile(r"^\[Java [^\]]+\]\s*", re.I)
SRG_TOKEN_RE = re.compile(r"^[mf]_\d+_?$")
SRG_METHOD_RE = re.compile(r"^m_\d+_?$")
SRG_FIELD_RE = re.compile(r"^f_\d+_?$")

PRIMITIVE_DESC = {
    "void": "V",
    "boolean": "Z",
    "byte": "B",
    "char": "C",
    "short": "S",
    "int": "I",
    "long": "J",
    "float": "F",
    "double": "D",
}

ERROR_KEYS = (
    "caused by:",
    "nosuchmethoderror",
    "noclassdeffounderror",
    "classnotfoundexception",
    "mixintransformererror",
    "outofmemoryerror",
    "modloadingexception",
    "resolutionexception",
    "unsupported class file major version",
    "requires minecraft",
    "requires forge",
    "needs language provider",
    "duplicate",
    "exception in",
    "fatal",
    "build failed",
    "description:",
    "/error]",
    "error:",
    "crash report",
    "failure:",
    "traceback (most recent call last)",
    "syntaxerror:",
    "importerror:",
    "modulenotfounderror:",
    "http error",
    "urlopen error",
    "is not recognized as an internal",
    "cannot find the path specified",
    "please download",
)

IGNORE_SCRIPT_PREFIXES = (
    "uninstall",
    "cleanup",
    "decompile",
    "recompile",
    "reobfuscate",
    "getchangedsrc",
    "updatemcp",
    "startserver",
    "updateids",
    "updatenames",
    "updatemd5",
    "getmodsource",
    "test_",
)


def get_pc_ram_gb() -> int:
    try:
        if os.name == "nt":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            gb = round(stat.ullTotalPhys / (1024 ** 3))
            if 2 <= gb <= 512:
                return gb
    except Exception:
        pass
    return 32


PC_RAM_GB = get_pc_ram_gb()


def clean_name(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", text).strip(" .")
    return cleaned or "MyMod"


def slug_name(text: str) -> str:
    return re.sub(r"\s+", "_", clean_name(text))


def natural_key(text: str):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def is_root_mod_jar(rel_path: Path) -> bool:
    return len(rel_path.parts) == 1 and rel_path.suffix.lower() == ".jar"


def find_root_mod_jars(root_dir: Path) -> list[Path]:
    if not root_dir.exists():
        return []
    jars = [p for p in root_dir.iterdir() if p.is_file() and p.suffix.lower() == ".jar"]
    jars.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return jars


def guess_loader(rel_path: Path) -> str:
    joined = "/".join(p.lower() for p in rel_path.parts)
    if "neoforge" in joined:
        return "neoforge"
    if "forge" in joined:
        return "forge"
    if "fabric" in joined:
        return "fabric"
    if "quilt" in joined:
        return "quilt"
    return "other"


def extract_version_from_zip(zip_path: Path) -> str:
    if not zip_path or not zip_path.exists() or zip_path.suffix.lower() != ".zip":
        return ""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            for name in names:
                if name.lower().endswith("gradle.properties"):
                    text = zf.read(name).decode("utf-8", errors="ignore")
                    m = re.search(r"^\s*(?:minecraft_version|mc_version)\s*=\s*([^\s#]+)", text, re.M)
                    if m:
                        return m.group(1).strip()
            for name in names:
                if name.lower().endswith("libs.versions.toml"):
                    text = zf.read(name).decode("utf-8", errors="ignore")
                    m = re.search(r'^\s*minecraft\s*=\s*"([^"]+)"', text, re.M)
                    if m:
                        return m.group(1).strip()
    except Exception:
        pass
    return ""


def extract_mc_version(filename: str, zip_path: Path = None) -> str:
    m = re.match(r"^forge-(\d+\.\d+(?:\.\d+)?)", filename, re.I)
    if m:
        return m.group(1)
    m = re.match(r"^mdk-(\d+\.\d+(?:\.\d+)?)", filename, re.I)
    if m:
        return m.group(1)
    if zip_path is not None:
        from_zip = extract_version_from_zip(zip_path)
        if from_zip:
            return from_zip
    m = re.search(r"(1\.\d+(?:\.\d+)?)", filename)
    if m:
        return m.group(1)
    m = re.search(r"(?<!\.)\b(2[6-9]\.\d+(?:\.\d+)?)\b", filename)
    if m:
        return m.group(1)
    return "unknown"


# ---------------- OLD FORGE SCRIPT & RUNNER FINDER ----------------
def _classify_old_script(filename: str) -> tuple[str, int] | None:
    fn = filename.lower()
    if fn.startswith(IGNORE_SCRIPT_PREFIXES):
        return None
    if fn in ("startclient.bat", "startclient.cmd"):
        return ("launch", 1)
    if fn in ("runclient.bat", "runclient.cmd"):
        return ("launch", 2)
    if fn in ("run.bat", "run.cmd"):
        return ("launch", 3)
    if fn in ("install.cmd", "install.bat"):
        return ("setup", 10)
    if fn in ("setup.cmd", "setup.bat"):
        return ("setup", 11)
    if fn == "install.py":
        return ("setup", 20)
    return None


def find_old_runners(ws_dir: Path) -> tuple[Path | None, Path | None]:
    if not ws_dir or not ws_dir.exists():
        return None, None
    launch_hits: list[tuple[int, int, str, Path]] = []
    setup_hits: list[tuple[int, int, str, Path]] = []

    for dirpath, dirnames, filenames in os.walk(ws_dir):
        try:
            rel = Path(dirpath).relative_to(ws_dir)
            depth = len(rel.parts)
        except ValueError:
            continue
        if depth >= 4:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames if d.lower() not in OLD_SKIP_DIRS]

        for fname in filenames:
            info = _classify_old_script(fname)
            if not info:
                continue
            kind, prio = info
            full = Path(dirpath) / fname
            entry = (prio, depth, str(full).lower(), full)
            if kind == "launch":
                launch_hits.append(entry)
            else:
                setup_hits.append(entry)

    launch_hits.sort(key=lambda t: (t[0], t[1], t[2]))
    setup_hits.sort(key=lambda t: (t[0], t[1], t[2]))
    launch_script = launch_hits[0][3] if launch_hits else None
    setup_script = setup_hits[0][3] if setup_hits else None
    return launch_script, setup_script


def peek_runner_in_zip(zip_path: Path) -> tuple[str, str]:
    if not zip_path or not zip_path.exists() or zip_path.suffix.lower() != ".zip":
        return ("none", "")
    launch_hits: list[tuple[int, int, str]] = []
    setup_hits: list[tuple[int, int, str]] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for raw in zf.namelist():
                norm = raw.replace("\\", "/").strip("/")
                if not norm or raw.endswith("/"):
                    continue
                parts = norm.split("/")
                if len(parts) > 5:
                    continue
                if any(p.lower() in OLD_SKIP_DIRS for p in parts[:-1]):
                    continue
                fname = parts[-1]
                if len(parts) <= 3 and fname.lower() == "gradlew.bat":
                    return ("gradle", "gradlew.bat")
                info = _classify_old_script(fname)
                if not info:
                    continue
                kind, prio = info
                if kind == "launch":
                    launch_hits.append((prio, len(parts), fname))
                else:
                    setup_hits.append((prio, len(parts), fname))
    except Exception:
        return ("none", "")

    if launch_hits:
        launch_hits.sort()
        return ("old_launch", launch_hits[0][2])
    if setup_hits:
        setup_hits.sort()
        return ("old_setup", setup_hits[0][2])
    return ("none", "")


def find_old_mods_dirs(ws_dir: Path, launch_script: Path | None) -> list[Path]:
    dirs: list[Path] = []
    seen: set[str] = set()

    def add_dir(p: Path):
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            dirs.append(p)

    if launch_script:
        lp = launch_script.parent
        if (lp / "jars").is_dir():
            add_dir(lp / "jars" / "mods")
        if (lp / "run").is_dir():
            add_dir(lp / "run" / "mods")

    if ws_dir.exists():
        for dirpath, dirnames, _ in os.walk(ws_dir):
            try:
                depth = len(Path(dirpath).relative_to(ws_dir).parts)
            except ValueError:
                continue
            if depth >= 3:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if d.lower() not in {"saves", "logs", "assets", "src", "__pycache__"}]
            if Path(dirpath).name.lower() == "jars":
                add_dir(Path(dirpath) / "mods")

    if not dirs:
        base = launch_script.parent if launch_script else ws_dir
        add_dir(base / "jars" / "mods")
    return dirs


def find_python_for_old_script(ws_dir: Path) -> str:
    if ws_dir.exists():
        for hit in ws_dir.rglob("python_mcp.exe"):
            if hit.is_file():
                return str(hit)
    return shutil.which("python") or "python"


def list_workspace_files(ws_dir: Path, limit: int = 60) -> list[str]:
    out = []
    if not ws_dir.exists():
        return out
    for dirpath, _, filenames in os.walk(ws_dir):
        for fn in sorted(filenames):
            try:
                rel = (Path(dirpath) / fn).relative_to(ws_dir).as_posix()
            except ValueError:
                rel = fn
            out.append(rel)
            if len(out) >= limit:
                return out
    return out


def mc_uses_modern_srg(mc_version: str) -> bool:
    v = (mc_version or "").strip().lower()
    if not v or v == "unknown":
        return True
    m_new = re.match(r"^(\d{2})\.(\d+)", v)
    if m_new and int(m_new.group(1)) >= 26:
        return True
    m = re.match(r"^1\.(\d+)", v)
    if not m:
        return True
    return int(m.group(1)) >= 17


def scan_mod_versions(root_dir: Path) -> list[dict]:
    items = []
    if not root_dir.exists():
        root_dir.mkdir(parents=True, exist_ok=True)
        return items

    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]
        for fname in filenames:
            if not fname.lower().endswith((".zip", ".jar")):
                continue
            full = Path(dirpath) / fname
            rel = full.relative_to(root_dir)
            if is_root_mod_jar(rel):
                continue
            loader = guess_loader(rel)
            version = extract_mc_version(fname, full)
            items.append({
                "id": slug_name(rel.as_posix().replace("/", "__")),
                "name": fname,
                "loader": loader,
                "version": version,
                "rel_path": rel.as_posix(),
                "mod_jar": "",
                "saved_folder": "",
                "java_override": "",
                "java_used": "",
                "java_path": "",
                "status": "PENDING",
                "note": "",
                "tested_at": "",
            })

    items.sort(key=lambda x: (x["loader"], natural_key(x["name"])))
    return items


def extract_zip_safe(zip_path: Path, dest_dir: Path):
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            if dest_root == target or dest_root in target.parents:
                zf.extract(member, dest_dir)


def find_project_dir(ws_dir: Path):
    if not ws_dir.exists():
        return None
    if (ws_dir / "gradlew.bat").exists():
        return ws_dir
    for child in sorted(ws_dir.iterdir()):
        if child.is_dir():
            if (child / "gradlew.bat").exists():
                return child
            for sub in sorted(child.iterdir()):
                if sub.is_dir() and (sub / "gradlew.bat").exists():
                    return sub
    return None


# ---------------- JAVA 8 / 17 / 21 / 25 FINDER & DOWNLOADER ----------------
def needed_java_major(mc_version: str) -> int:
    v = (mc_version or "").strip().lower()
    m_new = re.match(r"^(\d{2})\.(\d+)", v)
    if m_new and int(m_new.group(1)) >= 26:
        return 25
    m = re.match(r"^1\.(\d+)(?:\.(\d+))?", v)
    if not m:
        return 17
    minor = int(m.group(1))
    patch = int(m.group(2) or 0)
    if minor <= 16:
        return 8
    if minor < 20 or (minor == 20 and patch <= 4):
        return 17
    return 21


def get_java_info(folder: Path) -> tuple[int | None, str, bool]:
    if not folder or not folder.is_dir():
        return None, "", False
    if not (folder / "bin" / "java.exe").exists():
        return None, "", False
    has_javac = (folder / "bin" / "javac.exe").exists()
    rel_file = folder / "release"
    if rel_file.exists():
        try:
            txt = rel_file.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r'^JAVA_VERSION="([^"]+)"', txt, re.M)
            if m:
                ver = m.group(1).strip()
                if ver.startswith("1."):
                    parts = ver.split(".")
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]), ver, has_javac
                top = ver.split(".", 1)[0].split("+", 1)[0].split("-", 1)[0].split("_", 1)[0]
                if top.isdigit():
                    return int(top), ver, has_javac
        except Exception:
            pass
    name = folder.name.lower()
    if re.search(r"(^|[^0-9])(1\.8|jdk8|jre8|java[-_ ]?8)([^0-9]|$)", name):
        return 8, "8", has_javac
    for maj in (8, 17, 21, 25, 27):
        if re.search(rf"(^|[^0-9]){maj}(\.|_|-|$)", name):
            return maj, str(maj), has_javac
    return None, "", has_javac


def format_java_details(java_home: str, fallback_major: int | None = None) -> tuple[str, str]:
    if java_home:
        maj, ver_str, has_javac = get_java_info(Path(java_home))
        maj = maj or fallback_major
        kind = "" if has_javac else " JRE"
        if maj and ver_str and ver_str != str(maj):
            return f"Java {maj} ({ver_str}{kind})", f"[Java {maj} - {ver_str}{kind}]"
        if maj:
            return f"Java {maj}{kind}", f"[Java {maj}{kind}]"
        return f"Java ({Path(java_home).name})", f"[Java {Path(java_home).name}]"
    return "System default Java", "[Java default]"


def add_java_to_note(existing_note: str, java_tag: str) -> str:
    cleaned = JAVA_NOTE_TAG_RE.sub("", (existing_note or "").strip()).strip()
    if not java_tag:
        return cleaned
    if not cleaned:
        return java_tag
    return f"{java_tag} {cleaned}"


def _registry_java_paths() -> list[Path]:
    paths = []
    if winreg is None:
        return paths
    reg_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\JavaSoft\JDK"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\JavaSoft\JRE"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\JavaSoft\Java Development Kit"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\JavaSoft\Java Runtime Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Eclipse Adoptium\JDK"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\JDK"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Zulu\JDK"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\BellSoft\Liberica"),
    ]
    for hive, subkey in reg_roots:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as ver_key:
                            for val_name in ("JavaHome", "InstallationPath", "Path"):
                                try:
                                    val, _ = winreg.QueryValueEx(ver_key, val_name)
                                    if val:
                                        paths.append(Path(val))
                                except OSError:
                                    pass
                            try:
                                with winreg.OpenKey(ver_key, r"hotspot\MSI") as msi_key:
                                    val, _ = winreg.QueryValueEx(msi_key, "Path")
                                    if val:
                                        paths.append(Path(val))
                            except OSError:
                                pass
                    except OSError:
                        pass
        except OSError:
            pass
    return paths


def find_all_javas(custom_javas: dict[str, str] | None = None) -> dict[int, str]:
    found_jdk: dict[int, str] = {}
    found_jre: dict[int, str] = {}

    if custom_javas:
        for k, p_str in custom_javas.items():
            if not p_str:
                continue
            p = Path(p_str)
            maj, _, has_javac = get_java_info(p)
            if maj is None and k.isdigit():
                maj = int(k)
            if maj and (p / "bin" / "java.exe").exists():
                if has_javac:
                    found_jdk[maj] = str(p)
                else:
                    found_jre[maj] = str(p)

    candidates: list[Path] = []
    if JAVA_DIR.exists():
        for child in sorted(JAVA_DIR.iterdir()):
            if child.is_dir() and not child.name.startswith("_tmp_"):
                candidates.append(child)

    for env_key in ("JAVA8_HOME", "JAVA17_HOME", "JAVA21_HOME", "JAVA25_HOME", "JAVA_HOME"):
        val = os.environ.get(env_key, "").strip().strip('"')
        if val:
            candidates.append(Path(val))

    for part in os.environ.get("PATH", "").split(os.pathsep):
        p = Path(part.strip().strip('"'))
        if p.name.lower() == "bin" and p.parent.is_dir():
            candidates.append(p.parent)

    candidates.extend(_registry_java_paths())

    search_dirs = [
        DESKTOP_DIR / "java_versions",
        Path(r"C:\Program Files\Eclipse Adoptium"),
        Path(r"C:\Program Files\Java"),
        Path(r"C:\Program Files\Microsoft"),
        Path(r"C:\Program Files\Zulu"),
        Path(r"C:\Program Files\BellSoft"),
        Path(r"C:\Program Files\Amazon Corretto"),
        Path(r"C:\Program Files\Semeru"),
        Path(r"C:\Program Files\OpenLogic"),
        Path(r"C:\Program Files (x86)\Java"),
        Path(r"C:\Program Files\MCreator"),
        Path.home() / ".jdks",
        Path.home() / "AppData" / "Local" / "Programs" / "Eclipse Adoptium",
        Path.home() / "AppData" / "Local" / "Programs" / "Java",
        Path.home() / "scoop" / "apps",
    ]
    for base in search_dirs:
        if not base.exists():
            continue
        candidates.append(base)
        try:
            for child in sorted(base.iterdir()):
                if child.is_dir():
                    candidates.append(child)
                    for sub in child.iterdir():
                        if sub.is_dir() and sub.name.lower() in ("jdk", "current"):
                            candidates.append(sub)
        except Exception:
            pass

    mc_runtime_root = (
        Path.home()
        / "AppData"
        / "Local"
        / "Packages"
        / "Microsoft.4297127D64EC6_8wekyb3d8bbwe"
        / "LocalCache"
        / "Local"
        / "runtime"
    )
    if mc_runtime_root.exists():
        for rt_name in ("jre-legacy", "java-runtime-alpha", "java-runtime-beta", "java-runtime-gamma", "java-runtime-delta"):
            candidates.append(mc_runtime_root / rt_name / "windows-x64" / rt_name)

    seen = set()
    for p in candidates:
        try:
            rp = str(p.resolve()).lower()
        except Exception:
            continue
        if rp in seen:
            continue
        seen.add(rp)
        maj, _, has_javac = get_java_info(p)
        if maj is None:
            continue
        if has_javac:
            found_jdk.setdefault(maj, str(p))
        else:
            found_jre.setdefault(maj, str(p))

    merged: dict[int, str] = {}
    for maj in set(found_jre) | set(found_jdk):
        merged[maj] = found_jdk.get(maj) or found_jre[maj]
    return merged


def download_one_java(major: int, status_cb, cancel_event: threading.Event) -> Path:
    JAVA_DIR.mkdir(parents=True, exist_ok=True)
    url = ADOPTIUM_ZIP_URL.format(ver=major)
    part_path = JAVA_DIR / f"java-{major}.zip.part"
    zip_path = JAVA_DIR / f"java-{major}.zip"
    tmp_dir = JAVA_DIR / f"_tmp_java_{major}"

    for p in (part_path, zip_path):
        if p.exists():
            p.unlink()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)

    try:
        status_cb(f"Starting download for Java {major}...", 0)
        req = urllib.request.Request(url, headers={"User-Agent": "ModVersionTester/11.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            total_str = resp.headers.get("Content-Length", "0")
            total = int(total_str) if total_str.isdigit() else 0
            got = 0
            last_pct = -1
            with open(part_path, "wb") as out:
                while True:
                    if cancel_event.is_set():
                        raise RuntimeError("Canceled.")
                    chunk = resp.read(128 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
                    if total > 0:
                        pct = int(got * 100 / total)
                        if pct != last_pct:
                            last_pct = pct
                            status_cb(
                                f"Downloading Java {major}: {got / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB ({pct}%)",
                                pct,
                            )
                    else:
                        status_cb(f"Downloading Java {major}: {got / (1024 * 1024):.1f} MB", 50)

        if cancel_event.is_set():
            raise RuntimeError("Canceled.")

        part_path.replace(zip_path)
        status_cb(f"Unzipping Java {major}...", 100)
        extract_zip_safe(zip_path, tmp_dir)

        jdk_root = None
        if (tmp_dir / "bin" / "java.exe").exists():
            jdk_root = tmp_dir
        else:
            for child in sorted(tmp_dir.iterdir()):
                if child.is_dir() and (child / "bin" / "java.exe").exists():
                    jdk_root = child
                    break
        if jdk_root is None:
            for root_s, _, files in os.walk(tmp_dir):
                if "java.exe" in [f.lower() for f in files] and Path(root_s).name.lower() == "bin":
                    jdk_root = Path(root_s).parent
                    break
        if jdk_root is None:
            raise RuntimeError(f"Java {major} zip finished, but bin\\java.exe was not found inside.")

        dest_name = jdk_root.name if jdk_root != tmp_dir else f"jdk-{major}"
        dest_dir = JAVA_DIR / dest_name
        if dest_dir.exists():
            dest_dir = JAVA_DIR / f"{dest_name}-{int(time.time())}"
        shutil.move(str(jdk_root), str(dest_dir))
        return dest_dir
    finally:
        for p in (part_path, zip_path):
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def copy_file_safe(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(src, dst)
    except shutil.SameFileError:
        pass


def get_jar_mod_ids(jar_path: Path) -> set[str]:
    ids = set()
    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            for name in zf.namelist():
                low = name.lower()
                if low in ("meta-inf/mods.toml", "meta-inf/neoforge.mods.toml"):
                    text = zf.read(name).decode("utf-8", errors="ignore")
                    for m in re.findall(r'^\s*modId\s*=\s*["\']([^"\']+)["\']', text, re.M):
                        mid = m.strip().lower()
                        if mid and mid != "examplemod":
                            ids.add(mid)
                elif low == "fabric.mod.json":
                    data = json.loads(zf.read(name).decode("utf-8", errors="ignore"))
                    mid = str(data.get("id", "")).strip().lower()
                    if mid and mid != "examplemod":
                        ids.add(mid)
    except Exception:
        pass
    return ids


def jar_uses_examplemod(jar_path: Path) -> bool:
    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            for name in zf.namelist():
                if name.lower() == "meta-inf/mods.toml":
                    text = zf.read(name).decode("utf-8", errors="ignore")
                    if re.search(r'^\s*modId\s*=\s*["\']examplemod["\']', text, re.M):
                        return True
    except Exception:
        pass
    return False


def remove_conflicting_jars(mods_dir: Path, marker_file: Path, jar_path: Path | None) -> list[str]:
    removed = []
    if not mods_dir.exists():
        if marker_file.exists():
            try:
                marker_file.unlink()
            except Exception:
                pass
        return removed

    tracked_name = ""
    if marker_file.exists():
        tracked_name = marker_file.read_text(encoding="utf-8", errors="ignore").strip().lower()

    target_name = jar_path.name.lower() if jar_path else ""
    dev_name = f"{jar_path.stem.lower()}-dev.jar" if jar_path else ""
    test_name = f"{jar_path.stem.lower()}-test.jar" if jar_path else ""
    target_ids = get_jar_mod_ids(jar_path) if (jar_path and jar_path.exists()) else set()

    for p in list(mods_dir.glob("*.jar")):
        pname = p.name.lower()
        should_remove = False
        if tracked_name and pname == tracked_name:
            should_remove = True
        elif target_name and pname in (target_name, dev_name, test_name):
            should_remove = True
        elif target_ids and (get_jar_mod_ids(p) & target_ids):
            should_remove = True

        if should_remove:
            try:
                p.unlink()
                removed.append(f"Removed old jar: {p.name}")
            except PermissionError:
                raise RuntimeError(
                    f"Cannot remove old jar because Minecraft is still using it:\n{p}\n\n"
                    "Close Minecraft first and click Run again."
                )

    if marker_file.exists():
        try:
            marker_file.unlink()
        except Exception:
            pass

    return removed


def is_modern_forge_project(proj_dir: Path) -> bool:
    build_gradle = proj_dir / "build.gradle"
    if not build_gradle.exists():
        return False
    raw = build_gradle.read_text(encoding="utf-8", errors="ignore")
    code = "\n".join(line.split("//", 1)[0] for line in raw.splitlines()).lower()
    if "net.neoforged" in code:
        return False
    if "net.minecraftforge.gradle" in code:
        return True
    if "net.minecraftforge:forge" in code:
        return True
    return False


# ---------------- BUILT-IN SRG -> DEV REMAPPER ----------------
def class_has_srg_tokens(data: bytes) -> bool:
    if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
        return False
    cp_count = struct.unpack_from(">H", data, 8)[0]
    pos = 10
    idx = 1
    utf8_map = {}
    target_indices = set()

    while idx < cp_count:
        if pos >= len(data):
            return False
        tag = data[pos]
        pos += 1
        if tag == 1:
            if pos + 2 > len(data):
                return False
            ulen = struct.unpack_from(">H", data, pos)[0]
            pos += 2
            utf8_map[idx] = data[pos : pos + ulen]
            pos += ulen
            idx += 1
        elif tag in (3, 4, 9, 10, 11, 12, 17, 18):
            if tag == 12:
                target_indices.add(struct.unpack_from(">H", data, pos)[0])
            pos += 4
            idx += 1
        elif tag in (5, 6):
            pos += 8
            idx += 2
        elif tag in (7, 8, 16, 19, 20):
            pos += 2
            idx += 1
        elif tag == 15:
            pos += 3
            idx += 1
        else:
            return False

    for t_idx in target_indices:
        raw = utf8_map.get(t_idx)
        if not raw:
            continue
        try:
            if SRG_TOKEN_RE.match(raw.decode("ascii")):
                return True
        except Exception:
            continue

    try:
        p = pos + 6
        iface_count = struct.unpack_from(">H", data, p)[0]
        p += 2 + iface_count * 2
        for _section in range(2):
            cnt = struct.unpack_from(">H", data, p)[0]
            p += 2
            for _ in range(cnt):
                name_idx = struct.unpack_from(">H", data, p + 2)[0]
                raw = utf8_map.get(name_idx)
                if raw:
                    try:
                        if SRG_TOKEN_RE.match(raw.decode("ascii")):
                            return True
                    except Exception:
                        pass
                attr_cnt = struct.unpack_from(">H", data, p + 6)[0]
                p += 8
                for _a in range(attr_cnt):
                    alen = struct.unpack_from(">I", data, p + 2)[0]
                    p += 6 + alen
    except Exception:
        pass
    return False


def jar_has_srg_names(jar_path: Path) -> bool:
    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            for name in zf.namelist():
                if name.endswith(".class"):
                    if class_has_srg_tokens(zf.read(name)):
                        return True
    except Exception:
        pass
    return False


def remap_class_bytes(data: bytes, srg_map: dict[str, str]) -> tuple[bytes, int, list[str]]:
    if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
        return data, 0, []

    cp_count = struct.unpack_from(">H", data, 8)[0]
    pos = 10
    idx = 1
    entries = []
    target_indices = set()

    while idx < cp_count:
        if pos >= len(data):
            return data, 0, []
        tag = data[pos]
        pos += 1
        if tag == 1:
            if pos + 2 > len(data):
                return data, 0, []
            ulen = struct.unpack_from(">H", data, pos)[0]
            pos += 2
            raw = data[pos : pos + ulen]
            pos += ulen
            entries.append((idx, 1, raw))
            idx += 1
        elif tag in (3, 4, 9, 10, 11, 12, 17, 18):
            raw = data[pos : pos + 4]
            pos += 4
            if tag == 12:
                target_indices.add(struct.unpack_from(">H", raw, 0)[0])
            entries.append((idx, tag, raw))
            idx += 1
        elif tag in (5, 6):
            raw = data[pos : pos + 8]
            pos += 8
            entries.append((idx, tag, raw))
            idx += 2
        elif tag in (7, 8, 16, 19, 20):
            raw = data[pos : pos + 2]
            pos += 2
            entries.append((idx, tag, raw))
            idx += 1
        elif tag == 15:
            raw = data[pos : pos + 3]
            pos += 3
            entries.append((idx, tag, raw))
            idx += 1
        else:
            return data, 0, []

    body_start = pos

    try:
        p = body_start + 6
        iface_count = struct.unpack_from(">H", data, p)[0]
        p += 2 + iface_count * 2
        for _section in range(2):
            cnt = struct.unpack_from(">H", data, p)[0]
            p += 2
            for _ in range(cnt):
                target_indices.add(struct.unpack_from(">H", data, p + 2)[0])
                attr_cnt = struct.unpack_from(">H", data, p + 6)[0]
                p += 8
                for _a in range(attr_cnt):
                    alen = struct.unpack_from(">I", data, p + 2)[0]
                    p += 6 + alen
    except Exception:
        pass

    out = bytearray(data[:10])
    replaced = 0
    examples = []

    for c_idx, tag, raw in entries:
        if tag == 1 and c_idx in target_indices:
            new_raw = raw
            try:
                old_name = raw.decode("ascii")
            except Exception:
                old_name = ""
            if old_name and SRG_TOKEN_RE.match(old_name) and old_name in srg_map:
                new_name = srg_map[old_name]
                new_raw = new_name.encode("utf-8")
                replaced += 1
                if len(examples) < 8:
                    examples.append(f"{old_name}->{new_name}")
            out.append(1)
            out.extend(struct.pack(">H", len(new_raw)))
            out.extend(new_raw)
        elif tag == 1:
            out.append(1)
            out.extend(struct.pack(">H", len(raw)))
            out.extend(raw)
        else:
            out.append(tag)
            out.extend(raw)

    if replaced == 0:
        return data, 0, []

    out.extend(data[body_start:])
    return bytes(out), replaced, examples


def prepare_test_jar(src_jar: Path, dst_jar: Path, srg_map: dict[str, str]) -> tuple[int, list[str]]:
    dst_jar.parent.mkdir(parents=True, exist_ok=True)
    tmp_jar = dst_jar.with_suffix(".jar.tmp")
    total_replaced = 0
    sample_changes = []

    with zipfile.ZipFile(src_jar, "r") as zin, zipfile.ZipFile(tmp_jar, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            upper = info.filename.upper()
            if upper.startswith("META-INF/") and upper.endswith((".SF", ".RSA", ".DSA", ".EC")):
                continue
            raw = zin.read(info.filename)
            if srg_map and info.filename.endswith(".class"):
                raw, count, ex = remap_class_bytes(raw, srg_map)
                total_replaced += count
                for e in ex:
                    if e not in sample_changes and len(sample_changes) < 10:
                        sample_changes.append(e)
            zout.writestr(info, raw)

    if dst_jar.exists():
        dst_jar.unlink()
    tmp_jar.replace(dst_jar)
    return total_replaced, sample_changes


def is_readable_srg_map(m: dict[str, str]) -> bool:
    if len(m) < 4000:
        return False
    sample = list(m.values())[:500]
    avg_len = sum(len(v) for v in sample) / max(1, len(sample))
    return avg_len >= 4.0


def pg_type_to_desc(type_str: str, off_to_obf: dict[str, str] | None) -> str:
    arr = ""
    t = type_str.strip()
    while t.endswith("[]"):
        arr += "["
        t = t[:-2]
    if t in PRIMITIVE_DESC:
        return arr + PRIMITIVE_DESC[t]
    slash = t.replace(".", "/")
    if off_to_obf is not None:
        slash = off_to_obf.get(slash, slash)
    return f"{arr}L{slash};"


def parse_proguard_mappings(pg_text: str):
    off_to_obf = {}
    lines = pg_text.splitlines()

    for line in lines:
        if not line or line.startswith((" ", "\t", "#")):
            continue
        m = re.match(r"^([^\s]+)\s*->\s*([^\s:]+):$", line.strip())
        if m:
            off_to_obf[m.group(1).replace(".", "/")] = m.group(2).replace(".", "/")

    pg_methods_obf = {}
    pg_methods_off = {}
    pg_methods_unique = {}
    pg_fields = {}
    cur_obf = None

    for line in lines:
        if not line or line.startswith("#"):
            continue
        if not line[0].isspace():
            m = re.match(r"^([^\s]+)\s*->\s*([^\s:]+):$", line.strip())
            cur_obf = m.group(2).replace(".", "/") if m else None
            continue
        if not cur_obf:
            continue
        s = line.strip()
        if "(" in s:
            mm = re.match(r"^(?:\d+:\d+:)?([^\s]+)\s+([^\s(]+)\(([^)]*)\)\s*->\s*(\S+)$", s)
            if not mm:
                continue
            ret_t, off_name, params_str, obf_name = mm.groups()
            if off_name in ("<init>", "<clinit>") or SRG_TOKEN_RE.match(off_name):
                continue
            params = [p.strip() for p in params_str.split(",") if p.strip()]
            obf_desc = "(" + "".join(pg_type_to_desc(p, off_to_obf) for p in params) + ")" + pg_type_to_desc(ret_t, off_to_obf)
            off_desc = "(" + "".join(pg_type_to_desc(p, None) for p in params) + ")" + pg_type_to_desc(ret_t, None)
            pg_methods_obf[(cur_obf, obf_name, obf_desc)] = off_name
            pg_methods_off[(cur_obf, obf_name, off_desc)] = off_name
            ukey = (cur_obf, obf_name)
            if ukey not in pg_methods_unique:
                pg_methods_unique[ukey] = off_name
            elif pg_methods_unique[ukey] != off_name:
                pg_methods_unique[ukey] = None
        else:
            fm = re.match(r"^([^\s(]+)\s+([^\s(]+)\s*->\s*(\S+)$", s)
            if not fm:
                continue
            _, off_name, obf_name = fm.groups()
            if not SRG_TOKEN_RE.match(off_name):
                pg_fields[(cur_obf, obf_name)] = off_name

    return off_to_obf, pg_methods_obf, pg_methods_off, pg_methods_unique, pg_fields


def combine_proguard_and_tsrg(pg_text: str, tsrg_text: str) -> dict[str, str]:
    off_to_obf, pg_methods_obf, pg_methods_off, pg_methods_unique, pg_fields = parse_proguard_mappings(pg_text)
    srg_map = {}
    cur_obf = None

    for raw_line in tsrg_text.splitlines():
        if not raw_line or raw_line.startswith("#") or raw_line.startswith("tsrg2 "):
            continue
        if raw_line.startswith("\t\t") or raw_line.startswith("        "):
            continue
        if raw_line[0] not in (" ", "\t"):
            parts = raw_line.strip().split()
            if not parts:
                cur_obf = None
                continue
            c0 = parts[0]
            if c0 in off_to_obf.values():
                cur_obf = c0
            elif c0 in off_to_obf:
                cur_obf = off_to_obf[c0]
            elif len(parts) >= 2 and parts[1] in off_to_obf:
                cur_obf = off_to_obf[parts[1]]
            else:
                cur_obf = c0
            continue
        if not cur_obf:
            continue
        parts = raw_line.strip().split()
        if not parts or parts[0] == "static":
            continue
        if len(parts) >= 3 and parts[1].startswith("("):
            obf_m, desc, srg_m = parts[0], parts[1], parts[2]
            if not SRG_METHOD_RE.match(srg_m):
                continue
            off_name = (
                pg_methods_obf.get((cur_obf, obf_m, desc))
                or pg_methods_off.get((cur_obf, obf_m, desc))
                or pg_methods_unique.get((cur_obf, obf_m))
            )
            if off_name and not SRG_TOKEN_RE.match(off_name) and not off_name.isdigit():
                srg_map[srg_m] = off_name
        elif len(parts) >= 2 and SRG_FIELD_RE.match(parts[1]):
            obf_f, srg_f = parts[0], parts[1]
            off_name = pg_fields.get((cur_obf, obf_f))
            if off_name and not SRG_TOKEN_RE.match(off_name) and not off_name.isdigit():
                srg_map[srg_f] = off_name

    return srg_map


def parse_direct_srg_to_official(text: str) -> dict[str, str]:
    srg_map = {}
    lines = text.splitlines()
    if not lines:
        return srg_map

    if any(ln.startswith(("MD: ", "FD: ")) for ln in lines[:80]):
        for ln in lines:
            if ln.startswith("MD: "):
                parts = ln.split()
                if len(parts) >= 4:
                    left_name = parts[1].rsplit("/", 1)[-1]
                    right_name = parts[3].rsplit("/", 1)[-1]
                    if SRG_METHOD_RE.match(left_name) and not SRG_TOKEN_RE.match(right_name):
                        srg_map[left_name] = right_name
                    elif SRG_METHOD_RE.match(right_name) and not SRG_TOKEN_RE.match(left_name):
                        srg_map[right_name] = left_name
            elif ln.startswith("FD: "):
                parts = ln.split()
                if len(parts) >= 3:
                    left_name = parts[1].rsplit("/", 1)[-1]
                    right_name = parts[2].rsplit("/", 1)[-1]
                    if SRG_FIELD_RE.match(left_name) and not SRG_TOKEN_RE.match(right_name):
                        srg_map[left_name] = right_name
                    elif SRG_FIELD_RE.match(right_name) and not SRG_TOKEN_RE.match(left_name):
                        srg_map[right_name] = left_name
        return srg_map

    first = lines[0].strip()
    if first.startswith("tsrg2 "):
        cols = first.split()[1:]
        srg_col = None
        off_col = None
        for i, c in enumerate(cols):
            cl = c.lower()
            if cl == "srg":
                srg_col = i
            elif cl in ("official", "mcp", "named", "mojang", "deobf"):
                off_col = i

        if srg_col is not None and off_col is not None:
            for ln in lines[1:]:
                if not ln or ln[0] not in ("\t", " ") or ln.startswith("\t\t") or ln.startswith("        "):
                    continue
                parts = ln.strip().split()
                if not parts or parts[0] == "static":
                    continue
                if len(parts) >= 3 and parts[1].startswith("("):
                    shifted = [parts[0]] + parts[2:]
                    if srg_col < len(shifted) and off_col < len(shifted):
                        sv, ov = shifted[srg_col], shifted[off_col]
                        if SRG_METHOD_RE.match(sv) and not SRG_TOKEN_RE.match(ov) and not ov.isdigit():
                            srg_map[sv] = ov
                else:
                    if srg_col < len(parts) and off_col < len(parts):
                        sv, ov = parts[srg_col], parts[off_col]
                        if SRG_FIELD_RE.match(sv) and not SRG_TOKEN_RE.match(ov) and not ov.isdigit():
                            srg_map[sv] = ov
            if is_readable_srg_map(srg_map):
                return srg_map

        if len(cols) == 2 and cols[0].lower() != "obf":
            srg_map = {}
            for ln in lines[1:]:
                if not ln or ln[0] not in ("\t", " ") or ln.startswith("\t\t") or ln.startswith("        "):
                    continue
                parts = ln.strip().split()
                if not parts or parts[0] == "static":
                    continue
                if len(parts) >= 3 and parts[1].startswith("("):
                    left_n, right_n = parts[0], parts[2]
                    if SRG_METHOD_RE.match(right_n) and not SRG_TOKEN_RE.match(left_n) and not left_n.isdigit():
                        srg_map[right_n] = left_n
                    elif SRG_METHOD_RE.match(left_n) and not SRG_TOKEN_RE.match(right_n) and not right_n.isdigit():
                        srg_map[left_n] = right_n
                elif len(parts) >= 2:
                    left_n, right_n = parts[0], parts[-1]
                    if SRG_FIELD_RE.match(right_n) and not SRG_TOKEN_RE.match(left_n) and not left_n.isdigit():
                        srg_map[right_n] = left_n
                    elif SRG_FIELD_RE.match(left_n) and not SRG_TOKEN_RE.match(right_n) and not right_n.isdigit():
                        srg_map[left_n] = right_n
            if is_readable_srg_map(srg_map):
                return srg_map

    return srg_map


def read_joined_tsrg_from_file(path: Path) -> str:
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path, "r") as zf:
                for name in zf.namelist():
                    if name.lower().endswith("joined.tsrg"):
                        return zf.read(name).decode("utf-8", errors="ignore")
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


def get_mapping_search_roots(proj_dir: Path) -> list[Path]:
    roots = [proj_dir / "build", proj_dir]
    gradle_home = os.environ.get("GRADLE_USER_HOME", "").strip()
    if gradle_home:
        roots.append(Path(gradle_home) / "caches" / "forge_gradle")
        roots.append(Path(gradle_home) / "caches")
    roots.append(Path.home() / ".gradle" / "caches" / "forge_gradle")
    roots.append(Path.home() / ".gradle" / "caches")

    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        ad = Path(appdata)
        roots.append(ad / ".minecraft" / "libraries")
        roots.append(ad / "PrismLauncher" / "libraries")
        roots.append(ad / "ModrinthApp" / "meta" / "libraries")

    seen = set()
    unique = []
    for r in roots:
        if r.exists():
            try:
                rs = str(r.resolve()).lower()
            except Exception:
                continue
            if rs not in seen:
                seen.add(rs)
                unique.append(r)
    return unique


def _load_cached_json_map(cache_file: Path) -> dict[str, str]:
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and is_readable_srg_map(cached):
                return cached
        except Exception:
            pass
    return {}


def load_srg_to_official_map(proj_dir: Path, mc_version: str) -> tuple[dict[str, str], str]:
    ver = (mc_version or "unknown").strip()
    cache_file = SESSIONS_DIR / f"srg_map_{slug_name(ver)}.json"
    cached = _load_cached_json_map(cache_file)
    if cached:
        return cached, f"cached ({cache_file.name}, {len(cached)} names)"

    direct_fg6 = proj_dir / "build" / "createMcpToSrg" / "output.tsrg"
    if direct_fg6.exists():
        try:
            txt = direct_fg6.read_text(encoding="utf-8", errors="ignore")
            m = parse_direct_srg_to_official(txt)
            if is_readable_srg_map(m):
                cache_file.write_text(json.dumps(m), encoding="utf-8")
                return m, f"build/createMcpToSrg/output.tsrg ({len(m)} names)"
        except Exception:
            pass

    roots = get_mapping_search_roots(proj_dir)
    pg_files = []
    tsrg_files = []
    direct_files = []

    def path_priority(p: Path) -> int:
        s = str(p).lower()
        score = 0
        if str(proj_dir).lower() in s:
            score += 20
        if ver != "unknown" and ver.lower() in s:
            score += 12
        if "createmcptosrg" in s or "output.tsrg" in s:
            score += 8
        if "srg" in p.name.lower() or "mcp" in p.name.lower():
            score += 3
        if "client" in p.name.lower():
            score += 2
        return -score

    for root in roots:
        for dirpath, _, filenames in os.walk(root):
            dlow = dirpath.lower()
            if any(skip in dlow for skip in ("\\modules-2\\", "\\jars-9\\", "\\transforms-")):
                continue
            for fn in filenames:
                low = fn.lower()
                p = Path(dirpath) / fn
                in_proj = str(proj_dir).lower() in dlow
                if not in_proj and ver != "unknown" and ver.lower() not in (dlow + "\\" + low):
                    if re.search(r"1\.\d+(?:\.\d+)?", dlow + "\\" + low):
                        continue
                if low.endswith(".zip") and ("mcp_config" in low or "mcp" in low):
                    tsrg_files.append(p)
                elif low.endswith((".tsrg", ".srg")):
                    direct_files.append(p)
                    tsrg_files.append(p)
                elif low.endswith(".txt") and ("mapping" in low or "srg" in low or "client" in low):
                    try:
                        sz = p.stat().st_size
                    except Exception:
                        continue
                    if 50000 < sz < 40_000_000:
                        pg_files.append(p)
                        direct_files.append(p)

    direct_files.sort(key=path_priority)
    for p in direct_files[:50]:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if "m_" not in text:
            continue
        m = parse_direct_srg_to_official(text)
        if is_readable_srg_map(m):
            cache_file.write_text(json.dumps(m), encoding="utf-8")
            return m, f"{p.name} ({len(m)} names)"

    pg_files.sort(key=path_priority)
    tsrg_files.sort(key=path_priority)

    best_pg_path = None
    best_pg_text = ""
    for p in pg_files[:40]:
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if "net.minecraft.client.Minecraft ->" in head and "getInstance()" in head:
            best_pg_path = p
            best_pg_text = head
            break

    if best_pg_text:
        for tp in tsrg_files[:40]:
            t_text = read_joined_tsrg_from_file(tp)
            if not t_text or "m_" not in t_text:
                continue
            combined = combine_proguard_and_tsrg(best_pg_text, t_text)
            if is_readable_srg_map(combined):
                cache_file.write_text(json.dumps(combined), encoding="utf-8")
                return combined, f"{best_pg_path.name} + {tp.name} ({len(combined)} names)"

    return {}, ""


def load_fallback_120_map(exclude_ver: str) -> tuple[dict[str, str], str]:
    merged = {}
    used = []
    if not SESSIONS_DIR.exists():
        return merged, ""
    exclude_slug = slug_name((exclude_ver or "").strip())
    for f in sorted(SESSIONS_DIR.glob("srg_map_1_20*.json")):
        stem_ver = f.stem.replace("srg_map_", "")
        if stem_ver == exclude_slug:
            continue
        data = _load_cached_json_map(f)
        if data:
            for k, v in data.items():
                merged.setdefault(k, v)
            used.append(f.name)
    return merged, ", ".join(used)


# ---------------- GRADLE RAM, JAVA & 1.20.2 PATCH ----------------
def strip_mod_tester_block(text: str) -> str:
    pattern = re.compile(
        r"\r?\n?" + re.escape(PATCH_START) + r".*?" + re.escape(PATCH_END) + r"\r?\n?",
        re.S,
    )
    return pattern.sub("\n", text).rstrip() + "\n"


def patch_forgegradle_for_1202(text: str) -> tuple[str, bool]:
    changed = False

    def repl(m):
        nonlocal changed
        prefix, ver_str, suffix = m.group(1), m.group(2), m.group(3)
        vm = re.match(r"^\[\s*6\.0(?:\.(\d+))?\s*,\s*6\.2\s*\)$", ver_str.strip())
        if vm:
            patch_num = int(vm.group(1)) if vm.group(1) else 0
            if patch_num < 14:
                changed = True
                return f"{prefix}[6.0.14,6.2){suffix}"
        return m.group(0)

    new_text = re.sub(
        r"""(id\s*\(?\s*['"]net\.minecraftforge\.gradle['"]\s*\)?\s+version\s*['"])([^'"]+)(['"])""",
        repl,
        text,
    )
    return new_text, changed


def build_groovy_patch(ram_gb: int) -> str:
    min_ram = 2 if ram_gb >= 2 else 1
    lines = [
        PATCH_START,
        "def mtTasks = tasks.withType(JavaExec)",
        "def mtConfig = { t ->",
        "    if (t.name.toLowerCase().contains('client')) {",
        f"        t.maxHeapSize = '{ram_gb}G'",
        "        def cleanArgs = (t.jvmArgs ?: []).findAll { a ->",
        "            if (a == null) return false",
        "            def s = a.toString()",
        "            return !s.startsWith('-Xmx') && !s.startsWith('-Xms')",
        "        }",
        f"        cleanArgs.add('-Xms{min_ram}G')",
        "        t.jvmArgs = cleanArgs",
        "    }",
        "}",
        "try {",
        "    mtTasks.configureEach(mtConfig)",
        "} catch (MissingMethodException ignored) {",
        "    mtTasks.all(mtConfig)",
        "}",
        PATCH_END,
    ]
    return "\n" + "\n".join(lines) + "\n"


def build_kotlin_patch(ram_gb: int) -> str:
    min_ram = 2 if ram_gb >= 2 else 1
    lines = [
        PATCH_START,
        "tasks.withType<org.gradle.api.tasks.JavaExec>().configureEach {",
        '    if (name.contains("client", ignoreCase = true)) {',
        f'        maxHeapSize = "{ram_gb}G"',
        '        val cleanArgs = jvmArgs?.filterNot { it.startsWith("-Xmx") || it.startsWith("-Xms") } ?: emptyList()',
        f'        jvmArgs = cleanArgs + listOf("-Xms{min_ram}G")',
        "    }",
        "}",
        PATCH_END,
    ]
    return "\n" + "\n".join(lines) + "\n"


def setup_gradle_ram_and_java(
    proj_dir: Path,
    game_ram_gb: int,
    gradle_ram_gb: int,
    java_home: str,
    java_label: str,
) -> list[str]:
    notes = []
    old_deobf = proj_dir / DEOBF_DIR_NAME
    if old_deobf.exists():
        for f in old_deobf.glob("testedmod-*.jar"):
            try:
                f.unlink()
            except Exception:
                pass

    gradle_props = proj_dir / "gradle.properties"
    if gradle_props.exists():
        gtext = gradle_props.read_text(encoding="utf-8", errors="ignore")
    else:
        gtext = ""

    gtext = re.sub(r"^\s*org\.gradle\.jvmargs\s*=.*(?:\r?\n)?", "", gtext, flags=re.M)
    gtext = gtext.rstrip() + f"\norg.gradle.jvmargs=-Xmx{gradle_ram_gb}G -Dfile.encoding=UTF-8\n"

    if java_home:
        j_escaped = java_home.replace("\\", "/")
        gtext = re.sub(r"^\s*org\.gradle\.java\.home\s*=.*(?:\r?\n)?", "", gtext, flags=re.M)
        gtext = re.sub(r"^\s*org\.gradle\.java\.installations\.paths\s*=.*(?:\r?\n)?", "", gtext, flags=re.M)
        gtext = gtext.rstrip() + f"\norg.gradle.java.home={j_escaped}\n"
        gtext = gtext.rstrip() + f"\norg.gradle.java.installations.paths={j_escaped}\n"
        notes.append(f"Java used: {java_label} -> {java_home}")
    else:
        notes.append("WARNING: Using system default Java (needed Java was not found).")

    gradle_props.write_text(gtext.lstrip("\n"), encoding="utf-8")

    build_gradle = proj_dir / "build.gradle"
    build_kts = proj_dir / "build.gradle.kts"
    if build_gradle.exists():
        backup = proj_dir / "build.gradle.mod_tester_bak"
        if not backup.exists():
            shutil.copy2(build_gradle, backup)
        text = build_gradle.read_text(encoding="utf-8", errors="ignore")
        base = strip_mod_tester_block(text)
        base, fg_fixed = patch_forgegradle_for_1202(base)
        if fg_fixed:
            notes.append("Updated ForgeGradle to [6.0.14,6.2) to fix 1.20.2 crash")
        build_gradle.write_text(base + build_groovy_patch(game_ram_gb), encoding="utf-8")
        notes.append(f"Game RAM set to {game_ram_gb} GB (-Xmx{game_ram_gb}G)")
    elif build_kts.exists():
        backup = proj_dir / "build.gradle.kts.mod_tester_bak"
        if not backup.exists():
            shutil.copy2(build_kts, backup)
        text = build_kts.read_text(encoding="utf-8", errors="ignore")
        base = strip_mod_tester_block(text)
        base, fg_fixed = patch_forgegradle_for_1202(base)
        if fg_fixed:
            notes.append("Updated ForgeGradle to [6.0.14,6.2) to fix 1.20.2 crash")
        build_kts.write_text(base + build_kotlin_patch(game_ram_gb), encoding="utf-8")
        notes.append(f"Game RAM set to {game_ram_gb} GB (-Xmx{game_ram_gb}G)")
    return notes


# ---------------- LOGS & SIMPLE HINTS ----------------
def detect_quick_hint(error_text: str) -> str:
    low = (error_text or "").lower()
    if "unsupported class file major version 71" in low or "unsupported class file major version 69" in low:
        return "HINT: Wrong Java version. Pick an older Java (8, 17, or 21) in the right panel."
    if "unsupported class file major version 65" in low:
        return "HINT: Wrong Java version. This Minecraft version needs Java 17 (or Java 8 for 1.16.5 and older)."
    if "unsupported class file major version 61" in low:
        return "HINT: Wrong Java version. Minecraft 1.16.5 and older need Java 8."
    if "unsupported class file major version 52" in low:
        return "HINT: Java 8 is too old for this Minecraft version. Pick Java 17, 21, or 25."
    if "errorprone.annotations" in low or "resolutionexception" in low:
        return "HINT: Old ForgeGradle 6 bug on 1.20.2. This app updates it to [6.0.14,6.2) — run once more to retry."
    if "requires minecraft" in low or "requires forge" in low or "needs language provider" in low:
        return "HINT: Your mod's mods.toml says it does not match this Minecraft or Forge version."
    if "outofmemoryerror" in low or "gc overhead limit" in low:
        return "HINT: Ran out of memory. Raise Game RAM at the top and run again."
    if "nosuchmethoderror" in low or "noclassdeffounderror" in low:
        return "HINT: Minecraft/Forge changed a method or class name on this version, so the mod does not fit this version."
    if "syntaxerror:" in low or "no module named" in low or "modulenotfounderror:" in low:
        return "HINT: This old Forge script needs Python 2 (old Forge scripts break on modern Python 3)."
    if "s3.amazonaws.com" in low or "status code 308" in low or "http error 403" in low or "http error 404" in low or "http error 301" in low or "urlopen error" in low:
        return "HINT: This old Forge script tried to download files from an old link that no longer works."
    if "mcp" in low and ("not found" in low or "please download" in low or "missing" in low):
        return "HINT: This old Forge zip expects the separate MCP folder placed inside it before installing."
    if "is not recognized as an internal" in low or "cannot find the path specified" in low:
        return "HINT: A file or tool this old script expects is missing inside the zip or on your PC."
    return ""


def find_logs_folder(proj_dir: Path) -> Path:
    for rel in (
        Path("run") / "crash-reports",
        Path("run") / "logs",
        Path("runs") / "client" / "crash-reports",
        Path("runs") / "client" / "logs",
        Path("jars"),
        Path("run"),
    ):
        p = proj_dir / rel
        if p.exists():
            return p
    return proj_dir


def extract_error_summary(file_path: Path, is_crash_report: bool = False) -> str:
    try:
        raw = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"Could not read {file_path.name}: {e}"

    lines = raw.splitlines()
    if not lines:
        return f"{file_path.name} is empty."

    if is_crash_report:
        return "\n".join(lines[:45])
    if file_path.name.lower().startswith("hs_err_pid"):
        return "\n".join(lines[:35])

    hit_indices = []
    for i, line in enumerate(lines):
        low = line.lower()
        if any(k in low for k in ERROR_KEYS):
            hit_indices.append(i)

    if not hit_indices:
        return "\n".join(lines[-35:])

    selected = set()
    for idx in hit_indices[-6:]:
        for j in range(max(0, idx - 1), min(len(lines), idx + 6)):
            selected.add(j)

    out = []
    prev = -2
    for j in sorted(selected):
        if j > prev + 1:
            out.append("...")
        out.append(lines[j])
        prev = j
    if len(out) > 65:
        out = out[-65:]
    return "\n".join(out)


def collect_error_info(proj_dir: Path, started_at: float = None) -> tuple[str, Path | None, Path]:
    if not proj_dir or not proj_dir.exists():
        return "No workspace folder found yet.", None, TEST_MODS_DIR

    logs_folder = find_logs_folder(proj_dir)

    def newest_matching(paths: list[Path]) -> Path | None:
        existing = []
        for p in paths:
            if p.exists() and p.is_file():
                mtime = p.stat().st_mtime
                if started_at is None or mtime >= (started_at - 3):
                    existing.append((mtime, p))
        if not existing:
            return None
        existing.sort(key=lambda t: t[0], reverse=True)
        return existing[0][1]

    crash_files = []
    hs_files = []
    for folder in (
        proj_dir / "run" / "crash-reports",
        proj_dir / "runs" / "client" / "crash-reports",
        proj_dir / "crash-reports",
    ):
        if folder.exists():
            crash_files.extend(folder.glob("*.txt"))

    for folder in (proj_dir / "run", proj_dir / "runs" / "client", proj_dir):
        if folder.exists():
            hs_files.extend(folder.glob("hs_err_pid*.log"))

    crash_hit = newest_matching(crash_files)
    if crash_hit:
        return extract_error_summary(crash_hit, is_crash_report=True), crash_hit, crash_hit.parent

    hs_hit = newest_matching(hs_files)
    if hs_hit:
        return extract_error_summary(hs_hit), hs_hit, hs_hit.parent

    log_candidates = [
        proj_dir / "run" / "logs" / "latest.log",
        proj_dir / "runs" / "client" / "logs" / "latest.log",
        proj_dir / CONSOLE_LOG_NAME,
        proj_dir / "run" / "logs" / "debug.log",
        proj_dir / "runs" / "client" / "logs" / "debug.log",
    ]

    chosen = newest_matching(log_candidates)
    if chosen:
        return extract_error_summary(chosen), chosen, chosen.parent

    return "No crash report or log file was found for this run.", None, logs_folder


def build_checklist_text(
    mod_name: str,
    items: list[dict],
    default_mod_jar: str = "",
    ram_gb: int = 8,
) -> str:
    total = len(items)
    yes_count = sum(1 for i in items if i["status"] == "YES")
    no_count = sum(1 for i in items if i["status"] == "NO")
    skip_count = sum(1 for i in items if i["status"] == "SKIP")
    left_count = sum(1 for i in items if i["status"] == "PENDING")

    lines = [
        f"MOD CHECKLIST: {mod_name}",
        f"Updated: {now_text()}",
        f"Game RAM: {ram_gb} GB",
        f"Total: {total} | YES: {yes_count} | NO: {no_count} | SKIP: {skip_count} | LEFT: {left_count}",
    ]
    if default_mod_jar:
        lines.append(f"Mod .jar: {default_mod_jar}")
    lines.append("=" * 72)
    lines.append("")

    tag_map = {"YES": "[YES ]", "NO": "[NO  ]", "SKIP": "[SKIP]", "PENDING": "[    ]"}

    current_loader = None
    for item in items:
        if item["loader"] != current_loader:
            current_loader = item["loader"]
            lines.append(f"--- {current_loader.upper()} ---")
        tag = tag_map.get(item["status"], "[    ]")
        ver = item.get("version") or "unknown"
        when = f" ({item['tested_at']})" if item.get("tested_at") else ""
        lines.append(f"{tag} [{ver}] {item['name']}{when}")
        if item.get("java_used"):
            jp = f" [{item['java_path']}]" if item.get("java_path") else ""
            lines.append(f"       Java used: {item['java_used']}{jp}")
        if item.get("saved_folder"):
            lines.append(f"       Good folder: {item['saved_folder']}")
        if item.get("note", "").strip():
            lines.append(f"       Note: {item['note'].strip()}")
    lines.append("")
    return "\r\n".join(lines)


def kill_process_tree(proc: subprocess.Popen):
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            proc.terminate()
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


# ---------------- JAVA DOWNLOAD POPUP ----------------
class JavaDownloadDialog(tk.Toplevel):
    def __init__(self, parent, javas_now: dict[int, str], preselect: list[int] | None = None, on_done=None):
        super().__init__(parent)
        self.title("Download Java Versions (Safe Zip Copy)")
        self.geometry("560x360")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.on_done = on_done
        self.cancel_event = threading.Event()
        self.q = queue.Queue()
        self.downloading = False
        self.succeeded_versions: list[int] = []

        frame = tk.Frame(self, padx=16, pady=12)
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame,
            text="Saves into test_mods\\java_versions (won't replace your old Java or change Windows settings).",
            font=("Segoe UI", 9, "bold"),
            fg="#146c2e",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))

        self.checks: dict[int, tk.BooleanVar] = {}
        desc_map = {
            8: "Java 8   (for Minecraft 1.16.5 and older)",
            17: "Java 17  (for Minecraft 1.17 to 1.20.4)",
            21: "Java 21  (for Minecraft 1.20.5 to 1.21.11)",
            25: "Java 25  (for Minecraft 26.1 and newer)",
        }

        for maj in REQUIRED_JAVAS:
            already = maj in javas_now
            default_on = (maj in preselect) if preselect is not None else (not already)
            var = tk.BooleanVar(value=default_on)
            self.checks[maj] = var
            suffix = "  — already on PC" if already else "  — missing"
            row = tk.Frame(frame)
            row.pack(fill="x", pady=2)
            tk.Checkbutton(row, text=desc_map[maj] + suffix, variable=var, font=("Segoe UI", 9)).pack(side="left")

        self.status_label = tk.Label(frame, text="Pick what you want and click Download.", font=("Segoe UI", 9), fg="#222222")
        self.status_label.pack(anchor="w", pady=(14, 4))

        self.prog = ttk.Progressbar(frame, length=520, mode="determinate", maximum=100)
        self.prog.pack(fill="x", pady=(0, 12))

        btns = tk.Frame(frame)
        btns.pack(fill="x", pady=(4, 0))
        self.dl_btn = tk.Button(
            btns,
            text="Download Selected",
            bg="#1f6fb8",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            padx=12,
            command=self.start_download,
        )
        self.dl_btn.pack(side="left")

        self.cancel_btn = tk.Button(btns, text="Close", width=10, command=self.cancel_or_close)
        self.cancel_btn.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self.cancel_or_close)
        if preselect:
            self.after(200, self.start_download)

    def start_download(self):
        if self.downloading:
            return
        targets = [m for m in REQUIRED_JAVAS if self.checks[m].get()]
        if not targets:
            messagebox.showinfo("Nothing picked", "Check at least one Java version first.", parent=self)
            return

        self.downloading = True
        self.cancel_event.clear()
        self.succeeded_versions = []
        self.dl_btn.config(state="disabled")
        self.cancel_btn.config(text="Cancel")

        def worker():
            errors = []
            for idx, maj in enumerate(targets, start=1):
                if self.cancel_event.is_set():
                    break
                try:
                    def cb(msg, pct, i=idx, tot=len(targets), m=maj):
                        self.q.put(("progress", f"[{i}/{tot}] {msg}", pct))

                    dest = download_one_java(maj, cb, self.cancel_event)
                    self.succeeded_versions.append(maj)
                    self.q.put(("progress", f"[{idx}/{len(targets)}] Saved Java {maj} -> {dest.name}", 100))
                except Exception as e:
                    if not self.cancel_event.is_set():
                        errors.append(f"Java {maj}: {e}")
            self.q.put(("done", errors, self.cancel_event.is_set()))

        threading.Thread(target=worker, daemon=True).start()
        self.after(100, self.poll)

    def poll(self):
        finished = False
        while True:
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                break
            if msg[0] == "progress":
                self.status_label.config(text=msg[1])
                self.prog["value"] = msg[2]
            elif msg[0] == "done":
                finished = True
                errors, canceled = msg[1], msg[2]
                self.downloading = False
                self.dl_btn.config(state="normal")
                self.cancel_btn.config(text="Close")

                if self.on_done:
                    self.on_done(self.succeeded_versions)

                if canceled:
                    self.status_label.config(text="Download canceled.")
                elif errors:
                    messagebox.showwarning(
                        "Some downloads failed",
                        "Could not finish:\n\n" + "\n".join(errors),
                        parent=self,
                    )
                    self.status_label.config(text="Done with some errors.")
                else:
                    self.status_label.config(text="All picked Java versions are ready!")
                    self.destroy()
                    return
        if not finished and self.winfo_exists():
            self.after(100, self.poll)

    def cancel_or_close(self):
        if self.downloading:
            self.cancel_event.set()
            self.status_label.config(text="Canceling...")
        else:
            self.destroy()


class LiveLogWindow(tk.Toplevel):
    def __init__(self, parent, title_text: str, log_file: Path, on_stop):
        super().__init__(parent)
        self.title(f"Live Test Log - {title_text}")
        self.geometry("860x480")
        self.log_file = log_file
        self.on_stop = on_stop
        self.protocol("WM_DELETE_WINDOW", self.withdraw)

        top = tk.Frame(self, padx=8, pady=6, bg="#f0f0f0")
        top.pack(fill="x")
        self.status_label = tk.Label(
            top,
            text="Running test... closes automatically when it finishes.",
            font=("Segoe UI", 9, "bold"),
            bg="#f0f0f0",
        )
        self.status_label.pack(side="left")

        tk.Button(top, text="Stop Test", bg="#b82525", fg="white", command=self.stop_clicked).pack(side="right", padx=3)
        tk.Button(top, text="Open Full Log", command=self.open_log).pack(side="right", padx=3)
        tk.Button(top, text="Copy Log", command=self.copy_log).pack(side="right", padx=3)

        self.text = scrolledtext.ScrolledText(
            self,
            font=("Consolas", 9),
            bg="#141414",
            fg="#eaeaea",
            wrap="word",
        )
        self.text.pack(fill="both", expand=True, padx=6, pady=6)

    def append_line(self, line: str):
        if not self.winfo_exists():
            return
        self.text.insert(tk.END, line)
        line_count = int(self.text.index("end-1c").split(".")[0])
        if line_count > 1200:
            self.text.delete("1.0", "200.0")
        self.text.see(tk.END)

    def stop_clicked(self):
        if self.on_stop:
            self.on_stop()

    def open_log(self):
        if self.log_file.exists():
            subprocess.Popen(["notepad.exe", str(self.log_file)])

    def copy_log(self):
        if self.winfo_exists():
            data = self.text.get("1.0", tk.END)
            self.clipboard_clear()
            self.clipboard_append(data)
            self.update()


class ErrorViewerDialog(tk.Toplevel):
    def __init__(self, parent, title_text: str, error_text: str, log_file: Path | None, logs_folder: Path, java_used: str = ""):
        super().__init__(parent)
        self.title(title_text)
        self.geometry("780x510")
        self.transient(parent)

        frame = tk.Frame(self, padx=12, pady=10)
        frame.pack(fill="both", expand=True)

        if java_used:
            tk.Label(frame, text=f"Java used: {java_used}", font=("Segoe UI", 9, "bold"), fg="#1f6fb8").pack(anchor="w", pady=(0, 4))

        hint = detect_quick_hint(error_text)
        if hint:
            tk.Label(
                frame,
                text=hint,
                font=("Segoe UI", 9, "bold"),
                fg="#8a4b08",
                bg="#fff4d6",
                wraplength=730,
                justify="left",
                padx=8,
                pady=6,
            ).pack(fill="x", pady=(0, 8))

        src_label = f"Source file: {log_file}" if log_file else "No log file found yet."
        tk.Label(frame, text=src_label, font=("Segoe UI", 9, "bold"), wraplength=720, justify="left").pack(anchor="w", pady=(0, 6))

        box = scrolledtext.ScrolledText(frame, font=("Consolas", 9), wrap="word", bg="#141414", fg="#f3f3f3")
        box.pack(fill="both", expand=True, pady=(0, 8))
        box.insert("1.0", error_text)
        box.config(state="disabled")

        btns = tk.Frame(frame)
        btns.pack(fill="x")

        def copy_err():
            self.clipboard_clear()
            self.clipboard_append(error_text)
            self.update()
            copy_btn.config(text="Copied!")

        copy_btn = tk.Button(btns, text="Copy Error", bg="#1f6fb8", fg="white", command=copy_err)
        copy_btn.pack(side="left", padx=(0, 6))

        if log_file and log_file.exists():
            tk.Button(btns, text="Open Full Log in Notepad", command=lambda: subprocess.Popen(["notepad.exe", str(log_file)])).pack(side="left", padx=6)

        if logs_folder and logs_folder.exists():
            tk.Button(btns, text="Open Logs Folder", command=lambda: os.startfile(str(logs_folder))).pack(side="left", padx=6)

        tk.Button(btns, text="Close", command=self.destroy).pack(side="right")


class AskResultDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        item: dict,
        good_folder_name: str,
        return_code: int,
        error_text: str,
        log_file: Path | None,
        logs_folder: Path,
        java_used: str,
    ):
        super().__init__(parent)
        self.title("Test Closed - Did it work?")
        self.result = None
        self.geometry("740x590")
        self.minsize(580, 460)
        self.transient(parent)
        self.attributes("-topmost", True)
        self.grab_set()

        frame = tk.Frame(self, padx=14, pady=12)
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame,
            text=f"Closed: {item['name']}  (exit code {return_code})",
            font=("Segoe UI", 10, "bold"),
            wraplength=700,
            justify="left",
        ).pack(anchor="w")

        tk.Label(
            frame,
            text=f"Java used: {java_used}",
            font=("Segoe UI", 9, "bold"),
            fg="#1f6fb8",
        ).pack(anchor="w", pady=(2, 2))

        hint = detect_quick_hint(error_text)
        if hint:
            tk.Label(
                frame,
                text=hint,
                font=("Segoe UI", 9, "bold"),
                fg="#8a4b08",
                bg="#fff4d6",
                wraplength=690,
                justify="left",
                padx=8,
                pady=5,
            ).pack(fill="x", pady=(4, 4))

        tk.Label(frame, text="Did your mod work on this version?", font=("Segoe UI", 11), pady=3).pack(anchor="w")

        tk.Label(
            frame,
            text=f"If YES, saves ORIGINAL mod jar to Desktop\\{good_folder_name}",
            font=("Segoe UI", 9),
            fg="#146c2e",
            justify="left",
        ).pack(anchor="w", pady=(0, 6))

        src_name = f"From: {log_file.name}" if log_file else "No log file found"
        err_hdr = tk.Frame(frame)
        err_hdr.pack(fill="x")
        tk.Label(err_hdr, text=f"Last error lines / log ({src_name}):", font=("Segoe UI", 9, "bold")).pack(side="left")

        def copy_err():
            self.clipboard_clear()
            self.clipboard_append(error_text)
            self.update()
            copy_btn.config(text="Copied!")

        copy_btn = tk.Button(err_hdr, text="Copy Error", font=("Segoe UI", 8), command=copy_err)
        copy_btn.pack(side="right", padx=2)
        if log_file and log_file.exists():
            tk.Button(
                err_hdr,
                text="Open Full Log",
                font=("Segoe UI", 8),
                command=lambda: subprocess.Popen(["notepad.exe", str(log_file)]),
            ).pack(side="right", padx=2)
        if logs_folder and logs_folder.exists():
            tk.Button(
                err_hdr,
                text="Open Logs Folder",
                font=("Segoe UI", 8),
                command=lambda: os.startfile(str(logs_folder)),
            ).pack(side="right", padx=2)

        log_box = scrolledtext.ScrolledText(frame, height=11, font=("Consolas", 8), wrap="word", bg="#141414", fg="#f0f0f0")
        log_box.pack(fill="both", expand=True, pady=(3, 8))
        log_box.insert("1.0", error_text)
        log_box.config(state="disabled")

        tk.Label(frame, text="Note (Java tag is already added for you):", font=("Segoe UI", 9)).pack(anchor="w")
        self.note_var = tk.StringVar(value=item.get("note", ""))
        note_entry = tk.Entry(frame, textvariable=self.note_var, font=("Segoe UI", 10))
        note_entry.pack(fill="x", pady=(2, 10))
        note_entry.focus_set()

        btns = tk.Frame(frame)
        btns.pack(fill="x")

        tk.Button(
            btns, text="YES (Save Good)", bg="#1f8a3c", fg="white", font=("Segoe UI", 10, "bold"),
            width=15, command=lambda: self.choose("YES"),
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            btns, text="NO (Broken)", bg="#b82525", fg="white", font=("Segoe UI", 10, "bold"),
            width=12, command=lambda: self.choose("NO"),
        ).pack(side="left", padx=6)
        tk.Button(
            btns, text="SKIP", bg="#666666", fg="white", font=("Segoe UI", 10),
            width=8, command=lambda: self.choose("SKIP"),
        ).pack(side="left", padx=6)
        tk.Button(btns, text="Cancel", font=("Segoe UI", 10), width=8, command=self.destroy).pack(side="right")

        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        x = (self.winfo_screenwidth() // 2) - (self.winfo_width() // 2)
        y = (self.winfo_screenheight() // 2) - (self.winfo_height() // 2)
        self.geometry(f"+{x}+{y}")
        self.lift()
        self.focus_force()
        parent.wait_window(self)

    def choose(self, status: str):
        self.result = (status, self.note_var.get().strip())
        self.destroy()


class ModTesterApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"Mod Version Tester ({APP_VERSION})")
        self.root.geometry("1140x840")
        self.root.minsize(940, 660)

        TEST_MODS_DIR.mkdir(parents=True, exist_ok=True)
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
        JAVA_DIR.mkdir(parents=True, exist_ok=True)

        self.mod_name = ""
        self.session_file = None
        self.live_checklist_file = None
        self.items = []
        self.default_mod_jar = ""
        self.custom_javas: dict[str, str] = {}
        self.javas: dict[int, str] = find_all_javas(self.custom_javas)
        self._runner_cache: dict[str, tuple[str, str]] = {}

        self.remap_var = tk.BooleanVar(value=True)

        default_game_ram = 8 if PC_RAM_GB >= 16 else 4
        self.ram_gb_var = tk.StringVar(value=str(default_game_ram))
        self.ram_slider_var = tk.IntVar(value=default_game_ram)
        self._syncing_ram = False

        self.java_override_var = tk.StringVar(value="Auto")
        self.visible_indices = []
        self.selected_item_idx = None
        self.test_running = False
        self.stop_requested = False
        self.active_proc = None
        self.live_win = None
        self.log_queue = queue.Queue()
        self.active_run_meta = None
        self.in_main_screen = False
        self.filter_var = tk.StringVar(value="All")

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.show_start_screen()

    # ---------------- RUNNER DETECTION (GRADLE OR OLD SCRIPTS) ----------------
    def item_runner_info(self, item: dict, refresh: bool = False) -> tuple[str, str]:
        key = item["rel_path"]
        if not refresh and key in self._runner_cache:
            return self._runner_cache[key]

        ws = self.workspace_dir_for(item)
        if ws.exists() and any(ws.iterdir()):
            if find_project_dir(ws) is not None:
                info = ("gradle", "gradlew.bat")
            else:
                launch_s, setup_s = find_old_runners(ws)
                if launch_s:
                    info = ("old_launch", launch_s.name)
                elif setup_s:
                    info = ("old_setup", setup_s.name)
                else:
                    info = ("none", "")
            self._runner_cache[key] = info
            return info

        src = self.source_file_for(item)
        info = peek_runner_in_zip(src) if src.suffix.lower() == ".zip" else ("none", "")
        self._runner_cache[key] = info
        return info

    def skip_no_gradle_items(self):
        self.save_current_fields()
        hits = []
        for idx, item in enumerate(self.items):
            if item["status"] != "PENDING":
                continue
            kind, _ = self.item_runner_info(item)
            if kind != "gradle":
                hits.append(idx)
        if not hits:
            messagebox.showinfo("None left", "No pending old zips without gradlew.bat were found.")
            return

        go = messagebox.askyesno(
            "Skip old pre-Gradle zips?",
            f"Found {len(hits)} pending old zip(s) without gradlew.bat.\n\n"
            "You can still auto-run them one by one if you want.\n"
            "Mark all of them as SKIP anyway?",
        )
        if not go:
            return

        stamp = now_text()
        for idx in hits:
            self.items[idx]["status"] = "SKIP"
            self.items[idx]["tested_at"] = stamp
            if not self.items[idx].get("note", "").strip():
                self.items[idx]["note"] = "Old pre-Gradle Forge zip (no gradlew.bat)"
        self.save_session()
        nxt = self.find_next_pending(-1)
        if nxt is None:
            nxt = self.selected_item_idx if self.selected_item_idx is not None else 0
        self.refresh_list(select_item_idx=nxt, save_first=False)
        self.status_bar.config(text=f"Skipped {len(hits)} old pre-Gradle zip(s).")

    # ---------------- JAVA HELPERS ----------------
    def rescan_javas(self):
        self.javas = find_all_javas(self.custom_javas)
        self.update_java_badges()
        self.update_java_override_label()

    def target_java_major_for_item(self, item: dict) -> int:
        ov = str(item.get("java_override", "")).strip()
        if ov.isdigit():
            return int(ov)
        if (
            self.in_main_screen
            and self.selected_item_idx is not None
            and self.items[self.selected_item_idx] is item
            and hasattr(self, "version_var")
        ):
            ver = self.version_var.get().strip()
        else:
            ver = item.get("version") or ""
        return needed_java_major(ver)

    def resolve_java_for_item(self, item: dict) -> tuple[int, str, str, str]:
        maj = self.target_java_major_for_item(item)
        home = self.javas.get(maj, "")
        label, tag = format_java_details(home, fallback_major=maj)
        return maj, home, label, tag

    def open_java_downloader(self, preselect: list[int] | None = None, after_callback=None):
        def done_cb(succeeded: list[int]):
            self.rescan_javas()
            self.save_session()
            if after_callback:
                after_callback(succeeded)

        JavaDownloadDialog(self.root, self.javas, preselect=preselect, on_done=done_cb)

    def pick_java_folder(self):
        chosen = filedialog.askdirectory(
            title="Pick a JDK folder (the folder that has 'bin\\java.exe' inside it)",
            initialdir=str(JAVA_DIR if JAVA_DIR.exists() else Path(r"C:\Program Files")),
        )
        if not chosen:
            return
        p = Path(chosen)
        if not (p / "bin" / "java.exe").exists():
            messagebox.showwarning(
                "Wrong folder",
                "That folder does not have 'bin\\java.exe' inside it.\nPick the main JDK folder (like jdk-17...).",
            )
            return
        maj, ver_str, _ = get_java_info(p)
        if maj is None:
            messagebox.showwarning("Could not tell version", "Could not read what Java version is inside that folder.")
            return
        self.custom_javas[str(maj)] = str(p)
        self.rescan_javas()
        self.save_session()
        messagebox.showinfo("Java saved", f"Saved Java {maj} ({ver_str}):\n{p}")

    def update_java_badges(self):
        if not self.in_main_screen or not hasattr(self, "java_badges"):
            return
        for maj, lbl in self.java_badges.items():
            if not lbl.winfo_exists():
                continue
            home = self.javas.get(maj, "")
            if home:
                _, ver_str, has_javac = get_java_info(Path(home))
                kind = "" if has_javac else " JRE"
                short_ver = ver_str if ver_str else str(maj)
                lbl.config(text=f"Java {maj}: OK ({short_ver}{kind})", fg="#146c2e", bg="#e6f4ea")
            else:
                lbl.config(text=f"Java {maj}: Missing", fg="#b82525", bg="#fdecec")

    def update_java_override_label(self):
        if not self.in_main_screen or self.selected_item_idx is None:
            return
        if not hasattr(self, "java_override_status") or not self.java_override_status.winfo_exists():
            return
        item = self.items[self.selected_item_idx]
        kind, sname = self.item_runner_info(item)
        maj = self.target_java_major_for_item(item)
        home = self.javas.get(maj, "")
        java_txt = format_java_details(home, fallback_major=maj)[0] if home else f"Java {maj} (Missing)"
        fg_ok = "#146c2e" if home else "#b82525"

        if kind == "gradle":
            self.java_override_status.config(text=f"Will run with: {java_txt}", fg=fg_ok)
        elif kind == "old_launch":
            self.java_override_status.config(text=f"Old zip ({sname}) — will auto-run with: {java_txt}", fg=fg_ok)
        elif kind == "old_setup":
            self.java_override_status.config(text=f"Old zip ({sname}) — will auto-run setup with: {java_txt}", fg="#8a4b08" if home else "#b82525")
        else:
            self.java_override_status.config(text="No gradlew.bat / .bat found — click Run to inspect zip files", fg="#8a4b08")

    def on_java_override_pick(self, event=None):
        if self.selected_item_idx is None:
            return
        choice = self.java_override_var.get().strip()
        val = ""
        if choice.startswith("Java "):
            num = choice.replace("Java ", "").strip()
            if num.isdigit():
                val = num
        self.items[self.selected_item_idx]["java_override"] = val
        self.update_java_override_label()
        self.save_session()

    # ---------------- RAM HELPERS ----------------
    def get_ram_gb(self) -> int:
        try:
            val = int(self.ram_gb_var.get().strip())
        except Exception:
            val = 8
        return max(1, min(PC_RAM_GB, val))

    def set_game_ram(self, gb: int):
        gb = max(1, min(PC_RAM_GB, int(gb)))
        self._syncing_ram = True
        self.ram_gb_var.set(str(gb))
        self.ram_slider_var.set(gb)
        self._syncing_ram = False
        self.update_ram_button_labels()
        self.save_session()

    def on_ram_slider(self, val):
        if self._syncing_ram:
            return
        gb = int(float(val))
        self._syncing_ram = True
        self.ram_gb_var.set(str(gb))
        self._syncing_ram = False
        self.update_ram_button_labels()

    def on_ram_entry_change(self, event=None):
        if self._syncing_ram:
            return
        raw = self.ram_gb_var.get().strip()
        if not raw.isdigit():
            return
        gb = max(1, min(PC_RAM_GB, int(raw)))
        self._syncing_ram = True
        self.ram_slider_var.set(gb)
        self._syncing_ram = False
        self.update_ram_button_labels()
        self.save_session()

    def update_ram_button_labels(self):
        if not self.in_main_screen:
            return
        g_ram = self.get_ram_gb()
        if hasattr(self, "ram_summary_label") and self.ram_summary_label.winfo_exists():
            self.ram_summary_label.config(text=f"Game: {g_ram} GB  (PC has {PC_RAM_GB} GB)")
        if hasattr(self, "run_btn") and self.run_btn.winfo_exists() and not self.test_running:
            self.run_btn.config(text=f"Put Mod In & Run Test ({g_ram} GB RAM)")
        self.update_app_label()

    def clear_window(self):
        self.in_main_screen = False
        for widget in self.root.winfo_children():
            widget.destroy()

    def close_live_log_window(self):
        if self.live_win and self.live_win.winfo_exists():
            try:
                self.live_win.destroy()
            except Exception:
                pass
        self.live_win = None

    # ---------------- START SCREEN ----------------
    def show_start_screen(self):
        self.clear_window()
        self.root.title(f"Mod Version Tester ({APP_VERSION}) - Pick a Mod")

        outer = tk.Frame(self.root, padx=24, pady=20)
        outer.pack(fill="both", expand=True)

        tk.Label(outer, text=f"Mod Version Tester ({APP_VERSION})", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text=f"Put your mod .jar right inside: {TEST_MODS_DIR}",
            font=("Segoe UI", 9),
            fg="#146c2e",
        ).pack(anchor="w", pady=(2, 14))

        new_box = tk.LabelFrame(outer, text="Start a new mod checklist", padx=12, pady=10, font=("Segoe UI", 10, "bold"))
        new_box.pack(fill="x", pady=(0, 14))

        row1 = tk.Frame(new_box)
        row1.pack(fill="x", pady=(0, 8))
        tk.Label(row1, text="Mod name:", width=18, anchor="w", font=("Segoe UI", 10)).pack(side="left")
        self.new_mod_var = tk.StringVar()
        entry = tk.Entry(row1, textvariable=self.new_mod_var, font=("Segoe UI", 10))
        entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        entry.focus_set()
        entry.bind("<Return>", lambda e: self.start_new_session())

        row_find = tk.Frame(new_box)
        row_find.pack(fill="x", pady=(0, 6))
        tk.Label(row_find, text="Found in test_mods:", width=18, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        self.start_jar_combo = ttk.Combobox(row_find, state="readonly", font=("Segoe UI", 9))
        self.start_jar_combo.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.start_jar_combo.bind("<<ComboboxSelected>>", self.on_start_jar_pick)
        tk.Button(row_find, text="Refresh", width=12, command=self.refresh_start_jars).pack(side="left")

        row2 = tk.Frame(new_box)
        row2.pack(fill="x", pady=(0, 8))
        tk.Label(row2, text="Your mod .jar:", width=18, anchor="w", font=("Segoe UI", 10)).pack(side="left")
        self.new_jar_var = tk.StringVar()
        tk.Entry(row2, textvariable=self.new_jar_var, font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True, padx=(0, 8))
        tk.Button(row2, text="Pick .jar", width=12, command=self.pick_start_jar).pack(side="left")

        self.start_jar_status = tk.Label(new_box, text="", font=("Segoe UI", 8), fg="#555555")
        self.start_jar_status.pack(anchor="w", pady=(0, 8))

        btn_row = tk.Frame(new_box)
        btn_row.pack(anchor="w")
        tk.Button(
            btn_row,
            text="Start New Checklist",
            bg="#1f6fb8",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            padx=14,
            pady=5,
            command=self.start_new_session,
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            btn_row,
            text="Download All Java (8, 17, 21, 25)",
            bg="#1f8a3c",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=5,
            command=lambda: self.open_java_downloader(),
        ).pack(side="left")

        self.refresh_start_jars()

        saved_box = tk.LabelFrame(outer, text="Or resume a saved checklist", padx=12, pady=10, font=("Segoe UI", 10, "bold"))
        saved_box.pack(fill="both", expand=True)

        self.saved_files = sorted(SESSIONS_DIR.glob("*.json"))
        self.saved_files = [f for f in self.saved_files if not f.name.startswith("srg_map_")]
        self.saved_list = tk.Listbox(saved_box, font=("Consolas", 10), height=12)
        self.saved_list.pack(fill="both", expand=True, pady=(0, 10))
        self.saved_list.bind("<Double-Button-1>", lambda e: self.resume_selected_session())

        for f in self.saved_files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                items = data.get("items", [])
                done = sum(1 for i in items if i.get("status") != "PENDING")
                self.saved_list.insert(tk.END, f"{data.get('mod_name', f.stem)}  ({done}/{len(items)} done)")
            except Exception:
                self.saved_list.insert(tk.END, f"{f.stem}  (could not read)")

        if not self.saved_files:
            self.saved_list.insert(tk.END, "No saved checklists yet.")

        tk.Button(saved_box, text="Resume Selected", font=("Segoe UI", 10, "bold"), padx=12, command=self.resume_selected_session).pack(anchor="w")

    def refresh_start_jars(self):
        jars = find_root_mod_jars(TEST_MODS_DIR)
        names = [p.name for p in jars]
        self.start_jar_combo["values"] = names
        if jars:
            self.start_jar_combo.current(0)
            if not self.new_jar_var.get().strip() or not Path(self.new_jar_var.get().strip()).exists():
                self.new_jar_var.set(str(jars[0]))
            self.start_jar_status.config(text=f"Found {len(jars)} .jar file(s) in test_mods. Newest one is picked.", fg="#146c2e")
        else:
            self.start_jar_combo.set("")
            self.start_jar_status.config(text="Drop your mod .jar in C:\\Users\\louis\\Desktop\\test_mods and click Refresh.", fg="#555555")

    def on_start_jar_pick(self, event=None):
        chosen_name = self.start_jar_combo.get().strip()
        if chosen_name:
            self.new_jar_var.set(str(TEST_MODS_DIR / chosen_name))

    def pick_start_jar(self):
        chosen = filedialog.askopenfilename(title="Pick your mod .jar file", initialdir=str(TEST_MODS_DIR), filetypes=[("Mod jar files", "*.jar"), ("All files", "*.*")])
        if chosen:
            self.new_jar_var.set(chosen)

    def start_new_session(self):
        name = self.new_mod_var.get().strip()
        if not name:
            messagebox.showwarning("Missing name", "Type a mod name first.")
            return

        session_path = SESSIONS_DIR / f"{slug_name(name)}.json"
        if session_path.exists():
            if not messagebox.askyesno("Already exists", f"A saved checklist for '{name}' already exists.\nOpen the saved one instead?"):
                return
            self.load_session(session_path)
            return

        items = scan_mod_versions(TEST_MODS_DIR)
        if not items:
            messagebox.showwarning("No MDK files found", f"No MDK .zip files were found in:\n{TEST_MODS_DIR}\n\nPut your MDK files there first.")
            return

        picked_jar = self.new_jar_var.get().strip()
        if not picked_jar:
            root_jars = find_root_mod_jars(TEST_MODS_DIR)
            if root_jars:
                picked_jar = str(root_jars[0])

        self.mod_name = name
        self.session_file = session_path
        self.live_checklist_file = SESSIONS_DIR / f"{slug_name(name)}_CHECKLIST.txt"
        self.items = items
        self.default_mod_jar = picked_jar
        self.remap_var.set(True)
        self._runner_cache = {}
        self.save_session()
        self.show_main_screen()

    def resume_selected_session(self):
        if not self.saved_files:
            return
        sel = self.saved_list.curselection()
        if not sel:
            messagebox.showinfo("Pick one", "Click a saved checklist in the list first.")
            return
        self.load_session(self.saved_files[sel[0]])

    def load_session(self, path: Path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            messagebox.showerror("Error", f"Could not load file:\n{e}")
            return

        self.mod_name = data.get("mod_name", path.stem)
        self.session_file = path
        self.live_checklist_file = SESSIONS_DIR / f"{slug_name(self.mod_name)}_CHECKLIST.txt"
        raw_items = data.get("items", [])
        self.default_mod_jar = data.get("default_mod_jar", "")
        self._runner_cache = {}

        loaded_custom = data.get("custom_javas", {})
        if isinstance(loaded_custom, dict):
            self.custom_javas = {str(k): str(v) for k, v in loaded_custom.items() if v}
        old_j17 = data.get("java17_home", "").strip()
        if old_j17 and "17" not in self.custom_javas and (Path(old_j17) / "bin" / "java.exe").exists():
            self.custom_javas["17"] = old_j17
        self.javas = find_all_javas(self.custom_javas)

        self.remap_var.set(bool(data.get("remap_forge_jar", True)))

        loaded_ram = max(1, min(PC_RAM_GB, int(data.get("ram_gb", 8))))
        self._syncing_ram = True
        self.ram_gb_var.set(str(loaded_ram))
        self.ram_slider_var.set(loaded_ram)
        self._syncing_ram = False

        self.items = []
        removed = 0
        for item in raw_items:
            if is_root_mod_jar(Path(item["rel_path"])):
                removed += 1
                continue
            if item["rel_path"].lower().startswith("java_versions/"):
                removed += 1
                continue
            if not item.get("version"):
                src = TEST_MODS_DIR / Path(item["rel_path"])
                item["version"] = extract_mc_version(item["name"], src)
            item.setdefault("mod_jar", "")
            item.setdefault("saved_folder", "")
            item.setdefault("java_override", "")
            item.setdefault("java_used", "")
            item.setdefault("java_path", "")
            self.items.append(item)

        if not self.default_mod_jar or not Path(self.default_mod_jar).exists():
            root_jars = find_root_mod_jars(TEST_MODS_DIR)
            if root_jars:
                self.default_mod_jar = str(root_jars[0])

        existing = {i["rel_path"] for i in self.items}
        added = 0
        for found in scan_mod_versions(TEST_MODS_DIR):
            if found["rel_path"] not in existing:
                self.items.append(found)
                added += 1
        if added > 0:
            self.items.sort(key=lambda x: (x["loader"], natural_key(x["name"])))

        if removed or added:
            notes = []
            if removed:
                notes.append(f"Cleaned {removed} non-MDK file(s) out of the list.")
            if added:
                notes.append(f"Added {added} new MDK version(s) as PENDING.")
            messagebox.showinfo("List updated", "\n".join(notes))

        self.save_session()
        self.show_main_screen()

    # ---------------- MAIN SCREEN ----------------
    def show_main_screen(self):
        self.clear_window()
        self.in_main_screen = True
        self.root.title(f"Mod Version Tester ({APP_VERSION}) - {self.mod_name}")
        self.selected_item_idx = None

        top = tk.Frame(self.root, padx=12, pady=8, bg="#f0f0f0")
        top.pack(fill="x")

        tk.Label(top, text=f"Mod: {self.mod_name}", font=("Segoe UI", 12, "bold"), bg="#f0f0f0").pack(side="left")
        self.progress_label = tk.Label(top, text="", font=("Segoe UI", 10), bg="#f0f0f0", fg="#333333")
        self.progress_label.pack(side="left", padx=14)

        tk.Button(top, text="Export All to Desktop", command=lambda: self.export_to_desktop(auto=False)).pack(side="right", padx=3)
        tk.Button(top, text="Open Notepad", command=self.open_notepad).pack(side="right", padx=3)
        tk.Button(top, text="Save", command=self.manual_save).pack(side="right", padx=3)
        tk.Button(top, text="Switch Mod", command=self.switch_mod).pack(side="right", padx=3)

        # ---- RAM & JAVA BAR ----
        ram_box = tk.LabelFrame(self.root, text="RAM & Java Versions (auto-picks the right Java for each test)", padx=10, pady=6, font=("Segoe UI", 9, "bold"))
        ram_box.pack(fill="x", padx=12, pady=(6, 2))

        rrow1 = tk.Frame(ram_box)
        rrow1.pack(fill="x", pady=(0, 4))
        tk.Label(rrow1, text="Game RAM (GB):", font=("Segoe UI", 9, "bold")).pack(side="left")
        ram_slider = tk.Scale(
            rrow1,
            from_=1,
            to=min(64, PC_RAM_GB),
            orient="horizontal",
            variable=self.ram_slider_var,
            showvalue=False,
            length=200,
            command=self.on_ram_slider,
        )
        ram_slider.pack(side="left", padx=(6, 4))
        ram_slider.bind("<ButtonRelease-1>", lambda e: self.save_session())

        ram_entry = tk.Entry(rrow1, textvariable=self.ram_gb_var, width=4, font=("Segoe UI", 9, "bold"), justify="center")
        ram_entry.pack(side="left", padx=(0, 8))
        ram_entry.bind("<KeyRelease>", self.on_ram_entry_change)
        ram_entry.bind("<FocusOut>", lambda e: self.set_game_ram(self.get_ram_gb()))

        for preset in (4, 6, 8, 12, 16, 24, 32):
            if preset <= PC_RAM_GB:
                tk.Button(
                    rrow1,
                    text=f"{preset}G",
                    width=3,
                    font=("Segoe UI", 8),
                    command=lambda p=preset: self.set_game_ram(p),
                ).pack(side="left", padx=1)

        self.ram_summary_label = tk.Label(rrow1, text="", font=("Segoe UI", 8), fg="#146c2e")
        self.ram_summary_label.pack(side="left", padx=(12, 0))

        rrow2 = tk.Frame(ram_box)
        rrow2.pack(fill="x", pady=(2, 0))
        tk.Button(
            rrow2,
            text="Download All Java",
            bg="#1f8a3c",
            fg="white",
            font=("Segoe UI", 8, "bold"),
            padx=8,
            command=lambda: self.open_java_downloader(),
        ).pack(side="left", padx=(0, 4))
        tk.Button(rrow2, text="Pick Java Folder", font=("Segoe UI", 8), command=self.pick_java_folder).pack(side="left", padx=(0, 4))
        tk.Button(rrow2, text="Refresh", font=("Segoe UI", 8), command=self.rescan_javas).pack(side="left", padx=(0, 10))

        self.java_badges: dict[int, tk.Label] = {}
        for maj in REQUIRED_JAVAS:
            lbl = tk.Label(rrow2, text=f"Java {maj}: ...", font=("Segoe UI", 8, "bold"), padx=6, pady=2)
            lbl.pack(side="left", padx=3)
            self.java_badges[maj] = lbl
        self.update_java_badges()

        # ---- YOUR MOD BOX (CLEANED UP) ----
        modbar = tk.LabelFrame(self.root, text="Your Mod", padx=10, pady=6, font=("Segoe UI", 9, "bold"))
        modbar.pack(fill="x", padx=12, pady=(4, 2))

        opt_row = tk.Frame(modbar)
        opt_row.pack(fill="x", pady=(0, 4))
        tk.Checkbutton(opt_row, text="Fix Forge .jar names", variable=self.remap_var, command=self.save_session).pack(side="left")

        root_row = tk.Frame(modbar)
        root_row.pack(fill="x", pady=2)
        tk.Label(root_row, text="Jars inside test_mods:", width=20, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        self.root_jar_combo = ttk.Combobox(root_row, state="readonly", font=("Segoe UI", 9))
        self.root_jar_combo.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.root_jar_combo.bind("<<ComboboxSelected>>", self.on_main_jar_combo_pick)
        tk.Button(root_row, text="Refresh", width=10, command=self.refresh_main_jars).pack(side="left")

        jar_row = tk.Frame(modbar)
        jar_row.pack(fill="x", pady=2)
        tk.Label(jar_row, text="Mod .jar:", width=20, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        self.default_jar_label = tk.Label(jar_row, text="", anchor="w", font=("Segoe UI", 9), fg="#222222")
        self.default_jar_label.pack(side="left", fill="x", expand=True)
        tk.Button(jar_row, text="Pick .jar", width=10, command=self.pick_default_jar).pack(side="left", padx=3)
        tk.Button(jar_row, text="Clear", width=6, command=self.clear_default_jar).pack(side="left")

        body = tk.Frame(self.root, padx=12, pady=8)
        body.pack(fill="both", expand=True)

        left = tk.Frame(body)
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))

        filter_row = tk.Frame(left)
        filter_row.pack(fill="x", pady=(0, 6))
        tk.Label(filter_row, text="Show:").pack(side="left")
        combo = ttk.Combobox(filter_row, textvariable=self.filter_var, values=["All", "PENDING", "YES", "NO", "SKIP"], state="readonly", width=12)
        combo.pack(side="left", padx=6)
        combo.bind("<<ComboboxSelected>>", lambda e: self.refresh_list())
        tk.Button(filter_row, text="Skip No-Gradle", font=("Segoe UI", 8), command=self.skip_no_gradle_items).pack(side="right")

        list_wrap = tk.Frame(left)
        list_wrap.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(list_wrap)
        scroll.pack(side="right", fill="y")

        self.listbox = tk.Listbox(list_wrap, font=("Consolas", 10), yscrollcommand=scroll.set, activestyle="dotbox", exportselection=False)
        self.listbox.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.listbox.yview)
        self.listbox.bind("<<ListboxSelect>>", self.on_list_select)

        right = tk.Frame(body, width=430)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        self.item_title = tk.Label(right, text="", font=("Segoe UI", 11, "bold"), wraplength=410, justify="left")
        self.item_title.pack(anchor="w")

        self.item_meta = tk.Label(right, text="", font=("Segoe UI", 9), fg="#555555", wraplength=410, justify="left")
        self.item_meta.pack(anchor="w", pady=(2, 6))

        ver_row = tk.Frame(right)
        ver_row.pack(fill="x", pady=(0, 4))
        tk.Label(ver_row, text="Version:", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.version_var = tk.StringVar()
        ver_entry = tk.Entry(ver_row, textvariable=self.version_var, width=12, font=("Segoe UI", 9))
        ver_entry.pack(side="left", padx=(4, 12))
        self.version_var.trace_add("write", lambda *args: (self.update_folder_preview(), self.update_java_override_label()))

        tk.Label(ver_row, text="Java:", font=("Segoe UI", 9, "bold")).pack(side="left")
        java_combo = ttk.Combobox(ver_row, textvariable=self.java_override_var, values=OVERRIDE_CHOICES, state="readonly", width=10)
        java_combo.pack(side="left", padx=4)
        java_combo.bind("<<ComboboxSelected>>", self.on_java_override_pick)

        self.java_override_status = tk.Label(right, text="", font=("Segoe UI", 8, "bold"), wraplength=410, justify="left")
        self.java_override_status.pack(anchor="w", pady=(0, 3))

        self.folder_preview_label = tk.Label(right, text="", font=("Segoe UI", 8), fg="#146c2e", wraplength=410, justify="left")
        self.folder_preview_label.pack(anchor="w", pady=(0, 6))

        self.status_badge = tk.Label(right, text="", font=("Segoe UI", 9, "bold"), padx=8, pady=3, width=20)
        self.status_badge.pack(anchor="w", pady=(0, 6))

        self.override_label = tk.Label(right, text="", font=("Segoe UI", 8), fg="#444444", wraplength=410, justify="left")
        self.override_label.pack(anchor="w", pady=(0, 6))

        test_box = tk.LabelFrame(right, text="Step 1: Put mod in and test", padx=10, pady=8, font=("Segoe UI", 9, "bold"))
        test_box.pack(fill="x", pady=(0, 6))

        self.run_btn = tk.Button(test_box, text="Put Mod In & Run Test", bg="#1f6fb8", fg="white", font=("Segoe UI", 10, "bold"), pady=6, command=self.run_test)
        self.run_btn.pack(fill="x", pady=(0, 5))

        btns_sub = tk.Frame(test_box)
        btns_sub.pack(fill="x", pady=(0, 5))
        tk.Button(btns_sub, text="View Last Error / Log", command=self.view_last_error).pack(side="left", fill="x", expand=True, padx=(0, 3))
        tk.Button(btns_sub, text="Open Logs Folder", command=self.open_logs_folder).pack(side="left", fill="x", expand=True, padx=(3, 0))

        btns_sub2 = tk.Frame(test_box)
        btns_sub2.pack(fill="x", pady=(0, 4))
        tk.Button(btns_sub2, text="Put Mod In & Open Folder", command=self.put_mod_and_open).pack(side="left", fill="x", expand=True, padx=(0, 3))
        tk.Button(btns_sub2, text="Open Saved Folder", command=self.open_good_folder).pack(side="left", fill="x", expand=True, padx=(3, 0))

        self.app_label = tk.Label(test_box, text="", font=("Segoe UI", 8), fg="#444444", wraplength=385, justify="left")
        self.app_label.pack(anchor="w", pady=(2, 0))

        ans_box = tk.LabelFrame(right, text="Step 2: Answer (YES saves folder on Desktop)", padx=10, pady=8, font=("Segoe UI", 9, "bold"))
        ans_box.pack(fill="x", pady=(0, 6))

        ans_row = tk.Frame(ans_box)
        ans_row.pack(fill="x")
        tk.Button(ans_row, text="YES (Good)", bg="#1f8a3c", fg="white", font=("Segoe UI", 10, "bold"), pady=5, command=lambda: self.mark_current("YES")).pack(side="left", fill="x", expand=True, padx=(0, 4))
        tk.Button(ans_row, text="NO", bg="#b82525", fg="white", font=("Segoe UI", 10, "bold"), pady=5, command=lambda: self.mark_current("NO")).pack(side="left", fill="x", expand=True, padx=4)
        tk.Button(ans_row, text="SKIP", bg="#666666", fg="white", font=("Segoe UI", 10), pady=5, command=lambda: self.mark_current("SKIP")).pack(side="left", fill="x", expand=True, padx=(4, 0))

        tk.Button(ans_box, text="Jump to Next Left (Pending)", command=self.jump_next_pending).pack(fill="x", pady=(6, 0))

        tk.Label(right, text="Note (auto-marks which Java was used):", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.note_text = tk.Text(right, height=5, font=("Segoe UI", 9), wrap="word")
        self.note_text.pack(fill="both", expand=True, pady=(2, 4))

        self.status_bar = tk.Label(self.root, text=f"Ready ({APP_VERSION}).", bd=1, relief="sunken", anchor="w", padx=8)
        self.status_bar.pack(side="bottom", fill="x")

        self.refresh_main_jars(auto_select_if_missing=True)
        self.update_mod_labels()
        self.update_ram_button_labels()

        first_idx = self.find_next_pending(-1)
        if first_idx is None:
            first_idx = 0
        self.refresh_list(select_item_idx=first_idx, save_first=False)

    # ---------------- LABELS & PICKERS ----------------
    def refresh_main_jars(self, auto_select_if_missing: bool = False):
        if not self.in_main_screen:
            return
        jars = find_root_mod_jars(TEST_MODS_DIR)
        names = [p.name for p in jars]
        self.root_jar_combo["values"] = names
        if jars:
            cur_name = Path(self.default_mod_jar).name if self.default_mod_jar else ""
            if self.default_mod_jar and Path(self.default_mod_jar).parent == TEST_MODS_DIR and cur_name in names:
                self.root_jar_combo.set(cur_name)
            elif auto_select_if_missing:
                self.default_mod_jar = str(jars[0])
                self.root_jar_combo.current(0)
                self.save_session()
            else:
                self.root_jar_combo.set("")
            self.status_bar.config(text=f"Found {len(jars)} .jar file(s) in test_mods.")
        else:
            self.root_jar_combo.set("")
            self.status_bar.config(text="No .jar found right inside C:\\Users\\louis\\Desktop\\test_mods yet.")
        self.update_mod_labels()
        if self.selected_item_idx is not None:
            self.update_override_label(self.items[self.selected_item_idx])

    def on_main_jar_combo_pick(self, event=None):
        chosen_name = self.root_jar_combo.get().strip()
        if not chosen_name:
            return
        self.default_mod_jar = str(TEST_MODS_DIR / chosen_name)
        self.update_mod_labels()
        self.save_current_fields()
        self.save_session()
        if self.selected_item_idx is not None:
            self.update_override_label(self.items[self.selected_item_idx])
        self.status_bar.config(text=f"Selected mod .jar: {chosen_name}")

    def update_mod_labels(self):
        if not self.in_main_screen or not hasattr(self, "default_jar_label"):
            return
        self.default_jar_label.config(text=self.default_mod_jar or "(not picked)")

    def update_override_label(self, item: dict):
        if not self.in_main_screen or not hasattr(self, "override_label"):
            return
        if self.default_mod_jar:
            self.override_label.config(text=f"Using .jar: {Path(self.default_mod_jar).name}")
        else:
            self.override_label.config(text="Using .jar: none picked")

    def update_app_label(self):
        if not self.in_main_screen or not hasattr(self, "app_label"):
            return
        if self.selected_item_idx is not None:
            kind, sname = self.item_runner_info(self.items[self.selected_item_idx])
            if kind in ("old_launch", "old_setup"):
                self.app_label.config(text=f"Run target: auto-run {sname} (old Forge script)")
                return
            if kind == "none":
                self.app_label.config(text="Run target: check zip files for runnable script")
                return
        self.app_label.config(text=f"Run target: gradlew.bat runClient (Game {self.get_ram_gb()} GB)")

    def good_folder_name(self, item: dict, version_override: str = None) -> str:
        ver = (version_override if version_override is not None else item.get("version", "")).strip() or "unknown"
        return clean_name(f"{self.mod_name}-{item['loader']}-{ver}")

    def good_folder_path(self, item: dict) -> Path:
        return DESKTOP_DIR / self.good_folder_name(item)

    def update_folder_preview(self):
        if not self.in_main_screen or self.selected_item_idx is None:
            return
        item = self.items[self.selected_item_idx]
        folder_name = self.good_folder_name(item, self.version_var.get())
        self.folder_preview_label.config(text=f"If YES, saves ORIGINAL jar to: Desktop\\{folder_name}")

    def pick_default_jar(self):
        chosen = filedialog.askopenfilename(title="Pick your mod .jar file", initialdir=str(TEST_MODS_DIR), filetypes=[("Mod jar files", "*.jar"), ("All files", "*.*")])
        if chosen:
            self.default_mod_jar = chosen
            self.refresh_main_jars(auto_select_if_missing=False)
            self.save_current_fields()
            self.save_session()

    def clear_default_jar(self):
        self.default_mod_jar = ""
        self.root_jar_combo.set("")
        self.update_mod_labels()
        self.save_session()
        if self.selected_item_idx is not None:
            self.update_override_label(self.items[self.selected_item_idx])

    # ---------------- SAVE / LOAD ----------------
    def save_current_fields(self):
        if not self.in_main_screen or self.selected_item_idx is None:
            return
        if 0 <= self.selected_item_idx < len(self.items):
            item = self.items[self.selected_item_idx]
            item["note"] = self.note_text.get("1.0", tk.END).strip()
            ver = self.version_var.get().strip()
            item["version"] = ver or "unknown"

    def save_session(self):
        if not self.session_file:
            return
        ram_gb = self.get_ram_gb()
        data = {
            "mod_name": self.mod_name,
            "updated_at": now_text(),
            "default_mod_jar": self.default_mod_jar,
            "test_mode": "jar",
            "remap_forge_jar": bool(self.remap_var.get()),
            "ram_gb": ram_gb,
            "gradle_ram_gb": DEFAULT_GRADLE_RAM_GB,
            "custom_javas": self.custom_javas,
            "items": self.items,
        }
        self.session_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if self.live_checklist_file:
            txt = build_checklist_text(
                self.mod_name,
                self.items,
                self.default_mod_jar,
                ram_gb,
            )
            self.live_checklist_file.write_text(txt, encoding="utf-8", newline="")
        self.update_app_label()

    def manual_save(self):
        self.save_current_fields()
        self.save_session()
        self.status_bar.config(text=f"Saved at {now_text()}")

    def switch_mod(self):
        self.save_current_fields()
        self.save_session()
        self.show_start_screen()

    def open_notepad(self):
        self.save_current_fields()
        self.save_session()
        if self.live_checklist_file and self.live_checklist_file.exists():
            subprocess.Popen(["notepad.exe", str(self.live_checklist_file)])

    # ---------------- LIST & DISPLAY ----------------
    def update_progress_label(self):
        total = len(self.items)
        yes_c = sum(1 for i in self.items if i["status"] == "YES")
        no_c = sum(1 for i in self.items if i["status"] == "NO")
        skip_c = sum(1 for i in self.items if i["status"] == "SKIP")
        left_c = sum(1 for i in self.items if i["status"] == "PENDING")
        self.progress_label.config(text=f"Total: {total} | YES: {yes_c} | NO: {no_c} | SKIP: {skip_c} | Left: {left_c}")

    def refresh_list(self, select_item_idx=None, save_first=True):
        if save_first:
            self.save_current_fields()

        target = self.selected_item_idx if select_item_idx is None else select_item_idx
        flt = self.filter_var.get()

        self.listbox.delete(0, tk.END)
        self.visible_indices = []
        tag_map = {"YES": "[YES ]", "NO": "[NO  ]", "SKIP": "[SKIP]", "PENDING": "[    ]"}
        color_map = {"YES": "#146c2e", "NO": "#a61c1c", "SKIP": "#666666", "PENDING": "#111111"}

        for idx, item in enumerate(self.items):
            if flt != "All" and item["status"] != flt:
                continue
            self.visible_indices.append(idx)
            line = f"{tag_map[item['status']]} {item['loader']:<9} | {item['name']}"
            self.listbox.insert(tk.END, line)
            self.listbox.itemconfig(tk.END, fg=color_map[item["status"]])

        self.update_progress_label()

        if target in self.visible_indices:
            pos = self.visible_indices.index(target)
            self.listbox.selection_set(pos)
            self.listbox.see(pos)
            self.show_item(target)
        elif self.visible_indices:
            self.listbox.selection_set(0)
            self.listbox.see(0)
            self.show_item(self.visible_indices[0])
        else:
            self.selected_item_idx = None
            self.item_title.config(text="Nothing in this filter.")
            self.item_meta.config(text="")
            self.folder_preview_label.config(text="")
            self.override_label.config(text="")
            self.java_override_status.config(text="")
            self.status_badge.config(text="", bg="#f0f0f0")
            self.note_text.delete("1.0", tk.END)

    def on_list_select(self, event=None):
        sel = self.listbox.curselection()
        if not sel or sel[0] >= len(self.visible_indices):
            return
        new_idx = self.visible_indices[sel[0]]
        if new_idx == self.selected_item_idx:
            return
        self.save_current_fields()
        self.show_item(new_idx)

    def show_item(self, idx: int):
        self.selected_item_idx = idx
        item = self.items[idx]
        self.item_title.config(text=item["name"])
        ws = self.workspace_dir_for(item)
        saved_text = f"\nSaved folder: {item['saved_folder']}" if item.get("saved_folder") else ""
        java_text = f"\nLast Java used: {item['java_used']}" if item.get("java_used") else ""
        self.item_meta.config(text=f"Loader: {item['loader']}  |  Source: {item['rel_path']}\nWorkspace: {ws}{java_text}{saved_text}")
        self.version_var.set(item.get("version") or "unknown")

        ov = str(item.get("java_override", "")).strip()
        self.java_override_var.set(f"Java {ov}" if ov.isdigit() else "Auto")
        self.update_java_override_label()
        self.update_folder_preview()
        self.update_override_label(item)
        self.update_app_label()

        colors = {
            "YES": ("#1f8a3c", "white", "YES - GOOD"),
            "NO": ("#b82525", "white", "NO - BROKEN"),
            "SKIP": ("#666666", "white", "SKIPPED"),
            "PENDING": ("#dddddd", "#222222", "PENDING"),
        }
        bg, fg, label = colors.get(item["status"], ("#dddddd", "#222222", item["status"]))
        self.status_badge.config(text=label, bg=bg, fg=fg)

        self.note_text.delete("1.0", tk.END)
        if item.get("note"):
            self.note_text.insert("1.0", item["note"])

    # ---------------- WORKSPACE & MOD COPY ----------------
    def workspace_dir_for(self, item: dict) -> Path:
        return WORKSPACES_DIR / slug_name(self.mod_name) / item["id"]

    def source_file_for(self, item: dict) -> Path:
        return TEST_MODS_DIR / Path(item["rel_path"])

    def effective_jar_for(self, item: dict) -> str:
        return self.default_mod_jar.strip()

    def ensure_unzipped(self, item: dict) -> Path:
        src = self.source_file_for(item)
        ws = self.workspace_dir_for(item)
        if src.suffix.lower() == ".zip":
            if not ws.exists() or not any(ws.iterdir()):
                if not src.exists():
                    raise FileNotFoundError(f"Missing file:\n{src}")
                self.status_bar.config(text=f"Unzipping {item['name']}...")
                self.root.update_idletasks()
                extract_zip_safe(src, ws)
        else:
            ws.mkdir(parents=True, exist_ok=True)
        return ws

    def stamp_java_on_item(self, idx: int, java_label: str, java_home: str, java_tag: str):
        item = self.items[idx]
        item["java_used"] = java_label
        item["java_path"] = java_home
        item["note"] = add_java_to_note(item.get("note", ""), java_tag)
        self.save_session()
        if self.in_main_screen and self.selected_item_idx == idx:
            self.show_item(idx)

    def copy_jar_to_old_dirs(self, ws: Path, launch_script: Path | None, jar_str: str) -> list[str]:
        notes = []
        if not jar_str or not Path(jar_str).exists():
            return notes
        jp = Path(jar_str)
        for mods_dir in find_old_mods_dirs(ws, launch_script):
            marker = mods_dir / ".mod_tester_last_jar.txt"
            notes.extend(remove_conflicting_jars(mods_dir, marker, jp))
            mods_dir.mkdir(parents=True, exist_ok=True)
            dst = mods_dir / jp.name
            copy_file_safe(jp, dst)
            marker.write_text(dst.name, encoding="utf-8")
            notes.append(f"Copied .jar to {dst}")
        return notes

    def put_mod_and_open(self):
        if self.selected_item_idx is None:
            return
        self.save_current_fields()
        idx = self.selected_item_idx
        item = self.items[idx]
        try:
            ws = self.ensure_unzipped(item)
            gradle_proj = find_project_dir(ws)
            jar_str = self.effective_jar_for(item)

            if gradle_proj is not None:
                ram_gb = self.get_ram_gb()
                _, java_home, java_label, java_tag = self.resolve_java_for_item(item)
                notes = setup_gradle_ram_and_java(gradle_proj, ram_gb, DEFAULT_GRADLE_RAM_GB, java_home, java_label)
                self.stamp_java_on_item(idx, java_label, java_home, java_tag)
                run_mods = gradle_proj / "run" / "mods"
                marker = gradle_proj / ".mod_tester_last_jar.txt"

                if jar_str and Path(jar_str).exists():
                    jp = Path(jar_str)
                    notes.extend(remove_conflicting_jars(run_mods, marker, jp))
                    run_mods.mkdir(parents=True, exist_ok=True)
                    mc_ver = (item.get("version") or "").strip()
                    needs_remap = (
                        bool(self.remap_var.get())
                        and mc_uses_modern_srg(mc_ver)
                        and is_modern_forge_project(gradle_proj)
                        and jar_has_srg_names(jp)
                    )
                    if needs_remap:
                        exact, _ = load_srg_to_official_map(gradle_proj, mc_ver)
                        fb, _ = load_fallback_120_map(mc_ver) if mc_ver.startswith("1.20") else ({}, "")
                        merged = {**fb, **exact}
                        if not merged:
                            messagebox.showinfo(
                                "Mappings not downloaded yet",
                                f"Click 'Put Mod In & Run Test' once first so it downloads {mc_ver} mappings automatically.",
                            )
                            os.startfile(str(gradle_proj))
                            return
                        dst = run_mods / f"{jp.stem}-DEV.jar"
                        prepare_test_jar(jp, dst, merged)
                        marker.write_text(dst.name, encoding="utf-8")
                    else:
                        dst = run_mods / jp.name
                        copy_file_safe(jp, dst)
                        marker.write_text(dst.name, encoding="utf-8")
                os.startfile(str(gradle_proj))
                self.status_bar.config(text=notes[-1] if notes else f"Opened folder: {gradle_proj}")
            else:
                launch_s, _ = find_old_runners(ws)
                notes = self.copy_jar_to_old_dirs(ws, launch_s, jar_str)
                os.startfile(str(ws))
                self.status_bar.config(text=notes[-1] if notes else f"Opened folder: {ws}")
        except Exception as e:
            messagebox.showerror("Error", f"Could not put mod in:\n{e}")

    def view_last_error(self):
        if self.selected_item_idx is None:
            return
        item = self.items[self.selected_item_idx]
        ws = self.workspace_dir_for(item)
        proj = find_project_dir(ws) or ws
        err_text, log_file, logs_folder = collect_error_info(proj, started_at=None)
        ErrorViewerDialog(self.root, f"Last Error / Log - {item['name']}", err_text, log_file, logs_folder, item.get("java_used", ""))

    def open_logs_folder(self):
        if self.selected_item_idx is None:
            return
        item = self.items[self.selected_item_idx]
        ws = self.workspace_dir_for(item)
        proj = find_project_dir(ws) or ws
        folder = find_logs_folder(proj)
        if folder.exists():
            os.startfile(str(folder))
        else:
            messagebox.showinfo("No logs yet", f"Run this version once first.\nFolder not made yet:\n{folder}")

    def open_good_folder(self):
        if self.selected_item_idx is None:
            return
        item = self.items[self.selected_item_idx]
        folder = Path(item["saved_folder"]) if item.get("saved_folder") else self.good_folder_path(item)
        if folder.exists():
            os.startfile(str(folder))
        else:
            messagebox.showinfo("Not saved yet", f"That Desktop folder does not exist yet:\n{folder}\n\nClick YES to create it.")

    # ---------------- RUN TEST (GRADLE + OLD FORGE AUTO-RUN) ----------------
    def run_test(self):
        if self.test_running:
            messagebox.showinfo("Already running", "A test is already open. Close it or click Stop Test first.")
            return
        if self.selected_item_idx is None:
            return

        self.save_current_fields()
        self.save_session()
        idx = self.selected_item_idx
        item = self.items[idx]

        needed_maj = self.target_java_major_for_item(item)
        if needed_maj not in self.javas:
            self.rescan_javas()
        if needed_maj not in self.javas:
            dl_now = messagebox.askyesno(
                f"Java {needed_maj} needed",
                f"This version needs Java {needed_maj}, which is not on your PC yet.\n\n"
                f"Download Java {needed_maj} into test_mods\\java_versions now?\n"
                "(It will NOT replace your old Java or change Windows settings.)",
            )
            if dl_now:
                def after_dl(succeeded):
                    if needed_maj in self.javas:
                        self.root.after(200, self.run_test)
                self.open_java_downloader(preselect=[needed_maj], after_callback=after_dl)
                return

        if not self.effective_jar_for(item):
            root_jars = find_root_mod_jars(TEST_MODS_DIR)
            if root_jars:
                self.default_mod_jar = str(root_jars[0])
                self.refresh_main_jars(auto_select_if_missing=False)
                self.save_session()

        jar_str = self.effective_jar_for(item)
        if not jar_str:
            go = messagebox.askyesno("No mod picked", "No mod .jar is picked yet.\nRun without putting your mod in?")
            if not go:
                return

        if jar_str:
            jp = Path(jar_str)
            if not jp.exists():
                messagebox.showerror("Missing .jar", f"Mod .jar not found:\n{jp}")
                return
            if jar_uses_examplemod(jp):
                messagebox.showwarning(
                    "Mod ID warning",
                    "Your .jar uses modId 'examplemod'.\n"
                    "The Forge MDK also has 'examplemod', so Forge can crash with duplicate mod ID.",
                )

        try:
            ws = self.ensure_unzipped(item)
        except Exception as e:
            messagebox.showerror("Error unzipping", f"Could not unzip {item['name']}:\n{e}")
            return

        gradle_proj = find_project_dir(ws)
        is_gradle = gradle_proj is not None
        proj = gradle_proj if is_gradle else ws
        self.item_runner_info(item, refresh=True)

        game_ram = self.get_ram_gb()
        _, java_home, java_label, java_tag = self.resolve_java_for_item(item)
        run_env = os.environ.copy()
        run_env["PYTHONUNBUFFERED"] = "1"
        if java_home:
            run_env["JAVA_HOME"] = java_home
            run_env["PATH"] = str(Path(java_home) / "bin") + os.pathsep + run_env.get("PATH", "")

        setup_notes: list[str] = []
        if is_gradle:
            try:
                setup_notes = setup_gradle_ram_and_java(proj, game_ram, DEFAULT_GRADLE_RAM_GB, java_home, java_label)
            except Exception as e:
                messagebox.showerror("Error preparing workspace", f"Could not prepare {item['name']}:\n{e}")
                return

        self.stamp_java_on_item(idx, java_label, java_home, java_tag)

        mc_ver = (item.get("version") or "").strip()
        remap_flag = bool(self.remap_var.get())
        started_at = time.time()
        console_log_path = proj / CONSOLE_LOG_NAME

        self.stop_requested = False
        self.active_run_meta = (idx, proj, started_at, console_log_path, java_label, java_home, java_tag)
        self.test_running = True
        self.run_btn.config(state="disabled", text="Running... (auto-closes log)")
        self.status_bar.config(text=f"Running {item['name']} with {java_label}...")

        self.close_live_log_window()
        self.live_win = LiveLogWindow(
            self.root,
            f"{item['name']} ({java_label} | Game {game_ram} GB)",
            console_log_path,
            on_stop=self.stop_active_test,
        )

        def run_worker():
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            code = 1

            def emit(lf, line: str):
                lf.write(line)
                lf.flush()
                self.log_queue.put(("line", line))

            def run_streamed(lf, command: list[str], workdir: str) -> int:
                p = subprocess.Popen(
                    command,
                    cwd=workdir,
                    env=run_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=flags,
                )
                self.active_proc = p
                for out_line in p.stdout:
                    emit(lf, out_line)
                return p.wait()

            try:
                with open(console_log_path, "w", encoding="utf-8", errors="replace") as lf:
                    lf.write(f"=== Started {now_text()} | {APP_VERSION} | {item['name']} ===\n")
                    emit(lf, f"[SETUP] Auto Java picked: {java_label} (for Minecraft {mc_ver})\n")
                    for n in setup_notes:
                        emit(lf, f"[SETUP] {n}\n")

                    if is_gradle:
                        cmd = ["cmd", "/c", "gradlew.bat", "runClient", "--console=plain"]
                        run_mods = proj / "run" / "mods"
                        marker = proj / ".mod_tester_last_jar.txt"
                        alt_client = proj / "runs" / "client"
                        alt_marker = proj / ".mod_tester_last_jar_alt.txt"

                        if jar_str:
                            jp = Path(jar_str)
                            for r in remove_conflicting_jars(run_mods, marker, jp):
                                emit(lf, f"[SETUP] {r}\n")
                            if alt_client.is_dir():
                                for r in remove_conflicting_jars(alt_client / "mods", alt_marker, jp):
                                    emit(lf, f"[SETUP] {r}\n")

                            run_mods.mkdir(parents=True, exist_ok=True)
                            needs_remap = (
                                remap_flag
                                and mc_uses_modern_srg(mc_ver)
                                and is_modern_forge_project(proj)
                                and jar_has_srg_names(jp)
                            )

                            if needs_remap:
                                exact_map, exact_src = load_srg_to_official_map(proj, mc_ver)
                                if not exact_map:
                                    emit(lf, f"\n[SETUP] No {mc_ver} mapping file found yet. Running createMcpToSrg to download it...\n\n")
                                    map_code = run_streamed(lf, ["cmd", "/c", "gradlew.bat", "createMcpToSrg", "--console=plain"], str(proj))
                                    if self.stop_requested:
                                        self.log_queue.put(("done", map_code))
                                        return
                                    exact_map, exact_src = load_srg_to_official_map(proj, mc_ver)
                                    if not exact_map and map_code != 0:
                                        emit(lf, f"\n[SETUP] createMcpToSrg exited with code {map_code}.\n")

                                fb_map, fb_src = load_fallback_120_map(mc_ver) if mc_ver.startswith("1.20") else ({}, "")
                                merged_map = {**fb_map, **exact_map}

                                if not merged_map:
                                    emit(
                                        lf,
                                        f"\nERROR: No SRG mapping file was found for {mc_ver}.\n"
                                        "Check the errors above.\n",
                                    )
                                    self.log_queue.put(("done", 1))
                                    return

                                if exact_src:
                                    emit(lf, f"[SETUP] Name list: {exact_src}\n")
                                if fb_src:
                                    emit(lf, f"[SETUP] Added extra 1.20.x fallback names from: {fb_src}\n")

                                dst = run_mods / f"{jp.stem}-DEV.jar"
                                count, sample = prepare_test_jar(jp, dst, merged_map)
                                marker.write_text(dst.name, encoding="utf-8")
                                emit(lf, f"[SETUP] Fixed {count} SRG name(s) -> {dst.name} ({', '.join(sample[:6])})\n")
                                if alt_client.is_dir():
                                    alt_mods = alt_client / "mods"
                                    alt_mods.mkdir(parents=True, exist_ok=True)
                                    copy_file_safe(dst, alt_mods / dst.name)
                                    alt_marker.write_text(dst.name, encoding="utf-8")
                            else:
                                dst = run_mods / jp.name
                                copy_file_safe(jp, dst)
                                marker.write_text(jp.name, encoding="utf-8")
                                emit(lf, f"[SETUP] Copied .jar to {dst}\n")
                                if alt_client.is_dir():
                                    alt_mods = alt_client / "mods"
                                    alt_mods.mkdir(parents=True, exist_ok=True)
                                    copy_file_safe(jp, alt_mods / jp.name)
                                    alt_marker.write_text(jp.name, encoding="utf-8")

                        if self.stop_requested:
                            self.log_queue.put(("done", -1))
                            return

                        emit(lf, f"\n[RUN] Starting: {' '.join(cmd)}\n\n")
                        code = run_streamed(lf, cmd, str(proj))
                    else:
                        # Old pre-Gradle Forge zip: try running its own scripts automatically
                        emit(lf, "[SETUP] No gradlew.bat found. Checking for old Forge scripts to auto-run...\n")
                        launch_script, setup_script = find_old_runners(ws)

                        if not launch_script and not setup_script:
                            emit(lf, "[ERROR] No gradlew.bat, startclient.bat, install.cmd, install.bat, or install.py found in this zip.\n")
                            emit(lf, "[FILES] Files inside zip:\n")
                            files = list_workspace_files(ws, limit=60)
                            for relf in files:
                                emit(lf, f"  - {relf}\n")
                            if not files:
                                emit(lf, "  (folder is empty)\n")
                            self.log_queue.put(("done", 1))
                            return

                        if not launch_script and setup_script:
                            rel_setup = setup_script.relative_to(ws).as_posix()
                            if setup_script.suffix.lower() == ".py":
                                py_exe = find_python_for_old_script(ws)
                                setup_cmd = [py_exe, str(setup_script)]
                            else:
                                setup_cmd = ["cmd", "/c", setup_script.name]
                            emit(lf, f"[SETUP] Auto-running old setup script: {rel_setup}\n")
                            emit(lf, f"[RUN] Command: {' '.join(setup_cmd)}\n\n")
                            setup_code = run_streamed(lf, setup_cmd, str(setup_script.parent))
                            if self.stop_requested:
                                self.log_queue.put(("done", setup_code))
                                return
                            code = setup_code
                            launch_script, _ = find_old_runners(ws)
                            if not launch_script:
                                emit(lf, f"\n[SETUP] Setup ended (exit code {setup_code}) and did not create startclient.bat / run.bat.\n")
                                emit(lf, "[SETUP] Check the messages above to see what the old script needed.\n")
                                self.log_queue.put(("done", code if code != 0 else 1))
                                return

                        if self.stop_requested:
                            self.log_queue.put(("done", -1))
                            return

                        if jar_str:
                            for msg in self.copy_jar_to_old_dirs(ws, launch_script, jar_str):
                                emit(lf, f"[SETUP] {msg}\n")

                        rel_launch = launch_script.relative_to(ws).as_posix()
                        launch_cmd = ["cmd", "/c", launch_script.name]
                        emit(lf, f"\n[RUN] Starting old client script: {rel_launch}\n\n")
                        code = run_streamed(lf, launch_cmd, str(launch_script.parent))
            except Exception as e:
                self.log_queue.put(("line", f"\n[ERROR] {e}\n"))
                try:
                    with open(console_log_path, "a", encoding="utf-8", errors="replace") as lf:
                        lf.write(f"\n[ERROR] {e}\n")
                except Exception:
                    pass
                code = 1

            self.log_queue.put(("done", code))

        threading.Thread(target=run_worker, daemon=True).start()
        self.root.after(100, self.poll_log_queue)

    def stop_active_test(self):
        self.stop_requested = True
        kill_process_tree(self.active_proc)

    def poll_log_queue(self):
        done_code = None
        processed = 0
        while processed < 80:
            try:
                kind, payload = self.log_queue.get_nowait()
            except queue.Empty:
                break
            processed += 1
            if kind == "line":
                if self.live_win and self.live_win.winfo_exists():
                    self.live_win.append_line(payload)
            elif kind == "done":
                done_code = payload

        if done_code is not None:
            self.on_test_closed(done_code)
            return
        if self.test_running:
            self.root.after(100, self.poll_log_queue)

    def on_test_closed(self, return_code: int):
        if not self.root.winfo_exists():
            return
        meta = self.active_run_meta
        self.active_run_meta = None
        self.active_proc = None
        self.test_running = False
        self.run_btn.config(state="normal")
        self.update_ram_button_labels()

        # Automatically close the Live Test Log window when finished
        self.close_live_log_window()

        if not meta:
            return
        idx, proj, started_at, _, java_label, java_home, java_tag = meta
        self.stamp_java_on_item(idx, java_label, java_home, java_tag)

        item = self.items[idx]
        err_text, log_file, logs_folder = collect_error_info(proj, started_at=started_at)
        self.status_bar.config(text=f"Test closed (code {return_code}). Java used: {java_label}.")

        dialog = AskResultDialog(self.root, item, self.good_folder_name(item), return_code, err_text, log_file, logs_folder, java_label)
        if dialog.result is None:
            return
        self.apply_result(idx, dialog.result[0], dialog.result[1])

    # ---------------- SAVE GOOD FOLDER & RESULTS ----------------
    def save_good_folder(self, idx: int) -> Path:
        item = self.items[idx]
        good_dir = self.good_folder_path(item)
        good_dir.mkdir(parents=True, exist_ok=True)

        jar_str = self.effective_jar_for(item)
        if jar_str:
            jar_path = Path(jar_str)
            if jar_path.exists():
                copy_file_safe(jar_path, good_dir / jar_path.name)

        ws = self.workspace_dir_for(item)
        proj = find_project_dir(ws)
        if proj:
            libs = proj / "build" / "libs"
            if libs.exists():
                for jar in libs.glob("*.jar"):
                    copy_file_safe(jar, good_dir / jar.name)

        mdk_src = self.source_file_for(item)
        if mdk_src.exists():
            copy_file_safe(mdk_src, good_dir / mdk_src.name)

        info_lines = [
            f"Mod: {self.mod_name}",
            f"Loader: {item['loader']}",
            f"Version: {item.get('version') or 'unknown'}",
            f"MDK File: {item['name']}",
            f"Java used: {item.get('java_used') or '(not recorded)'}",
            f"Java folder: {item.get('java_path') or '(default)'}",
            "Result: YES (GOOD)",
            f"Tested: {item.get('tested_at') or now_text()}",
            f"Note: {item.get('note', '').strip() or '(none)'}",
            "",
        ]
        (good_dir / "RESULT.txt").write_text("\r\n".join(info_lines), encoding="utf-8", newline="")
        item["saved_folder"] = str(good_dir)
        return good_dir

    def mark_current(self, status: str):
        if self.selected_item_idx is None:
            return
        self.save_current_fields()
        idx = self.selected_item_idx
        self.apply_result(idx, status, self.items[idx].get("note", ""))

    def apply_result(self, idx: int, status: str, note: str):
        was_pending = self.items[idx]["status"] == "PENDING"
        self.items[idx]["status"] = status
        self.items[idx]["note"] = note
        self.items[idx]["tested_at"] = now_text()

        saved_msg = ""
        if status == "YES":
            try:
                good_dir = self.save_good_folder(idx)
                saved_msg = f" Saved folder: {good_dir.name}."
            except Exception as e:
                messagebox.showerror("Could not save good folder", f"Marked YES, but saving folder failed:\n{e}")

        self.save_session()

        left = sum(1 for i in self.items if i["status"] == "PENDING")
        if left == 0 and was_pending:
            self.refresh_list(select_item_idx=idx, save_first=False)
            self.export_to_desktop(auto=True)
            return

        next_idx = self.find_next_pending(idx)
        if next_idx is not None:
            if self.filter_var.get() not in ("All", "PENDING"):
                self.filter_var.set("All")
            self.refresh_list(select_item_idx=next_idx, save_first=False)
            self.status_bar.config(text=f"Saved {status}.{saved_msg} Next: {self.items[next_idx]['name']}")
        else:
            self.refresh_list(select_item_idx=idx, save_first=False)
            self.status_bar.config(text=f"Saved {status}.{saved_msg} No pending versions left.")

    def find_next_pending(self, start_idx: int):
        n = len(self.items)
        for offset in range(1, n + 1):
            i = (start_idx + offset) % n
            if self.items[i]["status"] == "PENDING":
                return i
        return None

    def jump_next_pending(self):
        start = -1 if self.selected_item_idx is None else self.selected_item_idx
        nxt = self.find_next_pending(start)
        if nxt is None:
            messagebox.showinfo("All done", "No pending versions left!")
            return
        if self.filter_var.get() not in ("All", "PENDING"):
            self.filter_var.set("All")
        self.refresh_list(select_item_idx=nxt)

    def export_to_desktop(self, auto: bool = False):
        self.save_current_fields()
        self.save_session()

        out_dir = DESKTOP_DIR / clean_name(self.mod_name)
        out_dir.mkdir(parents=True, exist_ok=True)
        checklist_path = out_dir / "CHECKLIST.txt"
        checklist_path.write_text(
            build_checklist_text(
                self.mod_name,
                self.items,
                self.default_mod_jar,
                self.get_ram_gb(),
            ),
            encoding="utf-8",
            newline="",
        )
        (out_dir / "session_backup.json").write_text(self.session_file.read_text(encoding="utf-8"), encoding="utf-8")

        status_folder_map = {"YES": "PASSED", "NO": "FAILED", "SKIP": "SKIPPED", "PENDING": "PENDING"}
        missing = []
        built_dir = out_dir / "BUILT_JARS"

        for item in self.items:
            src = self.source_file_for(item)
            dest_dir = out_dir / status_folder_map.get(item["status"], "PENDING") / item["loader"]
            dest_dir.mkdir(parents=True, exist_ok=True)
            if src.exists():
                copy_file_safe(src, dest_dir / src.name)
            else:
                missing.append(item["rel_path"])

            ws = self.workspace_dir_for(item)
            proj = find_project_dir(ws)
            if proj:
                libs = proj / "build" / "libs"
                if libs.exists():
                    for jar in libs.glob("*.jar"):
                        built_dir.mkdir(parents=True, exist_ok=True)
                        copy_file_safe(jar, built_dir / f"{item['id']}__{jar.name}")

        yes_folders = sum(1 for i in self.items if i["status"] == "YES")
        msg = (
            f"All versions and CHECKLIST.txt were saved to:\n{out_dir}\n\n"
            f"You also have {yes_folders} individual good folder(s) on your Desktop."
        )
        if missing:
            msg += f"\n\nNote: {len(missing)} missing file(s) could not be copied."
        messagebox.showinfo("All Done!" if auto else "Exported", msg)
        os.startfile(str(out_dir))
        subprocess.Popen(["notepad.exe", str(checklist_path)])

    def on_close(self):
        if self.test_running and self.active_proc:
            if messagebox.askyesno("Test still running", "A test is still running. Stop it and exit?"):
                self.stop_active_test()
            else:
                return
        self.close_live_log_window()
        self.save_current_fields()
        self.save_session()
        self.root.destroy()


def main():
    root = tk.Tk()
    ModTesterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()