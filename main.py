"""AI tips Shorts.

  python main.py login            sign in to YouTube once (opens the browser; pick the AI tips channel)
  python main.py preview          write a script with Gemini and make the video, no upload
  python main.py schedule         fill the next AHEAD days with videos (make + upload, scheduled)
  python main.py render FILE      make the video for one script file
"""
import datetime
import json
import os
import sys

import config

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "output")
DONE = os.path.join(ROOT, "done.json")
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def log(msg):
    line = f"[{datetime.datetime.now(IST):%Y-%m-%d %H:%M}] {msg}"
    print(line, flush=True)
    with open(os.path.join(ROOT, "log.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_done():
    return json.load(open(DONE, encoding="utf-8")) if os.path.exists(DONE) else {}


def next_slot(done):
    hh, mm = map(int, config.PUBLISH_TIME.split(":"))
    now = datetime.datetime.now(IST)
    taken = {v["slot"] for v in done.values()}
    day = now.date()
    while True:
        when = datetime.datetime.combine(day, datetime.time(hh, mm), IST)
        if day.isoformat() not in taken and when > now + datetime.timedelta(minutes=30):
            return day, when.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        day += datetime.timedelta(days=1)


def next_script(done):
    """A script that was written but not uploaded yet, otherwise a new one from Gemini."""
    from aitips import generate
    for s in generate._all_scripts():
        if s["id"] not in done:
            return s
    return generate.new_script()


def metadata(s):
    desc = (f"{s['description']}\n\nCopy this prompt:\n{s['better_prompt']}\n\n"
            "AI can make mistakes, so check important facts in your textbook or notes.\n"
            "The answers shown are real AI answers; long ones are scrolled. Voice: AI generated.\n\n"
            + " ".join(config.HASHTAGS))
    return s["title"], desc, list(s["tags"])[:12]


def make(s):
    from aitips import render
    out = os.path.join(OUT, s["id"] + ".mp4")
    dur = render.render(s, config, out, os.path.join(OUT, "work", s["id"]))
    title, desc, tags = metadata(s)
    with open(out[:-4] + ".txt", "w", encoding="utf-8") as f:
        f.write(f"{title}\n\n{desc}\n\nTags: {', '.join(tags)}")
    log(f"rendered {s['id']} ({dur:.1f}s)")
    return out


def schedule():
    import uploader
    while True:
        done = load_done()
        day, publish_at = next_slot(done)
        if day > datetime.datetime.now(IST).date() + datetime.timedelta(days=config.AHEAD):
            log("schedule is full")
            return
        s = next_script(done)
        out = make(s)
        title, desc, tags = metadata(s)
        vid = uploader.upload(out, title, desc, tags, category_id=config.CATEGORY,
                              privacy=config.PRIVACY, publish_at=publish_at)
        done[s["id"]] = dict(uploaded=vid, slot=day.isoformat(), publish_at=publish_at)
        with open(DONE, "w", encoding="utf-8") as f:
            json.dump(done, f, indent=2)
        log(f"uploaded {s['id']} -> https://youtube.com/shorts/{vid} (scheduled {publish_at})")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "login":
        import uploader
        uploader._service()
        print("Signed in. token.pickle saved (keep it private).")
    elif cmd == "preview":
        make(next_script(load_done()))
    elif cmd == "schedule":
        schedule()
    elif cmd == "render":
        make(json.load(open(sys.argv[2], encoding="utf-8")))
    else:
        print(__doc__)
