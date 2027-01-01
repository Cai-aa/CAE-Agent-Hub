"""Region expressions over x, y, z (restricted AST) and lattice helpers. Regions are never node IDs."""
from __future__ import annotations

import ast
import operator

import numpy as np

from .errors import PeriError

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_CMP = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def eval_region(expr: str, X: np.ndarray) -> np.ndarray:
    """Boolean mask of points (N x 3) satisfying expr, e.g. "y >= 0.0465 and x < 0.01"."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise PeriError("COMPILE_FAILED", f"region {expr!r}: {e.msg}") from None
    env = {"x": X[:, 0], "y": X[:, 1], "z": X[:, 2]}

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id in env:
            return env[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return ~np.asarray(ev(n.operand), bool)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.BitAnd, ast.BitOr)):
            if not all(isinstance(v, (ast.Compare, ast.BoolOp, ast.BinOp, ast.UnaryOp)) and np.asarray(ev(v)).dtype == bool for v in (n.left, n.right)):
                raise PeriError("COMPILE_FAILED", f"region {expr!r}: write 'and' / 'or', or put each comparison joined by & or | in brackets")
            return (np.logical_and if isinstance(n.op, ast.BitAnd) else np.logical_or)(ev(n.left), ev(n.right))
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "abs" and len(n.args) == 1:
            return np.abs(ev(n.args[0]))
        if isinstance(n, ast.BoolOp):
            vals = [np.asarray(ev(v), bool) for v in n.values]
            return np.logical_and.reduce(vals) if isinstance(n.op, ast.And) else np.logical_or.reduce(vals)
        if isinstance(n, ast.Compare):
            left, out = ev(n.left), None
            for op, comp in zip(n.ops, n.comparators):
                if type(op) not in _CMP:
                    raise PeriError("COMPILE_FAILED", f"region {expr!r}: comparison {type(op).__name__} not allowed")
                right = ev(comp)
                r = _CMP[type(op)](left, right)
                out = r if out is None else out & r
                left = right
            return out
        raise PeriError("COMPILE_FAILED", f"region {expr!r}: {type(n).__name__} not allowed")

    mask = np.broadcast_to(np.asarray(ev(tree), bool), (len(X),))
    return np.array(mask)


def box_lattice(Lx: float, Ly: float, Lz: float, h: float) -> np.ndarray:
    """Cell-centred lattice; every dimension must be an integer multiple of h."""
    ns = []
    for L in (Lx, Ly, Lz):
        n = round(L / h)
        if n < 1 or abs(n * h - L) > 1e-9 * L:
            raise PeriError("COMPILE_FAILED", f"dimension {L} is not an integer multiple of h={h}")
        ns.append(n)
    axes = [h * (np.arange(n) + 0.5) for n in ns]
    X, Y, Z = np.meshgrid(*axes, indexing="ij")
    return np.column_stack([X.ravel(), Y.ravel(), Z.ravel()])


def lattice_shells(delta: float, h: float) -> np.ndarray:
    """Distinct distances sqrt(i^2+j^2+k^2) h of a cubic lattice up to delta + 2h."""
    n = int(np.ceil(delta / h)) + 2
    r = np.arange(-n, n + 1)
    I, J, K = np.meshgrid(r, r, r, indexing="ij")
    d = np.unique(np.round(np.sqrt(I ** 2 + J ** 2 + K ** 2).ravel(), 12)) * h
    return d[(d > 0) & (d <= delta + 2 * h)]


def layer_axis(region_pts: np.ndarray, body_pts: np.ndarray, h: float) -> tuple[int | None, float]:
    """Axis along which a region is a slab of the body and its thickness (rows x h); (None, inf) if none."""
    best: tuple[int | None, float] = (None, float("inf"))
    for a in range(3):
        rext = region_pts[:, a].max() - region_pts[:, a].min() + h
        bext = body_pts[:, a].max() - body_pts[:, a].min() + h
        if rext < bext - h / 2:
            t = len(np.unique(np.round(region_pts[:, a] / h, 6))) * h
            if t < best[1]:
                best = (a, t)
    return best
