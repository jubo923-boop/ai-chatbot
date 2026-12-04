import os
import time
from flask import Flask, request, jsonify, render_template_string
from google import genai
from google.genai import types

# 模型名稱：用你 test.py 成功跑過的那個
MODEL = "gemini-3.5-flash-lite"

app = Flask(__name__)
client = genai.Client(
    api_key=os.environ["GEMINI_API_KEY"],
    http_options=types.HttpOptions(timeout=30000),
)

PAGE = """
<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI 聊天機器人</title>
<style>
  body { font-family: sans-serif; max-width: 640px; margin: 0 auto; padding: 16px; }
  h1 { font-size: 20px; }
  #box { height: 60vh; overflow-y: auto; border: 1px solid #ccc; border-radius: 8px; padding: 12px; }
  .msg { margin: 8px 0; padding: 8px 12px; border-radius: 12px; max-width: 80%; white-space: pre-wrap; }
  .user { background: #d9ecff; margin-left: auto; }
  .bot { background: #eee; }
  form { display: flex; gap: 8px; margin-top: 12px; }
  input { flex: 1; padding: 10px; font-size: 16px; }
  button { padding: 10px 18px; font-size: 16px; }
</style>
</head>
<body>
<h1>AI 聊天機器人</h1>
<div id="box"></div>
<form id="form">
  <input id="text" placeholder="輸入問題..." autocomplete="off" required>
  <button id="send">送出</button>
</form>
<script>
const box = document.getElementById("box");
const form = document.getElementById("form");
const text = document.getElementById("text");
const send = document.getElementById("send");
let history = [];

function add(role, content) {
  const d = document.createElement("div");
  d.className = "msg " + (role === "user" ? "user" : "bot");
  d.textContent = content;
  box.appendChild(d);
  box.scrollTop = box.scrollHeight;
  return d;
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = text.value.trim();
  if (!q) return;
  add("user", q);
  text.value = "";
  send.disabled = true;
  const waiting = add("bot", "思考中...");
  try {
    const r = await fetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: q, history: history }),
    });
    const data = await r.json();
    waiting.textContent = data.reply;
    if (r.ok) {
      history.push({ role: "user", text: q });
      history.push({ role: "model", text: data.reply });
    }
  } catch (err) {
    waiting.textContent = "連線失敗，請再試一次。";
  }
  send.disabled = false;
  text.focus();
});
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(PAGE)


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    message = data.get("message", "")
    history = data.get("history", [])

    contents = [
        {"role": h["role"], "parts": [{"text": h["text"]}]} for h in history
    ]
    contents.append({"role": "user", "parts": [{"text": message}]})

    # 遇到 503 / 429 自動重試最多 3 次
    last_error = None
    for attempt in range(3):
        try:
            resp = client.models.generate_content(model=MODEL, contents=contents)
            return jsonify({"reply": resp.text})
        except Exception as e:
            last_error = e
            time.sleep(2)
    print("呼叫失敗：", last_error)
    return jsonify({"reply": "AI 目前忙碌中，請稍後再試。"}), 503


if __name__ == "__main__":
    app.run(debug=True)