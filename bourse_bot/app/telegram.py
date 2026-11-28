"""Telegram : envoi des messages et réception des boutons Approuver / Refuser.

- Jeton et identifiant de conversation UNIQUEMENT dans les variables d'environnement.
- Seuls les messages venant de MON identifiant de conversation sont acceptés.
- Réception par « long polling » (pas besoin d'adresse publique).
- Le jeton n'apparaît jamais dans les journaux.
"""
from __future__ import annotations

import json
import os
from typing import Callable

API = "https://api.telegram.org"
Transport = Callable[[str, dict], dict]


class TelegramIndisponible(Exception):
    pass


def _transport_reel(jeton: str) -> Transport:
    import httpx

    def envoyer(methode: str, donnees: dict) -> dict:
        try:
            r = httpx.post(f"{API}/bot{jeton}/{methode}", json=donnees, timeout=40)
            return r.json()
        except Exception as e:  # le message d'erreur ne doit jamais contenir le jeton
            raise TelegramIndisponible(type(e).__name__) from None
    return envoyer


class Telegram:
    def __init__(self, chat_id: str, transport: Transport):
        self.chat_id, self._t = str(chat_id), transport
        self._offset = 0

    @classmethod
    def depuis_env(cls) -> "Telegram | None":
        jeton, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
        if not (jeton and chat):
            return None
        return cls(chat, _transport_reel(jeton))

    def envoyer(self, texte: str, boutons: list[tuple[str, str]] | None = None) -> bool:
        donnees = {"chat_id": self.chat_id, "text": texte[:4000], "disable_web_page_preview": True}
        if boutons:
            donnees["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in boutons]]}
        return bool(self._t("sendMessage", donnees).get("ok"))

    def lire_reponses(self) -> list[tuple[str, str]]:
        """Renvoie les (action, valeur) des boutons pressés PAR MOI uniquement."""
        r = self._t("getUpdates", {"offset": self._offset, "timeout": 0, "allowed_updates": ["callback_query"]})
        res = []
        for u in r.get("result", []):
            self._offset = max(self._offset, u["update_id"] + 1)
            cq = u.get("callback_query")
            if not cq:
                continue
            chat = str(((cq.get("message") or {}).get("chat") or {}).get("id"))
            if chat != self.chat_id or str(cq.get("from", {}).get("id")) != self.chat_id:
                continue                                    # quelqu'un d'autre : ignoré
            self._t("answerCallbackQuery", {"callback_query_id": cq["id"]})
            if ":" in cq.get("data", ""):
                action, valeur = cq["data"].split(":", 1)
                res.append((action, valeur))
        return res
