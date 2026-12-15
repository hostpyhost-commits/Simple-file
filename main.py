import logging
import asyncio
import random
import os
import threading
import time
import datetime
import psutil 
import gc 
import ctypes 
import shutil 
import json
from flask import Flask, Response, request
from telegram import Update
from telegram.error import RetryAfter, Forbidden
from telegram.ext import Application, MessageHandler, ContextTypes, filters

# ─── LOGGING FIX ───
logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.ERROR)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.ERROR)
logging.getLogger("werkzeug").setLevel(logging.ERROR) 

gc.set_threshold(700, 10, 10)

# ─── GLOBAL VARIABLES ───
bot_loop = None
bots = []
NC_STATES = {} 

# ─── FLASK WEB SERVER & WEBHOOK ───
web_app = Flask(__name__)

@web_app.route('/')
def home(): return Response("ALIVE", status=200, mimetype='text/plain')

# 🟢 WEBHOOK ENDPOINT (Yahan Telegram message bhejega)
@web_app.route('/webhook', methods=['POST'])
def webhook():
    if not bots or not bot_loop:
        return Response("Bot not ready", status=503)
    try:
        data = request.get_json(force=True)
        update = Update.de_json(data, bots[0]['bot'])
        # Message ko bot ke asyncio loop me bhejna
        asyncio.run_coroutine_threadsafe(bots[0]['app'].update_queue.put(update), bot_loop)
        return Response("OK", status=200)
    except Exception as e:
        print(f"Webhook error: {e}")
        return Response("Error", status=500)

def run_web(): 
    port = int(os.environ.get("PORT", 10000))
    web_app.run(host="0.0.0.0", port=port, threaded=True)

# ─── CONFIGURATION ───
OWNER_ID = int(os.environ.get("OWNER_ID", "0")) 
DELAY = 2.0  # 🟢 Delay 2.0s (Data bachane ke liye)
EMOJIS = ["🔥", "⚡", "💀", "🚀", "🌞", "✅", "💋", "😝"]

# ─── GROUP TRACKER ───
GROUPS_FILE = "known_groups.json"
KNOWN_GROUPS = set()
if os.path.exists(GROUPS_FILE):
    try:
        with open(GROUPS_FILE, "r") as f:
            KNOWN_GROUPS = set(json.load(f))
    except: pass

def save_groups():
    try:
        with open(GROUPS_FILE, "w") as f:
            json.dump(list(KNOWN_GROUPS), f)
    except: pass

# ─── STATUS VARIABLES ───
START_TIME = time.time()
TOTAL_NC_RENAMES = 0
LAST_PURGE_SLOT = None 
MAX_RAM = 512.0 
MAX_DISK = 5120.0 

class Controller:
    def __init__(self):
        self.active = {}

    def stop_chat(self, chat_id):
        if chat_id in self.active:
            tasks = self.active.pop(chat_id)
            for task in tasks:
                if not task.done():
                    task.cancel()
                    try: del task
                    except: pass

    def stop_all(self):
        for cid in list(self.active.keys()):
            self.stop_chat(cid)

ctrl = Controller()

# ─── NC LOOP ───
async def nc_loop(bot, chat_id, text):
    global TOTAL_NC_RENAMES
    while True:
        try:
            e = random.choice(EMOJIS)
            title = f"{e}{text}{e}"[:255]
            await bot.set_chat_title(chat_id=chat_id, title=title)
            TOTAL_NC_RENAMES += 1 
            await asyncio.sleep(DELAY)
        except asyncio.CancelledError: break 
        except RetryAfter as e: await asyncio.sleep(e.retry_after + 1) 
        except Forbidden: break 
        except Exception: await asyncio.sleep(2) 

# ─── ULTIMATE NUCLEAR CLEANER ───
def get_folder_size(folder):
    total_size = 0
    for dirpath, _, filenames in os.walk(folder):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            if not os.path.islink(fp): total_size += os.path.getsize(fp)
    return total_size / (1024 * 1024) 

