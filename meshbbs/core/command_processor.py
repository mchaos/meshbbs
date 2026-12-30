"""Matches a user's text to a command and runs it.

Later phases add features by calling register(); this file should not need to change.
"""
import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from core.permissions import Role
from core.user_manager import Caller, UserError

log = logging.getLogger("meshbbs.commands")

DM_ONLY = "Please send me that as a direct message."
UNKNOWN = "Unknown command.\n\nType HELP to see available commands."


@dataclass(frozen=True)
class Request:
    """One command from one user."""
    caller: Caller
    args: str = ""      # text after the command word, exactly as typed
    # offer("WEATHER ") makes a bare number sent next mean WEATHER <number>
    offer: Callable[[str], None] = lambda prefix: None


@dataclass(frozen=True)
class Command:
    name: str
    summary: str                            # one short line, used by HELP
    handler: Callable[[Request], object]    # returns text, or a function that returns text and
                                            # may take a while (see core/lookups.py)
    aliases: Tuple[str, ...] = ()
    detail: str = ""                        # extra text for HELP <command>
    menu: Optional[str] = None              # MENU label such as "[S]tatus"; None: not shown
    min_role: Role = Role.USER              # hidden from anyone below this role
    private: bool = False                   # only by direct message, never on a channel


@dataclass(frozen=True)
class Result:
    text: str
    command: Optional[str]                  # None when nothing matched
    later: Optional[Callable[[], str]] = None       # set instead of text for slow commands


class CommandProcessor:
    def __init__(self, choice_seconds=900, clock=time.monotonic):
        self._choice_seconds, self._clock = choice_seconds, clock
        self._choices = {}                  # conversation: (expiry time, prefix), see Request.offer
        self._commands = {}
        self._words = {}

    def register(self, command):
        for word in (command.name, *command.aliases):
            if word.upper() in self._words:
                raise ValueError(f"Command word {word} is already in use")
            self._words[word.upper()] = command
        self._commands[command.name] = command

    @staticmethod
    def _may_use(caller, command):
        return caller.role >= command.min_role and not (caller.public and command.private)

    def commands(self, caller):
        return [c for c in self._commands.values() if self._may_use(caller, c)]

    def menu(self, caller):
        return [c for c in self.commands(caller) if c.menu]

    def find(self, word, caller):
        """Look up a command by name, alias, or menu number."""
        word = word.upper().lstrip("/!")
        if word.isascii() and word.isdigit():
            items = self.menu(caller)
            # The length check keeps a huge number from being converted at all.
            index = int(word) if len(word) <= 3 else 0
            return items[index - 1] if 1 <= index <= len(items) else None
        command = self._words.get(word)
        return command if command and self._may_use(caller, command) else None

    def run(self, caller, text, conversation=None):
        """`conversation` keeps lists on a channel apart from those in direct messages."""
        conversation = caller.node if conversation is None else conversation
        text = self._apply_choice(conversation, text.strip())
        word, _, args = text.partition(" ")
        command = self.find(word, caller)
        if command is None:
            hidden = self._words.get(word.upper().lstrip("/!"))
            if caller.public and hidden and hidden.private:
                return Result(DM_ONLY, hidden.name)
            return Result(UNKNOWN, None)
        try:
            reply = command.handler(Request(caller, args.strip(),
                                            lambda prefix: self._offer(conversation, prefix)))
        except Exception as e:
            reply = self._explain(command, e)
        if not callable(reply):
            return Result(reply, command.name)

        def later():
            try:
                return reply()
            except Exception as e:
                return self._explain(command, e)
        return Result("", command.name, later)

    @staticmethod
    def _explain(command, error):
        if isinstance(error, UserError):
            return str(error)
        log.error("Command %s failed", command.name, exc_info=error)
        return "Sorry, that command failed. The error was logged."

    # --- answering a list with just a number ------------------------------------------------

    def _offer(self, conversation, prefix):
        now = self._clock()
        self._choices = {n: c for n, c in self._choices.items() if c[0] > now}
        self._choices[conversation] = (now + self._choice_seconds, prefix)

    def _apply_choice(self, conversation, text):
        """'2' after a list becomes the command that opens item 2. Any other message ends the
        list, so that numbers mean the main menu again."""
        expires, prefix = self._choices.get(conversation, (0, ""))
        if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3})?", text):
            self._choices.pop(conversation, None)
            return text
        if expires <= self._clock():
            return text
        if "." in text:                     # already complete, such as 6.1 in a park list
            prefix = prefix.rpartition(" ")[0] + " "
        return prefix + text
