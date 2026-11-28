import numpy as np
import pandas as pd
import pytest
from railnet.forecast import (benchmark, fixture, ingest, lagged_features, prepare,
                              temperature, paired_ci, RAW)


def test_future_and_same_day_labels_cannot_change_features():
    data = prepare(fixture())
    cutoff = pd.Timestamp('2025-02-01')
    x, p = lagged_features(data)
    changed = data.copy()
    changed.loc[changed.day >= cutoff-pd.Timedelta(days=1), 'y'] = 2
    x2, p2 = lagged_features(changed)
    mask = data.day <= cutoff
    np.testing.assert_array_equal(x[mask], x2[mask])
    np.testing.assert_array_equal(p[mask], p2[mask])
    np.testing.assert_allclose(p.sum(axis=1), 1)


def test_history_expires_by_calendar_date():
    d = prepare(fixture()).iloc[[0, 180*30]].reset_index(drop=True)
    _, p = lagged_features(d)
    np.testing.assert_allclose(p[1], [1/3]*3)


def test_unknown_and_naive_are_not_on_time():
    df = fixture().iloc[:4].copy()
    df.iloc[0, df.columns.get_loc('departure_delay')] = ''
    df.iloc[0, df.columns.get_loc('departure_cancelled')] = 'false'
    df.iloc[1, df.columns.get_loc('departure_cancelled')] = ''
    df.iloc[2, df.columns.get_loc('departure_cancelled')] = 'true'
    df.iloc[2, df.columns.get_loc('departure_delay')] = ''
    df.iloc[3, df.columns.get_loc('departure')] = '2025-01-01T08:00:00'
    assert prepare(df).y.tolist() == [2]


def test_raw_archive_requires_source_and_duplicate_detection(tmp_path):
    data = fixture().iloc[:25]
    path = tmp_path/'raw.csv.gz'
    data.rename(columns={v:k for k,v in RAW.items()}).to_csv(path,index=False)
    with pytest.raises(ValueError,match='source_kind'):
        ingest([path])
    out, kind = ingest([path],source_kind='synthetic')
    assert len(out) == 25 and kind == 'synthetic'
    duplicate = tmp_path/'duplicate.csv.gz'
    duplicate.write_bytes(path.read_bytes())
    with pytest.raises(ValueError,match='Duplicate stop'):
        ingest([path,duplicate],source_kind='synthetic')


def test_temperature_and_paired_interval():
    p = np.array([[.2,.3,.5],[.9,.05,.05]])
    np.testing.assert_allclose(temperature(p, 1),p)
    assert paired_ci(np.array([1,0]),p,p,np.array(['2025-01-01','2025-01-02'])) is None


def test_benchmark_temporal_boundaries_and_result():
    r = benchmark(fixture(),'synthetic')
    assert r['source_kind'] == 'synthetic'
    assert set(r['test']) == {'global','rolling','logistic','boosted'}
    assert r['selected_by_validation'] == min(r['validation_log_loss'],key=r['validation_log_loss'].get)
    for a,b in [('train','validation'),('validation','test')]:
        assert (pd.Timestamp(r['split'][b]['start'])-pd.Timestamp(r['split'][a]['end'])).days >= 2
    assert all(0 <= v['brier'] <= 1 for v in r['test'].values())


def test_real_archive_missing_identity_quarantine_and_literal_na(tmp_path):
    data = fixture().iloc[:4].copy()
    data.loc[data.index[0], 'station'] = 'NA'
    data.loc[data.index[1], 'station'] = ''
    data.loc[data.index[2], 'service_date'] = 'invalid'
    path = tmp_path/'raw.csv.gz'
    data.rename(columns={v:k for k,v in RAW.items()}).to_csv(path,index=False)
    out, kind = ingest([path],source_kind='historical')
    assert kind == 'historical' and len(out) == 2
    assert 'NA' in out.station.tolist()
    assert out.attrs['ingestion']['missing_identity_rows'] == 1
    assert out.attrs['ingestion']['invalid_service_date_rows'] == 1
    assert out.attrs['ingestion']['input_rows'] == 4
