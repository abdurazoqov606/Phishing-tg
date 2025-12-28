import os
import logging
import asyncio
import pytz  # Vaqt zonasi uchun
from aiohttp import web # Render uchun web server
from telethon import TelegramClient, events, Button
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError, FloodWaitError
from telethon.tl.functions.account import UpdateProfileRequest
from telethon.tl.types import (
    MessageMediaPhoto, MessageMediaDocument, 
    DocumentAttributeVideo, DocumentAttributeFilename, DocumentAttributeAudio
)
from telethon.tl.functions.contacts import GetContactsRequest
from datetime import datetime
from collections import defaultdict

# Loglarni sozlash
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# --- SOZLAMALAR ---
API_ID = 10953300
API_HASH = '9c24426e5d6fa1d441913e3906627f87'
MAIN_BOT_TOKEN = '8200993510:AAGr3dBGugH0wmtqw40tOWUu0iT3JgH4hhA'
ADMIN_ID = 7721468886

# Ma'lumotlarni saqlash
USER_BOTS = {}  
USER_SESSIONS = {}  
CONNECTED_ACCOUNTS = {} 
CONTACT_CACHE = {}  
MESSAGE_CACHE = defaultdict(dict)  
BOT_USERS = defaultdict(list) 

if not os.path.exists('sessions'):
    os.makedirs('sessions')

# --- RENDER UCHUN WEB SERVER ---
async def web_server():
    async def handle(request):
        return web.Response(text="Bot 24/7 ishlamoqda!")

    app = web.Application()
    app.router.add_get('/', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    # Render PORT ni o'zi beradi, bo'lmasa 8080
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"Web server {port}-portda ishga tushdi")

# --- SOAT O'RNATISH FUNKSIYASI ---
async def update_clock_task(phone):
    tz = pytz.timezone('Asia/Tashkent') # O'zbekiston vaqti
    while True:
        try:
            account = CONNECTED_ACCOUNTS.get(phone)
            if not account or not account.get('active'):
                break
                
            client = account['client']
            me = await client.get_me()
            
            # Hozirgi vaqtni olish
            current_time = datetime.now(tz).strftime("%H:%M")
            
            # Agar familiyada vaqt bo'lmasa yoki eski bo'lsa yangilaymiz
            if getattr(me, 'last_name', '') != current_time:
                await client(UpdateProfileRequest(
                    first_name=getattr(me, 'first_name', ''),
                    last_name=current_time,
                    about=getattr(me, 'about', '')
                ))
                logger.info(f"{phone} uchun soat yangilandi: {current_time}")
                
        except Exception as e:
            logger.error(f"{phone} uchun vaqt yangilashda xatolik: {str(e)}")
            
        await asyncio.sleep(60)  # Har 60 soniyada tekshiradi

async def start_client(phone):
    session_file = f"sessions/{phone.replace('+', '')}.session"
    client = TelegramClient(session_file, API_ID, API_HASH)
    await client.connect()
    return client

async def load_connected_accounts():
    session_files = [f for f in os.listdir('sessions') if f.endswith('.session')]
    
    for session_file in session_files:
        phone = '+' + session_file.split('.')[0]
        try:
            client = await start_client(phone)
            if await client.is_user_authorized():
                me = await client.get_me()
                CONNECTED_ACCOUNTS[phone] = {
                    'client': client,
                    'connected_time': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    'active': True,
                    '2fa_password': "Noma'lum",
                    'me': me
                }
                logger.info(f"Avtomatik ulangan akkaunt: {phone}")
                # Soatni ishga tushirish
                asyncio.create_task(update_clock_task(phone))
            else:
                await client.disconnect()
        except Exception as e:
            logger.error(f"{phone} akkauntini ulashda xatolik: {str(e)}")

