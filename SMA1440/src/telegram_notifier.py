"""
Telegram Notifier for SMA1440 Bot.
Includes:
- HTML escaping helper
- Message chunking (<= 4000 chars)
- send_photo support for signal charts
- Safe mock logging when tokens are not configured
"""

from __future__ import annotations

import html
import os
from typing import Dict, Optional
import requests

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
except ImportError:
    pass


def sanitize_html(text: str) -> str:
    return html.escape(str(text))


class TelegramNotifier:
    def __init__(self, token: Optional[str] = None, chat_id: Optional[str] = None):
        self.token = (
            token
            or os.getenv("SMA1440_TELEGRAM_TOKEN", "").strip()
            or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        )
        self.chat_id = (
            chat_id
            or os.getenv("SMA1440_TELEGRAM_CHAT_ID", "").strip()
            or os.getenv("TELEGRAM_CHAT_ID", "").strip()
        )
        self.base_url = f"https://api.telegram.org/bot{self.token}"

    def is_configured(self) -> bool:
        return bool(
            self.token
            and not self.token.startswith("YOUR_")
            and self.chat_id
            and not self.chat_id.startswith("YOUR_")
        )

    def _send_single(
        self,
        text: str,
        reply_markup: Optional[Dict] = None,
        parse_mode: str = "HTML",
    ) -> bool:
        if not self.is_configured():
            print(f"[Telegram Mock] Would send:\n{text}")
            return False

        try:
            url = f"{self.base_url}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True,
            }
            if reply_markup:
                payload["reply_markup"] = reply_markup
            res = requests.post(url, json=payload, timeout=15)
            if res.status_code != 200:
                print(f"Telegram HTTP {res.status_code}: {res.text[:200]}")
            return res.status_code == 200
        except Exception as e:
            print(f"Telegram send_message error: {e}")
            return False

    def send_message(
        self,
        text: str,
        max_chunk: int = 3900,
        reply_markup: Optional[Dict] = None,
        parse_mode: str = "HTML",
    ) -> bool:
        if len(text) <= max_chunk:
            return self._send_single(text, reply_markup=reply_markup, parse_mode=parse_mode)

        chunks = []
        curr = []
        curr_len = 0
        for line in text.split("\n"):
            add_len = len(line) + 1
            if curr and curr_len + add_len > max_chunk:
                chunks.append("\n".join(curr))
                curr = [line]
                curr_len = len(line)
            else:
                curr.append(line)
                curr_len += add_len
        if curr:
            chunks.append("\n".join(curr))

        ok = True
        for i, chunk in enumerate(chunks):
            rm = reply_markup if i == len(chunks) - 1 else None
            if not self._send_single(chunk, reply_markup=rm, parse_mode=parse_mode):
                ok = False
        return ok

    def send_photo(self, photo_path: str, caption: str = "", parse_mode: str = "HTML") -> bool:
        if not self.is_configured():
            print(f"[Telegram Mock] Would send photo: {photo_path} | {caption}")
            return False
        if not photo_path or not os.path.exists(photo_path):
            return False
        try:
            url = f"{self.base_url}/sendPhoto"
            with open(photo_path, "rb") as f:
                res = requests.post(
                    url,
                    data={
                        "chat_id": self.chat_id,
                        "caption": caption[:1000],
                        "parse_mode": parse_mode,
                    },
                    files={"photo": f},
                    timeout=20,
                )
            return res.status_code == 200
        except Exception as e:
            print(f"Telegram send_photo error: {e}")
            return False
