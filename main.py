import os
import sys

from dotenv import load_dotenv

from agent import build_agent, run_task
from browser import Browser, open_login_window, profile_folder
from gemini import MODELS, Gemini, make_client
from local_model import LocalModel
from recorder import Recorder
from timing import save_timings, send_remaining, set_up_langsmith
from voice import Transcriber, listen


def confirm(explanation: str) -> bool:
    return input(f"\nThe agent wants approval: {explanation}\nAllow? [y/N] ").strip().lower() == "y"


def choose_brain():
    """BRAIN=local (default) or BRAIN=gemini, set in .env."""
    brain = os.getenv("BRAIN", "local").strip().lower()
    if brain == "local":
        return LocalModel()
    if brain != "gemini":
        raise SystemExit("BRAIN in .env must be local or gemini")
    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("Add your key to a .env file first: GEMINI_API_KEY=...")
    # Set GEMINI_MODEL in .env to use only that model.
    models = [os.environ["GEMINI_MODEL"]] if os.getenv("GEMINI_MODEL") else MODELS
    return Gemini(make_client(os.environ["GEMINI_API_KEY"]), models)


def login(sites):
    """Sign in once by hand. The agent isn't running, so it never sees your passwords."""
    load_dotenv()
    open_login_window(*(sites or ["https://www.youtube.com", "https://www.chess.com/login"]))
    print("Sign in to the sites you want the agent to use, then close that browser window.")
    print("Your logins stay on this computer. To start: uv run python main.py")


def main(record=False, timed=False):
    """For testing, so both are off by default: record saves every step, timed saves only timings."""
    load_dotenv()
    if set_up_langsmith():
        print("Sending timings to LangSmith")
    if record or timed:
        print(f"Saving timings: {save_timings()}")
    brain = choose_brain()
    print(f"Brain: {type(brain).__name__}")
    print("Loading the speech model...")
    transcribe = Transcriber()
    print(f"Speech model: {transcribe.name}")
    screen = Browser(profile=profile_folder())
    try:
        while True:
            typed = input("\nPress Enter to speak, or type a task (q to quit): ").strip()
            if typed.lower() == "q":
                break
            try:
                task = typed or listen(transcribe)
                if not task:
                    print("I didn't catch that.")
                    continue
                if not typed and input("Run it? [Y/n] ").strip().lower() == "n":
                    continue
                recorder = Recorder(task) if record else None
                answer = run_task(build_agent(brain, screen, confirm, recorder), screen, task)
                print(answer)
                if recorder:
                    recorder.finish(answer, screen.screenshot())
                    print(f"Steps recorded: {recorder.folder / 'report.html'}")
            except Exception as e:
                if "safety violations" in str(e):
                    print("Gemini's safety filter blocked this step, so the task stopped. "
                          "Check the browser: earlier steps may already be done.")
                else:
                    print(f"That failed: {e}")
    finally:
        screen.close()
        send_remaining()


if __name__ == "__main__":
    if "--login" in sys.argv[1:]:
        login([a for a in sys.argv[1:] if not a.startswith("--")])
    else:
        main(record="--record" in sys.argv[1:], timed="--time" in sys.argv[1:])
