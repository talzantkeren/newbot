#!/usr/bin/env python3
"""
Diagnose channel access issues.

Checks which channels the Telethon account can actually read from.
"""

import os
import sys
import asyncio
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.errors import ChannelPrivateError, ChannelInvalidError
from channels import get_channel_name

if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

load_dotenv()

TELEGRAM_API_ID = int(os.getenv('TELEGRAM_API_ID', 0))
TELEGRAM_API_HASH = os.getenv('TELEGRAM_API_HASH', '')
TELEGRAM_PHONE = os.getenv('TELEGRAM_PHONE', '')
MONITOR_CHANNELS = [int(ch.strip()) for ch in os.getenv('MONITOR_CHANNELS', '').split(',') if ch.strip()]


async def diagnose():
    client = TelegramClient('telegram_session', TELEGRAM_API_ID, TELEGRAM_API_HASH)
    await client.start(phone=TELEGRAM_PHONE)

    print("\n" + "=" * 70)
    print(f"  Diagnosing {len(MONITOR_CHANNELS)} channels")
    print("=" * 70 + "\n")

    # Get all dialogs (chats user is in)
    print("Fetching your dialogs list...")
    user_dialogs = {}
    async for dialog in client.iter_dialogs():
        user_dialogs[dialog.id] = dialog.name

    print(f"You are in {len(user_dialogs)} total chats/channels\n")

    accessible = []
    not_subscribed = []
    errors = []

    for channel_id in MONITOR_CHANNELS:
        name = get_channel_name(channel_id)

        # Check if user is in this channel
        if channel_id not in user_dialogs:
            not_subscribed.append((channel_id, name))
            print(f"❌ NOT JOINED: {name} ({channel_id})")
            continue

        # Try to fetch a recent message
        try:
            entity = await client.get_entity(channel_id)
            messages = await client.get_messages(entity, limit=1)

            if messages and len(messages) > 0:
                last_msg = messages[0]
                preview = (last_msg.text or "[media/no text]")[:60]
                msg_date = last_msg.date.strftime("%Y-%m-%d %H:%M")
                accessible.append((channel_id, name, msg_date))
                print(f"✅ OK: {name}")
                print(f"   Last message ({msg_date}): {preview}")
            else:
                print(f"⚠️  ACCESSIBLE but NO MESSAGES: {name}")
                accessible.append((channel_id, name, "no messages"))

        except ChannelPrivateError:
            errors.append((channel_id, name, "Private channel - need to join"))
            print(f"🔒 PRIVATE: {name} - need to be a member")
        except ChannelInvalidError:
            errors.append((channel_id, name, "Invalid channel ID"))
            print(f"❌ INVALID ID: {name}")
        except Exception as e:
            errors.append((channel_id, name, str(e)[:80]))
            print(f"❌ ERROR: {name} - {str(e)[:80]}")

    await client.disconnect()

    # Summary
    print("\n" + "=" * 70)
    print("  SUMMARY")
    print("=" * 70)
    print(f"\n✅ Working: {len(accessible)}/{len(MONITOR_CHANNELS)}")
    print(f"❌ Not joined: {len(not_subscribed)}")
    print(f"⚠️  Errors: {len(errors)}")

    if not_subscribed:
        print("\n" + "-" * 70)
        print("CHANNELS YOU NEED TO JOIN:")
        print("-" * 70)
        for channel_id, name in not_subscribed:
            print(f"  • {name} (ID: {channel_id})")
        print("\nOpen Telegram and search for each channel, then click 'Join'.")

    if errors:
        print("\n" + "-" * 70)
        print("CHANNELS WITH ERRORS:")
        print("-" * 70)
        for channel_id, name, err in errors:
            print(f"  • {name}: {err}")


if __name__ == '__main__':
    asyncio.run(diagnose())
