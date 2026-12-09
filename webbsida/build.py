import csv, json, sys
import numpy as np, pandas as pd
sys.path.insert(0, '.')
import rb_raw, kpif_raw
PF = '/mnt/project-files/'
out = 'data/'

def qadd(ym, k):
    y, m = int(ym[:4]), int(ym[5:7]); t = y*12 + m - 1 + 3*k
    return f"{t//12}-{t%12+1:02d}"

def paths(D, fn):
    rows = []
    for rd, (pub, q0, v) in D.items():
        for i, x in enumerate(v):
            rows.append(dict(omgang=rd, publicerad=pub, kvartal=qadd(q0, i), styrranta=x))
    pd.DataFrame(rows).to_csv(out+fn, index=False)
paths(rb_raw.RATE, 'rate_paths.csv')
paths(rb_raw.MARKET, 'market_paths.csv')

pr = pd.read_csv(PF+'beslutsmodell/data/policy_rate_changes.csv')
pr = pr[pr.date >= '2014-01-01'].rename(columns={'date':'datum','value':'styrranta'})
pr.to_csv(out+'policy_rate.csv', index=False)

ex = {(m, h): (n, b, r) for m, L in kpif_raw.HZ_EX.items() for (h, n, b, r) in L}
rows = [dict(matt=m, horisont_man=h, n=n, medelfel=b, rmse=r, n_utom=ex[(m, h)][0], medelfel_utom=ex[(m, h)][1], rmse_utom=ex[(m, h)][2]) for m, L in kpif_raw.HZ.items() for (h, n, b, r) in L]
pd.DataFrame(rows).to_csv(out+'kpif_horizon.csv', index=False)
rows = [dict(matt=m, omgang=rd, publicerad=p, prognos_12m=f, utfall=a, fel=round(a-f, 2)) for m, L in kpif_raw.R12.items() for (rd, p, f, a) in L]
pd.DataFrame(rows).sort_values(['matt','publicerad']).to_csv(out+'kpif_12m.csv', index=False)

def months(start, n):
    y, m = int(start[:4]), int(start[5:7]); r = []
    for i in range(n):
        t = y*12 + m - 1 + i; r.append(f"{t//12}-{t%12+1:02d}")
    return r
rows = []
for mt in ['KPIF', 'KPIF-XE']:
    for d, v in zip(months('2019-01', 92), kpif_raw.ACT[mt]): rows.append(dict(matt=mt, manad=d, serie='Utfall', varde=v))
    for d, v in zip(months('2026-09', 37), kpif_raw.FC[mt]): rows.append(dict(matt=mt, manad=d, serie='Prognos PPR 2026:3', varde=v))
il = pd.read_csv(PF+'beslutsmodell/data/inflation_latest.csv')
for _, r in il.iterrows():
    rows.append(dict(matt='KPIF' if r.measure=='KPIF' else 'KPIF-XE', manad=r.period, serie='Utfall' if r.release=='final' else 'Utfall (snabb-KPI)', varde=r.value))
pd.DataFrame(rows).to_csv(out+'kpif_monthly.csv', index=False)

# Överraskningar sedan septemberrapporten
fcm = {(r['matt'], r['manad']): r['varde'] for r in rows if r['serie'].startswith('Prognos')}
s = [dict(matt=('KPIF' if r.measure=='KPIF' else 'KPIF-XE'), manad=r.period, utfall=r.value,
          prognos=fcm[('KPIF' if r.measure=='KPIF' else 'KPIF-XE', r.period)], kalla=('snabb-KPI' if r.release=='flash' else 'SCB slutligt')) for _, r in il.iterrows()]
for x in s: x['overraskning'] = round(x['utfall']-x['prognos'], 2)
pd.DataFrame(s).to_csv(out+'surprises.csv', index=False)

