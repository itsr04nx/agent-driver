from playwright.sync_api import sync_playwright
import os, re, time, sys, json

PROFILE = "/config/agent-driver/profiles/chromium-teams-inject"
TARGET = os.environ["TARGET_CHAT"]
LABEL = os.environ.get("LABEL", "interview")
DOWNLOADS = "/config/Downloads"
raw = open("/config/agent-driver/scripts/sharepoint_transcript_downloader.user.js", "r", encoding="utf-8").read()
wrapped = """(() => {
  if (!/^https:\\/\\/[^/]+\\.sharepoint\\.com\\/.*\\/stream\\.aspx/i.test(location.href)) return;
  function run() {
    try {
%s
    } catch(e) { window.__tm_err = String(e && e.stack || e); }
    setInterval(()=>{ try { if (document.body) { const d=document.createElement('span'); d.style.display='none'; document.body.appendChild(d); d.remove(); } } catch(e) {} }, 2000);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run, {once:true});
  else run();
})();""" % raw


def expand_chats_section(page):
    return page.evaluate(
        r"""() => {
      const c = [...document.querySelectorAll('[role="treeitem"]')].find(x =>
        (x.innerText || '').trim().split(/\r?\n/)[0].trim() === 'Chats'
      );
      if (!c) return {found: false};
      const exp = c.getAttribute('aria-expanded');
      if (exp === 'false') {
        c.click();
        return {found: true, clicked: true};
      }
      return {found: true, clicked: false, exp};
    }"""
    )


def js_select(page, target):
    return page.evaluate(
        r"""(target) => {
      const items = [...document.querySelectorAll('[role="treeitem"]')];
      const matches = items.filter(x => {
        const txt = (x.innerText || '').trim();
        if (!txt || txt.startsWith('Chats\n')) return false;
        const firstLine = txt.split(/\r?\n/)[0].trim().toLowerCase();
        return firstLine.includes(target.toLowerCase());
      });
      if (!matches.length) {
        const seeMore = [...document.querySelectorAll('button, [role="treeitem"]')].find(b => /^see more$/i.test((b.innerText||'').trim()));
        if (seeMore) seeMore.click();
        document.querySelectorAll('[role="tree"]').forEach(el => {
          if (el.scrollHeight > el.clientHeight + 20) el.scrollTop += 400;
        });
        return {found: false, count: items.length, sample: items.slice(0, 8).map(x => (x.innerText||'').split(/\r?\n/)[0].trim())};
      }
      matches.sort((a, b) => (a.innerText||'').length - (b.innerText||'').length);
      const e = matches[0];
      e.scrollIntoView();
      const r = e.getBoundingClientRect();
      const x = r.x + r.width / 2, y = r.y + r.height / 2;
      const ev = t => t.startsWith('pointer')
        ? new PointerEvent(t, {bubbles: true, clientX: x, clientY: y, pointerId: 1})
        : new MouseEvent(t, {bubbles: true, clientX: x, clientY: y});
      e.click();
      for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) e.dispatchEvent(ev(t));
      return {found: true, text: (e.innerText || '').trim().slice(0, 120)};
    }""",
        target,
    )


def find_watch(page):
    return page.evaluate(
        """() => {
      const all=[...document.querySelectorAll('button,[role="button"],a')];
      const e=all.find(x=>/Watch in browser/i.test((x.innerText||'').trim()));
      if(!e) return null;
      const r=e.getBoundingClientRect();
      return {x:r.x,y:r.y,w:r.width,h:r.height,cx:r.x+r.width/2,cy:r.y+r.height/2};
    }"""
    )


def download_one(ctx, page, target: str) -> str:
    sel = {"found": False}
    for _ in range(15):
        expand_chats_section(page)
        page.wait_for_timeout(1000)
        sel = js_select(page, target)
        if sel.get("found"):
            break
    print("selected", target, sel, flush=True)
    if not sel.get("found"):
        raise RuntimeError(f"Could not find Teams chat for {target!r}: {sel}")
    parts = target.split()
    key = parts[2] if len(parts) > 2 else target[:12]
    for _ in range(15):
        page.wait_for_timeout(600)
        hdr = page.evaluate("()=>document.querySelector('h1,h2,[data-tid*=title]')?.innerText||''")
        if key.lower() in (page.title() + " " + hdr).lower():
            break
    print("title", page.title(), flush=True)
    watch = find_watch(page)
    if not watch:
        rec = page.evaluate(
            """() => { const e=[...document.querySelectorAll('button,[role="button"],a')].find(x=>/View recap/i.test((x.innerText||'').trim())); if(!e) return null; e.click(); return true; }"""
        )
        print("clicked view recap?", rec, flush=True)
        for _ in range(14):
            page.wait_for_timeout(1500)
            watch = find_watch(page)
            if watch:
                break
    print("watch", watch, flush=True)
    if not watch:
        raise RuntimeError(f"NO WATCH button for {target!r}")
    with ctx.expect_page(timeout=15000) as pinfo:
        page.mouse.click(watch["cx"], watch["cy"])
    stream = pinfo.value
    try:
        print("opened stream page:", stream.url[:220], flush=True)
        found = False
        for i in range(35):
            stream.wait_for_timeout(2000)
            try:
                info = stream.evaluate(
                    """() => ({url:location.href.slice(0,180),n:(document.body.innerText||'').length,gfi:typeof g_fileInfo,our:[...document.querySelectorAll('button')].map(b=>(b.innerText||'').trim()).filter(t=>/Download Text|Download VTT/.test(t)),err:window.__tm_err||null})"""
                )
            except Exception as e:
                info = {"err": str(e)[:200]}
            print("stream t=", (i + 1) * 2, json.dumps(info)[:500], flush=True)
            if info.get("our"):
                found = True
                break
        if not found:
            raise RuntimeError(f"NO DOWNLOAD BUTTONS for {target!r}")
        print("clicking Download Text", flush=True)
        with stream.expect_download(timeout=90000) as dinfo:
            stream.evaluate(
                """() => {
              const b = [...document.querySelectorAll('button')].find(x => (x.innerText||'').trim() === 'Download Text');
              if (!b) throw new Error('Download Text button missing');
              b.click();
            }"""
            )
        dl = dinfo.value
        fn = dl.suggested_filename
        dest = os.path.join(DOWNLOADS, fn)
        dl.save_as(dest)
        print("SAVED", dest, os.path.getsize(dest), flush=True)
        return dest
    finally:
        try:
            stream.close()
        except Exception:
            pass


def main():
    targets = [t.strip() for t in TARGET.split(";;") if t.strip()]
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE,
            headless=True,
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
            downloads_path=DOWNLOADS,
        )
        ctx.add_init_script(wrapped)
        try:
            page = ctx.pages[0]
            print("goto teams", LABEL, flush=True)
            page.goto("https://teams.cloud.microsoft/", wait_until="domcontentloaded", timeout=60000)
            for i in range(25):
                page.wait_for_timeout(3000)
                try:
                    info = page.evaluate(
                        """() => ({t:document.title,n:(document.body.innerText||'').length,items:document.querySelectorAll('[role="treeitem"]').length})"""
                    )
                except Exception as e:
                    info = {"err": str(e)[:100]}
                print("load", (i + 1) * 3, info, flush=True)
                if info.get("n", 0) > 1000 and info.get("items", 0) > 10:
                    break
            for tgt in targets:
                download_one(ctx, page, tgt)
        finally:
            try:
                ctx.close()
            except Exception as e:
                print("close err", str(e)[:200], flush=True)


if __name__ == "__main__":
    main()
