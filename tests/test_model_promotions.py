"""Time-boxed model promotions, ported from the reference panel."""

from datetime import datetime, timedelta, timezone

from codebuddy_proxy.model_promotions import (
    active_model_promotions,
    promo_active,
)

ZONE = timezone(timedelta(hours=8))


def _promo(**overrides):
    promo = {
        'enabled': True, 'priority': 50, 'modelIds': ['m'],
        'badge': {'label': '错峰使用'},
        'hover': {'textZh': '错峰时段'},
        'schedule': {'daily': [{'start': '23:00', 'end': '7:50'}]},
    }
    promo.update(overrides)
    return promo


def test_daily_window_crosses_midnight():
    assert promo_active(_promo(), datetime(2026, 12, 9, 23, 30, tzinfo=ZONE))
    assert promo_active(_promo(), datetime(2026, 12, 9, 3, 0, tzinfo=ZONE))
    assert not promo_active(_promo(), datetime(2026, 12, 9, 12, 0, tzinfo=ZONE))


def test_half_open_window_and_valid_bounds():
    promo = _promo(schedule={'daily': [{'start': '10:00', 'end': '12:00'}],
                             'validFrom': '2026-01-01T00:00:00Z',
                             'validUntil': '2027-01-01T00:00:00Z'})
    assert promo_active(promo, datetime(2026, 12, 9, 10, 0, tzinfo=ZONE))  # start inclusive
    assert promo_active(promo, datetime(2026, 12, 9, 11, 59, tzinfo=ZONE))
    assert not promo_active(promo, datetime(2026, 12, 9, 12, 0, tzinfo=ZONE))  # end exclusive
    assert not promo_active(promo, datetime(2025, 6, 1, 11, 0, tzinfo=ZONE))  # before validFrom
    assert not promo_active(promo, datetime(2028, 6, 1, 11, 0, tzinfo=ZONE))  # after validUntil


def test_disabled_promo_and_plain_schedule():
    assert not promo_active(_promo(enabled=False), datetime(2026, 12, 9, 23, 30, tzinfo=ZONE))
    assert promo_active(_promo(schedule=None), datetime(2026, 12, 9, 12, 0, tzinfo=ZONE))


def test_active_promotions_priority_and_discount():
    section = [
        _promo(priority=100, modelIds=['m'], badge={'label': '夜间五折'},
               discount={'discountedCredits': '0.50x', 'factor': 0.5},
               hover={'textZh': '23:00-7:50'}),
        _promo(priority=50, modelIds=['m'], schedule=None),
        _promo(priority=10, modelIds=['free'], badge={'label': '限时免费'},
               discount={'discountedCredits': '0x', 'factor': 0}, schedule=None),
    ]
    night = datetime(2026, 12, 9, 23, 30, tzinfo=ZONE)
    day = datetime(2026, 12, 9, 12, 0, tzinfo=ZONE)
    assert active_model_promotions(section, night)['m'] == {
        'promo_credits': '0.50x', 'promo_factor': 0.5,
        'promo_label': '夜间五折', 'promo_note': '23:00-7:50',
    }
    assert active_model_promotions(section, day)['m']['promo_label'] == '错峰使用'
    assert active_model_promotions(section, day)['m']['promo_factor'] is None
    assert active_model_promotions(section, night)['free']['promo_factor'] == 0