def nuclear_disk_clean():
    try:
        for root, dirs, files in os.walk(".", topdown=False):
            for name in dirs:
                if name == "__pycache__": 
                    shutil.rmtree(os.path.join(root, name), ignore_errors=True)
            for file in files:
                if file.endswith((".log", ".tmp", ".pyc", ".pyo")):
                    try: os.remove(os.path.join(root, file))
                    except: pass
                    
        if os.path.exists("/tmp"):
            for item in os.listdir("/tmp"):
                item_path = os.path.join("/tmp", item)
                try:
                    if os.path.isdir(item_path): shutil.rmtree(item_path, ignore_errors=True)
                    else: os.remove(item_path)
                except: pass
                
        pip_cache = os.path.expanduser("~/.cache/pip")
        if os.path.exists(pip_cache):
            shutil.rmtree(pip_cache, ignore_errors=True)
    except Exception as e:
        logger.error(f"Disk Clean Error: {e}")

def ultimate_deep_clean():
    for _ in range(3): gc.collect()
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.malloc_trim(0)
    except Exception: pass
    nuclear_disk_clean()

# ─── SMART AUTO PURGE SCHEDULER ───
async def smart_purge_scheduler():
    global LAST_PURGE_SLOT
    while True:
        await asyncio.sleep(60) 
        ist_tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        now_ist = datetime.datetime.now(ist_tz)
        
        process = psutil.Process(os.getpid())
        current_ram = process.memory_info().rss / (1024 * 1024)
        
        emergency_purge = current_ram > 400.0
        current_slot = f"{now_ist.date()}_{now_ist.hour}"
        time_purge = (now_ist.hour in [7, 19]) and (LAST_PURGE_SLOT != current_slot)

        if emergency_purge or time_purge:
            ctrl.stop_all()
            ctrl.active.clear()
            ultimate_deep_clean()
            
            for chat_id, text in NC_STATES.items():
                ctrl.active[chat_id] = []
                for b in bots:
                    task = asyncio.create_task(nc_loop(b['bot'], chat_id, text))
                    ctrl.active[chat_id].append(task)
            
            if time_purge: LAST_PURGE_SLOT = current_slot
                
            try:
                if bots:
                    await bots[0]['bot'].send_message(OWNER_ID, "ALIVE")
            except: pass

