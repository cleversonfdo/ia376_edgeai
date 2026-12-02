"""Injeção de falhas ao vivo, pelo terminal, durante uma rodada `ao_vivo`.

    python -m tools.falha m2 desbalanceamento 25g             # MaFaulDa: arquivos reais
    python -m tools.falha m2 desalinhamento horizontal 1.0mm  # ou: vertical 1.27mm
    python -m tools.falha m2 rolamento esfera                 # ou: gaiola | pista (underhang 0g)
    python -m tools.falha m1 m2 vibracao_externa              # causa comum (2 mm/s a 24 Hz)
    python -m tools.falha m2 normal                           # remove a falha (ou: todas normal)
    python -m tools.falha status                              # o que está ativo agora

    # rodada sintética (bash tools/demo.sh ao_vivo_sintetico): severidade 0..1
    python -m tools.falha m2 desbalanceamento 0.4 [--rampa 120]
    python -m tools.falha m2 folga 0.4

    python -m tools.falha niveis      # níveis disponíveis no dataset
    python -m tools.falha preparar    # mede a rotação dos arquivos de rolamento (1x, ~1 min)
    python -m tools.falha relatorio   # comando -> alarme de cada injeção (após export_influx)

Como funciona: o comando grava runs/<rodada>/controle.json (o contêiner do L0
não tem rede; a pasta da rodada é o canal) e o feeder troca o sinal daquela
máquina na janela seguinte. Cada injeção vai para runs/<rodada>/injecoes.csv e
as janelas entregues levam o rótulo no truth.csv (label, inj, inj_seq). O
alarme e a classe aparecem no Grafana em ~10–15 s.

Fonte do sinal = fonte da rodada (não se misturam):
  * MaFaulDa (cenário ao_vivo): desbalanceamento, desalinhamento e rolamento são
    medições reais. Só entram arquivos na faixa de rotação do cenário (25–35 Hz,
    que o modelo nunca viu no treino), e entre eles os N de rotação mais próxima
    da linha de base daquela máquina (mediana do tacômetro nas janelas normais
    já entregues). Rolamento (underhang, 0 g) está fora das 4 classes do modelo.
    Folga não existe no MaFaulDa. Vibração externa é uma componente sintética
    somada ao sinal real (o dataset não tem esse caso).
  * Sintético (cenário ao_vivo_sintetico): o gerador com a severidade pedida;
    rolamento não existe no gerador.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset"
UH_INDEX = DATASET / "index_underhang.json"

FALHAS = {   # nome no terminal -> chave interna
    "desbalanceamento": "unbalance", "unbalance": "unbalance",
    "desalinhamento": "misalignment", "misalignment": "misalignment",
    "folga": "looseness", "looseness": "looseness",
    "rolamento": "bearing", "bearing": "bearing",
    "vibracao_externa": "ext", "vibracao": "ext", "externa": "ext", "ext": "ext",
    "normal": "normal",
}
NOME = {"unbalance": "desbalanceamento", "misalignment": "desalinhamento", "looseness": "folga",
        "bearing": "rolamento", "ext": "vibração externa", "normal": "normal"}
ROLAMENTO = {"esfera": "ball_fault", "gaiola": "cage_fault", "pista": "outer_race",
             "pista_externa": "outer_race", "ball_fault": "ball_fault",
             "cage_fault": "cage_fault", "outer_race": "outer_race"}
INJ_FIELDS = ["t_wall", "t_epoch", "t_rel_s", "seq", "machine", "falha", "fonte", "desc",
              "base_fr_hz", "arquivos"]


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def die(msg: str):
    print(f"erro: {msg}", file=sys.stderr)
    sys.exit(2)


# ------------------------------------------------------------------ rodada
def find_run(arg: str | None) -> Path:
    if arg:
        run = Path(arg)
    else:
        runs = sorted((ROOT / "runs").glob("ao_vivo*_*/"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not runs:
            die("nenhuma rodada ao_vivo em runs/ (bash tools/demo.sh ao_vivo)")
        run = runs[0]
    if not (run / "scenario.json").exists():
        die(f"{run} não parece uma pasta de rodada (sem scenario.json)")
    return run


def run_info(run: Path) -> dict:
    sc = json.loads((run / "scenario.json").read_text())
    ini = sc.get("initial", {})
    return {"fonte": "mafaulda" if ini.get("source") == "mafaulda" else "sintetico",
            "machines": list(sc.get("machines", {})), "fr_range": ini.get("fr_range") or [25, 35],
            "t0": float((run / "t0.txt").read_text().split()[0]) if (run / "t0.txt").exists() else None}


def read_ctl(run: Path) -> dict:
    f = run / "controle.json"
    return json.loads(f.read_text()) if f.exists() else {"seq": 0, "machines": {}}


def write_ctl(run: Path, ctl: dict):
    tmp = run / ".controle.tmp"
    tmp.write_text(json.dumps(ctl, indent=1, ensure_ascii=False))
    os.chmod(tmp, 0o644)
    os.replace(tmp, run / "controle.json")       # o feeder nunca lê um arquivo pela metade


# --------------------------------------------------------------- MaFaulDa
def load_index() -> list[dict]:
    ix = json.loads((DATASET / "index.json").read_text())
    if UH_INDEX.exists():
        ix += json.loads(UH_INDEX.read_text())
    return ix


def preparar(fr_range=(25, 35), quiet=False) -> list[dict]:
    """Índice dos arquivos de rolamento (underhang, 0 g) com a rotação medida
    pelo tacômetro. Só os arquivos perto da faixa do cenário (o nome do arquivo
    é ~2 % maior que a rotação medida)."""
    import pandas as pd
    from sim.sources import MaFaulDaSource
    old = {e["file"]: e for e in json.loads(UH_INDEX.read_text())} if UH_INDEX.exists() else {}
    out = []
    files = []
    for tipo in ("ball_fault", "cage_fault", "outer_race"):
        d = DATASET / "underhang" / tipo / "0g"
        if not d.is_dir():
            die(f"pasta ausente: {d} (extraia underhang.tgz em dataset/)")
        for f in sorted(d.glob("*.csv")):
            try:
                nominal = float(f.stem) / 1.023
            except ValueError:
                continue
            if fr_range[0] - 2 <= nominal <= fr_range[1] + 2:
                files.append((tipo, f))
    todo = [x for x in files if str(x[1].relative_to(DATASET)) not in old]
    if todo and not quiet:
        print(f"medindo a rotação de {len(todo)} arquivo(s) de rolamento (uma vez só)...", flush=True)
    for tipo, f in files:
        rel = str(f.relative_to(DATASET))
        if rel in old:
            out.append(old[rel])
            continue
        tach = pd.read_csv(f, header=None, usecols=[0], dtype="float32").to_numpy()[:, 0]
        out.append({"file": rel, "class": f"underhang/{tipo}", "fault": "bearing", "level": "0g",
                    "severity": "", "fr_hz": round(MaFaulDaSource._tach_freq(tach), 3)})
    UH_INDEX.write_text(json.dumps(out, indent=1))
    if not quiet:
        print(f"{UH_INDEX.relative_to(ROOT)}: {len(out)} arquivos")
    return out


def base_rotation(run: Path, m: str, fr_range) -> tuple[float, int]:
    """Mediana da rotação (tacômetro) nas janelas normais já entregues à máquina."""
    import pandas as pd
    try:
        t = pd.read_csv(run / "truth.csv")
    except (FileNotFoundError, pd.errors.EmptyDataError):
        t = pd.DataFrame()
    if len(t) and "fr_tach_hz" in t:
        g = t[(t.machine == m) & (t.label == "normal") & (t.get("ext_vib", 0) == 0)]
        if "inj_seq" in g:
            g = g[g.inj_seq.isna()]
        fr = pd.to_numeric(g.fr_tach_hz, errors="coerce").dropna()
        if len(fr):
            return float(fr.median()), len(fr)
    return (fr_range[0] + fr_range[1]) / 2, 0


def pick_files(cls: str, level: str, base: float, fr_range, n: int) -> list[dict]:
    cand = [e for e in load_index() if e["class"] == cls and e.get("level", "") == level
            and fr_range[0] <= e.get("fr_hz", -1) <= fr_range[1]]
    cand.sort(key=lambda e: abs(e["fr_hz"] - base))
    return cand[:n]


def levels(cls: str) -> list[str]:
    lv = {e.get("level", "") for e in load_index() if e["class"] == cls}
    return sorted(lv, key=lambda s: float(re.findall(r"[\d.]+", s)[0]) if re.findall(r"[\d.]+", s) else 0)


def match_level(cls: str, txt: str) -> str:
    if re.fullmatch(r"0*[.,]\d+|1|1[.,]0*", txt):
        die(f"rodada MaFaulDa: informe o nível gravado (ex.: 25g, 1.0mm), não uma severidade 0–1; "
            f"disponíveis em {cls}: {', '.join(levels(cls))}")
    num = re.findall(r"\d+(?:[.,]\d+)?", txt)
    if not num:
        die(f"nível inválido '{txt}'; disponíveis em {cls}: {', '.join(levels(cls))}")
    v = float(num[0].replace(",", "."))
    for lv in levels(cls):
        n = re.findall(r"[\d.]+", lv)
        if n and abs(float(n[0]) - v) < 1e-6:
            return lv
    die(f"nível '{txt}' não existe em {cls}; disponíveis: {', '.join(levels(cls))}")


# ------------------------------------------------------------------ comando
def build(m: str, falha: str, args: list[str], info: dict, run: Path, a) -> dict:
    """Pedido para uma máquina: {kind, desc, set, ramp_s, entries}."""
    fonte = info["fonte"]
    fr_range = info["fr_range"]
    nums = [x for x in args if re.fullmatch(r"\d+(?:[.,]\d+)?", x)]
    if falha == "ext":
        amp = float(nums[0].replace(",", ".")) if nums else 2.0
        req = {"kind": "ext", "set": {"ext_vib": amp, "ext_hz": a.hz},
               "desc": f"vibração externa {amp:g} mm/s a {a.hz:g} Hz"
                       + (" (sintética sobre o sinal real)" if fonte == "mafaulda" else " (sintético)")}
        return req

    if fonte == "sintetico":
        if falha == "bearing":
            die("rolamento só existe no MaFaulDa: use a rodada ao_vivo (bash tools/demo.sh ao_vivo)")
        if any(re.search(r"[a-z]", x) for x in args if x not in ("horizontal", "vertical")):
            die(f"rodada sintética: informe a severidade de 0 a 1 (ex.: {NOME[falha]} 0.4), não um nível do MaFaulDa")
        sev = float(nums[0].replace(",", ".")) if nums else 0.4
        if not 0 < sev <= 1:
            die("severidade deve estar entre 0 e 1")
        ramp = f", rampa de {a.rampa:g} s" if a.rampa else ""
        return {"kind": "synthetic", "set": {falha: sev}, "ramp_s": a.rampa or 0,
                "desc": f"{NOME[falha]} {sev:g} (sintético{ramp})"}

    # --- MaFaulDa
    if falha == "looseness":
        die("folga não existe no MaFaulDa (só no gerador): use a rodada ao_vivo_sintetico")
    if a.rampa:
        die("--rampa só vale na rodada sintética (no MaFaulDa os níveis são os gravados)")
    if falha == "unbalance":
        cls = "imbalance"
        level = match_level(cls, args[0]) if args else "25g"
        what = f"desbalanceamento {level}"
    elif falha == "misalignment":
        dirs = [x for x in args if x in ("horizontal", "vertical")]
        rest = [x for x in args if x not in ("horizontal", "vertical")]
        d = dirs[0] if dirs else "horizontal"
        cls = f"{d}-misalignment"
        level = match_level(cls, rest[0]) if rest else ("1.0mm" if d == "horizontal" else "1.27mm")
        what = f"desalinhamento {d} {level}"
    elif falha == "bearing":
        tipo = ROLAMENTO.get(_ascii(args[0]) if args else "esfera")
        if not tipo:
            die("tipo de rolamento: esfera | gaiola | pista")
        if not UH_INDEX.exists() or not any(e["class"] == f"underhang/{tipo}" for e in json.loads(UH_INDEX.read_text())):
            preparar(fr_range)
        cls, level = f"underhang/{tipo}", "0g"
        what = f"rolamento underhang {[k for k, v in ROLAMENTO.items() if v == tipo][0]} 0 g (fora das classes do modelo)"
    else:
        die(f"falha não suportada: {falha}")
    base, nwin = base_rotation(run, m, fr_range)
    ents = pick_files(cls, level, base, fr_range, a.arquivos)
    if not ents:
        die(f"sem arquivos de {cls}/{level} entre {fr_range[0]} e {fr_range[1]} Hz")
    frs = ", ".join(f"{e['fr_hz']:.1f}" for e in ents)
    src = f"linha de base {base:.1f} Hz ({nwin} janelas normais)" if nwin else f"sem janelas normais ainda; centro da faixa {base:.0f} Hz"
    print(f"  {m}: {src} -> {len(ents)} arquivo(s) a {frs} Hz")
    return {"kind": "mafaulda", "entries": ents, "base_fr_hz": round(base, 2),
            "desc": f"{what} (MaFaulDa, {frs} Hz)"}


def cmd_inject(tokens: list[str], a):
    run = find_run(a.run)
    info = run_info(run)
    ms, rest = [], []
    for t in tokens:
        tl = _ascii(t)
        if tl in ("todas", "todos", "all"):
            ms += info["machines"]
        elif re.fullmatch(r"m\d+", tl) and not rest:
            ms.append(tl)
        else:
            rest.append(tl)
    if not ms or not rest:
        die("uso: python -m tools.falha <m1|m2|todas>... <falha> [nível|severidade] (veja --help)")
    for m in ms:
        if m not in info["machines"]:
            die(f"máquina '{m}' não está na rodada ({', '.join(info['machines'])})")
    falha = FALHAS.get(rest[0].replace("-", "_"))
    if not falha:
        die(f"falha desconhecida '{rest[0]}'; use: desbalanceamento, desalinhamento, folga, rolamento, vibracao_externa, normal")
    args = rest[1:]

    tf = run / "truth.csv"
    if tf.exists() and time.time() - tf.stat().st_mtime > 30:
        print(f"AVISO: {run.name} não recebe janelas há {time.time() - tf.stat().st_mtime:.0f} s "
              "(rodada encerrada?). A injeção fica gravada, mas só vale com o feeder no ar.")
    ctl = read_ctl(run)
    now = time.time()
    t_rel = round(now - info["t0"], 1) if info["t0"] else ""
    print(f"rodada {run.name} (fonte: {'MaFaulDa' if info['fonte'] == 'mafaulda' else 'sintético'})")
    rows = []
    for m in dict.fromkeys(ms):
        if falha == "normal":
            req = {"kind": "normal", "desc": "normal"}
        else:
            req = build(m, falha, args, info, run, a)
        ctl["seq"] = int(ctl.get("seq", 0)) + 1
        req.update(seq=ctl["seq"], falha=falha, t_cmd=now)
        ctl["machines"][m] = req
        rows.append({"t_wall": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="milliseconds"),
                     "t_epoch": round(now, 3), "t_rel_s": t_rel, "seq": req["seq"], "machine": m,
                     "falha": falha, "fonte": req["kind"], "desc": req["desc"],
                     "base_fr_hz": req.get("base_fr_hz", ""),
                     "arquivos": ";".join(f"{e['file']}@{e['fr_hz']}" for e in req.get("entries", []))})
    write_ctl(run, ctl)
    f = run / "injecoes.csv"
    new = not f.exists()
    fields = INJ_FIELDS if new else f.open().readline().strip().split(",")   # rodadas antigas: mesmo cabeçalho
    with open(f, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="", extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(f"  #{r['seq']} {r['machine']}: {r['desc']}")
    print("  vale a partir da próxima janela (≤ 5 s); confirmação no Grafana em ~10–15 s")


def cmd_status(a):
    run = find_run(a.run)
    info = run_info(run)
    ctl = read_ctl(run)
    el = f", {time.time() - info['t0']:.0f} s de rodada" if info["t0"] else ""
    print(f"rodada {run.name} (fonte: {'MaFaulDa' if info['fonte'] == 'mafaulda' else 'sintético'}{el})")
    for m in info["machines"]:
        c = ctl["machines"].get(m)
        if not c or c.get("kind") == "normal":
            print(f"  {m}: normal")
        else:
            print(f"  {m}: #{c['seq']} {c['desc']}  (há {time.time() - c['t_cmd']:.0f} s)")


def cmd_niveis(a):
    ix = load_index()
    print("MaFaulDa (rodada ao_vivo):")
    print("  desbalanceamento:", " ".join(levels("imbalance")))
    print("  desalinhamento horizontal:", " ".join(levels("horizontal-misalignment")))
    print("  desalinhamento vertical:  ", " ".join(levels("vertical-misalignment")))
    uh = sorted({e["class"].split("/")[1] for e in ix if e["class"].startswith("underhang/")})
    print("  rolamento (underhang 0 g): esfera gaiola pista"
          + ("" if uh else "   [rotação ainda não medida: python -m tools.falha preparar]"))
    print("  vibracao_externa [mm/s, padrão 2]  (componente sintética sobre o sinal real)")
    print("Sintético (rodada ao_vivo_sintetico): desbalanceamento | desalinhamento | folga <0..1> [--rampa s];"
          " vibracao_externa [mm/s]")


# ---------------------------------------------------------------- relatório
VERDICT = {0: "ok", 1: "falha confirmada", 2: "causa comum", 3: "suspeita isolada"}
ML = ["normal", "desbalanceamento", "desalinhamento", "folga"]


def report(run: Path) -> str:
    """Para cada injeção: comando -> 1ª janela com a falha (L0), -> alarme no nó
    (horário de chegada ao fog), veredito da frota e classe do TinyML."""
    import pandas as pd
    f = run / "injecoes.csv"
    if not f.exists():
        return "sem injeções nesta rodada"
    inj = pd.read_csv(f)
    truth = pd.read_csv(run / "truth.csv")
    out = ["== injeções ao vivo (tempos a partir do comando) =="]
    nodes = {}
    for m in inj.machine.unique():
        node_f = run / f"node_{m}.csv"
        if node_f.exists():
            node = pd.read_csv(node_f)
            node["t"] = (pd.to_datetime(node.t_fog, utc=True, format="ISO8601")
                         - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
            nodes[m] = node
    for r in inj.sort_values("seq").itertuples():
        m = r.machine
        node = nodes.get(m)
        tm = truth[truth.machine == m]
        if True:
            if r.falha == "normal":
                continue
            w = tm[pd.to_numeric(tm.inj_seq, errors="coerce") == r.seq]
            line = f"#{r.seq} {m} {r.desc}"
            if not len(w):
                out.append(f"{line}\n    nenhuma janela entregue com esta injeção")
                continue
            t_first = pd.to_datetime(w.t_wall.iloc[0], utc=True).timestamp() - r.t_epoch
            parts = [f"1ª janela com falha {t_first:5.1f} s", f"{len(w)} janelas"]
            if node is not None:
                d = node[node.win_id.isin(w.win_id)]
                al = d[d.state == 4]
                parts.append(f"alarme no nó {al.t.iloc[0] - r.t_epoch:5.1f} s" if len(al) else "sem alarme no nó")
                if "fleet_verdict" in d and len(d):
                    vc = d.fleet_verdict.map(VERDICT).value_counts()
                    parts.append("frota: " + ", ".join(f"{k} {v}" for k, v in vc.items()))
                if "ml_class" in d:
                    mc = d[(d.ml_class != 255) & d.ml_class.notna()].ml_class.astype(int)
                    if len(mc):
                        vc = mc.map(lambda i: ML[i] if i < len(ML) else str(i)).value_counts()
                        parts.append("TinyML: " + ", ".join(f"{k} {v}" for k, v in vc.items()))
            out.append(f"{line}\n    " + " · ".join(parts))
    if any(inj.falha == "bearing"):
        out.append("rolamento está fora das 4 classes do modelo: a classe publicada é a mais parecida, não um acerto.")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tokens", nargs="+", help="máquina(s) e falha, ou status | niveis | preparar | relatorio")
    ap.add_argument("--run", help="pasta da rodada (padrão: a ao_vivo mais recente em runs/)")
    ap.add_argument("--rampa", type=float, default=0, help="sintético: sobe a severidade em N segundos")
    ap.add_argument("--hz", type=float, default=24.0, help="vibração externa: frequência (Hz)")
    ap.add_argument("--arquivos", type=int, default=3, help="MaFaulDa: quantos arquivos mais próximos da rotação base")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    t0 = _ascii(a.tokens[0])
    if t0 == "status":
        cmd_status(a)
    elif t0 in ("niveis", "niveis"):
        cmd_niveis(a)
    elif t0 == "preparar":
        rng = run_info(find_run(a.run))["fr_range"] if a.run else (25, 35)
        preparar(rng)
    elif t0 == "relatorio":
        print(report(find_run(a.run)))
    else:
        cmd_inject(a.tokens, a)


if __name__ == "__main__":
    main()
