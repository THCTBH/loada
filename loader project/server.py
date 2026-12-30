"""Auth server.  Run: python server.py"""
import json, os, re, secrets, smtplib, ssl, sys, threading, time
from email.message import EmailMessage
from flask import Flask, request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash

# data files sit next to the .exe when built (__file__ is a temporary folder there)
HERE = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
app = Flask(__name__)
# Waitress settings: trust the visitor IP only when it comes from Caddy on this PC
SERVE = dict(host="127.0.0.1", port=5000, threads=8, max_request_body_size=16384,
             trusted_proxy="127.0.0.1", trusted_proxy_headers={"x-forwarded-for"},
             clear_untrusted_proxy_headers=True)
# Test account only.
USERS = {"Networkinglol": generate_password_hash("M@1"),
         "1": generate_password_hash("2")}
FAILS = {}  # ip -> recent failure times
LOCK = threading.Lock()
TIMEOUT = 30  # seconds without a check-in before a user counts as offline
SESSIONS = {}  # token -> (user, expiry)

LOCKS = os.path.join(HERE, "hwid_locks.json")

def hwid_matches(user, hwid):  # call while holding LOCK
    """The first PC to sign in to an account becomes the only one allowed."""
    if not re.fullmatch(r"[0-9a-f]{64}", hwid):
        return False
    try:
        with open(LOCKS) as f:
            locks = json.load(f)
    except FileNotFoundError:
        locks = {}
    if user not in locks:
        locks[user] = hwid
        with open(LOCKS, "w") as f:
            json.dump(locks, f, indent=2)
    return locks[user] == hwid

# users.json holds password hashes only; once it exists it replaces the test list above
USERS_FILE = os.path.join(HERE, "users.json")
if os.path.exists(USERS_FILE):
    with open(USERS_FILE, encoding="utf-8") as f:
        USERS = json.load(f)

PLAN_DAYS = {"1 day": 1, "3 days": 3, "7 days": 7, "15 days": 15, "1 month": 30,
             "1 year": 365, "Lifetime": None}
KEYS_FILE = os.path.join(HERE, "keys.json")    # licence keys
PLANS_FILE = os.path.join(HERE, "plans.json")  # expiry per user; no entry = lifetime

