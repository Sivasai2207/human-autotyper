import sys
import time
import random
import threading
import ctypes
import tkinter as tk
from tkinter import ttk, messagebox
import pyautogui
from typing import Callable

pyautogui.FAILSAFE = True  # Fail-safe abort on top-left mouse move
pyautogui.PAUSE = 0        # Disable PyAutoGUI's built-in delay

# Optional system-wide hotkeys (requires 'keyboard' library)
try:
    import keyboard
    KEYBOARD_AVAILABLE = True
except ImportError:
    KEYBOARD_AVAILABLE = False

# ---------------------- WINDOWS HELPERS ----------------------
user32 = ctypes.windll.user32
GetForegroundWindow = user32.GetForegroundWindow
GetAsyncKeyState = user32.GetAsyncKeyState
VK_LBUTTON = 0x01  # Virtual key code for Left Mouse Button

def is_left_button_down() -> bool:
    """Check if left mouse button is currently pressed."""
    # GetAsyncKeyState returns 0x8000 if key is down (bit 15 set)
    return (GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0

# ---------------------- UTILITIES ----------------------
def clamp(val, lo, hi) -> float:
    """Clamp a value between a lower and upper bound."""
    return max(lo, min(hi, val))

def safe_sleep(seconds: float, stop_event: threading.Event, pause_event: threading.Event, quantum: float = 0.02):
    """Sleep in tiny intervals to allow responsive pause/stop handling."""
    end_time = time.time() + max(0.0, seconds)
    while time.time() < end_time:
        if stop_event.is_set() or pause_event.is_set():
            return
        time.sleep(min(quantum, end_time - time.time()))

# ---------------------- MAIN APP ----------------------
class AutoTyperApp:
    AVG_CHARS_PER_WORD = 5.0  # For WPM → CPS conversion

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Human-like Auto Typer for Windows")
        self.root.geometry("980x720")
        self.root.minsize(940, 680)
        self.root.option_add("*Font", ("Segoe UI", 11))

        # State variables
        self.source_text = ""
        self.index = 0  # Current position in text
        self.typing_thread = None  # Thread handling typing
        self.stop_event = threading.Event()  # Stop flag
        self.pause_event = threading.Event()  # Pause flag
        self.is_running = False  # Typing session active?
        self.waiting_for_click = False  # Waiting for user to click target window?

        # Window handles (HWND)
        self.own_hwnd = None  # Handle to this app's window
        self.typing_target_hwnd = None  # Handle to target window (where typing occurs)

        # UI setup
        self._build_ui()
        self._bind_hotkeys()
        self.text_area.focus_set()  # Focus text area initially

    # ---------------------- UI SETUP ----------------------
    def _build_ui(self):
        pad = {"padx": 12, "pady": 6}

        # Instruction label
        ttk.Label(
            self.root,
            text="Paste text below. Click 'Start' → wait for click in target window to begin typing."
        ).pack(anchor="w", **pad)

        # Text input area (with scroll)
        text_frame = ttk.Frame(self.root)
        text_frame.pack(fill="both", expand=True, **pad)
        self.text_area = tk.Text(
            text_frame, wrap="word", undo=True, font=("Consolas", 12), height=14
        )
        self.text_area.pack(side="left", fill="both", expand=True)
        scroll_bar = ttk.Scrollbar(text_frame, orient="vertical", command=self.text_area.yview)
        self.text_area.configure(yscrollcommand=scroll_bar.set)
        scroll_bar.pack(side="right", fill="y")

        # Typing Controls Frame
        controls_frame = ttk.LabelFrame(self.root, text="Typing Controls")
        controls_frame.pack(fill="x", **pad)

        # Speed Mode (WPM/CPS)
        speed_frame = ttk.Frame(controls_frame)
        speed_frame.pack(fill="x", **pad)
        
        mode_box = ttk.Frame(speed_frame)
        mode_box.pack(side="left", padx=(0, 12))
        ttk.Label(mode_box, text="Speed mode:").pack(anchor="w")
        
        self.speed_mode = tk.StringVar(value="WPM")
        mode_btns = ttk.Frame(mode_box)
        mode_btns.pack(anchor="w")
        ttk.Radiobutton(
            mode_btns, text="WPM", variable=self.speed_mode, value="WPM",
            command=self._update_speed_label
        ).pack(side="left", padx=(0, 6))
        ttk.Radiobutton(
            mode_btns, text="CPS", variable=self.speed_mode, value="CPS",
            command=self._update_speed_label
        ).pack(side="left")

        # Speed slider + label
        speed_details = ttk.Frame(speed_frame)
        speed_details.pack(side="left", fill="x", expand=True)
        ttk.Label(speed_details, text="Speed:").pack(side="left")
        self.speed_var = tk.DoubleVar(value=50.0)  # Default: 50 WPM
        self.speed_scale = ttk.Scale(
            speed_details, from_=10, to=160, variable=self.speed_var,
            orient="horizontal", command=lambda _: self._update_speed_label()
        )
        self.speed_scale.pack(side="left", fill="x", expand=True, padx=10)
        self.speed_label = ttk.Label(speed_details, text="")
        self.speed_label.pack(side="left")
        self._update_speed_label()  # Initialize label

        # Character jitter (±ms)
        jitter_frame = ttk.Frame(controls_frame)
        jitter_frame.pack(fill="x", **pad)
        ttk.Label(jitter_frame, text="Character jitter (±ms):").pack(side="left")
        self.jitter = tk.IntVar(value=35)  # Default: ±35ms
        ttk.Scale(
            jitter_frame, from_=0, to=150, variable=self.jitter,
            orient="horizontal"
        ).pack(side="left", fill="x", expand=True, padx=10)
        self.jit_lbl = ttk.Label(jitter_frame, text="±35 ms")
        self.jit_lbl.pack(side="left")
        self.jitter.trace_add("write", lambda *_: self.jit_lbl.config(
            text=f"±{self.jitter.get()} ms"
        ))

        # Delay between words (ms)
        word_delay_frame = ttk.Frame(controls_frame)
        word_delay_frame.pack(fill="x", **pad)
        ttk.Label(word_delay_frame, text="Delay between words (ms):").pack(side="left")
        self.word_delay = tk.IntVar(value=40)  # Default: 40ms
        ttk.Scale(
            word_delay_frame, from_=0, to=300, variable=self.word_delay,
            orient="horizontal"
        ).pack(side="left", fill="x", expand=True, padx=10)
        self.w_lbl = ttk.Label(word_delay_frame, text="40 ms")
        self.w_lbl.pack(side="left")
        self.word_delay.trace_add("write", lambda *_: self.w_lbl.config(
            text=f"{self.word_delay.get()} ms"
        ))

        # Pause after commas/semicolons (ms)
        comma_pause_frame = ttk.Frame(controls_frame)
        comma_pause_frame.pack(fill="x", **pad)
        ttk.Label(comma_pause_frame, text="Pause after , ; (ms):").pack(side="left")
        self.comma_pause = tk.IntVar(value=90)  # Default: 90ms
        ttk.Scale(
            comma_pause_frame, from_=0, to=600, variable=self.comma_pause,
            orient="horizontal"
        ).pack(side="left", fill="x", expand=True, padx=10)
        self.c_lbl = ttk.Label(comma_pause_frame, text="90 ms")
        self.c_lbl.pack(side="left")
        self.comma_pause.trace_add("write", lambda *_: self.c_lbl.config(
            text=f"{self.comma_pause.get()} ms"
        ))

        # Pause after sentences (ms)
        sentence_pause_frame = ttk.Frame(controls_frame)
        sentence_pause_frame.pack(fill="x", **pad)
        ttk.Label(sentence_pause_frame, text="Pause after .!? (ms):").pack(side="left")
        self.sentence_pause = tk.IntVar(value=220)  # Default: 220ms
        ttk.Scale(
            sentence_pause_frame, from_=0, to=1200, variable=self.sentence_pause,
            orient="horizontal"
        ).pack(side="left", fill="x", expand=True, padx=10)
        self.s_lbl = ttk.Label(sentence_pause_frame, text="220 ms")
        self.s_lbl.pack(side="left")
        self.sentence_pause.trace_add("write", lambda *_: self.s_lbl.config(
            text=f"{self.sentence_pause.get()} ms"
        ))

        # Auto-minimize + Countdown
        prep_frame = ttk.Frame(controls_frame)
        prep_frame.pack(fill="x", **pad)
        self.auto_minimize = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            prep_frame, text="Auto-minimize while typing", variable=self.auto_minimize
        ).pack(side="left")
        
        ttk.Label(prep_frame, text="Countdown (s):").pack(side="left", padx=(20, 6))
        self.countdown = tk.IntVar(value=3)  # Default: 3s countdown
        ttk.Spinbox(
            prep_frame, from_=0, to=10, textvariable=self.countdown,
            width=5
        ).pack(side="left")

        # Action Buttons
        btns_frame = ttk.Frame(self.root)
        btns_frame.pack(fill="x", **pad)
        self.start_btn = ttk.Button(btns_frame, text="Start", command=self.start)
        self.pause_btn = ttk.Button(btns_frame, text="Pause", command=self.pause, state="disabled")
        self.resume_btn = ttk.Button(btns_frame, text="Resume", command=self.resume, state="disabled")
        self.stop_btn = ttk.Button(btns_frame, text="Stop", command=self.stop, state="disabled")
        self.clear_btn = ttk.Button(btns_frame, text="Clear", command=self.clear)
        
        # Pack buttons with spacing
        for btn in (self.start_btn, self.pause_btn, self.resume_btn, self.stop_btn, self.clear_btn):
            btn.pack(side="left", padx=6)

        # Progress Bar + Status Label
        progress_frame = ttk.Frame(self.root)
        progress_frame.pack(fill="x", **pad)
        self.progress = ttk.Progressbar(
            progress_frame, orient="horizontal", mode="determinate", maximum=100
        )
        self.progress.pack(fill="x", expand=True, side="left", padx=(0, 10))
        self.status = ttk.Label(progress_frame, text="Idle")
        self.status.pack(side="left")

        # Tip label (gray text)
        ttk.Label(
            self.root, text="Tip: Move mouse to TOP-LEFT to abort. Hotkeys (if enabled): Ctrl+Alt+P (pause/resume), Ctrl+Alt+S (stop)",
            foreground="#666"
        ).pack(anchor="w", padx=12, pady=(0, 10))

        # Cache this app's window handle (HWND) as integer
        try:
            hwnd_val = self.root.winfo_id()
            if isinstance(hwnd_val, str):
                # winfo_id() returns hex string like '0x123456', convert to int
                self.own_hwnd = int(hwnd_val, 16)
            else:
                # Assume it's already an integer
                self.own_hwnd = int(hwnd_val)
        except (ValueError, TypeError):
            self.own_hwnd = None

    # ---------------------- HOTKEY BINDING ----------------------
    def _bind_hotkeys(self):
        if not KEYBOARD_AVAILABLE:
            return
        try:
            # Ctrl+Alt+P: Pause/Resume
            keyboard.add_hotkey("ctrl+alt+p", lambda: self._toggle_pause())
            # Ctrl+Alt+S: Stop
            keyboard.add_hotkey("ctrl+alt+s", lambda: self.stop())
        except Exception as e:
            print(f"Hotkey setup error: {e}")  # Non-critical

    # ---------------------- BUTTON COMMANDS ----------------------
    def start(self):
        """Start typing session: validate text, reset state, trigger click-wait."""
        if self.is_running or self.waiting_for_click:
            messagebox.showinfo("Already active", "A typing session or click-wait is already in progress.")
            return
        
        # Get text from input area
        txt = self.text_area.get("1.0", "end-1c").strip()
        if not txt:
            messagebox.showwarning("No text", "Please paste text first.")
            return
        self.source_text = txt
        self.index = 0  # Reset to start of text

        # Reset flags and UI
        self.stop_event.clear()
        self.pause_event.set() # Initially set pause event to prevent typing before click
        self.is_running = True
        self._set_btns(typing=True, paused=True) # Set buttons to paused state
        self.status.config(text="Ready to start (click target window)...")

        # Start countdown (if enabled), then wait for click
        cd = clamp(self.countdown.get(), 0, 10)
        if cd > 0:
            self._countdown(cd, lambda: self._begin_wait_for_click(kind="start"))  # After countdown, start click-wait
        else:
            self._begin_wait_for_click(kind="start")  # No countdown: start click-wait immediately

    def pause(self):
        """Pause typing (or cancel click-wait if waiting)."""
        if not (self.is_running or self.waiting_for_click):
            return
        
        # If waiting for click, cancel wait
        if self.waiting_for_click:
            self.waiting_for_click = False
            self.status.config(text="Paused (click-wait canceled)")
        else:
            # If typing, pause
            self.pause_event.set()
            self.status.config(text="Paused")
        
        self._set_btns(typing=True, paused=True)
        self.root.deiconify()  # Ensure window is visible

    def resume(self):
        """Resume typing (triggers click-wait if focus was lost)."""
        if not self.is_running:
            messagebox.showinfo("Not running", "No active session to resume.")
            return
        
        if not self.pause_event.is_set():
            messagebox.showinfo("Already typing", "Session is already running.")
            return
        
        # Reset pause flag and UI
        self.pause_event.clear()
        self._set_btns(typing=True, paused=False)
        self.status.config(text="Preparing to resume...")

        # If a target window is already set, try to resume directly
        if self.typing_target_hwnd:
            self.root.after(0, lambda: self._start_typing_worker_if_focused(kind="resume"))
        else:
            # Otherwise, go through the click-wait process
            cd = clamp(self.countdown.get(), 0, 10)
            if cd > 0:
                self._countdown(cd, lambda: self._begin_wait_for_click(kind="resume"))
            else:
                self._begin_wait_for_click(kind="resume")

    def stop(self):
        """Stop typing session (user-initiated)."""
        self._stop_internal(user=True)

    def clear(self):
        """Clear text and reset state."""
        if self.is_running or self.waiting_for_click:
            if not messagebox.askyesno("Typing active", "Stop current typing and clear?"):
                return
            self._stop_internal(user=True)  # Stop typing first
        
        # Reset UI and state
        self.text_area.delete("1.0", "end")
        self.index = 0
        self.progress["value"] = 0
        self.status.config(text="Cleared")
        self._set_btns(typing=False, paused=False)
        self.typing_target_hwnd = None  # Reset target window handle

    # ---------------------- CLICK-WAIT LOGIC ----------------------
    def _begin_wait_for_click(self, kind: str):
        """Wait for user to click in a target window (not this app), then start/resume typing."""
        self.waiting_for_click = True
        self.typing_target_hwnd = None  # Reset target window handle

        # Update UI
        msg = "🖱️ Click target window to start..." if kind == "start" else "🖱️ Click target window to resume..."
        self.status.config(text=msg)
        self._set_btns(typing=True, paused=True) # Set buttons to paused state while waiting for click
        if self.auto_minimize.get():
            self._minimize()  # Hide this window during click-wait

        # Refresh own window handle (in case it changed)
        try:
            hwnd_val = self.root.winfo_id()
            if isinstance(hwnd_val, str):
                self.own_hwnd = int(hwnd_val, 16)
            else:
                self.own_hwnd = int(hwnd_val)
        except (ValueError, TypeError):
            self.own_hwnd = None

        # Start click-wait thread
        def waiter():
            down_last = False  # Track previous mouse state
            click_hwnd = None  # Track potential target window

            while not self.stop_event.is_set():
                current_down = is_left_button_down()  # Check if left button is pressed now

                # Detect button press (transition from up → down)
                if current_down and not down_last:
                    # Capture foreground window on press
                    try:
                        fg = GetForegroundWindow()
                    except Exception:
                        fg = None
                    # Only record if not this app's window
                    if fg is not None and self.own_hwnd is not None and fg != self.own_hwnd:
                        click_hwnd = fg  # Store target window handle

                # Detect button release (transition from down → up) with valid target
                elif not current_down and down_last and click_hwnd is not None:
                    # User released click in a valid target window
                    self.waiting_for_click = False
                    success = False

                    # Attempt to activate target window (sometimes needs multiple tries)
                    for _ in range(3):
                        try:
                            # Simulate Alt key to unlock window focus (Windows-specific)
                            user32.keybd_event(0x12, 0, 0, 0)  # Alt down
                            user32.keybd_event(0x12, 0, 2, 0)  # Alt up
                            # Restore window and force focus
                            user32.ShowWindow(click_hwnd, 9)    # SW_RESTORE (restore if minimized)
                            user32.SetForegroundWindow(click_hwnd)
                            time.sleep(0.2)  # Wait for window to activate
                            if GetForegroundWindow() == click_hwnd:
                                success = True
                                break
                        except Exception as e:
                            print(f"Window activation error: {e}")
                            time.sleep(0.1)  # Short delay before retry

                    if not success:
                        # Activation failed: show error and reset
                        self.root.after(0, lambda: (
                            self.status.config(text="❌ Failed to activate target window."),
                            self._set_btns(typing=False, paused=False),
                            self.root.deiconify()
                        ))
                        self.is_running = False  # Abort session
                        return

                    # Save target window and start typing thread
                    self.typing_target_hwnd = click_hwnd
                    self.root.after(0, lambda: self._start_typing_worker_if_focused(kind=kind)) # Call new method
                    return  # Exit waiter thread

                # Update previous state and wait
                down_last = current_down
                time.sleep(0.02)  # Check every 20ms for responsiveness

        threading.Thread(target=waiter, daemon=True).start()

    # ---------------------- TYPING WORKER ----------------------
    def _start_typing_worker_if_focused(self, kind: str):
        """Verifies target window focus and starts the typing worker thread if focused."""
        if not self.typing_target_hwnd:
            self.root.after(0, lambda: (
                self.status.config(text="⚠️ No target window selected."),
                self._set_btns(typing=False, paused=False),
                self._on_stopped()
            ))
            self.is_running = False
            return

        # Verify target window is focused before typing
        current_fg = GetForegroundWindow()
        if current_fg != self.typing_target_hwnd:
            # Retry activation once (in case focus changed after click)
            try:
                user32.SetForegroundWindow(self.typing_target_hwnd)
                time.sleep(0.2)
            except Exception:
                pass
            current_fg = GetForegroundWindow()

        # If still not focused after attempt
        if current_fg != self.typing_target_hwnd:
            if kind == "resume":
                # If resuming and focus is lost, re-initiate click-wait
                self.root.after(0, lambda: (
                    self.pause_event.set(), # Ensure it's paused
                    self._begin_wait_for_click(kind="resume") # Re-initiate click-wait
                ))
                return
            else: # kind == "start" or other initial activation
                self.root.after(0, lambda: (
                    self.status.config(text="⚠️ Target window not focused. Aborted."),
                    self._set_btns(typing=False, paused=False),
                    self._stop_internal(user=False) # This clears self.typing_target_hwnd
                ))
                self.is_running = False
                return

        # Proceed with typing
        if kind == "start":
            self.pause_event.clear() # Clear pause event to allow typing to start
            self.status.config(text="Typing started...")
            self.typing_thread = threading.Thread(target=self._worker, daemon=True)
            self.typing_thread.start()
        elif kind == "resume":
            self.status.config(text="Typing resumed...")
            # The _worker thread will automatically pick up because pause_event was cleared in resume()
            # No need to start a new thread or explicitly resume the old one here.

    def _worker(self):
        """Main loop for typing characters with human-like delays."""
        total_chars = len(self.source_text)
        self.start_time = time.time()  # Initialize start_time as an instance variable
        last_ui_update = 0.0
        min_delay = 0.01  # Minimum delay per character (10ms)

        try:
            while self.index < total_chars and not self.stop_event.is_set():
                # Auto-pause if target window loses focus
                current_fg = GetForegroundWindow()
                if self.typing_target_hwnd and current_fg != self.typing_target_hwnd:
                    self.pause_event.set()
                    self.root.after(0, lambda: (
                        self.status.config(text="Auto-Paused (focus lost)"),
                        self._set_btns(typing=True, paused=True) # Update buttons to paused state
                    ))
                    time.sleep(0.2)  # Wait for focus to be regained
                    continue

                # Respect manual pause flag
                if self.pause_event.is_set():
                    time.sleep(0.05)  # Check pause flag every 50ms
                    continue

                # Get current character
                ch = self.source_text[self.index]

                # Handle special characters (newline, tab)
                if ch == "\r":
                    self.index += 1
                    continue
                elif ch == "\n":
                    pyautogui.press("enter")
                elif ch == "\t":
                    pyautogui.press("tab")
                else:
                    pyautogui.write(ch, interval=0)  # Type character without built-in delay

                # Advance index only after typing (handle multi-key presses like enter/tab)
                self.index += 1

                # Calculate base delay (CPS-based)
                cps = self._cps()
                base_delay = 1.0 / cps if cps > 0 else 1.0  # Delay per character (seconds)
                jitter_ms = clamp(self.jitter.get(), 0, 150)  # ± jitter (ms)
                jitter_delay = random.uniform(-jitter_ms, jitter_ms) / 1000.0  # Convert to seconds
                total_delay = base_delay + jitter_delay

                # Add human pauses after specific characters
                extra_delay = 0.0
                if ch in (" ", "\t"):  # Word separator
                    extra_delay += self.word_delay.get() / 1000.0  # Convert ms → s
                if ch in (",", ";"):  # Comma/semicolon pause
                    extra_delay += self.comma_pause.get() / 1000.0
                if ch in (".", "!", "?"):  # Sentence end pause
                    extra_delay += self.sentence_pause.get() / 1000.0

                # Wait with responsiveness (check pause/stop during delay)
                safe_sleep(total_delay + extra_delay, self.stop_event, self.pause_event, quantum=0.01)

                # Update progress bar and ETA (throttled to ~10Hz)
                now = time.time()
                if now - last_ui_update >= 0.1:
                    last_ui_update = now
                    self._update_ui()

            # Handle completion or stop
            if self.stop_event.is_set():
                self._on_stopped()
            else:
                self._on_completed()

        except pyautogui.FailSafeException:
            self._on_abort_failsafe()
        except Exception as e:
            self._on_error(e)
        finally:
            self.typing_thread = None  # Clear thread reference

    # ---------------------- HELPER METHODS ----------------------
    def _update_speed_label(self):
        """Update speed label with WPM/CPS conversion."""
        mode = self.speed_mode.get()
        speed_val = self.speed_var.get()

        if mode == "WPM":
            cps = (speed_val * self.AVG_CHARS_PER_WORD) / 60.0
            self.speed_label.config(text=f"{int(speed_val)} WPM (~{cps:.2f} CPS)")
        else:
            wpm = (speed_val * 60.0) / self.AVG_CHARS_PER_WORD
            self.speed_label.config(text=f"{speed_val:.1f} CPS (~{int(wpm)} WPM)")

    def _cps(self) -> float:
        """Convert speed (WPM/CPS) to characters per second (CPS)."""
        speed_val = self.speed_var.get()
        mode = self.speed_mode.get()

        if mode == "WPM":
            cps = (speed_val * self.AVG_CHARS_PER_WORD) / 60.0
        else:
            cps = speed_val  # Direct CPS input
        
        return clamp(cps, 1.0, 30.0)  # Clamp to 1-30 CPS (reasonable typing speed)

    def _countdown(self, remaining: int, on_complete: Callable):
        """Show countdown timer and trigger on_complete when finished."""
        if remaining <= 0:
            on_complete()  # Trigger next step (click-wait)
            return
        
        # Update status label with countdown
        self.status.config(text=f"Starting in {remaining}...")
        # Schedule next countdown tick after 1 second
        self.root.after(1000, lambda: self._countdown(remaining - 1, on_complete))

    def _update_ui(self):
        """Update progress bar and ETA display."""
        total = len(self.source_text)
        current = self.index
        pct_complete = (current / total) * 100 if total > 0 else 0.0
        self.progress["value"] = pct_complete

        # Calculate ETA
        elapsed = time.time() - self.start_time
        if total == 0:
            eta = "N/A"
        else:
            chars_remaining = total - current
            cps = self._cps()
            if cps <= 0:
                eta = "N/A"
            else:
                secs_remaining = chars_remaining / cps
                mins, secs = divmod(int(secs_remaining), 60)
                eta = f"{mins}m {secs}s" if mins else f"{secs}s"
        
        self.status.config(text=f"Typing... {pct_complete:5.1f}% | ETA {eta}")

    def _set_btns(self, typing: bool, paused: bool):
        """Enable/disable buttons based on current state."""
        self.start_btn.config(state="disabled" if typing else "normal")
        self.pause_btn.config(state="normal" if typing and not paused else "disabled")
        self.resume_btn.config(state="normal" if typing and paused else "disabled")
        self.stop_btn.config(state="normal" if typing else "disabled")
        self.clear_btn.config(state="disabled" if typing else "normal")

    def _toggle_pause(self):
        """Toggle pause state (called by hotkey)."""
        if not (self.is_running or self.waiting_for_click):
            return
        if self.waiting_for_click:
            self.pause()  # Cancel click-wait if waiting
            return
        if self.pause_event.is_set():
            self.resume()
        else:
            self.pause()

    def _minimize(self):
        """Minimize this app's window."""
        try:
            self.root.iconify()
        except Exception:
            pass

    # ---------------------- STATE HANDLERS ----------------------
    def _stop_internal(self, user: bool):
        """Abort typing session (internal use)."""
        self.waiting_for_click = False
        self.stop_event.set()
        self.pause_event.clear()
        self.is_running = False
        self.typing_target_hwnd = None
        self._set_btns(typing=False, paused=False)
        self.status.config(text="Stopped" if user else "Aborted")
        self.root.deiconify()  # Ensure window is visible after stop

    def _on_stopped(self):
        """Handle session stop (user-initiated or error)."""
        self.root.after(0, lambda: (
            self._set_btns(typing=False, paused=False),
            self.status.config(text="Stopped"),
            self.root.deiconify()
        ))
        self.typing_target_hwnd = None  # Reset target window

    def _on_completed(self):
        """Handle successful completion of typing session."""
        self.root.after(0, lambda: (
            self._set_btns(typing=False, paused=False),
            self.status.config(text="Completed"),
            self.root.deiconify()
        ))
        self.index = 0  # Reset to start for next session
        self.typing_target_hwnd = None  # Reset target window

    def _on_abort_failsafe(self):
        """Handle fail-safe abort (mouse moved to top-left)."""
        self.root.after(0, lambda: (
            self._set_btns(typing=False, paused=False),
            self.status.config(text="Aborted (FailSafe)"),
            self.root.deiconify()
        ))
        self.stop_event.set()  # Ensure stop is triggered
        self.is_running = False
        self.typing_target_hwnd = None

    def _on_error(self, e: Exception):
        """Handle unexpected errors during typing."""
        self.root.after(0, lambda: (
            self._set_btns(typing=False, paused=False),
            self.status.config(text="Error"),
            messagebox.showerror("Typing Error", f"An error occurred: {str(e)}"),
            self.root.deiconify()
        ))
        self.is_running = False
        self.typing_target_hwnd = None

# ---------------------- DPI FIX FOR WINDOWS ----------------------
def setup_dpi():
    """Fix high-DPI scaling for Windows 10/11."""
    try:
        # Set process DPI awareness to system-aware (Windows 10+)
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        # Fallback for older Windows versions
        ctypes.windll.shcore.SetProcessDpiAwareness(1)

# ---------------------- MAIN EXECUTION ----------------------
def main():
    root = tk.Tk()
    setup_dpi()  # Apply DPI scaling fix
    try:
        # Apply modern Windows theme (vista)
        style = ttk.Style()
        style.theme_use("vista")
        root.call("tk", "scaling", 1.0)  # Override scaling if needed
    except Exception:
        pass  # Fallback to default theme if theme not available
    app = AutoTyperApp(root)
    root.mainloop()

if __name__ == "__main__":
    if sys.platform.startswith("win"):
        import multiprocessing
        multiprocessing.freeze_support()  # Required for PyInstaller on Windows
        setup_dpi()
    main()