#!/usr/bin/env python3
"""CFG-matching method similarity, reimplemented from

    Gyoosik Kim, "Detecting Open Source Software Modules Using Control-Flow
    Graph Matching on Android Platform", M.S. thesis, Dankook University, 2017.

Each method is represented by its simplified control-flow graph (basic blocks
and normal control-flow edges) and the opcode sequence of every basic block.
The similarity of two methods follows Chapter IV of the thesis:

1. Size filters: both CFGs have between `min_blocks` and `max_blocks` basic
   blocks, and the node-count ratio
       theta = min(|G1|, |G2|) / max(|G1|, |G2|)
   is at least the configured threshold (the thesis uses 0.6 .. 1.0).
2. VF2 subgraph isomorphism: the smaller CFG is matched against induced
   subgraphs of the larger one; the first `max_mappings` (100) mappings are
   examined.
3. For every mapping, the mean over mapped block pairs of
       sim(A, B) = 2 * LCS(A, B) / (len(A) + len(B))
   on their opcode sequences. The method similarity is the maximum over the
   examined mappings, or 0 if there is none.

Differences from the thesis implementation: androguard replaces the modified
dexdump, networkx's VF2 replaces Boost's, blocks are compared by opcode
mnemonics instead of opcode bytes, and each pair gets a time limit.

Extension (`Config.mcs`): instead of requiring the whole smaller CFG to be an
induced subgraph of the larger one, find the common connected induced
subgraph with the largest total block similarity (McSplit-style branch and
bound, McCreesh et al., IJCAI 2017, with block similarities as weights) and
score it as  sum of block similarities over mapped blocks / |smaller CFG|.
When the smaller CFG embeds completely this is at least the thesis' score;
when one edge differs, the score drops by about one block instead of to 0.
"""

import signal
from dataclasses import dataclass, field
from functools import lru_cache

import networkx as nx
from networkx.algorithms.isomorphism import DiGraphMatcher

try:  # androguard logs through loguru; keep the output quiet
    from loguru import logger

    logger.remove()
except ImportError:  # pragma: no cover
    pass

from androguard.core.analysis.analysis import MethodAnalysis
from androguard.core.dex import DEX


@dataclass
class Method:
    name: str
    graph: nx.DiGraph
    strings: frozenset = field(default_factory=frozenset)

    @property
    def blocks(self):
        return self.graph.number_of_nodes()


def load_methods(dex_bytes):
    """All methods with code in a dex file, as `Method` objects."""
    dex = DEX(dex_bytes)
    methods = []
    for m in dex.get_encoded_methods():
        if m.get_code() is None:
            continue
        analysis = MethodAnalysis(dex, m)
        blocks = list(analysis.get_basic_blocks().get())
        graph = nx.DiGraph()
        index = {id(bb): i for i, bb in enumerate(blocks)}
        strings = set()
        for i, bb in enumerate(blocks):
            ops = []
            for ins in bb.get_instructions():
                name = ins.get_name()
                # TODO: meant to skip switch / array payloads, but androguard
                #       names them "*-payload": this drops the real
                #       fill-array-data instruction instead and keeps payload
                #       blocks as isolated nodes. Fix it and rerun every
                #       result in results/ together, so they stay comparable.
                if name.endswith("-data"):
                    continue
                ops.append(name)
                if name.startswith("const-string"):
                    strings.add(ins.get_raw_string())
            graph.add_node(i, ops=tuple(ops))
        for i, bb in enumerate(blocks):
            for child in bb.childs:
                j = index.get(id(child[2]))
                if j is not None:
                    graph.add_edge(i, j)
        name = f"{m.get_class_name()}->{m.get_name()}{m.get_descriptor()}"
        methods.append(Method(name, graph, frozenset(strings)))
    return methods


@lru_cache(maxsize=1 << 20)
def block_similarity(a, b):
    """2 * LCS(a, b) / (len(a) + len(b)) for two opcode sequences."""
    if not a and not b:
        return 1.0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return 2.0 * prev[-1] / (len(a) + len(b))


def theta(m1, m2):
    small, large = sorted((m1.blocks, m2.blocks))
    return small / large if large else 1.0


class _Timeout(Exception):
    pass


def _alarm(signum, frame):
    raise _Timeout()


