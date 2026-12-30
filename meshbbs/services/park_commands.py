"""PARKS, PARKNEWS and PARKSEARCH, plus ADMIN PARKNOTE and ADMIN PARKCLEAR."""
import re
import time

from core.command_processor import Command
from core.permissions import Role
from core.user_manager import UserError
from services.parks import REGIONAL, STAFF

YEAR = 365 * 86400
MAX_NOTE = 180
MAX_TITLE = 48               # in lists; the full title shows when a notice is opened


def day(timestamp):
    if timestamp is None:
        return "No date"
    return time.strftime("%b %d %Y", time.localtime(timestamp)).replace(" 0", " ")


def brief(title):
    if len(title) <= MAX_TITLE:
        return title
    return title[:MAX_TITLE].rsplit(" ", 1)[0].rstrip(" -:,") + "..."


class ParkCommands:
    def __init__(self, processor, admin, parks, clock=time.time):
        self._processor, self._admin, self._parks = processor, admin, parks
        self._clock = clock

    def register(self):
        add = self._processor.register
        add(Command("PARKS", "park notices", self.parks, ("K", "PARK"),
                    "PARKS 6 opens park 6. PARKS 6.1 reads its first notice.", menu="Par[K]s"))
        add(Command("PARKNEWS", "newest park notices", self.news, ("PN",),
                    "PARKNEWS <park> shows one park."))
        add(Command("PARKSEARCH", "search park notices", self.search, ("PS",),
                    "For example PARKSEARCH CLOSURES."))
        self._admin.add_action("PARKNOTE", Role.MODERATOR, self.add_note, "PARKNOTE <no.> <text>")
        self._admin.add_action("PARKCLEAR", Role.MODERATOR, self.clear_notes, "PARKCLEAR <no.>")

    # --- finding things --------------------------------------------------------------------

    def _find(self, text):
        """(park_id, park or None) from a number or part of a name."""
        parks = self._parks.parks()
        if text.isascii() and text.isdigit():
            number = int(text) if len(text) < 4 else -1
            if number == 0:
                return REGIONAL, None
            for p in parks:
                if p["position"] == number:
                    return p["id"], p
        else:
            wanted = text.lower()
            if wanted == "regional":
                return REGIONAL, None
            found = [p for p in parks if wanted in f"{p['name']} {p['short']}".lower()]
            if len(found) == 1:
                return found[0]["id"], found[0]
            if found:
                raise UserError("Which one? " + ", ".join(
                    f"{p['position']} {p['short']}" for p in found))
        raise UserError("No such park. Send PARKS for the list.")

    # --- users -------------------------------------------------------------------------------

    def parks(self, request):
        text = request.args
        if not text:
            lines = ["Parks (notices):"]
            for p in self._parks.parks():
                lines.append(f"{p['position']} {p['short']} ({len(self._parks.notices(p['id']))})")
            lines.append(f"0 Regional ({len(self._parks.notices(REGIONAL))})")
            request.offer("PARKS ")
            return "\n".join([*lines, "Send a number to open one."])
        one = re.fullmatch(r"(\d{1,3})[. ](\d{1,3})", text)
        if one:
            park_id, park = self._find(one[1])
            notices = self._parks.notices(park_id)
            if not 1 <= int(one[2]) <= len(notices):
                return f"No such notice. Send PARKS {one[1]} for the list."
            request.offer(f"PARKS {one[1]}.")
            return self._read(notices[int(one[2]) - 1], park)
        return self._open(request, *self._find(text))

    def _open(self, request, park_id, park):
        number = park["position"] if park else 0
        request.offer(f"PARKS {number}.")
        title = ", ".join(x for x in (park["name"], park["state"]) if x) if park \
            else "Regional trail news"
        lines = [title, park["phone"] if park else ""]
        notices = self._parks.notices(park_id)
        lines += [f"{number}.{i} {day(n['posted_at'])}: {brief(n['title'])}"
                  for i, n in enumerate(notices, 1)]
        if notices:
            lines.append("Send 1 to read the first." if len(notices) > 1 else "Send 1 to read it.")
        lines.append(self._freshness(park, bool(notices)))
        return "\n".join(line for line in lines if line)

    def _freshness(self, park, any_notices):
        """Never lets an empty or old list look like 'everything is open'."""
        checked = self._parks.checked(park)
        if park is not None and not park["page"]:
            start = "" if any_notices else "Nothing posted here. "
            return start + "I can't read this park's official notices, so call to be sure."
        if checked is None:
            return "Not loaded yet, so closures may be missing."
        when = time.strftime("%b %d %I:%M %p", time.localtime(checked)).replace(" 0", " ")
        if self._parks.is_late(checked):
            return f"CAUTION: last checked {when}. Newer notices may exist."
        return f"Checked {when}" if any_notices else f"No notices. Checked {when}"

    def _read(self, n, park):
        lines = [park["short"] if park else "Regional", n["title"]]
        source = "" if n["source"] == STAFF else f", {n['source']}"
        lines.append(f"Posted {day(n['posted_at'])}{source}" if n["posted_at"] is not None
                     else f"No date given{source}")
        if n["posted_at"] is not None and self._clock() - n["posted_at"] > YEAR:
            lines.append("Over a year old, so it may be out of date.")
        return "\n".join([*lines, n["body"]]).strip()

    def news(self, request):
        if request.args:
            return self._open(request, *self._find(request.args))
        request.offer("PARKS ")
        return self._list(self._parks.notices(), "Newest park notices:", 5) \
            or "No park notices are loaded yet."

    def search(self, request):
        if not request.args:
            return "Send PARKSEARCH and a word, such as PARKSEARCH CLOSURES."
        found = self._parks.search(request.args)
        request.offer("PARKS ")
        return self._list(found, f"{request.args[:20]}:", 8) or \
            "No notices match. That doesn't prove a park is open."

    def _list(self, notices, title, limit):
        """One line per notice, with the number that opens it."""
        parks, places, seen, lines = {p["id"]: p for p in self._parks.parks()}, {}, set(), []
        for n in notices:
            if (n["source"], n["source_id"]) in seen:       # one item can be about two parks
                continue
            seen.add((n["source"], n["source_id"]))
            park = parks.get(n["park_id"])
            if n["park_id"] not in places:
                places[n["park_id"]] = [x["id"] for x in self._parks.notices(n["park_id"])]
            number = f"{park['position'] if park else 0}.{places[n['park_id']].index(n['id']) + 1}"
            name = f"{park['short']}: " if park else ""
            lines.append(f"{number} {day(n['posted_at'])} {name}{brief(n['title'])}")
        if not lines:
            return ""
        more = [f"and {len(lines) - limit} more"] if len(lines) > limit else []
        return "\n".join([title, *lines[:limit], *more, "Send its number to read one, "
                          f"like {lines[0].split()[0]}"])

    # --- staff ------------------------------------------------------------------------------

    def add_note(self, caller, words):
        if len(words) < 2:
            raise UserError("Use: ADMIN PARKNOTE <park number> <text>")
        park_id, park = self._find(words[0])
        text = " ".join(words[1:])
        if len(text) > MAX_NOTE:
            raise UserError(f"Too long. The limit is {MAX_NOTE} characters.")
        self._parks.add_note(park_id, caller.user.name, text)
        return f"Added to {park['short'] if park else 'Regional'}."

    def clear_notes(self, caller, words):
        if len(words) != 1:
            raise UserError("Use: ADMIN PARKCLEAR <park number>")
        park_id, park = self._find(words[0])
        count = self._parks.clear_notes(park_id)
        name = park["short"] if park else "Regional"
        return f"Removed {count} staff note{'' if count == 1 else 's'} from {name}."
