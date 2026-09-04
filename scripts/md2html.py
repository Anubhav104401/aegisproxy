"""Convert AegisProxy's markdown docs into standalone, styled HTML.

Self-contained by design: CSS and JS are inlined, so the output opens from
file:// with no network and no CDN. That matters for a reference document
you want to read on a plane or behind a corporate proxy.

    python md2html.py <file.md> [file2.md ...]

Writes <file>.html next to each input.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import markdown
from pygments.formatters import HtmlFormatter

CSS = """
:root {
  --bg:#ffffff; --bg-2:#f6f8fa; --bg-3:#eef1f4;
  --text:#1f2328; --text-2:#59636e; --text-3:#818b98;
  --border:#d1d9e0; --accent:#0969da; --accent-soft:rgba(9,105,218,.09);
  --ok:#1a7f37; --warn:#9a6700; --danger:#cf222e;
  --sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  --mono:"Cascadia Code",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --sidebar:320px;
}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){
  --bg:#0d1117; --bg-2:#161b22; --bg-3:#21262d;
  --text:#e6edf3; --text-2:#9198a1; --text-3:#6e7681;
  --border:#30363d; --accent:#4493f8; --accent-soft:rgba(68,147,248,.13);
  --ok:#3fb950; --warn:#d29922; --danger:#f85149;
}}
:root[data-theme=dark]{
  --bg:#0d1117; --bg-2:#161b22; --bg-3:#21262d;
  --text:#e6edf3; --text-2:#9198a1; --text-3:#6e7681;
  --border:#30363d; --accent:#4493f8; --accent-soft:rgba(68,147,248,.13);
  --ok:#3fb950; --warn:#d29922; --danger:#f85149;
}
*,*::before,*::after{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font-family:var(--sans);
     font-size:15.5px;line-height:1.65;-webkit-font-smoothing:antialiased}

/* ---- layout ---- */
.shell{display:grid;grid-template-columns:var(--sidebar) minmax(0,1fr);min-height:100vh}
.side{position:sticky;top:0;height:100vh;overflow-y:auto;background:var(--bg-2);
      border-right:1px solid var(--border);padding:18px 0}
.side-head{padding:0 18px 12px;border-bottom:1px solid var(--border);margin-bottom:10px}
.side-head .name{font-weight:650;font-size:14px;letter-spacing:-.01em}
.side-head .meta{font-size:11.5px;color:var(--text-3);margin-top:3px;font-family:var(--mono)}
#q{width:calc(100% - 36px);margin:10px 18px 6px;padding:7px 10px;font-size:13px;
   border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text)}
#q:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.toc a{display:block;padding:4px 18px;color:var(--text-2);text-decoration:none;
       font-size:13px;border-left:2px solid transparent;line-height:1.4}
.toc a:hover{color:var(--text);background:var(--bg-3)}
.toc a.h1{font-weight:650;color:var(--text);margin-top:10px;font-size:13.5px}
.toc a.h2{padding-left:30px}
.toc a.h3{padding-left:44px;font-size:12.5px;color:var(--text-3)}
.toc a.active{color:var(--accent);border-left-color:var(--accent);background:var(--accent-soft)}
.toc a.hide{display:none}

main{padding:44px 56px 140px;max-width:1080px;min-width:0}
.topbar{position:fixed;top:14px;right:20px;display:flex;gap:8px;z-index:20}
.topbar button{border:1px solid var(--border);background:var(--bg-2);color:var(--text-2);
  border-radius:6px;padding:6px 11px;font-size:12.5px;cursor:pointer;font-family:var(--sans)}
.topbar button:hover{color:var(--text);border-color:var(--text-3)}

