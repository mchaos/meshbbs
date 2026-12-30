"""REGISTER, PROFILE and USERS."""
import time

from core.basic_commands import format_duration
from core.command_processor import Command
from core.permissions import Role
from core.user_manager import NAME_RULE


class UserCommands:
    def __init__(self, processor, users, clock=time.time):
        self._processor, self._users, self._clock = processor, users, clock

    def register(self):
        add = self._processor.register
        add(Command("REGISTER", "create your account", self.sign_up, ("REG", "JOIN"),
                    f"REGISTER <name>\nName: {NAME_RULE}.", private=True))
        add(Command("PROFILE", "your account", self.profile, ("P",),
                    "PROFILE <name> shows someone else.\nPROFILE ABOUT <text> describes you.",
                    menu="[P]rofile", private=True))
        add(Command("USERS", "who is registered", self.list_users, ("U",),
                    "Most recently active first.", menu="[U]sers", private=True))

    def sign_up(self, request):
        name = request.args.strip("<> ")
        if not name:
            if request.caller.user:
                return f"You're already registered as {request.caller.user.name}."
            return f"Pick a name and send:\nREGISTER <name>\n\nUse {NAME_RULE}."
        self._users.register(request.caller, name)
        return (f"Welcome, {name}! Your account is tied to this radio, so there's no "
                "password.\nTry PROFILE ABOUT <text> or MENU.")

    def profile(self, request):
        word, _, rest = request.args.partition(" ")
        if word and word.upper() != "ABOUT":
            user = self._users.by_name(word)
            if user is None:
                return f"There's no user called {word[:20]}. Try USERS."
            return self._describe(user)
        me = request.caller.user
        if me is None:
            return request.caller.problem or "Please register first: REGISTER <name>"
        if word:
            self._users.set_about(me, rest.strip())
            return "Your profile was updated." if rest.strip() else "Your text was removed."
        return self._describe(self._users.get(me.node), own=True)

    def _describe(self, user, own=False):
        role = self._users.role_of(user.node)
        title = user.name + (f" ({role.label})" if role != Role.USER else "")
        lines = [title, f"Node !{user.node:08x}",
                 f"Joined {time.strftime('%Y-%m-%d', time.localtime(user.registered_at))}"]
        if own:
            lines.append(f"Commands sent: {user.message_count}")
        else:
            idle = max(0, self._clock() - user.last_active)
            lines.append(f"Last here: {format_duration(idle)} ago")
        if user.about:
            lines.append(user.about)
        return "\n".join(lines)

    def list_users(self, request):
        names = [u.name for u in self._users.everyone()]
        if not names:
            return "Nobody has registered yet. Be the first: REGISTER <name>"
        return f"{len(names)} registered:\n{', '.join(names)}"
