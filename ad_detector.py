#!/usr/bin/env python3
"""
Ad Detection Module

Uses Gemini Flash-Lite to classify messages as ads or real news.
Two-stage approach:
1. Fast keyword pre-filter (free, instant)
2. Gemini classification for uncertain cases
"""

import re
import asyncio
import logging
from typing import Tuple, Optional
import google.generativeai as genai

logger = logging.getLogger(__name__)


class AdDetector:
    """Detects advertisement messages to filter them out before translation."""

    # Keywords that strongly indicate ads (Hebrew, English, Arabic)
    STRONG_AD_KEYWORDS = {
        # Hebrew
        'לחצו כאן', 'הירשמו עכשיו', 'קוד הטבה', 'מבצע', 'הנחה',
        'שיווק', 'פרסומת', 'חסות', 'במבצע', 'הזמנה מיוחדת',
        'תחילת המכירות', 'עד גמר המלאי', 'ב״ה', 'קוד קופון',
        # English
        'click here', 'sign up now', 'promo code', 'discount',
        'sponsored', 'advertisement', 'limited offer', 'buy now',
        'coupon code', 'affiliate', 'sale ends',
        # Arabic
        'اضغط هنا', 'سجل الآن', 'رمز ترويجي', 'خصم', 'عرض محدود',
        'اشتر الآن', 'كوبون', 'برعاية',
    }

    # Promotional patterns
    AD_PATTERNS = [
        r'https?://\S*(bit\.ly|tinyurl|goo\.gl|shorturl)',  # Short URLs
        r'\b(use code|קוד|رمز)\s*:?\s*\w+',  # Promo codes
        r'\b\d+\s*%\s*(off|הנחה|خصم)',  # Percentage discounts
        r'(whatsapp|واتساب|וואטסאפ).{0,30}(\+?\d{10,})',  # WhatsApp contacts
        r'👇.*(הירשמו|sign up|سجل)',  # Call-to-action with emoji
    ]

    def __init__(self, use_ai_fallback: bool = True):
        """
        Args:
            use_ai_fallback: If True, use Gemini for borderline cases
        """
        self.use_ai_fallback = use_ai_fallback

        if use_ai_fallback:
            self.classifier = genai.GenerativeModel(
                'gemini-2.5-flash-lite',
                safety_settings={
                    'HARM_CATEGORY_HARASSMENT': 'BLOCK_NONE',
                    'HARM_CATEGORY_HATE_SPEECH': 'BLOCK_NONE',
                    'HARM_CATEGORY_SEXUALLY_EXPLICIT': 'BLOCK_NONE',
                    'HARM_CATEGORY_DANGEROUS_CONTENT': 'BLOCK_NONE',
                }
            )

        self.stats = {
            'total_checked': 0,
            'keyword_ads': 0,
            'ai_ads': 0,
            'ai_calls': 0,
            'news': 0
        }

    def _keyword_check(self, text: str) -> Tuple[bool, str]:
        """
        Fast keyword-based ad detection.

        Returns:
            (is_ad, reason)
        """
        text_lower = text.lower()

        # Check strong ad keywords
        for keyword in self.STRONG_AD_KEYWORDS:
            if keyword.lower() in text_lower:
                return True, f"keyword:'{keyword}'"

        # Check regex patterns
        for pattern in self.AD_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                return True, f"pattern_match"

        # Multiple URLs often indicates promotional content
        url_count = len(re.findall(r'https?://\S+', text))
        if url_count >= 3:
            return True, f"many_urls:{url_count}"

        # Very short with URL = probably just a link ad
        if len(text) < 50 and url_count > 0:
            return True, "short_with_url"

        return False, "no_keyword_match"

    async def _ai_check(self, text: str) -> Tuple[bool, float]:
        """
        Use Gemini to classify borderline cases.

        Returns:
            (is_ad, confidence)
        """
        try:
            self.stats['ai_calls'] += 1

            prompt = f"""Classify this Telegram message from a news channel.

Is this an ADVERTISEMENT or PROMOTIONAL content? Or is it a NEWS/information message?

Examples of ADS: product promotions, affiliate links, course enrollments, discount codes, cryptocurrency promotions, betting/gambling ads, sponsored content.

Examples of NEWS: political events, breaking news, military updates, statements by officials, analysis, reports on events.

Message:
{text[:1000]}

Respond with ONLY one word: "AD" or "NEWS"
"""

            loop = asyncio.get_event_loop()
            response = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: self.classifier.generate_content(prompt)
                ),
                timeout=10
            )

            if response and response.text:
                result = response.text.strip().upper()
                is_ad = "AD" in result and "NEWS" not in result
                return is_ad, 0.9 if is_ad else 0.1

            return False, 0.5

        except Exception as e:
            logger.warning(f"AI ad check failed: {e}")
            return False, 0.5

    async def is_advertisement(self, text: str) -> Tuple[bool, str]:
        """
        Check if message is an advertisement.

        Returns:
            (is_ad, reason)
        """
        self.stats['total_checked'] += 1

        if not text or len(text.strip()) < 10:
            return False, "too_short"

        # Stage 1: Fast keyword check
        is_ad_keyword, reason = self._keyword_check(text)
        if is_ad_keyword:
            self.stats['keyword_ads'] += 1
            return True, f"kw:{reason}"

        # Stage 2: AI classification for uncertain cases
        # Only use AI if message has suspicious indicators:
        # - Contains emojis + call to action
        # - Has URL
        # - Relatively short
        needs_ai_check = (
            self.use_ai_fallback and (
                len(re.findall(r'https?://\S+', text)) > 0 or
                bool(re.search(r'[📢📣🎯🎁💰🔥⭐✨💎🚀]', text)) or
                '@' in text  # Mentions often in ads
            )
        )

        if needs_ai_check:
            is_ad_ai, confidence = await self._ai_check(text)
            if is_ad_ai and confidence > 0.7:
                self.stats['ai_ads'] += 1
                return True, f"ai:conf={confidence:.2f}"

        self.stats['news'] += 1
        return False, "news"

    def get_stats(self) -> dict:
        total = self.stats['total_checked']
        ads = self.stats['keyword_ads'] + self.stats['ai_ads']
        return {
            **self.stats,
            'ad_rate': (ads / total * 100) if total > 0 else 0
        }