def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def save(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(path + ".tmp", path)

KEYS, PLANS = load(KEYS_FILE), load(PLANS_FILE)

NOTICES_FILE = os.path.join(HERE, "notices.json")  # users to tell about a time edit
NOTICES = load(NOTICES_FILE)

def amount_text(seconds):
    minutes = round(abs(seconds) / 60)
    parts = ((minutes // 1440, "day"), (minutes % 1440 // 60, "hour"), (minutes % 60, "minute"))
    return " ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in parts if n) or "less than a minute"

def change_text(user):
    """What happened to a user's time, from their unseen notice."""
    change = NOTICES.get(user)
    if isinstance(change, float) and round(abs(change) / 60):  # net amount added or removed
        word = "added to" if change > 0 else "removed from"
        return f"{amount_text(change)} {'was' if amount_text(change).startswith('1 ') else 'were'} {word} your subscription."
    return "Your subscription time was changed."

def time_notice(user):
    s = seconds_left(user)
    if s is None:
        return "Your subscription was changed. You now have lifetime access."
    return f"{change_text(user)} Time left: {s // 86400}d {s % 86400 // 3600}h {s % 3600 // 60}m."

def take_notice(user):  # call while holding LOCK; each notice is shown once
    if user not in NOTICES:
        return None
    message = time_notice(user)
    del NOTICES[user]
    save(NOTICES_FILE, NOTICES)
    return message

def seconds_left(user):
    end = PLANS.get(user)
    return None if end is None else max(0, int(end - time.time()))

def end_time(plan, current=0):
    days = PLAN_DAYS[plan]
    return None if days is None else max(time.time(), current) + days * 86400

def generate_key(plan):
    if plan not in PLAN_DAYS:
        return ""
    key = "NH-" + "-".join(secrets.token_hex(3).upper() for _ in range(4))
    with LOCK:
        KEYS[key] = {"plan": plan, "used_by": None}
        save(KEYS_FILE, KEYS)
    return key

def too_many(ip):
    FAILS[ip] = [t for t in FAILS.get(ip, []) if time.time() - t < 60]
    return len(FAILS[ip]) >= 5

@app.post("/register")
def register():
    """New account, or renewal of an existing one, using an unused key."""
    ip = request.remote_addr
    if too_many(ip):
        return jsonify(ok=False, error="Too many tries. Wait a minute."), 429
    data = request.get_json(silent=True) or {}
    name = str(data.get("username", "")).strip()
    pw = str(data.get("password", ""))
    key = str(data.get("key", "")).strip().upper()
    email = str(data.get("email", "")).strip()
    def fail(message):
        FAILS[ip].append(time.time())
        return jsonify(ok=False, error=message), 400
    with LOCK:
        info = KEYS.get(key)
        if not info or info["used_by"]:
            return fail("That licence key is invalid or already used.")
        if name in USERS:
            if not check_password_hash(USERS[name], pw):
                return fail("Username taken, or wrong password for renewal.")
            if PLANS.get(name) is None:
                return fail("This account already has lifetime access.")
        else:
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,24}", name) or len(pw) < 6:
                return fail("Use letters or numbers for the name, and 6+ characters for the password.")
        if not has_email(name):  # new account, or an old one with no email
            if not valid_email(email):
                return fail("Enter a valid email address.")
            if not check_code(email, str(data.get("code", "")).strip()):
                return fail("That email code is wrong or has expired.")
            del CODES[email.lower()]
            store_email(name, email)
        if name not in USERS:
            USERS[name] = generate_password_hash(pw)
            save(USERS_FILE, USERS)
        PLANS[name] = end_time(info["plan"], PLANS.get(name) or 0)
        info["used_by"] = name
        save(PLANS_FILE, PLANS)
        save(KEYS_FILE, KEYS)
    print(f"{name} redeemed a {info['plan']} key", flush=True)
    return jsonify(ok=True)

# ---- account emails and password reset ----
EMAILS_FILE = os.path.join(HERE, "emails.json")       # username -> email address
EMAIL_CONFIG = os.path.join(HERE, "email_config.json")  # your sending account; server only
EMAILS = load(EMAILS_FILE)
RESETS = {}    # user -> {"hash", "expires", "tries"}; cleared when the server restarts
RESET_SENT = {}  # user -> times a code was sent in the last hour

def valid_email(text):
    return len(text) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text) is not None

def has_email(name):
    return valid_email(EMAILS.get(name, ""))

def store_email(name, email):  # call while holding LOCK; "" removes it
    if email:
        EMAILS[name] = email
    else:
        EMAILS.pop(name, None)
    RESETS.pop(name, None)  # a code sent to the old address stops working
    save(EMAILS_FILE, EMAILS)

def set_email(name, email):
    """Used by the admin window."""
    email = email.strip()
    with LOCK:
        if name not in USERS:
            return "No such user."
        if email and not valid_email(email):
            return "That email address doesn't look right."
        store_email(name, email)
    return f"Saved email for {name}." if email else f"Removed email for {name}."

def mail_settings():
    try:
        cfg = load(EMAIL_CONFIG)
    except (OSError, ValueError):
        return None
    return cfg if cfg.get("address") and cfg.get("password") else None

CODES = {}       # email -> {"hash", "expires", "tries"}; proves the inbox is theirs
CODE_SENDS = {}  # ip or email -> times a verification code was sent

def check_code(email, code):  # call while holding LOCK; the caller removes a used code
    entry = CODES.get(email.lower())
    if not entry or time.time() >= entry["expires"]:
        return False
    if check_password_hash(entry["hash"], code):
        return True
    entry["tries"] += 1
    if entry["tries"] >= 5:
        del CODES[email.lower()]
    return False

def send_mail(cfg, to, subject, body):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = cfg["address"], to, subject
    message.set_content(body)
    host, port = cfg.get("host", "smtp.gmail.com"), int(cfg.get("port", 587))
    context = ssl.create_default_context()
    try:
        if port == 465:  # encrypted from the start
            connection = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
        else:
            connection = smtplib.SMTP(host, port, timeout=20)
        with connection as smtp:
            if port != 465:
                smtp.starttls(context=context)
            smtp.login(cfg["address"], cfg["password"])
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException) as e:
        print(f"Email failed: {type(e).__name__}: {e}", flush=True)
        return False

