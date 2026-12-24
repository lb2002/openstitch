"""Profi-Testsatz für die ganze Engine laufen lassen.

    python tools/profi_testset/run_testset.py <tag> [--template off|auto] [--fonts a,b] [--hoehen 10,25]

Ergebnisse: tools/profi_testset/res/<tag>/<schrift>_<höhe>.json, danach Zusammenfassung:
    python tools/profi_testset/summarize.py tools/profi_testset/res/baseline tools/profi_testset/res/<tag>
"""
import os, sys, glob, subprocess
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
args = sys.argv[1:]
tag = args[0] if args and not args[0].startswith("--") else "aktuell"
tpl = args[args.index("--template") + 1] if "--template" in args else "off"
hs = args[args.index("--hoehen") + 1].split(",") if "--hoehen" in args else ["10", "25"]
refs = sorted(glob.glob(os.path.join(HERE, "ref", "*.json.gz")))
if "--fonts" in args:
    want = args[args.index("--fonts") + 1].split(",")
    refs = [r for r in refs if os.path.basename(r)[:-8] in want]
outdir = os.path.join(HERE, "res", tag)
os.makedirs(outdir, exist_ok=True)
jobs = [(r, h) for r in refs for h in hs]
def run(job):
    r, h = job
    n = os.path.basename(r)[:-8]
    env = dict(os.environ, OUT=os.path.join(outdir, "%s_%s.json" % (n, h)))
    with open(os.path.join(outdir, "%s_%s.log" % (n, h)), "w") as log:
        subprocess.run([sys.executable, os.path.join(HERE, "pro_benchmark.py"), REPO, r, h,
                        "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "--template", tpl], env=env, stdout=log, stderr=subprocess.STDOUT)
    return n, h
with ThreadPoolExecutor(max(1, (os.cpu_count() or 2) - 1)) as ex:
    for n, h in ex.map(run, jobs):
        print("fertig:", n, h, "mm", flush=True)
