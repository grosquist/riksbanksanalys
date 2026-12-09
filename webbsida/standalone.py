import csv, json, glob, os, re
D = {os.path.basename(f)[:-4]: list(csv.DictReader(open(f))) for f in glob.glob('data/*.csv')}
D['path_revision'] = json.load(open('data/path_revision.json'))['rows']
page = open('index.html').read().replace('var tonen den högsta sedan 2023', 'var tonen den högsta sedan sommaren 2022')
page = re.sub(r'<meta name="dash-[^>]*>\n', '', page)
d3 = open('/tmp/harn/node_modules/d3/dist/d3.min.js').read()
runtime = r'''
window.__D = DATA; window.__draws = {}; window.__calcs = {};
window.dash = {
  colors: ['var(--c0)', 'var(--c1)', 'var(--c2)'],
  data(id) {
    const c = __calcs[id]; if (c) return {status: 'ok', data: c.fn(...c.inputs.map((i) => this.data(i).data))};
    const d = __D[id]; return d ? {status: 'ok', data: d} : {status: 'error', data: []};
  },
  calc(id, o) { __calcs[id] = o; }, loader() {}, onData(fn) { fn(); },
  draw(name, fn) { if (fn) { __draws[name] = fn; return; } document.querySelectorAll('[data-draw="' + name + '"]').forEach((el) => __draws[name](el)); },
  params() { return {}; }, setParams() {}, resetParams() {}, setLink() {},
};
window.__run = () => { for (const n in __draws) document.querySelectorAll('[data-draw="' + n + '"]').forEach((el) => __draws[n](el)); };
'''.replace('DATA', json.dumps(D, ensure_ascii=False))
css = '''
:root{--color-fg:#1f1e1c;--color-fg-muted:#6b6862;--color-bg:#faf9f6;--color-panel:#ffffff;--color-border-line:#e4e1da;--color-ok:#2f7d4f;--color-warn:#a86a00;--color-bad:#b3261e;
--cds-chart-muted:#c9c5bc;--cds-chart-grid:#eeebe5;--cds-chart-axis:#cfcbc2;--cds-chart-reference:#9b978e;--cds-text-secondary:#6b6862;--cds-surface-popover:#fff;--cds-border:#dcd8cf;--cds-shadow-popover:0 4px 16px rgba(0,0,0,.12);
--c0:#2f6db5;--c1:#d0612c;--c2:#3c9a5f;
--font-anthropic-sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--font-anthropic-serif:Georgia,"Times New Roman",serif;
--cds-font-size-caption:12px;--cds-font-size-body:15px;--cds-font-weight-medium:600;--cds-gap-xs:4px;--cds-gap-sm:8px;--cds-gap-md:16px;--cds-gap-lg:24px;--cds-gap-xl:32px;--cds-pad-md:12px;--cds-pad-lg:18px;--cds-radius:10px}
@media (prefers-color-scheme: dark){:root{--color-fg:#ecebe7;--color-fg-muted:#a5a29b;--color-bg:#1b1a19;--color-panel:#242321;--color-border-line:#3a3835;--cds-chart-muted:#5d5a55;--cds-chart-grid:#33312e;--cds-chart-axis:#4a4844;--cds-chart-reference:#7d7a73;--cds-text-secondary:#a5a29b;--cds-surface-popover:#2c2b29;--cds-border:#46443f;--c0:#6ea4e6;--c1:#ec8a55;--c2:#68c08a}}
html,body{margin:0;background:var(--color-bg);color:var(--color-fg)}
#dash-root{padding:28px 20px 48px}
.dash-select{font:inherit;padding:4px 8px;border-radius:6px;border:1px solid var(--color-border-line);background-color:var(--color-panel);color:var(--color-fg)}
.rb .foot{margin-top:24px;font-size:12px;color:var(--color-fg-muted)}
'''
html = f'''<!doctype html>
<html lang="sv"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Riksbanken inför räntebeslutet 16 december 2026</title>
<style>{css}</style>
<script>{d3}</script>
<script>{runtime}</script>
</head><body><div id="dash-root">
{page}
<p class="rb foot" style="max-width:1100px;margin:24px auto 0">Data hämtad 9 december 2026. Källor: Riksbanken (räntebanor, prognoser), SCB (KPIF), egna modeller i riksbanksanalys.</p>
</div>
<script>__run(); let __w = window.innerWidth; window.addEventListener('resize', () => {{ if (window.innerWidth !== __w) {{ __w = window.innerWidth; __run(); }} }});</script>
</body></html>'''
open('/mnt/project-files/webbsida/standalone/index.html', 'w').write(html)
print(len(html))
