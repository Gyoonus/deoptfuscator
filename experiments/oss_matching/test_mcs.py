#!/usr/bin/env python3
"""Checks cfgmatch.max_common_subgraph against brute force on random small
directed graphs (with self loops), for unit and random weights, connected
and not, and its `at_least` pruning.

    python3 experiments/oss_matching/test_mcs.py
"""

import itertools
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import networkx as nx  # noqa: E402

import cfgmatch  # noqa: E402


def random_graph(n, p, rng):
    g = nx.DiGraph()
    g.add_nodes_from((i, {"ops": ()}) for i in range(n))
    g.add_edges_from((i, j) for i in range(n) for j in range(n)
                     if rng.random() < p)
    return g


def is_common_subgraph(g1, g2, mapping, connected):
    left = [a for a, _ in mapping]
    right = [x for _, x in mapping]
    if len(set(left)) != len(left) or len(set(right)) != len(right):
        return False
    for (a, x), (b, y) in itertools.product(mapping, mapping):
        if (g1.has_edge(a, b), g1.has_edge(b, a)) != \
                (g2.has_edge(x, y), g2.has_edge(y, x)):
            return False
    return not (connected and mapping and
                not nx.is_weakly_connected(g1.subgraph(left)))


def brute_force(g1, g2, connected, weights=None):
    best = 0.0
    for k in range(1, min(len(g1), len(g2)) + 1):
        for s1 in itertools.combinations(range(len(g1)), k):
            for s2 in itertools.permutations(range(len(g2)), k):
                mapping = list(zip(s1, s2))
                w = sum(weights[a][x] for a, x in mapping) if weights else k
                if w > best + 1e-12 and \
                        is_common_subgraph(g1, g2, mapping, connected):
                    best = w
    return best


def main():
    rng = random.Random(1)
    for _ in range(300):
        n1, n2 = rng.randint(1, 5), rng.randint(1, 6)
        p = rng.choice([0.15, 0.3, 0.5])
        g1, g2 = random_graph(n1, p, rng), random_graph(n2, p, rng)
        a1, a2 = cfgmatch._Adjacency(g1), cfgmatch._Adjacency(g2)
        weights = [[rng.choice([0.0, 0.3, 0.5, 0.9, 1.0]) for _ in range(n2)]
                   for _ in range(n1)]
        for connected in (False, True):
            m = cfgmatch.max_common_subgraph(a1, a2, None, 0, connected)
            assert is_common_subgraph(g1, g2, m, connected)
            size = brute_force(g1, g2, connected)
            assert len(m) == size
            assert cfgmatch.max_common_subgraph(a1, a2, None, size,
                                                connected) == []
            m = cfgmatch.max_common_subgraph(
                a1, a2, lambda v, w: weights[v][w], 0, connected)
            assert is_common_subgraph(g1, g2, m, connected)
            got = sum(weights[a][x] for a, x in m)
            assert abs(got - brute_force(g1, g2, connected, weights)) < 1e-9
    print("ok")


if __name__ == "__main__":
    main()
