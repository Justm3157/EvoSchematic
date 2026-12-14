"""Constructive seeding: random valid factories with 1+ smelters.
Each extra smelter either gets its own belts (BFS-routed, junction hops allowed) or TAPS an existing belt:
a straight belt tile becomes a router, a branch is routed from it, and the new output merges into an existing
output belt. Tapped layouts share belts, so conveyor speed (basic vs titanium) really matters for them."""
from collections import deque
from config import *

_NB = ((-1, 0), (0, 1), (1, 0), (0, -1))
_DIR = {(-1, 0): BELT_N, (0, 1): BELT_E, (1, 0): BELT_S, (0, -1): BELT_W}


def _bfs(starts, goal, blocked, no_cross, g, rng):
    """returns (path, junction_cells) or None"""
    inb = lambda c: 0 <= c[0] < N_ROWS and 0 <= c[1] < N_COLS
    q, par, seen = deque(), {}, set()
    starts = list(starts)
    rng.shuffle(starts)
    for s in starts:
        if s not in blocked and g[s] == AIR:
            par[s] = None; seen.add(s); q.append(s)
    while q:
        cur = q.popleft()
        if goal(cur):
            path, junc = [], set()
            while cur is not None:
                path.append(cur)
                p = par[cur]
                if isinstance(p, tuple) and p and p[0] == 'J':
                    junc.add(p[1]); path.append(p[1]); cur = p[2]; continue
                cur = p
            return path[::-1], junc
        nb = list(_NB); rng.shuffle(nb)
        for m in nb:
            n = (cur[0] + m[0], cur[1] + m[1])
            if not inb(n):
                continue
            if n not in blocked and g[n] == AIR and n not in seen:
                par[n] = cur; seen.add(n); q.append(n)
            elif int(g[n]) in DIR_VEC and n not in no_cross:          # hop over a straight belt with a junction
                d = DIR_VEC[int(g[n])]
                t = (n[0] + m[0], n[1] + m[1])
                pred, succ = (n[0] - d[0], n[1] - d[1]), (n[0] + d[0], n[1] + d[1])
                if (m[0] * d[0] + m[1] * d[1] == 0 and inb(t) and t not in blocked and g[t] == AIR and t not in seen
                        and inb(pred) and g[pred] == g[n] and inb(succ) and g[succ] != AIR):
                    par[t] = ('J', n, cur); seen.add(t); q.append(t)
    return None


def _lay(g, path, junc, final_to):
    for i, cell in enumerate(path):
        if cell in junc:
            g[cell] = JUNCTION
            continue
        nxt = path[i + 1] if i + 1 < len(path) else final_to(cell)
        g[cell] = _DIR[(nxt[0] - cell[0], nxt[1] - cell[1])]


def random_layout(rng, n_smelters=None):
    ks = list(range(1, MAX_SEED_SMELTERS + 1))
    k = n_smelters or rng.choices(ks, weights=([3, 5, 3] + [2] * len(ks))[:len(ks)])[0]
    while True:
        try:
            return _try_layout(rng, k)
        except RuntimeError:
            if k == 1:
                raise
            k -= 1