@dataclass
class Config:
    theta: float = 0.6
    min_blocks: int = 5
    max_blocks: int = 200
    max_mappings: int = 100
    time_limit: float = 0.5  # seconds per method pair
    # Extensions beyond the thesis (both off = thesis method):
    # induced=False matches subgraph monomorphisms, so the larger CFG may have
    # extra edges between matched blocks;
    induced: bool = True
    # one_sided_theta=True only rejects targets much *smaller* than the
    # reference, so references inlined into larger target methods survive.
    one_sided_theta: bool = False
    # mcs=True replaces subgraph isomorphism by a maximum-weight common
    # induced subgraph (tolerates missing and extra edges and blocks);
    # mcs_connected=True requires that subgraph to be weakly connected.
    mcs: bool = False
    mcs_connected: bool = False


def size_ok(reference, target, cfg):
    """The thesis' block-count and node-ratio filters."""
    if not (eligible(reference, cfg) and eligible(target, cfg)):
        return False
    if cfg.one_sided_theta:
        return target.blocks >= cfg.theta * reference.blocks
    return theta(reference, target) >= cfg.theta


@dataclass
class Stats:
    pairs: int = 0
    filtered: int = 0
    timeouts: int = 0


def eligible(method, cfg):
    return cfg.min_blocks <= method.blocks <= cfg.max_blocks


class _Adjacency:
    """A CFG prepared for McSplit: per node, the edge label to every
    neighbour (1: node -> u, 2: u -> node, 3: both), self loops and degrees."""

    def __init__(self, graph):
        nodes = list(graph.nodes)
        self.ops = [graph.nodes[v]["ops"] for v in nodes]
        index = {v: i for i, v in enumerate(nodes)}
        self.label = [dict() for _ in nodes]
        self.loop = [False] * len(nodes)
        for a, b in graph.edges:
            i, j = index[a], index[b]
            if i == j:
                self.loop[i] = True
                continue
            self.label[i][j] = self.label[i].get(j, 0) | 1
            self.label[j][i] = self.label[j].get(i, 0) | 2
        self.degree = [len(d) for d in self.label]


def _adjacency(method):
    adj = method.__dict__.get("_adj")
    if adj is None:
        adj = method.__dict__["_adj"] = _Adjacency(method.graph)
    return adj


def max_common_subgraph(g1, g2, weight=None, at_least=0.0, connected=True):
    """Maximum-weight common induced subgraph of two `_Adjacency` graphs.

    McSplit: nodes of g1 and g2 that are still mappable are kept in classes of
    equal edge labels to every node mapped so far. Mapping node v of g1 to
    node w of g2 is worth `weight(v, w)` in [0, 1] (1 if `weight` is None, so
    the result is a maximum common subgraph). A class can add at most
    min(|left|, |right|), the sum over its left nodes of their best weight,
    and the same over its right nodes; the bound is the total over classes.
    With `connected`, only nodes adjacent to the mapped part are added, so the
    result is (weakly) connected.

    Returns the heaviest mapping found that weighs more than `at_least`, as a
    list of (g1 node, g2 node), or [] if there is none. The search is
    "anytime": if a `_Timeout` interrupts it, the best mapping found so far is
    in the exception's `mapping` attribute.
    """
    n1, n2 = len(g1.loop), len(g2.loop)
    if weight is None:
        w12 = None
        rowmax, colmax = [1.0] * n1, [1.0] * n2
    else:
        w12 = [[weight(v, w) for w in range(n2)] for v in range(n1)]
        rowmax = [max(row) for row in w12]
        colmax = [max(w12[v][w] for v in range(n1)) for w in range(n2)]
    best = {"weight": at_least, "mapping": []}
    mapping = []
    current = [0.0]

    def search(classes):
        if current[0] > best["weight"] + 1e-12:
            best["weight"] = current[0]
            best["mapping"] = list(mapping)
        bound = current[0]
        for left, right, _ in classes:
            bound += min(min(len(left), len(right)),
                         sum(rowmax[u] for u in left),
                         sum(colmax[x] for x in right))
        if bound <= best["weight"] + 1e-12:
            return
        if connected and mapping:
            candidates = [c for c in classes if c[2]]
        else:
            candidates = classes
        if not candidates:
            return
        chosen = min(candidates, key=lambda c: max(len(c[0]), len(c[1])))
        left, right, _ = chosen
        v = max(left, key=lambda u: (g1.degree[u], -u))
        if w12 is not None:
            row = w12[v]
            right = sorted(right, key=lambda w: -row[w])
        lab_v = g1.label[v]
        for w in right:
            lab_w = g2.label[w]
            refined = []
            for cl, cr, cadj in classes:
                lg = ([], [], [], [])
                for u in cl:
                    if u != v:
                        lg[lab_v.get(u, 0)].append(u)
                rg = ([], [], [], [])
                for x in cr:
                    if x != w:
                        rg[lab_w.get(x, 0)].append(x)
                for k in range(4):
                    if lg[k] and rg[k]:
                        refined.append((lg[k], rg[k], cadj or k != 0))
            gain = 1.0 if w12 is None else w12[v][w]
            mapping.append((v, w))
            current[0] += gain
            search(refined)
            current[0] -= gain
            mapping.pop()
        # v stays unmapped
        rest = [u for u in left if u != v]
        search([c for c in classes if c is not chosen] +
               ([(rest, chosen[1], chosen[2])] if rest else []))

    # Self loops must match: two initial classes.
    classes = []
    for loop in (False, True):
        cl = [v for v in range(n1) if g1.loop[v] == loop]
        cr = [w for w in range(n2) if g2.loop[w] == loop]
        if cl and cr:
            classes.append((cl, cr, False))
    try:
        search(classes)
    except _Timeout as e:
        e.mapping = best["mapping"]
        raise
    return best["mapping"]


