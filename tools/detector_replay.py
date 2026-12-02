"""Reproduz offline o detector do nó (L1) a partir dos node_<m>.csv de uma rodada
e compara variantes (alfa da EMA, liberação do alarme pela janela crua).

Uso:  python tools/detector_replay.py runs/<rodada> [runs/<outra> ...]

Espelha firmware/edge_node/main/core/detector.cpp (Welford 20 janelas -> EMA ->
z-score -> persistência n=3; zona ISO 3 força alarme). A primeira linha da saída
confere se a reimplementação reproduz os estados gravados pelo firmware.
Avaliação por nó: exclui janelas de aprendizado, motor parado e vibração externa
(causa comum, tratada no fog)."""
import sys, numpy as np, pandas as pd

MON = ['vel_rms_x','vel_rms_y','vel_rms_z','kurt_x','crest_x','v05x_x','v1x_x','v2x_x','v3x_x',
       'v1x_y','v2x_y','v1x_z','v2x_z','ecc_sb_db','i_thd','aud_dbfs','aud_b125','aud_b250',
       'aud_b500','aud_b1k','aud_b2k','aud_b4k']
ISO = [1.4, 2.8, 4.5]
FAULTS = ['unbalance', 'misalignment', 'looseness', 'broken_bar']

def load(run, m):
    tr = pd.read_csv(f'{run}/truth.csv')
    tr = tr[tr.machine == m].drop_duplicates('win_id', keep='last')
    cols = ['win_id', 't_rel_s', 'label'] + (['ext_vib'] if 'ext_vib' in tr else [])
    d = pd.read_csv(f'{run}/node_{m}.csv').merge(tr[cols], on='win_id')
    if 'ext_vib' not in d: d['ext_vib'] = 0.0
    return d.sort_values('win_id').reset_index(drop=True)

def detect(d, alpha=0.3, zl=3.0, pn=3, rel=0, nbase=20):
    """rel>0: em ALARME, se `rel` janelas cruas seguidas ficarem abaixo de zl,
    a EMA é reiniciada no valor atual (corta a cauda pós-falha)."""
    X = d[MON].to_numpy(float); stopped = d.state.to_numpy() == 0
    n = 0; mean = np.zeros(len(MON)); m2 = np.zeros(len(MON)); ema = None; p = q = 0; out = []
    for x, s in zip(X, stopped):
        if s: ema = None; p = 0; out.append(0); continue
        if n < nbase:
            n += 1; dl = x - mean; mean += dl / n; m2 += dl * (x - mean); out.append(1); continue
        sd = np.maximum(np.sqrt(m2 / max(n - 1, 1)), 0.02 * abs(mean) + 1e-6)
        ema = x.copy() if ema is None else alpha * x + (1 - alpha) * ema
        z = np.abs((ema - mean) / sd).max(); zr = np.abs((x - mean) / sd).max()
        if rel and p >= pn:
            q = q + 1 if zr <= zl else 0
            if q >= rel: ema = x.copy(); z = zr; q = 0
        else: q = 0
        p = p + 1 if z > zl else 0
        iso = sum(l <= max(x[0], x[1], x[2]) for l in ISO)
        out.append(4 if (p >= pn or iso == 3) else 3 if p > 0 else 2)
    return np.array(out)

def score(d, st):
    keep = (st >= 2) & (d.label != 'parado').to_numpy() & (d.ext_vib.to_numpy() == 0)
    y = d.label.isin(FAULTS).to_numpy(); a = st == 4
    tp = int((a & y & keep).sum()); fp = int((a & ~y & keep).sum()); fn = int((~a & y & keep).sum())
    P = tp / (tp + fp) if tp + fp else np.nan; R = tp / (tp + fn) if tp + fn else np.nan
    f1 = round(2 * P * R / (P + R), 3) if tp else '-'
    return f'F1={f1} fp={fp} fn={fn}'

if __name__ == '__main__':
    runs = sys.argv[1:] or ['runs/mafaulda_replay_20261122_130047']
    D = {(r.rstrip('/').split('/')[-1], m): load(r, m) for r in runs for m in ['m1', 'm2']}
    for k, d in D.items():
        print(k, 'reproduz firmware:', round((detect(d) == d.state.to_numpy()).mean(), 3))
    rows = []
    for rel in [0, 2]:
        for a in [0.3, 0.4, 0.5, 0.6, 1.0]:
            row = {'alpha': a, 'rel': rel}
            for (r, m), d in D.items(): row[f'{r[-15:]}:{m}'] = score(d, detect(d, alpha=a, rel=rel))
            rows.append(row)
    pd.set_option('display.width', 300)
    print(pd.DataFrame(rows).to_string(index=False))
