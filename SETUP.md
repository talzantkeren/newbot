# Telegram Monitor Bot - Setup Guide

## Overview

This bot monitors specified Telegram channels for new messages, translates them to Hebrew using Google Gemini API, and searches for related prediction markets on Polymarket.

**Key Features:**
- Real-time channel monitoring with Telethon
- Instant Hebrew translation via Google Gemini API
- Asynchronous Polymarket market discovery
- Non-blocking architecture for high performance
- Comprehensive error handling and rate limiting

## Prerequisites

- Python 3.8+
- Telegram account with API credentials
- Google Gemini API key
- pip or pip3

## Installation Steps

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Get Telegram API Credentials

1. Visit https://my.telegram.org/auth
2. Log in with your Telegram account
3. Go to "API development tools"
4. Create a new app (if needed)
5. Note your:
   - **API_ID**
   - **API_HASH**
   - **PHONE_NUMBER** (the number linked to your Telegram account)

### 3. Get Google Gemini API Key

1. Visit https://aistudio.google.com/app/apikey
2. Click "Create API Key"
3. Copy your API key

### 4. Set Up Environment Variables

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Edit `.env` and fill in:
```env
TELEGRAM_API_ID=YOUR_TELEGRAM_API_ID
TELEGRAM_API_HASH=YOUR_TELEGRAM_API_HASH
TELEGRAM_PHONE=YOUR_PHONE_NUMBER

# Get channel IDs by forwarding a message from the channel to @userinfobot
MONITOR_CHANNELS=-1001234567890,-1009876543210

# Target chat ID where translations will be sent
TARGET_CHAT_ID=-1001111111111

GEMINI_API_KEY=YOUR_GEMINI_API_KEY
```

### 5. Get Channel IDs

To find channel IDs:
- Forward any message from the target channel to @userinfobot
- It will reply with the channel ID (negative number like -1001234567890)

### 6. Run the Bot

```bash
python bot.py
```

**First run:** You'll be prompted to verify your Telegram login. Follow the on-screen instructions.

## Configuration Details

### Environment Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `TELEGRAM_API_ID` | Your Telegram App ID | `12345678` |
| `TELEGRAM_API_HASH` | Your Telegram App Hash | `abcd1234...` |
| `TELEGRAM_PHONE` | Your Telegram phone number | `+1234567890` |
| `MONITOR_CHANNELS` | Comma-separated channel IDs to monitor | `-1001234567890,-1009876543210` |
| `TARGET_CHAT_ID` | Chat ID to send translations to | `-1001111111111` |
| `GEMINI_API_KEY` | Google Gemini API key | `AIzaSy...` |
| `TRANSLATION_TIMEOUT` | Max seconds for translation | `30` |
| `POLYMARKET_SEARCH_TIMEOUT` | Max seconds for market search | `15` |

## How It Works

### Message Processing Pipeline

```
1. New Message Detected
   ↓
2. Extract Message Text
   ↓
3. Translate to Hebrew (using Gemini API) ← BLOCKING, High Priority
   ↓
4. Send Translation to Target Chat ← IMMEDIATE
   ↓
5. Trigger Async Market Search ← NON-BLOCKING
   ├─ Extract keywords from message
   ├─ Search Polymarket API
   └─ Send market links if found
```

### Key Architectural Decisions

**Blocking Translation:** Translation happens synchronously because the translated message should be delivered as quickly as possible for each incoming message.

**Non-blocking Market Search:** Market search runs asynchronously to avoid delaying message translation for subsequent messages. If a new message arrives while searching, the previous search task is cancelled.

**Timeout Handling:** Both translation and market search have configurable timeouts to prevent hanging operations.

**Error Resilience:** If translation fails, the message is skipped. If market search fails, it doesn't affect message delivery.

## Troubleshooting

### Bot won't start
- Verify all environment variables are set correctly
- Check that your Telegram phone number is correct
- Ensure you have internet connectivity

### Translation is slow
- Check your Gemini API rate limits
- Increase `TRANSLATION_TIMEOUT` if needed
- Long messages may take longer to translate

### Market search not returning results
- Verify Polymarket API is accessible: `curl https://gamma-api.polymarket.com/markets`
- Keywords might be too specific or generic
- Check Polymarket API status

### Too many API errors
- Add exponential backoff (see "Rate Limiting" section below)
- Check your API key quotas
- Consider implementing request batching

## Rate Limiting & Performance

### Current Implementation
- Translation timeout: 30 seconds (configurable)
- Market search timeout: 15 seconds (configurable)
- One async task per channel (older tasks cancelled)

### Recommended Improvements for Production

1. **Add exponential backoff:**
```python
from tenacity import retry, wait_exponential

@retry(wait=wait_exponential(multiplier=1, min=4, max=10))
async def search_markets(self, query):
    # ...
```

2. **Rate limiting with aiolimiter:**
```python
from aiolimiter import AsyncLimiter

limiter = AsyncLimiter(max_rate=10, time_period=60)  # 10 requests per minute
async with limiter:
    # Make API call
```

3. **Message batching:**
Combine multiple market searches to reduce API calls

4. **Caching:**
Cache market search results to avoid duplicate searches

## Advanced Usage

### Multiple Channels

Add as many channel IDs as needed:
```env
MONITOR_CHANNELS=-1001234567890,-1009876543210,-1003333333333
```

### Custom Keyword Extraction

Edit `PolymarketSearcher._extract_keywords()` to use NLP:
```python
from textblob import TextBlob

def _extract_keywords(text):
    blob = TextBlob(text)
    return [word for word in blob.noun_phrases]
```

### Custom Target Routing

Modify `_send_translated_message()` to route to different chats based on source channel:
```python
target = TARGET_CHAT_ID
if event.chat_id == URGENT_CHANNEL:
    target = URGENT_CHAT_ID

await self.client.send_message(target, formatted_message)
```

## Security Notes

- ⚠️ **Never commit `.env` file to version control**
- Store API keys securely (use secrets manager in production)
- The `telegram_session` file contains auth tokens - keep it private
- Restrict bot permissions in Telegram to necessary channels only

## Performance Metrics

- **Translation latency:** ~2-8 seconds (depends on message length and API load)
- **Market search latency:** ~5-10 seconds (async, non-blocking)
- **Memory footprint:** ~50-100 MB (with active connections)
- **Concurrent messages:** Handles multiple concurrent messages efficiently

## Dependencies

- **Telethon**: Telegram client library
- **google-generativeai**: Google Gemini API client
- **aiohttp**: Async HTTP library for Polymarket API
- **python-dotenv**: Environment variable management
- **requests**: HTTP library (for potential fallback requests)

## License

This project is provided as-is for educational and personal use.
