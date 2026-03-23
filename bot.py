# ═══════════════════════════════════════════════════════
# PART 1: IMPORTS & SETUP
# ═══════════════════════════════════════════════════════
# Think of imports like hiring workers for a job.
# Each "import" brings in a tool that does something specific.

import os          # lets us read environment variables (the .env file)
import json        # lets us read JSON files (config.json)
import logging     # lets us print status messages to the terminal
from dotenv import load_dotenv              # reads .env file into memory
from google import genai                     # talks to Gemini AI
from telegram import Update                  # represents a Telegram message
from telegram.ext import (
    Application,      # the bot itself
    CommandHandler,    # handles /start, /help, /human
    MessageHandler,    # handles regular text messages
    filters,           # filters what type of messages to respond to
    ContextTypes,      # typing helper
)

# Read the .env file — now os.getenv() can access our secrets
load_dotenv()

# Grab our two secrets
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

# Set up logging so we can see what's happening in the terminal
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Connect to Gemini AI — this is like opening a phone line to the AI
gemini_client = genai.Client(api_key=GEMINI_KEY)


# ═══════════════════════════════════════════════════════
# PART 2: BUILD THE AI PROMPT
# ═══════════════════════════════════════════════════════
# This part reads config.json and turns the business info
# into instructions that Gemini understands.
# Without this, Gemini would just be a generic chatbot.
# WITH this, it becomes a support agent for THAT specific business.

def load_config():
    """
    Opens config.json and returns it as a Python dictionary.
    A dictionary is like a JavaScript object: {"key": "value"}
    """
    with open("config.json", "r", encoding="utf-8") as f:
        return json.load(f)


def build_system_prompt(config):
    """
    Takes the business config and builds a big text instruction
    that tells Gemini exactly how to behave.

    Think of it like writing a job description for a new employee:
    "You work at TechFix, here's what we sell, here's the prices,
    be polite, don't make stuff up."
    """
    # Build a text list of services and prices
    services_text = ""
    for s in config.get("services", []):
        services_text += f"  - {s['name']}: {s['price']} (takes {s['time']})\n"

    # Build a text list of FAQ answers
    faq_text = ""
    for faq in config.get("faq", []):
        faq_text += f"  Q: {faq['q']}\n  A: {faq['a']}\n\n"

    # Return the full instruction prompt
    # This is what Gemini reads before answering each customer question
    return f"""You are a {config.get('tone', 'friendly')} customer support assistant
for {config['business_name']}.

About the business: {config['business_description']}

Services and pricing:
{services_text}

Frequently asked questions:
{faq_text}

Rules:
- Answer in {config.get('language', 'English')}
- Be {config.get('tone', 'helpful and professional')}
- Only answer based on the business information above
- If you don't know the answer, say you'll connect them with a human
- Keep answers concise — 2-3 sentences max
- If someone asks something unrelated to the business, politely redirect
- Never make up prices or services that aren't listed above
"""


