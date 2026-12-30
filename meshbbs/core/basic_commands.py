"""HELP, MENU, STATUS and INFO."""
import time

from core.command_processor import Command
from core.version import VERSION


def format_duration(seconds):
    minutes = int(seconds) // 60
    days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m" if mins else "under 1m"


class BasicCommands:
    """`link` and `queue` supply the numbers for STATUS. Both are None in console mode."""

    def __init__(self, processor, bbs, users, link=None, queue=None, clock=time.monotonic):
        self._processor, self._bbs, self._users = processor, bbs, users
        self._link, self._queue = link, queue
        self._clock, self._started = clock, clock()

    def register(self):
        add = self._processor.register
        add(Command("HELP", "list commands", self.help, ("H", "?"),
                    "HELP <command> explains one command."))
        add(Command("MENU", "main menu", self.menu, ("M",),
                    "Reply with a letter or number to choose."))
        add(Command("STATUS", "BBS health", self.status, ("S",),
                    "Shows uptime, radio link and queue.", menu="[S]tatus"))
        add(Command("INFO", "about this BBS", self.info, ("I", "ABOUT"),
                    "Shows what this BBS is.", menu="[I]nfo"))
        # MORE itself is handled in message_handler, which owns the held pages.
        add(Command("MORE", "next page", lambda r: "Nothing more to show.", (),
                    "Continues a long reply."))

    def help(self, request):
        if request.args:
            command = self._processor.find(request.args.split()[0], request.caller)
            if command is None:
                return "No such command.\n\nType HELP to see available commands."
            text = f"{command.name}: {command.summary}\n{command.detail}".strip()
            if command.aliases:
                text += f"\nAlso: {', '.join(command.aliases)}"
            return text
        names = ", ".join(c.name for c in self._processor.commands(request.caller))
        return f"{names}\n\nHELP <command> explains one. MENU is the easy way in."

    def menu(self, request):
        caller = request.caller
        lines = [f"{i} {c.menu}" for i, c in enumerate(self._processor.menu(caller), 1)]
        who = f"Hi {caller.user.name}." if caller.user else "New? REGISTER <name>"
        if caller.public:
            who = "More by direct message."
        return "\n".join([self._bbs["name"], *lines, who, "Send a letter, number or HELP."])

    def info(self, request):
        return (f"{self._bbs['name']}\n{self._bbs['description']}\n"
                f"MeshBBS v{VERSION}. Send me direct messages. Type HELP to start.")

    def status(self, request):
        lines = [f"{self._bbs['name']} v{VERSION}",
                 f"Up: {format_duration(self._clock() - self._started)}"]
        if self._link:
            s = self._link.status()
            state = f"up {format_duration(s['connected_for'])}" if s["connected"] else "down"
            lines += [f"Radio: {state}, {s['reconnects']} reconnects",
                      f"Nodes known: {s['nodes']}"]
        lines.append(f"Users: {self._users.count()}")
        if self._queue:
            s = self._queue.status()
            lines += [f"Replies waiting: {s['waiting']}",
                      f"Packets: {s['sent']} sent, {s['confirmed']} confirmed"]
        return "\n".join(lines)
