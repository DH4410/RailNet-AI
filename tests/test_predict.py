import pytest
from railnet.forecast import fixture
from railnet.predict import predict


def forecast(raw, **changes):
    args = dict(source_kind='synthetic',station='B',operator='demo',service_type='sprinter',departure='2025-03-17T07:00:00+01:00')
    return predict(raw, **(args | changes))


def test_prediction_abstains_and_sums():
    raw = fixture()
    result = forecast(raw)
    assert result['status'] == 'estimated'
    assert sum(result['probabilities'].values()) == pytest.approx(1)
    assert forecast(raw,station='unknown')['status'] == 'insufficient_context_history'
    assert forecast(raw,departure='2025-04-04T08:00:00+02:00')['status'] == 'insufficient_recent_history'


def test_future_and_yesterday_outcomes_do_not_change_forecast():
    raw = fixture()
    r = forecast(raw)
    raw.loc[raw.service_date >= '2025-03-16','departure_cancelled'] = 'true'
    assert forecast(raw)['probabilities'] == r['probabilities']


def test_require_timezone_and_valid_service_date():
    raw = fixture()
    with pytest.raises(ValueError,match='timezone'):
        forecast(raw,departure='2025-03-17T08:00:00')
    with pytest.raises(ValueError,match='service date'):
        forecast(raw,service_date='2025-03-14')
