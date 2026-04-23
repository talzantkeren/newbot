#!/usr/bin/env python3
"""
Video Summarization Module

Uses Gemini 2.5 Flash to understand and summarize video content.
Gemini can process:
- Video up to ~1 hour long
- Speech in Arabic, Hebrew, Persian, English
- On-screen text (OCR)
- Visual content (people, locations, actions)
"""

import os
import asyncio
import logging
import tempfile
from typing import Optional
import google.generativeai as genai

logger = logging.getLogger(__name__)


class VideoSummarizer:
    """Summarizes video content in Hebrew using Gemini video understanding."""

    MAX_VIDEO_SIZE_MB = 50  # Skip very large videos to control costs
    MAX_DURATION_SECONDS = 600  # 10 minutes max

    def __init__(self):
        self.safety_settings = {
            'HARM_CATEGORY_HARASSMENT': 'BLOCK_NONE',
            'HARM_CATEGORY_HATE_SPEECH': 'BLOCK_NONE',
            'HARM_CATEGORY_SEXUALLY_EXPLICIT': 'BLOCK_NONE',
            'HARM_CATEGORY_DANGEROUS_CONTENT': 'BLOCK_NONE',
        }
        # Flash-Lite: cheapest option for video understanding
        self.model = genai.GenerativeModel(
            'gemini-2.5-flash-lite',
            safety_settings=self.safety_settings
        )

        self.stats = {
            'total_videos': 0,
            'summarized': 0,
            'skipped_too_large': 0,
            'failed': 0
        }

    async def summarize_video(self, video_path: str, channel_name: str = "",
                              caption: str = "") -> Optional[str]:
        """
        Upload a video to Gemini and get a Hebrew summary.

        Args:
            video_path: Local path to video file
            channel_name: Source channel for context
            caption: Original text caption from the message

        Returns:
            Hebrew summary string, or None on failure
        """
        self.stats['total_videos'] += 1

        try:
            size_mb = os.path.getsize(video_path) / (1024 * 1024)
            if size_mb > self.MAX_VIDEO_SIZE_MB:
                logger.warning(f"Video too large ({size_mb:.1f}MB), skipping summary")
                self.stats['skipped_too_large'] += 1
                return None

            logger.info(f"Uploading video ({size_mb:.1f}MB) to Gemini...")

            loop = asyncio.get_event_loop()
            video_file = await loop.run_in_executor(
                None,
                lambda: genai.upload_file(path=video_path)
            )

            # Wait for processing (Gemini needs time to index the video)
            while video_file.state.name == "PROCESSING":
                await asyncio.sleep(2)
                video_file = await loop.run_in_executor(
                    None,
                    lambda: genai.get_file(video_file.name)
                )

            if video_file.state.name == "FAILED":
                logger.error("Gemini video processing failed")
                self.stats['failed'] += 1
                return None

            context = f"Source channel: {channel_name}\n" if channel_name else ""
            caption_context = f"Original caption: {caption}\n" if caption else ""

            prompt = f"""{context}{caption_context}
This is a video from a Middle East news channel.

Please provide a concise Hebrew summary of this video covering:
1. What is shown (people, locations, events)
2. What is said (key statements, announcements)
3. Any text shown on screen (news tickers, captions)
4. Overall context and significance

Keep the summary focused and factual (3-6 sentences).
Respond ONLY in Hebrew with the summary, no preamble."""

            response = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: self.model.generate_content([video_file, prompt])
                ),
                timeout=120
            )

            # Clean up the uploaded file to avoid storage accumulation
            try:
                await loop.run_in_executor(
                    None,
                    lambda: genai.delete_file(video_file.name)
                )
            except Exception as e:
                logger.debug(f"File cleanup warning: {e}")

            if response and response.text:
                self.stats['summarized'] += 1
                return response.text.strip()

            self.stats['failed'] += 1
            return None

        except asyncio.TimeoutError:
            logger.error("Video summarization timeout")
            self.stats['failed'] += 1
            return None
        except Exception as e:
            logger.error(f"Video summarization failed: {e}")
            self.stats['failed'] += 1
            return None

    async def download_and_summarize(self, message, channel_name: str = "") -> Optional[str]:
        """
        Download a Telethon message's video and summarize it.

        Args:
            message: Telethon message object with video media
            channel_name: For context

        Returns:
            Hebrew summary or None
        """
        tmp_path = None
        try:
            # Download to a temp file
            with tempfile.NamedTemporaryFile(
                suffix='.mp4', delete=False
            ) as tmp:
                tmp_path = tmp.name

            logger.info("Downloading video from Telegram...")
            await message.download_media(file=tmp_path)

            caption = message.text or ""
            return await self.summarize_video(tmp_path, channel_name, caption)

        except Exception as e:
            logger.error(f"Video download+summarize failed: {e}")
            return None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    def get_stats(self) -> dict:
        return dict(self.stats)
