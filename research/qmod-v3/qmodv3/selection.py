"""Lista-alvo: permanência + entradas + grupo econômico (v3.0-rc3, seção 8). Só biblioteca padrão."""


def composite(q, v, wq=0.6):
    if q is None:
        return None
    return wq * q + (1 - wq) * (v if v is not None else 0.0)


def build_list(prev, eligible, Q, V, elim, N=None, group_of=None, q_out=0.40, q_in=0.50, wq=0.6):
    """prev: L_{t-1}; eligible: candidatas de U_t (a função aplica E_t: sem sinal eliminatório, Q ≥ q_in, V definido);
    elim: sinais eliminatórios. N=None é a configuração "todas as elegíveis"."""
    eligible = {i for i in eligible if i not in elim and Q.get(i) is not None and Q[i] >= q_in
                and V.get(i) is not None}
    cr = {i: composite(Q.get(i), V.get(i), wq) for i in set(prev) | set(eligible)}
    keep = {i for i in prev if i not in elim and Q.get(i) is not None and Q[i] >= q_out}
    if N is None:
        L = keep | {i for i in eligible if i not in elim}
    else:
        pool = sorted((i for i in keep | set(eligible) if cr.get(i) is not None), key=lambda i: (-cr[i], i))
        pos = {i: k + 1 for k, i in enumerate(pool)}
        M = {i for i in keep if pos.get(i, 10 ** 9) <= 1.75 * N}
        L = set(M)
        for i in pool:
            if len(L) >= N:
                break
            if i in eligible and i not in L and pos[i] <= N:
                L.add(i)
    if group_of:
        best = {}
        for i in sorted(L):                      # ordem fixa: empate fica com o menor código
            g = group_of.get(i)
            if g is None:
                continue
            if g not in best or (cr.get(i) if cr.get(i) is not None else -1) > (cr.get(best[g]) if cr.get(best[g]) is not None else -1):
                best[g] = i
        L = {i for i in L if group_of.get(i) is None or best[group_of[i]] == i}
    return L
