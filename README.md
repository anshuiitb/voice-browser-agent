# Voice browser agent

Speak a task and an AI model carries it out in a browser.

- `voice.py`: live speech-to-text on this computer (Whisper)
- `agent.py`: the LangGraph loop: look at the screen, act, repeat
- `browser.py`: clicks, typing and tabs, using Playwright and Edge
- `apps.py`: opens apps from the Start menu by name
- `local_model.py`: the default brain, Qwen3.5 4B running in Ollama on this computer
- `gemini.py`: the backup brain, Gemini

## Run

Needs Windows, [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com) and Microsoft Edge.
Download the model once, then start:

```powershell
ollama pull qwen3.5:4b
uv run python main.py
```

## Stay signed in

The agent has its own browser profile. Sign in once, by hand, in a normal window it can't see:

```powershell
uv run python main.py --login
```

That opens YouTube and chess.com. Add other addresses after `--login` if you like. Close the window when
you're done. Logins are kept in `.voice-browser-agent` in your user folder, not in this project; delete that
folder to sign out of everything. Put `BROWSER=chrome` in `.env` to use Chrome instead of Edge.

The agent can act as you on these sites, so only sign in where you're happy with that.

## Open apps

Say "open Spotify" or any other app in your Start menu. It only opens the app; it can't use what's inside yet.
It asks first if you didn't name the app, and never opens uninstallers or scripts.

## Switch to Gemini

Put these in a `.env` file. Remove the `BRAIN` line to go back to the local model.

```
BRAIN=gemini
GEMINI_API_KEY=your-key
```

With Gemini, screenshots and your task are sent to Google. With the local model they stay on this computer.

## Find out why it went wrong (testing only)

Nothing is recorded in normal use. To record every step, with the screenshot, the model's answer
and what the click really hit:

```powershell
uv run python main.py --record
```

Open `report.html` in the newest `logs/` folder. If the ring is on the wrong thing, the model chose
badly. If the ring is right but "Landed on" is wrong, it is our code or the page changed.
`uv run python compare.py` asks Qwen and Gemini about the same screenshots.
Recordings include whatever was on screen, so don't share them carelessly.

## Check a change helped (testing only)

`uv run python scorecard.py` runs 25 fixed tasks on the small pages in `test_pages/` and marks each one
by what really happened, not by what the model says. Run it before and after changing the prompt or model.

## Measure speed (testing only)

```powershell
uv run python main.py --time
uv run python latency.py
```

This saves how long each stage took, on this computer only. `--record` and the scorecard save it too.

To see the same timings in [LangSmith](https://smith.langchain.com), add these to `.env`:

```
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your-key
```

Only stage names, timings, token counts, action types and basic software details are sent.
What you said, screenshots, page text, answers and error details are not, unless you also set
`LANGSMITH_HIDE_INPUTS=false` and `LANGSMITH_HIDE_OUTPUTS=false`.

## How it decides

1. **Look:** a screenshot, the real names and states of the controls, and whether anything is moving.
2. **Think:** the model says what is true now and whether the task is finished, then picks one action.
3. **Check:** what the action hit, what that control says afterwards, and whether the screen changed.

## Safety

The agent asks before actions that look sensitive, such as signing in or buying, and stops at
"are you human?" checks. Neither is perfect, so watch it while it works.

Tests: `uv run pytest`
