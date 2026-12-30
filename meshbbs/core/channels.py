"""Which of the radio's channels get weather alerts, and on which the BBS answers.

Each choice is saved with the channel's name. If the channels on the radio are later moved or
replaced, the BBS stops using that number instead of talking on the wrong channel.
"""
import logging
import re

from core.user_manager import UserError

log = logging.getLogger("meshbbs.channels")

OFF, ON, DM = "off", "on", "dm"         # listening: no, answer on the channel, answer privately
WORD_RULE = re.compile(r"[!/.#$&*][A-Za-z0-9_-]{1,11}")


class Channels:
    def __init__(self, settings, first_alert_channel=0, word="!bbs", on_radio=lambda: None):
        """`on_radio()` gives {number: {'name', 'private'}}, or None while disconnected."""
        self._settings, self._first, self._word = settings, first_alert_channel, word
        self.on_radio = on_radio

    def _saved(self):
        saved = self._settings.get("channels")
        if saved is None:
            return {self._first: {"name": None, "alerts": True, "listen": OFF}}
        return {int(number): choice for number, choice in saved.items()}

    def _usable(self, number, choice):
        """False when the radio no longer has this channel under this number."""
        radio = self.on_radio()
        if radio is None:
            return True                                 # unknown until it reconnects
        return number in radio and choice["name"] in (None, radio[number]["name"])

    def usable(self, number):
        choice = self._saved().get(number)
        return choice is not None and self._usable(number, choice)

    def alert_channels(self):
        return [n for n, c in sorted(self._saved().items())
                if c["alerts"] and self._usable(n, c)]

    def listening(self, number):
        choice = self._saved().get(number)
        return choice["listen"] if choice and self._usable(number, choice) else OFF

    def change(self, number, field, value, actor):
        """`field` is 'alerts' or 'listen'."""
        radio = self.on_radio()
        if radio is None:
            raise UserError("The radio isn't connected, so I can't see its channels.")
        if number not in radio:
            raise UserError(f"The radio has no channel {number}. Send ADMIN CHANNELS.")
        saved = self._saved()
        choice = saved.get(number)
        if choice is None or not self._usable(number, choice):
            choice = {"alerts": False, "listen": OFF}
        saved[number] = {**choice, "name": radio[number]["name"], field: value}
        shown = {True: "on", False: "off"}.get(value, value)
        self._settings.set("channels", {str(n): c for n, c in saved.items()}, actor,
                           f"set {field} {shown} for channel {number}")

    def describe(self):
        """One line for each channel on the radio, and for choices that no longer match."""
        radio, saved, lines = self.on_radio() or {}, self._saved(), []
        for number in sorted(set(radio) | set(saved)):
            choice = saved.get(number, {"alerts": False, "listen": OFF, "name": None})
            if number not in radio or not self._usable(number, choice):
                if choice["alerts"] or choice["listen"] != OFF:
                    lines.append(f"{number} CHANGED on the radio, not in use")
                    continue
            if number not in radio:
                continue
            uses = [w for w in ("alerts" if choice["alerts"] else "",
                                {ON: "listening", DM: "listening, DM"}.get(choice["listen"], ""))
                    if w]
            name = radio[number]["name"] or "(main)"
            kind = "" if radio[number]["private"] else " public"
            lines.append(f"{number} {name}{kind}: {' + '.join(uses) or 'not used'}")
        return lines

    # --- the word that calls the BBS on a channel ---------------------------------------------

    @property
    def word(self):
        return self._settings.get("channels.word") or self._word

    def set_word(self, word, actor):
        if not WORD_RULE.fullmatch(word):
            raise UserError("Use 2-12 characters starting with a symbol, like !htux.")
        self._settings.set("channels.word", word.lower(), actor, f"set the channel word to {word}")

    def command_in(self, text):
        """The command after the BBS's word, or None if the message isn't for the BBS."""
        first, _, rest = text.strip().partition(" ")
        if first.lower() != self.word.lower():
            return None
        return rest.strip() or "MENU"
