#!/usr/bin/env python3
"""
Telegram Channel Monitor Bot - Production Grade

Monitors Telegram channels with:
- Gemini 2.5 Pro translations (highest quality)
- Fallback chain: Pro -> Flash -> Flash-Lite
- Concurrent message processing
- Multi-layer deduplication (Hash + Jaccard + Semantic embeddings)
- Smart rate limiting
- Bot API notifications with inline buttons
- Split routing: text -> TARGET_CHAT_ID, videos -> VIDEO_CHAT_ID
- On-demand video summarization (button-triggered)
"""

import os
import json
import time
import asyncio
import logging
import tempfile
from typing import Optional, List, Dict, Any, Callable, Awaitable
from dotenv import load_dotenv
import aiohttp
from telethon import TelegramClient, events
import google.generativeai as genai
from deduplication import MessageDeduplicator
from semantic_dedup import SemanticDeduplicator
from channels import get_channel_name
from ad_detector import AdDetector
from video_summarizer import VideoSummarizer

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
TELEGRAM_API_ID = int(os.getenv('TELEGRAM_API_ID', 0))
TELEGRAM_API_HASH = os.getenv('TELEGRAM_API_HASH', '')
TELEGRAM_PHONE = os.getenv('TELEGRAM_PHONE', '')
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', '')
# Optional second bot for the video channel. Falls back to the main bot.
VIDEO_BOT_TOKEN = os.getenv('VIDEO_BOT_TOKEN', '').strip() or TELEGRAM_BOT_TOKEN
MONITOR_CHANNELS = [int(ch.strip()) for ch in os.getenv('MONITOR_CHANNELS', '').split(',') if ch.strip()]
TARGET_CHAT_ID = int(os.getenv('TARGET_CHAT_ID', 0))
# Optional dedicated channel for video messages. Falls back to TARGET_CHAT_ID.
_video_chat_raw = os.getenv('VIDEO_CHAT_ID', '').strip()
VIDEO_CHAT_ID = int(_video_chat_raw) if _video_chat_raw else TARGET_CHAT_ID
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY', '')

if not all([TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_PHONE, TELEGRAM_BOT_TOKEN, MONITOR_CHANNELS, TARGET_CHAT_ID, GEMINI_API_KEY]):
    raise ValueError("Missing required environment variables. Check .env file.")

genai.configure(api_key=GEMINI_API_KEY)


class RateLimiter:
    """Token bucket rate limiter to stay under API quotas."""

    def __init__(self, max_per_minute: int):
        self.max_per_minute = max_per_minute
        self.timestamps: List[float] = []
        self.lock = asyncio.Lock()

    async def acquire(self):
        async with self.lock:
            now = time.time()
            self.timestamps = [t for t in self.timestamps if now - t < 60]

            if len(self.timestamps) >= self.max_per_minute:
                sleep_time = 60 - (now - self.timestamps[0]) + 0.1
                if sleep_time > 0:
                    logger.debug(f"Rate limit hit, sleeping {sleep_time:.1f}s")
                    await asyncio.sleep(sleep_time)
                    self.timestamps = []

            self.timestamps.append(time.time())


