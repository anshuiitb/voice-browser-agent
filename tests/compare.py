"""For testing: ask Qwen and Gemini about the same recorded screenshots.

    uv run python tests/compare.py            (newest recording)
    uv run python tests/compare.py logs/...   (a particular one)

Saves NN_compare.png for each click: red ring = Qwen, blue ring = Gemini.
Each model sees only the task and that one screenshot, not the earlier steps.
"""
import base64
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent.parent))  # so it finds the agent's own files

from agent import TOOLS
from gemini import MODELS, Gemini, make_client
from local_model import LocalModel
from recorder import draw_aim


def first_action(reply):
    for step in reply.steps:
        if step.type == "function_call":
            return step.name, step.arguments
    text = " ".join(b.text for s in reply.steps if s.type == "model_output" for b in s.content)
    return "says", {"intent": text}


def compare(folder: Path, brains: dict):
    """brains: name -> (brain, ring colour)"""
    for number, line in enumerate((folder / "steps.jsonl").read_text(encoding="utf-8").splitlines(), 1):
        step = json.loads(line)
        png = (folder / step["image"]).read_bytes()
        question = [{"type": "text", "text": step["task"]},
                    {"type": "image", "data": base64.b64encode(png).decode(), "mime_type": "image/png"},
                    {"type": "text", "text": json.dumps({"url": "", **step["view"]})}]
        picture = png
        print(f"\nStep {number}")
        for name, (brain, colour) in brains.items():
            try:
                action, args = first_action(brain.ask(input=question, tools=TOOLS))
            except Exception as e:
                print(f"  {name}: failed: {str(e)[:150]}")
                continue
            print(f"  {name}: {action}: {args.get('intent') or args}")
            if "x" in args and "y" in args:
                picture = draw_aim(picture, args["x"], args["y"], colour)
        (folder / f"{number:02}_compare.png").write_bytes(picture)
    print(f"\nPictures saved in {folder}")


if __name__ == "__main__":
    load_dotenv()
    recordings = sorted(p.parent for p in Path("logs").glob("*/steps.jsonl"))
    if len(sys.argv) < 2 and not recordings:
        raise SystemExit("Nothing recorded yet. Run: uv run python main.py --record")
    chosen = Path(sys.argv[1]) if len(sys.argv) > 1 else recordings[-1]
    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("This needs GEMINI_API_KEY in .env")
    if input(f"Send the screenshots in {chosen} to Google's Gemini? [y/N] ").strip().lower() == "y":
        compare(chosen, {"Qwen": (LocalModel(), "red"),
                         "Gemini": (Gemini(make_client(os.environ["GEMINI_API_KEY"]), MODELS), "blue")})
