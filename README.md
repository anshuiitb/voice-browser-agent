# Jadoo

*Jadoo (जादू) is Hindi for "magic".*

Talk to your Windows computer, and an AI does the task with the real mouse and keyboard, in the apps you already use.

> "Open Chrome, use my work profile and then open YouTube."
> "Make a robot in Blender."
> "Open Notepad, write a short shopping list and save it on the desktop."

It looks at the screen, decides what to do, does it, and looks again, until the task is finished.

- **Hands-free:** press F8 once and keep talking. You can add to a task or correct it while it works.
- **Any app:** it clicks, drags, types and uses shortcuts like a person, so apps need no special support.
- **Your choice of AI:** a free model on your own computer (Qwen3.5 4B), or Claude for harder tasks.
- **Learns from its mistakes:** with Claude, it keeps short notes on how each app works and reads them next time.
- **Asks first:** always before paying, and before sending, deleting or installing if you didn't tell it to.

> [!WARNING]
> This controls your real mouse and keyboard, in apps where you're signed in. It can make mistakes, and its safety checks can miss
> things. Watch it while it works, and **press F9 to stop it**. If you switch on Claude, pictures of your screen are sent to Anthropic.
> Read [Safety](#safety) first.

## How it works

```mermaid
flowchart TD
    A["You speak"] --> B["Speech to text<br/>Whisper, on your computer"]
    B --> C{"Simple command?"}
    C -->|"Yes, such as scroll down"| D["Do it at once"]
    C -->|No| E["Look<br/>screenshot and names of the controls"]
    E --> F["Think<br/>local model or Claude picks the next action"]
    F -->|Finished| G["Tell you the result"]
    F -->|Next action| H{"Risky?"}
    H -->|No| J["Act<br/>real mouse and keyboard"]
    H -->|"Yes, such as paying"| I["Ask you first"]
    I -->|You allow it| J
    J --> E
```

The loop is built with [LangGraph](https://github.com/langchain-ai/langgraph). Each time round:

1. **Look:** a screenshot, the real names and states of the controls, and whether anything is moving.
2. **Think:** the model says what is true now and whether the task is finished, then picks what to do next.
3. **Check:** what the action hit, what that control says afterwards, and whether the screen changed.

If it does the same thing again and nothing changes, it stops instead of going round in circles. With Claude, it tries another way first.

## Get started

You need Windows, [uv](https://docs.astral.sh/uv/), [Git](https://git-scm.com), [Ollama](https://ollama.com) and Microsoft Edge.
I've only tested it on one laptop: Windows 11 with an RTX 4050 graphics card (6 GB). Without an NVIDIA card, it uses a smaller
speech model, and everything will be slower.

```powershell
git clone https://github.com/anshuiitb/jadoo.git
cd jadoo
ollama pull qwen3.5:4b
uv run python main.py
```

The first start downloads the speech model. After that, you can double-click `Start voice agent.cmd` instead, which needs no terminal.

The local model is fine for simple tasks. For long ones, such as building something in Blender, [switch to Claude](#switch-to-claude).

## Using it

A small window sits in the bottom right corner, on top of everything. Press **F8** once and just talk. It keeps
listening, and starts whenever you pause. Press F8 again to stop listening, and to stop what it's doing.

- **While it works, keep talking.** "And mute it" adds a step, and "no, the other one" corrects it.
- **Say "stop"** to stop the task but keep listening.
- **Say several things at once,** such as "open Chrome, use my work profile and then open YouTube".
- **Simple commands are instant.** Scrolling, going back, volume, and opening an app or a well-known site don't ask the
  model at all (`quick.py`). Anything less clear still does.
- **Refer back,** such as "and search for cats there". With Claude, it remembers your last 6 tasks and how they ended,
  until you close the window or say nothing for 15 minutes. This is never saved to a file.
- **If your speakers are playing,** start with "computer", as in "computer, skip the ad". Otherwise a video could
  give it orders. With headphones there's no need.
- You can also click the box and type.

It hears anyone near the microphone while it's on, so turn it off when you're talking to someone else.
Drag the window by its top edge, and close it with the ✕. The agent can't see it in its pictures, and clicks go
through it while the agent works.
To use the terminal instead, run `uv run python main.py --terminal`.

No browser opens at the start. Say what you want, such as "open Chrome", "open YouTube" or "open Spotify".
Your own Edge, Chrome and apps are used, with your own logins. It works on whichever window is in front, and leaves
your windows where they are. (With `--terminal`, the terminal is minimised while it works.)

**To stop it:** press F9, or push the mouse into the top-left corner. It stops before its next action.
Leave the mouse and keyboard alone while it works. It uses the main screen only.

It opens apps by their Start menu names, and never opens uninstallers or scripts.

With Claude as the brain, it has the whole mouse and keyboard: left, right and middle clicks, double-clicks, press and
hold, dragging (files, sliders, chess pieces, selecting, drawing), scrolling every way, holding keys down and
shortcuts. The local model only clicks, types, scrolls and presses keys, as more choices confuse it.
It acts on one screenshot at a time, so fast games are beyond it.

**Big jobs:** say "make a robot in Blender" or "draw a house in Paint". Claude notices that it's a big job, thinks longer, plans the
parts, works by hand with the mouse, menus and shortcuts, and checks its own result before it says it's done. This takes a few minutes and uses more of
your plan. If something doesn't work, it tries another way, up to three times, before it stops. In Blender you can also say
"with a script", which is much faster. `blender.py` refuses scripts that touch files, the internet or settings.

**It learns:** after a task that took some trying, Claude writes down what worked and what didn't in that app or website, and reads it next
time. If you stop or correct it, it learns from that too. The notes are in `notes/`, one short list for each app, only on this computer. Read them,
change them, or delete them to start again. They are only hints: they can't switch off the questions below. This works with Claude,
not with the local model or Gemini.

## The separate browser

`uv run python main.py --browser` keeps the agent inside its own browser window, away from your apps.
To sign in there, run `uv run python main.py --login` once and sign in by hand. Those logins are kept in
`.voice-browser-agent` in your user folder; delete that folder to forget them. Put `BROWSER=chrome` in
`.env` to use Chrome there instead of Edge.

## More accurate hearing

Speech is turned into text on this computer. It can mishear names, such as songs and people. Google's speech model
does better. To use it, put this in `.env`:

```
SPEECH=gemini
GEMINI_API_KEY=your-key
```

**Recordings of everything it hears you say while listening is on are then sent to Google.** With a free key, Google may use them to improve its products
and people may review them. With a paid key it doesn't. If Google is busy or offline, the local model's text is used.

## Speaking another language

Speech is heard as English, as guessing the language on every short piece of audio sometimes guessed wrong.
To speak another language, put `SPEECH_LANGUAGE=hi` (or another language code) in `.env`, or `auto` to guess.

## Switch to Claude

Needs [Claude Code](https://claude.com/claude-code), signed in to your Claude plan. Put this in `.env`, and
remove it to go back to the local model:

```
BRAIN=claude
```

**Your task and pictures of your screen are then sent to Anthropic**, including anything private that is showing.
Your voice still stays on this computer. Each step uses some of your plan's normal limits.

It uses Sonnet. For quicker but slightly less careful answers, add `CLAUDE_MODEL=haiku`.
Claude can only answer: it gets no tools of its own, and the same safety checks apply.

## Switch to Gemini

Put these in a `.env` file. Remove the `BRAIN` line to go back to the local model.

```
BRAIN=gemini
GEMINI_API_KEY=your-key
```

This only works with `--browser`, so pictures of your whole screen are never sent to Google.

With Gemini, screenshots and your task are sent to Google. With the local model they stay on this computer.

## Find out why it went wrong (testing only)

Nothing is recorded in normal use. To record every step, with the screenshot, the model's answer
and what the click really hit:

```powershell
uv run python main.py --record
```

Open `report.html` in the newest `logs/` folder. If the ring is on the wrong thing, the model chose
badly. If the ring is right but "Landed on" is wrong, it is our code or the page changed.
`uv run python tests/compare.py` asks Qwen and Gemini about the same screenshots.
Recordings include whatever was on screen, so don't share them carelessly.

## Check a change helped (testing only)

`uv run python tests/scorecard.py` runs 25 fixed tasks (34 with `--claude`) on the small pages in `tests/pages/` and marks each one
by what really happened, not by what the model says. Run it before and after changing the prompt or model.
Add `--desktop` to use the real mouse and keyboard, and keep your hands off while it runs.
Add `--claude` to score Claude instead of the local model.

## Measure speed (testing only)

```powershell
uv run python main.py --time
uv run python tests/latency.py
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

## Safety

The agent can act as you in any app you're signed in to, and it starts as soon as you finish speaking.
It asks first only before things that can't be undone:

- buying or paying, always
- sending, posting, deleting, discarding, installing or restarting, unless you said to do it
- deleting things from your Blender scene, unless you said to
- dragging something into the bin, unless you said to delete it
- closing a whole window you didn't name, or a tab when you didn't ask to close anything
- pressing Enter in a terminal or code editor, the Delete key, or Win+R and Win+X

It goes by the names of buttons, so it can miss one, and it doesn't ask when Enter sends or submits something.
It never types into password boxes, does nothing if another window pops up, stops if the window it was working in
disappears, and stops at "are you human?" checks. None of this is perfect, so watch it while it works, and
press F9 to stop it. The rules are in `approvals.py` and `needs_ok()` in `desktop.py`.

## The code

| File | What it does |
|---|---|
| `main.py` | starts everything |
| `overlay.py` | the small window that stays on top |
| `ears.py`, `voice.py` | hands-free listening, and live speech-to-text on this computer |
| `cloud_voice.py` | optional speech-to-text at Google |
| `quick.py` | simple commands that need no model |
| `agent.py` | the LangGraph loop |
| `local_model.py`, `claude_model.py`, `gemini.py` | the three brains |
| `desktop.py`, `apps.py` | see the screen, use the mouse and keyboard, and open apps |
| `browser.py` | the separate-browser version, using Playwright |
| `approvals.py` | what it asks about first |
| `lessons.py` | its notes about each app |
| `tests/` | the tests, and tools for checking accuracy and speed |

Run the tests with `uv run pytest`.

## Licence

[MIT](LICENSE)