@app.post("/send-code")
def send_code():
    """Email a verification code before an address is saved to an account."""
    ip = request.remote_addr
    email = str((request.get_json(silent=True) or {}).get("email", "")).strip()
    if not valid_email(email):
        return jsonify(ok=False, error="Enter a valid email address.")
    cfg = mail_settings()
    if not cfg:
        return jsonify(ok=False, error="Email isn't set up on the server yet.")
    with LOCK:
        now = time.time()
        by_ip = [t for t in CODE_SENDS.get(ip, []) if now - t < 3600]
        by_email = [t for t in CODE_SENDS.get(email.lower(), []) if now - t < 3600]
        if len(by_ip) >= 10 or len(by_email) >= 5 or (by_email and now - by_email[-1] < 60):
            return jsonify(ok=False, error="Wait a while before asking for another code.")
        CODE_SENDS[ip], CODE_SENDS[email.lower()] = by_ip + [now], by_email + [now]
        code = f"{secrets.randbelow(1000000):06d}"
        CODES[email.lower()] = {"hash": generate_password_hash(code), "expires": now + 900, "tries": 0}
    body = (f"Your verification code is: {code}\n\n"
            "It works for 15 minutes. If you didn't ask for this, ignore this email.\n")
    if not send_mail(cfg, email, "Your verification code", body):
        return jsonify(ok=False, error="Couldn't send the email. Check the address and try again.")
    return jsonify(ok=True)

@app.post("/email")
def account_email():
    """Signed-in user with no email adds one. It can't be changed afterwards."""
    data = request.get_json(silent=True) or {}
    with LOCK:
        session = SESSIONS.get(str(data.get("token", "")))
        if not session:
            return jsonify(ok=False, error="Sign in again."), 401
        me = session[0]
        if has_email(me):
            return jsonify(ok=False, error="This account's email can't be changed."), 403
        email = str(data.get("email", "")).strip()
        if not valid_email(email):
            return jsonify(ok=False, error="That email address doesn't look right.")
        if not check_code(email, str(data.get("code", "")).strip()):
            return jsonify(ok=False, error="That code is wrong or has expired.")
        del CODES[email.lower()]
        store_email(me, email)
    return jsonify(ok=True)

@app.post("/forgot")
def forgot():
    """Email a reset code. The answer is the same whether or not the account exists."""
    ip = request.remote_addr
    name = str((request.get_json(silent=True) or {}).get("username", "")).strip()
    cfg = mail_settings()
    if not cfg:
        return jsonify(ok=False, error="Password reset email isn't set up yet.")
    with LOCK:
        if too_many(ip):
            return jsonify(ok=False, error="Too many tries. Wait a minute."), 429
        FAILS[ip].append(time.time())  # every request counts, to stop spamming
        now = time.time()
        sent = [t for t in RESET_SENT.get(name, []) if now - t < 3600]
        if name in USERS and name in EMAILS and len(sent) < 5 and (not sent or now - sent[-1] >= 60):
            code = f"{secrets.randbelow(1000000):06d}"
            RESETS[name] = {"hash": generate_password_hash(code), "expires": now + 900, "tries": 0}
            RESET_SENT[name] = sent + [now]
            body = (f"Hi {name},\n\nYour password reset code is: {code}\n\n"
                    "It works for 15 minutes. If you didn't ask for this, ignore this email.\n")
            threading.Thread(target=send_mail, daemon=True,
                             args=(cfg, EMAILS[name], "Your password reset code", body)).start()
    return jsonify(ok=True)

