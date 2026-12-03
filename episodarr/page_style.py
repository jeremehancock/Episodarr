"""The look shared by the /report and /health pages: light and dark, no scripts."""

# The browser-tab icon (episodarr/favicon.svg, served at /favicon.svg). Relative, like the pages' other
# links, so it still works when Episodarr sits behind a reverse proxy under a sub-path.
ICON_LINK = "<link rel='icon' type='image/svg+xml' href='favicon.svg'>"

STYLE = """
:root{color-scheme:light dark;--ok:#1a7f37;--look:#9a6700;--bad:#cf222e;--line:#8884;--soft:#8881}
body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:72rem;padding:0 1rem;line-height:1.45}
h1{margin-bottom:.25rem}h2{margin-top:2rem}
.box{border:2px solid var(--line);border-radius:.5rem;padding:1rem 1.25rem;margin:1rem 0}
.box.normal{border-color:var(--ok)}.box.look{border-color:var(--look)}.box.problem{border-color:var(--bad)}
.headline{font-size:1.3rem;font-weight:600;margin:0 0 .5rem}
.tag{display:inline-block;font-size:.8rem;font-weight:600;padding:0 .4rem;border-radius:.25rem;color:#fff}
.tag.normal{background:var(--ok)}.tag.off{background:#6e7781}.tag.look{background:var(--look)}.tag.problem{background:var(--bad)}
details{border:1px solid var(--line);border-radius:.4rem;padding:.5rem .75rem;margin:.5rem 0}
summary{cursor:pointer;font-weight:600}
table{border-collapse:collapse;width:100%;margin:.5rem 0}
td,th{border-bottom:1px solid var(--line);padding:.3rem .5rem;text-align:left;vertical-align:top}
th{background:var(--soft)}td.ep{white-space:nowrap;font-variant-numeric:tabular-nums}@media (min-width:48rem){td.nw{white-space:nowrap}}
.muted{opacity:.75}
.search{display:flex;gap:.5rem;margin:.75rem 0}.search input{flex:1;max-width:28rem;font:inherit;padding:.3rem .5rem}
.search button{font:inherit;padding:.3rem .8rem}.found{font-weight:600}
tr.hit td,li.hit{background:#d4a72c40}
"""
