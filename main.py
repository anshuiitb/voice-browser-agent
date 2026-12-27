import os
import sys

from dotenv import load_dotenv

from agent import build_agent, run_task
from browser import Browser, open_login_window, profile_folder
from claude_model import ClaudeModel
from gemini import MODELS, Gemini, make_client
from local_model import LocalModel
from recorder import Recorder
from timing import save_timings, send_remaining, set_up_langsmith
from voice import Transcriber, listen


def confirm(explanation: str) -> bool:
    return input(f"\nThe agent wants approval: {explanation}\nAllow? [y/N] ").strip().lower() == "y"


def choose_brain(desktop):
    """BRAIN=local (default), claude or gemini, set in .env."""
    brain = os.getenv("BRAIN", "local").strip().lower()
    if brain == "local":
        return LocalModel(desktop=desktop)
    if brain == "claude":
        print("Claude is on: your tasks and pictures of "
              f"{'your screen' if desktop else 'the browser window'} are sent to Anthropic.")
        try:
            return ClaudeModel(desktop=desktop)
        except RuntimeError as e:
            raise SystemExit(str(e)) from None
    if brain != "gemini":
        raise SystemExit("BRAIN in .env must be local, claude or gemini")
    if desktop:  # it would send pictures of your whole screen to Google
        raise SystemExit("Gemini only works in the separate browser: uv run python main.py --browser")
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
    print("Your logins stay on this computer. To start: uv run python main.py --browser")


def main(record=False, timed=False, browser=False):
    """browser=True uses a separate browser window instead of your own screen and apps.

    For testing, so both are off by default: record saves every step, timed saves only timings."""
    load_dotenv()
    if set_up_langsmith():
        print("Sending timings to LangSmith")
    if record or timed:
        print(f"Saving timings: {save_timings()}")
    brain = choose_brain(desktop=not browser)
    print(f"Brain: {type(brain).__name__}")
    print("Loading the speech model...")
    transcribe = Transcriber()
    print(f"Speech model: {transcribe.name}")
    if browser:
        screen = Browser(profile=profile_folder())
    else:
        from desktop import Desktop
        screen = Desktop()
        print("I'll use your own apps with your mouse and keyboard. To stop me: press F9, "
              "or push the mouse into the top-left corner.")

    def ask_first(explanation):
        screen.hand_back()
        try:
            return confirm(explanation)
        finally:
            screen.take_over()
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
                screen.take_over()
                try:
                    answer = run_task(build_agent(brain, screen, ask_first, recorder), screen, task)
                    final = screen.screenshot() if recorder else b""
                finally:
                    screen.hand_back()
                print(answer)
                if recorder:
                    recorder.finish(answer, final)
                    print(f"Steps recorded: {recorder.folder / 'report.html'}")
            except Exception as e:
                if type(e).__name__ == "Stopped":  # F9 or the mouse corner
                    print("Stopped. Anything already done stays done.")
                elif "safety violations" in str(e):
                    print("Gemini's safety filter blocked this step, so the task stopped. "
                          "Check the browser: earlier steps may already be done.")
                else:
                    print(f"That failed: {e}")
    finally:
        screen.close()
        if isinstance(brain, ClaudeModel):
            brain.close()
        send_remaining()


if __name__ == "__main__":
    if "--login" in sys.argv[1:]:
        login([a for a in sys.argv[1:] if not a.startswith("--")])
    else:
        main(record="--record" in sys.argv[1:], timed="--time" in sys.argv[1:],
             browser="--browser" in sys.argv[1:])