class BotNotifier:
    """Telegram Bot API client with text/video/inline-button support and update polling."""

    def __init__(self, bot_token: str):
        self.bot_token = bot_token
        self.api_url = f"https://api.telegram.org/bot{bot_token}"
        self._session: Optional[aiohttp.ClientSession] = None
        self._update_offset = 0

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _call(self, method: str, payload: Optional[dict] = None,
                    files: Optional[dict] = None, timeout: int = 15) -> Optional[dict]:
        """Generic Bot API call. Returns parsed JSON or None on failure."""
        try:
            session = await self._get_session()
            url = f"{self.api_url}/{method}"

            if files:
                data = aiohttp.FormData()
                for k, v in (payload or {}).items():
                    if isinstance(v, (dict, list)):
                        data.add_field(k, json.dumps(v))
                    else:
                        data.add_field(k, str(v))
                for field_name, (filename, fh) in files.items():
                    data.add_field(field_name, fh, filename=filename)
                async with session.post(
                    url, data=data,
                    timeout=aiohttp.ClientTimeout(total=timeout)
                ) as r:
                    return await r.json()
            else:
                async with session.post(
                    url, json=payload,
                    timeout=aiohttp.ClientTimeout(total=timeout)
                ) as r:
                    return await r.json()

        except Exception as e:
            logger.error(f"Bot API {method} failed: {e}")
            return None

    async def send_message(self, chat_id: int, text: str,
                           buttons: Optional[List[List[dict]]] = None,
                           reply_to: Optional[int] = None,
                           parse_mode: str = 'Markdown') -> Optional[int]:
        """Send a text message. Returns message_id on success."""
        if len(text) > 4000:
            text = text[:3997] + "..."

        payload: Dict[str, Any] = {
            'chat_id': chat_id,
            'text': text,
            'parse_mode': parse_mode,
            'disable_web_page_preview': True
        }
        if buttons:
            payload['reply_markup'] = {'inline_keyboard': buttons}
        if reply_to:
            payload['reply_to_message_id'] = reply_to

        result = await self._call('sendMessage', payload)
        if result and result.get('ok'):
            return result['result']['message_id']

        # Retry without markdown if parse failed
        if result and not result.get('ok') and 'parse' in str(result.get('description', '')).lower():
            payload.pop('parse_mode', None)
            result = await self._call('sendMessage', payload)
            if result and result.get('ok'):
                return result['result']['message_id']

        if result:
            logger.error(f"sendMessage failed: {result.get('description')}")
        return None

    async def send_video(self, chat_id: int, video_path: str,
                         caption: Optional[str] = None,
                         buttons: Optional[List[List[dict]]] = None,
                         parse_mode: str = 'Markdown') -> Optional[int]:
        """Upload and send a video. Returns message_id on success."""
        payload: Dict[str, Any] = {'chat_id': chat_id, 'supports_streaming': True}
        if caption:
            if len(caption) > 1024:
                caption = caption[:1021] + "..."
            payload['caption'] = caption
            payload['parse_mode'] = parse_mode
        if buttons:
            payload['reply_markup'] = {'inline_keyboard': buttons}

        def open_file():
            return open(video_path, 'rb')

        try:
            with open_file() as f:
                files = {'video': (os.path.basename(video_path), f)}
                result = await self._call('sendVideo', payload, files, timeout=180)

            if result and result.get('ok'):
                return result['result']['message_id']

            # Retry without markdown if caption parse failed
            if result and not result.get('ok') and 'parse' in str(result.get('description', '')).lower():
                payload.pop('parse_mode', None)
                with open_file() as f:
                    files = {'video': (os.path.basename(video_path), f)}
                    result = await self._call('sendVideo', payload, files, timeout=180)
                if result and result.get('ok'):
                    return result['result']['message_id']

            if result:
                logger.error(f"sendVideo failed: {result.get('description')}")
            return None
        except Exception as e:
            logger.error(f"sendVideo exception: {e}")
            return None

    async def answer_callback(self, callback_id: str, text: Optional[str] = None):
        payload: Dict[str, Any] = {'callback_query_id': callback_id}
        if text:
            payload['text'] = text
        await self._call('answerCallbackQuery', payload)

    async def edit_buttons(self, chat_id: int, message_id: int,
                           buttons: List[List[dict]]):
        payload = {
            'chat_id': chat_id,
            'message_id': message_id,
            'reply_markup': {'inline_keyboard': buttons}
        }
        await self._call('editMessageReplyMarkup', payload)

    async def remove_buttons(self, chat_id: int, message_id: int):
        payload = {
            'chat_id': chat_id,
            'message_id': message_id,
            'reply_markup': {'inline_keyboard': []}
        }
        await self._call('editMessageReplyMarkup', payload)

    async def test_connection(self) -> bool:
        result = await self._call('getMe', timeout=10)
        if result and result.get('ok'):
            bot_name = result['result'].get('username', 'unknown')
            logger.info(f"Bot authenticated: @{bot_name}")
            return True
        return False

    async def poll_updates(self, handler: Callable[[dict], Awaitable[None]]):
        """Long-poll getUpdates and dispatch callback queries to handler."""
        logger.info("Bot update polling started")
        while True:
            try:
                payload = {
                    'offset': self._update_offset,
                    'timeout': 30,
                    'allowed_updates': ['callback_query']
                }
                result = await self._call('getUpdates', payload, timeout=40)
                if not result or not result.get('ok'):
                    await asyncio.sleep(2)
                    continue

                for update in result.get('result', []):
                    self._update_offset = update['update_id'] + 1
                    callback = update.get('callback_query')
                    if callback:
                        # Handle concurrently so slow ones don't block polling
                        asyncio.create_task(handler(callback))

            except asyncio.CancelledError:
                logger.info("Bot polling cancelled")
                break
            except Exception as e:
                logger.error(f"Poll updates error: {e}")
                await asyncio.sleep(5)


