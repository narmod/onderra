import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from onderra import adcut  # noqa: E402

rng = np.random.default_rng(7)


def seg(sec, sr=8000):
    n, out, t = int(sec * sr), np.zeros(int(sec * sr), np.float32), 0
    while t < n:
        d = min(int(rng.uniform(.08, .4) * sr), n - t)
        tt = np.arange(d) / sr
        f = rng.uniform(150, 2500)
        out[t:t + d] = (np.sin(2 * np.pi * f * tt) * .3 + np.sin(2 * np.pi * f * 2.3 * tt) * .15) * np.hanning(d)
        t += d + int(rng.uniform(0, .1) * sr)
    return out


def test_podcast_breaks_finds_ads_and_margins():
    pre, a, ad, b, post, podad = seg(60), seg(200), seg(70), seg(180), seg(40), seg(20)
    rec = np.concatenate([pre, a, ad, b, post]) * 0.7
    pod = np.concatenate([podad, a, b])
    cuts, info = adcut.podcast_breaks(adcut.features(rec), [adcut.features(pod)])
    got = [(c["start"], c["end"]) for c in cuts]
    want = [(0, 60), (260, 330), (510, 550)]
    assert len(got) == 3, (got, info)
    for (s, e), (ws, we) in zip(got, want):
        assert abs(s - ws) <= 3 and abs(e - we) <= 3, got


def test_podcast_breaks_ignores_other_episode():
    rec = seg(300)
    cuts, info = adcut.podcast_breaks(adcut.features(rec), [adcut.features(seg(280))])
    assert cuts == [] and info["cover"] < 0.2
