import io, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from config import *

_COL = {ROUTER: '#f0a030', JUNCTION: '#9a70d0', POWER_NODE: '#e06090', SRC_SAND: '#d8c070',
        SRC_COAL: '#303030', SINK: '#40b060'}
_LAB = {ROUTER: 'R', JUNCTION: 'J', POWER_NODE: 'P', SRC_SAND: 'sand', SRC_COAL: 'coal', SINK: 'out'}


def draw(grid, path, title=""):
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    R, C = grid.shape
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.set_xlim(0, C); ax.set_ylim(R, 0); ax.set_aspect('equal')
    ax.set_xticks(range(C + 1)); ax.set_yticks(range(R + 1)); ax.grid(True, color='#ddd'); ax.tick_params(labelsize=0)
    for r in range(R):
        for c in range(C):
            v = int(grid[r, c])
            if v == SMELTER:
                cells = foot_cells(r, c)
                r0, c0 = min(x for x, _ in cells), min(y for _, y in cells)
                ax.add_patch(Rectangle((c0, r0), SMELTER_SIZE, SMELTER_SIZE, fc='#d06050', ec='k', alpha=.8))
                ax.text(c0 + SMELTER_SIZE / 2, r0 + SMELTER_SIZE / 2, 'Si\nsmelter', ha='center', va='center',
                        fontsize=7, color='w')
            elif v in _COL:
                ax.add_patch(Rectangle((c, r), 1, 1, fc=_COL[v], ec='k'))
                ax.text(c + .5, r + .5, _LAB[v], ha='center', va='center', fontsize=7, color='w')
            elif v in DIR_VEC:
                dr, dc = DIR_VEC[v]
                ax.add_patch(Rectangle((c, r), 1, 1, fc='#bbb', ec='#888'))
                ax.annotate('', xy=(c + .5 + .35 * dc, r + .5 + .35 * dr), xytext=(c + .5 - .35 * dc, r + .5 - .35 * dr),
                            arrowprops=dict(arrowstyle='-|>', color='k', lw=1.2))
    ax.set_title(title, fontsize=9)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=110)          # render in memory, then write the file ourselves
    plt.close(fig)
    with open(path, 'wb') as f:
        f.write(buf.getvalue())
