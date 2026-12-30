"""Server control window.  Run: py server_gui.py  (instead of server.py)"""
import ctypes, inspect, json, os, sys, threading, time, webview
from ctypes import wintypes
from collections import deque
from waitress import create_server
import server
import glass

EVENTS = deque(maxlen=200)

HISTORY = os.path.join(server.HERE, "activity.log")
if os.path.exists(HISTORY):
    with open(HISTORY, encoding="utf-8") as f:
        EVENTS.extend(f.read().splitlines()[-200:])

def log(*args, **kwargs):
    text = " ".join(str(a) for a in args)
    EVENTS.extend(text.splitlines())
    with open(HISTORY, "a", encoding="utf-8") as f:
        f.write(text + "\n")

TITLE = "Server Controller"

server.print = log  # send the server's messages to the window

def plan_text(s):
    if s is None:
        return "Lifetime"
    return "Expired" if s == 0 else f"{s // 86400}d {s % 86400 // 3600}h left"

class Api:
    def close(self):
        window.destroy()

    def minimize(self):
        window.minimize()

    def state(self):
        with server.LOCK:
            online = {name for name, _ in server.SESSIONS.values()}
        try:
            with open(server.LOCKS) as f:
                locks = json.load(f)
        except (OSError, ValueError):
            locks = {}
        users = [{"name": n, "online": n in online, "locked": n in locks,
                  "plan": plan_text(server.seconds_left(n)), "email": server.EMAILS.get(n, "")} for n in list(server.USERS)]
        return {"users": users, "events": list(EVENTS), "dots": server.DOTS}

    def dot(self, game, colour):
        server.set_dot(game, colour)
        log(f"{game} status set to {colour}")

    def send(self, text):
        result = server.send_message(text)
        log(result)
        return result

    def key(self, plan):
        value = server.generate_key(plan)
        log(f"Generated a {plan} key")
        return value

    def email(self, name, address):
        try:
            result = server.set_email(name, address)
        except OSError as e:
            result = f"Couldn't save: {e}"
        log(result)
        return result

    def create(self, name, password, plan, address=""):
        try:
            result = server.create_user(name, password, plan, address)
        except OSError as e:
            result = f"Couldn't save: {e}"
        log(result)
        return result

    def time(self, name, action, amount, unit):
        try:
            result = server.change_time(name, action, amount, unit)
        except OSError as e:
            result = f"Couldn't save: {e}"
        log(result)
        return result

    def kick(self, name):
        with server.LOCK:
            for token, (user, _) in list(server.SESSIONS.items()):
                if user == name:
                    del server.SESSIONS[token]
        log(f"{name} was kicked")

    def reset(self, name):
        with server.LOCK:
            try:
                with open(server.LOCKS) as f:
                    locks = json.load(f)
            except (OSError, ValueError):
                return
            if locks.pop(name, None):
                with open(server.LOCKS, "w") as f:
                    json.dump(locks, f, indent=2)
        log(f"HWID reset for {name}")

    def ban(self, name):
        try:
            result = server.delete_user(name)
        except (OSError, ValueError) as e:
            result = f"Couldn't delete: {e}"
        log(result)
        return result

