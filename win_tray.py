import base64
import ctypes
from ctypes import wintypes
import os
import secrets
import struct
import threading
import zlib

MASCOT_PALETTE = {
    ".": (0, 0, 0, 0),
    "O": (4, 3, 44, 255),
    "D": (50, 22, 78, 255),
    "P": (61, 53, 120, 255),
    "H": (74, 100, 165, 255),
    "M": (214, 34, 126, 255),
    "K": (253, 62, 152, 255),
    "A": (216, 134, 6, 255),
    "Y": (248, 178, 8, 255),
    "G": (255, 224, 52, 255),
    "B": (38, 155, 220, 255),
    "C": (30, 234, 254, 255),
    "I": (128, 252, 254, 255),
    "W": (254, 254, 254, 255),
}

MASCOT_GRID = [
    "............YY.....Y..............",
    "...........YYGA...Y...............",
    "...........YGYA..Y................",
    "............AYG.G.................",
    "...............YG.................",
    "................YY................",
    ".................G................",
    ".................AG...............",
    "...............OOAAOOO............",
    ".............OODPPPPPPOO..........",
    "...........OODPPPPPPHHHPOO........",
    "..........OODPPPPPPPPHHHPOO.......",
    ".K........ODPPPPPPOOOOOPHPO.......",
    ".KK......ODDPPPPPOBCCCBOPHPO......",
    ".KMKK....ODPPPPPOBCIIIIBOPPO......",
    ".KMMMK..ODDPPPPOBCIIIIWWBOPPO.....",
    "..KMMMK.ODDPPPPOCIIIOOWWCOPPO.....",
    "...KMMMKODDPPPPOCIIIOOOICOPPO.....",
    "....KKMMODDPPPPOCIIIOOOICOPPO.....",
    ".....MMKODDDPPPOBIIWIOIIBOPPO.....",
    "....KKK.ODDPPPPPOBIIIIIBOPPDO.....",
    "........ODDDPPPPPOBCCCBOPPPDO.....",
    "........OODDDPPPPPOOOOOPPPDOO.....",
    ".........ODDDDPPPPPPPPPPPPDO......",
    "........OOODDDDPPPPPPPPPPDOO......",
    ".......OPDOODDDDPPPPPPPDDOO.......",
    ".....OOPDOOOODDDDDDDDDDDOO........",
    "..OPOPPOO...OOODDDDDDDOOO.........",
    ".....OOO.....OOOOOOOOOODO.........",
    ".............ODDO....ODPO.........",
    "............ODPDO...ODPO..........",
    "...........ODPDO....OPO...........",
    "...........OOOO.....OOO...........",
    "..................................",
]


