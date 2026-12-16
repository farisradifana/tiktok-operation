"""Left-to-right layered layout for the small diagrams of the Data architecture page (ontology, knowledge graph,
lineage). It replaces Graphviz, which the browser page does not have: ranks by longest path, order inside a rank by
the mean position of the predecessors, edges as cubic curves with the label at the middle.

Output is numbers and plain text only; app.js draws it as SVG with textContent.
"""
from __future__ import annotations

from dataclasses import dataclass, field

CHAR_W, LINE_H, PAD_X, PAD_Y = 6.6, 15, 14, 9
GAP_X, GAP_Y, MARGIN = 96, 16, 8

STYLES = {  # fill, stroke, text: readable in light and dark (the page puts the SVG on the card surface)
    "entity": ("rgba(254,44,85,0.10)", "#FE2C55", None),
    "seller": ("#FE2C55", "#FE2C55", "#ffffff"),
    "product": ("rgba(37,244,238,0.14)", "#1BB5B0", None),
    "violation": ("rgba(255,176,46,0.18)", "#E39A1F", None),
    "investigation": ("rgba(139,92,246,0.14)", "#8B5CF6", None),
    "enforcement": ("rgba(254,44,85,0.14)", "#FE2C55", None),
    "appeal": ("rgba(154,154,163,0.16)", "#9A9AA3", None),
    "file": ("rgba(154,154,163,0.16)", "#9A9AA3", None),
    "batch": ("#FE2C55", "#FE2C55", "#ffffff"),
}


@dataclass
class Graph:
    nodes: dict[str, tuple[str, str]] = field(default_factory=dict)  # id -> (label with \n, style)
    edges: list[tuple[str, str, str, bool]] = field(default_factory=list)  # (from, to, label, dashed)

    def node(self, id_: str, text: str, style: str = "entity") -> str:
        self.nodes.setdefault(id_, (text, style))
        return id_

    def edge(self, a: str, b: str, text: str = "", dashed: bool = False) -> None:
        if (a, b, text, dashed) not in self.edges:
            self.edges.append((a, b, text, dashed))


def _ranks(ids: list[str], edges: list[tuple[str, str, str, bool]]) -> dict[str, int]:
    """Longest path from a source, ignoring dashed edges (feedback arrows) and edges that would close a cycle."""
    succ: dict[str, list[str]] = {i: [] for i in ids}
    for a, b, _, dashed in edges:
        if not dashed and a != b:
            succ[a].append(b)
    rank = {i: 0 for i in ids}
    state: dict[str, int] = {}

    def visit(n: str, stack: set) -> None:
        stack.add(n)
        for m in succ[n]:
            if m in stack:
                continue  # cycle: drop this edge from the ranking
            if rank[m] < rank[n] + 1:
                rank[m] = rank[n] + 1
                visit(m, stack)
        stack.discard(n)
        state[n] = 1

    indeg = {i: 0 for i in ids}
    for a in ids:
        for b in succ[a]:
            indeg[b] += 1
    for s in [i for i in ids if indeg[i] == 0] or ids[:1]:
        visit(s, set())
    for i in ids:
        if i not in state:
            visit(i, set())
    return rank


def layout(g: Graph) -> dict:
    ids = list(g.nodes)
    if not ids:
        return {"width": 0, "height": 0, "nodes": [], "edges": []}
    rank = _ranks(ids, g.edges)
    size = {}
    for i in ids:
        lines = g.nodes[i][0].split("\n")
        size[i] = (max(len(s) for s in lines) * CHAR_W + 2 * PAD_X, len(lines) * LINE_H + 2 * PAD_Y)
    cols: dict[int, list[str]] = {}
    for i in ids:
        cols.setdefault(rank[i], []).append(i)
    pred: dict[str, list[str]] = {i: [] for i in ids}
    for a, b, _, dashed in g.edges:
        if not dashed:
            pred[b].append(a)

    # x per column: widest node of the column, then the gap that holds the edge labels
    xs, x = {}, MARGIN
    for r in sorted(cols):
        xs[r] = x
        x += max(size[i][0] for i in cols[r]) + GAP_X
    width = x - GAP_X + MARGIN

    # order inside a column by the mean index of the predecessors, two sweeps
    pos = {i: k for r in cols for k, i in enumerate(cols[r])}
    for _ in range(2):
        for r in sorted(cols):
            if r == 0:
                continue
            cols[r].sort(key=lambda i: (sum(pos[p] for p in pred[i]) / len(pred[i])) if pred[i] else pos[i])
            for k, i in enumerate(cols[r]):
                pos[i] = k

    heights = {r: sum(size[i][1] for i in cols[r]) + GAP_Y * (len(cols[r]) - 1) for r in cols}
    height = max(heights.values()) + 2 * MARGIN
    box = {}
    for r, members in cols.items():
        y = MARGIN + (height - 2 * MARGIN - heights[r]) / 2
        for i in members:
            w, h = size[i]
            box[i] = (xs[r], y, w, h)
            y += h + GAP_Y

    nodes = []
    for i in ids:
        x0, y0, w, h = box[i]
        fill, stroke, color = STYLES.get(g.nodes[i][1], STYLES["entity"])
        nodes.append({"id": i, "lines": g.nodes[i][0].split("\n"), "x": round(x0, 1), "y": round(y0, 1),
                      "w": round(w, 1), "h": round(h, 1), "fill": fill, "stroke": stroke, "color": color})
    edges = []
    for a, b, text, dashed in g.edges:
        ax, ay, aw, ah = box[a]
        bx, by, bw, bh = box[b]
        if rank[b] > rank[a]:
            x1, y1, x2, y2 = ax + aw, ay + ah / 2, bx, by + bh / 2
            dx = (x2 - x1) / 2
            d = f"M{x1:.1f},{y1:.1f} C{x1 + dx:.1f},{y1:.1f} {x2 - dx:.1f},{y2:.1f} {x2:.1f},{y2:.1f}"
            lx, ly = (x1 + x2) / 2, (y1 + y2) / 2
        else:  # backwards or same column: loop under both nodes
            x1, y1, x2, y2 = ax + aw / 2, ay + ah, bx + bw / 2, by + bh
            low = max(y1, y2) + 28
            d = f"M{x1:.1f},{y1:.1f} C{x1:.1f},{low:.1f} {x2:.1f},{low:.1f} {x2:.1f},{y2:.1f}"
            lx, ly = (x1 + x2) / 2, low - 6
            height = max(height, low + MARGIN)
        edges.append({"d": d, "label": text, "lx": round(lx, 1), "ly": round(ly, 1), "dashed": dashed})
    return {"width": round(width, 1), "height": round(height, 1), "nodes": nodes, "edges": edges}


def element(g: Graph, alt: str) -> dict:
    return {"kind": "graph", "alt": alt, **layout(g)}
