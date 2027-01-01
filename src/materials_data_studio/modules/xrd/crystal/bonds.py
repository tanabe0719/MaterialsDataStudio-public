"""Pair-specific windows in Å, shared between the preview and periodic coordination."""

from itertools import combinations_with_replacement
from typing import Any

import numpy as np
from scipy.spatial import KDTree

from .model import coordination, polyhedron


def pair_key(a, b):
    return "–".join(sorted((a, b)))


def base_pair(key):
    return key.partition(" #")[0]


def unique_key(pair, rules):
    if not any(base_pair(k) == pair for k in rules):
        return pair
    number = max((int(k.partition(" #")[2] or 1) for k in rules if base_pair(k) == pair), default=1)
    return f"{pair} #{number + 1}"


def rule_index(rules):
    # Newer entries take drawing priority for overlaps, but count each neighbour once.
    index = {}
    for k in reversed(rules):
        index.setdefault(base_pair(k), []).append(k)
    return index


def new_rule(cutoff=2.5, width=2.0) -> dict[str, Any]:
    return dict(
        color="#899aac", visible=True, size=width, style=0, opacity=1.0, ranges=[[0.0, cutoff]]
    )


def configure(c, old=None, poly=None, cutoff=None, width=2.0, alpha=90):
    elements = sorted({s["element"] for s in c.styles.values()})
    if old is None and cutoff is not None:
        # Legacy sessions stored one common cutoff.
        rules = {
            pair_key(a, b): new_rule(cutoff, width)
            for a, b in combinations_with_replacement(elements, 2)
        }
    else:
        rules = {
            key: value
            for key, value in (old or {}).items()
            if len(base_pair(key).split("–")) == 2
            and set(base_pair(key).split("–")) <= set(elements)
            and (" #" not in key or key.partition(" #")[2].isdecimal())
        }
    centers = {
        k: (poly or {}).get(
            k, dict(color="#4287cc", visible=False, size=1.0, style=0, opacity=alpha / 255)
        )
        for k in c.styles
    }
    for key, style in [*rules.items(), *centers.items()]:
        if (
            not 0 <= style["opacity"] <= 1
            or not 0 < style["size"] <= 20
            or type(style["style"]) is not int
            or style["style"] not in range(3)
            or not isinstance(style["color"], str)
            or not isinstance(style["visible"], bool)
        ):
            raise ValueError("Invalid style: " + key)
    for rule in rules.values():
        if not isinstance(rule["ranges"], list) or any(
            not 0 <= lo < hi <= 20 for lo, hi in rule["ranges"]
        ):
            raise ValueError("Invalid bond range")
    return rules, centers


def species(c):
    return [tuple(c.styles[k]["element"] for k, occ, _ in site if occ > 0) for site in c.parts]


def matches(left, right, d, rules, index):
    for a in left:
        for b in right:
            for k in index.get(pair_key(a, b), ()):
                if d is None or any(
                    lo - 1.0e-9 <= d <= hi + 1.0e-9 for lo, hi in rules[k]["ranges"]
                ):
                    yield k


def maximum(rules):
    return max((hi for v in rules.values() for _, hi in v["ranges"]), default=0.0)


def neighbors(c, i, rules, manual, n=0, center=None):
    types = species(c)
    idx = c.indices[i]
    own = types[idx] if center is None else [c.styles[center]["element"]]
    index = rule_index(rules)
    radius = maximum(rules)
    result = []
    if n or radius:
        for d, j, f in coordination(c, i, radius, n):
            if n or next(matches(own, types[j], d, rules, index), None):
                result.append((d, j, f))
    for pair, include in manual.items():
        if i in pair:
            j = pair[1] if pair[0] == i else pair[0]
            result = [q for q in result if not np.allclose(q[2], c.frac[j], rtol=0, atol=1e-8)]
            if include:
                result.append((np.linalg.norm(c.xyz[i] - c.xyz[j]), int(c.indices[j]), c.frac[j]))
    return result


def edges(c, rules, manual):
    index = rule_index(rules)
    radius = maximum(rules)
    if not radius and not manual:
        return []
    tree = KDTree(c.xyz)
    if tree.count_neighbors(tree, radius) > 500000:
        raise ValueError("Too many bonds · 結合数過多")
    pairs = tree.query_pairs(radius)
    pairs.update(manual)
    types = species(c)
    if not pairs:
        return []
    ordered: list[tuple[int, int]] = sorted(pairs)
    indices = np.asarray(ordered)
    lengths = np.linalg.norm(c.xyz[indices[:, 0]] - c.xyz[indices[:, 1]], axis=1)
    result = []
    cache = {}
    for (i, j), d in zip(ordered, np.asarray(lengths).tolist(), strict=True):
        if manual.get((i, j)) is False:
            continue
        a, b = types[c.indices[i]], types[c.indices[j]]
        key = (a, b, d)
        if key not in cache:
            cache[key] = tuple(matches(a, b, d, rules, index))
        keys = cache[key]
        if not keys and a and b and manual.get((i, j)):
            keys = tuple(matches(a, b, None, rules, index))
        if keys:
            result.append((i, j, keys))
    return result


def faces(c, rules, centers, manual, n):
    result = []
    cache = {}
    for i, index in enumerate(c.indices):
        for k, occ, _ in c.parts[index]:
            style = centers[k]
            if not occ or not style["visible"]:
                continue
            key = (index, k, i if manual else None)
            if key not in cache:
                points = neighbors(c, i, rules, manual, n, k)
                xyz = np.array([f for _, _, f in points]).reshape(-1, 3) @ c.matrix
                cache[key] = polyhedron(xyz - c.xyz[i])[0]
            if len(result) + len(cache[key]) > 60000:
                raise ValueError("Reduce supercell · 表示範囲を縮小してください")
            result.extend((face + c.xyz[i], style) for face in cache[key])
    return result
