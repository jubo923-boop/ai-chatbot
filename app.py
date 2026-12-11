import os
import time
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify, render_template_string, abort
from google import genai
from google.genai import types

from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    Configuration, ApiClient, MessagingApi, ReplyMessageRequest, TextMessage
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent

# 模型名稱：用 test.py 成功跑過的那個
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
  .sources { margin-top: 8px; padding-top: 6px; border-top: 1px solid #ccc; font-size: 13px; white-space: normal; }
  .sources a { display: block; color: #0b57d0; margin: 2px 0; word-break: break-all; }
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

// 在 AI 回答下方顯示資料來源連結
function addSources(msgDiv, sources) {
  if (!sources || sources.length === 0) return;
  const s = document.createElement("div");
  s.className = "sources";
  s.appendChild(document.createTextNode("資料來源："));
  sources.forEach((src) => {
    const a = document.createElement("a");
    a.href = src.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = src.title || src.url;
    s.appendChild(a);
  });
  msgDiv.appendChild(s);
  box.scrollTop = box.scrollHeight;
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
    addSources(waiting, data.sources);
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


def extract_sources(resp):
    """從 Gemini 回應中取出 Google 搜尋的資料來源（沒有搜尋就回傳空清單）"""
    sources = []
    seen = set()
    try:
        meta = resp.candidates[0].grounding_metadata
        if meta and meta.grounding_chunks:
            for c in meta.grounding_chunks:
                if c.web and c.web.uri and c.web.uri not in seen:
                    seen.add(c.web.uri)
                    sources.append({"title": c.web.title, "url": c.web.uri})
    except (AttributeError, IndexError, TypeError):
        pass
    return sources


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    message = data.get("message", "")
    history = data.get("history", [])

    contents = [
        {"role": h["role"], "parts": [{"text": h["text"]}]} for h in history
    ]
    contents.append({"role": "user", "parts": [{"text": message}]})

    now = datetime.now(timezone(timedelta(hours=8)))
    today = now.strftime("%Y年%m月%d日")

    def make_config(use_search):
        if use_search:
            instruction = (
                f"今天是 {today}（台灣時間）。"
                "凡是涉及最新消息、時事、價格、天氣、體育賽事等問題，"
                "請使用搜尋功能查詢後再回答，不要憑訓練資料的記憶回答。"
                "請用繁體中文回答。"
            )
            tools = [types.Tool(google_search=types.GoogleSearch())]
        else:
            instruction = (
                f"今天是 {today}（台灣時間）。"
                "你目前無法上網查詢，若問題涉及最新時事，"
                "請誠實告知你的資料可能不是最新的。請用繁體中文回答。"
            )
            tools = None
        return types.GenerateContentConfig(
            system_instruction=instruction, tools=tools
        )

    use_search = True
    quota_exceeded = False
    last_error = None

    for attempt in range(4):
        try:
            resp = client.models.generate_content(
                model=MODEL,
                contents=contents,
                config=make_config(use_search),
            )
            reply = resp.text or "（AI 沒有產生回答，請換個方式再問一次。）"
            return jsonify({"reply": reply, "sources": extract_sources(resp)})
        except Exception as e:
            last_error = e
            print("使用搜尋:", use_search, "| 錯誤:", e)
            err = str(e)
            if "429" in err or "RESOURCE_EXHAUSTED" in err:
                if use_search:
                    use_search = False   # 搜尋沒額度：關掉搜尋立刻再試
                    continue
                quota_exceeded = True    # 一般額度也沒了：重試沒用
                break
            time.sleep(2)

    print("呼叫失敗：", last_error)
    if quota_exceeded:
        return jsonify({"reply": "目前 API 額度已用完，請稍後再試。"}), 429
    return jsonify({"reply": "AI 目前忙碌中，請稍後再試。"}), 503
# ===== LINE Bot =====
line_config = Configuration(
    access_token=os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")
)
line_handler = WebhookHandler(os.environ.get("LINE_CHANNEL_SECRET", ""))
line_history = {}  # 每位使用者各自的對話紀錄（存在記憶體，重啟會清空）


@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature", "")
    body = request.get_data(as_text=True)
    try:
        line_handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return "OK"

@line_handler.add(MessageEvent, message=TextMessageContent)
def handle_text(event):
    user_id = event.source.user_id
    history = line_history.get(user_id, [])
    contents = history + [{"role": "user", "parts": [{"text": event.message.text}]}]

    reply = "AI 目前忙碌中，請稍後再試。"
    for attempt in range(2):
        try:
            resp = client.models.generate_content(model=MODEL, contents=contents)
            reply = resp.text[:4900]  # LINE 單則訊息有字數上限
            history = contents + [{"role": "model", "parts": [{"text": reply}]}]
            line_history[user_id] = history[-10:]  # 只留最近 10 則
            break
        except Exception as e:
            print("LINE 呼叫失敗：", e)
            time.sleep(1)

    with ApiClient(line_config) as api_client:
        MessagingApi(api_client).reply_message(
            ReplyMessageRequest(
                reply_token=event.reply_token,
                messages=[TextMessage(text=reply)],
            )
        )
if __name__ == "__main__":
    app.run(debug=True)