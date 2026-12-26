"""#嘉立创EDA AI生态热身赛 · 24 fps Edge 操作录屏与 Windows 中文旁白。"""
import argparse
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FPS = 24
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
TOPIC = "#嘉立创EDA AI生态热身赛"


def cues():
    script = (ROOT / "docs/demo_script.md").read_text("utf8")
    items = [(int(m) * 60 + int(s), text) for m, s, text in re.findall(
        r"^\| (\d\d):(\d\d) \| [^|]+ \| ([^|]+) \|$", script, re.M)]
    if TOPIC not in script or not items or items[0][0] != 0 or items[-1][0] >= 180:
        raise ValueError("分镜或话题缺失")
    return items


# Keep the screen copy numeric. Spell out decimals and designators for SAPI.
PRONOUNCE = {
    "60.43": "六十块四毛三", "2.25": "两块二毛五", "1.82": "一块八毛二",
    "8.47": "八块四毛七", "G10": "基十", "G16": "基十六", "U1": "优一", "R99": "阿尔九十九",
    "581": "五百八十一", "440": "四百四十", "36": "三十六", "10 千欧": "十千欧",
    "1 千欧": "一千欧", "5000": "五千", "1000": "一千", "600": "六百", "500": "五百",
    "60": "六十", "50": "五十", "5": "五", "9": "九",
}


def speech(text):
    for word, sound in PRONOUNCE.items():
        if "." in word:
            word += " 元"
        text = re.sub(r"(?<![A-Za-z0-9.])" + re.escape(word) + r"(?![A-Za-z0-9]|\.\d)", sound, text)
    return text.replace(" ", "")


WINDOWS_VOICE = Path(__file__).with_name("speak_demo.ps1")


def voice_plan(folder, lines):
    jobs = [{"at": at, "text": speech(text)} for at, text in lines]
    (folder / "lines.json").write_text(json.dumps(jobs, ensure_ascii=False), "utf8")
    return jobs


