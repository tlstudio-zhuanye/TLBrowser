# -*- coding: utf-8 -*-
"""把官网**首页**（仓库根 index.html）里浏览器条目的版本号 + 下载直链刷到指定版本。

背景：官网早已把各产品下载页合并进仓库根 `index.html`（SPA 数据驱动），
旧的 `llq.html` / `llq/` 全部下线，再改它只会 404、白忙。

本脚本只动 `PROJECTS` 里 `id: "browser"` 那一段：
  - `ver: "vX.Y.Z"`
  - `downloads` 两条：R2 直链 + GitHub Releases（蓝奏云会被直接顶掉）
  - `steps` 里「蓝奏云或 GitHub」的旧文案
  - `official` 若还是废弃的 `/llq/` 也顺手改成 `#/p/browser`

用法：
    python tools/sync_site_version.py 1.1.13            # 拉最新 → 改 → 推回去
    python tools/sync_site_version.py 1.1.13 --dry-run  # 只打印会改什么
    python tools/sync_site_version.py --check 1.1.13    # 只核对线上是不是这个版本

推完记得清 CDN（Cloudflare max-age=600）；设了环境变量 CF_TOKEN 会自动清。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

SITE_REPO = "tlstudioznb/tlstudio-site"
SITE_PATH = "index.html"
SITE_URL = "https://tlstudio.cn/"
ZONE_ID = "2d02a890563800f1712c1c599146e60b"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST_EXE = os.path.join(ROOT, "dist", "TLBrowser.exe")
GH = r"C:\Program Files\GitHub CLI\gh.exe"

R2_URL = "https://api.tlstudio.cn/dl/free/TLBrowser-v%s.exe"
GH_URL = ("https://github.com/tlstudio-zhuanye/TLBrowser/releases/download/"
          "v%s/TLBrowser.exe")


def log(msg: str = "") -> None:
    print(msg, flush=True)


def gh(*args: str) -> str:
    exe = GH if os.path.exists(GH) else "gh"
    r = subprocess.run([exe] + list(args), capture_output=True)
    if r.returncode != 0:
        raise SystemExit("gh 调用失败：%s\n%s" % (" ".join(args),
                                                 r.stderr.decode("utf-8", "replace")[:400]))
    return r.stdout.decode("utf-8", "replace")


def fetch() -> tuple[str, str]:
    """返回 (根 index.html 文本, 当前 sha)。"""
    data = json.loads(gh("api", "repos/%s/contents/%s" % (SITE_REPO, SITE_PATH)))
    raw = base64.b64decode(data["content"])
    return raw.decode("utf-8"), data["sha"]


def browser_block(text: str) -> tuple[int, int]:
    """定位 `id: "browser"` 产品对象在文本里的 [start, end)。"""
    m = re.search(r'\n\s*\{\s*\n\s*id:\s*"browser"', text)
    if not m:
        raise SystemExit("官网首页里没找到浏览器条目（id: \"browser\"）——页面结构变了？")
    start = m.start()
    nxt = re.search(r'\n\s*\{\s*\n\s*id:\s*"', text[m.end():])
    end = m.end() + nxt.start() if nxt else len(text)
    return start, end


def patch(text: str, ver: str) -> tuple[str, list[str]]:
    """返回 (新文本, 改动说明)。只动 browser 那一段，不碰其他产品。"""
    s, e = browser_block(text)
    blk = text[s:e]
    changes: list[str] = []

    def sub(pattern: str, repl: str, label: str, count: int = 1) -> None:
        nonlocal blk
        new, n = re.subn(pattern, repl, blk, count=count)
        if n:
            changes.append("%s ×%d" % (label, n))
            blk = new

    # 1) 版本号
    sub(r'ver:\s*"v[^"]+"', 'ver: "v%s"' % ver, "版本号")

    # 2) downloads：整段重建（两条固定：R2 直链 + GitHub）
    new_dl = (
        'downloads: [\n'
        '      { name: "直链下载", note: "R2 极速直链 · 无需提取码 · 支持断点续传", '
        'url: "%s" },\n'
        '      { name: "GitHub Releases", note: "海外 / 可访问 GitHub", '
        'url: "%s" }\n'
        '    ]' % (R2_URL % ver, GH_URL % ver)
    )
    new_blk, n = re.subn(r'downloads:\s*\[[^\]]*\]', new_dl, blk, count=1)
    if n:
        if new_blk != blk:
            changes.append("下载两条（R2 + GitHub）")
        blk = new_blk
    else:
        raise SystemExit("浏览器条目里没找到 downloads 数组")

    # 3) 步骤文案里的蓝奏云
    if "蓝奏云" in blk:
        blk = blk.replace("蓝奏云或 GitHub", "R2 直链或 GitHub")
        changes.append("步骤文案去掉蓝奏云")

    # 4) 废弃的官方页
    if 'official: "https://tlstudio.cn/llq/"' in blk:
        blk = blk.replace('official: "https://tlstudio.cn/llq/"',
                          'official: "https://tlstudio.cn/#/p/browser"')
        changes.append("official 改 hash 路由")

    return text[:s] + blk + text[e:], changes


def purge_cdn() -> None:
    tok = os.environ.get("CF_TOKEN", "").strip()
    if not tok:
        log("（未设 CF_TOKEN，跳过清 CDN；线上可能延迟最多 10 分钟）")
        return
    body = json.dumps({"files": [SITE_URL, SITE_URL + SITE_PATH]}).encode()
    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/zones/%s/purge_cache" % ZONE_ID,
        data=body, method="POST",
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            log("清 CDN：%s" % r.read().decode("utf-8", "replace")[:120])
    except Exception as ex:
        log("清 CDN 失败：%s" % ex)


def online_snippet() -> str:
    req = urllib.request.Request(SITE_URL + "?cb=%d" % int(time.time()),
                                 headers={"User-Agent": "Mozilla/5.0 Chrome/126.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("version", nargs="?", help="目标版本，如 1.1.13")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    ver = (args.version or "").lstrip("vV")
    if not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        raise SystemExit("版本号写成 1.1.13 这种三段式")

    if args.check:
        txt = online_snippet()
        s, e = browser_block(txt)
        blk = txt[s:e]
        ok = ('ver: "v%s"' % ver) in blk and (R2_URL % ver) in blk and "lanzoul" not in blk
        log("线上版本号：%s" % (re.search(r'ver:\s*"(v[^"]+)"', blk) or [None, "?"])[1])
        log("R2 直链：%s" % ((R2_URL % ver) in blk))
        log("蓝奏云残留：%s" % ("lanzoul" in blk))
        log("结论：%s" % ("OK" if ok else "不一致"))
        return 0 if ok else 1

    text, sha = fetch()
    new_text, changes = patch(text, ver)
    if not changes:
        log("已经是最新，无需改动")
        return 0
    for c in changes:
        log("  改动：" + c)
    if args.dry_run:
        log("[dry-run] 不会提交")
        return 0

    tmp = os.path.join(ROOT, "_site_payload.json")
    payload = {"message": "chore(site): 浏览器条目 -> v%s（R2 直链）" % ver,
               "content": base64.b64encode(new_text.encode("utf-8")).decode("ascii"),
               "sha": sha}
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    try:
        out = gh("api", "-X", "PUT", "repos/%s/contents/%s" % (SITE_REPO, SITE_PATH),
                 "--input", tmp)
        res = json.loads(out)
        log("已提交 %s" % res["commit"]["sha"][:12])
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    purge_cdn()
    return 0


if __name__ == "__main__":
    sys.exit(main())