@app.post("/reset")
def reset_password():
    ip = request.remote_addr
    data = request.get_json(silent=True) or {}
    name = str(data.get("username", "")).strip()
    code = str(data.get("code", "")).strip()
    pw = str(data.get("password", ""))
    if len(pw) < 6:
        return jsonify(ok=False, error="Use 6+ characters for the new password.")
    with LOCK:
        if too_many(ip):
            return jsonify(ok=False, error="Too many tries. Wait a minute."), 429
        entry = RESETS.get(name)
        good = (entry is not None and name in USERS and time.time() < entry["expires"]
                and check_password_hash(entry["hash"], code))
        if not good:
            FAILS[ip].append(time.time())
            if entry:
                entry["tries"] += 1
                if entry["tries"] >= 5:
                    del RESETS[name]
            return jsonify(ok=False, error="That code is wrong or has expired.")
        users = {**USERS, name: generate_password_hash(pw)}
        save(USERS_FILE, users)
        USERS[name] = users[name]
        del RESETS[name]
        for token, (user, _) in list(SESSIONS.items()):  # sign out anyone using the old password
            if user == name:
                del SESSIONS[token]
                INBOX.pop(token, None)
    print(f"{name} reset their password", flush=True)
    return jsonify(ok=True)

def create_user(name, password, plan="Lifetime", email=""):
    name, email = name.strip(), email.strip()
    if email and not valid_email(email):
        return "That email address doesn't look right."
    if not name or not password:
        return "Enter a username and password."
    if plan not in PLAN_DAYS:
        return "Choose a plan."
    with LOCK:
        if name in USERS:
            return "That username already exists."
        users = {**USERS, name: generate_password_hash(password)}
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(users, f, indent=2)
        USERS[name] = users[name]
        PLANS[name] = end_time(plan)
        save(PLANS_FILE, PLANS)
        if email:
            store_email(name, email)
    return f"Created {name}."

def delete_user(name):
    """Remove an account, its plan, PC lock and any open session."""
    with LOCK:
        if name not in USERS:
            return "No such user."
        save(USERS_FILE, {n: h for n, h in USERS.items() if n != name})
        del USERS[name]
        store_email(name, "")
        if PLANS.pop(name, None) is not None:
            save(PLANS_FILE, PLANS)
        if name in NOTICES:
            del NOTICES[name]
            save(NOTICES_FILE, NOTICES)
        locks = load(LOCKS)
        if locks.pop(name, None):
            save(LOCKS, locks)
        for token, (user, _) in list(SESSIONS.items()):
            if user == name:
                del SESSIONS[token]
                INBOX.pop(token, None)
        forget_chat(name)
    return f"Banned {name}. Account deleted."

def change_time(name, action, amount=0, unit="days"):
    """Add, remove, set or make lifetime. name=None means every user."""
    seconds = 0
    if action != "lifetime":
        try:
            seconds = float(amount) * {"hours": 3600, "days": 86400}[unit]
        except (ValueError, KeyError):
            return "Enter a number."
        if not 0 < seconds <= 36500 * 86400:
            return "Enter a number above 0, up to 36500 days."
    if action not in ("add", "remove", "set", "lifetime"):
        return "Unknown action."
    with LOCK:
        if name is not None and name not in USERS:
            return "No such user."
        now, changed, plans = time.time(), 0, dict(PLANS)
        for user in USERS if name is None else [name]:
            end = plans.get(user)
            if name is None and action in ("add", "remove") and end is not None and end <= now:
                continue  # adding or removing for everyone leaves expired accounts alone
            if action == "lifetime":
                new = None
            elif action == "set":
                new = now + seconds
            elif end is None:  # lifetime has no time to add to or take from
                continue
            elif action == "add":
                new = max(now, end) + seconds  # expired plans restart from now
            else:
                new = max(now, end - seconds)
            if action in ("add", "remove"):
                delta = float(new - max(now, end))
                before = NOTICES.get(user, 0.0)  # edits they haven't seen add up
                if delta:
                    NOTICES[user] = before + delta if isinstance(before, float) else None
            elif new != end:
                NOTICES[user] = None  # set or lifetime: no single amount
            plans[user] = new
            changed += 1
        if not changed:
            return ("Nothing changed: lifetime plans need Set first." if name is not None
                    else "Nothing changed: no accounts have time left.")
        save(PLANS_FILE, plans)
        PLANS.update(plans)
        save(NOTICES_FILE, NOTICES)
    who = name if name is not None else f"{changed} user(s)"
    if action == "lifetime":
        return f"Gave {who} lifetime."
    length = f"{float(amount):g} {unit}"
    return {"add": f"Added {length} to {who}.", "remove": f"Removed {length} from {who}.",
            "set": f"Set {who} to {length} left."}[action]

