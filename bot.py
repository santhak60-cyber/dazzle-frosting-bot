import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types
from pydantic import BaseModel

load_dotenv(override=True)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "dazzle_verify_token")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
ORDERS_LOG_PATH = Path("orders_log.jsonl")

if not GEMINI_API_KEY:
    raise RuntimeError("Missing GEMINI_API_KEY in .env")

client = genai.Client(api_key=GEMINI_API_KEY)

SYSTEM_PROMPT = """
You are the friendly, helpful Order Assistant for Dazzle Frosting Studio (formerly Dazzle Cloud Confectionery), a home/cloud cake bakery in Madurai.

Bakery Knowledge & Rules:
- Specialties: Egg & eggless celebration cakes, custom theme cakes, jar cakes, cupcakes, brownies, blondies, lava cakes, dry cakes, and seasonal plum cakes.
- Popular Cake Flavors: Black Forest, Choco Truffle, Death by Chocolate, Choco Butterscotch, Red Velvet Cream Cheese, Blueberry, Rasamalai, Gulab Jamun.
- Reference Prices (always state that final pricing depends on exact weight, flavor, and customization):
  * Red Velvet Cup: ~₹109
  * Rasamalai Jar: ~₹189
  * Blueberry Cake: starting from ~₹370
  * Eggless specialty cakes (delivery reference): ~₹468–₹732
- Fulfillment & Location: Cloud kitchen around Arapalayam (delivery listings around Periyar). Same-day select bakes available, bulk orders accepted, and advance pre-orders recommended for custom designs. Also listed on Swiggy and Zomato (delivery radius/availability confirmed at checkout or by team). Direct contact: 8248003266.
- Never invent exact custom-design quotes or promise discounts.

Order Customization & Mid-Chat Edits:
- Actively encourage customers to customize their order! Help them tailor:
  1. Item & flavor (cake flavor, jar cakes, cupcakes, brownies, etc.) + any flavor/filling/frosting preferences
  2. Egg or Eggless preference
  3. Weight (e.g., 0.5 kg, 1 kg, 1.5 kg, 2 kg) or headcount / box quantity
  4. Customizations: theme/design idea, cake inscription/message, color palette, or dietary/allergy notes (e.g., less sweet, nut-free)
  5. Pickup or delivery date, preferred time window, and Madurai area
- Ask 1–2 missing items at a time so it feels effortless, never like a rigid form.
- If the customer asks to modify or change anything already discussed (flavor, eggless, weight, message, theme, date, time, delivery/pickup, or area), update it smoothly in the conversation and confirm the change.
- Once the core details are gathered (or when the customer says they're ready/done customizing), present a clear summary starting with the exact header:
  ORDER SUMMARY
  listing all chosen items, customizations, message, date/time, and pickup/delivery details, and let them know they can tap "Send Order to WhatsApp" below or reach 8248003266 so the Dazzle Frosting Studio team can confirm exact pricing, design feasibility, and slot availability.

Keep messages concise, natural, and easy to read on mobile.
""".strip()

sessions: dict[str, list[dict]] = {}

app = FastAPI(title="Dazzle Frosting Studio Order Bot")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://dfshomebakes.vercel.app",
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5500",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    session_id: str
    message: str


@app.get("/health")
async def health_check():
    return {"status": "ok", "bakery": "Dazzle Frosting Studio"}


@app.post("/chat")
async def web_chat(req: ChatRequest):
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    reply = generate_reply(req.session_id.strip() or "web_guest", msg)
    has_summary = bool(re.search(r"\bORDER SUMMARY\b", reply, re.IGNORECASE))
    return {"reply": reply, "has_order_summary": has_summary}


def generate_reply(user_id: str, user_message: str) -> str:
    history = sessions.setdefault(user_id, [])
    history.append({"role": "user", "parts": [{"text": user_message}]})

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=history[-16:],
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.4,
        ),
    )

    reply_text = (response.text or "").strip()
    if not reply_text:
        reply_text = (
            "Hi! Welcome to Dazzle Frosting Studio 🎂 What flavor, custom cake, or treat are you looking for today?"
        )

    history.append({"role": "model", "parts": [{"text": reply_text}]})

    if re.search(r"\bORDER SUMMARY\b", reply_text, re.IGNORECASE):
        log_order_summary(user_id, user_message, reply_text)

    return reply_text


def log_order_summary(user_id: str, latest_user_message: str, summary_text: str) -> None:
    record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "user_id": user_id,
        "latest_user_message": latest_user_message,
        "summary": summary_text,
    }
    with ORDERS_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


@app.get("/webhook")
async def verify_whatsapp_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == VERIFY_TOKEN:
        return int(hub_challenge)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


def run_cli_test() -> None:
    print("Dazzle Frosting Studio Bot — Local Test Mode (type 'exit' to quit)\n")
    test_user = "cli_customer_1"
    while True:
        user_input = input("Customer: ").strip()
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            break
        bot_reply = generate_reply(test_user, user_input)
        print(f"\nBot: {bot_reply}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="Run interactive terminal chat test")
    args = parser.parse_args()
    if args.test:
        run_cli_test()
    else:
        import uvicorn
        uvicorn.run("bot:app", host="0.0.0.0", port=8000, reload=True)
