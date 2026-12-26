"""Build the silent story with Edge and Playwright. MP4 also needs ffmpeg on PATH or imageio-ffmpeg."""
import argparse
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import threading

from playwright.sync_api import sync_playwright
from bomshift.ui.server import Workbench

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out/story-demo"
ASSETS = ROOT / "out/story-assets"
FRAMES = [4, 18, 31, 39, 46, 52, 82, 96, 104, 125, 146, 176]


def capture(browser, errors):
    page = browser.new_page(viewport={"width": 1190, "height": 940}, device_scale_factor=2)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto((ROOT / "out/v3-check/workbench.html").as_uri())
    images = {}

    def snap(name, selector):
        item = page.locator(selector)
        raw = item.screenshot(path=ASSETS / (name + ".jpg"), type="jpeg",
                              quality=96, animations="disabled")
        images[name] = "data:image/jpeg;base64," + base64.b64encode(raw).decode()

    def ready():
        page.wait_for_selector("#json:enabled")

    ready()
    # Only enlarge labels for filming. Keep the workbench geometry and data.
    page.add_style_tag(content="#plot svg text{font-size:13px} #verdicts span,#gates .badge{font-size:14px}")
    for n, expected in [(5, "60.43"), (500, "8.47"), (581, "163.02"), (1000, "236.47")]:
        page.fill("#qty", str(n))
        page.press("#qty", "Enter")
        page.wait_for_function("n => s.boards === n && !!current", arg=n, timeout=2500)
        ready()
        assert expected in page.inner_text("#metrics")
        snap("bill" + str(n), "#metrics")
        snap("curve" + str(n), "#plot")
    page.click('[data-case="case2"]')
    ready()
    snap("lights", "#verdicts")
    for ref, status in [("C1", "拒绝"), ("C2", "拒绝"), ("C3", "缺证")]:
        selector = f'#gates tr:has(td:first-child:text-is("{ref}")) .badge:text-is("{status}")'
        snap(ref, selector + " >> nth=0")
    page.click('[data-case="case3"]')
    ready()
    page.click("#g10")
    ready()
    snap("off", "#ecoPanel .flex")

    def focus_curves(names):
        page.evaluate("""visible => {
            const names = Object.keys(current.meta.curve.views[end].lines);
            document.querySelectorAll('#plot polygon,#plot polyline').forEach((el,i)=>{
                if(!visible.includes(names[Math.floor(i/2)])) el.style.visibility='hidden';
            });
        }""", names)

    focus_curves(["同封装"])
    snap("without", "#plot")
    page.click("#g10")
    ready()
    snap("on", "#ecoPanel .flex")
    snap("full", "#plot")
    assert "808" in page.inner_text("#plot")
    focus_curves(["同封装", "跨封装"])
    snap("pair", "#plot")
    page.click('[data-end="5000"]')
    ready()
    snap("wide", "#plot")

    # Same local server and upload path as bomshift ui. The quote is synthetic.
    base = ROOT / "examples/case1_passives_reversal"
    with Workbench(0) as app:
        threading.Thread(target=app.serve_forever, daemon=True).start()
        try:
            page.goto("http://" + app.address, wait_until="networkidle")
            page.wait_for_selector("#csv:enabled")
            page.click("#board")
            page.wait_for_selector("text=/INSUFFICIENT_EVIDENCE.*每板焊点数/ >> nth=0")
            page.fill("#joints", "24")
            page.wait_for_selector("#csv:enabled")
            page.click("#stepBom")
            page.set_input_files("#customBom", base / "bom.csv")
            page.set_input_files("#customQuote", {
                "name": "demo-quote.csv", "mimeType": "text/csv",
                "buffer": (b"LCSC,MPN,Brand,Price,MOQ,MPQ,Stock,source_type,captured_at\n"
                           b"C95001,DEMO-001,DemoSemi,1.00,10,10,50000,DEMO_SYNTHETIC,"
                           b"2026-12-22T10:00:00+08:00\n")})
            page.click("#custom summary")
            for key, name in [("constraints", "constraints"), ("catalog", "catalog_demo_v1"),
                              ("analysis", "analysis")]:
                page.set_input_files("#" + key, base / (name + ".json"))
            page.click("#runCustom")
            page.wait_for_selector("#custom", state="hidden")
            page.wait_for_selector("#csv:enabled")
            page.add_style_tag(content="#mix small,#scopePanel small{font-size:13px}")
            snap("board", "#scopePanel")
            snap("mix", "#mix")
            snap("custom", "#metrics")
            assert all(v in page.inner_text("#mix") for v in ("143.80", "63.82", "12.00"))
        finally:
            app.shutdown()
    page.close()
    return images


