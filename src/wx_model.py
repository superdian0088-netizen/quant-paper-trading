"""Fixed weather probability model for Polymarket daily-max-temperature buckets.
All in deg C internally. Pre-registered variants:
  CAL : mu = best_match daily max + station bias(lead); sigma = max(station resid sd(lead), ensemble sd, 0.7)
  RAW : mu = best_match daily max;                     sigma = max(ensemble sd, 0.5)
Same-day conditioning (both variants): final = max(obs_max_so_far, X), X ~ N(mu_remaining, sigma)
where mu_remaining uses only the remaining local hours of the day.
"""
import math
from common import bucket_bounds_c

def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))

def bucket_probs(buckets, mu, sigma, obs_max=None):
    """buckets: list of (lo,hi,unit). returns list of probabilities summing ~1."""
    def F(t):
        if t == math.inf: return 1.0
        if t == -math.inf: return 0.0
        if obs_max is not None and t <= obs_max:   # final max >= obs_max (obs already rounded per METAR)
            return 0.0
        if mu is None:  # no remaining hours: final = obs_max
            return 1.0
        return ncdf((t - mu) / sigma)
    ps = []
    for lo, hi, unit in buckets:
        L, U = bucket_bounds_c(lo, hi, unit)
        ps.append(max(0.0, F(U) - F(L)))
    s = sum(ps)
    return [p / s for p in ps] if s > 0 else ps

def params_for(variant, st_params, lead, best_max, ens_sd, rem_max=None):
    """Return (mu, sigma) for the remaining-day max X."""
    key = "fc1" if lead <= 1 else "fc2"
    base = rem_max if rem_max is not None else best_max
    if base is None:
        return None, None
    if variant == "CAL":
        mu = base + st_params[f"bias_{key}"]
        sig = max(st_params[f"sd_{key}"], ens_sd or 0.0, 0.7)
    else:
        mu = base
        sig = max(ens_sd or 0.0, 0.5)
    return mu, sig
