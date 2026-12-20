import os
import requests
from fastapi import FastAPI, Query, Response
from pydantic import BaseModel
from google import genai

app = FastAPI()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "dazzle_verify_123")
WA_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
WA_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

SESSIONS: dict[str, list[str]] = {}
MODELS_TO_TRY = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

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
    if not client:
        return "ERROR: GEMINI_API_KEY is not set in Render Environment variables."

    history = SESSIONS.setdefault(session_id, [])
    history.append(f"Customer: {user_message}")
    recent_turns = "\n".join(history[-10:])
    prompt = f"{SYSTEM_PROMPT}\n\nConversation:\n{recent_turns}\nAssistant:"

    last_error = None
    for model_name in MODELS_TO_TRY:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            reply_text = (response.text or "").strip()
            if reply_text:
                history.append(f"Assistant: {reply_text}")
                return reply_text
        except Exception as exc:
            last_error = exc

    raise RuntimeError(f"All Gemini models failed: {last_error}")


def send_whatsapp_message(to_number: str, text: str):
    if not WA_ACCESS_TOKEN or not WA_PHONE_NUMBER_ID:
        print("WhatsApp credentials missing; skipping outbound send.")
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
    resp = requests.post(url, json=payload, headers=headers, timeout=15)
    print("WhatsApp API response:", resp.status_code, resp.text)


@app.get("/")
def root():
    return {
        "status": "running",
        "bakery": "Dazzle Frosting Studio",
        "endpoints": ["/health", "/chat", "/webhook"],
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "bakery": "Dazzle Frosting Studio",
        "gemini_key_set": bool(GEMINI_API_KEY),
        "whatsapp_configured": bool(WA_ACCESS_TOKEN and WA_PHONE_NUMBER_ID),
    }


@app.post("/chat")
def chat(req: ChatRequest):
    try:
        reply = generate_order_reply(req.session_id, req.message)
        return {"reply": reply}
    except Exception as e:
        print("Chat error:", repr(e))
        return {"reply": f"Backend error: {e}"}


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
    try:
        for entry in request_body.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for message in value.get("messages", []):
                    if message.get("type") == "text":
                        sender = message["from"]
                        user_text = message["text"]["body"]
                        reply_text = generate_order_reply(sender, user_text)
                        send_whatsapp_message(sender, reply_text)
    except Exception as e:
        print("Webhook error:", repr(e))
    return {"status": "ok"}
