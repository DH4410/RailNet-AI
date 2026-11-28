"""Individual day-ahead scheduled-departure forecasts using rolling archive rates."""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .forecast import fixture, ingest, lagged_features, prepare


def predict(raw, *, source_kind, station, operator, service_type, departure, service_date=None):
    """Use only completed service days D-28..D-2; abstain for stale/sparse data.

    This is a retrospective archive-rate candidate, not an operational live forecast.
    Caller supplies a scheduled departure, not an observed check-in or actual delay.
    """
    if source_kind not in {'synthetic', 'historical'}:
        raise ValueError('Declare historical or synthetic source kind')
    if not all(str(s).strip() for s in (station, operator, service_type)):
        raise ValueError('Station, operator and service type required')
    stamp = datetime.fromisoformat(departure.replace('Z', '+00:00'))
    if stamp.utcoffset() is None:
        raise ValueError('Departure must include an explicit timezone offset')
    local = stamp.astimezone(ZoneInfo('Europe/Amsterdam'))
    day = pd.Timestamp(service_date or local.date()).normalize()
    if day.tzinfo is not None or not 0 <= (local.date()-day.date()).days <= 1:
        raise ValueError('Scheduled local departure must be on service date or next day')
    history = prepare(raw)
    history = history[history.day.between(day-pd.Timedelta(days=28), day-pd.Timedelta(days=2))].copy()
    if history.empty:
        latest = None
    else:
        latest = history.day.max()
    report = {'source_kind': source_kind, 'model': 'hierarchical rolling frequencies (not live)',
              'station': station.upper(), 'operator': operator, 'service_type': service_type,
              'scheduled_departure': local.isoformat(), 'service_date': day.date().isoformat(),
              'history_window': 'D-28 through D-2',
              'latest_history_service_date': latest.date().isoformat() if latest is not None else None,
              'history_rows': len(history), 'probabilities': None}
    if latest is None or (day-latest).days > 7:
        return {**report, 'status': 'insufficient_recent_history'}
    # Match human-supplied operator/type case-insensitively. The original archive
    # still supplies identities, and a nonexistent context does not receive a score.
    for key in ('operator', 'service_type'):
        history[key] = history[key].str.casefold()
    query = pd.DataFrame([{'day': day, 'service_id': '__forecast_query__', 'station': station.upper(),
                           'operator': operator.casefold(), 'service_type': service_type.casefold(),
                           'hour': local.hour, 'weekday': local.weekday(), 'month': local.month, 'y': 0}])
    context = history[(history.station == station.upper()) & (history.operator == operator.casefold()) &
                      (history.service_type == service_type.casefold())]
    report['context_rows'] = len(context)
    report['context_hour_rows'] = int((context.hour == local.hour).sum())
    report['context_latest_history_date'] = context.day.max().date().isoformat() if not context.empty else None
    report['hour_fallback'] = report['context_hour_rows'] < 10
    if len(context) < 20 or context.day.nunique() < 5 or (day-context.day.max()).days > 7:
        return {**report, 'status': 'insufficient_context_history'}
    # Dummy label cannot enter query history: the two-day embargo prevents it.
    _, p = lagged_features(pd.concat([history, query], ignore_index=True))
    return {**report, 'status': 'estimated', 'probabilities': dict(zip(['on_time','delayed_5_plus','cancelled'],map(float,p[-1]))),
            'note': 'Estimates are unvalidated for real-world deployment; no live disruptions or current train state.'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', nargs='*', type=Path)
    parser.add_argument('--source-kind', choices=['historical','synthetic'])
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--station')
    parser.add_argument('--operator')
    parser.add_argument('--service-type')
    parser.add_argument('--departure')
    parser.add_argument('--service-date')
    args = parser.parse_args(argv)
    if args.demo:
        if args.inputs or args.source_kind or any((args.station,args.operator,args.service_type,args.departure,args.service_date)):
            parser.error('Demo uses a fixed synthetic schedule and history')
        report = predict(fixture(),source_kind='synthetic',station='B',operator='demo',service_type='sprinter',departure='2025-03-17T07:00:00+01:00')
    else:
        if not args.inputs or not all((args.station,args.operator,args.service_type,args.departure)):
            parser.error('Provide archive inputs, station, operator, service type and scheduled departure')
        raw, kind = ingest(args.inputs,source_kind=args.source_kind)
        report = predict(raw,source_kind=kind,station=args.station,operator=args.operator,service_type=args.service_type,
                         departure=args.departure,service_date=args.service_date)
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__ == '__main__':
    main()
