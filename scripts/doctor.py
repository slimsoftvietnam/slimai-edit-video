"""Check that this machine can run the pipeline: python doctor.py"""
import importlib
import os
import shutil
import subprocess
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = True


def check(name, passed, detail=""):
    global ok
    ok &= bool(passed)
    print(f"{'OK  ' if passed else 'FAIL'} {name}{': ' + detail if detail else ''}")


check("ffmpeg", shutil.which("ffmpeg"))
check("ffprobe", shutil.which("ffprobe"))
if shutil.which("ffmpeg"):
    f = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    for flt in ("zscale", "lut3d", "atadenoise", "loudnorm", "ebur128", "afftdn"):
        check(f"ffmpeg filter {flt}", f" {flt} " in f)
    e = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    check("ffmpeg encoder libx264", "libx264" in e)
for mod, hint in (("numpy", ""), ("scipy", ""), ("cv2", "pip install opencv-python"), ("numba", ""), ("torch", ""),
                  ("whisper", "pip install openai-whisper"), ("skia", "pip install skia-python==87.9"),
                  ("PIL", "pip install pillow")):
    try:
        m = importlib.import_module(mod)
        check(mod, True, getattr(m, "__version__", ""))
    except Exception as ex:
        check(mod, False, f"{ex} {hint}")
try:
    import skia
    if not skia.__version__.startswith("87."):
        print(f"WARN skia-python {skia.__version__}: 144.x was ~100x slower on this PC, pin 87.9")
except Exception:
    pass
check("fonts", os.path.exists(os.path.join(SKILL_DIR, "assets", "fonts", "BeVietnamPro-Black.ttf")))
check("matting model", os.path.exists(os.path.join(SKILL_DIR, "assets", "rvm", "rvm_mobilenetv3_fp32.torchscript")))


def free_memory_gb():
    try:
        if os.name == "nt":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                              "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                              "ullAvailExtendedVirtual")]
            m = MemoryStatus()
            m.dwLength = ctypes.sizeof(m)
            return m.ullAvailPhys / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2 ** 30
    except (OSError, ValueError, AttributeError):
        return None


# not failures, but the two things that stopped long jobs on a 16 GB laptop: Whisper's paging grew the page file by
# 12 GB and filled the drive, and renders died with "Insufficient memory" (references/gotchas.md, Machine)
mem = free_memory_gb()
if mem is not None:
    print(f"{'OK  ' if mem >= 3 else 'WARN'} free memory {mem:.1f} GB"
          + ("" if mem >= 3 else ": close browser tabs and other heavy apps, run one heavy job at a time"))
for d in sorted({os.path.splitdrive(os.getcwd())[0] or "/", os.path.splitdrive(sys.executable)[0] or "/"}):
    try:
        free = shutil.disk_usage(d + os.sep).free / 2 ** 30
    except OSError:
        continue
    print(f"{'OK  ' if free >= 20 else 'WARN'} free disk on {d} {free:.0f} GB"
          + ("" if free >= 20 else ": a 9 min master is about 5 GB, and Whisper's paging can grow the page file by "
             "10 GB or more"))
print("ready" if ok else "fix the FAIL lines first")
sys.exit(0 if ok else 1)