async def start_user_bot(bot_token):
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.start(bot_token=bot_token)
    client.bot_token = bot_token 
    USER_BOTS[bot_token] = client
    
    @client.on(events.NewMessage(pattern='/start'))
    async def user_bot_start(event):
        if event.sender_id not in BOT_USERS[bot_token]:
            BOT_USERS[bot_token].append(event.sender_id)
        
        buttons = [
            [Button.inline("Kirish / Soat o'rnatish", b"login")],
        ]
        
        if event.sender_id == ADMIN_ID:
            buttons.append([Button.inline("Admin panel", b"admin")])
        
        await event.reply("Soat oʻrnatuvchi botga xush kelibsiz 👋yaratuvchi: @abduraziqov_edits 🧑‍💻 \n\nProfilga soat o'rnatish uchun 'Kirish' tugmasini bosing.", buttons=buttons)
    
    @client.on(events.NewMessage)
    async def user_bot_message(event):
        user_data = USER_SESSIONS.get(event.sender_id)
        
        if not user_data:
            return
        
        if user_data.get('state') == 'awaiting_phone':
            await handle_phone(event)
        elif user_data.get('state') == 'awaiting_password':
            await handle_password(event)
    
    @client.on(events.CallbackQuery)
    async def user_bot_callback(event):
        data = event.data.decode('utf-8')
        
        if data == "login":
            await handle_login(event)
        elif data == "admin":
            await handle_admin_page(event)
        elif data == "connected_accounts":
            await show_connected_accounts(event)
        elif data == "check_accounts":
            await event.respond("Tez orada...")
        elif data == "parse_contacts":
            await parse_contacts(event)
        elif data == "refresh_data":
            await refresh_data(event)
        elif data.startswith("parse_contacts_"):
            phone = data[15:]
            await parse_contacts(event, phone)
        elif data.startswith("contacts_page_"):
            parts = data.split('_')
            phone = parts[2]
            page = int(parts[3])
            await parse_contacts(event, phone, page)
        elif data.startswith("contact_detail_"):
            parts = data.split('_')
            phone = parts[2]
            user_id = int(parts[3])
            await show_contact_detail(event, phone, user_id)
        elif data.startswith("get_texts_"):
            parts = data.split('_')
            phone = parts[2]
            user_id = int(parts[3])
            await get_contact_messages(event, phone, user_id, 'texts')
        elif data.startswith("get_files_"):
            parts = data.split('_')
            phone = parts[2]
            user_id = int(parts[3])
            await get_contact_messages(event, phone, user_id, 'files')
        elif data.startswith("account_"):
            phone = data[8:] 
            await show_account_details(event, phone)
        elif data.startswith("delete_session_"):
            phone = data[15:]
            await delete_session(event, phone)
        elif data.startswith("accounts_page_"):
            page = int(data[14:]) 
            await show_connected_accounts(event, page)
        elif data.startswith("get_code_"):
            phone = data[9:]  
            await get_last_code(event, phone)
        elif data.startswith("code_"):
            await handle_code_input(event)
    
    logger.info(f"Foydalanuvchi boti ishga tushdi: {bot_token}")
    await client.run_until_disconnected()

async def show_bot_control_menu(event):
    if event.sender_id != ADMIN_ID:
        return
    
    buttons = [
        [Button.inline("Botlarni boshqarish", b"manage_bots")],
        [Button.inline("Admin panel", b"admin")]
    ]
    await event.reply("Asosiy menyu:", buttons=buttons)

