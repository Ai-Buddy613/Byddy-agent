import json
import os
import re
import requests

MODEL = "qwen2.5:1.5b"
URL = "http://localhost:11434/api/chat"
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
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=1)


def remember_facts(text):
    for pattern, template in PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            fact = template.format(m.group(1).strip().rstrip(".!"))
            if fact.startswith("Имя собеседника"):
                memory["facts"] = [f for f in memory["facts"] if not f.startswith("Имя собеседника")]
            if fact not in memory["facts"]:
                memory["facts"].append(fact)


memory = load_memory()


def ask(text):
    remember_facts(text)
    memory["history"].append({"role": "user", "content": text})
    system = SYSTEM
    if memory["facts"]:
        system += "\n\nЧто ты точно знаешь о собеседнике (используй это):\n- " + "\n- ".join(memory["facts"])
    messages = [{"role": "system", "content": system}] + memory["history"][-20:]
    r = requests.post(URL, json={"model": MODEL, "messages": messages, "stream": False}, timeout=300)
    r.raise_for_status()
    answer = r.json()["message"]["content"].strip()
    memory["history"].append({"role": "assistant", "content": answer})
    save_memory()
    return answer


if memory["history"] or memory["facts"]:
    print(f"Бадди: С возвращением! Я помню {len(memory['facts'])} фактов о тебе.")
else:
    print("Бадди: Привет! Я Бадди, ИИ-друг.")
print("(«выход» — закончить, «факты» — что я помню, «забудь» — стереть память)")

while True:
    text = input("Ты: ").strip()
    if not text:
        continue
    cmd = text.lower()
    if cmd in ("выход", "exit"):
        print("Бадди: Пока! 👋 Я всё запомнил.")
        break
    if cmd == "факты":
        print("Бадди: Я помню:", "; ".join(memory["facts"]) or "пока ничего")
        continue
    if cmd == "забудь":
        memory = {"facts": [], "history": []}
        save_memory()
        print("Бадди: Готово, я всё забыл.")
        continue
    try:
        print("Бадди:", ask(text))
    except Exception as e:
        print("Ошибка:", e)
