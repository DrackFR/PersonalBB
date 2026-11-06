"""Taxas, valor conservador, margem de segurança, valuation reverso, estresse e trava (v3.0-rc3, seções 6.3, 7, 9.6).

Só biblioteca padrão. Valores em reais; taxas em fração (0,12 = 12%), todas nominais salvo indicação.
Convenção de retorno: None = inconclusivo (nunca autoriza uma compra que dependa do cálculo).
"""
import math

ADM_GAP = 0.02          # k − g mínimo para um cenário de crescimento ser admissível
TAX = 0.34
EPS = 1e-12             # tolerância de ponto flutuante nos limiares (0,12 − 0,10 deve valer 2 p.p.)


def rates(y_pre, y_real, erp=0.05, spread=0.02, g_real=0.02):
    """Taxas nominais a partir do prefixado e da NTN-B de ~10 anos."""
    pi = (1 + y_pre) / (1 + y_real) - 1
    return {"pi": pi, "g": (1 + g_real) * (1 + pi) - 1, "ke": y_pre + erp, "kd": y_pre + spread}


def wacc(ke, kd, pl_total, dl, tax=TAX):
    """Pesos contábeis: E = PL total, D = max(DL, 0)."""
    if pl_total is None or pl_total <= 0:
        return None
    d = max(dl or 0.0, 0.0)
    return ke * pl_total / (pl_total + d) + kd * (1 - tax) * d / (pl_total + d)


def vc_no_growth(nopat_norm, w, dl=0.0, nc=0.0):
    """Cenário sem crescimento (diagnóstico)."""
    if nopat_norm is None or w is None or nopat_norm <= 0 or w <= 0:
        return None
    return nopat_norm / w - (dl or 0.0) - (nc or 0.0)


def vc_growth(nopat_norm, roic_norm, w, g, dl=0.0, nc=0.0):
    """Cenário de crescimento conservador; inconclusivo fora do domínio (sem troca automática de cenário)."""
    if None in (nopat_norm, roic_norm, w, g):
        return None
    if nopat_norm <= 0 or roic_norm <= g or w - g < ADM_GAP - EPS:
        return None
    return nopat_norm * (1 - g / roic_norm) / (w - g) - (dl or 0.0) - (nc or 0.0)


def vc_fin(pl, roe_norm, ke, g):
    if None in (pl, roe_norm, ke, g) or pl <= 0 or roe_norm <= g or ke - g < ADM_GAP - EPS:
        return None
    return pl * (roe_norm - g) / (ke - g)


def vc_fin_no_growth(pl, roe_norm, ke):
    if None in (pl, roe_norm, ke) or pl <= 0 or roe_norm <= 0 or ke <= 0:
        return None
    return pl * roe_norm / ke


def margin(mc, vc):
    if vc is None or mc is None or vc <= 0:
        return None
    return 1 - mc / vc


def reverse_nonfin(nopat_ttm, ev, w, roic_norm, g, pi):
    """Diagnóstico do valuation reverso (seção 6.3)."""
    if None in (nopat_ttm, ev, w, roic_norm) or nopat_ttm <= 0 or roic_norm <= 0 or w <= 0:
        return {"caso": "inconclusivo"}
    v0 = nopat_ttm / w
    if ev <= v0:
        return {"caso": "sem_crescimento_exigido"}
    if roic_norm - w >= 0.01 - EPS:
        gs = (w * ev - nopat_ttm) / (ev - nopat_ttm / roic_norm)
        return {"caso": "cria_valor", "g_nom": gs, "g_real": (1 + gs) / (1 + pi) - 1, "reinvest": gs / roic_norm}
    den = 1 - ev * (w - g) / nopat_ttm
    return {"caso": "nao_cria_valor", "roic_req": (g / den) if den > 0 else None}


def block_absolute(nopat_ttm, ev, w, roic_norm, pi, g_cap_real=0.06):
    """Experimento 8. True = bloqueia; False = libera; None = inconclusivo (bloqueia)."""
    if None in (nopat_ttm, ev, w, roic_norm, pi) or nopat_ttm <= 0 or roic_norm <= 0 or w <= 0:
        return None
    g_cap = min((1 + g_cap_real) * (1 + pi) - 1, w - ADM_GAP)
    if roic_norm > w and g_cap > 0:
        v_cap = nopat_ttm * (1 - g_cap / roic_norm) / (w - g_cap)
    else:
        v_cap = nopat_ttm / w
    return ev > v_cap


def block_absolute_fin(mc, pl, roe_norm, ke, g):
    if None in (mc, pl, roe_norm, ke, g) or pl <= 0 or roe_norm <= 0:
        return None
    roe_star = g + (mc / pl) * (ke - g)
    return roe_star > 1.5 * roe_norm


def stress_nonfin(ebitda, fco, capex, da, cash_free, debt_st, dl, lim):
    """Sobrevivência no estresse (seção 9.6). True aprova; None inconclusivo (capex ausente também)."""
    if None in (ebitda, fco, capex, cash_free, debt_st, dl):
        return None
    eb = ebitda - 0.3 * abs(ebitda)
    fc = fco - 0.5 * abs(fco)
    capex_m = min(abs(capex), abs(da)) if da is not None else abs(capex)
    ok_lev = dl <= 0 or (eb > 0 and dl / eb <= lim)
    ok_liq = cash_free + fc - capex_m >= debt_st
    return ok_lev and ok_liq


def stress_bank(pl, ativo, pdd_ttm, lucro_ttm):
    """Perda adicional de 0,66 × |provisão|; sem provisão identificável, a perda é 1% do ativo."""
    if None in (pl, ativo, lucro_ttm) or ativo <= 0:
        return None
    loss = 0.66 * abs(pdd_ttm) if pdd_ttm is not None else 0.01 * ativo
    return (pl - loss) / ativo >= 0.05 and lucro_ttm > 0


def stress_insurer(pl, ativo, lucro_ttm):
    if None in (pl, ativo, lucro_ttm) or ativo <= 0:
        return None
    return pl / ativo >= 0.10 and lucro_ttm > 0


def blume(beta_hat):
    return 0.67 * beta_hat + 0.33


def guard_trigger(r_i63, r_m63, beta_hat, thr=math.log(0.75)):
    """Trava de confirmação: resíduo de 63 pregões após o beta (já com ajuste de Blume)."""
    eps = math.log(1 + r_i63) - blume(beta_hat) * math.log(1 + r_m63)
    return eps <= thr
