import pickle, sys, time
sys.path.insert(0, "/home/claude/bt/src")
import pandas as pd
import backtest as B

t0 = time.time()
D = B.Data()
print("dados", len(D.tk), "empresas", len(D.months), "meses", round(time.time() - t0, 1), "s", flush=True)
P = B.metrics_panel(D)
print("painel", P.shape, round(time.time() - t0, 1), "s", flush=True)
V = B.v_scores(P, D)
print("V", len(V), round(time.time() - t0, 1), "s", flush=True)
reviews, raw = {}, []
cfg = B.Cfg()
for y in range(2018, 2027):
    R = [d for d in D.months if d.year == y and d.month == 6][0]
    lead = B.leaders(D, R)
    rv = {}
    for cd in D.tk:
        ch, L = B.checks(D, cd, R, cfg, lead)
        n = sum(v is True for v in ch.values())
        miss = sum(v is None for v in ch.values())
        rv[cd] = dict(S9=2 * n - 9, N=n, miss=miss, L=L, ok=(miss <= 2 and 2 * n - 9 >= 1 and L is not None), **ch)
        raw.append(dict(year=y, cd=cd, ticker=D.tk[cd], **rv[cd]))
    reviews[y] = rv
    print(y, "elegíveis", sum(x["ok"] for x in rv.values()), flush=True)
pickle.dump(dict(P=P, V=V, reviews=reviews), open("/home/claude/bt/out/cache.pkl", "wb"))
pd.DataFrame(raw).to_csv("/home/claude/bt/out/reviews.csv", index=False)
print("ok", round(time.time() - t0, 1), "s")