def render_mascot_png(scale: int = 3) -> bytes:
    h_src = len(MASCOT_GRID)
    w_src = len(MASCOT_GRID[0])
    w = w_src * scale
    h = h_src * scale
    raw_rows = bytearray()
    for y in range(h):
        raw_rows.append(0)
        src_row = MASCOT_GRID[y // scale]
        for x in range(w):
            ch = src_row[x // scale] if (x // scale) < len(src_row) else "."
            raw_rows.extend(MASCOT_PALETTE.get(ch, (0, 0, 0, 0)))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def ensure_mascot_icon(icon_file: str, force: bool = False) -> str:
    if not force and os.path.isfile(icon_file) and os.path.getsize(icon_file) > 100:
        return icon_file
    try:
        base_size = len(MASCOT_GRID)
        images = [
            (base_size * 1, render_mascot_png(scale=1)),
            (base_size * 2, render_mascot_png(scale=2)),
            (base_size * 4, render_mascot_png(scale=4)),
        ]
        header = struct.pack("<HHH", 0, 1, len(images))
        offset = 6 + 16 * len(images)
        entries = bytearray()
        payload = bytearray()
        for size, png_bytes in images:
            entries.extend(
                struct.pack("<BBBBHHII", size if size < 256 else 0, size if size < 256 else 0, 0, 0, 1, 32, len(png_bytes), offset)
            )
            payload.extend(png_bytes)
            offset += len(png_bytes)
        with open(icon_file, "wb") as f:
            f.write(header + bytes(entries) + bytes(payload))
    except OSError:
        pass
    return icon_file


MASCOT_DATA_URI = "data:image/png;base64," + base64.b64encode(render_mascot_png(scale=4)).decode("ascii")

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_APP_TRAY_NOTIFY = WM_USER + 21
WM_APP_TRAY_REMOVE = WM_USER + 22
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
TPM_RIGHTBUTTON = 0x0002
TPM_BOTTOMALIGN = 0x0020
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800

ID_TRAY_OPEN = 1001
ID_TRAY_HIDE = 1002
ID_TRAY_EXIT = 1003

if os.name == "nt":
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

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
        ]


class WindowsTrayIcon:
    def __init__(self, icon_path: str, on_open_cb, on_hide_cb, on_exit_cb):
        self.icon_path = icon_path
        self.on_open_cb = on_open_cb
        self.on_hide_cb = on_hide_cb
        self.on_exit_cb = on_exit_cb
        self.hwnd = None
        self.hicon = None
        self.nid = None
        self._wndproc_ref = None
        self._notified_once = False
        self._own_icon = False
        self._notify_lock = threading.Lock()
        self._pending_notify: tuple[str, str] | None = None
        self._thread: threading.Thread | None = None

    def start(self):
        if os.name != "nt":
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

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
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadIconW.restype = wintypes.HICON
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        hinstance = kernel32.GetModuleHandleW(None)
        class_name = f"KasperTrayWnd_{secrets.token_hex(4)}"

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    threading.Thread(target=self.on_open_cb, daemon=True).start()
                elif event == WM_RBUTTONUP:
                    self._show_menu(user32, hwnd)
                return 0
            if msg == WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                if cmd_id == ID_TRAY_OPEN:
                    threading.Thread(target=self.on_open_cb, daemon=True).start()
                elif cmd_id == ID_TRAY_HIDE:
                    threading.Thread(target=self.on_hide_cb, daemon=True).start()
                elif cmd_id == ID_TRAY_EXIT:
                    threading.Thread(target=self.on_exit_cb, daemon=True).start()
                return 0
            if msg == WM_APP_TRAY_NOTIFY:
                with self._notify_lock:
                    pending = self._pending_notify
                    self._pending_notify = None
                if pending and self.nid and self.hwnd:
                    title, text = pending
                    try:
                        self.nid.uFlags = NIF_INFO
                        self.nid.szInfoTitle = title[:63]
                        self.nid.szInfo = text[:255]
                        self.nid.dwInfoFlags = NIIF_INFO
                        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))
                    except Exception:
                        pass
                return 0
            if msg == WM_APP_TRAY_REMOVE:
                if self.nid and self.hwnd:
                    try:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
                    except Exception:
                        pass
                    self.nid = None
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_CLOSE:
                if self.nid and self.hwnd:
                    try:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
                    except Exception:
                        pass
                    self.nid = None
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(
            0, class_name, "KasperTrayHidden", 0, 0, 0, 0, 0, None, None, hinstance, None
        )
        if not self.hwnd:
            user32.UnregisterClassW(class_name, hinstance)
            return

        if os.path.exists(self.icon_path):
            self.hicon = user32.LoadImageW(None, self.icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            self._own_icon = bool(self.hicon)
        if not self.hicon:
            self.hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))

        self.nid = NOTIFYICONDATAW()
        self.nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        self.nid.hWnd = self.hwnd
        self.nid.uID = 1
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.nid.uCallbackMessage = WM_TRAYICON
        self.nid.hIcon = self.hicon
        self.nid.szTip = "Kasper Code — ИИ-агент (работает в трее)"
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._own_icon and self.hicon:
            user32.DestroyIcon(self.hicon)
        user32.UnregisterClassW(class_name, hinstance)
        self.hwnd = None

    def _show_menu(self, user32, hwnd):
        hmenu = user32.CreatePopupMenu()
        user32.AppendMenuW(hmenu, MF_STRING, ID_TRAY_OPEN, "Открыть Kasper Code")
        user32.AppendMenuW(hmenu, MF_STRING, ID_TRAY_HIDE, "Свернуть в трей")
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, ID_TRAY_EXIT, "Выход (завершить)")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(hmenu)

    def notify(self, title: str, text: str):
        hwnd = self.hwnd
        if not hwnd or os.name != "nt":
            return
        with self._notify_lock:
            if self._notified_once:
                return
            self._notified_once = True
            self._pending_notify = (str(title or ""), str(text or ""))
        try:
            ctypes.windll.user32.PostMessageW(hwnd, WM_APP_TRAY_NOTIFY, 0, 0)
        except Exception:
            pass

    def remove(self):
        hwnd = self.hwnd
        if hwnd and os.name == "nt":
            try:
                ctypes.windll.user32.PostMessageW(hwnd, WM_APP_TRAY_REMOVE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)
