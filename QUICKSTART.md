# Quick Start Guide (5 Minutes)

## Step 1: Install Dependencies (1 min)

```bash
pip install -r requirements.txt
```

## Step 2: Get Your API Keys (2 min)

### Telegram API
1. Go to https://my.telegram.org/auth
2. Log in → API development tools
3. Create app (or use existing)
4. Copy **API_ID** and **API_HASH**
5. Have your **phone number** ready

### Gemini API
1. Go to https://aistudio.google.com/app/apikey
2. Click "Create API Key"
3. Copy the key

## Step 3: Setup .env (1 min)

```bash
cp .env.example .env
```

Edit `.env`:
```env
TELEGRAM_API_ID=123456789
TELEGRAM_API_HASH=your_hash_here
TELEGRAM_PHONE=+1234567890

# To find channel IDs: forward message from channel to @userinfobot
MONITOR_CHANNELS=-1001234567890

TARGET_CHAT_ID=-1001111111111

GEMINI_API_KEY=AIzaSy...
```

## Step 4: Validate Setup (1 min)

```bash
python test_config.py
```

You should see:
```
✓ Environment Variables
✓ Telegram Credentials
✓ Channel IDs
✓ Gemini API
✓ Polymarket API

Passed: 5/5
✓ All tests passed! Bot is ready to run.
```

## Step 5: Run the Bot!

```bash
python bot.py
```

On first run, you'll see:
```
Please enter your phone (or bot token): +1234567890
```

Enter your Telegram phone number. Then confirm the login code sent to Telegram.

After login, you'll see:
```
Bot started and listening for messages...
```

## 🎉 Done!

Your bot is now monitoring the channels you specified. When new messages arrive:
1. They're automatically translated to Hebrew
2. Translation is sent to TARGET_CHAT_ID immediately
3. Related Polymarket markets are searched asynchronously
4. Market links are sent as a follow-up message

## Troubleshooting

**Can't log in?**
- Check phone number format: `+1234567890`
- Check API_ID and API_HASH are correct
- You might need to confirm login via Telegram app

**No messages being processed?**
- Make sure channel IDs in MONITOR_CHANNELS are correct
- Get channel ID: forward message from channel to @userinfobot
- Check bot has permission to read the channel

**API errors?**
- Run `python test_config.py` to diagnose
- Check SETUP.md for detailed troubleshooting

## Next Steps

- **Advanced features?** Use `bot_advanced.py` instead (has caching, retry logic)
- **Custom features?** Check `example_usage.py` for component usage
- **Integrate into project?** Import from bot.py:
  ```python
  from bot import TranslationService, PolymarketSearcher
  ```

## Key Files

| File | Purpose |
|------|---------|
| `bot.py` | Main production bot |
| `bot_advanced.py` | With caching & retry logic |
| `test_config.py` | Validate your setup |
| `example_usage.py` | Component usage examples |
| `SETUP.md` | Detailed setup guide |

## Useful Commands

```bash
# Validate configuration
python test_config.py

# Run with verbose logging
python -u bot.py

# See bot components in action
python example_usage.py

# Check if Polymarket API is available
curl https://gamma-api.polymarket.com/markets?limit=1
```

---

That's it! Your Telegram monitor bot is running. 🚀
