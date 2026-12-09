# Hur mycket brukar Riksbanken revidera räntebanan (kvartal 2–5) till nästa rapport?
# OLS på 98 omgångar: revidering = a + b*KPIF-överraskning + c*föregående revidering.
import json, numpy as np, pandas as pd
f = pd.read_csv('/mnt/project-files/beslutsmodell/data/features.csv')
fc = json.load(open('/mnt/project-files/beslutsmodell/data/forecast.json'))['features']
g = f.dropna(subset=['path_rev']).groupby('round').first().reset_index()
g['lag'] = g.path_rev.shift(1)
g = g.dropna(subset=['surprise', 'lag'])
X = np.column_stack([np.ones(len(g)), g.surprise, g.lag]); y = g.path_rev.values
b = np.linalg.lstsq(X, y, rcond=None)[0]; e = y - X @ b
s2 = e @ e / (len(y) - 3); se = np.sqrt(np.diag(s2 * np.linalg.inv(X.T @ X)))
x0 = np.array([1, fc['surprise'], fc['path_rev']]); pred = float(x0 @ b); sd = float(np.sqrt(s2))
rows = [
  dict(term='Konstant', koef=round(b[0], 3), t=round(b[0]/se[0], 2), varde_nu=1.0, bidrag_pe=round(b[0], 3)),
  dict(term='KPIF-överraskning sedan förra rapporten', koef=round(b[1], 3), t=round(b[1]/se[1], 2), varde_nu=round(fc['surprise'], 3), bidrag_pe=round(b[1]*fc['surprise'], 3)),
  dict(term='Föregående revidering av räntebanan', koef=round(b[2], 3), t=round(b[2]/se[2], 2), varde_nu=round(fc['path_rev'], 3), bidrag_pe=round(b[2]*fc['path_rev'], 3)),
  dict(term='Prognos: revidering till PPR 2026:4', koef=None, t=None, varde_nu=None, bidrag_pe=round(pred, 3)),
]
meta = [dict(label='pathrev.py', value=open(__file__).read(), type='code', lang='python'),
        dict(label='Input', value='beslutsmodell/data/features.csv, forecast.json'),
        dict(label='n', value=str(len(y))), dict(label='R²', value=f"{1 - e@e/((y-y.mean())@(y-y.mean())):.2f}"),
        dict(label='Residualens std (pe)', value=f"{sd:.2f}"),
        dict(label='80 % intervall (pe)', value=f"{pred-1.2816*sd:.2f} till {pred+1.2816*sd:.2f}")]
json.dump(dict(rows=rows, meta=meta), open('data/path_revision.json', 'w'), ensure_ascii=False, indent=1)
print(rows, meta[3:])