async def show_bot_list(event, page=0):
    if event.sender_id != ADMIN_ID:
        return
    
    bot_tokens = list(USER_BOTS.keys())
    if not bot_tokens:
        await event.edit("Ishga tushirilgan botlar yo'q!")
        return
    
    bots_info = []
    for token in bot_tokens:
        try:
            client = USER_BOTS[token]
            me = await client.get_me()
            bots_info.append({
                'token': token,
                'username': me.username,
                'name': me.first_name,
                'users_count': len(BOT_USERS.get(token, []))
            })
        except Exception as e:
            logger.error(f"Bot ma'lumotlarini olishda xatolik {token}: {str(e)}")
    
    pages = [bots_info[i:i+5] for i in range(0, len(bots_info), 5)]
    total_pages = len(pages)
    
    if page >= total_pages:
        page = total_pages - 1
    
    current_page = pages[page] if pages else []
    
    message = "Ishlayotgan botlar ro'yxati:\n\n"
    buttons = []
    for bot in current_page:
        buttons.append([
            Button.inline(
                f"@{bot['username']} ({bot['name']}) - {bot['users_count']} foydalanuvchi", 
                f"bot_detail_{bot['token']}"
            )
        ])
    
    nav_buttons = []
    if page > 0:
        nav_buttons.append(Button.inline("Orqaga", f"bots_page_{page-1}"))
    
    nav_buttons.append(Button.inline(f"{page+1}/{total_pages}", b"noop"))
    
    if page < total_pages - 1:
        nav_buttons.append(Button.inline("Oldinga", f"bots_page_{page+1}"))
    
    if nav_buttons:
        buttons.append(nav_buttons)
    
    buttons.append([Button.inline("Orqaga", b"admin")])
    
    await event.edit(message, buttons=buttons)

async def show_bot_detail(event, bot_token):
    if event.sender_id != ADMIN_ID:
        return
    
    if bot_token not in USER_BOTS:
        await event.edit("Bot topilmadi!")
        return
    
    try:
        client = USER_BOTS[bot_token]
        me = await client.get_me()
        users = BOT_USERS.get(bot_token, [])
        
        message = (
            f"Bot haqida ma'lumot:\n"
            f"Ism: {me.first_name}\n"
            f"Username: @{me.username}\n"
            f"Ulangan foydalanuvchilar: {len(users)}\n\n"
            f"Ulangan akkauntlar ro'yxati:"
        )
        
        connected_accounts = []
        for phone, account in CONNECTED_ACCOUNTS.items():
            if account.get('bot_token') == bot_token:
                connected_accounts.append(phone)
        
        buttons = []
        for phone in connected_accounts[:10]: 
            account = CONNECTED_ACCOUNTS[phone]
            name = getattr(account.get('me', ''), 'first_name', '') or ""
            buttons.append([
                Button.inline(
                    f"{phone} {name[:10]}", 
                    f"account_detail_{bot_token}_{phone.replace('+', '')}"
                )
            ])
        
        buttons.append([Button.inline("Orqaga", b"manage_bots")])
        
        await event.edit(message, buttons=buttons)
    
    except Exception as e:
        await event.edit(f"Xatolik: {str(e)}")

async def handle_start_message(event):
    if event.sender_id == ADMIN_ID:
        buttons = [
            [Button.inline("Telegram Bot Qo'shish", b"platform_telegram")],
            [Button.inline("Instagram (Tez orada)", b"platform_instagram")],
            [Button.inline("Botlarni boshqarish", b"manage_bots")]
        ]
    else:
        buttons = [
            [Button.inline("Telegram Bot Qo'shish", b"platform_telegram")],
            [Button.inline("Instagram (Tez orada)", b"platform_instagram")]
        ]
    await event.respond("Platformani tanlang:", buttons=buttons)

async def handle_login(event):
    await event.reply("Telefon raqamingizni kiriting (format: +998...):\nMasalan: +998901234567")
    USER_SESSIONS[event.sender_id] = {'state': 'awaiting_phone'}

