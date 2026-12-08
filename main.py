"""0/1 Knapsack Blitz solver.

Reads a batch of cases from /input/<id>.in, writes one optimal value per
case to /output/<id>.out. Standard library only, no network.

Method, chosen per case by the cheapest bound the case meets:
  * every usable item fits -> sum of values;
  * n*W small -> SWAR packed DP over capacities (one Python bigint holds
    the whole DP row; each lane is a value, C-speed bigint ops do a whole
    row update at once);
  * n*total-value small -> SWAR packed DP over values (lanes hold the
    minimum weight for each value, INF = 2**62);
  * n <= 30 -> Pareto-pruned Horowitz-Sahni meet in the middle;
  * otherwise -> exact Pareto-frontier DP (fallback; the rules guarantee
    one of the four bounds holds, so this should never trigger).
Value-0 items and items heavier than W are dropped up front: they can
never be part of an optimal solution.
"""

import os

INF = 1 << 62

# SWAR masks depend only on lane width and lane count; batches reuse the
# same few shapes (e.g. 1500 small cases share W in 0..60), so cache them.
_mask_cache = {}


def _swar_masks(L, lanes):
    key = (L, lanes)
    m = _mask_cache.get(key)
    if m is None:
        ALL = (1 << (L * lanes)) - 1
        ONES = ALL // ((1 << L) - 1)
        m = (ALL, ONES, ONES << (L - 1))
        _mask_cache[key] = m
    return m


def dp_weight(items, W):
    """Max value with weight at most W; lanes hold prefix-max values."""
    L = 48
    lanes = W + 1
    ALL, ONES, G = _swar_masks(L, lanes)
    lane_mask = (1 << L) - 1
    dp = 0
    for wt, val in items:
        shifted = dp << (wt * L)
        cand = (shifted + val * ONES) & ALL
        # lanes below wt cannot take this item (it does not fit there)
        cand &= ALL ^ ((1 << (wt * L)) - 1)
        # lane-wise max(dp, cand)
        x = (dp | G) - cand
        m = x & G
        m |= m >> 1
        m |= m >> 2
        m |= m >> 4
        m |= m >> 8
        m |= m >> 16
        m |= m >> 32
        dp = (dp & m) | (cand & (ALL ^ m))
    return (dp >> (W * L)) & lane_mask


def dp_value(items, W, sv):
    """Min weight for each achievable value; answer is the largest value
    whose min weight is at most W. Lanes hold weights, INF = unreachable."""
    L = 64
    lanes = sv + 1
    ALL, ONES, G = _swar_masks(L, lanes)
    INF_ONES = INF * ONES
    dp = INF_ONES ^ INF  # lane 0 = 0, every other lane = INF
    for wt, val in items:
        shifted = dp << (val * L)
        cand = (shifted + wt * ONES) & ALL
        # lanes below val cannot include this item: reset them to INF
        low = (1 << (val * L)) - 1
        cand = (cand & (ALL ^ low)) | (INF_ONES & low)
        # lane-wise min(dp, cand)
        x = (cand | G) - dp
        m = x & G
        m |= m >> 1
        m |= m >> 2
        m |= m >> 4
        m |= m >> 8
        m |= m >> 16
        m |= m >> 32
        dp = (dp & m) | (cand & (ALL ^ m))
    # lanes whose min weight is at most W: guard bit of
    # (dp | G) - (W+1)*ONES is 0 exactly for those lanes. Guard bits sit
    # at 63 + 64*v, so the highest set guard bit gives the answer.
    d = (dp | G) - (W + 1) * ONES
    good = (~d) & G
    return (good.bit_length() - 64) // 64


def _pareto_filter(ws, vs):
    """Sort (weight, value) pairs and drop dominated ones."""
    pairs = sorted(zip(ws, vs))
    fw = []
    fv = []
    best = -1
    for w, v in pairs:
        if v > best:
            fw.append(w)
            fv.append(v)
            best = v
    return fw, fv


def mitm(items, W):
    """Horowitz-Sahni meet in the middle with Pareto pruning."""
    from bisect import bisect_right
    h = len(items) // 2
    halves = []
    for half in (items[:h], items[h:]):
        ws = [0]
        vs = [0]
        for w, v in half:
            add = [(x + w, y + v) for x, y in zip(ws, vs) if x + w <= W]
            if add:
                ws += [p[0] for p in add]
                vs += [p[1] for p in add]
        halves.append(_pareto_filter(ws, vs))
    (aw, av), (bw, bv) = halves
    best = 0
    for wa, va in zip(aw, av):
        i = bisect_right(bw, W - wa) - 1
        if i >= 0:
            tot = va + bv[i]
            if tot > best:
                best = tot
    return best


def pareto(items, W):
    """Exact Pareto-frontier DP; safety net only."""
    pairs = [(0, 0)]
    for w, v in items:
        pairs += [(a + w, b + v) for a, b in pairs if a + w <= W]
        pairs.sort(key=lambda p: (p[0], -p[1]))
        pruned = []
        best = -1
        prev_w = -1
        for a, b in pairs:
            if a == prev_w:
                continue
            prev_w = a
            if b > best:
                pruned.append((a, b))
                best = b
        pairs = pruned
    return pairs[-1][1] if pairs else 0


def solve_case(items, W, sw, sv):
    n = len(items)
    if n == 0 or W == 0:
        return 0
    if sw <= W:
        return sv
    if n == 1:
        return items[0][1]
    if n == 2:
        (w1, v1), (w2, v2) = items
        if w1 + w2 <= W:
            return v1 + v2
        return v1 if v1 >= v2 else v2
    nw = n * W
    nv = n * sv
    # meet in the middle is cheapest when the subset count is small
    # compared with the DP lane work
    if n <= 30 and (1 << (n // 2)) < min(nw, nv) // 64:
        return mitm(items, W)
    if nw <= 2000000 and nw <= nv:
        return dp_weight(items, W)
    if nv <= 2000000:
        return dp_value(items, W, sv)
    if nw <= 2000000:
        return dp_weight(items, W)
    if n <= 30:
        return mitm(items, W)
    return pareto(items, W)


def main():
    names = os.listdir('/input')
    fname = None
    for nm in names:
        if nm.endswith('.in'):
            fname = nm
            break
    if fname is None:
        fname = names[0]
    with open(os.path.join('/input', fname), 'rb') as f:
        data = f.read()
    nums = list(map(int, data.split()))
    p = 0
    T = nums[0]
    p = 1
    out = []
    for _ in range(T):
        N = nums[p]
        W = nums[p + 1]
        p += 2
        items = []
        sw = 0
        sv = 0
        for _ in range(N):
            w = nums[p]
            v = nums[p + 1]
            p += 2
            if w <= W and v > 0:
                items.append((w, v))
                sw += w
                sv += v
        out.append(str(solve_case(items, W, sw, sv)))
    os.makedirs('/output', exist_ok=True)
    outname = fname[:-3] + '.out' if fname.endswith('.in') else fname + '.out'
    with open(os.path.join('/output', outname), 'w') as f:
        f.write('\n'.join(out))
        f.write('\n')


if __name__ == '__main__':
    main()
