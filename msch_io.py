"""Mindustry .msch encode/decode. Format: 'msch' + version(1) + zlib(payload); base64 of the whole thing."""
import base64, struct, zlib
import numpy as np
from config import *

ITEM_ID = {SRC_SAND: 4, SRC_COAL: 5}               # sand=4, coal=5 in Mindustry's item list
ROT = {BELT_E: 0, BELT_N: 1, BELT_W: 2, BELT_S: 3}  # Mindustry rotation: 0=right 1=up 2=left 3=down
ROT_INV = {v: k for k, v in ROT.items()}
NAME = {BELT_N: CONVEYOR_NAME, BELT_E: CONVEYOR_NAME, BELT_S: CONVEYOR_NAME, BELT_W: CONVEYOR_NAME, ROUTER: 'router',
        JUNCTION: 'junction', POWER_NODE: 'power-node', SMELTER: 'silicon-smelter',
        SRC_SAND: 'item-source', SRC_COAL: 'item-source', SINK: 'item-void'}


def _utf(s):
    b = s.encode(); return struct.pack('>H', len(b)) + b


def grid_to_msch_bytes(grid, label="EvoSchematic"):
    R, C = grid.shape
    tiles = []
    for r in range(R):
        for c in range(C):
            v = int(grid[r, c])
            if v == AIR:
                continue
            cfg = b'\x05\x00' + struct.pack('>h', ITEM_ID[v]) if v in ITEM_ID else b'\x00'
            tiles.append((NAME[v], c, R - 1 - r, cfg, ROT.get(v, 0)))   # y axis points up in Mindustry
    names = sorted({t[0] for t in tiles})
    p = struct.pack('>hh', C, R) + bytes([1]) + _utf('name') + _utf(label) + bytes([len(names)])
    p += b''.join(_utf(n) for n in names) + struct.pack('>i', len(tiles))
    for name, x, y, cfg, rot in tiles:
        p += bytes([names.index(name)]) + struct.pack('>i', (x << 16) | (y & 0xFFFF)) + cfg + bytes([rot])
    return b'msch' + bytes([1]) + zlib.compress(p, 9)


def grid_to_msch(grid, label="EvoSchematic"):
    """base64 text: for Mindustry's 'Import from clipboard'."""
    return base64.b64encode(grid_to_msch_bytes(grid, label)).decode()


def msch_to_grid(s, R=N_ROWS, C=N_COLS):
    raw = s if isinstance(s, bytes) else base64.b64decode(s)
    assert raw[:4] == b'msch', "bad header"
    d = zlib.decompress(raw[5:]); pos = 0
    def rd(fmt):
        nonlocal pos
        v = struct.unpack_from('>' + fmt, d, pos); pos += struct.calcsize('>' + fmt); return v
    def utf():
        nonlocal pos
        n, = rd('H'); s = d[pos:pos + n].decode(); pos += n; return s
    w, h = rd('hh')
    for _ in range(rd('B')[0]):
        utf(); utf()
    names = [utf() for _ in range(rd('B')[0])]
    g = np.zeros((h, w), np.int8)
    for _ in range(rd('i')[0]):
        bi, = rd('B'); packed, = rd('i'); x, y = packed >> 16, packed & 0xFFFF
        t, = rd('B'); item = None
        if t == 5:
            rd('B'); item, = rd('h')
        elif t != 0:
            raise ValueError("unsupported config")
        rot, = rd('B'); n = names[bi]; r = h - 1 - y
        g[r, x] = {'conveyor': ROT_INV.get(rot), 'titanium-conveyor': ROT_INV.get(rot), 'armored-conveyor': ROT_INV.get(rot), 'plastanium-conveyor': ROT_INV.get(rot), 'router': ROUTER, 'junction': JUNCTION, 'power-node': POWER_NODE,
                   'silicon-smelter': SMELTER, 'item-void': SINK,
                   'item-source': SRC_SAND if item == 4 else SRC_COAL}[n]
    return g
