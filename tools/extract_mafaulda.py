"""Extrai os .tgz do MaFaulDa (funciona em Linux, macOS e Windows).

    python -m tools.extract_mafaulda              # dataset/*.tgz -> dataset/
    python -m tools.extract_mafaulda --src D:/mafaulda --dst dataset

Depois da extração: dataset/normal, dataset/imbalance/<6g..35g>,
dataset/horizontal-misalignment/<..mm>, dataset/vertical-misalignment/<..mm>.
Os .tgz podem ser apagados para liberar espaço (os CSV ocupam bem mais que os .tgz).
"""
import argparse
import shutil
import tarfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="dataset")
    ap.add_argument("--dst", default="dataset")
    a = ap.parse_args()
    src, dst = Path(a.src), Path(a.dst)
    files = sorted(src.glob("*.tgz"))
    if not files:
        raise SystemExit(f"nenhum .tgz em {src}")
    need = sum(f.stat().st_size for f in files) * 3
    free = shutil.disk_usage(dst if dst.exists() else dst.parent).free
    print(f"{len(files)} arquivos; espaço livre {free / 1e9:.1f} GB (estimativa necessária ~{need / 1e9:.0f} GB)")
    for f in files:
        print("extraindo", f.name, "...", flush=True)
        with tarfile.open(f) as t:
            try:
                t.extractall(dst, filter="data")
            except TypeError:          # Python < 3.12
                t.extractall(dst)
    print("pronto:", ", ".join(p.name for p in dst.iterdir() if p.is_dir()))


if __name__ == "__main__":
    main()
