"""
Safe Telegram Command Poller for Bot 7: Thep Trader (--loop mode).
Checks getWebhookInfo first so it never conflicts with an active Google Apps Script Webhook.
"""

import json
from typing import Callable, Dict, Optional
import urllib.request

from .telegram_notifier import ThepTelegramNotifier


def has_active_webhook(token: str) -> bool:
    if not token:
        return False
    url = f"https://api.telegram.org/bot{token}/getWebhookInfo"
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            wh_url = data.get("result", {}).get("url", "")
            return bool(wh_url)
    except Exception:
        return False


class ThepCommandPoller:
    def __init__(self, notifier: ThepTelegramNotifier):
        self.notifier = notifier
        self.last_update_id: int = 0
        self._webhook_checked = False
        self._webhook_active = False

    def poll_once(self, config: Dict, save_config_fn: Optional[Callable[[Dict], None]] = None) -> None:
        if not self.notifier.token or not self.notifier.chat_id:
            return
        if not self._webhook_checked:
            self._webhook_active = has_active_webhook(self.notifier.token)
            self._webhook_checked = True
        if self._webhook_active:
            return

        url = f"https://api.telegram.org/bot{self.notifier.token}/getUpdates?timeout=1"
        if self.last_update_id > 0:
            url += f"&offset={self.last_update_id + 1}"

        try:
            with urllib.request.urlopen(url, timeout=6) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return

        for item in payload.get("result", []):
            uid = int(item.get("update_id", 0))
            self.last_update_id = max(self.last_update_id, uid)
            msg = item.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id", ""))
            if chat_id != str(self.notifier.chat_id):
                continue
            text = str(msg.get("text", "")).strip()
            if not text.startswith("/"):
                continue

            cmd_parts = text.split()
            cmd = cmd_parts[0].lower().split("@")[0]

            if cmd in {"/stat", "/status", "/port"}:
                self.notifier.send_message(self.notifier.format_status_summary(config))
            elif cmd == "/mode" and len(cmd_parts) >= 2:
                target_mode = cmd_parts[1].upper()
                if target_mode in {"SNIPER_ELITE", "PURE_THEP"}:
                    config["filter_mode"] = target_mode
                    if save_config_fn:
                        save_config_fn(config)
                    self.notifier.send_message(
                        f"✅ เปลี่ยนโหมด Thep Trader เป็น <code>{target_mode}</code> เรียบร้อยแล้วครับ"
                    )
                else:
                    self.notifier.send_message("⚠️ โหมดที่รองรับ: <code>/mode SNIPER_ELITE</code> หรือ <code>/mode PURE_THEP</code>")
            elif cmd == "/help":
                self.notifier.send_message(
                    "⚡ <b>คำสั่ง Bot 7: Thep Trader V2</b>\n"
                    "• <code>/stat</code> หรือ <code>/port</code> — ดูพอร์ตและสถิติล่าสุด\n"
                    "• <code>/mode SNIPER_ELITE</code> — โหมดความแม่นสูง 80%+ (Panic Dip + THEP Runner)\n"
                    "• <code>/mode PURE_THEP</code> — ใช้สัญญาณตัดกัน 4/9/4 เพียวๆ"
                )