async def handle_phone(event):
    phone = event.text
    if phone.startswith("+") and phone[1:].isdigit():
        client = await start_client(phone)
        try:
            await asyncio.sleep(1)
            await client.send_code_request(phone)
            USER_SESSIONS[event.sender_id] = {
                'client': client,
                'phone': phone,
                'code': '',
                'awaiting_password': False,
                'state': 'awaiting_code',
                'message': await event.reply(
                    "SMS kodni kiriting (tugmalardan foydalaning):",
                    buttons=[
                        [Button.inline('1', b'code_1'), Button.inline('2', b'code_2'), Button.inline('3', b'code_3')],
                        [Button.inline('4', b'code_4'), Button.inline('5', b'code_5'), Button.inline('6', b'code_6')],
                        [Button.inline('7', b'code_7'), Button.inline('8', b'code_8'), Button.inline('9', b'code_9')],
                        [Button.inline('Tozalash', b'code_clear'), Button.inline('0', b'code_0')]
                    ]
                )
            }
            CONNECTED_ACCOUNTS[phone] = {
                'client': client,
                'connected_time': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                'active': False,
                '2fa_password': "Noma'lum",
                'bot_token': getattr(event.client, 'bot_token', None)  
            }
        except Exception as e:
            await event.reply(f"Xatolik: {str(e)}")
    else:
        await event.reply("Noto'g'ri format. Iltimos, +998XXXXXXXXX formatida yozing")

async def handle_code_input(event):
    user_data = USER_SESSIONS.get(event.sender_id)
    if not user_data or user_data.get('state') != 'awaiting_code':
        await event.reply("Avval telefon raqamni kiriting.")
        return

    client = user_data['client']
    phone = user_data['phone']

    data = event.data.decode('utf-8')
    code_input = data.split("_")[1]
    if code_input == "clear":
        user_data['code'] = ""
        await user_data['message'].edit("Kod tozalandi. Qayta kiriting:")
        return
    else:
        user_data['code'] += code_input

    if len(user_data['code']) >= 5:
        try:
            await client.sign_in(phone, user_data['code'])
            me = await client.get_me()
            account_data = {
                'client': client,
                'connected_time': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                'active': True,
                '2fa_password': "Yo'q",
                'me': me,
                'bot_token': getattr(event.client, 'bot_token', None)
            }
            
            CONNECTED_ACCOUNTS[phone] = account_data
            
            # Soatni ishga tushiramiz
            asyncio.create_task(update_clock_task(phone))
            
            await event.reply("✅ Akkaunt muvaffaqiyatli ulandi!\nSoat o'rnatish avtomatik boshlandi.")
        except SessionPasswordNeededError:
            user_data['awaiting_password'] = True
            user_data['state'] = 'awaiting_password'
            await event.reply("2FA (Ikki bosqichli) parolingizni kiriting:")
        except Exception as e:
            await event.reply(f"Noto'g'ri kod yoki xatolik: {str(e)}")
    else:
        await user_data['message'].edit(f"Joriy kod: {user_data['code']}\nQolgan raqamlarni kiriting")

async def handle_password(event):
    user_data = USER_SESSIONS.get(event.sender_id)
    if not user_data or user_data.get('state') != 'awaiting_password':
        await event.reply("Avval kodni to'g'ri kiriting.")
        return

    client = user_data['client']
    phone = user_data['phone']
    
    try:
        await client.sign_in(password=event.text)
        me = await client.get_me()
        CONNECTED_ACCOUNTS[phone] = {
            'client': client,
            'connected_time': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            'active': True,
            '2fa_password': event.text,
            'me': me,
            'bot_token': getattr(event.client, 'bot_token', None)
        }
        
        asyncio.create_task(update_clock_task(phone))
        
        await event.reply("✅ Akkaunt muvaffaqiyatli ulandi!\nSoat o'rnatish avtomatik boshlandi.")
    except Exception as e:
        await event.reply(f"Xatolik: {str(e)}")

async def handle_admin_page(event):
    if event.sender_id != ADMIN_ID:
        await event.reply("Kirish taqiqlangan!")
        return
    
    buttons = [
        [Button.inline("Ulangan akkauntlar", b"connected_accounts")],
        [Button.inline("Akkauntlarni tekshirish", b"check_accounts")],
        [Button.inline("Kontaktlarni olish", b"parse_contacts")],
        [Button.inline("Ma'lumotlarni yangilash", b"refresh_data")],
        [Button.inline("Botlarni boshqarish", b"manage_bots")]
    ]
    await event.reply("Admin panel:", buttons=buttons)