# ═══════════════════════════════════════════════════════
# PART 3: HANDLE MESSAGES & COMMANDS
# ═══════════════════════════════════════════════════════
# These functions run when specific things happen:
#   - Someone types /start → run start_command()
#   - Someone types /help  → run help_command()
#   - Someone types /human → run human_command()
#   - Someone sends any regular message → run handle_message()
#
# "async" means the function can wait for things (like API calls)
# without freezing. Telegram requires this.

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Runs when a customer sends /start (first time they open the bot).
    We greet them with the business name and description.

    'update' = the incoming message (who sent it, what they said)
    'context' = the bot tools (we don't use it here but Telegram requires it)
    """
    config = load_config()
    welcome = (
        f"Welcome to {config['business_name']}!\n\n"
        f"{config['business_description']}\n\n"
        f"Ask me anything about our services, pricing, or hours. "
        f"I'm here to help 24/7!"
    )
    # This sends the welcome message back to the customer
    await update.message.reply_text(welcome)
    logger.info(f"New user started: {update.effective_user.first_name}")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Runs when customer sends /help — shows all services."""
    config = load_config()
    # This loop builds a nice text list of services
    # "for s in list" = go through each item, call it 's'
    services = "\n".join(
        f"  - {s['name']} — {s['price']}"
        for s in config.get("services", [])
    )
    await update.message.reply_text(
        f"Here's what we offer:\n\n{services}\n\n"
        f"Just type your question and I'll help you out!"
    )


async def human_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Runs when customer sends /human — they want a real person."""
    config = load_config()
    await update.message.reply_text(config.get(
        "human_handoff_message",
        "Connecting you with a human agent. Please hold!"
    ))
    logger.info(f"Human handoff requested by {update.effective_user.first_name}")


def try_local_answer(message, config):
    """
    Answer common customer questions using ONLY config.json — no AI call needed.

    Why this exists:
    - Free APIs have rate limits. If Gemini is down, the bot still works.
    - Faster response (instant vs 1-2 seconds for AI)
    - Saves API quota for complex questions that actually need AI

    How it works:
    - We define "trigger words" for each type of question
    - If ANY trigger word appears in the customer's message, we match it
    - We return a formatted answer from config.json
    - If nothing matches, we return None → the bot will use Gemini instead
    """
    msg = message.lower().strip()

    # ── PRICING / COST QUESTIONS ──────────────────────────
    # Customers ask about prices in many ways
    price_triggers = [
        "price", "pricing", "cost", "how much", "charge", "fee",
        "rate", "rates", "expensive", "cheap", "afford", "budget",
        "what do you charge", "how much do you charge",
        "what's the price", "what is the price",
        "how much does it cost", "how much will it cost",
        "what will it cost", "give me a quote", "quote",
        "estimate", "naira", "₦", "money", "dollar", "$", "usd",
    ]
    if any(trigger in msg for trigger in price_triggers):
        services = config.get("services", [])

        # Check if they're asking about a SPECIFIC service
        for s in services:
            service_name = s["name"].lower()
            # Break service name into keywords: "Phone Screen Repair" → ["phone", "screen", "repair"]
            service_words = service_name.split()
            # If 2+ words from the service name appear in their message, it's a match
            matches = sum(1 for w in service_words if w in msg)
            if matches >= 2 or service_name in msg:
                return (
                    f"📱 {s['name']}\n"
                    f"💰 Price: {s['price']}\n"
                    f"⏱ Duration: {s['time']}\n\n"
                    f"Would you like to book this service? "
                    f"Or type /human to speak with our team."
                )

        # General pricing — list all services
        lines = [f"• {s['name']} — {s['price']} ({s['time']})" for s in services]
        return (
            f"Here are our prices at {config['business_name']}:\n\n"
            + "\n".join(lines)
            + "\n\nWhich service do you need? Just describe your problem!"
        )

    # ── LOCATION / ADDRESS QUESTIONS ──────────────────────
    location_triggers = [
        "where", "location", "located", "address", "find you",
        "how to get there", "direction", "directions", "map",
        "which area", "what area", "where are you", "where is",
        "come to your shop", "visit", "your shop", "your office",
        "your place", "where do i go", "how do i get",
    ]
    if any(trigger in msg for trigger in location_triggers):
        # Find the location FAQ
        for faq in config.get("faq", []):
            if "located" in faq["q"].lower() or "where" in faq["q"].lower():
                return f"📍 {faq['a']}\n\n{config.get('business_description', '')}"
        return f"📍 {config.get('business_description', '')}"

    # ── BUSINESS HOURS / OPEN-CLOSE QUESTIONS ─────────────
    hours_triggers = [
        "hour", "hours", "open", "close", "closing", "opening",
        "what time", "when do you", "when are you", "schedule",
        "available", "working hours", "business hours",
        "do you open", "are you open", "still open",
        "open on sunday", "open on saturday", "weekend",
        "monday", "tuesday", "wednesday", "thursday", "friday",
        "saturday", "sunday", "today",
    ]
    if any(trigger in msg for trigger in hours_triggers):
        return f"🕐 {config.get('business_description', '')}\n\nFeel free to visit us during business hours!"

    # ── WARRANTY / GUARANTEE QUESTIONS ────────────────────
    warranty_triggers = [
        "warranty", "guarantee", "guaranteed", "if it breaks",
        "what if it breaks again", "come back", "return",
        "something goes wrong", "not working after",
        "how long does the fix last", "will it last",
        "do you guarantee", "is there warranty",
    ]
    if any(trigger in msg for trigger in warranty_triggers):
        for faq in config.get("faq", []):
            if "warranty" in faq["q"].lower():
                return f"✅ {faq['a']}"
        return "✅ Yes, all our repairs come with a warranty. Type /human for specific details."

    # ── HOME SERVICE / DELIVERY QUESTIONS ─────────────────
    home_triggers = [
        "home", "house", "come to me", "come to my",
        "pick up", "pickup", "deliver", "delivery",
        "you come", "can you come", "do you come",
        "home service", "mobile repair", "on-site",
        "i can't come", "too far", "not close",
    ]
    if any(trigger in msg for trigger in home_triggers):
        for faq in config.get("faq", []):
            if "home" in faq["q"].lower():
                return f"🏠 {faq['a']}"
        return "🏠 Please type /human to ask about home service availability."

    # ── PAYMENT METHOD QUESTIONS ──────────────────────────
    payment_triggers = [
        "pay", "payment", "how do i pay", "how to pay",
        "cash", "transfer", "bank", "pos", "card",
        "ussd", "mobile money", "how can i pay",
        "what payment", "accept", "do you accept",
    ]
    if any(trigger in msg for trigger in payment_triggers):
        for faq in config.get("faq", []):
            if "payment" in faq["q"].lower():
                return f"💳 {faq['a']}"
        return "💳 Please type /human to ask about payment options."

    # ── GREETINGS ─────────────────────────────────────────
    greeting_triggers = [
        "hi", "hello", "hey", "good morning", "good afternoon",
        "good evening", "sup", "what's up", "howdy", "yo",
        "good day", "hiya", "greetings",
    ]
    # For greetings, check the WHOLE message is short (so "hi" matches but
    # "hi how much is screen repair" falls through to price matching above)
    if msg in greeting_triggers or (len(msg.split()) <= 3 and any(msg.startswith(g) for g in greeting_triggers)):
        return (
            f"Hello! 👋 Welcome to {config['business_name']}.\n\n"
            f"{config.get('business_description', '')}\n\n"
            f"How can I help you today? You can ask about:\n"
            f"• Our services and prices\n"
            f"• Location and hours\n"
            f"• Warranty and payment options\n\n"
            f"Or just describe your problem!"
        )

    # ── THANK YOU / GOODBYE ───────────────────────────────
    thanks_triggers = [
        "thank", "thanks", "cheers", "appreciate", "bye",
        "goodbye", "see you", "later", "that's all",
        "okay thanks", "ok thanks", "got it", "cool",
    ]
    if any(trigger in msg for trigger in thanks_triggers):
        return (
            f"You're welcome! 😊 Feel free to reach out anytime.\n"
            f"Type /human if you'd like to speak with our team directly."
        )

    # ── NO MATCH — return None so the bot uses Gemini AI ──
    return None


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    THE MAIN HANDLER — runs for every regular text message.

    Flow:
    1. Get the customer's message text
    2. Load the business config
    3. TRY to answer locally first (instant, free, no API needed)
    4. If local can't answer → send to Gemini AI
    5. Send answer back to the customer
    """
    # Step 1: Get what the customer said
    user_message = update.message.text
    user_name = update.effective_user.first_name
    logger.info(f"Message from {user_name}: {user_message}")

    # Step 2: Load config
    config = load_config()

    # Step 3: Try answering locally FIRST — no API call needed
    local_answer = try_local_answer(user_message, config)
    if local_answer:
        await update.message.reply_text(local_answer)
        logger.info(f"[LOCAL] Reply to {user_name}: {local_answer[:80]}...")
        return  # Done! Saved an API call

    # Step 4: Local didn't match — fall back to Gemini AI
    system_prompt = build_system_prompt(config)

    # Step 4: Send to Gemini AI — with retry logic for rate limits
    # Why retry? Free APIs have limits (15 requests/minute for Gemini).
    # If we hit the limit, we wait a few seconds and try again
    # instead of showing an error to the customer.
    #
    # "for attempt in range(3)" = try up to 3 times (attempt 0, 1, 2)

    import asyncio  # lets us "wait" without freezing the bot

    for attempt in range(3):
        try:
            response = gemini_client.models.generate_content(
                model="gemini-2.0-flash",
                contents=f"{system_prompt}\n\nCustomer says: {user_message}",
            )

            answer = response.text.strip()

            # Success! Send the answer and stop retrying
            await update.message.reply_text(answer)
            logger.info(f"Reply to {user_name}: {answer[:80]}...")
            return  # "return" exits the function — no need to retry

        except Exception as e:
            error_msg = str(e).lower()

            # If it's a rate limit error (429), wait and retry
            if "429" in error_msg or "resource_exhausted" in error_msg:
                wait_time = (attempt + 1) * 5  # 5s, 10s, 15s
                logger.warning(
                    f"Rate limited (attempt {attempt + 1}/3). "
                    f"Waiting {wait_time}s..."
                )
                # asyncio.sleep = wait WITHOUT freezing the bot
                # (other customers can still use the bot while we wait)
                await asyncio.sleep(wait_time)
                continue  # "continue" = go back to the top of the for loop

            # If it's a different error, don't retry — just tell the customer
            logger.error(f"AI error: {e}")
            break  # "break" = exit the for loop immediately

    # If we get here, all 3 retries failed (or it was a non-retry error)
    await update.message.reply_text(
        "I'm having a little trouble right now. "
        "Please try again in a moment, or type /human "
        "to speak with someone directly."
    )


# ═══════════════════════════════════════════════════════
# PART 4: START THE BOT
# ═══════════════════════════════════════════════════════
# This wires everything together:
#   - Creates the bot using your token
#   - Tells it: "when /start happens, run start_command"
#   - Tells it: "when /help happens, run help_command"
#   - Tells it: "when any text message comes in, run handle_message"
#   - Starts listening for messages (polling)

def main():
    print("Starting bot...")
    print("Press Ctrl+C to stop.\n")

    # Create the bot using your Telegram token
    # This is like registering your bot with Telegram's system
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    # Register command handlers — connect commands to functions
    # "start" → start_command means: /start triggers start_command()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("human", human_command))

    # Register the message handler — catches ALL regular text
    # filters.TEXT = only text messages (not photos/videos)
    # ~filters.COMMAND = ignore commands (already handled above)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # Start listening — the bot asks Telegram "any new messages?"
    # over and over in a loop until you press Ctrl+C
    print("Bot is running! Go message it on Telegram.\n")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


# This runs main() when you type "python bot.py" in the terminal
# Without this, nothing would happen when you run the file
if __name__ == "__main__":
    main()