# ─── COMMAND ROUTER ───
async def router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg: return
    text = msg.text or ""
    user = update.effective_user

    if not user or user.is_bot: return
    chat_id = msg.chat_id

    if chat_id < 0: 
        if chat_id not in KNOWN_GROUPS:
            KNOWN_GROUPS.add(chat_id)
            save_groups()

    if text.startswith("•"):
        if not user or user.id != OWNER_ID: return 

        parts = text.split(maxsplit=1)
        cmd = parts[0][1:].split("@")[0].lower() 
        args = parts[1].split() if len(parts) > 1 else []

        if cmd == "ncall":
            if not args: return await msg.reply_text("Usage:\n•ncall <text> (All groups)\n•ncall <id1> <id2> ... <text> (Specific groups)")
            
            target_groups = []
            text_parts = []
            
            for i, arg in enumerate(args):
                if arg.startswith("-") and arg[1:].isdigit():
                    target_groups.append(int(arg))
                else:
                    text_parts = args[i:]
                    break
            
            target_text = ' '.join(text_parts)
            
            if not target_groups: target_groups = list(KNOWN_GROUPS)
            if not target_text: return await msg.reply_text("❌ Please provide text for NC.")
            if not target_groups: return await msg.reply_text("⚠️ Bot abhi kisi group me nahi hai.")
            
            status_msg = await msg.reply_text(f"⏳ Checking Admin rights in {len(target_groups)} groups...")
            success_count = 0
            fail_count = 0
            
            for gid in target_groups:
                try:
                    member = await bots[0]['bot'].get_chat_member(gid, bots[0]['id'])
                    if member.status in ['administrator', 'creator']:
                        ctrl.stop_chat(gid)
                        ctrl.active[gid] = []
                        NC_STATES[gid] = target_text
                        for b in bots:
                            task = asyncio.create_task(nc_loop(b['bot'], gid, target_text))
                            ctrl.active[gid].append(task)
                        success_count += 1
                    else: fail_count += 1
                except Exception: fail_count += 1
                await asyncio.sleep(0.5)
                
            await status_msg.edit_text(f"✅ NC Started in {success_count} groups\n❌ Failed / Not Admin in {fail_count} groups")
            return

        elif cmd == "nc":
            if not args: return await msg.reply_text("Usage: •nc <text>")
            target = ' '.join(args)
            ctrl.stop_chat(chat_id)
            ctrl.active[chat_id] = []
            NC_STATES[chat_id] = target
            for b in bots:
                task = asyncio.create_task(nc_loop(b['bot'], chat_id, target))
                ctrl.active[chat_id].append(task)
            await msg.reply_text(f"✅ NC STARTED: {target}\n⚡ Speed: {DELAY}s")

        elif cmd == "stop":
            if ctrl.active.get(chat_id):
                ctrl.stop_chat(chat_id)
                NC_STATES.pop(chat_id, None) 
                await msg.reply_text("🛑 NC STOPPED")
            else: await msg.reply_text("⚠️ NO ACTIVE NC")

        elif cmd == "live":
            uptime = int(time.time() - START_TIME)
            d, rem = divmod(uptime, 86400)
            h, rem = divmod(rem, 3600)
            m, s = divmod(rem, 60)
            live_text = (
                f"<b>𓆩\\ KAYAMAT /𓆪 🇦🇱</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"🟢 <b>Status:</b> Online & Working\n\n"
                f"🏘️ <b>Active GCs:</b> <b>{len(ctrl.active)}</b> Groups\n"
                f"⏱️ <b>Uptime:</b> <b>{d}d {h}h {m}m {s}s</b>\n"
                f"🔄 <b>Total Renames:</b> <b>{TOTAL_NC_RENAMES}</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )
            await msg.reply_text(live_text, parse_mode='HTML')

        elif cmd == "status":
            process = psutil.Process(os.getpid())
            bot_ram = process.memory_info().rss / (1024 * 1024)
            ram_percent = (bot_ram / MAX_RAM) * 100
            current_disk = get_folder_size(".")
            disk_percent = (current_disk / MAX_DISK) * 100 

            r_fill = int(ram_percent / 10)
            if r_fill > 10: r_fill = 10
            r_meter = "■" * r_fill + "□" * (10 - r_fill)

            d_fill = int(disk_percent / 10)
            if d_fill > 10: d_fill = 10
            if d_fill == 0 and current_disk > 0: d_fill = 1
            d_meter = "■" * d_fill + "□" * (10 - d_fill)

            status_text = (
                f"💾 <b>RAM :</b> [{r_meter}] {ram_percent:.1f}%\n\n"
                f"🗄️ <b>DISK:</b> [{d_meter}] {disk_percent:.4f}%"
            )
            await msg.reply_text(status_text, parse_mode='HTML')

        return 

# ─── MAIN RUNNER (Webhook Setup) ───
async def run_bot(tok):
    global bot_loop
    bot_loop = asyncio.get_running_loop()
    
    try:
        app = Application.builder().token(tok).connect_timeout(10).read_timeout(30).build()
        me = await app.bot.get_me()
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, router))
        app.add_handler(MessageHandler(filters.COMMAND, router))
        
        await app.initialize()
        await app.start()
        
        bots.append({'id': me.id, 'bot': app.bot, 'app': app})
        
        # 🟢 WEBHOOK SETUP (Render URL detect karega)
        render_url = os.environ.get("RENDER_EXTERNAL_URL")
        if render_url:
            webhook_url = f"{render_url}/webhook"
            await app.bot.set_webhook(url=webhook_url, drop_pending_updates=True)
            print(f"✅ Webhook set to: {webhook_url}")
        else:
            # Fallback for local testing
            await app.updater.start_polling(drop_pending_updates=True)
            print("⚠️ Running in Polling mode (RENDER_EXTERNAL_URL not found)")
            
        await asyncio.Event().wait() 
    except Exception as e:
        print(f"❌ Fail: {e}")

async def main():
    threading.Thread(target=run_web, daemon=True).start()
    tok = os.environ.get("BOT_TOKEN")
    if not tok: return
    asyncio.create_task(smart_purge_scheduler())
    await run_bot(tok.strip())

if __name__ == "__main__":
    asyncio.run(main())