PAGE = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0}
body{height:100vh;padding:20px;display:grid;grid-template:auto 1fr/270px 270px 1fr;user-select:none;overflow:hidden;gap:14px;color:#eef1ff;
 font:14px "Segoe UI",sans-serif;background:radial-gradient(circle at 15% 15%,#6a5cff 0,transparent 45%),
 radial-gradient(circle at 90% 80%,#12b9c9 0,transparent 45%),#10142b}
h1{grid-column:1/3;font-size:24px}h2{font-size:15px;margin:6px 0 10px}
#bar{justify-self:end}#bar button{width:30px;height:30px;padding:0;border-radius:50%}
::-webkit-scrollbar{width:6px}::-webkit-scrollbar-thumb{border-radius:6px;background:rgba(255,255,255,.25)}
.wide{width:100%;margin:0 0 14px;padding:10px;font-weight:600}button:active{transform:scale(.97)}
section{animation:enter .45s ease}@keyframes enter{from{opacity:0;transform:translateY(16px)}}
pre{user-select:text}
section{min-height:0;overflow:auto;border-radius:22px;padding:16px;background:rgba(255,255,255,.09);
 border:1px solid rgba(255,255,255,.22);backdrop-filter:blur(24px)}
.user{border-radius:16px;padding:12px;margin-bottom:10px;background:rgba(8,10,30,.35)}
.user b{display:block}.on{color:#9ff5c8}.off{color:#c3c9ea}
button{margin:8px 8px 0 0;padding:6px 14px;border-radius:999px;cursor:pointer;color:#fff;
 background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.28)}
button:hover{border-color:#8fe9f2}
input{width:100%;margin-bottom:8px;padding:10px 14px;border-radius:14px;color:#fff;font:inherit;
 background:rgba(8,10,30,.35);border:1px solid rgba(255,255,255,.18);outline:none}
input:focus{border-color:#8fe9f2}
.user button{margin:8px 4px 0 0;padding:5px 8px;font-size:13px}
#sub{margin-bottom:14px}#acts{display:grid;grid-template-columns:1fr 1fr;gap:8px}#acts button{margin:0}#tnote{margin-top:8px;min-height:18px}
#add{margin-bottom:14px}#note{margin-top:8px;min-height:18px}
.row{display:flex;align-items:center;gap:8px;margin-bottom:8px}.row span{flex:1}
.row button{width:22px;height:22px;margin:0;padding:0;opacity:.35}.row button[aria-pressed=true]{opacity:1;border:2px solid #fff}
#games{margin-bottom:14px}
select{width:100%;margin-bottom:8px;padding:9px;border-radius:12px;color:#fff;background:#1b2046;border:1px solid rgba(255,255,255,.18)}
#kout{margin-top:8px}
pre{font:13px Consolas,monospace;white-space:pre-wrap}
/* frosted glass */
html.glass,html.glass body{background:transparent!important}
input:focus{border-color:#8fe9f2}
section{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.28)}
.user,button,input{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.28)}
button:hover{border-color:#fff}
.wide{background:#fff;color:#1d2140}.wide:hover{background:#dfe6ff}
.user{padding:10px}.user button{padding:5px 7px;font-size:12px}
</style>
<h1>Server Controller</h1>
<div id="bar"><button aria-label="Minimize" onclick="pywebview.api.minimize()">&#8211;</button>
<button aria-label="Close" onclick="pywebview.api.close()">&#10005;</button></div>
<section aria-label="Controls">
<h2>Subscription time</h2>
<form id="sub">
 <select id="who" aria-label="Who to change"><option value="">Everyone</option></select>
 <input id="amt" type="number" min="0" step="any" value="1" aria-label="Amount">
 <select id="unit" aria-label="Unit"><option value="days">Days</option><option value="hours">Hours</option></select>
 <div id="acts">
  <button type="button" data-a="add">Add</button><button type="button" data-a="remove">Remove</button>
  <button type="button" data-a="set">Set to</button><button type="button" data-a="lifetime">Lifetime</button>
 </div>
 <p id="tnote" role="status"></p>
</form>
<h2>Account email</h2>
<form id="mailset">
 <select id="mwho" aria-label="Account"></select>
 <input id="maddr" type="email" placeholder="Email (empty removes it)" aria-label="Email" autocomplete="off">
 <button class="wide">Save email</button>
</form>
<h2>License keys</h2>
<form id="keys">
 <select id="klen" aria-label="Key length"></select>
 <button class="wide">Generate key</button>
 <input id="kout" readonly aria-label="Generated key">
 <button type="button" class="wide" id="copy">Copy key</button>
</form>
<h2>Message users</h2>
<form id="chat">
 <input id="say" placeholder="Message to online users" aria-label="Message" maxlength="200" autocomplete="off" required>
 <button class="wide">Send</button>
</form>
<h2>New account</h2>
<form id="add">
 <input id="nu" placeholder="Username" aria-label="New username" autocomplete="off" required>
 <input id="np" type="password" placeholder="Password" aria-label="New password" required>
 <input id="ne" type="email" placeholder="Email (optional)" aria-label="New email" autocomplete="off">
 <select id="nplan" aria-label="Plan"></select>
 <button class="wide">Create account</button>
</form>
<p id="note" role="status"></p>
</section>
<section aria-label="Games and accounts"><h2>Game status</h2><div id="games"></div>
<h2>Accounts</h2><div id="users"></div></section>
<section id="box" aria-label="Activity"><h2>Activity</h2><pre id="events"></pre></section>
<script>
let audio;
document.addEventListener("click", e => {
  if (!e.target.closest("button")) return;
  audio ||= new AudioContext();
  const osc = audio.createOscillator(), gain = audio.createGain(), t = audio.currentTime;
  osc.frequency.setValueAtTime(900, t);
  osc.frequency.exponentialRampToValueAtTime(300, t + 0.05);
  gain.gain.setValueAtTime(0.12, t);
  gain.gain.exponentialRampToValueAtTime(0.001, t + 0.06);
  osc.connect(gain).connect(audio.destination);
  osc.start(t); osc.stop(t + 0.06);
}, true);
const el = (tag, text, cls) => Object.assign(document.createElement(tag), {textContent: text, className: cls || ""});
let last = "", lastDots = "";
const names = {cs:"Counter-Strike 2", rust:"Rust", dayz:"DayZ", roblox:"Roblox", r6:"Rainbow Six Siege", robrun:"ROB RUN"};
const colours = {red:"#ff5c6c", green:"#3ee68a", blue:"#4da3ff"};
function drawGames(dots) {
  if (JSON.stringify(dots) === lastDots) return;
  lastDots = JSON.stringify(dots);
  games.replaceChildren(...Object.keys(names).map(g => {
    const row = el("div", "", "row");
    row.append(el("span", names[g]));
    for (const c in colours) {
      const b = el("button", "");
      b.style.background = colours[c];
      b.setAttribute("aria-label", names[g] + " " + c);
      b.setAttribute("aria-pressed", dots[g] === c);
      b.onclick = () => pywebview.api.dot(g, c);
      row.append(b);
    }
    return row;
  }));
}
chat.onsubmit = async e => {
  e.preventDefault();
  note.textContent = await pywebview.api.send(say.value);
  say.value = "";
};
for (const n of ["1 day", "3 days", "7 days", "15 days", "1 month", "1 year", "Lifetime"]) {
  klen.append(el("option", n)); nplan.append(el("option", n));
}
sub.onsubmit = e => e.preventDefault();
const fillMail = () => { maddr.value = mwho.selectedOptions[0]?.dataset.email || ""; };
mwho.onchange = fillMail;
mailset.onsubmit = async e => {
  e.preventDefault();
  const name = mwho.value, address = maddr.value.trim();
  if (!name) return;
  if (confirm(address ? "Set " + name + "'s email to " + address + "?" : "Remove " + name + "'s email?"))
    note.textContent = await pywebview.api.email(name, address);
};
document.querySelectorAll("#acts button").forEach(b => b.onclick = async () => {
  if (who.selectedIndex < 0) { tnote.textContent = "Choose who to change."; return; }
  const name = who.value || null;
  if (!name && !confirm(b.textContent + ": apply to EVERY user?")) return;
  tnote.textContent = await pywebview.api.time(name, b.dataset.a, amt.value, unit.value);
});
copy.onclick = () => { if (!kout.value) return; kout.select(); document.execCommand("copy"); note.textContent = "Key copied."; };
keys.onsubmit = async e => { e.preventDefault(); kout.value = await pywebview.api.key(klen.value); };
add.onsubmit = async e => {
  e.preventDefault();
  note.textContent = await pywebview.api.create(nu.value, np.value, nplan.value, ne.value);
  if (note.textContent.startsWith("Created")) add.reset();
};
async function refresh() {
  const s = await pywebview.api.state();
  drawGames(s.dots);
  const now = JSON.stringify(s.users);
  if (now !== last) {
    last = now;
    const picked = who.value;
    who.replaceChildren(new Option("Everyone", ""), ...s.users.map(u => new Option(u.name, u.name)));
    who.value = picked;
    const chosen = mwho.value;
    mwho.replaceChildren(...s.users.map(u => Object.assign(new Option(u.name, u.name), {title: u.email})));
    s.users.forEach((u, i) => mwho.options[i].dataset.email = u.email);
    if (s.users.some(u => u.name === chosen)) mwho.value = chosen;
    if (document.activeElement !== maddr) fillMail();
    if (who.selectedIndex < 0) who.selectedIndex = -1;
    users.replaceChildren(...s.users.map(u => {
      const card = el("div", "", "user");
      card.append(el("b", u.name), el("span", (u.online ? "Online" : "Offline") + (u.locked ? " · HWID locked" : "") + " · " + u.plan, u.online ? "on" : "off"), el("br", ""));
      const kick = el("button", "Kick"), reset = el("button", "Reset HWID"), ban = el("button", "Ban user");
      kick.onclick = () => pywebview.api.kick(u.name);
      reset.onclick = () => pywebview.api.reset(u.name);
      ban.onclick = async () => {
        if (confirm("Ban " + u.name + "? This deletes their account.")) note.textContent = await pywebview.api.ban(u.name);
      };
      if (u.email) card.append(el("span", u.email, "off"));
      card.append(kick, reset, ban);
      return card;
    }));
  }
  const text = s.events.join("\\n");
  if (events.textContent !== text) { events.textContent = text; box.scrollTop = box.scrollHeight; }
}
addEventListener("pywebviewready", () => setInterval(refresh, 1000));
</script>"""

if __name__ == "__main__":
    http = create_server(server.app, **server.SERVE)
    threading.Thread(target=http.run, daemon=True).start()
    log("Server running on 127.0.0.1:5000")
    extra = {"shadow": False} if "shadow" in inspect.signature(webview.create_window).parameters else {}
    window = webview.create_window(TITLE, html=PAGE, js_api=Api(), width=960, height=620,
                                   resizable=False, frameless=True, easy_drag=True,
                                   background_color="#10142b", transparent=glass.SEE_THROUGH, **extra)
    window.events.loaded += lambda: glass.apply(window, 960, 620)
    webview.start()
