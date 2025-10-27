"""
Human-like Auto Typer (Windows)
--------------------------------
- GUI: Tkinter
- Typing: PyAutoGUI
- Packaging: PyInstaller

FEATURES
- Start / Pause / Resume / Stop / Clear
- Adjustable WPM or CPS (Words/Chars per second)
- Random jitter, word & punctuation pauses
- Click-to-start: waits for your next mouse click after countdown
- Ignores clicks on its own window; waits for a click in a target app
- Auto-pause on focus loss (switching windows)
- Resume from checkpoint
- Countdown & auto-minimize before typing
- Progress bar with ETA
- Fail-safe abort (move mouse to top-left)
- Hotkeys: Ctrl+Alt+P (pause/resume), Ctrl+Alt+S (stop)
"""

import sys, time, random, threading, ctypes
import tkinter as tk
from tkinter import ttk, messagebox

# Typing automation
import pyautogui
pyautogui.FAILSAFE = True  # move mouse to top-left to abort
pyautogui.PAUSE = 0        # we handle delays ourselves

# Optional system-wide hotkeys
try:
    import keyboard
    KEYBOARD_AVAILABLE = True
except Exception:
    KEYBOARD_AVAILABLE = False


# ---------------------- WINDOWS HELPERS ----------------------

user32 = ctypes.windll.user32
GetForegroundWindow = user32.GetForegroundWindow
GetAsyncKeyState   = user32.GetAsyncKeyState

VK_LBUTTON = 0x01

