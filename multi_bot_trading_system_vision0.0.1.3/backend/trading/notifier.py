import json
import urllib.error
import urllib.request

from backend import config


class TelegramNotifier:
    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    def send(self, message: str) -> None:
        token = str(getattr(config.config, "TELEGRAM_BOT_TOKEN", "")).strip()
        chat_id = str(getattr(config.config, "TELEGRAM_CHAT_ID", "")).strip()
        if not token or not chat_id:
            raise ValueError("Telegram bot token and chat ID must be configured")

        payload = json.dumps({
            "chat_id": chat_id,
            "text": message,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise RuntimeError("Telegram notification could not be delivered") from error
        if not isinstance(body, dict) or body.get("ok") is not True:
            raise RuntimeError("Telegram API rejected the notification")