def narrate(folder, lines, clips=None):
    jobs = voice_plan(folder, lines)
    if clips is None:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        WINDOWS_VOICE.read_text("utf8")],
                       cwd=folder, check=True)
        clips = folder
    elif json.loads((clips / "lines.json").read_bytes()) != jobs:
        raise ValueError("旁白与脚本不匹配")
    rate = 24000
    track = bytearray(rate * 2 * 180)
    for (at, _), (end, _) in zip(lines, lines[1:] + [(180, "")]):
        path = clips / f"{at}.wav"
        with wave.open(str(path)) as clip:
            duration = clip.getnframes() / clip.getframerate()
        speed = max(1, duration / (end - at - .55))
        if speed > 1.45:
            raise ValueError(f"第 {at} 秒旁白过长 {duration:.2f}")
        raw = subprocess.check_output([FFMPEG, "-v", "error", "-i", str(path), "-af", f"atempo={speed}",
                                       "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"])
        start = 2 * (rate * at + rate // 5)
        if start + len(raw) > 2 * rate * end:
            raise ValueError(f"第 {at} 秒旁白重叠")
        track[start:start + len(raw)] = raw
        print("voice", at, f"{len(raw) / (2 * rate):.2f}s", flush=True)
    with wave.open(str(folder / "voice.wav"), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(track)

# Time codes here are for the film. The interactive deck keeps its own chapter times.
SCENES = {0: 0, 10: 1, 75: 7, 94: 10, 108: 11, 120: 12, 140: 13, 160: 14}
DECK = """([scene,t,age,subtitle])=>{
 show(slides[scene].at);
 const section=document.querySelector('section'),caption=document.querySelector('.caption');
 if((scene===0||scene===14)&&!section.innerText.includes('#嘉立创EDA AI生态热身赛'))throw Error('topic');
 caption.textContent=subtitle;
 document.querySelector('time').textContent=time(t)+' / 03:00';
 document.querySelector('#strip').style.width=t/1.8+'%';
 const ease=x=>1-(1-Math.min(1,Math.max(0,x)))**3;
 section.style.opacity=.1+.9*ease(age/.55);
 section.style.transform='translateY('+(1-ease(age/.65))*16+'px)';
 const circuit=section.querySelector('.circuit');
 if(circuit)circuit.style.transform='translateY('+Math.sin(age*.85)*6+'px)';
 section.querySelectorAll('.track').forEach(e=>e.style.clipPath='inset(0 '+(1-ease(age/2))*100+'% 0 0)');
 const groups=section.querySelectorAll('tbody tr,.line,.summary p');
 groups.forEach((e,i)=>{
  const delay=.45+i*.18;
  e.style.opacity=ease((age-delay)/.6);
  const mark=Math.max(0,1-Math.abs(age-2-i*(scene===12?1.5:2.1))/1.4);
  e.style.backgroundColor='rgba(37,99,235,'+mark*.075+')';
 });
 if(caption.scrollWidth>caption.clientWidth+1||section.scrollHeight>section.clientHeight+1)
  throw Error('slide overflow '+scene);
}"""

# A pointer and a caption are the only workbench overlays. All decisions, chart
# changes and file conversion must come from the application's own event handlers.
OVERLAY = """([x,y,down,text,t])=>{
 let layer=document.getElementById('record-overlay');
 if(!layer){
  layer=document.createElement('div');
  layer.id='record-overlay';
  layer.popover='manual';
  layer.style.cssText='pointer-events:none;position:fixed;inset:0;width:100%;height:100%;margin:0;padding:0;background:none;border:0;overflow:hidden';
  layer.innerHTML='<div style="position:absolute;bottom:0;left:0;right:0;height:64px;background:#0B1220;color:#F1F5F9;display:flex;align-items:center;padding:0 52px;gap:20px;font:500 19px var(--sans)"><span style="height:24px;border-left:3px solid #3B82F6"></span><span></span><time style="margin-left:auto;font:15px var(--mono)"></time><i style="position:absolute;bottom:0;left:0;height:3px;background:#3B82F6"></i></div><svg style="position:absolute;filter:drop-shadow(0 2px 3px #0B12204D)" width="64" height="64"><circle cx="30" cy="30" r="22" fill="#2563eb26" stroke="#2563eb80"/><path d="M30 30l2 26 6-7 6 10 5-3-6-10 10-1z" fill="#0F172A" stroke="white" stroke-width="2"/></svg>';
  document.body.append(layer);
 }
 const modal=Boolean(document.querySelector('dialog[open]'));
 if(modal!==layer.modal){
  if(layer.matches(':popover-open'))layer.hidePopover();
  layer.showPopover();layer.modal=modal;
 }
 const svg=layer.querySelector('svg');
 svg.style.left=x-30+'px';svg.style.top=y-30+'px';
 layer.querySelector('circle').setAttribute('r',down?16:22);
 layer.querySelector('circle').setAttribute('fill',down?'#2563eb66':'#2563eb22');
 layer.querySelector('span+span').textContent=text;
 layer.querySelector('time').textContent='0'+Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0')+' / 03:00';
 layer.querySelector('i').style.width=t/1.8+'%';
 if(document.querySelector('#error').textContent.includes('不可用'))throw Error('workbench');
}"""


def point(page, selector, ratio=.5):
    b = page.locator(selector).first.bounding_box()
    if not b:
        raise ValueError(selector)
    return b["x"] + b["width"] * ratio, b["y"] + b["height"] / 2


def wait(page):
    page.locator("#json:enabled").wait_for()
    if not page.locator("#error").is_hidden() and page.locator("#results").is_hidden():
        raise ValueError(page.locator("#error").inner_text())


def ease(value):
    t = min(1, max(0, value))
    return t*t*(3-2*t)


class Operator:
    def __init__(self, page, start):
        self.page = page
        self.xy = (860, 188)
        self.last = None
        self.scroll = 0
        self.down = False
        self.actions = {
            20: ("#slider", 0), 21: ("drag", 50), 25: ("drag", 500),
            30: ("drag", 581), 35: ("drag", 1000), 38: ("#metrics>div:nth-child(3)", 0),
            40: ('[data-case="case3"]', 1), 42: ("#g10", 1), 46: ("#g10", 1),
            51: ('[data-end="5000"]', 1), 53: (".crossing:nth-last-of-type(2)", 0),
            56: ("#eligibility", 0), 57: ('[data-n="5"]', 1), 59: ("#traps", 1), 61: ("scroll", ".audit"),
            63: ("#gates tr:nth-child(3)", 0), 65: ("scroll", "top"),
            66: ('[data-dialog="import"]', 1), 68: ("#quoteFile", 2),
            69: ("#convert", 1), 71: ("#importStatus", 0), 73: ("#getList", 0),
            82: ('[data-case="field"]', 1), 84: ("#verdicts", 0),
            86: ("#gates tr:nth-child(2)", 0), 88: ("#error", 0), 91: ("#csv", 0),
        }
        if start == 66:
            page.locator('[data-case="case2"]').click()
            wait(page)

    def frame(self, t, caption):
        p = self.page
        start = max(k for k in self.actions if k <= t)
        sel, value = self.actions[start]
        dt = t - start
        if start != self.last:
            self.last, self.done, self.origin = start, False, self.xy
            if sel == "scroll":
                self.scroll = p.evaluate("window.scrollY")
                self.dest = 0 if value == "top" else self.scroll + p.locator(value).bounding_box()["y"] - 85
                self.target = (1050, 340)
            elif sel == "drag":
                box = p.locator("#slider").bounding_box()
                self.target = (box["x"] + 7 + (box["width"] - 14)*(value-1)/4999, box["y"] + 2)
                p.mouse.down()
                self.down = True
            else:
                self.target = point(p, sel, .034 if sel == "#slider" else .5)
        speed = 1.8 if sel == "drag" else .75
        u = ease(dt / speed)
        if not self.done:
            self.xy = tuple(a + (b-a)*u for a, b in zip(self.origin, self.target))
            p.mouse.move(*self.xy)
            if sel == "scroll":
                p.evaluate("y=>window.scrollTo(0,y)", self.scroll+(self.dest-self.scroll)*u)
            if u == 1:
                if sel == "drag":
                    p.mouse.up()
                    self.down = False
                    # A 200px track cannot address all 5000 integers. Finish the
                    # native drag with real range keyboard steps, never set JS state.
                    delta = value - int(p.locator("#slider").input_value())
                    if abs(delta) > 35:
                        raise ValueError(f"slider divergence {delta}")
                    for _ in range(abs(delta)):
                        p.keyboard.press("ArrowRight" if delta > 0 else "ArrowLeft")
                    wait(p)
                    if int(p.locator("#qty").input_value()) != value:
                        raise ValueError("批量未到达指定值")
                    print("slider", value, p.locator("#metrics output").nth(2).inner_text(), flush=True)
                elif value == 1:
                    p.mouse.click(*self.xy)
                    if sel == "#convert":
                        p.locator("#getList:enabled").wait_for()
                    elif start == 66:
                        p.locator("#import[open]").wait_for()
                    else:
                        wait(p)
                elif value == 2:
                    p.locator(sel).set_input_files(ROOT / "examples/real_import_demo/quotes.csv")
                self.done = True
                if start in (40, 42, 46, 51, 59, 82):
                    ok = {40: "s.case==='case3'", 42: "!s.g10", 46: "s.g10", 51: "end===5000",
                          59: "s.case==='case2' && s.boards===5 && document.querySelectorAll('#gates .stop').length===4",
                          82: "s.case==='field' && document.querySelector('#csv').disabled"}
                    if not p.evaluate(ok[start]):
                        raise ValueError(f"操作未生效 {start}")
        if self.down:
            wait(p)
        p.evaluate(OVERLAY, [*self.xy, self.down or (value == 1 and .75 <= dt < 1), caption, t])

@contextmanager
def service(python):
    with subprocess.Popen([str(python), "-u", "-m", "bomshift.cli", "ui", "--port", "0", "--no-browser"],
                          stdout=subprocess.PIPE, encoding="utf8", env={**os.environ, "PYTHONUTF8": "1"}) as proc:
        try:
            url = proc.stdout.readline().split()[2]
            if not re.fullmatch(r"http://127\.0\.0\.1:\d+/", url):
                raise ValueError("仅允许本机回环服务")
            yield url
        finally:
            proc.terminate()


def render(args, folder, lines, url, start, end):
    ui = start in (20, 66, 82)
    live = start == 66
    target = folder / f"part-{start}.mp4"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(args.browser), headless=True,
                                     args=["--disable-background-networking", "--disable-sync"])
        page = browser.new_page(viewport=dict(width=1440 if ui else 1280, height=810 if ui else 720),
                                device_scale_factor=4/3 if ui else 1.5)
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("https://**/*", lambda route: route.abort())
        page.route("http://**/*", lambda r: r.continue_() if live and r.request.url.startswith(url) else r.abort())
        path = args.page.with_name("workbench.html") if ui else args.page
        page.goto(url + "workbench.html" if live else path.resolve().as_uri())
        page.evaluate("document.fonts.ready")
        if ui:
            wait(page)
            operator = Operator(page, start)
        else:
            page.evaluate("document.body.classList.add('record')")
        session = page.context.new_cdp_session(page)
        command = [FFMPEG, "-v", "error", "-n", "-f", "image2pipe", "-framerate", str(FPS), "-vcodec", "mjpeg",
                   "-i", "-", "-vf", "scale=in_range=full:out_range=tv,format=yuv420p", "-c:v", "libx264", "-threads", "3",
                   "-preset", "veryfast", "-crf", "15", "-video_track_timescale", "24000", str(target)]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
            try:
                for f in range(start * FPS, end * FPS):
                    t = f / FPS
                    subtitle = next(text for at, text in reversed(lines) if at <= t)
                    if ui:
                        operator.frame(t, subtitle)
                    else:
                        at = max(k for k in SCENES if k <= t)
                        page.evaluate(DECK, [SCENES[at], t, t-at, subtitle])
                    if errors:
                        raise RuntimeError(errors)
                    clip = dict(x=0, y=page.evaluate("window.scrollY") if ui else 0,
                                **page.viewport_size, scale=1920 / page.viewport_size["width"])
                    shot = session.send("Page.captureScreenshot", {"format": "jpeg", "quality": 96,
                                                                  "clip": clip, "optimizeForSpeed": True})
                    raw = b64decode(shot["data"])
                    marker = raw.index(b"\xff\xc0") + 5
                    if raw[marker:marker+4] != b"\x04\x38\x07\x80":
                        raise ValueError("Edge 未按 1920 × 1080 输出")
                    encoder.stdin.write(raw)
                    if f % (FPS * 10) == 0:
                        print("frame", t, flush=True)
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("视频编码失败")
        browser.close()
    return target


def record(args):
    if args.out.exists():
        raise FileExistsError(args.out)
    lines = cues()
    parts = [(20, 66), (0, 20), (66, 75), (75, 82), (82, 94), (94, 120), (120, 140), (140, 160), (160, 180)]
    with TemporaryDirectory(prefix="bomshift-film-") as tmp, service(args.python) as url:
        folder = Path(tmp)
        narrate(folder, lines, args.clips)
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = {a: pool.submit(render, args, folder, lines, url, a, b) for a, b in parts}
            files = [tasks[a].result() for a in sorted(tasks)]
        (folder / "clips.txt").write_text("".join(f"file '{f.name}'\n" for f in files), "utf8")
        subprocess.run([FFMPEG, "-v", "error", "-n", "-f", "concat", "-i", "clips.txt",
                        "-i", "voice.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "96k", "-af", "loudnorm=I=-16:TP=-1.5:LRA=7",
                        "-ar", "48000", "-t", "180", "-movflags", "+faststart",
                        "-metadata", f"comment={TOPIC} · 09 降本换料 · DEMO_SYNTHETIC",
                        str(args.out.resolve())], cwd=folder, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-voice", type=Path, help="仅导出 Windows 中文语音分句表")
    parser.add_argument("--page", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--browser", type=Path)
    parser.add_argument("--clips", type=Path, help="本机 Windows TTS 的分句 WAV 与 lines.json 所在目录")
    parser.add_argument("--python", type=Path, default=Path(sys.executable), help="已安装 bomshift 的 Python")
    options = parser.parse_args()
    if options.prepare_voice:
        options.prepare_voice.mkdir(parents=True, exist_ok=False)
        voice_plan(options.prepare_voice, cues())
    elif options.page and options.browser and options.out:
        record(options)
    else:
        parser.error("录制需要 --page、--browser 和 --out")
