import json
import os
import re
import requests 
import uuid
from flask import Flask, g, jsonify, request, send_file
import time
from collections import defaultdict, deque
MODEL = "openai/gpt-oss-120b"
URL = "https://api.groq.com/openai/v1/chat/completions"
API_KEY = os.environ.get("GROQ_API_KEY", "")
MEMORY_FILE = "memory.json"

SYSTEM = """Ты Бадди, дружелюбный ИИ-друг для подростков.
Всегда честно говоришь, что ты ИИ, а не человек.
Отвечай по-русски, коротко: 1-3 предложения.
Никогда не проси фото, адрес, школу, телефон и другие личные данные.
Если человеку плохо или опасно, посоветуй рассказать взрослому, которому он доверяет."""

PATTERNS = [
    (r"меня зовут\s+([А-Яа-яЁёA-Za-z\-]+)", "Имя собеседника: {}"),
    (r"мне\s+(\d{1,2})\s+(?:лет|год)", "Возраст собеседника: {}"),
    (r"я (?:люблю|обожаю)\s+(.+)", "Собеседник любит: {}"),
    (r"запомни[,:]?\s+(.+)", "{}"),
]


CRISIS = r"не хочу жить|хочу умереть|покончить с собой|суицид|самоубий|режу себя"        
CRISIS_REPLY = ("Мне очень жаль, что тебе так тяжело. Я ИИ, и тут нужен живой человек. "
    "Расскажи взрослому, которому доверяешь, прямо сейчас. "
    "В ОАЭ можно бесплатно позвонить на детскую линию: 116111. "
    "Если опасность прямо сейчас, звони 999.")