/* ---- typography ---- */
h1,h2,h3,h4{line-height:1.28;margin:1.9em 0 .6em;font-weight:640;letter-spacing:-.015em;scroll-margin-top:24px}
h1{font-size:2.05em;padding-bottom:.3em;border-bottom:1px solid var(--border);margin-top:1.1em}
h2{font-size:1.5em;padding-bottom:.28em;border-bottom:1px solid var(--border)}
h3{font-size:1.2em}
h4{font-size:1.02em;color:var(--text-2)}
h1:first-child{margin-top:0}
p{margin:0 0 1em}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
hr{border:0;border-top:1px solid var(--border);margin:2.4em 0}
blockquote{margin:0 0 1em;padding:.35em 1em;border-left:4px solid var(--border);color:var(--text-2)}
ul,ol{margin:0 0 1em;padding-left:1.7em}
li{margin:.28em 0}
strong{font-weight:640;color:var(--text)}

/* ---- code ---- */
code{font-family:var(--mono);font-size:.855em;background:var(--bg-3);
     padding:.18em .38em;border-radius:5px}
pre{background:var(--bg-2);border:1px solid var(--border);border-radius:8px;
    padding:14px 16px;overflow-x:auto;margin:0 0 1.15em;line-height:1.5}
pre code{background:none;padding:0;font-size:12.9px}
.codehilite{background:var(--bg-2);border:1px solid var(--border);border-radius:8px;
            margin:0 0 1.15em;overflow-x:auto}
.codehilite pre{border:0;margin:0;background:none}

/* ---- tables: the whole point of these docs ---- */
.tw{overflow-x:auto;margin:0 0 1.3em;border:1px solid var(--border);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:13.8px}
th,td{padding:8px 13px;border-bottom:1px solid var(--border);text-align:left;vertical-align:top}
th{background:var(--bg-2);font-weight:640;white-space:nowrap;position:sticky;top:0;z-index:1}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover{background:var(--bg-2)}
td code,th code{white-space:nowrap}

/* ---- callouts driven by the emoji markers in the source ---- */
.cal{border-left:3px solid var(--border);background:var(--bg-2);
     padding:11px 15px;border-radius:0 8px 8px 0;margin:0 0 1.15em}
.cal.key{border-left-color:var(--accent);background:var(--accent-soft)}
.cal.warn{border-left-color:var(--warn);background:color-mix(in srgb,var(--warn) 9%,transparent)}
.cal.find{border-left-color:var(--danger);background:color-mix(in srgb,var(--danger) 8%,transparent)}
.cal p:last-child{margin-bottom:0}

@media (max-width:1000px){
  .shell{grid-template-columns:1fr}
  .side{position:static;height:auto;max-height:none;border-right:0;border-bottom:1px solid var(--border)}
  main{padding:26px 20px 90px}
}
@media print{.side,.topbar{display:none}.shell{display:block}main{padding:0;max-width:none}}
"""

JS = """
const root=document.documentElement;
try{const t=localStorage.getItem('md.theme');if(t)root.setAttribute('data-theme',t);}catch(e){}
document.getElementById('theme').onclick=()=>{
  const cur=root.getAttribute('data-theme');
  const next=cur==='dark'?'light':cur==='light'?'dark':
    (matchMedia('(prefers-color-scheme: dark)').matches?'light':'dark');
  root.setAttribute('data-theme',next);
  try{localStorage.setItem('md.theme',next);}catch(e){}
};
document.getElementById('top').onclick=()=>scrollTo({top:0,behavior:'smooth'});

/* filter the contents list */
const q=document.getElementById('q'), links=[...document.querySelectorAll('.toc a')];
q.addEventListener('input',()=>{
  const v=q.value.toLowerCase().trim();
  links.forEach(a=>a.classList.toggle('hide', v && !a.textContent.toLowerCase().includes(v)));
});
document.addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&e.key==='k'){e.preventDefault();q.focus();q.select();}
  if(e.key==='Escape'&&document.activeElement===q){q.value='';q.dispatchEvent(new Event('input'));q.blur();}
});

