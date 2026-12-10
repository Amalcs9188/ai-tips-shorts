"""Writes a video script with Gemini. The answers shown in the video are REAL:

  1. plan     Gemini picks the two prompts (what most people type / the better prompt)
  2. run      both prompts are sent to Gemini exactly as shown on screen
  3. narrate  Gemini writes the voice-over after reading the real answers, and may reject a weak demo
"""
import glob
import json
import os
import re
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
MODELS = [os.environ.get("GEMINI_MODEL") or "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash",
          "gemini-3.5-flash", "gemini-2.5-flash"]

PLAN = """You plan videos for a YouTube Shorts channel that teaches students how to use AI chatbots to LEARN better.
Each video shows ONE tip: a basic prompt most people type, then a better prompt, with both real answers.

Today's tip: {topic}
Titles already used (do not repeat): {used}

Rules:
- It must help the student learn or prepare. Never help them cheat or hand in AI work as their own.
- Works in any AI chatbot. Never name a chatbot or a company.
- "basic_prompt": what a normal student types, max 70 characters.
- "better_prompt": max 230 characters, plain text, ready to copy. Say in it how short the answer must be, so the
  answer is under about 70 words.
- Both prompts must make sense on their own. If they need study material, put a short, correct sample (40-80 words)
  in "notes_text", a 1-3 word name in "notes_label" (e.g. "Biology notes"), and write "my notes" in the prompts.
  Otherwise set both to "".
- "title": catchy and true, max 60 characters.
- "hook": big text on the first frame, max 38 characters. It must create curiosity (e.g. "Stop asking AI to
  summarise"). No fake claims, no "secret", no "hack your exam".
- "hook" and "hook_say" talk to "you" about a mistake you make or a result you want, in words a friend would say.
  Good: "You're using AI quizzes wrong". Weak: "Stop asking AI for entire quizzes".
- "hook_say": first spoken line, max 14 words, starts with the problem or the surprise.

Reply with only a JSON object with the keys: title, hook, hook_say, basic_prompt, better_prompt, notes_label,
notes_text, description (1-2 sentences), tags (6-10 strings)."""

NARRATE = """You write the voice-over for a YouTube Short about using AI to study. Sound like a best friend: warm,
casual, simple English, short sentences (under 12 words each). No study jargon: say "you have to remember it",
not "active recall". Explain so a beginner understands WHY it works.

Tip: {topic}
Spoken hook (already written): {hook_say}

BASIC PROMPT: {basic_prompt}
ITS REAL ANSWER:
{basic_answer}

BETTER PROMPT: {better_prompt}
ITS REAL ANSWER:
{better_answer}

Only say things about the answers that are true for the real answers above.
Reply with only a JSON object:
- "good_demo": false if the better answer is not clearly more useful for learning, or contains a wrong fact;
  otherwise true
- "basic_say": while the basic prompt is typed, max 12 words (e.g. "Most people just type this.")
- "basic_result_say": what is weak about that answer, max 16 words
- "better_say": while the better prompt is typed, says what is different in it, max 28 words
- "better_result_say": what is good about the answer, max 20 words
- "why": exactly 2 items {{"text": on-screen reason, max 40 characters, 1-2 key words in **double asterisks**,
  "say": max 16 words}}
- "save_say": max 16 words, tells them to screenshot the prompt, try it tonight, and follow for more"""


def _clients():
    from google import genai
    key = os.environ["GEMINI_API_KEY"].strip().strip("\"'")
    yield genai.Client(api_key=key)
    if key.startswith("AQ."):
        yield genai.Client(vertexai=True, api_key=key)


def ask(prompt, as_json=False):
    from google.genai import types
    cfg = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.8) if as_json else None
    last = None
    for rnd in range(3):
        for client in _clients():
            for model in dict.fromkeys(MODELS):
                try:
                    text = client.models.generate_content(model=model, contents=prompt, config=cfg).text
                    if text:
                        return text
                except Exception as e:
                    last = e
                    print(f"{model}: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)   # never the key
        time.sleep(30 * (rnd + 1))
    raise last or RuntimeError("Gemini returned no text")


def _json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None


def _all_scripts():
    return [json.load(open(p, encoding="utf-8")) for p in sorted(glob.glob(os.path.join(SCRIPTS, "*.json")))]


def next_topic():
    topics = json.load(open(os.path.join(ROOT, "topics.json"), encoding="utf-8"))
    used = {s.get("topic") for s in _all_scripts()}
    left = [t for t in topics if t not in used]
    if left:
        return left[0]
    text = ask("Suggest ONE new tip for students on using AI chatbots to learn better. It must be clearly different "
               "from all of these: " + "; ".join(sorted(t for t in used if t)) +
               '. Reply with only JSON: {"topic": "max 15 words"}', True)
    return _json(text)["topic"]


def _words(s):
    return len(s.split())


def plan_problem(p):
    """Why a plan cannot be used (None = fine)."""
    need = ["title", "hook", "hook_say", "basic_prompt", "better_prompt", "description", "tags"]
    if not p or any(not p.get(k) for k in need):
        return "missing fields"
    if len(p["basic_prompt"]) > 90 or len(p["better_prompt"]) > 260:
        return "prompt too long for the screen"
    if len(p["hook"]) > 46 or _words(p["hook_say"]) > 18 or len(p["title"]) > 75:
        return "hook or title too long"
    return None


def talk_problem(n):
    need = ["basic_say", "basic_result_say", "better_say", "better_result_say", "save_say"]
    if not n or any(not n.get(k) for k in need) or len(n.get("why") or []) != 2:
        return "missing fields"
    if not n.get("good_demo"):
        return "the better answer was not clearly better"
    if any(not w.get("text") or not w.get("say") or len(w["text"]) > 60 for w in n["why"]):
        return "bad reasons"
    if sum(_words(n[k]) for k in need) + sum(_words(w["say"]) for w in n["why"]) > 150:
        return "too much talking"
    return None


def run_prompt(prompt, notes):
    """The exact prompt from the video; study notes are added below it, like pasting them in the chat."""
    return ask(prompt + (f"\n\nMy notes:\n{notes}" if notes else "")).strip()


def new_script():
    topic = next_topic()
    used = "; ".join(s["title"] for s in _all_scripts()) or "none"
    for attempt in range(4):
        plan = _json(ask(PLAN.format(topic=topic, used=used), True))
        bad = plan_problem(plan)
        if bad:
            print(f"plan rejected: {bad}")
            continue
        notes = plan.get("notes_text") or ""
        plan["basic_answer"] = run_prompt(plan["basic_prompt"], notes)
        plan["better_answer"] = run_prompt(plan["better_prompt"], notes)
        if _words(plan["better_answer"]) > 120:
            print("demo rejected: the better answer is too long to read")
            continue
        talk = _json(ask(NARRATE.format(topic=topic, **{k: plan[k] for k in (
            "hook_say", "basic_prompt", "basic_answer", "better_prompt", "better_answer")}), True))
        bad = talk_problem(talk)
        if bad:
            print(f"voice-over rejected: {bad}")
            continue
        talk.pop("good_demo")
        slug = re.sub(r"[^a-z0-9]+", "-", plan["title"].lower()).strip("-")[:40].strip("-")
        script = {"id": f"{len(_all_scripts()) + 1:03}-{slug}", "topic": topic, "real_answers": True, **plan, **talk}
        os.makedirs(SCRIPTS, exist_ok=True)
        with open(os.path.join(SCRIPTS, script["id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(script, f, indent=2, ensure_ascii=False)
        print("wrote", script["id"])
        return script
    raise RuntimeError(f"no good script after 4 tries for: {topic}")
