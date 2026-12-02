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
                if name.endswith("-data"):  # switch / array payloads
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


def method_similarity(m1, m2, cfg, stats=None):
    """Similarity of two methods in [0, 1] (0 when filtered out)."""
    if stats is not None:
        stats.pairs += 1
    if not size_ok(m1, m2, cfg):
        if stats is not None:
            stats.filtered += 1
        return 0.0
    small, large = (m1, m2) if m1.blocks <= m2.blocks else (m2, m1)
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


def best_match(reference, targets, cfg, stats=None):
    """The target method most similar to `reference`: (similarity, method)."""
    best = (0.0, None)
    for target in targets:
        if not size_ok(reference, target, cfg):
            if stats is not None:
                stats.pairs += 1
                stats.filtered += 1
            continue
        sim = method_similarity(reference, target, cfg, stats)
        if sim > best[0]:
            best = (sim, target)
            if sim >= 1.0:
                break
    return best
