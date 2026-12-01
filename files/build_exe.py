"""Builds Jarvis.exe with PyInstaller. Used by SETUP JARVIS.bat on your PC and by the GitHub
update robot, so both always build Jarvis exactly the same way.
    python build_exe.py <output folder> <work folder>"""
import os
import sys

import PyInstaller.__main__

HERE = os.path.dirname(os.path.abspath(__file__))
dist = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "dist")
work = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.join(HERE, "build")
sep = ";" if os.name == "nt" else ":"

args = ["--noconfirm", "--onefile", "--windowed", "--log-level", "ERROR", "--name", "Jarvis",
        "--icon", os.path.join(HERE, "jarvis.ico"),
        "--add-data", os.path.join(HERE, "jarvis.ico") + sep + ".",
        "--add-data", os.path.join(HERE, "jarvis_local_video.py") + sep + ".",
        "--add-data", os.path.join(HERE, "VERSION") + sep + ".",
        "--add-data", os.path.join(HERE, "selftest.mp3") + sep + ".",
        "--paths", HERE,
        "--distpath", dist, "--workpath", work, "--specpath", work]
for mod in ["_cffi_backend", "cffi", "pyttsx3.drivers", "pyttsx3.drivers.sapi5", "win32com.client", "PIL.ImageTk", "miniaudio", "psutil",
            "win32clipboard", "win32gui", "win32process"]:
    args += ["--hidden-import", mod]
for pkg in ["anthropic", "edge_tts", "fal_client", "qrcode"]:
    args += ["--collect-submodules", pkg]
args += ["--collect-all", "imageio_ffmpeg", "--collect-all", "miniaudio", "--collect-binaries", "cffi",
         os.path.join(HERE, "jarvis_app.py")]

PyInstaller.__main__.run(args)
