"""The small window: always on top, so you can see your screen while the agent works.

- It never takes the keyboard from the app you're using, unless you click its text box.
- The agent's screenshots can't see it, and while the agent works, clicks go straight through it.

The window runs on the main thread and the agent on another, so they pass messages through queues.
"""
import ctypes
import ctypes.wintypes
import queue
import threading
import tkinter as tk

import comtypes

from desktop import to_front, user32
from voice import listen

TALK_KEY = 0x77  # F8, next to F9, which stops the agent
HIDE_FROM_CAPTURE, NO_FOCUS, NOT_IN_TASKBAR, SEE_THROUGH, CLICK_THROUGH = 0x11, 0x08000000, 0x80, 0x80000, 0x20
BACK, PANEL, TEXT, FAINT = "#1b1c22", "#2a2c35", "#f2f2f5", "#9a9daa"
LOOKS = {  # state -> (dot colour, title)
    "loading": ("#e0b341", "Getting ready"), "stopped": ("#ef5b5b", "Something went wrong"),
    "ready": ("#4cc38a", "Ready"), "listening": ("#ef5b5b", "Listening"),
    "working": ("#5b9cf5", "Working  -  F9 to stop"), "asking": ("#e0b341", "Is this OK?")}

user32.GetAncestor.restype = ctypes.c_void_p


