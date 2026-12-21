# Voice browser agent

Speak a task and an AI model carries it out in a browser.

- `voice.py`: live speech-to-text on this computer (Whisper)
- `agent.py`: the LangGraph loop: look at the screen, act, repeat
- `browser.py`: clicks, typing and tabs, using Playwright and Edge
- `local_model.py`: the default brain, Qwen3.5 4B running in Ollama on this computer
- `gemini.py`: the backup brain, Gemini

## Run

Needs Windows, [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com) and Microsoft Edge.
Download the model once, then start:

```powershell
ollama pull qwen3.5:4b
uv run python main.py
```

## Switch to Gemini

Put these in a `.env` file. Remove the `BRAIN` line to go back to the local model.

```
BRAIN=gemini
GEMINI_API_KEY=your-key
```

With Gemini, screenshots and your task are sent to Google. With the local model they stay on this computer.

## Safety

The agent asks before actions that look sensitive, such as signing in or buying, and stops at
"are you human?" checks. Neither is perfect, so watch it while it works.

Tests: `uv run pytest`
