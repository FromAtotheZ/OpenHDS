#!/usr/bin/env python3
"""Builds the desktop app as a Windows program that runs without Python (PyInstaller, one folder).

    python desktop/tools/build_exe.py                 build  <out>/dist/OpenHDS-Desktop/OpenHDS-Desktop.exe
    python desktop/tools/build_exe.py --full          ... and keep the parts of Qt the app does not use
    python desktop/tools/build_exe.py --shortcut      no build: shortcuts to the built program on the
                                                      Desktop and in the Start menu
    python desktop/tools/build_exe.py --shortcut --to DIR     ... into DIR instead (to try it out)

<out> is the folder `exe_build` beside the repository unless --out names another; nothing is written
into the repository. Run it with a Python that has the app's requirements and PyInstaller:

    python -m venv ../exe_build/venv
    ../exe_build/venv/Scripts/python -m pip install -r desktop/requirements.txt pyinstaller

What the built program does differently from `python -m scopeapp` (all of it in the small start-up
script this file writes into <out>/work, none of it in the app):

  - It has no console window. What the app prints, and any error that stops it, goes to
    logs/OpenHDS-Desktop-start.log beside the exe; an error at start-up also shows a message box
    naming that file.
  - The folders the app writes (logs, sessions, meterlogs) are beside the exe, not inside
    _internal. If the exe's folder cannot be written to, they are in
    %LOCALAPPDATA%/OpenHDS-Desktop instead.
  - `OpenHDS-Desktop.exe --selfcheck` opens no window and no USB: it writes to the start log
    which of the bundled files it finds (recordings, icon, Qt plugins, the libusb DLL) and ends
    with exit code 0 when nothing is missing.
  - With the environment variable OPENHDS_SHOT=FILE.png it saves a picture of its window after
    OPENHDS_SHOT_AFTER seconds (8 if not given), and closes after that if OPENHDS_SHOT_QUIT is set.

Every file inside the three packages that is not Python (scopeapp/simdata/*.bin, scopeapp/icon.ico,
scopeapp/gen_shapes.npz where it exists) is bundled at the same place inside the program, which is
where the app looks for it.
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.dirname(HERE)
REPO = os.path.dirname(DESKTOP)
DEFAULT_OUT = os.path.join(os.path.dirname(REPO), "exe_build")
NAME = "OpenHDS-Desktop"
PACKAGES = ("scopeapp", "scopelink", "scopedecode")
ICON = os.path.join(DESKTOP, "scopeapp", "icon.ico")
SHORTCUT_NAME = "OpenHDS Desktop (standalone)"
USER_FOLDERS = ("logs", "sessions", "meterlogs")        # what the built program writes beside its exe

# Python modules the app never imports; leaving them out also leaves out their Qt libraries
EXCLUDE_MODULES = (
    "tkinter",
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDBus", "PySide6.QtHelp",
    "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtConcurrent", "PySide6.QtXml",
    # not on this list: PySide6.QtOpenGL and QtOpenGLWidgets (8.5 MB), which pyqtgraph imports at its
    # start whether or not anything is drawn with OpenGL, and QtSvg, which draws the app's icons
    "pyqtgraph.opengl", "pyqtgraph.examples", "pyqtgraph.jupyter", "pyqtgraph.canvas", "pyqtgraph.flowchart",
    "OpenGL", "matplotlib", "scipy", "IPython", "PIL", "h5py", "cupy", "numba",
)
# files of Qt that are bundled all the same and that the app does not need (paths inside _internal,
# with * allowed); taken out after the build unless --full is given
PRUNE = (
    "PySide6/translations",                 # Qt's own texts in other languages: the app has none
    "PySide6/opengl32sw.dll",               # software OpenGL: the app draws without OpenGL
    "PySide6/Qt6Pdf.dll", "PySide6/Qt6Quick.dll", "PySide6/Qt6Qml.dll", "PySide6/Qt6QmlModels.dll",
    "PySide6/Qt6QmlMeta.dll", "PySide6/Qt6QmlWorkerScript.dll", "PySide6/Qt6VirtualKeyboard.dll",
    "PySide6/Qt6Network.dll",
    "PySide6/plugins/platforminputcontexts", "PySide6/plugins/networkinformation", "PySide6/plugins/tls",
    "PySide6/plugins/generic", "PySide6/plugins/platforms/qminimal.dll", "PySide6/plugins/platforms/qdirect2d.dll",
    "PySide6/plugins/imageformats/qpdf.dll", "PySide6/plugins/imageformats/qtiff.dll",
    "PySide6/plugins/imageformats/qwebp.dll", "PySide6/plugins/imageformats/qicns.dll",
    "PySide6/plugins/imageformats/qtga.dll", "PySide6/plugins/imageformats/qwbmp.dll",
)
# taken out of every build: PyInstaller's hook for pyusb copies whatever libusb-win32 DLL the building
# PC has in its system folder; the app only ever loads libusb_package's own libusb-1.0.dll
PRUNE_ALWAYS = ("libusb0.dll",)

LAUNCHER = r'''"""Start-up script of the built program (written by desktop/tools/build_exe.py)."""
import datetime
import faulthandler
import os
import sys
import traceback

NAME = "OpenHDS-Desktop"


def _data_root():
    """The folder the program writes into: the exe's own, or one under %LOCALAPPDATA% when that is read-only."""
    base = os.path.dirname(os.path.abspath(sys.executable))
    for root in (base, os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), NAME)):
        try:
            os.makedirs(os.path.join(root, "logs"), exist_ok=True)
            probe = os.path.join(root, "logs", ".write-test")
            with open(probe, "w"):
                pass
            os.remove(probe)
            return root
        except OSError:
            continue
    return base


