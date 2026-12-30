"""Roles, lowest to highest. Each role can do everything the ones before it can."""
from enum import IntEnum


class Role(IntEnum):
    BLOCKED = 0         # never answered
    USER = 1            # everyone else, registered or not
    MODERATOR = 2       # can block and unblock ordinary users
    ADMIN = 3

    @property
    def label(self):
        return self.name.lower()


def parse_role(text):
    """A Role from user input, or None. Accepts MOD as a short form."""
    text = text.strip().upper()
    return Role.__members__.get({"MOD": "MODERATOR"}.get(text, text))
