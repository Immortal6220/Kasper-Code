import base64
import ctypes
from ctypes import wintypes
import io
import os
import secrets
import threading

from net_utils import enable_dpi_awareness

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_SETCURSOR = 0x0020
WM_KEYDOWN = 0x0100
WM_TIMER = 0x0113
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_HOTKEY = 0x0312
WM_APP_REBIND = 0x8001

VK_ESCAPE = 0x1B
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOW = 5
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0
PS_SOLID = 0
PS_DASH = 1
PS_GEOMETRIC = 0x00010000
PS_ENDCAP_ROUND = 0x00000000
PS_JOIN_ROUND = 0x00000000
BS_SOLID = 0
NULL_BRUSH = 5
TRANSPARENT = 1
DT_CENTER = 0x00000001
DT_VCENTER = 0x00000004
DT_SINGLELINE = 0x00000020
IDC_CROSS = 32515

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


def _signed_xy(lparam: int) -> tuple[int, int]:
    x = ctypes.c_short(lparam & 0xFFFF).value
    y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
    return int(x), int(y)


def capture_circle_region() -> tuple[bool, str]:
    """Pure Win32 GDI double-buffered lasso selector. Zero Tkinter — safe from any thread."""
    if os.name != "nt":
        return False, "Circle to Search поддерживается только в Windows"

    try:
        from PIL import Image, ImageGrab
    except ImportError:
        return False, "Для Circle to Search установи Pillow: pip install pillow"

    enable_dpi_awareness()
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32

    vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    vw = int(user32.GetSystemMetrics(78)) or int(user32.GetSystemMetrics(0))
    vh = int(user32.GetSystemMetrics(79)) or int(user32.GetSystemMetrics(1))

    try:
        screen_img = ImageGrab.grab(all_screens=True)
    except TypeError:
        screen_img = ImageGrab.grab()
        vx, vy = 0, 0
        vw, vh = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))

    img_w, img_h = screen_img.size
    disp_w = vw if vw > 0 else img_w
    disp_h = vh if vh > 0 else img_h
    scale_x = img_w / float(disp_w)
    scale_y = img_h / float(disp_h)

    if (disp_w, disp_h) != (img_w, img_h):
        resample = getattr(Image, "Resampling", Image).LANCZOS
        display_img = screen_img.resize((disp_w, disp_h), resample)
    else:
        display_img = screen_img

    rgba_img = display_img.convert("RGBA")
    r_ch, g_ch, b_ch, a_ch = rgba_img.split()
    bgra_bytes = Image.merge("RGBA", (b_ch, g_ch, r_ch, a_ch)).tobytes()

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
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

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wintypes.HDC),
            ("fErase", wintypes.BOOL),
            ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL),
            ("fIncUpdate", wintypes.BOOL),
            ("rgbReserved", ctypes.c_byte * 32),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class LOGBRUSH(ctypes.Structure):
        _fields_ = [
            ("lbStyle", wintypes.UINT),
            ("lbColor", wintypes.COLORREF),
            ("lbHatch", ctypes.c_size_t),
        ]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.BeginPaint.restype = wintypes.HDC
    user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    user32.FrameRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
    user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
    user32.SetCapture.argtypes = [wintypes.HWND]
    user32.ReleaseCapture.argtypes = []
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.argtypes = [wintypes.HWND]

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ
    gdi32.ExtCreatePen.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(LOGBRUSH), wintypes.DWORD, ctypes.c_void_p]
    gdi32.ExtCreatePen.restype = wintypes.HPEN
    gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
    gdi32.CreatePen.restype = wintypes.HPEN
    gdi32.Polyline.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.c_int]
    gdi32.Rectangle.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wintypes.HFONT
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]

    screen_dc = user32.GetDC(None)
    bg_dc = gdi32.CreateCompatibleDC(screen_dc)
    back_dc = gdi32.CreateCompatibleDC(screen_dc)

    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = disp_w
    bmi.biHeight = -disp_h  # top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = BI_RGB

    bits_ptr = ctypes.c_void_p()
    bg_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
    back_bmp = gdi32.CreateCompatibleBitmap(screen_dc, disp_w, disp_h)
    user32.ReleaseDC(None, screen_dc)

    if not bg_dc or not back_dc or not bg_bmp or not bits_ptr.value or not back_bmp:
        if bg_bmp:
            gdi32.DeleteObject(bg_bmp)
        if back_bmp:
            gdi32.DeleteObject(back_bmp)
        if bg_dc:
            gdi32.DeleteDC(bg_dc)
        if back_dc:
            gdi32.DeleteDC(back_dc)
        return False, "Не удалось выделить GDI-буфер для оверлея экрана"

    ctypes.memmove(bits_ptr, bgra_bytes, len(bgra_bytes))
    old_bg_bmp = gdi32.SelectObject(bg_dc, bg_bmp)
    old_back_bmp = gdi32.SelectObject(back_dc, back_bmp)

    cyan_ref = 0x00FFE24E   # #4EE2FF
    gold_ref = 0x0023A6F5   # #F5A623
    pill_bg = gdi32.CreateSolidBrush(0x00161414)
    pill_border = gdi32.CreateSolidBrush(cyan_ref)
    null_brush = gdi32.GetStockObject(NULL_BRUSH)
    lb = LOGBRUSH(BS_SOLID, cyan_ref, 0)
    lasso_pen = gdi32.ExtCreatePen(PS_GEOMETRIC | PS_SOLID | PS_ENDCAP_ROUND | PS_JOIN_ROUND, 4, ctypes.byref(lb), 0, None)
    box_pen = gdi32.CreatePen(PS_DASH, 2, gold_ref)
    hud_font = gdi32.CreateFontW(-16, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Consolas")
    cross_cursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_CROSS))

    cx = max(260, min(disp_w - 260, abs(vx) + (int(user32.GetSystemMetrics(0)) // 2)))
    cy = abs(vy) + 34
    pill_rect = wintypes.RECT(cx - 245, cy - 18, cx + 245, cy + 18)
    hint_text = "Обведи объект мышью · ПКМ или Esc — отмена"

    points: list[tuple[int, int]] = []
    dragging = False
    final_box: tuple[int, int, int, int] | None = None
    result_data_url = ""

    def finalize_crop(x1: int, y1: int, x2: int, y2: int) -> str:
        crop_box = (
            max(0, int(round(x1 * scale_x))),
            max(0, int(round(y1 * scale_y))),
            min(img_w, int(round(x2 * scale_x))),
            min(img_h, int(round(y2 * scale_y))),
        )
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            return ""
        cropped = screen_img.crop(crop_box)
        cw, ch = cropped.size
        if max(cw, ch) > 1440:
            ratio = 1440 / float(max(cw, ch))
            resample = getattr(Image, "Resampling", Image).LANCZOS
            cropped = cropped.resize((max(1, int(cw * ratio)), max(1, int(ch * ratio))), resample)
        buf = io.BytesIO()
        cropped.convert("RGB").save(buf, format="JPEG", quality=86)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"

    def wnd_proc(hwnd, msg, wparam, lparam):
        nonlocal dragging, final_box, result_data_url
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_SETCURSOR:
            user32.SetCursor(cross_cursor)
            return 1
        if msg == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))

            gdi32.BitBlt(back_dc, 0, 0, disp_w, disp_h, bg_dc, 0, 0, SRCCOPY)

            user32.FillRect(back_dc, ctypes.byref(pill_rect), pill_bg)
            user32.FrameRect(back_dc, ctypes.byref(pill_rect), pill_border)
            old_f = gdi32.SelectObject(back_dc, hud_font)
            gdi32.SetBkMode(back_dc, TRANSPARENT)
            gdi32.SetTextColor(back_dc, 0x00EFECEC)
            user32.DrawTextW(back_dc, hint_text, -1, ctypes.byref(pill_rect), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            gdi32.SelectObject(back_dc, old_f)

            if len(points) >= 2:
                pts_arr = (wintypes.POINT * len(points))(*(wintypes.POINT(px, py) for px, py in points))
                old_p = gdi32.SelectObject(back_dc, lasso_pen)
                gdi32.Polyline(back_dc, pts_arr, len(points))
                gdi32.SelectObject(back_dc, old_p)

            if final_box is not None:
                x1, y1, x2, y2 = final_box
                old_p = gdi32.SelectObject(back_dc, box_pen)
                old_b = gdi32.SelectObject(back_dc, null_brush)
                gdi32.SetBkMode(back_dc, TRANSPARENT)
                gdi32.Rectangle(back_dc, x1, y1, x2, y2)
                gdi32.SelectObject(back_dc, old_b)
                gdi32.SelectObject(back_dc, old_p)

            gdi32.BitBlt(hdc, 0, 0, disp_w, disp_h, back_dc, 0, 0, SRCCOPY)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0

        if msg == WM_LBUTTONDOWN:
            if final_box is not None:
                return 0
            points.clear()
            px, py = _signed_xy(lparam)
            points.append((px, py))
            dragging = True
            user32.SetCapture(hwnd)
            user32.InvalidateRect(hwnd, None, False)
            return 0

        if msg == WM_MOUSEMOVE:
            if dragging and final_box is None:
                px, py = _signed_xy(lparam)
                if not points or (abs(px - points[-1][0]) + abs(py - points[-1][1])) >= 2:
                    points.append((px, py))
                    user32.InvalidateRect(hwnd, None, False)
            return 0

        if msg == WM_LBUTTONUP:
            if not dragging:
                return 0
            dragging = False
            user32.ReleaseCapture()
            if len(points) < 3:
                points.clear()
                user32.InvalidateRect(hwnd, None, False)
                return 0

            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            pad = 12
            x1 = max(0, min(xs) - pad)
            y1 = max(0, min(ys) - pad)
            x2 = min(disp_w, max(xs) + pad)
            y2 = min(disp_h, max(ys) + pad)
            if (x2 - x1) < 12 or (y2 - y1) < 12:
                points.clear()
                user32.InvalidateRect(hwnd, None, False)
                return 0

            final_box = (x1, y1, x2, y2)
            result_data_url = finalize_crop(x1, y1, x2, y2)
            user32.InvalidateRect(hwnd, None, False)
            user32.SetTimer(hwnd, 1, 120, None)
            return 0

        if msg == WM_TIMER:
            user32.KillTimer(hwnd, 1)
            user32.DestroyWindow(hwnd)
            return 0

        if msg == WM_RBUTTONDOWN:
            if dragging:
                user32.ReleaseCapture()
            result_data_url = ""
            user32.DestroyWindow(hwnd)
            return 0

        if msg == WM_KEYDOWN and wparam == VK_ESCAPE:
            if dragging:
                user32.ReleaseCapture()
            result_data_url = ""
            user32.DestroyWindow(hwnd)
            return 0

        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0

        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0

        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_ref = WNDPROC(wnd_proc)
    hinst = kernel32.GetModuleHandleW(None)
    cls_name = f"KasperCircleOverlay_{secrets.token_hex(4)}"

    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = wndproc_ref
    wc.hInstance = hinst
    wc.hCursor = cross_cursor
    wc.lpszClassName = cls_name
    atom = user32.RegisterClassExW(ctypes.byref(wc))

    hwnd = None
    try:
        if not atom:
            return False, "Не удалось зарегистрировать класс окна Circle to Search"
        hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            cls_name,
            "KasperCircleSearch",
            WS_POPUP,
            vx, vy, disp_w, disp_h,
            None, None, hinst, None,
        )
        if not hwnd:
            return False, "Не удалось создать окно выделения Circle to Search"
        user32.ShowWindow(hwnd, SW_SHOW)
        user32.SetForegroundWindow(hwnd)

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        gdi32.SelectObject(bg_dc, old_bg_bmp)
        gdi32.SelectObject(back_dc, old_back_bmp)
        gdi32.DeleteObject(bg_bmp)
        gdi32.DeleteObject(back_bmp)
        gdi32.DeleteDC(bg_dc)
        gdi32.DeleteDC(back_dc)
        if pill_bg:
            gdi32.DeleteObject(pill_bg)
        if pill_border:
            gdi32.DeleteObject(pill_border)
        if lasso_pen:
            gdi32.DeleteObject(lasso_pen)
        if box_pen:
            gdi32.DeleteObject(box_pen)
        if hud_font:
            gdi32.DeleteObject(hud_font)
        if atom:
            user32.UnregisterClassW(cls_name, hinst)

    if not result_data_url:
        return False, "Выделение отменено"
    return True, result_data_url


class GlobalHotkeyManager:
    def __init__(self, on_trigger_cb=None):
        self.hwnd = None
        self._wndproc_ref = None
        self._ready = threading.Event()
        self._rebind_done = threading.Event()
        self._rebind_lock = threading.Lock()
        self._lock = threading.Lock()
        self._slots: dict[int, dict] = {}
        self._thread: threading.Thread | None = None
        if on_trigger_cb is not None:
            self._slots[1] = {
                "enabled": False,
                "combo": "",
                "callback": on_trigger_cb,
                "status_ok": True,
                "status_text": "Выключено",
            }

    def register_slot(self, hk_id: int, enabled: bool, combo: str, callback):
        with self._lock:
            self._slots[hk_id] = {
                "enabled": bool(enabled),
                "combo": str(combo or ""),
                "callback": callback,
                "status_ok": True,
                "status_text": "Выключено",
            }

    def start(self, enabled: bool | None = None, combo: str = ""):
        if os.name != "nt":
            return
        with self._lock:
            if enabled is not None and 1 in self._slots:
                self._slots[1]["enabled"] = bool(enabled)
                self._slots[1]["combo"] = str(combo or "")
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def update_slot(self, hk_id: int, enabled: bool, combo: str) -> tuple[bool, str]:
        with self._lock:
            slot = self._slots.setdefault(
                hk_id,
                {"enabled": False, "combo": "", "callback": None, "status_ok": True, "status_text": "Выключено"},
            )
            slot["enabled"] = bool(enabled)
            slot["combo"] = str(combo or "")
        if not self.hwnd:
            return False, "Окно обработчика ещё не готово"
        with self._rebind_lock:
            self._rebind_done.clear()
            ctypes.windll.user32.PostMessageW(self.hwnd, WM_APP_REBIND, 0, 0)
            self._rebind_done.wait(timeout=1.5)
        return self.get_slot_status(hk_id)

    def update(self, enabled: bool, combo: str) -> tuple[bool, str]:
        return self.update_slot(1, enabled, combo)

    def stop(self):
        hwnd = self.hwnd
        if hwnd and os.name == "nt":
            try:
                user32 = ctypes.windll.user32
                with self._lock:
                    ids = list(self._slots.keys())
                for hk_id in ids:
                    try:
                        user32.UnregisterHotKey(hwnd, hk_id)
                    except Exception:
                        pass
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def get_slot_status(self, hk_id: int) -> tuple[bool, str]:
        with self._lock:
            slot = self._slots.get(hk_id)
            if not slot:
                return True, "Выключено"
            return bool(slot.get("status_ok", True)), str(slot.get("status_text", ""))

    @property
    def status_ok(self) -> bool:
        return self.get_slot_status(1)[0]

    @property
    def status_text(self) -> str:
        return self.get_slot_status(1)[1]

    def _apply_binding(self, user32, hwnd):
        with self._lock:
            items = list(self._slots.items())
        for hk_id, slot in items:
            user32.UnregisterHotKey(hwnd, hk_id)
            enabled = bool(slot.get("enabled", False))
            clean = str(slot.get("combo") or "").strip()
            if not enabled or not clean:
                with self._lock:
                    slot["status_ok"] = True
                    slot["status_text"] = "Комбинация не задана" if enabled else "Функция выключена"
                continue

            parsed = parse_hotkey_combo(clean)
            if not parsed:
                with self._lock:
                    slot["status_ok"] = False
                    slot["status_text"] = f"Неподдерживаемая клавиша: {clean}"
                continue

            mods, vk = parsed
            ok = bool(user32.RegisterHotKey(hwnd, hk_id, mods | MOD_NOREPEAT, vk))
            with self._lock:
                if ok:
                    slot["status_ok"] = True
                    slot["status_text"] = f"Активна: {clean}"
                else:
                    slot["status_ok"] = False
                    slot["status_text"] = f"Занята другой программой: {clean}"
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
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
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
        user32.DestroyWindow.argtypes = [wintypes.HWND]

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_HOTKEY:
                with self._lock:
                    slot = self._slots.get(int(wparam))
                    cb = slot.get("callback") if slot else None
                if callable(cb):
                    threading.Thread(target=cb, daemon=True).start()
                return 0
            if msg == WM_APP_REBIND:
                self._apply_binding(user32, hwnd)
                return 0
            if msg == WM_CLOSE:
                with self._lock:
                    ids = list(self._slots.keys())
                for hk_id in ids:
                    user32.UnregisterHotKey(hwnd, hk_id)
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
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
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return

        self.hwnd = user32.CreateWindowExW(0, cls_name, "KasperHotkey", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self.hwnd:
            user32.UnregisterClassW(cls_name, hinst)
            self._ready.set()
            return

        self._apply_binding(user32, self.hwnd)
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        user32.UnregisterClassW(cls_name, hinst)
        self.hwnd = None