# Modellernas sannolikheter inför 16 dec
fj = json.load(open(PF+'beslutsmodell/data/forecast.json'))
sc = pd.read_csv(PF+'beslutsmodell/data/score_Hela.csv').set_index('modell')
rows = []
for name, m in fj['models'].items():
    rows.append(dict(modell=name, p_sankning=round(m['p_cut'],3), p_oforandrat=round(m['p_hold'],3), p_hojning=round(m['p_hike'],3),
                     vantad_andring_bp=round(25*(m['p_hike']-m['p_cut']),1), log_score=round(sc.loc[name,'log_score'],3), traffsakerhet=round(sc.loc[name,'träffsäkerhet'],3), kalla='forecast.json (v1)'))
rows.append(dict(modell='Räntebana + marknad + ton', p_sankning=0.0, p_oforandrat=0.55, p_hojning=0.45, vantad_andring_bp=11.3,
                 log_score=round(sc.loc['Räntebana + marknad + ton','log_score'],3), traffsakerhet=round(sc.loc['Räntebana + marknad + ton','träffsäkerhet'],3), kalla='PR 2, avrundat'))
BEST='Räntebana + marknad + ton + stor överraskning'
rows.append(dict(modell=BEST, p_sankning=0.01, p_oforandrat=0.64, p_hojning=0.35, vantad_andring_bp=8.5,
                 log_score=round(sc.loc[BEST,'log_score'],3), traffsakerhet=round(sc.loc[BEST,'träffsäkerhet'],3), kalla='PR 3, avrundat'))
pd.DataFrame(rows).to_csv(out+'decision_probs.csv', index=False)

sc.reset_index().rename(columns={'träffsäkerhet':'traffsakerhet','träff_vid_ändring':'traff_vid_andring'}).round(3).to_csv(out+'scores.csv', index=False)

bt = pd.read_csv(PF+'beslutsmodell/data/backtest.csv')
k = 'Räntebana + marknad + ton + stor överraskning'
b = pd.DataFrame(dict(datum=bt.date, utfall=bt.actual, andring=bt.change, p_sankning=bt[k+'|p-1'].round(3), p_oforandrat=bt[k+'|p0'].round(3), p_hojning=bt[k+'|p1'].round(3),
                      marknad_fore=bt['Marknaden strax före beskedet']))
b['modellens_val'] = b[['p_sankning','p_oforandrat','p_hojning']].values.argmax(1) - 1
b['ratt'] = (b.modellens_val == b.utfall).astype(int)
b.to_csv(out+'backtest.csv', index=False)

bm = pd.read_csv(PF+'ledamotsprofiler/board_meeting.csv')
bm[bm.meeting_id >= '2016-01-01'][['meeting_id','board_tone','n_members','n_dissent_dovish','n_dissent_hawkish']].rename(columns={'meeting_id':'mote','board_tone':'ton','n_members':'ledamoter','n_dissent_dovish':'reserv_duv','n_dissent_hawkish':'reserv_hok'}).to_csv(out+'board_tone.csv', index=False)

mm = pd.read_csv(PF+'ledamotsprofiler/member_meeting.csv')
sv = pd.read_csv(PF+'ledamotsprofiler/supply_views.csv').set_index('member')
mp = pd.read_csv(PF+'ledamotsprofiler/member_period.csv')
last = mm[mm.meeting_id == mm.meeting_id.max()]
rows = []
for _, r in last.iterrows():
    p = mp[(mp.member == r.member)].iloc[-1]
    rows.append(dict(ledamot=r.member, mote=r.meeting_id, ton=r.tone, rel_ton=r.rel_tone, ton_period=p.rel_tone, period=p.period,
                     realandel=r.real_share, utbud_score=sv.loc[r.member,'score'], utbud_syn=sv.loc[r.member,'label'],
                     reserv_duv=int(p.dissent_dovish), reserv_hok=int(p.dissent_hawkish)))
pd.DataFrame(rows).sort_values('rel_ton', ascending=False).to_csv(out+'members_now.csv', index=False)
print('ok')