class TranslationService:
    """Translation service with fallback chain: Pro -> Flash -> Flash-Lite."""

    def __init__(self):
        self.safety_settings = {
            'HARM_CATEGORY_HARASSMENT': 'BLOCK_NONE',
            'HARM_CATEGORY_HATE_SPEECH': 'BLOCK_NONE',
            'HARM_CATEGORY_SEXUALLY_EXPLICIT': 'BLOCK_NONE',
            'HARM_CATEGORY_DANGEROUS_CONTENT': 'BLOCK_NONE',
        }

        self.model_pro = genai.GenerativeModel(
            'gemini-2.5-pro', safety_settings=self.safety_settings
        )
        self.model_flash = genai.GenerativeModel(
            'gemini-2.5-flash', safety_settings=self.safety_settings
        )
        self.model_lite = genai.GenerativeModel(
            'gemini-2.5-flash-lite', safety_settings=self.safety_settings
        )

        self.limiter_pro = RateLimiter(max_per_minute=150)
        self.limiter_flash = RateLimiter(max_per_minute=1000)
        self.limiter_lite = RateLimiter(max_per_minute=2000)

    @staticmethod
    def is_hebrew(text: str, threshold: float = 0.3) -> bool:
        if not text:
            return False
        hebrew_chars = sum(1 for c in text if '\u0590' <= c <= '\u05FF')
        total_letters = sum(1 for c in text if c.isalpha())
        if total_letters == 0:
            return False
        return (hebrew_chars / total_letters) >= threshold

    def _build_prompt(self, text: str, channel_name: str = "") -> str:
        context_hint = f"\nContext: This message is from the news channel '{channel_name}'." if channel_name else ""

        return f"""You are a professional Middle East news translator with expertise in Hebrew, Arabic, Persian, and English.{context_hint}

Translate the following news text to Hebrew with these guidelines:
- Preserve all facts, names, places, and numbers exactly
- Maintain the original tone (urgent, analytical, breaking news, etc.)
- Use natural idiomatic Hebrew that news readers expect
- Keep proper nouns (people, places, organizations) in standard Hebrew forms
- Retain any hashtags, emojis, or formatting from the original
- For breaking news urgency markers, translate to Hebrew equivalents (مباشر → בשידור חי, etc.)

Original text:
{text}

Provide ONLY the Hebrew translation, no explanations or commentary."""

    async def _try_with_model(self, text: str, model, limiter: RateLimiter,
                              timeout: int, channel_name: str = "") -> Optional[str]:
        await limiter.acquire()
        prompt = self._build_prompt(text, channel_name)
        loop = asyncio.get_event_loop()
        response = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: model.generate_content(prompt)),
            timeout=timeout
        )

        if response.candidates and response.candidates[0].finish_reason == 2:
            logger.warning("Content blocked by safety filter")
            return None

        if response and hasattr(response, 'text') and response.text:
            return response.text.strip()
        return None

    async def translate_to_hebrew(self, text: str, channel_name: str = "") -> Optional[str]:
        if not text or not text.strip():
            return None
        if self.is_hebrew(text):
            logger.info("Already Hebrew, skipping translation")
            return text

        attempts = [
            ("Pro", self.model_pro, self.limiter_pro, 25),
            ("Flash", self.model_flash, self.limiter_flash, 20),
            ("Flash-Lite", self.model_lite, self.limiter_lite, 15),
        ]

        for name, model, limiter, timeout in attempts:
            try:
                result = await self._try_with_model(text, model, limiter, timeout, channel_name)
                if result:
                    logger.info(f"Translated via {name}")
                    return result
            except asyncio.TimeoutError:
                logger.warning(f"{name} timeout, trying next...")
            except Exception as e:
                logger.warning(f"{name} failed: {str(e)[:100]}, trying next...")

        logger.error("All translation attempts failed")
        return f"[תרגום נכשל - תוכן מקורי]\n\n{text}"


