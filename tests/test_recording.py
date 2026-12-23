import numpy as np
import pytest

from sniff.recording import Recording


@pytest.mark.parametrize("seed", range(30))
def test_majority_filter_matches_the_slow_way(seed):
    rng = np.random.default_rng(seed)
    row = (np.cumsum(rng.random(400) < rng.uniform(0.02, 0.6)) & 1).astype(np.uint8)
    for half in (1, 2, 3, 7):
        padded = np.concatenate((np.full(half, row[0]), row, np.full(half, row[-1])))
        window = np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1)
        expected = (window.sum(axis=1) > half).astype(np.uint8)
        got = Recording.from_samples(1, row).filtered(half).channels[0]
        assert np.array_equal(got.level_at(np.arange(400)), expected), (seed, half)


def test_a_quiet_wire_has_no_edges():
    recording = Recording.from_samples(1000, np.ones(50, dtype=np.uint8))
    assert len(recording.channels[0].edges) == 0
    assert len(recording.filtered(3).channels[0].edges) == 0
