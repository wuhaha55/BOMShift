"""用本机浏览器渲染固定分镜，生成 180 秒无声字幕版。仅供制片环境。"""

import argparse
from pathlib import Path
import subprocess

import imageio_ffmpeg
from playwright.sync_api import sync_playwright


def record(page_path, output, executable):
    if output.exists():
        raise FileExistsError(output)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(executable), headless=True,
                                     args=["--disable-background-networking", "--disable-sync"])
        page = browser.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=1.5)
        page.set_default_timeout(10000)
        page.route("https://**/*", lambda route: route.abort())
        page.route("http://**/*", lambda route: route.abort())
        page.goto(page_path.resolve().as_uri())
        page.evaluate("document.body.classList.add('record')")
        page.evaluate("document.fonts.ready")
        args = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-n", "-f", "image2pipe",
                "-framerate", "1", "-vcodec", "png", "-i", "-", "-an", "-vf", "fps=24,format=yuv420p",
                "-c:v", "libx264", "-threads", "4", "-preset", "veryfast", "-crf", "16",
                "-movflags", "+faststart", str(output)]
        with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
            for second in range(180):
                page.evaluate("t=>show(t)", second)
                fits = page.evaluate("""() => {
                    const box = document.querySelector('section').getBoundingClientRect();
                    return [...document.querySelectorAll('section>*')].every(e=>{
                       const r=e.getBoundingClientRect();
                       return r.top>=box.top-1 && r.bottom<=box.bottom+1 && r.right<=box.right+1
                    }) && document.querySelector('.caption').scrollHeight<=83;
                }""")
                if not fits:
                    raise ValueError(f"第 {second} 秒画面溢出")
                encoder.stdin.write(page.screenshot())
            encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("视频编码失败")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--page", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--browser", type=Path, required=True)
    args = parser.parse_args()
    record(args.page, args.out, args.browser)
