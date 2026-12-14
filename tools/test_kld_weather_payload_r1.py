#!/usr/bin/env python3
"""Deterministic golden cases for daily weather evidence; no live I/O."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo
import sys

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
from kld_weather_payload import DayPayload, KLD_TZ, INCOMPLETE, aligned_values, current_hour_value, number

TARGET=date(2026,12,11)
ZONE=ZoneInfo(KLD_TZ)


def fixture(target=TARGET):
    start=datetime.combine(target,datetime.min.time(),ZONE)
    stamps=[(start+timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M') for h in range(24)]
    return {'timezone':KLD_TZ, 'hourly':{'time':stamps,
        'temperature_2m':[2.0]*24,'wind_speed_10m':[10.8]*24,
        'wind_gusts_10m':[18.0]*24,'wind_direction_10m':[270]*24,
        'surface_pressure':[1012]*24,'rain':[0]*24,'thunderstorm_probability':[0]*24,
        'weathercode':[3]*24,'visibility':[12000]*24,'uv_index':[0]*24,
        'relative_humidity_2m':[70]*24,'dew_point_2m':[0]*24},
        'daily':{'time':[target.isoformat()], 'temperature_2m_max':[6], 'temperature_2m_min':[0],
                 'weathercode':[3], 'wind_speed_10m_max':[10.8], 'wind_gusts_10m_max':[18]},
        'hourly_units':{'wind_speed_10m':'km/h','wind_gusts_10m':'km/h','rain':'mm',
                        'thunderstorm_probability':'%','visibility':'m','weathercode':'wmo code',
                        'temperature_2m':'°C','surface_pressure':'hPa','wind_direction_10m':'°'},
        'daily_units':{'temperature_2m_max':'°C','temperature_2m_min':'°C'}}


def valid_and_zero():
    p=fixture(); d=DayPayload(p,TARGET)
    assert d.complete() and d.temperatures()==(6.,0.,3)
    assert d.header()==(3.,270,1012,'→') and d.peak('rain')==0
    assert d.peak('thunder')==0 and d.hazard_complete()
    p['hourly']['wind_speed_10m']=[0]*24
    p['hourly']['wind_gusts_10m']=[0]*24
    p['daily']['wind_speed_10m_max']=[0];p['daily']['wind_gusts_10m_max']=[0]
    assert DayPayload(p,TARGET).complete() and DayPayload(p,TARGET).header()[0]==0


def damaged_index_keeps_warning():
    p=fixture();p['hourly']['time'][2]='broken';p['hourly']['wind_gusts_10m'][12]=86.4
    p['hourly']['wind_speed_10m'][12]=21.6
    d=DayPayload(p,TARGET)
    assert d.header()[0]==6 and d.hour('gust',12)==86.4
    assert d.peak('gust')==86.4 and not d.complete() and d.hour('gust',2) is None
    p['daily']['time'].insert(0,None)
    for key in ['temperature_2m_max','temperature_2m_min','weathercode','wind_speed_10m_max','wind_gusts_10m_max']:
        p['daily'][key].insert(0,99)
    assert DayPayload(p,TARGET).temperatures()==(6.,0.,3)


def utc_local_boundaries():
    for target in [date(2026,12,11), date(2027,1,1), date(2026,3,1)]:
        p=fixture(target);p['hourly']['time']=[datetime.fromisoformat(x).replace(tzinfo=ZONE).astimezone(timezone.utc).isoformat() for x in p['hourly']['time']]
        d=DayPayload(p,target)
        assert d.complete() and d.header()[0]==3
        assert not DayPayload(p,target-timedelta(days=1)).complete()
        p['timezone']='UTC'
        d=DayPayload(p,target)
        assert d.hour('wind',0)==10.8 and d.temperatures()==(None,None,None)


def ambiguous_date_and_hour():
    p=fixture();p['hourly']['time'].append(f'{TARGET}T10:00+00:00')
    for k,v in p['hourly'].items():
        if k!='time':v.append(v[-1])
    d=DayPayload(p,TARGET);assert d.header()[0] is None and not d.complete()
    p=fixture();p['daily']['time'].append(f'{TARGET}T12:00')
    assert DayPayload(p,TARGET).temperatures()==(None,None,None)
    p=fixture();p['hourly']['time'][12]=f'{TARGET}T12:30';p['current']={'wind_speed_10m':99}
    assert DayPayload(p,TARGET).header()[0] is None


def units_and_lengths():
    p=fixture();p['hourly_units']['wind_speed_10m']='m/s'
    d=DayPayload(p,TARGET);assert d.header()[0] is None and not d.complete()
    assert d.peak('gust')==18 and d.temperatures()==(6.,0.,3)
    p=fixture();p['hourly']['rain'].pop();p['hourly']['wind_gusts_10m'][1]=72
    d=DayPayload(p,TARGET);assert d.peak('rain') is None and d.peak('gust')==72 and not d.complete()
    p=fixture();p['hourly']['windspeed_10m']=p['hourly']['wind_speed_10m'].copy();p['hourly']['windspeed_10m'][12]=999
    assert DayPayload(p,TARGET).header()[0] is None
    p=fixture();p['daily_units']['temperature_2m_min']='°F'
    assert DayPayload(p,TARGET).temperatures()==(6.,None,3)


def invalid_numbers_and_contradiction():
    for bad in [True,False,float('nan'),float('inf'),-1,'10',None]:
        p=fixture();p['hourly']['wind_speed_10m'][12]=bad
        assert DayPayload(p,TARGET).header()[0] is None
    assert number(0)==0 and number(0.0)==0 and number(10**400) is None
    p=fixture();p['daily']['temperature_2m_min']=[7]
    assert DayPayload(p,TARGET).temperatures()==(None,None,3)
    p=fixture();p['hourly']['wind_gusts_10m'][12]=1
    assert not DayPayload(p,TARGET).complete()
    for bad in (101, -1, 42, 3.5):
        p=fixture();p['daily']['weathercode']=[bad]
        assert DayPayload(p,TARGET).day('code') is None
    p=fixture();p['hourly']['weathercode'][5]=None
    assert not DayPayload(p,TARGET).hazard_complete()


def current_only_and_missing():
    p=fixture();p['_kld_current_only']=True;p['current']={'windspeed':3}
    d=DayPayload(p,TARGET)
    assert not d.complete() and d.temperatures()==(None,None,None) and d.header()[0] is None
    for p in ({},None,{'hourly':{'time':True}}, {'hourly':{'time':[f'{TARGET}T12:00']},'timezone':'not/a-zone'}):
        d=DayPayload(p,TARGET);assert not d.complete() and d.header()[0] is None
    p=fixture();del p['hourly']['visibility'];p['hourly']['wind_gusts_10m'][3]=90
    d=DayPayload(p,TARGET);assert not d.complete() and d.peak('gust')==90


def sea_and_visibility_alignment():
    spec=(('wave_height',),'m',0,None)
    p={'hourly':{'time':[f'{TARGET}T12:00',f'{TARGET}T13:00'],'wave_height':[0.0]},'hourly_units':{'wave_height':'m'}}
    assert aligned_values(p,'hourly',spec)==[None,None]
    p['hourly']['wave_height']=[0.0,1.2];assert aligned_values(p,'hourly',spec)==[0.,1.2]
    p['hourly_units']['wave_height']='ft';assert aligned_values(p,'hourly',spec)==[None,None]
    p=fixture();p['hourly']['visibility'].pop();assert DayPayload(p,TARGET).hour('visibility',4) is None
    p=fixture();p['hourly_units']['visibility']='km';assert DayPayload(p,TARGET).hour('visibility',4) is None
    p=fixture();p['hourly']['time'][8]=p['hourly']['time'][4];assert DayPayload(p,TARGET).hour('visibility',4) is None


def sst_is_current_estimate():
    now=datetime(2026,12,11,10,42,tzinfo=timezone.utc)
    p={'timezone':'UTC','hourly':{'time':['2026-12-11T09:00','2026-12-11T10:00','2026-12-11T11:00'],'sea_surface_temperature':[4.,0.,9.]},'hourly_units':{'sea_surface_temperature':'°C'}}
    fn=lambda:current_hour_value(p,'sea_surface_temperature','°C',now,lower=-273.15)
    assert fn()==0
    p['hourly']['sea_surface_temperature'][1]=-0.5;assert fn()==-.5
    p['hourly']['time'][1]='2026-12-11T08:00';assert fn() is None
    p['hourly']['time'][1]='2026-12-11T10:00Z';p['hourly']['time'][0]='2026-12-11T12:00+02:00';assert fn() is None
    p['hourly']['time'][0]='2026-12-11T09:00';p['hourly_units']['sea_surface_temperature']='°F';assert fn() is None


def cross_resolution_high():
    p=fixture();p['hourly']['temperature_2m'][12]=30.0
    d=DayPayload(p,TARGET)
    assert not d.complete() and not d.hazard_complete()
    assert d.temperatures()==(None,0.,3) and d.hour('temperature',12)==30


def cross_resolution_low():
    p=fixture();p['hourly']['temperature_2m'][12]=-12.0
    d=DayPayload(p,TARGET)
    assert not d.complete() and not d.hazard_complete()
    assert d.temperatures()==(6.,None,3) and d.hour('temperature',12)==-12


def cross_resolution_wind():
    p=fixture();p['daily']['wind_gusts_10m_max']=[1.0]
    d=DayPayload(p,TARGET)
    assert not d.complete() and not d.hazard_complete() and d.peak('gust')==18
    p=fixture();p['daily']['wind_speed_10m_max']=[1.0]
    assert not DayPayload(p,TARGET).hazard_complete()
    # Daily gust >= hourly gust, but not >= daily wind.
    p=fixture();p['daily']['wind_speed_10m_max']=[35.0]
    assert not DayPayload(p,TARGET).hazard_complete()
    p=fixture();del p['daily']['wind_speed_10m_max'];p['daily']['wind_gusts_10m_max']=[1.0]
    assert not DayPayload(p,TARGET).hazard_complete()


def cross_resolution_rounding_and_resolution():
    p=fixture();p['hourly']['temperature_2m'][0]=6.2;p['hourly']['temperature_2m'][1]=-.2
    p['daily']['wind_speed_10m_max']=[10.6];p['daily']['wind_gusts_10m_max']=[17.8]
    assert DayPayload(p,TARGET).complete()
    p['hourly']['temperature_2m'][0]=6.21
    assert not DayPayload(p,TARGET).complete()
    p=fixture();p['daily']['wind_speed_10m_max']=[10.59]
    assert not DayPayload(p,TARGET).hazard_complete()
    p=fixture();p['daily']['temperature_2m_max']=[15];p['daily']['temperature_2m_min']=[-8]
    p['daily']['wind_speed_10m_max']=[25];p['daily']['wind_gusts_10m_max']=[35]
    assert DayPayload(p,TARGET).complete()
    # Exercise every one-sided comparison below, at and above the same 0.2
    # tolerance. Values one decimal-representation step beyond the boundary
    # must not be accepted by an extra relative or absolute epsilon.
    for value, expected in ((6.19, True), (6.2, True), (6.200000000000001, False)):
        p=fixture();p['hourly']['temperature_2m'][12]=value
        assert DayPayload(p,TARGET).complete() is expected, ('high',value)
    for value, expected in ((-.19, True), (-.2, True), (-.20000000000000004, False)):
        p=fixture();p['hourly']['temperature_2m'][12]=value
        assert DayPayload(p,TARGET).complete() is expected, ('low',value)
    for value, expected in ((10.61, True), (10.6, True), (10.599999999999998, False)):
        p=fixture();p['daily']['wind_speed_10m_max']=[value]
        assert DayPayload(p,TARGET).complete() is expected, ('hourly wind',value)
    for value, expected in ((17.81, True), (17.8, True), (17.799999999999997, False)):
        p=fixture();p['daily']['wind_gusts_10m_max']=[value]
        assert DayPayload(p,TARGET).complete() is expected, ('hourly gust',value)
    for value, expected in ((10.61, True), (10.6, True), (10.599999999999998, False)):
        p=fixture();p['hourly']['wind_gusts_10m']=[10.8]*24
        p['daily']['wind_gusts_10m_max']=[value]
        assert DayPayload(p,TARGET).complete() is expected, ('daily gust vs hourly wind',value)
    for value, expected in ((18.19, True), (18.2, True), (18.200000000000003, False)):
        p=fixture();p['daily']['wind_speed_10m_max']=[value]
        assert DayPayload(p,TARGET).complete() is expected, ('daily wind vs daily gust',value)
    # No new completeness rule for unavailable optional aggregates; invalid
    # or unaligned hourly samples are not used to invent a contradiction.
    p=fixture();p['hourly']['temperature_2m'][0]=float('inf');p['hourly']['temperature_2m'][1]=True
    assert DayPayload(p,TARGET).temperatures()==(6.,0.,3)
    p=fixture();p['hourly']['temperature_2m'][0]=30;p['hourly']['time'][0]='broken'
    assert DayPayload(p,TARGET).temperatures()==(6.,0.,3)
    assert not DayPayload(p,TARGET).complete()


GOLDEN=(valid_and_zero,damaged_index_keeps_warning,utc_local_boundaries,ambiguous_date_and_hour,units_and_lengths,
        invalid_numbers_and_contradiction,current_only_and_missing,sea_and_visibility_alignment,sst_is_current_estimate,
        cross_resolution_high,cross_resolution_low,cross_resolution_wind,cross_resolution_rounding_and_resolution)


class Clock:
    def __init__(self,value):self.value=value
    def add(self,days=0):return Clock(self.value+timedelta(days=days))
    def date(self):return self.value.date()
    @property
    def hour(self):return self.value.hour


def collector_contract(pc):
    clock=SimpleNamespace(now=lambda tz:Clock(datetime.combine(TARGET-timedelta(days=1),datetime.min.time(),ZONE)),
                          today=lambda tz:Clock(datetime.combine(TARGET-timedelta(days=1),datetime.min.time(),ZONE)),timezone=lambda tz:SimpleNamespace(name=tz))
    tz=SimpleNamespace(name=KLD_TZ)
    with patch.object(pc,'pendulum',clock),patch.object(pc,'DAY_OFFSET',1),patch.object(pc,'get_weather',side_effect=AssertionError('unexpected refetch')):
        p=fixture();assert pc.pick_tomorrow_header_metrics(p,tz)[0]==3
        assert pc.day_night_stats(0,0,tz=KLD_TZ,weather_payload=p)['t_night_min']==0
        assert pc.storm_flags_for_tomorrow(p,tz)['coverage_complete']
        assert pc.storm_short_text(p,tz)=='без шторма'
        p['hourly']['time'][12]='bad';p['current']={'windspeed':10.8,'pressure':1020}
        p['hourly']['wind_gusts_10m'][13]=86.4;p['hourly']['rain']=[]
        assert pc.pick_tomorrow_header_metrics(p,tz)[0] is None
        st=pc.storm_flags_for_tomorrow(p,tz)
        assert not st['coverage_complete'] and st['warning'] and st['max_gust_ms']==24
        assert '24 м/с' in pc.storm_alert_line(p,tz)
        assert pc.storm_short_text({},tz)==INCOMPLETE
        p=fixture();p['daily']['weathercode']=[66];assert 'ледяной дождь' in pc.storm_alert_line(p,tz)
        # Contradictions block both all-clear paths; independently qualified
        # gust and WMO hazards must survive the same incomplete payload.
        for field,value in (('temperature_2m_max',-20),('temperature_2m_min',5),
                            ('wind_gusts_10m_max',1),('wind_speed_10m_max',1)):
            p=fixture();p['daily'][field]=[value]
            assert pc.storm_short_text(p,tz)==INCOMPLETE
            assert not pc.storm_flags_for_tomorrow(p,tz)['coverage_complete']
            p['hourly']['wind_gusts_10m'][13]=86.4
            p['hourly']['weathercode'][5]=66
            st=pc.storm_flags_for_tomorrow(p,tz)
            assert not st['coverage_complete'] and st['warning'] and st['max_gust_ms']==24
            assert '24 м/с' in pc.storm_alert_line(p,tz) and 'ледяной дождь' in pc.storm_alert_line(p,tz)
            assert 'ледяной дождь' in st['warning_text'] and pc.storm_short_text(p,tz)=='шторм'
    print('PASS collector_contract (same payload, no tomorrow current fallback, independent warnings)')


def publisher_contract():
    import post_common as pc
    import format_v2
    collector_contract(pc)
    line='🏙 Калининград — 6/0 °C • облачно • 💨 3 м/с.'
    assert format_v2._morning_core_weather_available(line)
    assert not format_v2._morning_core_weather_available(line+' • '+INCOMPLETE+'.')
    print('PASS publisher_completeness_gate')


def main(*, pure_only=False):
    for case in GOLDEN:
        case();print('PASS',case.__name__)
    print(f'PASS golden groups {len(GOLDEN)}/{len(GOLDEN)}')
    if not pure_only:publisher_contract()

if __name__=='__main__':
    main(pure_only='--pure-only' in sys.argv)
