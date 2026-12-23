"""Windows front end for the local Limited Services channel (Python 3.9+, Tk 8.6)."""
# SPDX-License-Identifier: Apache-2.0
from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

import build

try:  # The CLI and headless tests don't need a Tk installation.
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = None

MAX_LINES = 500
MAX_LINE = 1800
OPERATIONS = ("update-local", "verify-local")


def command(action, *, pinned=False, ref="", jdk="", sdk="", executable=None):
    if action not in OPERATIONS:
        raise ValueError("Unknown operation.")
    python = Path(executable or sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")  # pipe the CLI output; never show a console
    args = [str(python), "-B", "-u", str(build.ROOT / "tools/limited/build.py"), action, "--report-digest"]
    if action == "update-local" and pinned:
        ref = ref.strip()
        if ref == "master":
            raise ValueError("Choose Latest for master, or enter a release tag or a full commit.")
        build.revision(ref)
        args.append("--ref=" + ref)
    for flag, value in (("--jdk", jdk), ("--sdk", sdk)):
        value = value.strip()
        if value:
            path = Path(value.strip('"')).expanduser()
            if not path.is_dir():
                raise ValueError(f"{flag[2:].upper()} folder does not exist: {path}")
            args.append(flag + "=" + str(path.resolve()))
    return args


@dataclass
class Session:
    action: str = ""
    verified: str = ""

    def begin(self, action):
        if self.action or action not in OPERATIONS:
            return False
        self.action, self.verified = action, ""
        return True

    def finish(self, code, digest, receipt):
        self.action = self.verified = ""
        if code == 0 and re.fullmatch("[0-9a-f]{64}", digest) and receipt and receipt.get("apkSha256") == digest:
            self.verified = digest
        return bool(self.verified)


class Job:
    """The worker handles pipes only; all Tk operations stay on the main thread."""
    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()
        self.lines = deque(maxlen=MAX_LINES)
        self.skipped = 0
        self.digest = self.last = ""
        self.done = None

    def line(self, text):
        text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text).replace("\x00", "").rstrip()
        if not text:
            return
        if text.startswith(build.VERIFIED_MARKER):
            digest = text[len(build.VERIFIED_MARKER):]
            if re.fullmatch("[0-9a-f]{64}", digest):
                self.digest = digest
                return
        self.last = text[:MAX_LINE]
        with self.lock:
            if len(self.lines) == MAX_LINES:
                self.skipped += 1
            self.lines.append(self.last)

    def run(self):
        code = -1
        try:
            with subprocess.Popen(self.args, cwd=build.ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, shell=False,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")) as proc:
                with proc.stdout:
                    for raw in iter(lambda: proc.stdout.readline(4096), b""):
                        for line in raw.decode("utf-8", errors="replace").splitlines():
                            self.line(line)
                code = proc.wait()
        except (OSError, ValueError) as exc:
            self.line(f"Could not run the local helper: {exc}")
        finally:
            with self.lock:
                self.done = code, self.digest, self.last

    def drain(self):
        with self.lock:
            lines = list(self.lines)
            self.lines.clear()
            if self.skipped:
                lines.insert(0, f"[{self.skipped} earlier lines omitted]")
                self.skipped = 0
            return lines, self.done


def details(receipt):
    return (f"Package: {receipt['package']}\nVersion: {receipt['versionName']} ({receipt['versionCode']})"
            f"\nOfficial source commit: {receipt['sourceCommit']}\nAPK SHA-256: {receipt['apkSha256']}"
            f"\nSigning certificate SHA-256: {receipt['signerSha256']}\nAPK: {receipt['artifact']}")


class Manager:
    def __init__(self, root):
        self.root = root
        self.session = Session()
        self.job = self.receipt = None
        self.close_after = False
        self.pinned = tk.BooleanVar(root, value=False)
        self.ref, self.jdk, self.sdk = (tk.StringVar(root) for _ in range(3))
        self.version, self.codes, self.commit, self.signer, self.badge, self.status, self.elapsed = (
            tk.StringVar(root) for _ in range(7))
        self.controls = []
        root.title("microG Manager")
        root.protocol("WM_DELETE_WINDOW", self.close)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        scale = max(1.0, root.winfo_fpixels("1i") / 96)
        root.geometry(f"{min(round(830*scale),sw-42)}x{min(round(630*scale),sh-85)}")
        root.minsize(min(round(615*scale), sw-42), min(round(490*scale), sh-85))
        root.rowconfigure(0, weight=1)
        root.columnconfigure(0, weight=1)
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        family = "Segoe UI" if os.name == "nt" else "TkDefaultFont"
        style.configure("Title.TLabel", font=(family, 22, "bold"))
        style.configure("Build.TLabel", font=(family, 13, "bold"))
        style.configure("Badge.TLabel", font=(family, 9, "bold"))
        style.configure("Primary.TButton", font=(family, 10, "bold"), padding=(15, 5))
        outer = ttk.Frame(root, padding=(18, 13))
        outer.grid(sticky="nsew")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)
        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.columnconfigure(1, weight=1)
        self.icon = tk.PhotoImage(master=root, width=32, height=32)
        self.icon.put("#17685b", to=(1, 1, 31, 31))
        for rect in [(6,10,9,24), (9,9,15,12), (14,11,17,24), (17,9,23,12), (22,11,25,24)]:
            self.icon.put("#ffffff", to=rect)
        root.iconphoto(True, self.icon)
        self.logo = self.icon.zoom(max(1, round(scale)))
        ttk.Label(header, image=self.logo).grid(row=0, column=0, rowspan=2, padx=(0, 10))
        ttk.Label(header, text="microG Manager", style="Title.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(header, text="Build and verify Limited Services for Android.").grid(row=1, column=1, sticky="w")
        ttk.Label(header, textvariable=self.badge, style="Badge.TLabel").grid(row=0, column=2, sticky="e")

        card = ttk.LabelFrame(outer, text=" Local build ", padding=(13, 7, 13, 9))
        card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        card.columnconfigure(1, weight=1)
        ttk.Label(card, textvariable=self.version, style="Build.TLabel").grid(columnspan=2, sticky="w")
        self.reload_btn = ttk.Button(card, text="Refresh", command=self.refresh)
        self.reload_btn.grid(row=0, column=2, rowspan=2, sticky="ne", padx=(9,0))
        ttk.Label(card, textvariable=self.codes).grid(row=1, columnspan=2, sticky="w", pady=(0, 4))
        for row, label, variable in ((2, "Source commit", self.commit), (3, "Signing certificate", self.signer)):
            ttk.Label(card, text=label).grid(row=row, sticky="w", padx=(0, 10))
            entry = ttk.Entry(card, textvariable=variable, state="readonly", width=38)
            entry.grid(row=row, column=1, columnspan=2, sticky="ew", pady=1)

        self.tabs = ttk.Notebook(outer)
        self.tabs.grid(row=2, column=0, sticky="nsew")
        source, tools, self.activity = (ttk.Frame(self.tabs, padding=12) for _ in range(3))
        for frame, title in ((source, "Update source"), (tools, "Toolchain"), (self.activity, "Activity")):
            self.tabs.add(frame, text=title)
            frame.columnconfigure(0, weight=1)
        self.latest = ttk.Radiobutton(source, text="Latest official microG", variable=self.pinned,
                                      value=False, command=self.refresh_controls)
        self.latest.grid(sticky="w")
        self.pin = ttk.Radiobutton(source, text="Specific release or commit", variable=self.pinned,
                                   value=True, command=self.refresh_controls)
        self.pin.grid(row=1, sticky="w", pady=(8, 2))
        self.ref_entry = ttk.Entry(source, textvariable=self.ref)
        self.ref_entry.grid(row=2, sticky="ew", padx=(21, 0))
        ttk.Label(source, text="For example: v0.3.19.252432 or a full 40-character commit.").grid(
            row=3, sticky="w", padx=(21, 0), pady=(4, 0))
        self.controls += [self.latest, self.pin]
        ttk.Label(tools, text="Leave a folder blank to use automatic detection.").grid(row=0, columnspan=2, sticky="w")
        for i, (title, var) in enumerate((("JDK 17 folder", self.jdk), ("Android SDK folder", self.sdk))):
            row = 1 + 2*i
            ttk.Label(tools, text=title).grid(row=row, columnspan=2, sticky="w", pady=(7, 2))
            entry = ttk.Entry(tools, textvariable=var)
            entry.grid(row=row+1, sticky="ew")
            browse = ttk.Button(tools, text="Browse…", command=lambda v=var, t=title: self.browse(v, t))
            browse.grid(row=row+1, column=1, padx=(6, 0))
            self.controls += [entry, browse]

        self.activity.rowconfigure(0, weight=1)
        self.log = tk.Text(self.activity, height=6, width=40, wrap="word", state="disabled",
                           font=("Consolas" if os.name == "nt" else "TkFixedFont", 9),
                           relief="flat", borderwidth=0, padx=5, pady=3)
        scroll = ttk.Scrollbar(self.activity, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        footer = ttk.Frame(outer)
        footer.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status).grid(row=0, column=0, sticky="w")
        ttk.Label(footer, textvariable=self.elapsed).grid(row=0, column=1, sticky="e")
        self.progress = ttk.Progressbar(footer, mode="indeterminate")
        self.progress.grid(row=1, columnspan=2, sticky="ew", pady=(5, 8))
        buttons = ttk.Frame(footer)
        buttons.grid(row=2, columnspan=2, sticky="ew")
        buttons.columnconfigure(3, weight=1)
        self.verify_btn = ttk.Button(buttons, text="Verify APK", command=lambda: self.start("verify-local"))
        self.verify_btn.grid(row=0, column=0)
        self.folder_btn = ttk.Button(buttons, text="Open folder", command=self.open_folder)
        self.folder_btn.grid(row=0, column=1, padx=(6, 0))
        self.copy_btn = ttk.Button(buttons, text="Copy details", command=self.copy_details)
        self.copy_btn.grid(row=0, column=2, padx=(6, 0))
        self.build_btn = ttk.Button(buttons, text="Build update", style="Primary.TButton",
                                    command=lambda: self.start("update-local"))
        self.build_btn.grid(row=0, column=4)
        self.reload()
        self.refresh_controls()

    def reload(self):
        try:
            self.output, state = build.local_paths()
            self.receipt = build.recorded_local(self.output, state)
            self.read_error = ""
        except (OSError, ValueError, KeyError, build.Error) as exc:
            self.receipt, self.read_error = None, str(exc)
        r = self.receipt
        self.version.set(r["versionName"] if r else "Build unavailable" if self.read_error else "No local build yet")
        self.codes.set(f"{r['package']}   ·   Version code {r['versionCode']}" if r else
                       "See Activity for the error." if self.read_error else "Build the first APK from official microG.")
        self.commit.set(r["sourceCommit"] if r else "")
        self.signer.set(r["signerSha256"] if r else "")
        self.badge.set("CHECK REQUIRED" if self.read_error else "VERIFIED" if r and self.session.verified == r["apkSha256"]
                       else "RECORDED" if r else "NOT BUILT")
        if self.read_error:
            self.append([self.read_error])
            self.status.set("Cannot read the local build. See Activity.")
        else:
            checked = r and self.session.verified == r["apkSha256"]
            self.status.set("APK verified this session." if checked else
                            "Recorded build. Verify the APK to check its bytes now." if r else "Ready to build.")

    def refresh(self):
        if not self.session.action:
            self.reload()
            self.refresh_controls()

    @staticmethod
    def enable(widget, allowed):
        widget.state(["!disabled" if allowed else "disabled"])

    def refresh_controls(self):
        idle = not self.session.action
        for widget in self.controls:
            self.enable(widget, idle)
        self.enable(self.ref_entry, idle and self.pinned.get())
        self.enable(self.reload_btn, idle)
        self.enable(self.build_btn, idle and not self.read_error)
        self.enable(self.verify_btn, idle and self.receipt is not None)
        self.enable(self.copy_btn, self.receipt is not None)
        self.enable(self.folder_btn, getattr(self, "output", None) is not None and self.output.is_dir())
        self.build_btn.configure(text="Build / update" if self.receipt else "Build first APK")

    def browse(self, var, title):
        folder = filedialog.askdirectory(parent=self.root, title=title, mustexist=True)
        if folder:
            var.set(folder)

    def open_folder(self):
        try:
            output, _ = build.local_paths()
            if not output.is_dir():
                raise OSError("No output folder yet.")
            if os.name == "nt":
                os.startfile(str(output))
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(output)])
        except (OSError, build.Error) as exc:
            messagebox.showerror("Open folder", str(exc), parent=self.root)

    def copy_details(self):
        if self.receipt:
            self.root.clipboard_clear()
            self.root.clipboard_append(details(self.receipt))
            if not self.session.action:
                self.status.set("Build details copied.")

    def append(self, lines, clear=False):
        if not lines and not clear:
            return
        bottom = clear or self.log.yview()[1] >= .98
        self.log.configure(state="normal")
        if clear:
            self.log.delete("1.0", "end")
        if lines:
            self.log.insert("end", "\n".join(lines) + "\n")
        excess = int(self.log.index("end-1c").split(".")[0]) - MAX_LINES - 1
        if excess > 0:
            self.log.delete("1.0", f"{excess+1}.0")
        if bottom:
            self.log.see("end")
        self.log.configure(state="disabled")

    def start(self, action):
        if self.session.action:
            return
        try:
            args = command(action, pinned=self.pinned.get(), ref=self.ref.get(), jdk=self.jdk.get(), sdk=self.sdk.get())
        except (ValueError, OSError, build.Error) as exc:
            self.append([str(exc)])
            self.status.set("Check your selection. " + str(exc)[:85])
            return
        if not self.session.begin(action):
            return
        self.job = Job(args)
        self.start_time = time.monotonic()
        self.badge.set("WORKING")
        self.elapsed.set("0:00")
        self.status.set("Starting update…" if action == "update-local" else "Verifying the saved APK…")
        self.append(["Update from official microG" if action == "update-local" else "Verify current local APK"], clear=True)
        self.tabs.select(self.activity)
        self.progress.start(12)
        self.refresh_controls()
        threading.Thread(target=self.job.run, name="microg-local-command", daemon=True).start()
        self.root.after(80, self.poll)

    def poll(self):
        lines, done = self.job.drain()
        self.append(lines)
        for line in lines:
            if line.startswith(("Checking official", "Verifying APK", "Checking the compiled")):
                self.status.set(line)
            elif line.startswith(("Building ", "> Task ")):
                self.status.set("Building the Android APK…")
        seconds = int(time.monotonic() - self.start_time)
        self.elapsed.set(f"{seconds//60}:{seconds%60:02d}")
        if done is None:
            self.root.after(120, self.poll)
            return
        code, digest, last = done
        action = self.session.action
        self.progress.stop()
        self.job = None
        self.reload()
        ok = self.session.finish(code, digest, self.receipt)
        if ok:
            self.badge.set("VERIFIED")
            self.status.set("Local APK verified." if action == "verify-local" else "Local build is up to date and verified.")
            self.append(["Finished. No device was changed."])
        else:
            self.badge.set("CHECK REQUIRED")
            self.status.set("Operation did not complete. See Activity.")
            self.append([("Verification receipt did not match the reported APK." if code == 0 else
                          last or f"Helper exited with code {code}.")])
        self.refresh_controls()
        if self.close_after:
            if ok:
                self.root.destroy()
            else:
                self.close_after = False
                self.root.deiconify()

    def close(self):
        if not self.session.action:
            self.root.destroy()
        elif messagebox.askyesno("Operation in progress",
                "Close automatically after this operation finishes?\n\nThe current work will continue. "
                "If it fails, the window will stay open with the error.", parent=self.root):
            # Native dialogs pump Tk events. The operation may have finished
            # while the user was answering; never minimize an already idle window.
            if self.session.action:
                self.close_after = True
                self.root.iconify()
            elif self.session.verified:
                self.root.destroy()


def main(check_ui=False):
    if tk is None:
        raise RuntimeError("Install Python 3.9 or newer with the Tcl/Tk component to open microG Manager.")
    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
    window = tk.Tk()
    if check_ui:
        window.withdraw()
    Manager(window)
    if check_ui:
        window.update_idletasks()
        window.destroy()
    else:
        window.mainloop()