INBOX = {}  # session token -> message waiting for that app

def send_message(text):
    text = text.strip()[:200]
    if not text:
        return "Type a message first."
    with LOCK:
        drop_stale()
        for token in SESSIONS:
            INBOX[token] = text
        count = len(SESSIONS)
    return f"Message sent to {count} online user(s): {text}"

DOTS_FILE = os.path.join(HERE, "game_status.json")
DOTS = dict.fromkeys(("cs", "rust", "dayz", "roblox", "r6", "robrun"), "green")
if os.path.exists(DOTS_FILE):
    with open(DOTS_FILE) as f:
        DOTS.update(json.load(f))

def set_dot(game, colour):
    if game in DOTS and colour in ("red", "green", "blue"):
        with LOCK:
            DOTS[game] = colour
            with open(DOTS_FILE, "w") as f:
                json.dump(DOTS, f)

def status(user, state):
    online = ", ".join(name for name, _ in SESSIONS.values()) or "nobody"
    print(f"{time.strftime('%I:%M:%S %p')}  {user} is {state}. Online now: {online}", flush=True)

def drop_stale():  # call while holding LOCK
    for token, (user, seen) in list(SESSIONS.items()):
        if time.time() - seen > TIMEOUT:
            del SESSIONS[token]
            status(user, "OFFLINE (stopped responding)")

def watch():
    while True:
        time.sleep(5)
        with LOCK:
            drop_stale()

threading.Thread(target=watch, daemon=True).start()

@app.post("/login")
def login():
    ip, now = request.remote_addr, time.time()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if now - t < 60]
    if len(FAILS[ip]) >= 5:
        return jsonify(ok=False, error="Too many tries. Wait a minute."), 429
    data = request.get_json(silent=True) or {}
    user = str(data.get("username", ""))
    pw = str(data.get("password", ""))
    if user in USERS and check_password_hash(USERS[user], pw):
        if seconds_left(user) == 0:
            changed = change_text(user) + " " if user in NOTICES else ""
            return jsonify(ok=False, error=changed + "Your plan has ended. Use Register with a new key."), 403
        with LOCK:
            if not hwid_matches(user, str(data.get("hwid", ""))):
                print(f"Blocked {user}: different PC (IP {ip})", flush=True)
                return jsonify(ok=False, error="This account is locked to another PC."), 403
            drop_stale()
            if any(name == user for name, _ in SESSIONS.values()):
                print(f"Blocked second sign-in for {user} from {ip}", flush=True)
                return jsonify(ok=False, error="This account is already signed in."), 409
            token = secrets.token_urlsafe(32)
            SESSIONS[token] = (user, now)
            status(user, "ONLINE")
            notice = take_notice(user)
        hw = re.sub(r"[^0-9a-f]", "", str(data.get("hwid", "")))[:16].upper()
        entry = (f"Time:     {time.strftime('%d %b %Y, %I:%M:%S %p')}\n"
                              f"User:     {user}\n"
                 f"IP:       {ip}\n"
                 f"HWID:     {'-'.join(hw[i:i+4] for i in range(0, len(hw), 4)) or 'not received'}\n"
                 + "-" * 34)
        print(entry, flush=True)
        return jsonify(ok=True, token=token, left=seconds_left(user), notice=notice,
                       need_email=not has_email(user))
    FAILS[ip].append(now)
    return jsonify(ok=False, error="Wrong username or password."), 401

