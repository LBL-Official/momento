"""L8 state features (home perspective). Regulation states only."""
from __future__ import annotations
import numpy as np

NAMES = ["margin/sqrt(min+1)", "margin/(min+1)", "possession/(min+1)", "bonus_diff/(min+1)"]


def build(margin, rem_s, possession, tf_h, tf_a):
    margin, rem_s = np.asarray(margin, float), np.asarray(rem_s, float)
    poss, tfh, tfa = np.asarray(possession, float), np.asarray(tf_h, float), np.asarray(tf_a, float)
    m = rem_s / 60.0
    bonus = (tfa >= 7).astype(float) - (tfh >= 7).astype(float)         # home shoots the bonus when the AWAY team has 7+ fouls
    return np.column_stack([margin / np.sqrt(m + 1.0), margin / (m + 1.0), poss / (m + 1.0), bonus / (m + 1.0)])