def _open_log(root):
    path = os.path.join(root, "logs", NAME + "-start.log")
    try:
        if os.path.getsize(path) > 1_000_000:           # it is appended to at every start
            os.replace(path, path + ".old")
    except OSError:
        pass
    try:
        log = open(path, "a", buffering=1, encoding="utf-8", errors="replace")
    except OSError:
        return None, path
    log.write(f"--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S} start {sys.argv[1:]}\n")
    if sys.stdout is None:                              # a program without a console has neither
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log
    try:
        faulthandler.enable(log)
    except (OSError, ValueError, RuntimeError):
        pass
    return log, path


def _own_folders(root, log):
    """Point the folders the app writes at `root` (run from source they are beside the packages)."""
    logs = os.path.join(root, "logs")
    try:
        import scopelink.link
        from scopeapp import links, meterlog, session

        def default_log_path():
            return os.path.join(logs, f"scopelink-{datetime.date.today():%Y%m%d}.log")

        for module, name, value in ((links, "LOG_DIR", logs),
                                    (meterlog, "DEFAULT_DIR", os.path.join(root, "meterlogs")),
                                    (session, "DEFAULT_DIR", os.path.join(root, "sessions")),
                                    (scopelink.link, "default_log_path", default_log_path),
                                    (links, "default_log_path", default_log_path)):
            if hasattr(module, name):
                setattr(module, name, value)
            elif log:
                log.write(f"note: {module.__name__}.{name} is not there any more; that folder stays inside _internal\n")
    except Exception:
        if log:
            log.write("note: the app's folders could not be moved beside the exe:\n" + traceback.format_exc())


