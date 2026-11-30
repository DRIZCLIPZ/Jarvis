"""
Extra powers for Jarvis: clipboard, screen vision, safe maths, media keys,
volume, PC health, notes and code files.
"""

import ast
import base64
import io
import operator
import os
import platform
import re
import subprocess

IS_WINDOWS = platform.system() == "Windows"
HOME = os.path.expanduser("~")


def documents_dir():
    for p in (os.path.join(HOME, "Documents"), os.path.join(HOME, "OneDrive", "Documents")):
        if os.path.isdir(p):
            return p
    return HOME


PROJECTS_DIR = os.path.join(documents_dir(), "Jarvis Projects")
NOTES_DIR = os.path.join(documents_dir(), "Jarvis Notes")


# ---------------------------------------------------------------- clipboard
def get_clipboard():
    if IS_WINDOWS:
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            return ""
    return ""


def set_clipboard(text):
    if IS_WINDOWS:
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            return False
    return False


# ---------------------------------------------------------------- screen
def screenshot_jpeg_b64(max_width=1400):
    """Grab the screen, shrink it, return base64 JPEG (for the AI to look at)."""
    from PIL import ImageGrab
    img = ImageGrab.grab(all_screens=False).convert("RGB")
    if img.width > max_width:
        img = img.resize((max_width, int(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- safe maths
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}


def safe_eval(expr):
    """Maths only, never runs code. '2 + 3 * 4' -> 14"""
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("too big")
            return _OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        raise ValueError("not maths")
    return ev(ast.parse(expr, mode="eval"))


WORD_MATH = [
    (r"\bdivided by\b", "/"), (r"\bover\b", "/"), (r"\btimes\b", "*"), (r"\bmultiplied by\b", "*"),
    (r"(?<=\d)\s*x\s*(?=\d)", "*"), (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\bto the power of\b", "**"),
    (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"), (r"\bmod\b", "%"), (r"\bpercent of\b", "/100*"),
]


def spoken_math(text):
    """'what's 25 times 4' -> 100, or None if it isn't a maths question."""
    t = text.lower()
    t = re.sub(r"^(what's|whats|what is|calculate|compute|work out|how much is|solve)\s+", "", t)
    t = t.replace(",", "").rstrip("?. ")
    for pat, rep in WORD_MATH:
        t = re.sub(pat, rep, t)
    if not re.fullmatch(r"[\d\s.+\-*/%()]+", t) or not re.search(r"\d\s*[-+*/%]", t):
        return None
    try:
        v = safe_eval(t)
    except Exception:
        return None
    if isinstance(v, float):
        v = round(v, 4)
        if v.is_integer():
            v = int(v)
    return v


# ---------------------------------------------------------------- media + volume
VK = {"volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD, "play_pause": 0xB3,
      "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


def media_key(action, times=1):
    if not IS_WINDOWS or action not in VK:
        return False
    import ctypes
    user32 = ctypes.windll.user32
    for _ in range(max(1, min(int(times), 50))):
        user32.keybd_event(VK[action], 0, 0, 0)
        user32.keybd_event(VK[action], 0, 2, 0)
    return True


def lock_pc():
    if not IS_WINDOWS:
        return False
    import ctypes
    return bool(ctypes.windll.user32.LockWorkStation())


# ---------------------------------------------------------------- PC health
def system_status():
    try:
        import psutil
    except Exception:
        return "I need the psutil library to check the PC."
    parts = [f"CPU at {psutil.cpu_percent(interval=0.5):.0f} percent",
             f"memory at {psutil.virtual_memory().percent:.0f} percent"]
    try:
        disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        parts.append(f"{disk.free / 1e9:.0f} gigabytes free on the main drive")
    except Exception:
        pass
    b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if b:
        parts.append(f"battery at {b.percent:.0f} percent" + (", charging" if b.power_plugged else ""))
    return "PC status: " + ", ".join(parts) + "."


# ---------------------------------------------------------------- files
def safe_filename(name, default_ext=".txt"):
    name = os.path.basename(name.strip().replace("\\", "/"))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .") or "untitled"
    if "." not in name:
        name += default_ext
    return name[:80]


def save_text(folder, filename, text, default_ext=".txt"):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, safe_filename(filename, default_ext))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def open_in_editor(path, finder=None):
    """VS Code if installed, otherwise Notepad."""
    if not IS_WINDOWS:
        return False
    if finder:
        found = finder.find("visual studio code")
        if found:
            try:
                subprocess.Popen(["code", path], shell=True, creationflags=0x08000000)
                return True
            except Exception:
                pass
    try:
        subprocess.Popen(["notepad.exe", path])
        return True
    except Exception:
        return False


def reveal(path):
    if IS_WINDOWS:
        try:
            subprocess.Popen(["explorer", "/select,", path])
        except Exception:
            pass


LANG_EXT = {"lua": ".lua", "luau": ".lua", "python": ".py", "py": ".py", "javascript": ".js",
            "js": ".js", "html": ".html", "css": ".css", "json": ".json", "c#": ".cs",
            "csharp": ".cs", "java": ".java", "c++": ".cpp", "cpp": ".cpp", "text": ".txt"}