def read_lines():
    script = (ROOT / "docs/plain_demo_script.md").read_text(encoding="utf-8")
    lines = []
    for row in script.splitlines():
        if re.match(r"^\| \d", row):
            at, end, chapter, text, _ = map(str.strip, row.strip("|").split("|"))
            assert int(at) == (lines[-1]["end"] if lines else 0)
            assert len(re.findall("[一-龥]", text)) / 3.8 + 1 <= int(end) - int(at)
            lines.append(dict(at=int(at), end=int(end), chapter=chapter, text=text))
    assert len(lines) == 25 and lines[-1]["end"] == 180
    return lines


def seek(page, t):
    page.evaluate("""async t => {
        renderAt(t);
        await Promise.all([...document.images].map(im=>im.decode()));
    }""", t)


def check_layout(page, lines):
    for line in lines:
        seek(page, line["at"])
        issues = page.evaluate("""() => {
            const issues = [];
            const box = el => el.getBoundingClientRect();
            for(const el of document.querySelectorAll('header, nav, main, footer, main *, header *')){
                const r=box(el);
                if(r.left<0 || r.right>1920 || r.bottom>1080 ||
                   (!el.matches(".shot") && el.clientWidth && el.scrollWidth>el.clientWidth+2))
                    issues.push(el.outerHTML.slice(0,50));
            }
            for(const parent of document.querySelectorAll('main,.row,header,.cutout')){
                const rects=[...parent.children].map(box);
                for(let i=1;i<rects.length;i++)
                    if(rects[i].left<rects[i-1].right-1 && rects[i].top<rects[i-1].bottom-1)
                        issues.push(parent.className+' overlap');
            }
            if(box(document.querySelector('main').lastElementChild).bottom >
               box(document.querySelector('footer')).top) issues.push('subtitle');
            return issues;
        }""")
        if issues:
            raise ValueError((line["at"], issues))


def render_silent(page):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-y", "-loglevel", "error",
               "-f", "image2pipe", "-framerate", "24", "-vcodec", "mjpeg", "-i", "-",
               "-an", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", str(OUT / "video_silent.mp4")]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for frame in range(180 * 24):
            seek(page, frame / 24)
            encoder.stdin.write(page.screenshot(type="jpeg", quality=97))
    if encoder.returncode:
        raise subprocess.CalledProcessError(encoder.returncode, command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview-frames", action="store_true")
    parser.add_argument("--render-silent", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)
    lines = read_lines()
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        images = capture(browser, errors)
        template = Path(__file__).with_name("story_demo.html").read_text(encoding="utf-8")
        story = OUT / "story.html"
        data = json.dumps(dict(lines=lines, images=images), ensure_ascii=False)
        story.write_text(template.replace("/*DATA*/null", data), encoding="utf-8")
        (OUT / "lines.json").write_text(json.dumps(lines, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
        page = browser.new_page(viewport={"width": 1920, "height": 1080}, offline=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(story.as_uri())
        page.evaluate("loaded")
        check_layout(page, lines)
        if args.preview_frames:
            frames = OUT / "frames"
            frames.mkdir(exist_ok=True)
            for t in FRAMES:
                seek(page, t)
                page.screenshot(path=frames / f"{t:03}.jpg", quality=95)
        if args.render_silent:
            render_silent(page)
        browser.close()
    if errors:
        raise RuntimeError(errors)
    print(f"{story} | {len(lines)} cues checked | {len(images)} captures | no JS errors")


if __name__ == "__main__":
    main()
