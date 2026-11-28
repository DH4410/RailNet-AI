import numpy as np
import pytest
from railnet.intervals import envelope, expansion, interval_scores


def test_crossing_repair_and_point_inclusion():
    lo,hi = envelope([3,5,1],[1,6,2],[2,4,10])
    np.testing.assert_array_equal(lo,[1,4,1])
    np.testing.assert_array_equal(hi,[3,6,10])


def test_nonnegative_conformal_expansion_with_finite_sample_rank():
    y=np.arange(19,dtype=float)
    assert expansion(y,np.zeros(19),np.zeros(19),.9)==17
    assert expansion(y,y-1,y+1,.9)==0
    with pytest.raises(ValueError):
        expansion([1],[0],[0],.99)


def test_interval_score_penalizes_misses_and_width():
    y=np.array([0.,5.])
    s=interval_scores(y,[-1.,0.],[1.,4.],.9)
    assert s["coverage"]==.5
    assert s["mean_width_minutes"]==3
    assert s["interval_score"]==pytest.approx(13)
    with pytest.raises(ValueError):
        interval_scores([0],[1],[-1])
