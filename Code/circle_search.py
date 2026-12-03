import base64
import ctypes
from ctypes import wintypes
import io
import secrets
import threading
import tkinter as tk

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_APP_REBIND = 0x8001

SPECIAL_VK = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "~": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}


def parse_hotkey_combo(combo: str) -> tuple[int, int] | None:
    parts = [p.strip() for p in str(combo or "").split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    key_token = ""
    for p in parts:
        up = p.upper()
        if up in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif up == "ALT":
            mods |= MOD_ALT
        elif up == "SHIFT":
            mods |= MOD_SHIFT
        elif up in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        else:
            key_token = up

    if not key_token:
        return None
    if len(key_token) == 1 and ("A" <= key_token <= "Z" or "0" <= key_token <= "9"):
        return mods, ord(key_token)
    if key_token.startswith("F") and key_token[1:].isdigit():
        num = int(key_token[1:])
        if 1 <= num <= 24:
            return mods, 0x6F + num
    if key_token in SPECIAL_VK:
        return mods, SPECIAL_VK[key_token]
    return None


def capture_circle_region() -> tuple[bool, str]:
    try:
        from PIL import ImageGrab, ImageTk
    except ImportError:
        return False, "Для Circle to Search установи Pillow: pip install pillow"

    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    vw = user32.GetSystemMetrics(78) or user32.GetSystemMetrics(0)
    vh = user32.GetSystemMetrics(79) or user32.GetSystemMetrics(1)

    try:
        screen_img = ImageGrab.grab(all_screens=True)
    except TypeError:
        screen_img = ImageGrab.grab()
        vx, vy = 0, 0

    w, h = screen_img.size
    result_data_url = ""
    points: list[tuple[int, int]] = []

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"{w}x{h}+{vx}+{vy}")
    root.configure(bg="#000000", cursor="crosshair")

    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0, bg="#000000")
    canvas.pack(fill="both", expand=True)

    tk_img = ImageTk.PhotoImage(screen_img)
    canvas.create_image(0, 0, anchor="nw", image=tk_img)

    cx = abs(vx) + (user32.GetSystemMetrics(0) // 2)
    cy = abs(vy) + 33
    canvas.create_rectangle(cx - 235, cy - 17, cx + 235, cy + 17, fill="#141416", outline="#4EE2FF", width=1)
    canvas.create_text(
        cx,
        cy,
        text="Обведи объект мышью · ПКМ или Esc — отмена",
        fill="#ECECEF",
        font=("Consolas", 11, "bold"),
    )

    def cancel(_event=None):
        root.destroy()

    def on_press(event):
        points.clear()
        canvas.delete("lasso")
        points.append((event.x, event.y))

    def on_drag(event):
        if not points:
            return
        px, py = points[-1]
        points.append((event.x, event.y))
        canvas.create_line(px, py, event.x, event.y, fill="#4EE2FF", width=4, capstyle="round", smooth=True, tags="lasso")

    def on_release(_event):
        nonlocal result_data_url
        if len(points) < 3:
            canvas.delete("lasso")
            points.clear()
            return

        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        pad = 12
        x1 = max(0, min(xs) - pad)
        y1 = max(0, min(ys) - pad)
        x2 = min(w, max(xs) + pad)
        y2 = min(h, max(ys) + pad)

        if (x2 - x1) < 12 or (y2 - y1) < 12:
            canvas.delete("lasso")
            points.clear()
            return

        canvas.create_rectangle(x1, y1, x2, y2, outline="#F5A623", width=2, dash=(6, 4), tags="lasso")
        root.update()
        root.after(130)

        cropped = screen_img.crop((x1, y1, x2, y2))
        cw, ch = cropped.size
        if max(cw, ch) > 1440:
            ratio = 1440 / float(max(cw, ch))
            cropped = cropped.resize((int(cw * ratio), int(ch * ratio)))

        buf = io.BytesIO()
        cropped.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        result_data_url = f"data:image/jpeg;base64,{b64}"
        root.destroy()

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    canvas.bind("<ButtonPress-3>", cancel)
    root.bind("<Escape>", cancel)

    root.focus_force()
    root.mainloop()

    if not result_data_url:
        return False, "Выделение отменено"
    return True, result_data_url


class GlobalHotkeyManager:
    def __init__(self, on_trigger_cb):
        self.on_trigger_cb = on_trigger_cb
        self.hwnd = None
        self._wndproc_ref = None
        self._ready = threading.Event()
        self._rebind_done = threading.Event()
        self._desired = (False, "")
        self.status_ok = True
        self.status_text = "Выключено"

    def start(self, enabled: bool, combo: str):
        self._desired = (enabled, combo)
        threading.Thread(target=self._loop, daemon=True).start()
        self._ready.wait(timeout=2.0)

    def update(self, enabled: bool, combo: str) -> tuple[bool, str]:
        self._desired = (enabled, combo)
        if not self.hwnd:
            return False, "Окно обработчика ещё не готово"
        self._rebind_done.clear()
        ctypes.windll.user32.PostMessageW(self.hwnd, WM_APP_REBIND, 0, 0)
        self._rebind_done.wait(timeout=1.5)
        return self.status_ok, self.status_text

    def _apply_binding(self, user32, hwnd):
        user32.UnregisterHotKey(hwnd, 1)
        enabled, combo = self._desired
        clean = str(combo or "").strip()
        if not enabled or not clean:
            self.status_ok = True
            self.status_text = "Комбинация не задана" if enabled else "Функция выключена"
            self._rebind_done.set()
            return

        parsed = parse_hotkey_combo(clean)
        if not parsed:
            self.status_ok = False
            self.status_text = f"Неподдерживаемая клавиша: {clean}"
            self._rebind_done.set()
            return

        mods, vk = parsed
        ok = bool(user32.RegisterHotKey(hwnd, 1, mods | MOD_NOREPEAT, vk))
        if ok:
            self.status_ok = True
            self.status_text = f"Активна: {clean}"
        else:
            self.status_ok = False
            self.status_text = f"Занята другой программой: {clean}"
        self._rebind_done.set()

    def _loop(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        wndproc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_type),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_HOTKEY and wparam == 1:
                threading.Thread(target=self.on_trigger_cb, daemon=True).start()
                return 0
            if msg == WM_APP_REBIND:
                self._apply_binding(user32, hwnd)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = wndproc_type(wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"KasperCircleHotkey_{secrets.token_hex(4)}"

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(0, cls_name, "KasperHotkey", 0, 0, 0, 0, 0, None, None, hinst, None)
        self._apply_binding(user32, self.hwnd)
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))