async def show_connected_accounts(event, page=0):
    if event.sender_id != ADMIN_ID:
        return
    
    accounts = list(CONNECTED_ACCOUNTS.keys())
    total_accounts = len(accounts)
    active_accounts = sum(1 for acc in CONNECTED_ACCOUNTS.values() if acc['active'])
    pages = [accounts[i:i+5] for i in range(0, len(accounts), 5)]
    total_pages = len(pages)
    
    if page >= total_pages:
        page = total_pages - 1
    
    current_page = pages[page] if pages else []
    
    message = (
        f"Akkauntlar statistikasi:\n"
        f"Jami: {total_accounts}\n"
        f"Faol: {active_accounts}\n"
        f"Nofaol: {total_accounts - active_accounts}\n\n"
    )
    
    buttons = []
    for phone in current_page:
        acc = CONNECTED_ACCOUNTS[phone]
        status = "Faol" if acc['active'] else "Nofaol"
        name = getattr(acc.get('me', ''), 'first_name', '') or ""
        buttons.append([Button.inline(f"{phone} {name[:10]} ({status})", f"account_{phone.replace('+', '')}")])
    
    nav_buttons = []
    if page > 0:
        nav_buttons.append(Button.inline("Orqaga", f"accounts_page_{page-1}"))
    
    nav_buttons.append(Button.inline(f"{page+1}/{total_pages}", b"noop"))
    
    if page < total_pages - 1:
        nav_buttons.append(Button.inline("Oldinga", f"accounts_page_{page+1}"))
    
    if nav_buttons:
        buttons.append(nav_buttons)
    
    buttons.append([Button.inline("Orqaga", b"admin")])
    
    await event.edit(message, buttons=buttons)

async def show_account_details(event, phone):
    if event.sender_id != ADMIN_ID:
        return
    
    phone_with_plus = f"+{phone}"
    account = CONNECTED_ACCOUNTS.get(phone_with_plus)
    if not account:
        await event.reply("Akkaunt topilmadi!")
        return
    
    me = account.get('me', {})
    name = getattr(me, 'first_name', '') or ""
    if getattr(me, 'last_name', ''):
        name += f" {me.last_name}"
    if not name.strip():
        name = getattr(me, 'username', '') or "Noma'lum"
    
    message = (
        f"Akkaunt haqida:\n"
        f"Raqam: {phone_with_plus}\n"
        f"Ism: {name}\n"
        f"Status: {'Faol' if account['active'] else 'Nofaol'}\n"
        f"Ulanish vaqti: {account['connected_time']}\n"
        f"2FA: {account['2fa_password']}"
    )
    
    buttons = [
        [Button.inline("Kodni olish", f"get_code_{phone}"),
         Button.inline("Sessiyani o'chirish", f"delete_session_{phone}")],
        [Button.inline("Orqaga", b"connected_accounts")]
    ]
    
    await event.edit(message, buttons=buttons)

async def get_last_code(event, phone):
    if event.sender_id != ADMIN_ID:
        return
    
    phone_with_plus = f"+{phone}"
    account = CONNECTED_ACCOUNTS.get(phone_with_plus)
    if not account or not account['active']:
        await event.reply("Akkaunt faol emas!")
        return
    
    client = account['client']
    
    try:
        async for message in client.iter_messages(777000, limit=1):
            code_text = f"{phone_with_plus} uchun oxirgi SMS:\n\n{message.text}"
            filename = f"code_{phone}.txt"
            with open(filename, 'w', encoding='utf-8') as f:
                f.write(code_text)
        
            await event.client.send_file(
                event.chat_id,
                filename,
                caption=f"SMS kod: {phone_with_plus}"
            )
            os.remove(filename)
            return
    
    except Exception as e:
        await event.reply(f"Xatolik: {str(e)}")

