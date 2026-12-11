"""Run deobfuscate-so on one file with the parity evaluator (parity.py)
beside every satisfiability query of the provers (common.may_hold, and
angr's own), and count what it would have decided: the solver's answer
is the one used, so the output is the tool's. Prints, and writes to
JSON if given, the queries, how many the evaluator decides (on the extra
constraints alone, or with the solver's), the time of the solver on
those and on the others, the evaluator's time, and any disagreement.

    python3 experiments/native_bcf/parity_shadow.py FILE OUT [JSON]

Results in README.md ("Counters")."""

import collections
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)),
                                "src"))
sys.path.insert(0, HERE)
from angr import claripy
from angr.state_plugins.solver import SimSolver
from deopt.native import common
from deopt.native.bcf import deobfuscate_so

import parity

S = collections.defaultdict(lambda: collections.Counter())
T = collections.defaultdict(float)
BAD = []


def shadow(site, constraints, extra, run):
    t = time.time()
    try:
        r = run()
        timeout = False
    except claripy.errors.ClaripySolverInterruptError:
        r, timeout = None, True
    dz = time.time() - t
    T[site, "z3"] += dz
    t = time.time()
    pe = parity.decide(claripy.And(*extra)) if extra else None
    pc = pe
    if pe is None:
        allc = list(constraints) + list(extra)
        pc = parity.decide(claripy.And(*allc)) if allc else None
    dp = time.time() - t
    T[site, "parity"] += dp
    c = S[site]
    c["calls"] += 1
    if timeout:
        c["z3_timeout"] += 1
    if pc is None:
        c["undecided"] += 1
        T[site, "z3_undecided"] += dz
        return r, timeout
    key = "unsat" if pc is False else "sat"
    c[key + ("_extra" if pe is not None else "_all")] += 1
    T[site, "z3_decided"] += dz
    if timeout:
        c["timeout_decided_" + key] += 1
    elif bool(r) != bool(pc):
        c["DISAGREE"] += 1
        BAD.append((site, str(claripy.And(*extra))[:300], r, pc))
    return r, timeout


orig_may_hold = common.may_hold


def may_hold(solver, *extra):
    r, timeout = shadow("may_hold", solver.constraints, extra,
                        lambda: solver.satisfiable(extra_constraints=list(extra)))
    return True if timeout else r


for mod in list(sys.modules.values()):
    if mod is not None and getattr(mod, "__name__", "").startswith("deopt.native") \
            and getattr(mod, "may_hold", None) is orig_may_hold:
        mod.may_hold = may_hold

orig_sat = SimSolver.satisfiable


def satisfiable(self, extra_constraints=(), exact=None):
    out = {}

    def run():
        out["r"] = orig_sat(self, extra_constraints=extra_constraints, exact=exact)
        return out["r"]
    try:
        cons = self.constraints
    except Exception:  # noqa: BLE001  no constraints to read: none
        cons = ()
    r, timeout = shadow("angr_sat", cons, tuple(extra_constraints), run)
    if timeout:
        raise claripy.errors.ClaripySolverInterruptError("timeout")
    return r


SimSolver.satisfiable = satisfiable

t = time.time()
res = deobfuscate_so(sys.argv[1], sys.argv[2])
total = time.time() - t
out = {"so": os.path.basename(sys.argv[1]), "total": round(total, 1),
       "steps": res.get("steps"),
       "counts": {k: dict(v) for k, v in S.items()},
       "times": {f"{a}:{b}": round(v, 2) for (a, b), v in T.items()},
       "bad": BAD[:20]}
print(json.dumps(out, indent=1, default=str))
if len(sys.argv) > 3:
    with open(sys.argv[3], "w") as f:
        json.dump(out, f, indent=1, default=str)
