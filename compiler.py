"""Matrix -> flat directed graph (arrays). Straight belt runs collapse into one delay-line node."""
from collections import defaultdict
import numpy as np
from config import *

_NB = ((-1, 0), (0, 1), (1, 0), (0, -1))


def compile_grid(grid):
    R, C = grid.shape
    g = grid.tolist()
    owner = [[-1] * C for _ in range(R)]
    smelters, p3 = [], 0
    for r in range(R):
        for c in range(C):
            if g[r][c] != SMELTER:
                continue
            cells = foot_cells(r, c)
            ok = all(0 <= x < R and 0 <= y < C for x, y in cells)
            if ok:
                for x, y in cells:
                    if (x, y) != (r, c) and g[x][y] != AIR:
                        ok = False
                    if owner[x][y] >= 0:
                        ok = False
            if ok:
                for x, y in cells:
                    owner[x][y] = len(smelters)
                smelters.append((r, c))
            else:
                p3 += 1                          # invalid / overlapping smelter -> dead block

    inb = lambda r, c: 0 <= r < R and 0 <= c < C
    ntype, nitem, ndelay, ncap, ngap, ntiles, pairs = [], [], [], [], [], [], []

    def new_node(t, item=-1, delay=0, cap=0, gap=0, tiles=0, prs=()):
        ntype.append(t); nitem.append(item); ndelay.append(delay); ncap.append(cap)
        ngap.append(gap); ntiles.append(tiles); pairs.append(list(prs))
        return len(ntype) - 1

    def nbrs(r, c):
        return [((r + a, c + b), (r, c)) for a, b in _NB if inb(r + a, c + b)]

    proc_node = []
    for (r, c) in smelters:
        prs = []
        for fr, fc in foot_cells(r, c):
            for a, b in _NB:
                tr, tc = fr + a, fc + b
                if inb(tr, tc) and owner[tr][tc] != owner[r][c]:
                    prs.append(((tr, tc), (fr, fc)))
        proc_node.append(new_node(T_PROC, prs=prs))

    router_node, sink_node = {}, None
    sources = []
    junctions, belts = [], []
    for r in range(R):
        for c in range(C):
            v = g[r][c]
            if v == ROUTER:
                router_node[(r, c)] = new_node(T_ROUTER, prs=nbrs(r, c))
            elif v == SINK:
                if sink_node is None:
                    sink_node = new_node(T_SINK)          # all sink tiles share one counting node
            elif v in (SRC_SAND, SRC_COAL):
                sources.append(new_node(T_SRC, I_SAND if v == SRC_SAND else I_COAL, prs=nbrs(r, c)))
            elif v == JUNCTION:
                junctions.append((r, c))
            elif 1 <= v <= 4:
                belts.append((r, c))
    sink_tiles = {(r, c) for r in range(R) for c in range(C) if g[r][c] == SINK}

    def accepts(t, p):
        r, c = t
        if owner[r][c] >= 0:
            return True
        v = g[r][c]
        if 1 <= v <= 4:
            dr, dc = DIR_VEC[v]
            if (r + dr, c + dc) == p:
                return False                     # belts never accept from the front
            br, bc = r - dr, c - dc
            if CONVEYOR_RULE == 'armored':       # only conveyors on the sides; any block directly behind
                return p == (br, bc) or 1 <= g[p[0]][p[1]] <= 4
            if CONVEYOR_RULE == 'stack':         # plastanium: mid-run tiles accept only from behind
                if 0 <= br < R and 0 <= bc < C and g[br][bc] == v:
                    return p == (br, bc)
            return True
        return v in (ROUTER, JUNCTION, SINK)

    # --- feeders of each belt tile -> decides where chains must be split
    feeders = defaultdict(set)
    def add_feed(t, p):
        if inb(*t) and 1 <= g[t[0]][t[1]] <= 4 and accepts(t, p):
            feeders[t].add(p)
    for n in range(len(ntype)):
        if ntype[n] in (T_SRC, T_ROUTER, T_PROC):
            for t, p in pairs[n]:
                add_feed(t, p)
    for (r, c) in belts:
        dr, dc = DIR_VEC[g[r][c]]
        add_feed((r + dr, c + dc), (r, c))
    for (r, c) in junctions:
        for a, b in _NB:
            add_feed((r + a, c + b), (r, c))

    beltset = set(belts)
    def is_cont(t):
        e = g[t[0]][t[1]]
        dr, dc = DIR_VEC[e]
        b = (t[0] - dr, t[1] - dc)
        return b in beltset and g[b[0]][b[1]] == e and feeders[t] == {b}

    head_node = {}
    for t in belts:
        if is_cont(t):
            continue
        e = g[t[0]][t[1]]
        dr, dc = DIR_VEC[e]
        cur, L = t, 1
        while True:
            nxt = (cur[0] + dr, cur[1] + dc)
            if nxt in beltset and is_cont(nxt):
                cur, L = nxt, L + 1
            else:
                break
        nid = new_node(T_DELAY, delay=int(round(L * BELT_TICKS_PER_TILE)), cap=L * BELT_CAP_PER_TILE,
                       gap=BELT_MIN_GAP, tiles=L, prs=[((cur[0] + dr, cur[1] + dc), cur)])
        head_node[t] = nid

    lane_node = {}
    def resolve(t, p):
        r, c = t
        if not inb(r, c):
            return -1
        if owner[r][c] >= 0:
            return proc_node[owner[r][c]]
        v = g[r][c]
        if 1 <= v <= 4:
            if not accepts(t, p):
                return -1
            return head_node.get(t, -1)
        if v == ROUTER:
            return router_node[t]
        if v == SINK:
            return sink_node if sink_node is not None else -1
        if v == JUNCTION:
            d = (r - p[0], c - p[1])
            if abs(d[0]) + abs(d[1]) != 1:
                return -1
            if (t, d) not in lane_node:
                lane_node[(t, d)] = new_node(T_DELAY, delay=JUNCTION_DELAY, cap=JUNCTION_CAP, gap=JUNCTION_GAP,
                                             tiles=1, prs=[((r + d[0], c + d[1]), t)])
            return lane_node[(t, d)]
        return -1

    outs, i = [], 0
    while i < len(ntype):                         # lanes get appended while we iterate
        o = []
        for t, p in pairs[i]:
            j = resolve(t, p)
            if j >= 0 and j not in o:
                o.append(j)
        outs.append(o)
        i += 1

    p2 = 0
    for n in range(len(ntype)):
        if ntype[n] == T_DELAY and not outs[n]:
            p2 += ntiles[n]                       # dead-end belt run
        elif ntype[n] == T_ROUTER and not outs[n]:
            p2 += 1

    n = len(ntype)
    out_cnt = np.array([len(o) for o in outs], np.int32)
    out_start = np.concatenate(([0], np.cumsum(out_cnt)[:-1])).astype(np.int32) if n else np.zeros(0, np.int32)
    out_idx = np.array([x for o in outs for x in o] or [0], np.int32)
    cap = np.array(ncap, np.int32)
    boff = np.concatenate(([0], np.cumsum(cap)[:-1])).astype(np.int32) if n else np.zeros(0, np.int32)
    return dict(ntype=np.array(ntype, np.int32), nitem=np.array(nitem, np.int32),
                delay=np.array(ndelay, np.int32), cap=cap, gap=np.array(ngap, np.int32), boff=boff,
                out_start=out_start, out_cnt=out_cnt, out_idx=out_idx, buf_len=int(cap.sum()),
                p2=p2, p3=p3, n_smelters=len(smelters), n_nodes=n)
