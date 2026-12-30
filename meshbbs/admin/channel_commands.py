"""ADMIN CHANNELS: choose which channels get alerts, and where the BBS listens."""
from core.channels import DM, OFF, ON
from core.permissions import Role
from core.user_manager import UserError

HELP = ("Use one of:\nADMIN CHANNEL 1 ALERTS ON\nADMIN CHANNEL 1 LISTEN ON, DM or OFF\n"
        "ADMIN CHANNEL WORD !name")


class ChannelCommands:
    def __init__(self, admin, channels):
        self._admin, self._channels = admin, channels

    def register(self):
        self._admin.add_action("CHANNELS", Role.ADMIN, self.run, "CHANNELS")
        self._admin.add_action("CHANNEL", Role.ADMIN, self.run, "")     # same, not listed

    def run(self, caller, words):
        channels = self._channels
        if not words:
            return "\n".join([*(channels.describe() or ["The radio isn't connected."]),
                              f"Word: {channels.word}", "ADMIN CHANNEL HELP shows how to change."])
        words = [words[0].upper(), *words[1:]]
        if words[0] == "WORD" and len(words) == 2:
            channels.set_word(words[1], caller.node)
            return f"On channels I now answer to {channels.word}, like {channels.word} MENU"
        if not (len(words) == 3 and words[0].isascii() and words[0].isdigit()
                and len(words[0]) == 1):
            raise UserError(HELP)
        number, field, value = int(words[0]), words[1].upper(), words[2].lower()
        if field == "ALERTS" and value in (ON, OFF):
            channels.change(number, "alerts", value == ON, caller.node)
            return f"Weather alerts are {value.upper()} for channel {number}."
        if field == "LISTEN" and value in (ON, DM, OFF):
            channels.change(number, "listen", value, caller.node)
            if value == OFF:
                return f"I no longer listen on channel {number}."
            where = "by direct message" if value == DM else "on the channel"
            text = f"Listening on channel {number} for {channels.word}. I answer {where}."
            if value == ON and not channels.on_radio()[number]["private"]:
                text += "\nThis channel is public: everyone in range sees the answers. " \
                        f"ADMIN CHANNEL {number} LISTEN DM is quieter."
            return text
        raise UserError(HELP)