/* highlight the section you're reading */
const heads=[...document.querySelectorAll('main h1[id],main h2[id],main h3[id]')];
const byId=new Map(links.map(a=>[a.getAttribute('href').slice(1),a]));
const io=new IntersectionObserver(es=>{
  es.forEach(en=>{
    if(!en.isIntersecting)return;
    links.forEach(a=>a.classList.remove('active'));
    const a=byId.get(en.target.id);
    if(a){a.classList.add('active');
      const r=a.getBoundingClientRect(), s=document.querySelector('.side').getBoundingClientRect();
      if(r.top<s.top||r.bottom>s.bottom)a.scrollIntoView({block:'nearest'});}
  });
},{rootMargin:'0px 0px -78% 0px'});
heads.forEach(h=>io.observe(h));
"""

PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{title}</title>
<style>{css}</style>
</head><body>
<div class="topbar">
  <button id="top" title="Back to top">Top</button>
  <button id="theme" title="Toggle theme">Theme</button>
</div>
<div class="shell">
  <aside class="side">
    <div class="side-head">
      <div class="name">{title}</div>
      <div class="meta">{meta}</div>
    </div>
    <input id="q" type="search" placeholder="Filter sections   (Ctrl+K)" autocomplete="off">
    <nav class="toc">{toc}</nav>
  </aside>
  <main>{body}</main>
</div>
<script>{js}</script>
</body></html>"""

# Emoji markers used throughout the docs, mapped to a callout style.
MARKERS = ((("\U0001F511",), "key"), (("⚠",), "warn"), (("\U0001F4CC",), "find"))


def slugify(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"[\s_]+", "-", s) or "section"


def build_toc(body: str) -> str:
    """Build the sidebar from the headings the converter already anchored."""
    out = []
    for level, anchor, inner in re.findall(
        r'<h([123]) id="([^"]+)">(.*?)</h[123]>', body, re.S
    ):
        label = html.unescape(re.sub(r"<[^>]+>", "", inner)).strip()
        if not label:
            continue
        out.append(f'<a class="h{level}" href="#{anchor}">{html.escape(label)}</a>')
    return "\n".join(out)


def wrap_tables(body: str) -> str:
    """Tables need their own scroll container; these documents are wide."""
    return body.replace("<table>", '<div class="tw"><table>').replace(
        "</table>", "</table></div>"
    )


def style_callouts(body: str) -> str:
    """Turn paragraphs that begin with a marker emoji into styled callouts."""
    def repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        head = inner[:12]
        for chars, kind in MARKERS:
            if any(c in head for c in chars):
                return f'<div class="cal {kind}"><p>{inner}</p></div>'
        return m.group(0)

    return re.sub(r"<p>(.*?)</p>", repl, body, flags=re.S)


def convert(path: Path) -> Path:
    text = path.read_text(encoding="utf-8")
    md = markdown.Markdown(
        extensions=["tables", "fenced_code", "codehilite", "toc", "sane_lists", "attr_list"],
        extension_configs={
            "codehilite": {"guess_lang": False, "noclasses": False},
            "toc": {"slugify": lambda v, sep: slugify(v)},
        },
    )
    body = md.convert(text)
    body = wrap_tables(body)
    body = style_callouts(body)

    words = len(text.split())
    lines = text.count("\n") + 1
    meta = f"{lines:,} lines · {words:,} words"

    out = path.with_suffix(".html")
    out.write_text(
        PAGE.format(
            title=path.stem.replace("_", " ").title(),
            meta=meta,
            css=CSS + HtmlFormatter(style="default").get_style_defs(".codehilite"),
            js=JS,
            toc=build_toc(body),
            body=body,
        ),
        encoding="utf-8",
    )
    return out


def main() -> None:
    targets = [Path(a) for a in sys.argv[1:]]
    if not targets:
        raise SystemExit("usage: python md2html.py <file.md> [...]")
    for path in targets:
        if not path.exists():
            print(f"  skip (missing): {path}")
            continue
        out = convert(path)
        print(f"  {path.name}  ->  {out.name}   ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
