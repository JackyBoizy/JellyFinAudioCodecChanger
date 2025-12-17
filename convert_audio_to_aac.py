#!/usr/bin/env python3
"""
EAC3 -> AAC converter GUI with filename cleaning (CLEAN FIRST)
- Choose a folder
- Cleans filenames for ALL videos (optional)
- Scans recursively for video files
- Detects files with EAC3 audio (ffprobe)
- Converts those files in parallel (ffmpeg -c:v copy -c:a aac)
- Shows a progress bar, counter, scrollable log, and active conversions list
"""

import os
import re
import subprocess
import threading
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from tkinter import (
    Tk, filedialog, ttk, StringVar, Label, Button, DoubleVar,
    Frame, Scrollbar, Text, END, messagebox, Listbox, BOTH, LEFT, RIGHT, Y, BooleanVar, Checkbutton
)

# Hide subprocess windows on Windows
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# === CONFIGURATION ===
TARGET_EXT = ".mkv"
MAX_WORKERS = 4
THREADS_PER_JOB = 2
# ======================

# ---------------- Utilities ----------------

def check_tools():
    """Check ffmpeg & ffprobe in PATH."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        msg = ("ffmpeg and/or ffprobe not found in PATH.\n"
               "Install ffmpeg and ensure 'ffmpeg' and 'ffprobe' are in PATH.")
        root = Tk(); root.withdraw()
        messagebox.showerror("Missing tools", msg)
        root.destroy()
        return False
    return True

def pick_folder():
    root = Tk()
    root.withdraw()
    folder = filedialog.askdirectory(title="Select folder to convert")
    root.destroy()
    return folder

def find_videos(folder):
    exts = (".mkv", ".mp4", ".avi", ".mov", ".m4v", ".wmv")
    videos = []
    for root_dir, _, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(exts):
                videos.append(os.path.join(root_dir, f))
    return videos

def has_eac3_audio(filepath):
    """Return True if any audio stream codec_name contains 'eac3'."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a",
           "-show_entries", "stream=codec_name", "-of", "csv=p=0", filepath]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return "eac3" in result.stdout.lower()
    except Exception:
        return False