class TelegramMonitorBot:
    """Main bot: routes text to TARGET_CHAT_ID, videos to VIDEO_CHAT_ID with opt-in summary."""

    def __init__(self):
        self.client = TelegramClient('telegram_session', TELEGRAM_API_ID, TELEGRAM_API_HASH)
        # Text bot (main channel) - just sends messages
        self.notifier = BotNotifier(TELEGRAM_BOT_TOKEN)
        # Video bot (video channel) - sends videos + polls for button callbacks.
        # If no separate token configured, use the main bot for both.
        if VIDEO_BOT_TOKEN and VIDEO_BOT_TOKEN != TELEGRAM_BOT_TOKEN:
            self.video_notifier = BotNotifier(VIDEO_BOT_TOKEN)
        else:
            self.video_notifier = self.notifier
        self.translator = TranslationService()

        self.deduplicator = MessageDeduplicator(
            similarity_threshold=0.60,
            time_window_hours=24,
            max_cache_size=1000
        )
        self.semantic_deduplicator = SemanticDeduplicator(
            similarity_threshold=0.85,
            time_window_hours=24,
            max_cache_size=500
        )

        self.ad_detector = AdDetector(use_ai_fallback=True)
        self.video_summarizer = VideoSummarizer()

        # Pending videos awaiting "summarize" button click
        # Each entry: {'channel_id', 'message_id', 'channel_name', 'caption', 'created_at'}
        self.pending_videos: Dict[str, Dict[str, Any]] = {}
        self.pending_counter = 0

        self.active_tasks = set()
        self._poll_task: Optional[asyncio.Task] = None

    async def start(self):
        logger.info("=" * 60)
        logger.info("Starting Telegram Monitor Bot (Production Grade)")
        logger.info("=" * 60)

        if not await self.notifier.test_connection():
            logger.error("Text bot auth failed! Check TELEGRAM_BOT_TOKEN")
            return

        if self.video_notifier is not self.notifier:
            if not await self.video_notifier.test_connection():
                logger.error("Video bot auth failed! Check VIDEO_BOT_TOKEN")
                return

        await self.client.start(phone=TELEGRAM_PHONE)

        for channel_id in MONITOR_CHANNELS:
            name = get_channel_name(channel_id)
            self.client.add_event_handler(
                self._on_new_message,
                events.NewMessage(chats=channel_id)
            )
            logger.info(f"Monitoring: {name} ({channel_id})")

        split_info = (
            f"📬 טקסט → {TARGET_CHAT_ID}\n"
            f"🎥 סרטונים → {VIDEO_CHAT_ID}"
            if VIDEO_CHAT_ID != TARGET_CHAT_ID else
            f"📬 יעד: {TARGET_CHAT_ID}"
        )

        await self.notifier.send_message(
            TARGET_CHAT_ID,
            f"🤖 *הבוט התחיל לעבוד*\n\n"
            f"📡 עוקב אחר {len(MONITOR_CHANNELS)} ערוצים\n"
            f"🧠 מנוע תרגום: Gemini 2.5 Pro\n"
            f"🔍 זיהוי כפילויות: 3 שכבות\n"
            f"🚫 סינון מודעות: פעיל\n"
            f"🎥 סיכום סרטונים: על פי דרישה (כפתור)\n\n"
            f"{split_info}"
        )

        # Start callback polling on the video bot (where inline buttons live)
        self._poll_task = asyncio.create_task(
            self.video_notifier.poll_updates(self._handle_callback)
        )

        logger.info(f"Bot ready, monitoring {len(MONITOR_CHANNELS)} channels")
        await self.client.run_until_disconnected()

    async def _on_new_message(self, event):
        task = asyncio.create_task(self._process_message(event))
        self.active_tasks.add(task)
        task.add_done_callback(self.active_tasks.discard)

    @staticmethod
    def _has_video(message) -> bool:
        """Check if a Telethon message contains a video."""
        if not message or not message.media:
            return False
        doc = getattr(message.media, 'document', None)
        if doc and getattr(doc, 'mime_type', '').startswith('video/'):
            return True
        if hasattr(message, 'video') and message.video:
            return True
        return False

    async def _process_message(self, event):
        try:
            message_text = event.text or event.message.text or ""
            channel_name = get_channel_name(event.chat_id)
            has_video = self._has_video(event.message)

            if not message_text.strip() and not has_video:
                return

            preview = message_text[:80] if message_text else "[video/media]"
            logger.info(f"[{channel_name}] New: {preview}...")

            # Ad filter
            if message_text.strip():
                is_ad, ad_reason = await self.ad_detector.is_advertisement(message_text)
                if is_ad:
                    logger.info(f"[{channel_name}] Skipped (ad: {ad_reason})")
                    return

            # Dedup (text-based)
            if message_text.strip():
                is_dup, reason = self.deduplicator.is_duplicate(message_text, event.chat_id)
                if is_dup:
                    logger.info(f"[{channel_name}] Skipped (fast-dup: {reason})")
                    return

                is_sem_dup, _, similarity = await self.semantic_deduplicator.is_semantic_duplicate(
                    message_text, event.chat_id
                )
                if is_sem_dup:
                    logger.info(f"[{channel_name}] Skipped (semantic-dup: {similarity:.2%})")
                    return

            # Translate caption/text
            translated_text = ""
            was_translated = False
            if message_text.strip():
                if TranslationService.is_hebrew(message_text):
                    translated_text = message_text
                else:
                    result = await self.translator.translate_to_hebrew(message_text, channel_name)
                    if result:
                        translated_text = result
                        was_translated = True
                    else:
                        translated_text = message_text

            if has_video:
                await self._handle_video_message(
                    event, channel_name, translated_text, was_translated
                )
            else:
                await self._handle_text_message(
                    channel_name, translated_text, was_translated
                )

        except Exception as e:
            logger.error(f"Error processing message: {e}", exc_info=True)

    async def _handle_text_message(self, channel_name: str, text: str, was_translated: bool):
        """Send a pure-text message to the text channel."""
        header = "📰 *תרגום*" if was_translated else "📰 *הודעה חדשה*"
        message = f"{header}\n*{channel_name}*\n\n{text}"

        msg_id = await self.notifier.send_message(TARGET_CHAT_ID, message)
        if msg_id:
            logger.info(f"[{channel_name}] Sent text ✓")
        else:
            logger.error(f"[{channel_name}] Text send failed")

    async def _handle_video_message(self, event, channel_name: str,
                                     translated_text: str, was_translated: bool):
        """Send video to VIDEO_CHAT_ID with translated caption + 'summarize?' button."""
        # Assign a pending ID for later button callback
        self.pending_counter += 1
        pending_id = str(self.pending_counter)

        # Build caption
        header = "🎥 *סרטון*"
        parts = [f"{header}\n*{channel_name}*"]
        if translated_text:
            label = "_(תרגום הכיתוב):_\n" if was_translated else ""
            parts.append(f"\n{label}{translated_text}")
        caption = "\n".join(parts)

        # Inline buttons
        buttons = [[
            {"text": "🎬 סכם את הסרטון", "callback_data": f"sum_{pending_id}"},
            {"text": "❌ דלג", "callback_data": f"skip_{pending_id}"}
        ]]

        # Download video and forward to video channel
        tmp_path = None
        sent_msg_id = None
        try:
            with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as tmp:
                tmp_path = tmp.name

            logger.info(f"[{channel_name}] Downloading video for forward...")
            await event.message.download_media(file=tmp_path)
            size_mb = os.path.getsize(tmp_path) / (1024 * 1024)

            if size_mb > 48:
                # Bot API caps at 50MB - send text fallback only
                logger.warning(f"Video too large ({size_mb:.1f}MB), sending text notification")
                fallback = f"{caption}\n\n⚠️ _סרטון גדול מדי לשליחה ({size_mb:.0f}MB) - ניתן לסכם אותו_"
                sent_msg_id = await self.video_notifier.send_message(
                    VIDEO_CHAT_ID, fallback, buttons=buttons
                )
            else:
                sent_msg_id = await self.video_notifier.send_video(
                    VIDEO_CHAT_ID, tmp_path, caption=caption, buttons=buttons
                )
                if not sent_msg_id:
                    # Video send failed - fall back to text
                    logger.warning(f"[{channel_name}] sendVideo failed, sending text")
                    sent_msg_id = await self.video_notifier.send_message(
                        VIDEO_CHAT_ID,
                        f"{caption}\n\n⚠️ _שליחת הסרטון נכשלה_",
                        buttons=buttons
                    )

            if sent_msg_id:
                self.pending_videos[pending_id] = {
                    'channel_id': event.chat_id,
                    'message_id': event.message.id,
                    'channel_name': channel_name,
                    'caption': translated_text,
                    'bot_message_id': sent_msg_id,
                    'created_at': time.time(),
                }
                logger.info(f"[{channel_name}] Sent video (pending #{pending_id}) ✓")
                self._cleanup_old_pending()
            else:
                logger.error(f"[{channel_name}] Video send failed entirely")

        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    def _cleanup_old_pending(self, max_age_seconds: int = 48 * 3600,
                              max_entries: int = 500):
        """Drop pending entries older than max_age or beyond max_entries."""
        now = time.time()
        to_remove = [
            pid for pid, entry in self.pending_videos.items()
            if now - entry.get('created_at', now) > max_age_seconds
        ]
        for pid in to_remove:
            del self.pending_videos[pid]

        if len(self.pending_videos) > max_entries:
            sorted_pids = sorted(
                self.pending_videos.items(),
                key=lambda kv: kv[1].get('created_at', 0)
            )
            for pid, _ in sorted_pids[:len(self.pending_videos) - max_entries]:
                del self.pending_videos[pid]

    async def _handle_callback(self, callback: dict):
        """Handle inline button click from the video channel."""
        try:
            callback_id = callback.get('id')
            data = callback.get('data', '') or ''
            msg = callback.get('message') or {}
            chat_id = msg.get('chat', {}).get('id')
            msg_id = msg.get('message_id')

            if not data or '_' not in data or not chat_id or not msg_id:
                if callback_id:
                    await self.video_notifier.answer_callback(callback_id)
                return

            action, pending_id = data.split('_', 1)

            if action == 'noop':
                await self.video_notifier.answer_callback(callback_id)
                return

            entry = self.pending_videos.get(pending_id)
            if not entry:
                await self.video_notifier.answer_callback(callback_id, "⏱ פג תוקף")
                await self.video_notifier.remove_buttons(chat_id, msg_id)
                return

            if action == 'skip':
                await self.video_notifier.answer_callback(callback_id, "דילגת על הסיכום")
                await self.video_notifier.remove_buttons(chat_id, msg_id)
                del self.pending_videos[pending_id]
                return

            if action == 'sum':
                await self.video_notifier.answer_callback(callback_id, "מסכם את הסרטון...")
                # Show progress on the message
                await self.video_notifier.edit_buttons(chat_id, msg_id, [[
                    {"text": "⏳ מעבד את הסרטון...", "callback_data": "noop_x"}
                ]])

                try:
                    # Re-fetch the original message via Telethon
                    orig_msg = await self.client.get_messages(
                        entry['channel_id'], ids=entry['message_id']
                    )

                    if not orig_msg:
                        await self.video_notifier.send_message(
                            chat_id, "❌ ההודעה המקורית לא נמצאה", reply_to=msg_id
                        )
                        await self.video_notifier.remove_buttons(chat_id, msg_id)
                        return

                    summary = await self.video_summarizer.download_and_summarize(
                        orig_msg, entry['channel_name']
                    )

                    if summary:
                        await self.video_notifier.send_message(
                            chat_id,
                            f"🎬 *סיכום הסרטון:*\n_{entry['channel_name']}_\n\n{summary}",
                            reply_to=msg_id
                        )
                        logger.info(f"Summarized pending #{pending_id}")
                    else:
                        await self.video_notifier.send_message(
                            chat_id,
                            "❌ סיכום הסרטון נכשל (יתכן שהסרטון גדול מדי או לא נתמך)",
                            reply_to=msg_id
                        )
                finally:
                    await self.video_notifier.remove_buttons(chat_id, msg_id)
                    self.pending_videos.pop(pending_id, None)

        except Exception as e:
            logger.error(f"Callback handler error: {e}", exc_info=True)

    async def stop(self):
        logger.info("Stopping bot...")

        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass

        if self.active_tasks:
            logger.info(f"Waiting for {len(self.active_tasks)} active tasks...")
            await asyncio.wait(self.active_tasks, timeout=30)

        await self.notifier.close()
        if self.video_notifier is not self.notifier:
            await self.video_notifier.close()
        await self.client.disconnect()
        logger.info("Bot stopped")


async def main():
    bot = TelegramMonitorBot()
    try:
        await bot.start()
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt")
    finally:
        await bot.stop()


if __name__ == '__main__':
    asyncio.run(main())
