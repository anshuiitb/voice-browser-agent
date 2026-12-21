# Voice browser agent

Speak a task and an AI model carries it out in a browser.

- `voice.py`: live speech-to-text on this computer (Whisper)
- `agent.py`: the LangGraph loop: look at the screen, act, repeat
- `browser.py`: clicks, typing and tabs, using Playwright and Edge
- `gemini.py`: Gemini as the model that decides what to do

## Run

Needs Windows, [uv](https://docs.astral.sh/uv/) and Microsoft Edge.
Create a `.env` file containing `GEMINI_API_KEY=your-key`, then:

```powershell
uv run python main.py
```

Tests: `uv run pytest`