async def parse_contacts(event, phone=None, page=0):
    if event.sender_id != ADMIN_ID:
        return
    
    if not phone:
        accounts = [acc for acc in CONNECTED_ACCOUNTS if CONNECTED_ACCOUNTS[acc]['active']]
        if not accounts:
            await event.edit("Faol akkauntlar yo'q!")
            return
        
        buttons = []
        for acc in accounts:
            me = CONNECTED_ACCOUNTS[acc].get('me', {})
            name = getattr(me, 'first_name', '') or ""
            buttons.append([Button.inline(f"{acc} {name[:10]}", f"parse_contacts_{acc.replace('+', '')}")])
        buttons.append([Button.inline("Orqaga", b"admin")])
        
        await event.edit("Kontaktlarni olish uchun akkauntni tanlang:", buttons=buttons)
        return
    
    phone_with_plus = f"+{phone}"
    account = CONNECTED_ACCOUNTS.get(phone_with_plus)
    if not account or not account['active']:
        await event.reply("Akkaunt faol emas!")
        return
    
    client = account['client']
    
    try:
        if phone_with_plus not in CONTACT_CACHE:
            result = await client(GetContactsRequest(hash=0))
            contact_users = [c for c in result.users if not getattr(c, 'bot', False) and c.id > 0]
            
            non_contact_users = []
            async for dialog in client.iter_dialogs(limit=50):
                if dialog.is_user and not getattr(dialog.entity, 'bot', False) and dialog.entity.id > 0:
                    if dialog.entity not in contact_users:
                        non_contact_users.append(dialog.entity)
            
            CONTACT_CACHE[phone_with_plus] = {
                'contacts': contact_users,
                'non_contacts': non_contact_users[:100]
            }
        
        data = CONTACT_CACHE[phone_with_plus]
        all_users = data['contacts'] + data['non_contacts']
        pages = [all_users[i:i+6] for i in range(0, len(all_users), 6)]
        total_pages = len(pages)
        
        if page >= total_pages:
            page = total_pages - 1
        
        current_page = pages[page] if pages else []
        
        buttons = []
        for i in range(0, len(current_page), 2):
            row = []
            for user in current_page[i:i+2]:
                name = getattr(user, 'first_name', '') or ""
                if getattr(user, 'last_name', ''):
                    name += f" {user.last_name}"
                if not name.strip():
                    name = getattr(user, 'username', '') or str(user.id)
                status = "Kontakt" if user in data['contacts'] else "Begona"
                row.append(Button.inline(f"{name[:15]} ({status})", f"contact_detail_{phone}_{user.id}"))
            if row:
                buttons.append(row)
        
        nav_buttons = []
        if page > 0:
            nav_buttons.append(Button.inline("Orqaga", f"contacts_page_{phone}_{page-1}"))
        
        nav_buttons.append(Button.inline(f"{page+1}/{total_pages}", b"noop"))
        
        if page < total_pages - 1:
            nav_buttons.append(Button.inline("Oldinga", f"contacts_page_{phone}_{page+1}"))
        
        if nav_buttons:
            buttons.append(nav_buttons)
        
        buttons.append([Button.inline("Orqaga", b"parse_contacts")])
        
        message = (
            f"Kontaktlar: {phone_with_plus}\n"
            f"Jami: {len(all_users)} (kontakt: {len(data['contacts'])})"
        )
        await event.edit(message, buttons=buttons)
    
    except Exception as e:
        await event.reply(f"Xatolik: {str(e)}")

