"""Headless tick simulator: flat struct-of-arrays state, Numba-compiled tick loop (no OOP)."""
import sys
import numpy as np
from numba import njit
from config import *

_CACHE = not getattr(sys, "frozen", False)

# state fields: S[field, node]  (each row is one contiguous 1D array)
F_HEAD, F_CNT, F_LAST, F_TIMER, F_RR, F_RITEM, F_RREADY, F_RFROM, NF = 0, 1, 2, 3, 4, 5, 6, 7, 8
# stats indices
ST_OUT, ST_LEAK, ST_EMIT, ST_CRAFT, ST_SAND_IN, ST_COAL_IN, ST_BLOCKED, ST_STUCK, NST = 0, 1, 2, 3, 4, 5, 6, 7, 8


@njit(cache=_CACHE)
def _accept(j, item, src, tick, ntype, S, cap, boff, delay, gap, brdy, bitm, inv, stats):
    t = ntype[j]
    if t == T_DELAY:
        if S[F_CNT, j] >= cap[j] or tick - S[F_LAST, j] < gap[j]:
            return False
        k = boff[j] + (S[F_HEAD, j] + S[F_CNT, j]) % cap[j]
        brdy[k] = tick + delay[j]
        bitm[k] = item
        S[F_CNT, j] += 1
        S[F_LAST, j] = tick
        return True
    if t == T_ROUTER:
        if S[F_RITEM, j] != -1:
            return False
        S[F_RITEM, j] = item
        S[F_RREADY, j] = tick + ROUTER_DELAY
        S[F_RFROM, j] = src
        return True
    if t == T_PROC:
        if item == I_SAND and inv[j, 0] < PROC_CAP:
            inv[j, 0] += 1
            stats[ST_SAND_IN] += 1
            return True
        if item == I_COAL and inv[j, 1] < PROC_CAP:
            inv[j, 1] += 1
            stats[ST_COAL_IN] += 1
            return True
        return False
    if t == T_SINK:
        if item == I_SIL:
            stats[ST_OUT] += 1
        else:
            stats[ST_LEAK] += 1
        return True
    return False


@njit(cache=_CACHE)
def _offer(j, item, skip, tick, ntype, S, cap, boff, delay, gap, brdy, bitm, inv, stats,
           out_start, out_cnt, out_idx):
    n = out_cnt[j]
    if n == 0:
        return False
    s = out_start[j]
    for k in range(n):
        slot = (S[F_RR, j] + k) % n
        tgt = out_idx[s + slot]
        if tgt == skip:
            continue
        if _accept(tgt, item, j, tick, ntype, S, cap, boff, delay, gap, brdy, bitm, inv, stats):
            S[F_RR, j] = (slot + 1) % n
            return True
    return False


@njit(cache=_CACHE)
def _simulate(ntype, nitem, delay, cap, gap, boff, out_start, out_cnt, out_idx, buf_len, T):
    n = ntype.shape[0]
    S = np.zeros((NF, n), np.int32)
    S[F_LAST, :] = -100000
    S[F_RITEM, :] = -1
    S[F_RFROM, :] = -1
    brdy = np.zeros(buf_len + 1, np.int32)
    bitm = np.zeros(buf_len + 1, np.int8)
    inv = np.zeros((n, 3), np.int32)             # per processor: sand, coal, silicon
    stats = np.zeros(NST, np.int64)
    for tick in range(T):
        for j in range(n):
            t = ntype[j]
            if t == T_SRC:
                if S[F_TIMER, j] > 0:
                    S[F_TIMER, j] -= 1
                elif _offer(j, nitem[j], -1, tick, ntype, S, cap, boff, delay, gap, brdy, bitm, inv, stats,
                            out_start, out_cnt, out_idx):
                    S[F_TIMER, j] = SOURCE_INTERVAL - 1
                    stats[ST_EMIT] += 1
                else:
                    stats[ST_BLOCKED] += 1
            elif t == T_DELAY:
                if S[F_CNT, j] > 0:
                    k = boff[j] + S[F_HEAD, j]
                    if brdy[k] <= tick:
                        if _offer(j, bitm[k], -1, tick, ntype, S, cap, boff, delay, gap, brdy, bitm, inv, stats,
                                  out_start, out_cnt, out_idx):
                            S[F_HEAD, j] = (S[F_HEAD, j] + 1) % cap[j]
                            S[F_CNT, j] -= 1
            elif t == T_ROUTER:
                if S[F_RITEM, j] != -1 and S[F_RREADY, j] <= tick:
                    if _offer(j, S[F_RITEM, j], S[F_RFROM, j], tick, ntype, S, cap, boff, delay, gap, brdy,
                              bitm, inv, stats, out_start, out_cnt, out_idx):
                        S[F_RITEM, j] = -1
            elif t == T_PROC:
                if inv[j, 0] >= SMELTER_NEED_SAND and inv[j, 1] >= SMELTER_NEED_COAL and inv[j, 2] < PROC_CAP:
                    S[F_TIMER, j] += 1
                    if S[F_TIMER, j] >= SMELTER_CRAFT_TICKS:
                        S[F_TIMER, j] = 0
                        inv[j, 0] -= SMELTER_NEED_SAND
                        inv[j, 1] -= SMELTER_NEED_COAL
                        inv[j, 2] += 1
                        stats[ST_CRAFT] += 1
                if inv[j, 2] > 0 and tick % PROC_DUMP_INTERVAL == 0:
                    if _offer(j, I_SIL, -1, tick, ntype, S, cap, boff, delay, gap, brdy, bitm, inv, stats,
                              out_start, out_cnt, out_idx):
                        inv[j, 2] -= 1
    stuck = 0
    for j in range(n):
        if ntype[j] == T_DELAY:
            stuck += S[F_CNT, j]
        elif ntype[j] == T_ROUTER and S[F_RITEM, j] != -1:
            stuck += 1
        elif ntype[j] == T_PROC:
            stuck += inv[j, 0] + inv[j, 1]
    stats[ST_STUCK] = stuck
    return stats


def simulate(g, T=T_TICKS):
    return _simulate(g['ntype'], g['nitem'], g['delay'], g['cap'], g['gap'], g['boff'],
                     g['out_start'], g['out_cnt'], g['out_idx'], g['buf_len'], T)
