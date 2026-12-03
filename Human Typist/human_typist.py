import math
import random
import re
import threading
import tkinter as tk
from collections.abc import Callable, Iterator
from tkinter import ttk

from pynput.keyboard import Controller, Key
from Xlib import X, XK, display


def build_keyboard_neighbors() -> dict[str, tuple[str, ...]]:
    rows = (("qwertyuiop", 0.0), ("asdfghjkl", 0.25), ("zxcvbnm", 0.75))
    positions: dict[str, tuple[float, int]] = {}
    for row_index, (letters, offset) in enumerate(rows):
        for column, letter in enumerate(letters):
            positions[letter] = (column + offset, row_index)

    return {
        letter: tuple(
            candidate
            for candidate, (x, y) in positions.items()
            if candidate != letter
            and math.hypot(x - positions[letter][0], y - positions[letter][1]) <= 1.35
        )
        for letter in positions
    }


KEYBOARD_NEIGHBORS = build_keyboard_neighbors()
BACKSPACE_TOKEN_PATTERN = re.compile(r"\(&backspace\)", re.IGNORECASE)
LEADING_SPACE_GROUP_PATTERN = re.compile(r"(?m)^(?: {4})+")


def iter_typing_actions(text: str) -> Iterator[tuple[str, str]]:
    position = 0
    for match in BACKSPACE_TOKEN_PATTERN.finditer(text):
        yield from (("text", character) for character in text[position : match.start()])
        yield ("key", "backspace")
        position = match.end()
    yield from (("text", character) for character in text[position:])