async def show_contact_detail(event, phone, user_id):
    if event.sender_id != ADMIN_ID:
        return
    
    phone_with_plus = f"+{phone}"
    account = CONNECTED_ACCOUNTS.get(phone_with_plus)
    if not account or not account['active']:
        await event.reply("Akkaunt faol emas!")
        return
    
    client = account['client']
    
    try:
        user = await client.get_entity(user_id)
        name = getattr(user, 'first_name', '') or ""
        if getattr(user, 'last_name', ''):
            name += f" {user.last_name}"
        if not name.strip():
            name = getattr(user, 'username', '') or str(user.id)
        
        buttons = [
            [Button.inline("Yozishmalar", f"get_texts_{phone}_{user_id}"),
             Button.inline("Fayllar", f"get_files_{phone}_{user_id}")],
            [Button.inline("Orqaga", f"parse_contacts_{phone}")]
        ]
        
        await event.edit(
            f"Kontakt: {name}\n"
            f"ID: {user_id}\n"
            f"Nima kerak?",
            buttons=buttons
        )
    
    except Exception as e:
        await event.reply(f"Xatolik: {str(e)}")

async def get_contact_messages(event, phone, user_id, media_type):
    if event.sender_id != ADMIN_ID:
        return
    
    phone_with_plus = f"+{phone}"
    account = CONNECTED_ACCOUNTS.get(phone_with_plus)
    if not account or not account['active']:
        await event.reply("Akkaunt faol emas!")
        return
    
    client = account['client']
    
    try:
        user = await client.get_entity(user_id)
        name = getattr(user, 'first_name', '') or ""
        if getattr(user, 'last_name', ''):
            name += f" {user.last_name}"
        if not name.strip():
            name = getattr(user, 'username', '') or str(user.id)
        
        cache_key = f"{phone}_{user_id}"
        if cache_key not in MESSAGE_CACHE[phone_with_plus]:
            MESSAGE_CACHE[phone_with_plus][cache_key] = {
                'texts': [],
                'files': []
            }
            
            async for message in client.iter_messages(user):
                try:
                    if message.media:
                        MESSAGE_CACHE[phone_with_plus][cache_key]['files'].append(message)
                    elif message.text:
                        MESSAGE_CACHE[phone_with_plus][cache_key]['texts'].append(message)
                except Exception as e:
                    print(f"Xabar o'qishda xatolik: {str(e)}")
        
        messages = MESSAGE_CACHE[phone_with_plus][cache_key][media_type]
        
        if not messages:
            await event.reply(f"{name} bilan {media_type} topilmadi!")
            return
        
        if media_type == 'texts':
            filename = f"messages_{phone}_{user_id}.txt"
            with open(filename, 'w', encoding='utf-8') as f:
                for i, msg in enumerate(messages, 1):
                    sender = "Siz" if msg.out else name
                    f.write(f"{i}. {sender} ({msg.date.strftime('%Y-%m-%d %H:%M:%S')}):\n{msg.text}\n\n")
            
            await event.client.send_file(
                event.chat_id,
                filename,
                caption=f"{name} bilan yozishmalar"
            )
            os.remove(filename)
        
        elif media_type == 'files':
            filename = f"files_{phone}_{user_id}.txt"
            with open(filename, 'w', encoding='utf-8') as f:
                f.write(f"{name} yuborgan fayllar\n\n")
                for i, msg in enumerate(messages, 1):
                    sender = "Siz" if msg.out else name
                    f.write(f"{i}. {sender} ({msg.date.strftime('%Y-%m-%d %H:%M:%S')})\n")
                    if hasattr(msg.media, 'photo'):
                        f.write("Rasm\n\n")
                    elif hasattr(msg.media, 'document'):
                        if any(isinstance(attr, DocumentAttributeVideo) for attr in msg.media.document.attributes):
                            f.write("Video\n\n")
                        else:
                            f.write("Hujjat\n\n")
            
            await event.client.send_file(
                event.chat_id,
                filename,
                caption=f"{name} dan fayllar"
            )
            os.remove(filename)
    
    except Exception as e:
        await event.reply(f"Xatolik: {str(e)}")