def _selfcheck(log):
    """Which bundled files are there. Opens no window and no USB device. Returns the exit code."""
    import glob
    missing = []

    def say(ok, text):
        if not ok:
            missing.append(text)
        line = ("ok       " if ok else "MISSING  ") + text
        if log:
            log.write(line + "\n")

    import scopeapp
    import PySide6
    import libusb_package
    package = os.path.dirname(os.path.abspath(scopeapp.__file__))
    recordings = glob.glob(os.path.join(package, "simdata", "*.bin"))
    say(bool(recordings), f"simulator recordings: {len(recordings)} in {os.path.join(package, 'simdata')}")
    say(os.path.isfile(os.path.join(package, "icon.ico")), "scopeapp/icon.ico")
    shapes = os.path.isfile(os.path.join(package, "gen_shapes.npz"))
    if log:
        log.write(("ok       " if shapes else "absent   ") + "scopeapp/gen_shapes.npz (optional: the app draws those shapes "
                  "only when the file is there)\n")
    qt = os.path.dirname(os.path.abspath(PySide6.__file__))
    for plugin in ("platforms/qwindows.dll", "imageformats/qico.dll", "styles/qmodernwindowsstyle.dll"):
        found = os.path.isfile(os.path.join(qt, "plugins", *plugin.split("/")))
        if plugin.startswith("styles"):                 # the app uses Fusion, which is built into Qt
            if log:
                log.write(("ok       " if found else "absent   ") + "Qt plugin " + plugin + " (optional)\n")
        else:
            say(found, "Qt plugin " + plugin)
    dll = libusb_package.get_library_path()
    say(bool(dll) and os.path.isfile(str(dll)), f"libusb DLL: {dll}")
    if dll and os.path.isfile(str(dll)):
        try:
            import ctypes
            ctypes.WinDLL(str(dll))                     # loads the library; calls nothing in it
            say(True, "libusb DLL loads")
        except OSError as error:
            say(False, f"libusb DLL loads ({error})")
    try:
        import usb.backend.libusb1  # noqa: F401
        import usb.core  # noqa: F401
        say(True, "pyusb imports (usb.core, usb.backend.libusb1)")
    except Exception as error:
        say(False, f"pyusb imports ({error})")
    try:
        import numpy as np
        from scopeapp import simbench
        real, made = simbench.real_records(), simbench.long_records()
        names = [r[0] for r in real] + [r[0] for r in made]
        say(any(n.startswith("gen_dmx_inverted") or n.startswith("bus_rdm") for n in names),
            f"simulator records from files among {len(names)}: {', '.join(names)}")
        del np
    except Exception:
        say(False, "simulator records: " + traceback.format_exc())
    if log:
        log.write(f"selfcheck: {'nothing missing' if not missing else str(len(missing)) + ' missing'}\n")
    return 1 if missing else 0


def _shot_later():
    """OPENHDS_SHOT=FILE: a picture of the window a few seconds after the start."""
    path = os.environ.get("OPENHDS_SHOT")
    if not path:
        return
    from PySide6 import QtCore, QtWidgets

    def take():
        windows = [w for w in QtWidgets.QApplication.topLevelWidgets() if w.isWindow() and w.isVisible()]
        if windows:
            largest = max(windows, key=lambda w: w.width() * w.height())
            ok = largest.grab().save(path)
            print(f"picture of the window '{largest.windowTitle()}' {largest.width()}x{largest.height()}: "
                  f"{'saved to ' + path if ok else 'could not be saved'}; window icon "
                  f"{'missing' if QtWidgets.QApplication.windowIcon().isNull() else 'set'}")
        else:
            print("picture asked for, but no window is visible")
        if os.environ.get("OPENHDS_SHOT_QUIT"):
            QtWidgets.QApplication.quit()

    QtCore.QTimer.singleShot(int(float(os.environ.get("OPENHDS_SHOT_AFTER", "8")) * 1000), take)


def _tell(text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x10)
    except Exception:
        pass