def safe_unique_path(path):
    """Append (1),(2)... if path exists to avoid overwrite."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 1
    while True:
        candidate = f"{base} ({i}){ext}"
        if not os.path.exists(candidate):
            return candidate
        i += 1

# ---------------- Conversion ----------------

def convert_file(filepath):
    base, ext = os.path.splitext(filepath)
    output_file = base + TARGET_EXT
    if ext.lower() == TARGET_EXT.lower():
        output_file = base + "_converted_temp" + TARGET_EXT

    cmd = ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
           "-i", filepath, "-c:v", "copy", "-c:a", "aac",
           "-threads", str(THREADS_PER_JOB), output_file]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
        if result.returncode != 0:
            return False, os.path.basename(filepath), result.stderr or "<no stderr>"

        try: os.remove(filepath)
        except Exception: pass
        if "_converted_temp" in output_file:
            try: os.replace(output_file, base + TARGET_EXT)
            except Exception as e:
                return True, os.path.basename(filepath), f"<rename failed: {e}>"
        return True, os.path.basename(filepath), ""
    except Exception as e:
        return False, os.path.basename(filepath), str(e)

# ---------------- Filename cleaning ----------------

REMOVE_PATTERNS = [
    r'^\d{3,4}p$', r'^(x264|x265|h264|h\.264|h265|h\.265|hevc)$',
    r'^(web-dl|webdl|webrip|hdrip|bluray|brrip|dvdrip|blu-?ray)$',
    r'^(amzn|amazon|yts|rarbg|vietname?n?|vietnam|viet)$',
    r'^(ddp2\.0|ddp|eac3|ac3|aac|dd5\.1|dd5|truehd|dts)$',
    r'^(proper|limited|repack|readnfo|extended|uncut|remastered)$',
    r'^(xvid|divx)$', r'^(cam|ts|tc)$', r'^\[.*\]$', r'^\(.*\)$'
]
REMOVE_RE = [re.compile(p, re.IGNORECASE) for p in REMOVE_PATTERNS]

def is_noise_token(tok):
    if not tok: return True
    t = tok.strip()
    for rx in REMOVE_RE:
        if rx.match(t): return True
    if re.match(r'^\d{3,4}p$', t, re.IGNORECASE): return True
    return False

def clean_filename(filepath):
    dir_name, filename = os.path.split(filepath)
    name, ext = os.path.splitext(filename)
    orig_name = name

    # TV SxxEyy
    m = re.search(r'^(?P<prefix>.*?)[\.\s_\-]*[Ss](?P<s>\d{1,2})[Ee](?P<e>\d{2})', name)
    if m:
        show_clean = re.sub(r'[._\-]+', ' ', m.group('prefix')).strip()
        new_name = f"{show_clean} S{int(m.group('s')):02d}E{int(m.group('e')):02d}{ext}"
        new_path = safe_unique_path(os.path.join(dir_name, new_name))
        try: os.rename(filepath, new_path); return new_path
        except Exception as e:
            print(f"[rename error] {filepath} -> {new_path}: {e}")
            return filepath

    # Movie with year
    m2 = re.search(r'^(?P<title>.*?)[\.\s_\-]*\(?((19|20)\d{2})\)?', name)
    if m2:
        title_clean = re.sub(r'[._\-]+', ' ', m2.group('title')).strip()
        year_search = re.search(r'(19|20)\d{2}', name)
        year = year_search.group(0) if year_search else None
        new_name = f"{title_clean} ({year}){ext}" if year else f"{title_clean}{ext}"
        new_path = safe_unique_path(os.path.join(dir_name, new_name))
        try: os.rename(filepath, new_path); return new_path
        except Exception as e:
            print(f"[rename error] {filepath} -> {new_path}: {e}")
            return filepath

    # Fallback
    tokens = re.split(r'[.\s_\-]+', name)
    kept = [tok for tok in tokens if not is_noise_token(tok)]
    new_base = ' '.join(kept) if kept else re.sub(r'[._\-]+', ' ', orig_name).strip()
    new_name = new_base + ext
    new_path = safe_unique_path(os.path.join(dir_name, new_name))
    try: os.rename(filepath, new_path); return new_path
    except Exception as e:
        print(f"[rename error] {filepath} -> {new_path}: {e}")
        return filepath

def clean_all_videos(folder, text_widget, root):
    videos = find_videos(folder)
    root.after(0, lambda: append_status(text_widget, f"Cleaning filenames for {len(videos)} videos..."))
    for v in videos:
        old = v
        new = clean_filename(v)
        if new != old:
            root.after(0, append_status, text_widget, f"🔁 Renamed: {os.path.basename(old)} -> {os.path.basename(new)}")
        else:
            root.after(0, append_status, text_widget, f"— Skipped: {os.path.basename(old)}")
    root.after(0, lambda: append_status(text_widget, "Filename cleaning complete."))

# ---------------- GUI helpers ----------------

def append_status(text_widget, message):
    text_widget.insert(END, message + "\n")
    text_widget.see(END)

def update_active_listbox(root, listbox, active_snapshot):
    def _update():
        listbox.delete(0, END)
        for name in active_snapshot:
            listbox.insert(END, name)
    root.after(0, _update)

# ---------------- Conversion Thread ----------------

def run_conversion_thread(folder, progress_var, counter_var, status_var,
                          text_widget, listbox_active, root, max_workers, clean_after):
    # 1) Optional: clean all filenames first
    if clean_after:
        root.after(0, lambda: append_status(text_widget, "Starting filename cleaning for all videos..."))
        try:
            clean_all_videos(folder, text_widget, root)
        except Exception as e:
            root.after(0, append_status, text_widget, f"❌ Filename cleaning error: {e}")
        root.after(0, lambda: append_status(text_widget, "Filename cleaning (first pass) finished."))

    # 2) Rescan videos after cleaning
    videos = find_videos(folder)
    # Detect EAC3 files
    eac3_files = []
    for v in videos:
        try:
            if has_eac3_audio(v):
                eac3_files.append(v)
        except Exception as e:
            print(f"[scan error] {v}: {e}")

    total = len(eac3_files)
    completed = 0
    active = set()
    lock = threading.Lock()

    root.after(0, lambda: status_var.set(f"Found {len(videos)} videos; {total} to convert"))
    root.after(0, lambda: progress_var.set(0))
    if total == 0:
        root.after(0, lambda: append_status(text_widget, "No files need conversion."))
        return

    def task_wrapper(filepath):
        nonlocal completed
        name = os.path.basename(filepath)
        with lock:
            active.add(name)
            update_active_listbox(root, listbox_active, list(active))
        root.after(0, lambda n=name: status_var.set(f"Processing: {n}"))

        success, basename, stderr_or_note = convert_file(filepath)

        with lock:
            active.discard(name)
            completed += 1
            update_active_listbox(root, listbox_active, list(active))

        msg = f"✅ {basename}" if success else f"❌ {basename} — Error:\n{stderr_or_note}"
        if not success:
            print(f"[ffmpeg stderr] {basename}:\n{stderr_or_note}")

        root.after(0, append_status, text_widget, msg)
        root.after(0, lambda: progress_var.set(completed / total * 100))
        root.after(0, lambda: counter_var.set(f"{completed} / {total} files converted"))
        status_message = ("Success" if success else "Error") + f": {basename}"
        root.after(0, lambda m=status_message: status_var.set(m))

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(task_wrapper, f) for f in eac3_files]
        for f in as_completed(futures):
            try: f.result()
            except Exception as e:
                root.after(0, append_status, text_widget, f"❌ Worker exception: {e}")

    root.after(0, lambda: status_var.set("🎉 All conversions complete!"))
    root.after(0, lambda: append_status(text_widget, "All conversions finished."))

    # Optional second pass cleaning to tidy up converted file names (if desired)
    if clean_after:
        root.after(0, lambda: append_status(text_widget, "Starting filename cleaning for converted/remaining videos..."))
        try:
            clean_all_videos(folder, text_widget, root)
        except Exception as e:
            root.after(0, append_status, text_widget, f"❌ Filename cleaning error (2nd pass): {e}")
        root.after(0, lambda: append_status(text_widget, "Filename cleaning (2nd pass) finished."))

# ---------------- GUI ----------------

def start_gui():
    if not check_tools(): return
    folder = pick_folder()
    if not folder: return

    root = Tk()
    root.title("EAC3 → AAC Converter + Cleaner")
    root.geometry("950x540")

    status_var = StringVar(value="Ready")
    counter_var = StringVar(value="")
    progress_var = DoubleVar(value=0)
    clean_var = BooleanVar(value=True)

    Label(root, textvariable=status_var, anchor="w").pack(fill="x", padx=8, pady=(8,0))
    ttk.Progressbar(root, variable=progress_var, maximum=100).pack(fill="x", padx=8, pady=(6,6))
    Label(root, textvariable=counter_var).pack(anchor="w", padx=8)
    Checkbutton(root, text="Clean filenames before and after conversion", variable=clean_var).pack(anchor="w", padx=8, pady=(0,6))

    frame = Frame(root)
    frame.pack(fill=BOTH, expand=True, padx=8, pady=6)

    hist_frame = Frame(frame)
    hist_frame.pack(side=LEFT, fill=BOTH, expand=True)
    text_area = Text(hist_frame, wrap="word")
    text_area.pack(side=LEFT, fill=BOTH, expand=True)
    Scrollbar(hist_frame, command=text_area.yview).pack(side=RIGHT, fill=Y)
    text_area.config(yscrollcommand=text_area.yview)

    active_frame = Frame(frame, width=300)
    active_frame.pack(side=RIGHT, fill=Y, padx=(8,0))
    Label(active_frame, text="Active conversions:").pack(anchor="nw")
    listbox_active = Listbox(active_frame, height=20)
    listbox_active.pack(fill=Y, expand=True)

    control_frame = Frame(root)
    control_frame.pack(fill="x", padx=8, pady=(0,8))
    Button(control_frame, text="Quit", command=root.destroy).pack(side="right")

    threading.Thread(
        target=run_conversion_thread,
        args=(folder, progress_var, counter_var, status_var, text_area, listbox_active, root, MAX_WORKERS, clean_var.get()),
        daemon=True
    ).start()

    root.mainloop()

if __name__ == "__main__":
    start_gui()