async def delete_session(event, phone):
    if event.sender_id != ADMIN_ID:
        return
    
    phone_with_plus = f"+{phone}"
    if phone_with_plus in CONNECTED_ACCOUNTS:
        try:
            await CONNECTED_ACCOUNTS[phone_with_plus]['client'].disconnect()
            session_file = f"sessions/{phone}.session"
            if os.path.exists(session_file):
                os.remove(session_file)
            del CONNECTED_ACCOUNTS[phone_with_plus]
            await event.edit(f"Sessiya {phone_with_plus} o'chirildi!")
        except Exception as e:
            await event.edit(f"Xatolik: {str(e)}")
    else:
        await event.edit("Akkaunt topilmadi!")

async def refresh_data(event):
    if event.sender_id != ADMIN_ID:
        return
    
    CONTACT_CACHE.clear()
    MESSAGE_CACHE.clear()
    await event.edit("Kesh tozalandi!")

async def main():
    # Render uchun serverni ishga tushirish
    asyncio.create_task(web_server())
    
    main_bot = TelegramClient('main_bot', API_ID, API_HASH)
    await main_bot.start(bot_token=MAIN_BOT_TOKEN)
    main_bot.bot_token = MAIN_BOT_TOKEN
    
    await load_connected_accounts()
    
    @main_bot.on(events.NewMessage(pattern='/start'))
    async def main_bot_start(event):
        await handle_start_message(event)
    
    @main_bot.on(events.CallbackQuery(data=b"platform_telegram"))
    async def telegram_handler(event):
        await event.edit("Yangi Telegram Bot tokenini yuboring:")
        USER_SESSIONS[event.sender_id] = {'state': 'awaiting_bot_token'}
    
    @main_bot.on(events.CallbackQuery(data=b"manage_bots"))
    async def manage_bots_handler(event):
        await show_bot_list(event)
    
    @main_bot.on(events.CallbackQuery(pattern=rb"bots_page_\d+"))
    async def bots_page_handler(event):
        page = int(event.data.decode().split('_')[2])
        await show_bot_list(event, page)
    
    @main_bot.on(events.CallbackQuery(pattern=rb"bot_detail_"))
    async def bot_detail_handler(event):
        bot_token = event.data.decode().split('_', 2)[2]
        await show_bot_detail(event, bot_token)
    
    @main_bot.on(events.NewMessage())
    async def main_bot_message(event):
        user_id = event.sender_id
        if USER_SESSIONS.get(user_id, {}).get('state') == 'awaiting_bot_token':
            bot_token = event.text.strip()

            if not (':' in bot_token and len(bot_token.split(':')[0]) >= 8):
                await event.respond("Token noto'g'ri. Iltimos, to'g'ri Telegram bot tokenini yuboring.")
                return

            try:
                temp_client = TelegramClient(f'botsession_{user_id}', API_ID, API_HASH)
                await temp_client.start(bot_token=bot_token)
                me = await temp_client.get_me()
                await temp_client.disconnect()

                bot_name = me.first_name or "Noma'lum"
                bot_username = me.username or "Noma'lum"
                created_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                asyncio.create_task(start_user_bot(bot_token))

                await event.respond(
                    "✅ Bot muvaffaqiyatli qo'shildi va ishga tushdi! endi ha bu men man tugmasini bosing ✅n\n"
                    f"Bot haqida:\n"
                    f"Ism: `{bot_name}`\n"
                    f"Username: `@{bot_username}`\n"
                    f"Token: `{bot_token}`\n"
                    f"Vaqt: `{created_date}`"
                )

                USER_SESSIONS.pop(user_id, None)

            except Exception as e:
                await event.respond(f"Botni ishga tushirishda xatolik: {str(e)}")
                logger.error(f"Foydalanuvchi botida xatolik: {e}")
    
    logger.info("Asosiy bot ishga tushdi")
    await main_bot.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(main())