def main():
    root = _data_root()
    log, log_path = _open_log(root)
    try:
        _own_folders(root, log)
        if "--selfcheck" in sys.argv[1:]:
            return _selfcheck(log)
        from scopeapp import app
        app.make_app()
        _shot_later()
        return app.main()
    except SystemExit:
        raise
    except BaseException:
        text = traceback.format_exc()
        if log:
            log.write(text)
        if not os.environ.get("OPENHDS_NO_ERROR_BOX"):
            _tell(f"{NAME} could not start.\n\n{text[-600:]}\nThe whole error is in\n{log_path}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
'''


def data_files():
    """(file, folder inside the program) for every file in the packages that is not Python."""
    found = []
    for package in PACKAGES:
        for folder, folders, files in os.walk(os.path.join(DESKTOP, package)):
            folders[:] = [f for f in folders if f != "__pycache__"]
            for name in sorted(files):
                if not name.endswith((".py", ".pyc", ".pyo")):
                    found.append((os.path.join(folder, name), os.path.relpath(folder, DESKTOP)))
    return found


def folder_size(path):
    """(bytes, files) of everything under path."""
    total = count = 0
    for folder, _, files in os.walk(path):
        for name in files:
            total += os.path.getsize(os.path.join(folder, name))
            count += 1
    return total, count


def prune(internal, patterns):
    """Take the files of `patterns` out of the built program; returns the bytes that went."""
    import glob
    gone = 0
    for pattern in patterns:
        for path in glob.glob(os.path.join(internal, *pattern.split("/"))):
            if os.path.isdir(path):
                gone += folder_size(path)[0]
                shutil.rmtree(path)
            else:
                gone += os.path.getsize(path)
                os.remove(path)
    return gone


def largest(path, count=12):
    """The biggest files and first-level folders under path, as (megabytes, name)."""
    rows = []
    for name in os.listdir(path):
        full = os.path.join(path, name)
        if os.path.isdir(full):
            for inner in os.listdir(full):
                deep = os.path.join(full, inner)
                size = folder_size(deep)[0] if os.path.isdir(deep) else os.path.getsize(deep)
                rows.append((size / 1e6, f"{name}/{inner}"))
        else:
            rows.append((os.path.getsize(full) / 1e6, name))
    return sorted(rows, reverse=True)[:count]


def build(out, full):
    try:
        import PyInstaller.__main__
    except ImportError:
        sys.exit("PyInstaller is not installed in this Python: pip install pyinstaller")
    if not os.path.isfile(ICON):
        sys.exit(f"{os.path.relpath(ICON, REPO)} is missing: python desktop/tools/make_icon.py draws it")
    work = os.path.join(out, "work")
    dist = os.path.join(out, "dist")
    os.makedirs(work, exist_ok=True)
    launcher = os.path.join(work, "openhds_desktop_start.py")
    with open(launcher, "w", encoding="utf-8", newline="\n") as f:
        f.write(LAUNCHER)
    args = [launcher, "--name", NAME, "--onedir", "--windowed", "--noconfirm", "--log-level", "WARN",
            "--icon", ICON, "--distpath", dist, "--workpath", os.path.join(out, "build"), "--specpath", work,
            "--paths", DESKTOP,
            # pyusb finds its backend by name at run time, and the DLL is a file of libusb_package
            "--hidden-import", "usb.backend.libusb1", "--hidden-import", "libusb_package",
            "--collect-binaries", "libusb_package"]
    for package in PACKAGES:                    # some of their modules are imported only inside functions
        args += ["--collect-submodules", package]
    files = data_files()
    for path, folder in files:
        args += ["--add-data", f"{path}{os.pathsep}{folder}"]
    if not full:
        for module in EXCLUDE_MODULES:
            args += ["--exclude-module", module]
    print(f"building {NAME} into {dist} ({len(files)} data files; a few minutes)", flush=True)
    program = os.path.join(dist, NAME)
    # PyInstaller empties the program's folder: what an earlier build's program wrote there is kept
    kept = os.path.join(work, "kept")
    for name in USER_FOLDERS:
        if os.path.isdir(os.path.join(program, name)):
            os.makedirs(kept, exist_ok=True)
            if os.path.isdir(os.path.join(kept, name)):
                shutil.rmtree(os.path.join(kept, name))
            shutil.move(os.path.join(program, name), os.path.join(kept, name))
    try:
        PyInstaller.__main__.run(args)
    finally:
        for name in USER_FOLDERS:
            if os.path.isdir(os.path.join(kept, name)) and not os.path.exists(os.path.join(program, name)):
                os.makedirs(program, exist_ok=True)
                shutil.move(os.path.join(kept, name), os.path.join(program, name))
    exe = os.path.join(program, NAME + ".exe")
    if not os.path.isfile(exe):
        sys.exit("the build did not produce " + exe)
    internal = os.path.join(program, "_internal")
    for path, folder in files:
        if not os.path.isfile(os.path.join(internal, folder, os.path.basename(path))):
            sys.exit(f"not in the bundle: {folder}/{os.path.basename(path)}")
    prune(internal, PRUNE_ALWAYS)
    before = folder_size(program)
    if not full:
        gone = prune(internal, PRUNE)
        print(f"taken out after the build: {gone / 1e6:.1f} MB of Qt the app does not use (--full keeps it)")
    size, count = folder_size(program)
    print(f"built: {exe}")
    print(f"size:  {size / 1e6:.1f} MB in {count} files (as PyInstaller left it: {before[0] / 1e6:.1f} MB in {before[1]})")
    for megabytes, name in largest(program):
        print(f"  {megabytes:7.1f} MB  {name}")
    return exe


_SHORTCUT_PS = r'''
$ErrorActionPreference = "Stop"
$shell = New-Object -ComObject WScript.Shell
$folders = @()
if ($env:OPENHDS_LNK_TO) { $folders += $env:OPENHDS_LNK_TO } else { $folders += [Environment]::GetFolderPath("Desktop"); $folders += [Environment]::GetFolderPath("Programs") }
foreach ($folder in $folders) {
    if (-not (Test-Path -LiteralPath $folder)) { New-Item -ItemType Directory -Force -Path $folder | Out-Null }
    $path = Join-Path $folder ($env:OPENHDS_LNK_NAME + ".lnk")
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $env:OPENHDS_LNK_EXE
    $lnk.Arguments = $env:OPENHDS_LNK_ARGS
    $lnk.WorkingDirectory = Split-Path -Parent $env:OPENHDS_LNK_EXE
    $lnk.IconLocation = $env:OPENHDS_LNK_EXE + ",0"
    $lnk.Description = "OpenHDS desktop bench (runs without Python)"
    $lnk.Save()
    $back = $shell.CreateShortcut($path)
    Write-Output ("shortcut: " + $path)
    Write-Output ("  target:  " + $back.TargetPath + " " + $back.Arguments)
    Write-Output ("  folder:  " + $back.WorkingDirectory)
    Write-Output ("  icon:    " + $back.IconLocation)
}
'''


def shortcut(out, to, name, arguments):
    """Shortcuts to the built exe: on the Desktop and in the Start menu, or in the folder `to`."""
    if os.name != "nt":
        sys.exit("shortcuts are made on Windows only")
    exe = os.path.join(out, "dist", NAME, NAME + ".exe")
    if not os.path.isfile(exe):
        sys.exit(f"{exe} is not there: build it first (run this script without --shortcut)")
    env = dict(os.environ, OPENHDS_LNK_EXE=exe, OPENHDS_LNK_NAME=name, OPENHDS_LNK_ARGS=arguments or "",
               OPENHDS_LNK_TO=os.path.abspath(to) if to else "")
    script = os.path.join(out, "work", "make_shortcut.ps1")
    os.makedirs(os.path.dirname(script), exist_ok=True)
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(_SHORTCUT_PS)
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script],
                          env=env)
    return done.returncode


def main():
    parser = argparse.ArgumentParser(description="Build the desktop app as a Windows program (PyInstaller).")
    parser.add_argument("--out", default=DEFAULT_OUT, help="where build, work and dist go (default: exe_build beside the repository)")
    parser.add_argument("--full", action="store_true", help="keep the parts of Qt the app does not use (larger)")
    parser.add_argument("--shortcut", action="store_true",
                        help="do not build: make shortcuts to the built program on the Desktop and in the Start menu")
    parser.add_argument("--to", metavar="DIR", help="with --shortcut: put the one shortcut into DIR instead")
    parser.add_argument("--shortcut-name", default=SHORTCUT_NAME, help=f"the shortcut's name (default: {SHORTCUT_NAME})")
    parser.add_argument("--shortcut-args", default="", help='what the shortcut passes to the program, e.g. "--sim"')
    args = parser.parse_args()
    out = os.path.abspath(args.out)
    if args.shortcut:
        return shortcut(out, args.to, args.shortcut_name, args.shortcut_args)
    if args.to:
        parser.error("--to goes with --shortcut")
    build(out, args.full)
    return 0


if __name__ == "__main__":
    sys.exit(main())
