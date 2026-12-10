"""Draws the video (1080x1920, 30 fps): a chat screen with typing prompts and streaming answers,
a small robot host, word-by-word captions, reasons, and a "save this prompt" card at the end."""
import math
import os
import re
import subprocess
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import audio, voice

W, H, FPS = 1080, 1920, 30
F = "C:/Windows/Fonts/"
BLACK, BOLD, SEMI, REG = F + "seguibl.ttf", F + "segoeuib.ttf", F + "seguisb.ttf", F + "segoeui.ttf"
WHITE, INK, MUTE = (255, 255, 255), (13, 14, 26), (150, 156, 184)
PANEL, LINE, USER = (24, 26, 45), (52, 56, 88), (58, 64, 110)
VIOLET, CYAN, RED, GREEN, YELLOW = (139, 108, 255), (64, 214, 255), (255, 92, 112), (52, 224, 148), (255, 214, 60)
L, RGT = 60, 1020                     # content edges
CAP_Y = 1440                          # captions: above the Shorts title, clear of the chat panel
PANEL_TOP, PANEL_BOT = 290, 1270


@lru_cache(None)
def font(path, size):
    return ImageFont.truetype(path, size)


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease(x):
    return 1 - (1 - clamp(x)) ** 3


def back(x, s=1.7):
    x = clamp(x)
    return 1 + (s + 1) * (x - 1) ** 3 + s * (x - 1) ** 2