def _try_layout(rng, k):
    sands = [p for p, v in FIXED_TILES.items() if v == SRC_SAND]
    coals = [p for p, v in FIXED_TILES.items() if v == SRC_COAL]
    sinks = [p for p, v in FIXED_TILES.items() if v == SINK]
    around = lambda q: {(q[0] + a, q[1] + b) for a, b in _NB}
    around_all = lambda qs: set().union(*[around(q) for q in qs])
    ring = lambda foot: {c for f in foot for c in around(f)} - foot
    inb = lambda c: 0 <= c[0] < N_ROWS and 0 <= c[1] < N_COLS
    near_sink = lambda c: any(abs(c[0] - s[0]) + abs(c[1] - s[1]) == 1 for s in sinks)
    for _ in range(150):
        centers = []
        for _ in range(k):
            for _ in range(60):
                c = (rng.randrange(N_ROWS), rng.randrange(N_COLS))
                cells = foot_cells(*c)
                if (all(0 <= x < N_ROWS and 0 <= y < N_COLS and (x, y) not in FIXED_TILES for x, y in cells)
                        and all(max(abs(c[0] - o[0]), abs(c[1] - o[1])) >= SMELTER_SIZE + 1 for o in centers)):
                    centers.append(c); break
        if len(centers) < k:
            continue
        foots = [set(foot_cells(r, c)) for r, c in centers]
        rings = [ring(f) for f in foots]
        g = fixed_grid()
        for c in centers:
            g[c] = SMELTER
        used = set(FIXED_TILES).union(*foots)
        src_adj = around_all(sands + coals)
        any_ring = set().union(*rings)
        lines = {'sand': [], 'coal': [], 'out': []}

        def route_out(i, merge):
            starts = [x for x in rings[i] if inb(x) and x not in used]
            blocked = (((used | src_adj) - set(starts)) | used)
            if merge:
                outc = {c for p in lines['out'] for c in p if int(g[c]) in DIR_VEC}
                front = lambda o: (o[0] + DIR_VEC[int(g[o])][0], o[1] + DIR_VEC[int(g[o])][1])
                tgt = lambda c: next((o for o in around(c) if o in outc and c != front(o)), None)
                res = _bfs(starts, lambda c: tgt(c) is not None, blocked, any_ring | src_adj, g, rng)
                if res:
                    _lay(g, res[0], res[1], tgt); used.update(res[0]); lines['out'].append(res[0])
                    return True
            res = _bfs(starts, near_sink, blocked, any_ring | src_adj, g, rng)
            if res is None:
                return False
            _lay(g, res[0], res[1], lambda c: next(s for s in sinks if abs(c[0] - s[0]) + abs(c[1] - s[1]) == 1))
            used.update(res[0]); lines['out'].append(res[0])
            return True

        def line_own(i):
            foot = foots[i]
            others_ring = set().union(*[r for j, r in enumerate(rings) if j != i]) if k > 1 else set()
            adj_foot = lambda c: any((c[0] + a, c[1] + b) in foot for a, b in _NB)
            into = lambda c: next((c[0] + a, c[1] + b) for a, b in _NB if (c[0] + a, c[1] + b) in foot)
            for tag, srcs, oth in (('sand', sands, coals), ('coal', coals, sands)):
                blocked = used | others_ring | (around_all(oth) - set(FIXED_TILES))
                res = _bfs([x for x in around_all(srcs) if inb(x)], adj_foot, blocked, any_ring | src_adj, g, rng)
                if res is None:
                    return False
                _lay(g, res[0], res[1], into); used.update(res[0]); lines[tag].append(res[0])
            return route_out(i, False)

        def line_tap(i):
            foot = foots[i]
            others_ring = set().union(*[r for j, r in enumerate(rings) if j != i])
            adj_foot = lambda c: any((c[0] + a, c[1] + b) in foot for a, b in _NB)
            into = lambda c: next((c[0] + a, c[1] + b) for a, b in _NB if (c[0] + a, c[1] + b) in foot)
            for tag, oth in (('sand', coals), ('coal', sands)):
                cands = []
                for path in lines[tag]:
                    for j in range(1, len(path) - 1):
                        c, v = path[j], int(g[path[j]])
                        if v not in DIR_VEC or c in any_ring or c in src_adj:
                            continue
                        d = DIR_VEC[v]
                        if (path[j - 1] != (c[0] - d[0], c[1] - d[1]) or int(g[path[j - 1]]) != v
                                or path[j + 1] != (c[0] + d[0], c[1] + d[1])):
                            continue
                        sides = [(c[0] + d[1], c[1] - d[0]), (c[0] - d[1], c[1] + d[0])]
                        if any(inb(s_) and g[s_] != AIR for s_ in sides):
                            continue
                        cands += [(c, s_) for s_ in sides if inb(s_) and s_ not in others_ring]
                rng.shuffle(cands)
                done = False
                for c, s_ in cands[:15]:
                    old = g[c]; g[c] = ROUTER
                    blocked = used | others_ring | (around_all(oth) - set(FIXED_TILES))
                    res = _bfs([s_], adj_foot, blocked, any_ring | src_adj, g, rng)
                    if res:
                        _lay(g, res[0], res[1], into); used.update(res[0]); lines[tag].append(res[0]); done = True
                        break
                    g[c] = old
                if not done:
                    return False
            return route_out(i, True)

        ok = True
        for i in range(k):
            snap = (g.copy(), set(used), {t: [list(p) for p in v] for t, v in lines.items()})
            tap = i > 0 and rng.random() < SEED_TAP_PROB
            done = line_tap(i) if tap else line_own(i)
            if not done and i > 0:                                   # fall back to the other style
                g[:] = snap[0]; used.clear(); used.update(snap[1])
                for t in lines: lines[t] = [list(p) for p in snap[2][t]]
                done = line_own(i) if tap else line_tap(i)
            if not done:
                ok = False; break
        if ok:
            return g
    raise RuntimeError("could not seed a layout")
