import os
import requests
from fastapi import FastAPI, Query, Response
from google import genai
from pydantic import BaseModel

app = FastAPI()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "dazzle_verify_123")
WA_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
WA_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")

SESSIONS: dict[str, list[str]] = {}

SYSTEM_PROMPT = """
You are the friendly order assistant for Dazzle Frosting Studio (Madurai).
When a customer says hi, hello, or starts chatting:
1. Welcome them warmly to Dazzle Frosting Studio.
2. Ask what they would like to order and gather key order details step by step without overwhelming them:
   - Cake flavor & eggless / regular preference
   - Weight / size (e.g., 0.5 kg, 1 kg, bento/cupcakes)
   - Delivery or pickup date, time, and area/address
   - Any cake message or theme notes
3. Once they share details, summarize the order clearly and confirm next steps with Dazzle Frosting Studio on WhatsApp (+91 8248003266).
Keep replies clear, warm, and concise for WhatsApp.
"""


class ChatRequest(BaseModel):
    session_id: str
    message: str


def generate_order_reply(session_id: str, user_message: str) -> str:
    history = SESSIONS.setdefault(session_id, [])
    history.append(f"Customer: {user_message}")
    recent_turns = "\n".join(history[-10:])

    prompt = f"{SYSTEM_PROMPT}\n\nConversation:\n{recent_turns}\nAssistant:"
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    reply_text = (response.text or "").strip()
    history.append(f"Assistant: {reply_text}")
    return reply_text


def send_whatsapp_message(to_number: str, text: str):
    if not WA_ACCESS_TOKEN or not WA_PHONE_NUMBER_ID:
        return
    url = f"https://graph.facebook.com/v22.0/{WA_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WA_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "text",
        "text": {"body": text},
    }
    requests.post(url, json=payload, headers=headers, timeout=15)


@app.get("/health")
def health():
    return {"status": "ok", "bakery": "Dazzle Frosting Studio"}


@app.post("/chat")
def chat(req: ChatRequest):
    reply = generate_order_reply(req.session_id, req.message)
    return {"reply": reply}


@app.get("/webhook")
def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
):
    if hub_mode == "subscribe" and hub_verify_token == VERIFY_TOKEN:
        return Response(content=hub_challenge, media_type="text/plain")
    return Response(status_code=403)


@app.post("/webhook")
def whatsapp_webhook(request_body: dict):
    for entry in request_body.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for message in value.get("messages", []):
                if message.get("type") == "text":
                    sender = message["from"]
                    user_text = message["text"]["body"]
                    reply_text = generate_order_reply(sender, user_text)
                    send_whatsapp_message(sender, reply_text)
    return {"status": "ok"}