def mixc(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


# ---------------------------------------------------------------- text helpers
def clean(md):
    """Chat answer -> plain text: same words, without markdown marks."""
    out = []
    for ln in re.sub(r"<br\s*/?>", "\n", md.replace("\r", "")).split("\n"):
        ln = re.sub(r"^\s*#{1,6}\s*", "", ln)
        ln = re.sub(r"^\s*[-*+]\s+", "• ", ln)
        ln = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), ln)
        ln = re.sub(r"(?<!\w)\*(\S.*?\S|\S)\*(?!\w)", r"\1", ln).replace("`", "")
        if re.fullmatch(r"\s*\|?[\s:|-]{3,}\|?\s*", ln):
            continue                                     # table ruler / horizontal line
        if ln.count("|") >= 2:
            ln = "  |  ".join(c.strip() for c in ln.strip().strip("|").split("|"))
        out.append(ln.rstrip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return "".join(c for c in text if ord(c) < 0x2E80 and not 0x2600 <= ord(c) <= 0x27BF and ord(c) != 0xFE0F)


def wrap(text, f, width):
    lines = []
    for para in text.split("\n"):
        cur = ""
        for w in para.split(" "):
            t = f"{cur} {w}" if cur else w
            if cur and f.getlength(t) > width:
                lines.append(cur)
                cur = w
            else:
                cur = t
        lines.append(cur)
    return lines


def rich(text, size, width, color=WHITE, hi=YELLOW, path=BLACK, align="left", gap=1.2):
    """Wrapped text image; **words** are highlighted."""
    f = font(path, size)
    toks, on = [], False
    for raw in text.split():
        segs = []
        for i, part in enumerate(raw.split("**")):
            on = on ^ (i > 0)
            if part:
                segs.append((part, on))
        if segs:
            toks.append((segs, sum(f.getlength(p) for p, _ in segs)))
    sp, lines, cur, cw = f.getlength(" "), [], [], 0
    for segs, w in toks:
        if cur and cw + sp + w > width:
            lines.append((cur, cw))
            cur, cw = [], 0
        cw += (sp if cur else 0) + w
        cur.append(segs)
    lines.append((cur, cw))
    lh = int(size * gap)
    img = Image.new("RGBA", (int(max(w for _, w in lines)) + 8, lh * len(lines) + int(size * .35)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, (ws, lw) in enumerate(lines):
        x = 0 if align == "left" else (img.width - lw) / 2
        for segs in ws:
            for p, h in segs:
                d.text((x, i * lh), p, font=f, fill=hi if h else color)
                x += f.getlength(p)
            x += sp
    return img


def put(frame, img, x, y, alpha=1.0, scale=1.0, anchor="c"):
    if alpha <= .01 or scale <= .02:
        return
    if abs(scale - 1) > .004:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.BILINEAR)
    if alpha < .995:
        img = img.copy()
        img.putalpha(img.getchannel("A").point(lambda v: int(v * alpha)))
    if "c" in anchor:
        x -= img.width / 2
    if anchor == "c":
        y -= img.height / 2
    frame.paste(img, (int(x), int(y)), img)


@lru_cache(None)
def pill(text, bg, fg=INK, size=38):
    f = font(BLACK, size)
    S = 2
    w, h = int(f.getlength(text)) + 56, int(size * 1.7)
    img = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, w * S - 1, h * S - 1], h * S // 2, fill=bg + (255,))
    img = img.resize((w, h), Image.LANCZOS)
    ImageDraw.Draw(img).text((w / 2, h / 2), text, font=f, fill=fg, anchor="mm")
    return img


# ---------------------------------------------------------------- robot host
def robot(size, mood, mouth, t):
    """mood: happy | bored | wow.  mouth 0..1 follows the voice."""
    S = 400
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.line([200, 92, 200, 48], fill=(190, 196, 225), width=12)
    glow = mixc(CYAN, WHITE, .5 + .5 * math.sin(t * 5))
    d.ellipse([178, 18, 222, 62], fill={"bored": MUTE}.get(mood, glow))
    for x in (26, 340):
        d.rounded_rectangle([x, 182, x + 34, 262], 16, fill=VIOLET)
    d.rounded_rectangle([48, 88, 352, 348], 76, fill=(236, 239, 252))
    d.rounded_rectangle([80, 130, 320, 306], 52, fill=(28, 30, 54))
    blink = (t % 3.4) < .12
    col = MUTE if mood == "bored" else CYAN
    for cx in (148, 252):
        if blink:
            d.line([cx - 22, 196, cx + 22, 196], fill=col, width=10)
        elif mood == "bored":
            d.pieslice([cx - 24, 172, cx + 24, 220], 0, 180, fill=col)
        elif mood == "wow":
            d.ellipse([cx - 26, 168, cx + 26, 220], fill=col)
            d.ellipse([cx - 4, 176, cx + 14, 194], fill=WHITE)
        else:
            d.arc([cx - 26, 176, cx + 26, 232], 180, 360, fill=col, width=13)
    if mouth > .12:
        h = 8 + 30 * mouth
        d.rounded_rectangle([172, 254 - h / 2, 228, 254 + h / 2], min(14, int(h / 2)), fill=col)
    elif mood == "bored":
        d.line([176, 256, 224, 256], fill=col, width=9)
    else:
        d.arc([168, 226, 232, 270], 20, 160, fill=col, width=10)
    return im.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- timeline
def timeline(s, cfg, work):
    """Speaks every line, then lays the scenes out. Returns scenes, voice clips, words, length."""
    t, n, clips, words = 0.0, 0, [], []

    def say(text):
        nonlocal t, n
        path = os.path.join(work, f"v{n:02}.mp3")
        n += 1
        ws = voice.speak(text, cfg.VOICE, cfg.RATE, path)
        a = audio.load_mp3(path)
        loud = np.flatnonzero(np.abs(a) > .02)
        if len(loud):                                    # cut the silence the voice leaves at the end
            a = a[:max(int(loud[-1] + .15 * audio.SR), int(ws[-1][1] * audio.SR))]
        at = t
        clips.append((at, a))
        words.extend((at + x, at + y, w) for x, y, w in ws)
        t += len(a) / audio.SR + .05
        return at

    sc = [dict(kind="hook", start=0.0)]
    say(s["hook_say"])
    t += .1
    for side in ("basic", "better"):
        c = dict(kind="chat", side=side, start=t, prompt=s[side + "_prompt"], answer=clean(s[side + "_answer"]),
                 notes=s.get("notes_label") or "")
        c["type"] = say(s[side + "_say"]) + .15
        fastest = len(c["prompt"]) / (34 if side == "basic" else 48)        # typing speed limit, characters/s
        t = max(t, c["type"] + fastest + .2)
        c["sent"] = t
        t += .55                                                            # "thinking"
        c["reply"] = t
        say(s[side + "_result_say"])
        # leave time to read the better answer
        t = max(t + .15, c["reply"] + (2.6 if side == "basic" else 6.0))
        sc.append(c)
    w = dict(kind="why", start=t, points=[])
    for p in s["why"]:
        w["points"].append((say(p["say"]), p["text"]))
    t += .25
    sc.append(w)
    sc.append(dict(kind="save", start=t))
    say(s["save_say"])
    t = max(t + .4, sc[-1]["start"] + 4.2)                                  # time for a screenshot
    for a, b in zip(sc, sc[1:] + [None]):
        a["end"] = b["start"] if b else t
    return sc, clips, words, t


# ---------------------------------------------------------------- painter
class Painter:
    def __init__(self, script, cfg, scenes, words, clips, dur):
        self.s, self.cfg, self.sc, self.dur = script, cfg, scenes, dur
        self.groups = self._group(words)
        self._cap = {}
        env = np.zeros(int(dur * FPS) + 2)
        for at, a in clips:
            hop = audio.SR // FPS
            for i in range(len(a) // hop):
                k = int(at * FPS) + i
                if k < len(env):
                    env[k] = max(env[k], float(np.sqrt(np.mean(a[i * hop:(i + 1) * hop] ** 2))))
        self.env = np.clip(env / (np.percentile(env[env > .01], 90) if (env > .01).any() else 1), 0, 1)
        y, x = np.mgrid[0:H // 8, 0:W // 8].astype(np.float32)
        self.gx, self.gy = x / (W / 8), y / (H / 8)
        self.img_hook = rich(script["hook"].upper(), 118, 940, align="center", gap=1.08)
        self.img_title = None
        for c in scenes:
            if c["kind"] == "chat":
                self._prep_chat(c)
        for c in scenes:
            if c["kind"] == "why":
                c["cards"] = [self._card(i + 1, txt) for i, (_, txt) in enumerate(c["points"])]
        self.img_save = self._save_card()

    # ---- static pieces
    @staticmethod
    def _group(ws):
        out, g = [], []
        for i, w in enumerate(ws):
            g.append(w)
            nxt = ws[i + 1] if i + 1 < len(ws) else None
            chars = sum(len(x[2]) for x in g)
            if (len(g) == 3 or chars > 13 or w[2][-1:] in ".,?!:;" or nxt is None or nxt[0] - w[1] > .25
                    or chars + len(nxt[2]) > 18):
                out.append(g)
                g = []
        return out

    def _prep_chat(self, c):
        good = c["side"] == "better"
        c["f"] = font(SEMI, 46 if good else 52)
        c["fa"] = font(REG, 41)
        c["plines"] = wrap(c["prompt"], c["f"], 700)
        c["alines"] = wrap(c["answer"], c["fa"], 790)
        c["col"] = GREEN if good else RED
        c["head"] = pill("BETTER PROMPT" if good else "BASIC PROMPT", c["col"], INK, 44)

    def _card(self, i, text):
        body = rich(text, 66, 700, hi=GREEN)
        im = Image.new("RGBA", (960, max(190, body.height + 70)), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, im.width - 1, im.height - 1], 44, fill=PANEL + (255,), outline=LINE + (255,), width=3)
        d.ellipse([36, im.height / 2 - 50, 136, im.height / 2 + 50], fill=GREEN)
        d.text((86, im.height / 2), str(i), font=font(BLACK, 62), fill=INK, anchor="mm")
        im.paste(body, (176, (im.height - body.height) // 2 + 8), body)
        return im

    def _save_card(self):
        size = 60
        while True:
            body = rich(self.s["better_prompt"], size, 840, path=SEMI, gap=1.28)
            if body.height < 780 or size <= 40:
                break
            size -= 2
        im = Image.new("RGBA", (960, body.height + 110), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, im.width - 1, im.height - 1], 48, fill=PANEL + (255,), outline=GREEN + (255,), width=6)
        im.paste(body, (60, 56), body)
        return im

    # ---- moving pieces
    def _bg(self, t, col):
        a = np.array(INK, np.float32)[None, None] * np.ones((*self.gx.shape, 1), np.float32)
        for c, px, py, r, k in ((VIOLET, .2 + .1 * math.sin(t * .5), .16 + .05 * math.cos(t * .4), .5, .42),
                                (col, .85 + .08 * math.cos(t * .6), .8 + .06 * math.sin(t * .5), .5, .30)):
            g = np.exp(-(((self.gx - px) ** 2 + ((self.gy - py) * 1.6) ** 2) / (r * r)) * 3) * k
            a += g[..., None] * np.array(c, np.float32)
        return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)

    def _caption(self, f, t):
        for gi, g in enumerate(self.groups):
            if g[0][0] - .04 <= t <= max(g[-1][1] + .1, g[0][0] + .3):
                act = max((i for i, w in enumerate(g) if t >= w[0]), default=0)
                if (gi, act) not in self._cap:
                    parts = [w[2].strip(".,?!:;").upper() for w in g]
                    size = 104
                    while font(BLACK, size).getlength(" ".join(parts)) > 900:
                        size -= 4
                    fo = font(BLACK, size)
                    im = Image.new("RGBA", (int(fo.getlength(" ".join(parts))) + 60, int(size * 1.6)), (0, 0, 0, 0))
                    d, x = ImageDraw.Draw(im), 30
                    for i, p in enumerate(parts):
                        d.text((x, size * .12), p, font=fo, fill=YELLOW if i == act else WHITE, stroke_width=9,
                               stroke_fill=(6, 7, 16))
                        x += fo.getlength(p + " ")
                    self._cap[gi, act] = im
                put(f, self._cap[gi, act], W / 2, CAP_Y, 1, .8 + .2 * back((t - g[0][0]) / .16))
                return

    def _host(self, f, mood, m, t, top):
        """Robot centred between `top` and the captions, as big as fits (skipped if there is no room)."""
        room = CAP_Y - 90 - top
        size = min(400, int(room - 30))
        if size >= 150:
            put(f, robot(size, mood, m, t), W / 2, top + room / 2 + 8 * math.sin(t * 3))

    def _chat(self, f, c, t):
        lt = t - c["start"]
        good = c["side"] == "better"
        put(f, c["head"], W / 2, 215, 1, back(lt / .35))
        d = ImageDraw.Draw(f)
        d.rounded_rectangle([L, PANEL_TOP, RGT, PANEL_BOT], 46, fill=PANEL, outline=c["col"], width=4)
        inner = Image.new("RGB", (RGT - L - 24, PANEL_BOT - PANEL_TOP - 24), PANEL)
        q = ImageDraw.Draw(inner)
        IW, IH = inner.size
        # user bubble: typed while the voice talks about it
        typed = int(len(c["prompt"]) * clamp((t - c["type"]) / max(.1, c["sent"] - .2 - c["type"])))
        lh = int(c["f"].size * 1.3)
        bh = len(c["plines"]) * lh + 44
        bw = max(c["f"].getlength(x) for x in c["plines"]) + 64
        y = 22
        if c["notes"]:
            nf = font(SEMI, 34)
            nw = nf.getlength(c["notes"]) + 84
            q.rounded_rectangle([IW - 22 - nw, y, IW - 22, y + 62], 20, fill=LINE)
            q.rounded_rectangle([IW - nw + 2, y + 15, IW - nw + 26, y + 47], 4, fill=CYAN)
            q.text((IW - nw + 40, y + 31), c["notes"], font=nf, fill=WHITE, anchor="lm")
            y += 76
        q.rounded_rectangle([IW - 22 - bw, y, IW - 22, y + bh], 34, fill=USER)
        left = typed
        for i, ln in enumerate(c["plines"]):
            if left <= 0 and i:
                break
            part = ln[:max(0, left)]
            xx = IW - 22 - bw + 32
            q.text((xx, y + 18 + i * lh), part, font=c["f"], fill=WHITE)
            if left <= len(ln) and t < c["sent"] and int(t * 3) % 2 == 0:
                cx = xx + c["f"].getlength(part) + 4
                q.rectangle([cx, y + 24 + i * lh, cx + 5, y + 14 + (i + 1) * lh], fill=CYAN)
            left -= len(ln) + 1
        y += bh + 34
        # answer
        if t >= c["sent"]:
            mood = "wow" if good else "bored"
            av = robot(92, mood, 0, t)
            if t < c["reply"]:
                inner.paste(av, (14, y), av)
                for k in range(3):
                    r = 9 + 4 * math.sin(t * 9 - k)
                    q.ellipse([146 + k * 42 - r, y + 46 - r, 146 + k * 42 + r, y + 46 + r], fill=MUTE)
            else:
                total = sum(len(x) + 1 for x in c["alines"])
                room = IH - y
                alh = 54
                fit = max(1, int((room - 20) / alh))
                # the basic answer pours out and scrolls; the better one stays still so it can be read
                shown_chars = sum(len(x) + 1 for x in c["alines"][:fit])
                speed = max(95.0, shown_chars / 2.4) if good else max(160.0, min(total, 1600) / 2.2)
                vis = int((t - c["reply"]) * speed)
                cnt, rows = 0, []
                for ln in c["alines"]:
                    if cnt >= vis:
                        break
                    rows.append(ln[:vis - cnt])
                    cnt += len(ln) + 1
                off = 0 if good else max(0, len(rows) - fit) * alh
                box = Image.new("RGB", (IW, room), PANEL)
                b = ImageDraw.Draw(box)
                box.paste(av, (14, 0 - min(off, 400)), av)
                for i, ln in enumerate(rows):
                    yy = i * alh - off + 8
                    if -alh < yy < room:
                        b.text((124, yy), ln, font=c["fa"], fill=(222, 226, 245))
                if len(rows) > fit:                                  # more text than fits: fade the bottom
                    fade = Image.linear_gradient("L").resize((IW, 110))
                    box.paste(Image.new("RGB", (IW, 110), PANEL), (0, room - 110), fade)
                inner.paste(box, (0, y))
        mask = Image.new("L", inner.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, IW - 1, IH - 1], 34, fill=255)
        f.paste(inner, (L + 12, PANEL_TOP + 12), mask)
        if t >= c["reply"] and self.s.get("real_answers"):
            tag = pill("real AI answer", LINE, MUTE, 28)
            put(f, tag, RGT - 130, PANEL_BOT, ease((t - c["reply"]) / .3))

    def draw(self, t):
        c = next(x for x in reversed(self.sc) if x["start"] <= t)
        lt, k = t - c["start"], c["kind"]
        col = {"hook": CYAN, "why": GREEN, "save": GREEN}.get(k) or c["col"]
        f = self._bg(t, col)
        m = float(self.env[min(int(t * FPS), len(self.env) - 1)])
        if k == "hook":
            z = 1 + .10 * (1 - ease(lt / .35)) + .012 * lt
            put(f, self.img_hook, W / 2, 470, 1, z)
            put(f, robot(470, "wow", m, t), W / 2, 1010 + 14 * math.sin(t * 3))
        elif k == "chat":
            self._chat(f, c, t)
        elif k == "why":
            put(f, pill("WHY IT WORKS", GREEN, INK, 54), W / 2, 260, 1, back(lt / .35))
            y = 400
            for (at, _), im in zip(c["points"], c["cards"]):
                a = ease((t - at) / .3)
                put(f, im, W / 2 + (1 - a) * 160, y, a, 1, "ct")
                y += im.height + 40
            self._host(f, "happy", m, t, 400 + sum(im.height + 40 for im in c["cards"]))
        else:
            put(f, pill("SCREENSHOT THIS PROMPT", YELLOW, INK, 52), W / 2, 250, 1,
                back(lt / .35) * (1 + .02 * math.sin(t * 6)))
            put(f, self.img_save, W / 2, 350, ease(lt / .25), 1, "ct")
            self._host(f, "happy", m, t, 350 + self.img_save.height + 40)
        self._caption(f, t)
        fl = lt / .14
        if c is not self.sc[0] and fl < 1:
            f = Image.blend(f, Image.new("RGB", (W, H), WHITE), .22 * (1 - fl))
        d = ImageDraw.Draw(f)
        d.rounded_rectangle([L, 60, RGT, 70], 5, fill=(44, 47, 74))
        d.rounded_rectangle([L, 60, L + (RGT - L) * clamp(t / self.dur), 70], 5, fill=col)
        d.text((L, 92), self.cfg.CHANNEL, font=font(BOLD, 34), fill=(205, 210, 235))
        return f


def render(script, cfg, out, work):
    os.makedirs(work, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    sc, clips, words, dur = timeline(script, cfg, work)
    p = Painter(script, cfg, sc, words, clips, dur)
    chats = [c for c in sc if c["kind"] == "chat"]
    sfx = {"whoosh": [c["start"] for c in sc[1:]], "pop": [c["sent"] for c in chats] + [a for a, _ in sc[3]["points"]],
           "tick": [], "ding": [chats[1]["reply"], sc[-1]["start"] + .1]}
    wav = os.path.join(work, "mix.wav")
    audio.mix(dur, clips, sfx, wav, music_dir=cfg.MUSIC_DIR, seed=script["id"])
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-i", wav, "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-shortest",
           "-movflags", "+faststart", os.path.abspath(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(int(dur * FPS)):
        proc.stdin.write(p.draw(i / FPS).tobytes())
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError("ffmpeg failed")
    return dur