def _mcs_similarity(small, large, cfg, stats, floor):
    g1, g2 = _adjacency(small), _adjacency(large)
    n = len(g1.ops)

    def weight(v, w):
        return block_similarity(g1.ops[v], g2.ops[w])

    old = signal.signal(signal.SIGALRM, _alarm)
    signal.setitimer(signal.ITIMER_REAL, cfg.time_limit)
    try:
        # score = weight / n, so only mappings heavier than floor * n can
        # beat `floor`.
        mapping = max_common_subgraph(g1, g2, weight, floor * n,
                                      cfg.mcs_connected)
    except _Timeout as e:
        mapping = getattr(e, "mapping", [])
        if stats is not None:
            stats.timeouts += 1
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
    return sum(weight(v, w) for v, w in mapping) / n


def method_similarity(m1, m2, cfg, stats=None, floor=0.0):
    """Similarity of two methods in [0, 1] (0 when filtered out).

    With `cfg.mcs`, results below `floor` may be reported as lower than they
    are (the search skips mappings that cannot reach `floor`)."""
    if stats is not None:
        stats.pairs += 1
    if not size_ok(m1, m2, cfg):
        if stats is not None:
            stats.filtered += 1
        return 0.0
    small, large = (m1, m2) if m1.blocks <= m2.blocks else (m2, m1)
    if cfg.mcs:
        return _mcs_similarity(small, large, cfg, stats, floor)
    matcher = DiGraphMatcher(large.graph, small.graph)
    mappings = (matcher.subgraph_isomorphisms_iter() if cfg.induced
                else matcher.subgraph_monomorphisms_iter())
    best = 0.0
    old = signal.signal(signal.SIGALRM, _alarm)
    signal.setitimer(signal.ITIMER_REAL, cfg.time_limit)
    try:
        for k, mapping in enumerate(mappings):
            total = 0.0
            for large_node, small_node in mapping.items():
                total += block_similarity(large.graph.nodes[large_node]["ops"],
                                          small.graph.nodes[small_node]["ops"])
            best = max(best, total / len(mapping))
            if best >= 1.0 or k + 1 >= cfg.max_mappings:
                break
    except _Timeout:
        if stats is not None:
            stats.timeouts += 1
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
    return best


def best_match(reference, targets, cfg, stats=None, floor=0.0):
    """The target method most similar to `reference`: (similarity, method).

    Only matches of at least `floor` are guaranteed to be found; below it the
    result may be (0.0, None)."""
    best = (0.0, None)
    for target in targets:
        if not size_ok(reference, target, cfg):
            if stats is not None:
                stats.pairs += 1
                stats.filtered += 1
            continue
        sim = method_similarity(reference, target, cfg, stats,
                                max(floor - 1e-9, best[0]))
        if sim > best[0]:
            best = (sim, target)
            if sim >= 1.0:
                break
    return best
