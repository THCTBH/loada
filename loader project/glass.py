"""Frosted window background and rounded corners for Windows 10 and 11."""
import base64, ctypes, json, os, sys, tempfile, threading, time
from ctypes import wintypes

# Windows 10 paints its live blur into the square corners, so there the glass is
# drawn inside the window instead, from a blurred copy of the desktop wallpaper
SEE_THROUGH = sys.getwindowsversion().build >= 22000
LOG = os.path.join(tempfile.gettempdir(), "NetworkHub_glass.txt")

class Accent(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int),
                ("colour", ctypes.c_uint32), ("animation", ctypes.c_int)]

class Attribute(ctypes.Structure):
    _fields_ = [("name", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]

def log(text):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')}  {text}\n")
    except OSError:
        pass

def is_windows_11():
    return sys.getwindowsversion().build >= 22000

def on_window_thread(window, work):
    from System import Action
    window.native.Invoke(Action(work))

def dwm_set(hwnd, attribute, value):
    call = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
    call.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    v = wintypes.DWORD(value)
    return call(hwnd, attribute, ctypes.byref(v), ctypes.sizeof(v))

def shape(window, width, height):
    """Set the visible size, then round the corners the way this Windows needs."""
    try:
        def work():
            hwnd = wintypes.HWND(window.native.Handle.ToInt64())
            user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
            rect = ctypes.POINTER(wintypes.RECT)
            user32.GetWindowRect.argtypes = user32.GetClientRect.argtypes = [wintypes.HWND, rect]
            user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
            user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            gdi32.CreateRoundRectRgn.restype = wintypes.HRGN

            def measure():
                outer, inner, corner = wintypes.RECT(), wintypes.RECT(), wintypes.POINT()
                user32.GetWindowRect(hwnd, ctypes.byref(outer))
                user32.GetClientRect(hwnd, ctypes.byref(inner))
                user32.ClientToScreen(hwnd, ctypes.byref(corner))
                return outer, inner, corner

            try:
                scale = user32.GetDpiForWindow(hwnd) / 96
            except AttributeError:
                scale = 1
            outer, inner, _ = measure()
            user32.SetWindowRgn(hwnd, None, True)
            user32.SetWindowPos(hwnd, None, 0, 0,
                                int(width * scale) + (outer.right - outer.left) - inner.right,
                                int(height * scale) + (outer.bottom - outer.top) - inner.bottom,
                                0x2 | 0x4 | 0x10)  # keep position and stacking
            outer, inner, corner = measure()
            left, top = corner.x - outer.left, corner.y - outer.top
            if is_windows_11():  # Windows rounds it; a clip region is ignored by the blur
                result = f"Windows 11 rounding returned {dwm_set(hwnd, 33, 2)}"
                dwm_set(hwnd, 34, 0xFFFFFFFE)  # no border
            else:  # Windows 10: clip the window to a rounded shape
                size = int(36 * scale)
                region = gdi32.CreateRoundRectRgn(left, top, left + inner.right + 1,
                                                  top + inner.bottom + 1, size, size)
                result = f"Windows 10 region returned {user32.SetWindowRgn(hwnd, region, True)}"
            log(f"build {sys.getwindowsversion().build}: {result}; window "
                f"{outer.right - outer.left}x{outer.bottom - outer.top}, visible {inner.right}x{inner.bottom} "
                f"at {left},{top}; scale {scale}; style {user32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF:08X}; "
                f"exstyle {user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF:08X}")

        on_window_thread(window, work)
    except Exception as error:
        log(f"shape failed: {type(error).__name__}: {error}")

WALLPAPER_JS = """(url => {
  const layer = css => {
    const d = document.createElement("div");
    d.style.cssText = "position:fixed;pointer-events:none;" + css;
    document.body.prepend(d);
    return d;
  };
  layer("inset:0;z-index:-1;background:rgba(16,20,46,.42)");
  const wall = layer("z-index:-2;background:center/cover;filter:blur(22px) saturate(130%)");
  wall.style.backgroundImage = "url(" + url + ")";
  window.placeWall = (x, y, w, h) => Object.assign(wall.style,
    {left: -x + "px", top: -y + "px", width: w + "px", height: h + "px"});
})"""

class Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("screen", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

def wallpaper_url():
    """The desktop picture as a data: URL, or None for a plain colour desktop."""
    buffer = ctypes.create_unicode_buffer(520)
    ctypes.WinDLL("user32").SystemParametersInfoW(0x73, len(buffer), buffer, 0)
    if not buffer.value:
        return None
    cached = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Themes", "TranscodedWallpaper")
    for path in (buffer.value, cached):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        kind = "png" if data.startswith(b"\x89PNG") else "bmp" if data.startswith(b"BM") else "jpeg"
        return f"data:image/{kind};base64,{base64.b64encode(data).decode()}"
    return None

def position(window):
    """Where the visible window sits on its screen, and that screen's size."""
    user32 = ctypes.WinDLL("user32")
    hwnd = wintypes.HWND(window.native.Handle.ToInt64())
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Monitor)]
    corner, monitor = wintypes.POINT(), Monitor(size=ctypes.sizeof(Monitor))
    user32.ClientToScreen(hwnd, ctypes.byref(corner))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(monitor))
    try:
        scale = user32.GetDpiForWindow(hwnd) / 96
    except AttributeError:
        scale = 1
    r = monitor.screen
    return tuple(round(v / scale) for v in
                 (corner.x - r.left, corner.y - r.top, r.right - r.left, r.bottom - r.top))

def follow(window):
    """Keep the picture lined up with the desktop while the window is dragged."""
    last = None
    while True:
        try:
            now = position(window)
            if now != last:
                window.evaluate_js(f"placeWall{now}")
                last = now
        except Exception:  # the window has closed
            return
        time.sleep(0.015)

def wallpaper_glass(window):
    try:
        url = wallpaper_url()
        log(f"wallpaper {'found' if url else 'not found, keeping the gradient'}")
        if url:
            window.evaluate_js(f"{WALLPAPER_JS}({json.dumps(url)})")
            threading.Thread(target=follow, args=(window,), daemon=True).start()
    except Exception as error:
        log(f"wallpaper failed: {type(error).__name__}: {error}")

def apply(window, width, height):
    """Call once the page has loaded: blur first, then round."""
    if SEE_THROUGH:
        try:
            def frost():
                from System.Drawing import Color
                form = window.native
                hwnd = wintypes.HWND(form.Handle.ToInt64())
                form.BackColor = Color.Black  # black is see-through once the frame is extended
                margins = (ctypes.c_int * 4)(-1, -1, -1, -1)
                ctypes.WinDLL("dwmapi").DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
                accent = Accent(4, 2, 0xC42E1410, 0)  # acrylic
                data = Attribute(19, ctypes.cast(ctypes.byref(accent), ctypes.c_void_p), ctypes.sizeof(accent))
                call = ctypes.WinDLL("user32").SetWindowCompositionAttribute
                call.argtypes = [wintypes.HWND, ctypes.POINTER(Attribute)]
                log(f"blur {accent.state} returned {call(hwnd, ctypes.byref(data))}")

            on_window_thread(window, frost)
            window.evaluate_js("document.documentElement.classList.add('glass')")
        except Exception as error:
            log(f"blur failed: {type(error).__name__}: {error}")
    shape(window, width, height)
    if not SEE_THROUGH:
        wallpaper_glass(window)
    time.sleep(0.6)  # pywebview restyles the window while showing it, so round once more
    shape(window, width, height)