class Overlay:
    def __init__(self):
        self._messages, self._answers = queue.Queue(), queue.Queue()  # to the window, and from it
        self._finished = threading.Event()  # you've stopped speaking
        self.closed, self._state, self._was_in_front, self._drag = False, "", None, (0, 0)
        self._build()
        self._look("loading", "Loading the speech model...")

    # --- Used by the agent's thread ---

    def say(self, text, state="ready"):
        self._messages.put((state, text.strip()))

    def next_task(self, transcribe) -> str | None:
        """What you typed or said. None means you closed the window."""
        self._forget_answers()
        self._messages.put(("ready", None))
        answer = "" if self.closed else self._answers.get()
        if self.closed:
            return None
        if answer != "speak":
            return answer[1]
        self._finished.clear()
        self.say("Speak now. Press F8 again when you're done.", "listening")
        heard = listen(transcribe, self._finished.is_set, lambda words: words and self.say(words, "listening"))
        return None if self.closed else heard

    def confirm(self, question) -> bool:
        self._forget_answers()
        self.say(question, "asking")
        answer = not self.closed and self._answers.get()
        self.say("OK" if answer is True else "Not doing that.", "working")
        return answer is True

    def _forget_answers(self):
        while not self._answers.empty():
            self._answers.get_nowait()

    # --- The window ---

    def run(self, work):
        """Show the window while work() runs on another thread."""
        def start():
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)  # each thread must ask Windows for this
            try:
                work()
            except BaseException as e:  # including SystemExit, which explains missing settings
                self.say(str(e) or type(e).__name__, "stopped")
            else:
                self._messages.put(("close", None))
        worker = threading.Thread(target=start)
        worker.start()
        user32.GetAsyncKeyState(TALK_KEY)  # forget earlier presses
        self._tick()
        self._root.mainloop()
        self._root.destroy()
        worker.join()

    def _build(self):
        in_front = user32.GetForegroundWindow()
        self._root = root = tk.Tk()
        root.withdraw()
        root.title("Voice agent")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=BACK)
        self._scale = scale = root.winfo_fpixels("1i") / 96
        self._width = int(330 * scale)

        top = tk.Frame(root, bg=BACK)
        top.pack(fill="x", padx=12, pady=(9, 2))
        self._dot = tk.Label(top, text="\u25cf", bg=BACK, font=("Segoe UI", 10))
        self._dot.pack(side="left")
        self._title = tk.Label(top, bg=BACK, fg=TEXT, font=("Segoe UI Semibold", 9))
        self._title.pack(side="left", padx=5)
        close = tk.Label(top, text="\u2715", bg=BACK, fg=FAINT, font=("Segoe UI", 9), cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda _: self._close())
        for part in (top, self._dot, self._title):
            part.bind("<Button-1>", lambda e: setattr(self, "_drag", (e.x_root - root.winfo_x(), e.y_root - root.winfo_y())))
            part.bind("<B1-Motion>", lambda e: root.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}"))
        self._text = tk.Label(root, bg=BACK, fg=TEXT, font=("Segoe UI", 9), justify="left", anchor="w",
                              wraplength=self._width - 26)
        self._text.pack(fill="x", padx=12, pady=(0, 7))

        self._ask_row, self._yes_row = tk.Frame(root, bg=BACK), tk.Frame(root, bg=BACK)
        self._speak = self._button(self._ask_row, "Speak (F8)", self._talk, "#3b6fd4")
        self._speak.pack(side="left")
        self._box = tk.Entry(self._ask_row, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 9))
        self._box.pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=4)
        self._box.bind("<Button-1>", lambda _: self._start_typing())
        self._box.bind("<Return>", lambda _: self._typed())
        self._box.bind("<Escape>", lambda _: self._stop_typing())
        self._button(self._yes_row, "Yes", lambda: self._answer(True), "#2f8f63").pack(side="left")
        self._button(self._yes_row, "No", lambda: self._answer(False), PANEL).pack(side="left", padx=8)

        root.update_idletasks()
        self._handle = ctypes.c_void_p(user32.GetAncestor(ctypes.c_void_p(root.winfo_id()), 2))
        self._style(NO_FOCUS | NOT_IN_TASKBAR | SEE_THROUGH)
        user32.SetLayeredWindowAttributes(self._handle, 0, 245, 2)
        user32.SetWindowDisplayAffinity(self._handle, HIDE_FROM_CAPTURE)
        self._place()
        root.deiconify()
        root.update()
        to_front(in_front)  # appearing for the first time takes the keyboard, so give it back

    @staticmethod
    def _button(parent, text, action, colour):
        button = tk.Label(parent, text=text, bg=colour, fg=TEXT, font=("Segoe UI Semibold", 9), padx=11, pady=4, cursor="hand2")
        button.bind("<Button-1>", lambda _: action())
        return button

    def _style(self, add=0, remove=0):
        now = user32.GetWindowLongW(self._handle, -20)
        user32.SetWindowLongW(self._handle, -20, (now | add) & ~remove)

    def _place(self):
        """The bottom right corner, just above the taskbar."""
        area = ctypes.wintypes.RECT()
        user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
        gap = int(14 * self._scale)
        self._corner = area.right - gap, area.bottom - gap
        self._root.geometry(f"{self._width}x{self._height()}+{self._corner[0] - self._width}+{self._corner[1] - self._height()}")

    def _height(self):
        self._root.update_idletasks()
        return self._root.winfo_reqheight()

    def _look(self, state, text=None):
        if state != self._state:
            colour, title = LOOKS[state]
            self._dot.config(fg=colour)
            self._title.config(text=title)
            self._speak.config(text="Done (F8)" if state == "listening" else "Speak (F8)")
            for row, states in ((self._ask_row, ("ready", "listening")), (self._yes_row, ("asking",))):
                row.pack(fill="x", padx=12, pady=(0, 11)) if state in states else row.pack_forget()
            # While it works, the agent may need to click something underneath.
            self._style(add=CLICK_THROUGH) if state == "working" else self._style(remove=CLICK_THROUGH)
            self._state = state
        if text is not None:
            # When speaking, the newest words matter most.
            self._text.config(text=text if len(text) <= 260 else "..." + text[-257:] if state == "listening" else text[:257] + "...")
        bottom, height = self._root.winfo_y() + self._root.winfo_height(), self._height()
        if height != self._root.winfo_height():  # grow upwards, so it stays on the screen
            self._root.geometry(f"{self._width}x{height}+{self._root.winfo_x()}+{max(0, bottom - height)}")

    def _tick(self):
        while not self._messages.empty():
            state, text = self._messages.get_nowait()
            if state == "close":
                return self._root.quit()
            self._look(state, text)
        if user32.GetAsyncKeyState(TALK_KEY) & 1:
            self._talk()
        self._root.after(40, self._tick)

    def _talk(self):
        if self._state == "listening":
            self._finished.set()
        elif self._state == "ready":
            self._answer("speak")

    def _answer(self, answer):
        self._answers.put(answer)

    def _start_typing(self):
        front = user32.GetForegroundWindow()
        if front != self._handle.value:
            self._was_in_front = front
        self._style(remove=NO_FOCUS)
        to_front(self._handle.value)
        self._box.focus_force()

    def _stop_typing(self):
        self._style(add=NO_FOCUS)
        to_front(self._was_in_front)  # so the agent works on the app you were using

    def _typed(self):
        text = self._box.get().strip()
        if text and self._state == "ready":
            self._box.delete(0, "end")
            self._stop_typing()
            self._root.after(200, lambda: self._answer(("typed", text)))

    def _close(self):
        self.closed = True
        self._finished.set()
        self._answers.put(False)
        self._root.withdraw()
        self._root.after(0, self._root.quit)