def convert_leading_spaces_to_tabs(text: str) -> str:
    return LEADING_SPACE_GROUP_PATTERN.sub(
        lambda match: "\t" * (len(match.group()) // 4),
        text,
    )


class HumanTypist:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Human Typist")
        self.root.geometry("680x700")
        self.root.minsize(520, 560)

        self.wpm_var = tk.DoubleVar(value=60)
        self.typo_var = tk.DoubleVar(value=3)
        self.pause_chance_var = tk.DoubleVar(value=10)
        self.pause_length_var = tk.DoubleVar(value=1.3)
        self.use_ide_autoindent_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(
            value="Ready. Press Alt+X to type and Alt+Z to stop."
        )
        self.stop_event = threading.Event()
        self.typing_active = False
        self.closing = False

        self._build_ui()
        self.hotkey_listener: threading.Thread | None = None
        self._start_x11_hotkey()
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Text to type").pack(anchor="w")
        ttk.Label(frame, text="Use (&backspace) to send a Backspace key.").pack(anchor="w")
        text_frame = ttk.Frame(frame)
        text_frame.pack(fill="both", expand=True, pady=(6, 14))

        self.text_box = tk.Text(text_frame, wrap="word", height=12, undo=True)
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=self.text_box.yview)
        self.text_box.configure(yscrollcommand=scrollbar.set)
        self.text_box.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Type now (Alt+X)", command=self.start_typing).pack(side="left")
        ttk.Button(buttons, text="Stop", command=self.stop_typing).pack(side="left", padx=(8, 0))
        ttk.Button(
            buttons,
            text="Convert leading spaces to tabs",
            command=self.convert_indentation,
        ).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(
            frame,
            text="Let the IDE auto-indent after Enter (skip source indentation)",
            variable=self.use_ide_autoindent_var,
        ).pack(anchor="w", pady=(8, 0))

        ttk.Label(frame, textvariable=self.status_var, wraplength=640).pack(
            anchor="w", pady=(8, 10)
        )

        self.wpm_label = ttk.Label(frame)
        self.wpm_label.pack(anchor="w")
        ttk.Scale(
            frame,
            from_=20,
            to=180,
            variable=self.wpm_var,
            command=self._update_wpm_label,
        ).pack(fill="x", pady=(2, 10))

        self.typo_label = ttk.Label(frame)
        self.typo_label.pack(anchor="w")
        ttk.Scale(
            frame,
            from_=0,
            to=25,
            variable=self.typo_var,
            command=self._update_typo_label,
        ).pack(fill="x", pady=(2, 10))

        self.pause_chance_label = ttk.Label(frame)
        self.pause_chance_label.pack(anchor="w")
        ttk.Scale(
            frame,
            from_=0,
            to=30,
            variable=self.pause_chance_var,
            command=self._update_pause_chance_label,
        ).pack(fill="x", pady=(2, 10))

        self.pause_length_label = ttk.Label(frame)
        self.pause_length_label.pack(anchor="w")
        ttk.Scale(
            frame,
            from_=0.2,
            to=5,
            variable=self.pause_length_var,
            command=self._update_pause_length_label,
        ).pack(fill="x", pady=(2, 0))
        self._update_wpm_label()
        self._update_typo_label()
        self._update_pause_chance_label()
        self._update_pause_length_label()

    def _update_wpm_label(self, _value: str | None = None) -> None:
        self.wpm_label.configure(text=f"Average speed: {round(self.wpm_var.get())} WPM")

    def _update_typo_label(self, _value: str | None = None) -> None:
        self.typo_label.configure(text=f"Chance of a typo: {round(self.typo_var.get())}% per letter")

    def _update_pause_chance_label(self, _value: str | None = None) -> None:
        self.pause_chance_label.configure(
            text=f"Pause chance: {round(self.pause_chance_var.get())}% per character"
        )

    def _update_pause_length_label(self, _value: str | None = None) -> None:
        self.pause_length_label.configure(
            text=f"Average pause length: {self.pause_length_var.get():.1f} seconds"
        )

    def convert_indentation(self) -> None:
        text = self.text_box.get("1.0", "end-1c")
        cursor_prefix = self.text_box.get("1.0", "insert")
        converted = convert_leading_spaces_to_tabs(text)
        converted_cursor = len(convert_leading_spaces_to_tabs(cursor_prefix))
        self.text_box.edit_separator()
        self.text_box.delete("1.0", "end")
        self.text_box.insert("1.0", converted)
        self.text_box.mark_set("insert", f"1.0 + {converted_cursor} chars")
        self.text_box.see("insert")
        self.text_box.edit_separator()
        self.status_var.set("Converted each four leading spaces to a Tab character.")

    def _start_x11_hotkey(self) -> None:
        x_display = None
        try:
            x_display = display.Display()
            root_window = x_display.screen().root
            keycodes = {
                x_display.keysym_to_keycode(XK.string_to_keysym(key)): key
                for key in ("x", "z")
            }
            if not all(keycodes):
                raise RuntimeError("Could not find the X11 keycodes for X and Z.")

            lock_masks = (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)
            for lock_mask in lock_masks:
                for shift_mask in (0, X.ShiftMask):
                    for keycode in keycodes:
                        root_window.grab_key(
                            keycode,
                            X.Mod1Mask | lock_mask | shift_mask,
                            False,
                            X.GrabModeAsync,
                            X.GrabModeAsync,
                        )
            x_display.sync()
        except Exception as exc:
            cleanup_error = ""
            if x_display is not None:
                try:
                    x_display.close()
                except Exception as close_exc:
                    cleanup_error = f" Cleanup also failed: {close_exc}"
            self.status_var.set(
                f"Global Alt+X is unavailable ({exc}).{cleanup_error} "
                "You can still use the Type now button."
            )
            return

        def listen() -> None:
            while True:
                event = x_display.next_event()
                if event.type == X.KeyPress:
                    key = keycodes.get(event.detail)
                    if key == "x":
                        self._post(self.start_typing)
                    elif key == "z":
                        self._post(self.stop_typing)

        self.hotkey_listener = threading.Thread(target=listen, daemon=True)
        self.hotkey_listener.start()

    def _post(self, callback: Callable[[], None]) -> None:
        if self.closing:
            return
        try:
            self.root.after(0, callback)
        except tk.TclError:
            return

    def start_typing(self) -> None:
        if self.typing_active:
            return
        text = self.text_box.get("1.0", "end-1c").replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            self.status_var.set("Enter some text before starting.")
            return

        self.stop_event = threading.Event()
        self.typing_active = True
        self.status_var.set("Typing... Focus the destination field. Press Alt+Z to stop.")
        worker = threading.Thread(
            target=self._type_text,
            args=(
                text,
                round(self.wpm_var.get()),
                self.typo_var.get() / 100,
                self.pause_chance_var.get() / 100,
                self.pause_length_var.get(),
                self.use_ide_autoindent_var.get(),
            ),
            daemon=True,
        )
        worker.start()

    def stop_typing(self) -> None:
        if self.typing_active:
            self.stop_event.set()
            self.status_var.set("Stopping after the current character...")

    def _type_text(
        self,
        text: str,
        wpm: int,
        typo_chance: float,
        pause_chance: float,
        average_pause_length: float,
        use_ide_autoindent: bool,
    ) -> None:
        message = "Finished typing."

        try:
            keyboard = Controller()
            rng = random.Random()
            base_delay = 12 / wpm
            skip_line_indent = False
            for action_type, value in iter_typing_actions(text):
                if self.stop_event.is_set():
                    message = "Typing stopped."
                    break

                if skip_line_indent:
                    if action_type == "text" and value in (" ", "\t"):
                        continue
                    skip_line_indent = False

                if action_type == "key":
                    keyboard.press(Key.backspace)
                    keyboard.release(Key.backspace)
                elif value.isalpha() and rng.random() < typo_chance:
                    neighbors = KEYBOARD_NEIGHBORS.get(value.lower(), ())
                    if neighbors:
                        typo = rng.choice(neighbors)
                        if value.isupper():
                            typo = typo.upper()
                        keyboard.type(typo)
                        self.stop_event.wait(rng.uniform(0.08, 0.22))
                        keyboard.press(Key.backspace)
                        keyboard.release(Key.backspace)
                        self.stop_event.wait(rng.uniform(0.04, 0.12))

                if action_type == "text":
                    if value == "\n":
                        keyboard.press(Key.enter)
                        keyboard.release(Key.enter)
                        skip_line_indent = use_ide_autoindent
                    elif value == "\t":
                        keyboard.press(Key.tab)
                        keyboard.release(Key.tab)
                        self.stop_event.wait(0.08)
                    else:
                        keyboard.type(value)

                delay = base_delay * rng.lognormvariate(-0.5 * 0.35**2, 0.35)
                if action_type == "text" and value in ".!?":
                    delay += rng.uniform(0.25, 0.6)
                elif action_type == "text" and value in ",;:" and rng.random() < 0.2:
                    delay += rng.uniform(0.1, 0.25)
                if rng.random() < 0.01:
                    delay += rng.uniform(0.35, 0.8)
                if self.stop_event.wait(delay):
                    message = "Typing stopped."
                    break
                if rng.random() < pause_chance:
                    sigma = 0.45
                    mean_log = math.log(average_pause_length) - 0.5 * sigma**2
                    pause = rng.lognormvariate(mean_log, sigma)
                    if self.stop_event.wait(pause):
                        message = "Typing stopped."
                        break
        except Exception as exc:
            message = f"Typing failed: {exc}"
        finally:
            self._post(lambda: self._finish_typing(message))

    def _finish_typing(self, message: str) -> None:
        self.typing_active = False
        self.status_var.set(message)

    def _close(self) -> None:
        self.closing = True
        self.stop_event.set()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    HumanTypist(root)
    root.mainloop()


if __name__ == "__main__":
    main()
