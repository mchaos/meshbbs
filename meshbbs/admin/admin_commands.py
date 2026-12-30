"""ADMIN: account management, and commands added by other services, for moderators and administrators, by direct message."""
import re

from core.command_processor import Command
from core.permissions import Role, parse_role
from core.user_manager import UserError


class AdminCommands:
    def __init__(self, processor, users):
        self._processor, self._users = processor, users
        # word: (lowest role, handler, usage)
        self._actions = {
            "BLOCK": (Role.MODERATOR, self._block, "BLOCK <name or !id>"),
            "UNBLOCK": (Role.MODERATOR, self._unblock, "UNBLOCK <name or !id>"),
            "USERS": (Role.ADMIN, self._list, "USERS"),
            "ROLE": (Role.ADMIN, self._role, "ROLE <name> USER, MOD or ADMIN"),
            "RENAME": (Role.ADMIN, self._rename, "RENAME <name> <new>"),
            "RESETKEY": (Role.ADMIN, self._reset_key, "RESETKEY <name>"),
            "REMOVE": (Role.ADMIN, self._remove, "REMOVE <name>"),
        }

    def add_action(self, word, lowest_role, handler, usage):
        """Lets other parts of the BBS add ADMIN commands. handler(caller, words) -> text."""
        self._actions[word] = (lowest_role, handler, usage)

    def register(self):
        self._processor.register(Command(
            "ADMIN", "run the BBS", self.run, (), "Send ADMIN alone for the list.",
            min_role=Role.MODERATOR, private=True))

    def run(self, request):
        word, _, rest = request.args.partition(" ")
        role = request.caller.role
        action = self._actions.get(word.upper())
        if action is None or role < action[0]:
            return "\n".join(["ADMIN +", *(a[2] for a in self._actions.values()
                                           if role >= a[0] and a[2])])
        return action[1](request.caller, rest.split())

    # --- finding who the command is about --------------------------------------------

    def _node(self, words, usage):
        """(node, label, user or None) from a name or a !node ID."""
        if len(words) != 1:
            raise UserError(f"Use: ADMIN {usage}")
        if re.fullmatch(r"![0-9a-fA-F]{8}", words[0]):
            node = int(words[0][1:], 16)
            user = self._users.get(node)
            return node, user.name if user else words[0], user
        user = self._user(words[0])
        return user.node, user.name, user

    def _user(self, name):
        user = self._users.by_name(name)
        if user is None:
            raise UserError(f"There's no user called {name[:20]}.")
        return user

    @staticmethod
    def _not_self(caller, node):
        if node == caller.node:
            raise UserError("You can't do that to your own account.")

    # --- actions --------------------------------------------------------------------

    def _block(self, caller, words):
        node, label, _ = self._node(words, "BLOCK <name or !id>")
        self._not_self(caller, node)
        if self._users.role_of(node) >= Role.MODERATOR:
            raise UserError(f"{label} is staff. An admin must change their role first.")
        self._users.set_role(node, Role.BLOCKED, caller.node)
        return f"{label} is blocked. The BBS will ignore them."

    def _unblock(self, caller, words):
        node, label, _ = self._node(words, "UNBLOCK <name or !id>")
        if self._users.role_of(node) != Role.BLOCKED:
            return f"{label} isn't blocked."
        self._users.set_role(node, Role.USER, caller.node)
        return f"{label} is unblocked."

    def _list(self, caller, words):
        lines = []
        for u in self._users.everyone():
            role = self._users.role_of(u.node)
            lines.append(f"{u.name} !{u.node:08x}" + ("" if role == Role.USER
                                                       else f" {role.label}"))
        return "\n".join(lines) or "Nobody has registered yet."

    def _role(self, caller, words):
        role = parse_role(words[1]) if len(words) == 2 else None
        if role is None or role == Role.BLOCKED:
            raise UserError("Use: ADMIN ROLE <name> USER, MOD or ADMIN")
        user = self._user(words[0])
        self._not_self(caller, user.node)
        self._users.set_role(user.node, role, caller.node)
        return f"{user.name} is now {role.label}."

    def _rename(self, caller, words):
        if len(words) != 2:
            raise UserError("Use: ADMIN RENAME <name> <new>")
        user = self._user(words[0])
        self._users.rename(user, words[1], caller.node)
        return f"{user.name} is now called {words[1]}."

    def _reset_key(self, caller, words):
        _, label, user = self._node(words, "RESETKEY <name>")
        if user is None:
            raise UserError(f"{label} has no account.")
        self._not_self(caller, user.node)
        self._users.reset_key(user, caller.node)
        return f"Done. {label}'s next message sets their new key."

    def _remove(self, caller, words):
        _, label, user = self._node(words, "REMOVE <name>")
        if user is None:
            raise UserError(f"{label} has no account.")
        self._not_self(caller, user.node)
        self._users.remove(user, caller.node)
        return f"{label}'s account was removed."
