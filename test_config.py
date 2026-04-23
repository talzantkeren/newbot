#!/usr/bin/env python3
"""
Configuration validation and API testing utility.

Run this before starting the main bot to ensure all credentials and APIs are working.
"""

import os
import sys
import asyncio

# Fix Windows console encoding for Unicode
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

from dotenv import load_dotenv
import aiohttp
import google.generativeai as genai

load_dotenv()

class Colors:
    """ANSI color codes."""
    GREEN = '\033[92m'
    RED = '\033[91m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    RESET = '\033[0m'

def print_status(message: str, status: bool):
    """Print colored status message."""
    symbol = f"{Colors.GREEN}✓{Colors.RESET}" if status else f"{Colors.RED}✗{Colors.RESET}"
    print(f"{symbol} {message}")

def validate_env_variables() -> bool:
    """Validate required environment variables."""
    print(f"\n{Colors.BLUE}=== Validating Environment Variables ==={Colors.RESET}")

    required_vars = {
        'TELEGRAM_API_ID': 'Telegram API ID',
        'TELEGRAM_API_HASH': 'Telegram API Hash',
        'TELEGRAM_PHONE': 'Telegram Phone Number',
        'MONITOR_CHANNELS': 'Channels to Monitor',
        'TARGET_CHAT_ID': 'Target Chat ID',
        'GEMINI_API_KEY': 'Gemini API Key'
    }

    all_valid = True
    for var, description in required_vars.items():
        value = os.getenv(var, '')
        if value and value != 'YOUR_' and len(str(value)) > 2:
            print_status(f"{description}: {value[:20]}...", True)
        else:
            print_status(f"{description}: NOT SET", False)
            all_valid = False

    return all_valid

def validate_telegram_credentials() -> bool:
    """Validate Telegram API credentials format."""
    print(f"\n{Colors.BLUE}=== Validating Telegram Credentials ==={Colors.RESET}")

    api_id = os.getenv('TELEGRAM_API_ID', '')
    api_hash = os.getenv('TELEGRAM_API_HASH', '')
    phone = os.getenv('TELEGRAM_PHONE', '')

    try:
        api_id_int = int(api_id)
        print_status(f"API ID is valid integer: {api_id_int}", True)
    except ValueError:
        print_status("API ID must be an integer", False)
        return False

    if len(api_hash) == 32:
        print_status(f"API Hash length correct (32 chars)", True)
    else:
        print_status(f"API Hash should be 32 chars, got {len(api_hash)}", False)

    if phone.startswith('+') and len(phone) >= 10:
        print_status(f"Phone number format looks correct", True)
    else:
        print_status("Phone should start with + and be at least 10 digits", False)
        return False

    return True

def validate_channel_ids() -> bool:
    """Validate channel IDs format."""
    print(f"\n{Colors.BLUE}=== Validating Channel IDs ==={Colors.RESET}")

    channels_str = os.getenv('MONITOR_CHANNELS', '')
    try:
        channels = [int(ch.strip()) for ch in channels_str.split(',') if ch.strip()]
        print_status(f"Parsed {len(channels)} channel(s) to monitor", len(channels) > 0)
        for ch in channels:
            print(f"  - Channel ID: {ch}")
        return len(channels) > 0
    except ValueError:
        print_status("Channel IDs must be integers (comma-separated)", False)
        return False

async def test_gemini_api() -> bool:
    """Test Google Gemini API connectivity."""
    print(f"\n{Colors.BLUE}=== Testing Gemini API ==={Colors.RESET}")

    api_key = os.getenv('GEMINI_API_KEY', '')
    if not api_key or api_key.startswith('YOUR_'):
        print_status("Gemini API Key not configured", False)
        return False

    try:
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel('gemini-2.5-flash')

        # Test with a simple translation
        test_text = "Hello, this is a test message."
        response = model.generate_content(f"Translate this to Hebrew: {test_text}")

        if response and response.text:
            print_status("Gemini API is accessible", True)
            print(f"  Test translation: {response.text[:50]}...")
            return True
        else:
            print_status("Gemini API returned empty response", False)
            return False

    except Exception as e:
        print_status(f"Gemini API error: {str(e)[:60]}", False)
        return False

async def run_all_tests() -> bool:
    """Run all validation tests."""
    print(f"{Colors.BLUE}{'=' * 50}{Colors.RESET}")
    print(f"{Colors.BLUE}Telegram Monitor Bot - Configuration Validator{Colors.RESET}")
    print(f"{Colors.BLUE}{'=' * 50}{Colors.RESET}")

    results = []

    # Synchronous tests
    results.append(("Environment Variables", validate_env_variables()))
    results.append(("Telegram Credentials", validate_telegram_credentials()))
    results.append(("Channel IDs", validate_channel_ids()))

    # Async tests
    results.append(("Gemini API", await test_gemini_api()))

    # Summary
    print(f"\n{Colors.BLUE}=== Summary ==={Colors.RESET}")
    passed = sum(1 for _, result in results if result)
    total = len(results)

    for test_name, result in results:
        print_status(test_name, result)

    print(f"\n{Colors.BLUE}Passed: {passed}/{total}{Colors.RESET}")

    if passed == total:
        print(f"\n{Colors.GREEN}✓ All tests passed! Bot is ready to run.{Colors.RESET}")
        print(f"{Colors.YELLOW}Next step: python bot.py{Colors.RESET}\n")
        return True
    else:
        print(f"\n{Colors.RED}✗ Some tests failed. Please check configuration.{Colors.RESET}")
        print(f"{Colors.YELLOW}See SETUP.md for troubleshooting guide.{Colors.RESET}\n")
        return False

if __name__ == '__main__':
    success = asyncio.run(run_all_tests())
    sys.exit(0 if success else 1)
