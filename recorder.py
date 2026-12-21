"""Records every step, so you can tell a model mistake from a code mistake.

Each task gets a folder in logs/ with a report.html. For each step it shows the
screenshot the model was given, a red ring where it aimed, and what was really there.
- Ring on the wrong thing: the model chose badly.
- Ring on the right thing, but "Landed on" is something else: our code, or the page changed.

Recordings stay on this computer. They include whatever was on screen and typed.
"""
import html
import io
import json
import re
import time
from pathlib import Path

from PIL import Image, ImageDraw


def draw_aim(png: bytes, x, y, colour="red") -> bytes:
    """x and y are on the model's 0-1000 grid."""
    picture = Image.open(io.BytesIO(png)).convert("RGB")
    px, py = x / 1000 * picture.width, y / 1000 * picture.height
    pen = ImageDraw.Draw(picture)
    pen.ellipse([px - 22, py - 22, px + 22, py + 22], outline=colour, width=5)
    pen.ellipse([px - 3, py - 3, px + 3, py + 3], fill=colour)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


class Recorder:
    def __init__(self, task: str, root="logs"):
        name = time.strftime("%Y-%m-%d_%H-%M-%S") + "_" + re.sub(r"\W+", "-", task)[:40].strip("-")
        self.folder = Path(root, name)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.task, self.count, self.rows = task, 0, []
        self._save()

    def step(self, view: dict, name: str, args: dict, landed_on: str, outcome: dict):
        self.count += 1
        seen = view["png"]
        plain = f"{self.count:02}.png"
        (self.folder / plain).write_bytes(seen)
        shown = plain
        if "x" in args and "y" in args:
            shown = f"{self.count:02}_aim.png"
            (self.folder / shown).write_bytes(draw_aim(seen, args["x"], args["y"]))
        with open(self.folder / "steps.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"task": self.task, "image": plain, "action": name, "args": args,
                                "landed_on": landed_on, "outcome": outcome,
                                "view": {"controls": view["controls"], "something_is_moving": view["moving"],
                                         "page_problem": view["problem"]}}) + "\n")
        say = lambda value: html.escape(str(value))  # noqa: E731
        self.rows.append(
            f"<h2>{self.count}. {say(name)}</h2><p><b>Model said:</b> {say(args.get('intent', ''))}<br>"
            f"<b>Exact answer:</b> <code>{say(json.dumps(args))}</code><br>"
            f"<b>Landed on:</b> {say(landed_on or 'not a click')}<br>"
            f"<b>Result:</b> {say(outcome.get('error', 'ok'))}"
            f"{say('; now it is ' + outcome['now_there']) if 'now_there' in outcome else ''}"
            f"{'; nothing visible changed' if outcome.get('screen_changed') is False else ''}</p><img src='{shown}'>")
        self._save()

    def finish(self, answer: str, final_screen: bytes):
        (self.folder / "final.png").write_bytes(final_screen)
        self.rows.append(f"<h2>Answer</h2><p>{html.escape(answer)}</p><p><b>Screen at the end:</b></p><img src='final.png'>")
        self._save()

    def _save(self):
        (self.folder / "report.html").write_text(
            "<!doctype html><meta charset=utf-8><title>Agent steps</title><style>"
            "body{font:16px system-ui;max-width:1000px;margin:2rem auto;padding:0 1rem}"
            "img{width:100%;border:1px solid #999}code{overflow-wrap:anywhere}</style>"
            f"<h1>{html.escape(self.task)}</h1>" + "".join(self.rows), encoding="utf-8")
