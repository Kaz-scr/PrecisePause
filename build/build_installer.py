"""
Builds dist/PrecisePause-Setup.bat (and a .zip of it) from the files in this
repository: they are zipped, base64-encoded and placed inside the installer
template, which unpacks them on the user's PC.

    python build/build_installer.py
"""
import base64
import io
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, "build", "setup_template.ps1")
DIST = os.path.join(ROOT, "dist")

FILES = [
    "Precise Pause (show errors).bat", "README.md", "LICENSE", "Uninstall Precise Pause.bat",
    "area_picker.py", "backpack.py", "debuglog.py", "default_icon.png", "detector.py",
    "dock.py", "platform_io.py", "precise_pause.py", "requirements.txt",
    "revolution_buttons.py", "simple_detector.py",
]


def main() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            p = os.path.join(ROOT, f)
            if os.path.exists(p):
                z.write(p, f)
            else:
                print("missing (skipped):", f)
    b64 = base64.b64encode(buf.getvalue()).decode()
    payload = "\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))
    with open(TEMPLATE, encoding="utf-8") as fh:
        text = fh.read().replace("__PAYLOAD__", payload)
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")      # Windows line endings
    os.makedirs(DIST, exist_ok=True)
    bat = os.path.join(DIST, "PrecisePause-Setup.bat")
    with open(bat, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    with zipfile.ZipFile(os.path.join(DIST, "PrecisePause-Setup.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(bat, "PrecisePause-Setup.bat")
    print("built", bat)


if __name__ == "__main__":
    main()