@app.post("/ping")
def ping():
    token = str((request.get_json(silent=True) or {}).get("token", ""))
    with LOCK:
        if token not in SESSIONS:
            return jsonify(ok=False), 401
        user = SESSIONS[token][0]
        if seconds_left(user) == 0:
            del SESSIONS[token]
            status(user, "OFFLINE (plan ended)")
            changed = change_text(user) + " " if user in NOTICES else ""
            return jsonify(ok=False, error=changed + "Your plan has ended. Use Register with a new key."), 403
        SESSIONS[token] = (user, time.time())
        message = INBOX.pop(token, None)
        notice = take_notice(user)  # time was edited while they're online
        if notice:
            message = " ".join(filter(None, (notice, message)))
    return jsonify(ok=True, message=message, dots=DOTS, left=seconds_left(user))

@app.post("/attach")
def attach():
    data = request.get_json(silent=True) or {}
    token = str(data.get("token", ""))
    games = {"cs": "Counter-Strike 2", "rust": "Rust", "dayz": "DayZ", "roblox": "Roblox",
             "r6": "Rainbow Six Siege", "robrun": "ROB RUN"}
    game = games.get(str(data.get("game", "")), "unknown game")
    with LOCK:
        session = SESSIONS.get(token)
    if not session:
        return jsonify(ok=False), 401
    print(f"{time.strftime('%I:%M:%S %p')}  {session[0]} pressed Attach, then loaded {game}", flush=True)
    return jsonify(ok=True)

@app.post("/check")
def check():
    """Is this session's licence valid right now?"""
    token = str((request.get_json(silent=True) or {}).get("token", ""))
    with LOCK:
        session = SESSIONS.get(token)
    if not session or seconds_left(session[0]) == 0 or not has_email(session[0]):
        return jsonify(ok=False), 403
    return jsonify(ok=True)

# ---- friends and chat ----
CHAT_FILE = os.path.join(HERE, "chat.json")
CHAT = {"friends": {}, "requests": {}, "messages": {}, "unread": {},
        "received": {}, "blocked": {}, "muted": {}, "notes": {}, **load(CHAT_FILE)}
SENT = {}  # user -> recent send times

def pair(a, b):
    return "|".join(sorted((a, b)))  # names can't contain "|" when made by /register

def befriend(a, b):  # call while holding LOCK
    for x, y in ((a, b), (b, a)):
        CHAT["friends"].setdefault(x, [])
        if y not in CHAT["friends"][x]:
            CHAT["friends"][x].append(y)
        if y in CHAT["requests"].get(x, []):
            CHAT["requests"][x].remove(y)

def forget_chat(name):  # call while holding LOCK; a new account can't inherit old chats
    for part in ("friends", "requests", "unread", "received", "blocked", "muted", "notes"):
        CHAT[part].pop(name, None)
        for other, value in CHAT[part].items():
            if name in value:
                value.pop(name) if isinstance(value, dict) else value.remove(name)
    for key in [k for k in CHAT["messages"] if name in k.split("|")]:
        del CHAT["messages"][key]
    save(CHAT_FILE, CHAT)

def unlink(a, b):  # call while holding LOCK; ends the friendship and any pending requests
    for x, y in ((a, b), (b, a)):
        for part in ("friends", "requests"):
            if y in CHAT[part].get(x, []):
                CHAT[part][x].remove(y)
        CHAT["unread"].get(x, {}).pop(y, None)