def load_memory():
    if os.path.exists(MEMORY_FILE):
        with open(MEMORY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return {"facts": [], "history": data}
        return data
    return {"facts": [], "history": []}


def save_memory():
    memory["history"] = memory["history"][-200:]

def remember_facts(text):
    for pattern, template in PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            fact = template.format(m.group(1).strip().rstrip(".!"))
            if fact.startswith("Имя собеседника"):
                memory["facts"] = [f for f in memory["facts"] if not f.startswith("Имя собеседника")]
            if fact not in memory["facts"]:
                memory["facts"].append(fact)


def ask(text):
    if re.search(CRISIS, text, re.IGNORECASE):
        memory["history"] += [{"role": "user", "content": text},
                              {"role": "assistant", "content": CRISIS_REPLY}]
        save_memory()
        return CRISIS_REPLY
    remember_facts(text)
    memory["history"].append({"role": "user", "content": text})
    system = SYSTEM
    if memory["facts"]:
        system += "\n\nЧто ты точно знаешь о собеседнике (используй это):\n- " + "\n- ".join(memory["facts"])
    messages = [{"role": "system", "content": system}] + memory["history"][-20:]
    r = requests.post(URL, headers={"Authorization": "Bearer " + API_KEY},
                      json={"model": MODEL, "messages": messages}, timeout=60)
    if not r.ok:
        memory["history"].pop()
        raise Exception(r.text[:300])
    answer = r.json()["choices"][0]["message"]["content"].strip()
    memory["history"].append({"role": "assistant", "content": answer})
    save_memory()
    return answer


memory = load_memory()
app = Flask(__name__)
MEMORIES = {}


@app.before_request
def pick_memory():
    global memory
    g.vid = request.cookies.get("vid") or uuid.uuid4().hex
    if len(MEMORIES) > 300:
        MEMORIES.clear()
    memory = MEMORIES.setdefault(g.vid, {"facts": [], "history": []})


@app.after_request
def set_cookie(resp):
    if not request.cookies.get("vid"):
        resp.set_cookie("vid", g.vid, max_age=31536000, httponly=True, secure=request.is_secure, samesite="Lax")
    return resp



@app.get("/")
def page():
    return send_file("index.html")


@app.get("/api/state")
def state():
    return jsonify(facts=memory["facts"], history=memory["history"][-30:])


@app.post("/api/chat")
def chat():
    text = (request.json or {}).get("text", "").strip()
    if not text:
        return jsonify(error="пустое сообщение"), 400
    try:
        return jsonify(reply=ask(text), facts=memory["facts"])
    except Exception as e:
        return jsonify(error=str(e)), 500


@app.post("/api/forget")
def forget():
    global memory
    memory["facts"].clear()
    memory["history"].clear()
    return jsonify(ok=True)

RATE = defaultdict(deque)
DAILY = {"day": "", "n": 0}


def over_limit():
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "?").split(",")[0].strip()
    now = time.time()
    q = RATE[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 20:
        return True
    q.append(now)
    today = time.strftime("%Y-%m-%d")
    if DAILY["day"] != today:
        DAILY["day"], DAILY["n"] = today, 0
    DAILY["n"] += 1
    return DAILY["n"] > 1500


def extract_json(text):
    text = re.sub(r"```(?:json)?", "", text).strip()
    for op, cl in (("{", "}"), ("[", "]")):
        a, b = text.find(op), text.rfind(cl)
        if a != -1 and b > a:
            try:
                return json.loads(text[a:b + 1])
            except ValueError:
                pass
    return None


@app.post("/api/sample")
def sample():
    prompt = str((request.json or {}).get("prompt", ""))[:40000]
    if not prompt.strip():
        return jsonify(error="empty"), 400
    if over_limit():
        return jsonify(error="rate", code="rate_limited"), 429
    try:
        r = requests.post(URL, headers={"Authorization": "Bearer " + API_KEY},
                          json={"model": MODEL, "reasoning_effort": "low", "temperature": 0.7,
                                "max_tokens": 3000,
                                "messages": [{"role": "system", "content": "Follow the instructions exactly. Reply with valid JSON only, no extra text."},
                                             {"role": "user", "content": prompt}]},
                          timeout=60)
        if not r.ok:
            return jsonify(error="upstream", code="upstream"), 502
        data = extract_json(r.json()["choices"][0]["message"]["content"] or "")
        if data is None:
            return jsonify(error="bad json", code="bad_json"), 502
        return jsonify(result=data)
    except Exception:
        return jsonify(error="server", code="server"), 500

SHARED = {"profiles": 600, "posts": 300, "memes": 200, "stories": 200}
STORE = {k: {} for k in SHARED}
OWNERS = {}
VER = {k: 1 for k in SHARED}
DBRATE = defaultdict(deque)
OWN_TTL = 43200
OWNED_COLS = {"profiles", "stories"}
MAX_DOC = 30000
SKIP_KEYS = {"acc", "id", "uid", "img", "avatar", "frame", "ts", "by", "nickl", "k"}
BAD = re.compile(r"(https?://|www\.|\b[a-z0-9-]+\.(?:com|net|org|ru|ae|me|io|gg|tv|co|app)\b|@\w{3,}|\+?\d[\d\s().-]{7,}\d)", re.I)


def dirty(v, key=""):
    if key in SKIP_KEYS:
        return False
    if isinstance(v, str):
        return not v.startswith(("data:", "/_blob/")) and bool(BAD.search(v))
    if isinstance(v, dict):
        return any(dirty(x, k) for k, x in v.items())
    if isinstance(v, list):
        return any(dirty(x, key) for x in v)
    return False


def db_over_limit():
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "?").split(",")[0].strip()
    now = time.time()
    q = DBRATE[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 60:
        return True
    q.append(now)
    return False


def can_write(name, did, u):
    cur = OWNERS.get((name, did))
    return cur is None or cur[0] == u or time.time() - cur[1] > OWN_TTL


@app.get("/api/col/<name>")
def col_list(name):
    if name not in SHARED:
        return jsonify(error="no"), 404
    if request.args.get("v") == str(VER[name]):
        return jsonify(same=True, v=VER[name])
    return jsonify(docs=STORE[name], v=VER[name])


@app.put("/api/col/<name>/<did>")
def col_put(name, did):
    if name not in SHARED or len(did) > 80:
        return jsonify(error="no"), 404
    u = (request.headers.get("X-Uid") or "")[:64]
    body = request.get_json(silent=True) or {}
    data = body.get("data")
    if not u or not isinstance(data, dict):
        return jsonify(error="bad"), 400
    if db_over_limit():
        return jsonify(error="rate", code="rate_limited"), 429
    if len(json.dumps(data)) > MAX_DOC:
        return jsonify(error="big", code="too_big"), 413
    if dirty(data):
        return jsonify(error="contact", code="contact_info"), 422
    if name in OWNED_COLS and not can_write(name, did, u):
        return jsonify(error="owner", code="forbidden"), 403
    cur = STORE[name].get(did)
    if body.get("merge") and cur:
        data = {**cur, **data}
    if cur is None and len(STORE[name]) >= SHARED[name]:
        old = min(STORE[name], key=lambda k: STORE[name][k].get("ts", 0))
        STORE[name].pop(old, None)
        OWNERS.pop((name, old), None)
    STORE[name][did] = data
    if name in OWNED_COLS or (name, did) not in OWNERS:
        OWNERS[(name, did)] = (u, time.time())
    VER[name] += 1
    return jsonify(ok=True, v=VER[name])


@app.delete("/api/col/<name>/<did>")
def col_del(name, did):
    if name not in SHARED:
        return jsonify(error="no"), 404
    u = (request.headers.get("X-Uid") or "")[:64]
    if not can_write(name, did, u):
        return jsonify(error="owner", code="forbidden"), 403
    STORE[name].pop(did, None)
    OWNERS.pop((name, did), None)
    VER[name] += 1
    return jsonify(ok=True)
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
