"""Desktop loader window."""
import webbrowser, ctypes, socket, hashlib, inspect, json, os, sys, time, requests, webview, keyring
import threading, winreg
import glass
from ctypes import wintypes

SERVER = "http://127.0.0.1:5000"

def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)

def hwid():
    """Hashed Windows machine ID."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                        0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        guid = winreg.QueryValueEx(key, "MachineGuid")[0]
    return hashlib.sha256(guid.encode()).hexdigest()

def safe_hwid():
    try:
        return hwid()
    except OSError:
        return ""

def internet():
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=3).close()
            return True
        except OSError:
            pass
    return False

def already_running():
    """Hold a named lock while open. If it exists, show the open window instead."""
    global instance_lock  # kept until the app exits
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    instance_lock = kernel32.CreateMutexW(None, False, "NetworkHubLoader")
    if ctypes.get_last_error() != 183:  # 183 = already exists
        return False
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    hwnd = user32.FindWindowW(None, "Loader")
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # restore
        user32.SetForegroundWindow(hwnd)
    return True

class Api:
    def login(self, username, password):
        if not internet():
            return {"ok": False, "error": "No internet connection."}
        try:
            r = requests.post(f"{SERVER}/login", timeout=8,
                              json={"username": username, "password": password,
                                    "hwid": safe_hwid()})
            data = r.json()
            self._token = data.get("token")  # send this with later requests
            if data.get("ok"):
                threading.Thread(target=self._keep_alive, args=(data["token"],), daemon=True).start()
                try:  # saved in Windows Credential Manager
                    keyring.set_password("Loader", "last", json.dumps([username, password]))
                except keyring.errors.KeyringError:
                    pass
            return {"ok": data.get("ok", False), "error": data.get("error"), "left": data.get("left"),
                    "notice": data.get("notice"), "need_email": data.get("need_email")}
        except requests.ConnectionError:
            return {"ok": False, "error": "Can't reach the server. Is it running?"}
        except Exception as e:  # show the real cause on screen
            return {"ok": False, "error": f"Sign-in failed: {type(e).__name__}: {e}"}

    def online(self):
        return internet()

    def _post(self, path, data, timeout=8):
        try:
            return requests.post(f"{SERVER}{path}", json=data, timeout=timeout).json()
        except (requests.RequestException, ValueError):
            return {"ok": False, "error": "Can't reach the server."}

    def send_code(self, email):  # sending mail can be slow
        return self._post("/send-code", {"email": email}, timeout=30)

    def signup(self, username, password, key, email="", code=""):
        return self._post("/register", {"username": username, "password": password,
                                        "key": key, "email": email, "code": code})

    def forgot(self, username):
        return self._post("/forgot", {"username": username})

    def reset_password(self, username, code, password):
        return self._post("/reset", {"username": username, "code": code, "password": password})

    def set_email(self, email, code):
        return self._post("/email", {"token": getattr(self, "_token", None),
                                     "email": email, "code": code})

    def discord(self):
        webbrowser.open("https://discord.gg/EvpnGJPE8J")

    def chat(self, action, user="", text=""):
        try:
            r = requests.post(f"{SERVER}/chat", timeout=5, json={
                "token": getattr(self, "_token", None), "action": action,
                "user": user, "text": text})
            return r.json()
        except (requests.RequestException, ValueError):
            return {"ok": False, "error": "Can't reach the server."}

    def saved(self):
        try:
            return json.loads(keyring.get_password("Loader", "last") or "null")
        except (keyring.errors.KeyringError, ValueError):
            return None

    def _licensed(self):
        try:
            return requests.post(f"{SERVER}/check", json={"token": self._token}, timeout=5).status_code == 200
        except (requests.RequestException, AttributeError):
            return False

    def launch(self, game):
        if not self._licensed():
            return "Couldn't confirm your license with the server."
        if not internet():
            return "No internet connection."
        links = {"cs": "steam://rungameid/730", "rust": "steam://rungameid/252490",
                 "dayz": "steam://rungameid/221100",
                 "roblox": "roblox://", "r6": "steam://rungameid/359550",
                 "robrun": "steam://rungameid/4262460"}
        result = self._open(links.get(game))
        if result.startswith("Sent"):
            self._report(game)
        return result

    def _open(self, link):
        if not getattr(self, "_token", None) or not link:
            return "Sign in first."
        try:
            os.startfile(link)
            return "Sent to Windows. The game should open shortly."
        except OSError:
            return "Couldn't open it. Check the game or launcher is installed."

    def dashboard(self):
        glass.shape(window, 720, 540)

    def _keep_alive(self, token):
        misses = 0
        while self._token == token:
            time.sleep(2)
            try:
                r = requests.post(f"{SERVER}/ping", json={"token": token}, timeout=5)
                code = r.status_code
                if code == 200:
                    window.evaluate_js(f"setPlan({json.dumps(r.json().get('left'))})")
                if code == 200 and r.json().get("dots"):
                    window.evaluate_js(f"setDots({json.dumps(r.json()['dots'])})")
                if code == 200 and r.json().get("message"):
                    window.evaluate_js(f"announce({json.dumps(r.json()['message'])})")
            except (requests.RequestException, ValueError):
                code = None
            misses = 0 if code == 200 else misses + 1
            if code == 403:
                error = r.json().get("error") or "Your plan has ended."
                self._sign_out(error)
                window.evaluate_js(f"announce({json.dumps(error)})")
            elif code == 401:
                self._sign_out("Your session ended. Sign in again.")
            elif misses >= 4:  # one dropped request isn't an outage
                self._sign_out("Lost connection to the server.")

    def _sign_out(self, message):
        self._token = None
        self._attach_pressed = False
        window.evaluate_js(f"toLogin({json.dumps(message)})")
        glass.shape(window, 400, 540)

    def attach(self):
        self._attach_pressed = True  # reported with the next game load
        return "Attach selected. Now load a game."

    def _report(self, game):
        if not getattr(self, "_attach_pressed", False):
            return
        try:
            requests.post(f"{SERVER}/attach", json={"token": self._token, "game": game}, timeout=5)
            self._attach_pressed = False
        except requests.RequestException:
            pass

    def _logout(self):
        if getattr(self, "_token", None):
            try:
                requests.post(f"{SERVER}/logout", json={"token": self._token}, timeout=3)
            except requests.RequestException:
                pass

    def close(self):
        window.destroy()

if already_running():
    sys.exit()

api = Api()
# turn off the frameless drop shadow, which can show as pale corners
extra = {"shadow": False} if "shadow" in inspect.signature(webview.create_window).parameters else {}
window = webview.create_window("Loader", resource("ui.html"), js_api=api,
                               width=400, height=540, resizable=False,
                               frameless=True, easy_drag=True,
                               background_color="#10142b", transparent=glass.SEE_THROUGH, **extra)
window.events.loaded += lambda: glass.apply(window, 400, 540)
webview.start()
api._logout()  # runs after the window closes
