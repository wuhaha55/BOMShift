"""Replay every offline result against the Python build digests in a local browser."""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

VERIFY = """async key=>{
 const pack=config.packed[key],curve=offlineCurve(pack);
 const parts=curve?[JSON.stringify(curve.views)]:[];
 for(let n=1;n<=5000;n++){
  const r=offlineResult(pack,n);
  const amounts=Object.entries(r.costs).map(([name,q])=>[name,q.total_cny,...components.map(([,k])=>q[k])]);
  parts.push(JSON.stringify([amounts,r.savings_cny,r.selected,r.recommended_plan,r.checks,r.warnings,r.eco]));
 }
 const bytes=new TextEncoder().encode(parts.join(''));
 const hash=await crypto.subtle.digest('SHA-256',bytes);
 return Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join('');
}"""


def verify(html, proofs, browser):
    expected = json.loads(proofs.read_bytes())
    if len(expected) != 13 or html.stat().st_size >= 300000:
        raise ValueError("场景数或体积不符合要求")
    with sync_playwright() as pw:
        client = pw.chromium.launch(executable_path=str(browser), headless=True)
        page = client.new_page()
        page.goto(html.resolve().as_uri())
        page.locator("#json:enabled").wait_for()
        actual = {}
        for key, digest in expected.items():
            actual[key] = page.evaluate(VERIFY, key)
            print(key, "PASS" if actual[key] == digest else "FAIL", flush=True)
        client.close()
        if actual != expected:
            raise ValueError("工作台与 Python 不一致")
        print(f"{len(actual) * 5000} batches verified, {html.stat().st_size} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--page", type=Path, required=True)
    parser.add_argument("--proofs", type=Path, required=True)
    parser.add_argument("--browser", type=Path, required=True)
    args = parser.parse_args()
    verify(args.page, args.proofs, args.browser)
