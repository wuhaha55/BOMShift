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

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FPS = 24
TOPIC = "#嘉立创EDA AI生态热身赛"


def cues():
    script = (ROOT / "docs/demo_script.md").read_text("utf8")
    items = [(int(m) * 60 + int(s), text) for m, s, text in re.findall(
        r"^\| (\d\d):(\d\d) \| [^|]+ \| ([^|]+) \|$", script, re.M)]
    if len(set(text for _, text in items)) != len(items) or any(a[0] >= b[0] for a, b in zip(items, items[1:])):
        raise ValueError("字幕重复或时间轴未递增")
    if TOPIC not in script or not items or items[0][0] != 0 or items[-1][0] >= 180:
        raise ValueError("分镜或话题缺失")
    return items


# Keep the screen copy numeric. Spell out decimals and designators for SAPI.
PRONOUNCE = {
    "143.80": "一百四十三块八毛", "63.82": "六十三块八毛二", "1626": "一千六百二十六",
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
SCENES = {0: 0, 165: 14}
PARTS = [(0, 10), (10, 165), (165, 180)]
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
  layer.innerHTML='<div style="position:absolute;bottom:0;left:0;right:0;height:64px;background:#0B1220;color:#F1F5F9;display:flex;align-items:center;padding:0 52px;gap:20px;font:500 19px var(--sans)"><span style="height:24px;border-left:3px solid #3B82F6"></span><span></span><time style="margin-left:auto;font:15px var(--mono)"></time><i style="position:absolute;bottom:0;left:0;height:3px;background:#3B82F6"></i></div><svg style="position:absolute;filter:drop-shadow(0 2px 3px #0B12204D)" width="64" height="64"><circle cx="37" cy="36" r="9" fill="none" stroke="#2563EB" stroke-width="1.6"/></svg>';
  document.body.append(layer);
 }
 const modal=document.querySelector('dialog[open]')?.id||'';
 if(modal!==layer.modal){
  if(layer.matches(':popover-open'))layer.hidePopover();
  layer.showPopover();layer.modal=modal;
 }
 const svg=layer.querySelector('svg');
 svg.style.left=x-30+'px';svg.style.top=y-30+'px';
 layer.querySelector('circle').setAttribute('r',down?6:9);

 layer.querySelector('span+span').textContent=text;
 layer.querySelector('time').textContent='0'+Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0')+' / 03:00';
 layer.querySelector('i').style.width=t/1.8+'%';
 if(document.querySelector('#results').hidden)throw Error('workbench');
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
        case = ROOT / "examples/case1_passives_reversal"
        quote = dict(name="demo-quote.csv", mimeType="text/csv", buffer=(
            b"LCSC,MPN,Brand,Price,MOQ,MPQ,Stock,source_type,captured_at\n"
            b"C95001,DEMO-001,DemoSemi,1.00,10,10,50000,DEMO_SYNTHETIC,2026-12-22T10:00:00+08:00\n"))
        self.files = {"#customBom": case / "bom.csv", "#customQuote": quote, "#quoteFile": quote,
                      "#catalog": case / "catalog_demo_v1.json", "#constraints": case / "constraints.json",
                      "#analysis": case / "analysis.json"}
        self.actions = {
            10: (".start", 0), 13: ("#stepQty", 1), 17: ("#slider", 0),
            19: ("drag", 50), 25: ("drag", 500), 31: ("drag", 581), 38: ("drag", 1000),
            44: ('[data-case="case3"]', 1), 48: ("#g10", 1), 52: ('[data-end="5000"]', 1),
            57: ("#g10", 1), 62: ("#plot", 0), 66: ('[data-n="5"]', 1),
            69: ("#stepBom", 1), 73: ("#customBom", 2), 77: ("#customQuote", 2),
            81: ("#custom summary", 1), 84: ("#catalog", 2), 87: ("#constraints", 2),
            90: ("#analysis", 2), 94: ("#runCustom", 1), 99: ("#board", 1),
            103: ("#joints", 3), 108: ("#metrics", 0), 113: ("#mix", 0),
            118: ("#stepAudit", 1), 121: ("#gates tr:first-child", 0), 124: ("scroll", "top"),
            127: ("#board", 1), 130: ('[data-case="case2"]', 1), 134: ("scroll", ".audit"),
            137: ("#gates tr:nth-child(3)", 0), 141: ("scroll", "top"),
            144: ('[data-dialog="import"]', 1), 148: ("#quoteFile", 2), 152: ("#convert", 1),
            156: ("#useQuote", 1), 160: ("#customQuote", 0),
        }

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
                if p.locator("dialog[open]").count():
                    p.locator(sel).first.scroll_into_view_if_needed()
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
                    elif sel == "#runCustom":
                        p.locator("#custom").wait_for(state="hidden")
                    elif sel == "#stepAudit":
                        expect(p.locator("#gates tr").first).to_be_in_viewport()
                    wait(p)
                elif value == 2:
                    p.locator(sel).set_input_files(self.files[sel])
                elif value == 3:
                    p.locator(sel).fill("24")
                    wait(p)
                self.done = True
                checks = {48: "!s.g10", 57: "s.g10", 69: "document.querySelector('#custom').open",
                          94: "s.case==='custom' && s.boards===5",
                          103: "['143.80','63.82'].every(v=>document.querySelector('#mix').innerText.includes(v))",
                          130: "document.querySelectorAll('#gates .stop').length===4",
                          156: "document.querySelector('#custom').open && document.querySelector('#customQuote').files[0]===document.querySelector('#quoteFile').files[0]"}
                if start in checks and not p.evaluate(checks[start]):
                    raise ValueError(f"操作未生效 {start}: {p.locator('#error').inner_text()}")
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
    ui = live = start == 10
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
        if args.dry_run:
            for second in range(start, end):
                caption = next(text for at, text in reversed(lines) if at <= second)
                if ui:
                    operator.frame(second, caption)
                else:
                    page.evaluate(DECK, [SCENES[start], second, second-start, caption])
                if errors:
                    raise RuntimeError(errors)
            print("dry-run", start, end, "PASS")
            browser.close()
            return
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
    lines = cues()
    if args.dry_run:
        with service(args.python) as url:
            for start, end in PARTS:
                render(args, args.page.parent, lines, url, start, end)
        return
    if args.out.exists():
        raise FileExistsError(args.out)
    global FFMPEG
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
    with TemporaryDirectory(prefix="bomshift-film-") as tmp, service(args.python) as url:
        folder = Path(tmp)
        narrate(folder, lines, args.clips)
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = {a: pool.submit(render, args, folder, lines, url, a, b) for a, b in PARTS}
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
    parser.add_argument("--dry-run", action="store_true", help="用 Edge 逐秒走查，不合成音视频")
    parser.add_argument("--page", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--browser", type=Path)
    parser.add_argument("--clips", type=Path, help="本机 Windows TTS 的分句 WAV 与 lines.json 所在目录")
    parser.add_argument("--python", type=Path, default=Path(sys.executable), help="已安装 bomshift 的 Python")
    options = parser.parse_args()
    if options.prepare_voice:
        options.prepare_voice.mkdir(parents=True, exist_ok=False)
        voice_plan(options.prepare_voice, cues())
    elif options.page and options.browser and (options.out or options.dry_run):
        record(options)
    else:
        parser.error("录制需要 --page、--browser 和 --out")