def is_left_button_down() -> bool:
    # bit 15 = key currently down
    return (GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0


# ---------------------- UTILITIES ----------------------

def clamp(val, lo, hi):
    return max(lo, min(hi, val))

def safe_sleep(seconds, stop_event, pause_event, quantum=0.02):
    """Sleep in tiny slices so Stop/Pause stays responsive."""
    end = time.time() + max(0.0, seconds)
    while time.time() < end:
        if stop_event.is_set() or pause_event.is_set():
            return
        time.sleep(min(quantum, end - time.time()))


# ---------------------- MAIN APP ----------------------

class AutoTyperApp:
    AVG_CHARS_PER_WORD = 5.0

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Human-like Auto Typer for Windows")
        self.root.geometry("980x720")
        self.root.minsize(940, 680)
        self.root.option_add("*Font", ("Segoe UI", 11))

        # --- State ---
        self.source_text = ""
        self.index = 0
        self.typing_thread = None
        self.wait_thread = None
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.is_running = False

        # Windows handles
        self.own_hwnd = None
        self.typing_target_hwnd = None

        # Waiting for click?
        self.waiting_for_click = False

        self._build_ui()
        self._bind_hotkeys()
        self.text_area.focus_set()

    # ---------------------- UI SETUP ----------------------

    def _build_ui(self):
        pad = {"padx": 12, "pady": 6}
        ttk.Label(
            self.root,
            text="Paste text below. Start → countdown → click where you want typing to begin."
        ).pack(anchor="w", **pad)

        # Text box
        frame = ttk.Frame(self.root)
        frame.pack(fill="both", expand=True, **pad)
        self.text_area = tk.Text(frame, wrap="word", undo=True, font=("Consolas", 12), height=14)
        self.text_area.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.text_area.yview)
        self.text_area.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")

        # Controls section
        ctl = ttk.LabelFrame(self.root, text="Typing Controls")
        ctl.pack(fill="x", **pad)

        # Speed mode (WPM/CPS)
        row1 = ttk.Frame(ctl); row1.pack(fill="x", **pad)
        mode_box = ttk.Frame(row1); mode_box.pack(side="left", padx=(0, 12))
        ttk.Label(mode_box, text="Speed mode:").pack(anchor="w")
        self.speed_mode = tk.StringVar(value="WPM")
        mode_btns = ttk.Frame(mode_box); mode_btns.pack(anchor="w")
        ttk.Radiobutton(mode_btns, text="WPM", variable=self.speed_mode, value="WPM",
                        command=self._update_speed_label).pack(side="left", padx=(0,6))
        ttk.Radiobutton(mode_btns, text="CPS", variable=self.speed_mode, value="CPS",
                        command=self._update_speed_label).pack(side="left")

        # speed slider + live label
        spd_box = ttk.Frame(row1); spd_box.pack(side="left", fill="x", expand=True)
        ttk.Label(spd_box, text="Speed:").pack(side="left")
        self.speed_var = tk.DoubleVar(value=50.0)
        self.speed_scale = ttk.Scale(
            spd_box, from_=10, to=160, variable=self.speed_var, orient="horizontal",
            command=lambda _=None: self._update_speed_label()
        )
        self.speed_scale.pack(side="left", fill="x", expand=True, padx=10)
        self.speed_label = ttk.Label(spd_box, text="")
        self.speed_label.pack(side="left")
        self._update_speed_label()

        # Character jitter
        row2 = ttk.Frame(ctl); row2.pack(fill="x", **pad)
        ttk.Label(row2, text="Character jitter (±ms):").pack(side="left")
        self.jitter = tk.IntVar(value=35)
        ttk.Scale(row2, from_=0, to=150, variable=self.jitter, orient="horizontal")\
            .pack(side="left", fill="x", expand=True, padx=10)
        self.jit_lbl = ttk.Label(row2, text="±35 ms"); self.jit_lbl.pack(side="left")
        self.jitter.trace_add("write", lambda *_: self.jit_lbl.config(text=f"±{self.jitter.get()} ms"))

        # Word delay
        row3 = ttk.Frame(ctl); row3.pack(fill="x", **pad)
        ttk.Label(row3, text="Delay between words (ms):").pack(side="left")
        self.word_delay = tk.IntVar(value=40)
        ttk.Scale(row3, from_=0, to=300, variable=self.word_delay, orient="horizontal")\
            .pack(side="left", fill="x", expand=True, padx=10)
        self.w_lbl = ttk.Label(row3, text="40 ms"); self.w_lbl.pack(side="left")
        self.word_delay.trace_add("write", lambda *_: self.w_lbl.config(text=f"{self.word_delay.get()} ms"))

        # Comma/semicolon & sentence pauses
        row4 = ttk.Frame(ctl); row4.pack(fill="x", **pad)
        ttk.Label(row4, text="Pause after , ; (ms):").pack(side="left")
        self.comma_pause = tk.IntVar(value=90)
        ttk.Scale(row4, from_=0, to=600, variable=self.comma_pause, orient="horizontal")\
            .pack(side="left", fill="x", expand=True, padx=10)
        self.c_lbl = ttk.Label(row4, text="90 ms"); self.c_lbl.pack(side="left")
        self.comma_pause.trace_add("write", lambda *_: self.c_lbl.config(text=f"{self.comma_pause.get()} ms"))

        row5 = ttk.Frame(ctl); row5.pack(fill="x", **pad)
        ttk.Label(row5, text="Pause after .!? (ms):").pack(side="left")
        self.sentence_pause = tk.IntVar(value=220)
        ttk.Scale(row5, from_=0, to=1200, variable=self.sentence_pause, orient="horizontal")\
            .pack(side="left", fill="x", expand=True, padx=10)
        self.s_lbl = ttk.Label(row5, text="220 ms"); self.s_lbl.pack(side="left")
        self.sentence_pause.trace_add("write", lambda *_: self.s_lbl.config(text=f"{self.sentence_pause.get()} ms"))

        # Prep: countdown + minimize
        row6 = ttk.Frame(ctl); row6.pack(fill="x", **pad)
        self.auto_minimize = tk.BooleanVar(value=True)
        ttk.Checkbutton(row6, text="Auto-minimize while typing", variable=self.auto_minimize)\
            .pack(side="left")
        ttk.Label(row6, text="Countdown (s):").pack(side="left", padx=(20, 6))
        self.countdown = tk.IntVar(value=3)
        ttk.Spinbox(row6, from_=0, to=10, textvariable=self.countdown, width=5)\
            .pack(side="left")

        # Buttons
        btns = ttk.Frame(self.root); btns.pack(fill="x", **pad)
        self.start_btn  = ttk.Button(btns, text="Start",  command=self.start)
        self.pause_btn  = ttk.Button(btns, text="Pause",  command=self.pause,  state="disabled")
        self.resume_btn = ttk.Button(btns, text="Resume", command=self.resume, state="disabled")
        self.stop_btn   = ttk.Button(btns, text="Stop",   command=self.stop,   state="disabled")
        self.clear_btn  = ttk.Button(btns, text="Clear",  command=self.clear)
        for b in (self.start_btn, self.pause_btn, self.resume_btn, self.stop_btn, self.clear_btn):
            b.pack(side="left", padx=6)

        # Progress + status
        pf = ttk.Frame(self.root); pf.pack(fill="x", **pad)
        self.progress = ttk.Progressbar(pf, orient="horizontal", mode="determinate", maximum=100)
        self.progress.pack(fill="x", expand=True, side="left", padx=(0,10))
        self.status = ttk.Label(pf, text="Idle"); self.status.pack(side="left")

        ttk.Label(
            self.root,
            text="Tip: Move mouse to TOP-LEFT to abort. Hotkeys (if enabled): Ctrl+Alt+P pause/resume, Ctrl+Alt+S stop.",
            foreground="#666"
        ).pack(anchor="w", padx=12, pady=(0,10))

        # Cache own window handle (HWND)
        try:
            self.own_hwnd = self.root.winfo_id()
        except Exception:
            self.own_hwnd = None

    def _bind_hotkeys(self):
        if not KEYBOARD_AVAILABLE:
            return
        try:
            keyboard.add_hotkey("ctrl+alt+p", lambda: self._toggle_pause())
            keyboard.add_hotkey("ctrl+alt+s", lambda: self.stop())
        except Exception:
            pass  # non-fatal

    # ---------------------- BUTTONS ----------------------

    def start(self):
        if self.is_running or self.waiting_for_click:
            messagebox.showinfo("Already in progress", "A typing session or click-wait is already in progress.")
            return

        txt = self.text_area.get("1.0", "end-1c")
        if not txt.strip():
            messagebox.showwarning("No text", "Please paste text first.")
            return

        self.source_text = txt
        if self.index >= len(txt):
            self.index = 0

        self.stop_event.clear()
        self.pause_event.clear()
        self.is_running = True
        self._set_btns(typing=True, paused=False)

        cd = clamp(int(self.countdown.get()), 0, 10)
        if cd > 0:
            self._countdown(cd, lambda: self._begin_wait_for_click(kind="start"))
        else:
            self._begin_wait_for_click(kind="start")

    def pause(self):
        # Cancels wait-for-click or pauses live typing
        if not (self.is_running or self.waiting_for_click):
            return

        if self.waiting_for_click:
            self.waiting_for_click = False
            self.status.config(text="Paused")
        else:
            self.pause_event.set()
            self.status.config(text="Paused")

        self._set_btns(typing=True, paused=True)
        try:
            self.root.deiconify()
        except Exception:
            pass

    def resume(self):
        """Resume from checkpoint — waits for a new click, then continues typing."""
        if not self.is_running:
            messagebox.showinfo("Not running", "No typing session to resume.")
            return

        if not self.pause_event.is_set():
            self.status.config(text="Already typing…")
            return

        # Clear pause and prepare to resume
        self.pause_event.clear()
        self.stop_event.clear()
        self.status.config(text="Preparing to resume…")
        self._set_btns(typing=True, paused=False)

        cd = clamp(int(self.countdown.get()), 0, 10)
        if cd > 0:
            self._countdown(cd, lambda: self._begin_wait_for_click(kind="resume"))
        else:
            self._begin_wait_for_click(kind="resume")

    def _begin_wait_for_click(self, kind: str):
        """
        Wait indefinitely until user clicks in a window that isn't this app.
        After a valid click, bring that window to foreground and start/resume typing.
        """
        self.waiting_for_click = True
        msg = "🖱️ Click where you want to start typing…" if kind == "start" else "🖱️ Click where you want to resume typing…"
        self.status.config(text=msg)
        self._set_btns(typing=True, paused=False)

        if self.auto_minimize.get():
            self._minimize()

        try:
            self.own_hwnd = self.root.winfo_id()
        except Exception:
            self.own_hwnd = None

        def waiter():
            down_last = False
            click_hwnd = None
            while not self.stop_event.is_set():
                down = is_left_button_down()
                if down and not down_last:
                    try:
                        fg = GetForegroundWindow()
                    except Exception:
                        fg = None
                    if fg and self.own_hwnd and fg != self.own_hwnd:
                        click_hwnd = fg
                elif not down and down_last and click_hwnd:
                    # User released click in another window
                    self.waiting_for_click = False
                    success = False
                    for _ in range(3):
                        try:
                            # Simulate Alt key to unlock focus restriction
                            user32.keybd_event(0x12, 0, 0, 0)
                            user32.keybd_event(0x12, 0, 2, 0)
                            user32.ShowWindow(click_hwnd, 9)
                            user32.SetForegroundWindow(click_hwnd)
                            time.sleep(0.15)
                            if GetForegroundWindow() == click_hwnd:
                                success = True
                                break
                        except Exception:
                            pass
                        time.sleep(0.1)

                    if not success:
                        self.root.after(0, lambda: (
                            self.status.config(text="❌ Could not activate target window."),
                            self._set_btns(False, False),
                            self.root.deiconify()
                        ))
                        return

                    # Save and launch typing thread
                    self.typing_target_hwnd = click_hwnd
                    self.root.after(0, self._start_typing_thread)
                    return

                down_last = down
                time.sleep(0.02)

        threading.Thread(target=waiter, daemon=True).start()
    
    def stop(self):
        self._stop_internal(user=True)

    def clear(self):
        if self.is_running or self.waiting_for_click:
            if not messagebox.askyesno("Typing in progress", "Stop typing and clear everything?"):
                return
            self._stop_internal(user=True)
        self.text_area.delete("1.0", "end")
        self.index = 0
        self.progress["value"] = 0
        self.status.config(text="Cleared")
        self._set_btns(typing=False, paused=False)

    # ---------------------- CLICK WAITER ----------------------

    def _begin_wait_for_click(self, kind: str):
        """
        Wait indefinitely until user clicks in a window that isn't this app.
        Only after a valid click-release, confirm focus and start typing.
        """
        self.waiting_for_click = True
        self.status.config(
            text="🖱️ Click in the window where you want typing to begin..."
            if kind == "start" else
            "🖱️ Click in the window where you want to resume typing..."
        )
        self._set_btns(typing=True, paused=False)

        if self.auto_minimize.get():
            self._minimize()

        try:
            self.own_hwnd = self.root.winfo_id()
        except Exception:
            self.own_hwnd = None

        def waiter():
            down_last = False
            click_hwnd = None

            while not self.stop_event.is_set():
                # Wait until left mouse button pressed and released outside our app
                down = is_left_button_down()

                if down and not down_last:
                    try:
                        fg = GetForegroundWindow()
                    except Exception:
                        fg = None

                    # Only record if not our own window
                    if fg and self.own_hwnd and fg != self.own_hwnd:
                        click_hwnd = fg

                elif not down and down_last and click_hwnd:
                    # Mouse released after valid press
                    self.waiting_for_click = False

                    # Try to bring that window to the front
                    success = False
                    for _ in range(3):
                        try:
                            # Simulate Alt key press/release to unlock SetForegroundWindow()
                            user32.keybd_event(0x12, 0, 0, 0)  # VK_MENU down
                            user32.keybd_event(0x12, 0, 2, 0)  # VK_MENU up
                            user32.ShowWindow(click_hwnd, 9)    # SW_RESTORE
                            user32.SetForegroundWindow(click_hwnd)
                            time.sleep(0.15)
                            if GetForegroundWindow() == click_hwnd:
                                success = True
                                break
                        except Exception:
                            pass
                        time.sleep(0.1)

                    if not success:
                        self.root.after(0, lambda: (
                            self.status.config(text="❌ Could not activate target window."),
                            self._set_btns(False, False),
                            self.root.deiconify()
                        ))
                        return

                    # Save and launch typing thread
                    self.typing_target_hwnd = click_hwnd
                    self.root.after(0, self._start_typing_thread)
                    return

                down_last = down
                time.sleep(0.02)

        threading.Thread(target=waiter, daemon=True).start()

    def _start_typing_thread(self):
        """Ensure target window is foreground, then start typing worker."""
        if not self.typing_target_hwnd:
            self.status.config(text="⚠️ No target window selected.")
            self._set_btns(False, False)
            return

        # Verify focus again before typing
        fg = GetForegroundWindow()
        if fg != self.typing_target_hwnd:
            try:
                user32.SetForegroundWindow(self.typing_target_hwnd)
                time.sleep(0.2)
            except Exception:
                pass

        fg = GetForegroundWindow()
        if fg != self.typing_target_hwnd:
            self.status.config(text="⚠️ Typing target not focused. Aborted.")
            self._set_btns(False, False)
            self.is_running = False
            return

        self.status.config(text="Typing…")
        time.sleep(0.2)
        self.typing_thread = threading.Thread(target=self._worker, daemon=True)
        self.typing_thread.start()

    def _start_typing_thread(self):
        """Start the typing worker thread after a valid click target is set."""
        if not self.typing_target_hwnd:
            self.status.config(text="⚠️ No valid target window selected.")
            self._set_btns(False, False)
            self.is_running = False
            return

        # Final verification of focus before typing
        fg = GetForegroundWindow()
        if fg != self.typing_target_hwnd:
            try:
                user32.SetForegroundWindow(self.typing_target_hwnd)
                time.sleep(0.2)
            except Exception:
                pass

        if GetForegroundWindow() != self.typing_target_hwnd:
            self.status.config(text="⚠️ Target window not focused. Aborted.")
            self._set_btns(False, False)
            self.is_running = False
            return

        # Start typing now
        self.status.config(text="⌨️ Typing started...")
        self.typing_thread = threading.Thread(target=self._worker, daemon=True)
        self.typing_thread.start()

    # ---------------------- TYPING START/WORKER ----------------------

    def _start_typing_thread(self):
        """Start worker thread; assumes target hwnd already captured."""
        # If auto-minimized, keep minimized; otherwise don't touch
        self.status.config(text="Typing…")
        self.typing_thread = threading.Thread(target=self._worker, daemon=True)
        self.typing_thread.start()

    def _worker(self):
        try:
            total = len(self.source_text)
            start = time.time()
            last_ui = 0.0
            min_delay = 0.01

            while self.index < total and not self.stop_event.is_set():
                # Auto-pause on focus change (if we know our target)
                try:
                    fg = GetForegroundWindow()
                    if self.typing_target_hwnd and fg != self.typing_target_hwnd:
                        self.pause_event.set()
                        self.root.after(0, lambda: (self.status.config(text="Auto-Paused (focus lost)"),
                                                     self._set_btns(typing=True, paused=True)))
                        time.sleep(0.2)
                        continue
                except Exception:
                    pass

                if self.pause_event.is_set():
                    time.sleep(0.05)
                    continue

                ch = self.source_text[self.index]

                # Per-char delay (CPS), with jitter
                cps = self._cps()
                base = 1.0 / float(cps)
                jitter_s = clamp(self.jitter.get(), 0, 150) / 1000.0
                delay = clamp(base + random.uniform(-jitter_s, jitter_s), min_delay, 5.0)

                # Type character
                if ch == "\r":
                    self.index += 1
                    continue
                elif ch == "\n":
                    pyautogui.press("enter")
                elif ch == "\t":
                    pyautogui.press("tab")
                else:
                    pyautogui.write(ch, interval=0)

                self.index += 1

                # Human cadence extras
                extra = 0.0
                if ch in (" ", "\t"):
                    extra += self.word_delay.get() / 1000.0
                if ch in (",", ";"):
                    extra += self.comma_pause.get() / 1000.0
                if ch in (".", "!", "?"):
                    extra += self.sentence_pause.get() / 1000.0

                safe_sleep(delay + extra, self.stop_event, self.pause_event)

                # UI updates (progress + ETA), throttle to ~10 Hz
                now = time.time()
                if now - last_ui >= 0.1:
                    last_ui = now
                    self._update_ui(self.index, total, start, cps)

            if self.stop_event.is_set():
                self._on_stopped()
            elif self.index >= total:
                self._on_completed()

        except pyautogui.FailSafeException:
            self._on_abort_failsafe()
        except Exception as e:
            self._on_error(e)

    # ---------------------- HELPERS ----------------------

    def _update_speed_label(self):
        mode = self.speed_mode.get()
        val = float(self.speed_var.get())
        if mode == "WPM":
            cps = (val * self.AVG_CHARS_PER_WORD) / 60.0
            self.speed_label.config(text=f"{int(val)} WPM (~{cps:.2f} CPS)")
        else:
            wpm = (val * 60.0) / self.AVG_CHARS_PER_WORD
            self.speed_label.config(text=f"{val:.1f} CPS (~{int(wpm)} WPM)")

    def _cps(self) -> float:
        v = float(self.speed_var.get())
        if self.speed_mode.get() == "WPM":
            return clamp((v * self.AVG_CHARS_PER_WORD) / 60.0, 1.0, 30.0)
        return clamp(v, 1.0, 30.0)

    def _countdown(self, n, then):
        if n <= 0:
            then(); return
        self.status.config(text=f"Starting in {n}…")
        self.root.after(1000, lambda: self._countdown(n - 1, then))

    def _update_ui(self, cur, total, start_time, cps):
        pct = 0.0 if total == 0 else (cur / total) * 100.0
        rem_chars = max(0, total - cur)
        rem_secs = rem_chars / max(0.1, cps)
        mins, secs = divmod(int(rem_secs), 60)
        eta = f"{mins}m {secs}s" if mins else f"{secs}s"
        self.root.after(0, lambda: (
            self.progress.config(value=pct),
            self.status.config(text=f"Typing… {pct:5.1f}% | ETA {eta}")
        ))

    def _set_btns(self, typing, paused):
        self.start_btn.config(state="disabled" if typing else "normal")
        self.pause_btn.config(state="normal" if typing and not paused else "disabled")
        self.resume_btn.config(state="normal" if typing and paused else "disabled")
        self.stop_btn.config(state="normal" if typing else "disabled")
        self.clear_btn.config(state="disabled" if typing else "normal")

    def _toggle_pause(self):
        if not (self.is_running or self.waiting_for_click):
            return
        if self.waiting_for_click:
            self.pause()  # cancels the wait, keeps checkpoint
            return
        if self.pause_event.is_set():
            self.resume()
        else:
            self.pause()

    def _minimize(self):
        try:
            self.root.iconify()
        except Exception:
            pass

    # ---------------------- STATE HANDLERS ----------------------

    def _stop_internal(self, user: bool):
        # Cancel wait-for-click
        self.waiting_for_click = False

        # Stop worker
        self.stop_event.set()
        self.pause_event.clear()
        self.is_running = False
        self._set_btns(typing=False, paused=False)
        self.status.config(text="Stopped" if user else "Aborted")
        try:
            self.root.deiconify()
        except Exception:
            pass

    def _on_stopped(self):
        self.root.after(0, lambda: (
            self._set_btns(False, False),
            self.status.config(text="Stopped"),
            self.root.deiconify()
        ))

    def _on_completed(self):
        self.root.after(0, lambda: (
            setattr(self, "is_running", False),
            setattr(self, "index", 0),
            self._set_btns(False, False),
            self.status.config(text="Completed"),
            self.root.deiconify()
        ))

    def _on_abort_failsafe(self):
        self.root.after(0, lambda: (
            self._set_btns(False, False),
            self.status.config(text="Aborted (FailSafe)"),
            self.root.deiconify()
        ))

    def _on_error(self, e: Exception):
        self.root.after(0, lambda: (
            self._set_btns(False, False),
            self.status.config(text="Error"),
            messagebox.showerror("Error while typing", f"{type(e).__name__}: {e}"),
            self.root.deiconify()
        ))


# ---------------------- MAIN ENTRY ----------------------

def setup_dpi():
    """High-DPI fix for Windows 10/11 (prevents tiny UI on 125–250% scale)."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

def main():
    root = tk.Tk()
    try:
        style = ttk.Style()
        style.theme_use("vista")
        root.call("tk", "scaling", 1.0)
    except Exception:
        pass
    app = AutoTyperApp(root)
    root.mainloop()

if __name__ == "__main__":
    if sys.platform.startswith("win"):
        import multiprocessing
        multiprocessing.freeze_support()
        setup_dpi()
    main()