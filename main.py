import os

from dotenv import load_dotenv

from agent import build_agent, run_task
from browser import Browser
from gemini import MODELS, Gemini, make_client
from voice import Transcriber, listen


def confirm(explanation: str) -> bool:
    return input(f"\nGemini wants approval: {explanation}\nAllow? [y/N] ").strip().lower() == "y"


def main():
    load_dotenv()
    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("Add your key to a .env file first: GEMINI_API_KEY=...")
    # Set GEMINI_MODEL in .env to use only that model.
    models = [os.environ["GEMINI_MODEL"]] if os.getenv("GEMINI_MODEL") else MODELS
    gemini = Gemini(make_client(os.environ["GEMINI_API_KEY"]), models)
    print("Loading the speech model...")
    transcribe = Transcriber()
    print(f"Speech model: {transcribe.name}")
    screen = Browser()
    agent = build_agent(gemini, screen, confirm)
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
                print(run_task(agent, screen, task))
            except Exception as e:
                if "safety violations" in str(e):
                    print("Gemini's safety filter blocked this step, so the task stopped. "
                          "Check the browser: earlier steps may already be done.")
                else:
                    print(f"That failed: {e}")
    finally:
        screen.close()


if __name__ == "__main__":
    main()