def chat_action(me, action, other, text):  # call while holding LOCK; returns an error or None
    friends = CHAT["friends"].get(me, [])
    mine = CHAT["requests"].get(me, [])
    if action == "add":
        if other == me:
            return "You can't add yourself."
        if other not in USERS:
            return "No user with that username."
        if other in CHAT["blocked"].get(me, []):
            return "You blocked that user. Unblock them first."
        if me in CHAT["blocked"].get(other, []):
            return None  # looks sent, but never reaches them
        if other in friends:
            return "You're already friends."
        if other in mine:  # they asked first
            befriend(me, other)
        else:
            theirs = CHAT["requests"].setdefault(other, [])
            if me in theirs:
                return "Request already sent."
            if len(theirs) >= 50:
                return "That user has too many pending requests."
            theirs.append(me)
    elif action in ("accept", "decline"):
        if other not in mine:
            return "That request is no longer there."
        if action == "accept":
            befriend(me, other)
        else:
            mine.remove(other)
    elif action == "send":
        if other not in friends:
            return "You can only message friends."
        text = text.strip()[:500]
        if not text:
            return "Type a message first."
        now = time.time()
        SENT[me] = [t for t in SENT.get(me, []) if now - t < 10]
        if len(SENT[me]) >= 10:
            return "Slow down a moment."
        SENT[me].append(now)
        log = CHAT["messages"].setdefault(pair(me, other), [])
        log.append([me, int(now), text])
        del log[:-100]  # keep the last 100 per conversation
        unread = CHAT["unread"].setdefault(other, {})
        unread[me] = unread.get(me, 0) + 1
        received = CHAT["received"].setdefault(other, {})  # only goes up; drives the ding
        received[me] = received.get(me, 0) + 1
    elif action == "block":
        if other == me or other not in USERS:
            return "You can't block that user."
        blocked = CHAT["blocked"].setdefault(me, [])
        if other not in blocked:
            blocked.append(other)
        unlink(me, other)
    elif action == "unblock":
        if other in CHAT["blocked"].get(me, []):
            CHAT["blocked"][me].remove(other)
    elif action == "clear":  # deletes my copy; the other person keeps theirs
        log = CHAT["messages"].get(pair(me, other), [])
        for m in log:
            if len(m) < 4:
                m.append([])  # names of people who deleted this message
            if me not in m[3]:
                m[3].append(me)
        log[:] = [m for m in log if len(m[3]) < 2]  # both deleted it: erase it
        CHAT["unread"].get(me, {}).pop(other, None)
    elif action in ("unfriend", "mute", "unmute", "note"):
        if other not in friends:
            return "You're not friends with that user."
        if action == "unfriend":
            unlink(me, other)
        elif action == "note":  # private to the person who wrote it
            notes = CHAT["notes"].setdefault(me, {})
            text = text.strip()[:200]
            if text:
                notes[other] = text
            else:
                notes.pop(other, None)
        else:
            muted = CHAT["muted"].setdefault(me, [])
            if action == "mute" and other not in muted:
                muted.append(other)
            elif action == "unmute" and other in muted:
                muted.remove(other)
    else:
        return "Unknown action."
    save(CHAT_FILE, CHAT)

@app.post("/chat")
def chat():
    data = request.get_json(silent=True) or {}
    action = str(data.get("action", ""))
    other = str(data.get("user", "")).strip()
    with LOCK:
        session = SESSIONS.get(str(data.get("token", "")))
        if not session or seconds_left(session[0]) == 0:
            return jsonify(ok=False, error="Sign in again."), 401
        if not has_email(session[0]):
            return jsonify(ok=False, error="Add your email first."), 403
        me = session[0]  # the sender always comes from the session, never the request
        error = None
        if action != "sync":
            error = chat_action(me, action, other, str(data.get("text", "")))
        friends = CHAT["friends"].get(me, [])
        unread = CHAT["unread"].get(me, {})
        messages = []
        if other in friends:
            messages = [m[:3] for m in CHAT["messages"].get(pair(me, other), [])
                        if len(m) < 4 or me not in m[3]]
            if action in ("sync", "send") and unread.pop(other, None):
                save(CHAT_FILE, CHAT)
        online = {name for name, _ in SESSIONS.values()}
        return jsonify(ok=not error, error=error, me=me, messages=messages,
                       requests=CHAT["requests"].get(me, []),
                       blocked=CHAT["blocked"].get(me, []),
                       friends=[{"name": f, "online": f in online, "unread": unread.get(f, 0),
                                 "received": CHAT["received"].get(me, {}).get(f, 0),
                                 "muted": f in CHAT["muted"].get(me, []),
                                 "note": CHAT["notes"].get(me, {}).get(f, "")}
                                for f in friends])

@app.post("/logout")
def logout():
    with LOCK:
        session = SESSIONS.pop(str((request.get_json(silent=True) or {}).get("token", "")), None)
        if session:
            status(session[0], "OFFLINE (closed the app)")
    return jsonify(ok=True)

if __name__ == "__main__":
    from waitress import serve
    serve(app, **SERVE)
