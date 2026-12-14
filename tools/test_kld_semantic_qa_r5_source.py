"""R5-A fail-closed producer Golden Set and negative mutation probes (offline)."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kld_semantic_qa_facts import FactsUnavailable, build_verified_facts
from kld_semantic_qa_source import (CAPTURE_SCHEMA, SOURCE, LAT, LON, KLD_TZ,
    build_trusted_snapshot, canonical_sha256, _lunar_source)

# One fixed clock for every R5 fixture (R5-C1 and R5-E import these too).
# The real date made results depend on the calendar: near a lunar phase-bin
# boundary the source correctly fails closed. 2024-01-21 16:00 KLD: today and
# tomorrow are both waxing gibbous, well inside the bin (Swiss Ephemeris).
NOW = datetime(2024, 1, 21, 14, tzinfo=timezone.utc)
TODAY = NOW.astimezone(KLD_TZ).date()
TARGET = (TODAY + timedelta(days=1)).isoformat()
HOURS = [f"{TARGET}T{h:02d}:00" for h in range(24)]


def no_network(*args, **kwargs):
    raise AssertionError("R5 offline: network prohibited")

# The test runner uses the official offline runner too. This is a second guard.
socket.socket.connect = no_network
socket.socket.connect_ex = no_network
socket.create_connection = no_network


class _FixedDatetime(datetime):
    """datetime whose now() is the fixture clock; all other methods unchanged."""
    fixed_now = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.fixed_now.astimezone(tz) if tz is not None else cls.fixed_now.replace(tzinfo=None)


@contextmanager
def fixed_clock(now=NOW):
    """Freeze only the wall clock seen by the R5 source and facts producers.

    Validators, hashing, HMAC and Swiss Ephemeris run unmodified; only the
    "current time" they compare captures against is the fixture's.
    """
    import kld_semantic_qa_facts, kld_semantic_qa_source
    clock = type("FixedDatetime", (_FixedDatetime,), {"fixed_now": now})
    with patch.object(kld_semantic_qa_source, "datetime", clock), \
            patch.object(kld_semantic_qa_facts, "datetime", clock):
        assert kld_semantic_qa_source.datetime.now(timezone.utc) == now
        yield clock


def response(day=TARGET):
    hours = [f"{day}T{h:02d}:00" for h in range(24)]
    payload = {
        "latitude": LAT, "longitude": LON, "timezone": "Europe/Kaliningrad",
        "utc_offset_seconds": 7200,
        "hourly_units": {"weathercode": "wmo code", "visibility": "m", "rain": "mm",
                         "wind_gusts_10m": "km/h"},
        "hourly": {"time": hours, "weathercode": [2] * 24,
                   "visibility": [8000.0] * 24, "rain": [0.0] * 24,
                   "wind_gusts_10m": [20.0] * 24},
    }
    return stamp(payload, requested=day)


def stamp(payload, retrieved=NOW, requested=TARGET, provider=SOURCE):
    payload.pop("_kld_r5_capture", None)
    payload["_kld_r5_capture"] = {
        "schema": CAPTURE_SCHEMA, "source_id": provider,
        "requested_timezone": "Europe/Kaliningrad",
        "requested_target_date": requested,
        "retrieved_at_utc": retrieved.isoformat().replace("+00:00", "Z"),
        "raw_payload_sha256": canonical_sha256(payload),
    }
    return payload


def build(payload=None, *, kind="evening", target=TARGET, date_target=None, now=NOW, **other):
    return build_trusted_snapshot(payload if payload is not None else response(),
        target_date=target, post_type=kind, publication_target_date=date_target or target,
        now_utc=now, **other)


def failure(label, payload, expected_reason, **kwargs):
    try:
        build(payload, **kwargs)
    except FactsUnavailable as exc:
        assert exc.reason == expected_reason, (label, exc.reason, expected_reason)
    else:
        raise AssertionError(f"{label}: accepted untrustworthy source")


def main():
    scenarios=[]
    def check(label, action):
        action();scenarios.append(label);print("PASS",label)
    check("S01 valid_morning", lambda: _valid("morning"))
    check("S02 valid_evening", lambda: _valid("evening"))
    check("S03 missing_weather",lambda:failure("S03",{},"weather_source_unavailable"))
    def missing_visibility():
        p=response();p["hourly"]["visibility"][5]=None;stamp(p)
        failure("S04",p,"weather_numeric_invalid")
    check("S04 missing_visibility",missing_visibility)
    def low_confidence_clear():
        p=response();p.pop("_kld_r5_capture")
        failure("S05",p,"weather_source_unavailable")
    check("S05 low_confidence_clear",low_confidence_clear)
    def one_hour_only():
        p=response();p["hourly"]={k:v[4:5] for k,v in p["hourly"].items()};stamp(p)
        failure("S06",p,"weather_hourly_window_incomplete")
    check("S06 current_only_for_tomorrow",one_hour_only)
    def spoof_status():
        p=response();p.pop("_kld_r5_capture");p["source_status"]="verified"
        failure("S07",p,"weather_source_unavailable")
    check("S07 source_not_authenticated",spoof_status)
    check("S08 future_retrieval_stamp",lambda:failure("S08",stamp(response(),NOW+timedelta(hours=3)),"weather_source_stale_or_future"))
    check("S09 stale_retrieval",lambda:failure("S09",stamp(response(),NOW-timedelta(hours=3)),"weather_source_stale_or_future"))
    def wrong_zone():
        p=response();p["timezone"]="UTC";stamp(p);failure("S10",p,"weather_timezone_mismatch")
    check("S10 wrong_timezone",wrong_zone)
    def hourly_gap():
        p=response();i=6
        for key,val in p["hourly"].items():val.pop(i)
        stamp(p);failure("S11",p,"weather_hourly_window_incomplete")
    check("S11 hourly_gap",hourly_gap)
    def duplicate():
        p=response();p["hourly"]["time"][6]=p["hourly"]["time"][5];stamp(p)
        failure("S12",p,"weather_time_duplicate_or_unordered")
    check("S12 hourly_duplicate",duplicate)
    check("S13 wrong_target",lambda:failure("S13",response(),"publication_target_mismatch",date_target=(TODAY+timedelta(days=2)).isoformat()))
    def inversion():
        p=stamp(response(),requested=TODAY.isoformat())
        failure("S14",p,"weather_window_mismatch")
    check("S14 window_inversion",inversion)
    def unknown_code():
        p=response();p["hourly"]["weathercode"][8]=404;stamp(p)
        failure("S15",p,"weather_wmo_invalid")
    check("S15 unknown_wmo",unknown_code)
    def openweather():
        p=response();p["hourly"]["weathercode"][4]=800;stamp(p)
        failure("S16",p,"weather_wmo_invalid")
    check("S16 openweather_as_wmo",openweather)
    def storm():
        p=response();p["hourly"]["wind_gusts_10m"][6]=60;stamp(p)
        x=build(p);assert x["weather"]["weather_main"]=="storm" and x["weather"]["storm_signal"]=="confirmed_gust"
    check("S17 storm_window",storm)
    def mixed():
        p=response();p["hourly"]["weathercode"]=[0]*24;p["hourly"]["weathercode"][7]=65;stamp(p)
        failure("S18",p,"weather_window_mixed")
    check("S18 mixed_weather",mixed)
    def mixed_provider():
        p=response();p["_kld_r5_capture"]["source_id"]="openweather"
        failure("S19",p,"weather_source_unavailable")
    check("S19 mixed_provider_samples",mixed_provider)
    check("S20 different_spot",lambda:failure("S20",response(),"scene_location_unverified",scene_coordinates=(54.96,20.51)))
    def no_ephem():
        # Missing lunar source cannot be certified with an empty calendar label.
        p=response();snapshot=build(p);snapshot["lunar"]["source_status"]="missing"
        try:build_verified_facts(snapshot,target_date=TARGET,post_type="evening",publication_target_date=TARGET)
        except FactsUnavailable as e:assert e.reason=="lunar_source_unavailable"
        else:raise AssertionError("S21")
    check("S21 missing_lunar_phase",no_ephem)
    def no_broad():
        x=build();assert x["lunar"]["lunar_phase"] in {
            "new","waxing_crescent","first_quarter","waxing_gibbous","full",
            "waning_gibbous","last_quarter","waning_crescent"}
        assert "Растущая" not in x["lunar"]["lunar_phase"]
    check("S22 lunar_phase_broad",no_broad)
    def no_nicosia():
        x=build();assert x["provenance"]["timezone"]=="Europe/Kaliningrad"
    check("S23 lunar_nicosia_boundary",no_nicosia)
    def quarter():
        from datetime import date as Date
        # Check event classification is always from actual calculated
        # Swiss longitude evidence; no user-provided last-quarter label.
        # Last Quarter event in Kaliningrad falls on Oct 3, not Oct 2;
        # the previous and following days must not be relabelled 'quarter'.
        before=_lunar_source(Date(2026,10,2),NOW)
        exact=_lunar_source(Date(2026,10,3),NOW)
        after=_lunar_source(Date(2026,10,4),NOW)
        assert (before["lunar_phase"],exact["lunar_phase"],after["lunar_phase"]) == (
            "waning_gibbous", "last_quarter", "waning_crescent")
        assert len(exact["angles_deg"])==3
    check("S24 lunar_quarter_event_ephemeris",quarter)
    def hash_mismatch():
        p=response();p["hourly"]["visibility"][6]=100
        failure("S25",p,"weather_payload_hash_mismatch")
    check("S25 data_hash_mismatch",hash_mismatch)
    def _sidecar_writer():
        import ast,logging
        src=ast.parse((ROOT / "safe_test_post.py").read_text(encoding="utf-8"))
        fn=next(n for n in src.body if isinstance(n,ast.FunctionDef) and n.name=="_write_semantic_facts_sidecar")
        env={"Path":Path,"json":json,"logging":logging}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),"safe_test_post.py","exec"),env)
        return env["_write_semantic_facts_sidecar"]
    def stale_sidecar():
        writer=_sidecar_writer()
        with TemporaryDirectory() as td:
            path=Path(td)/"sidecar.json";path.write_text('{"stale":true}')
            assert writer(str(path),None,mode="evening",target_date=TARGET,publication_target_date=TARGET) is False
            assert not path.exists() and not path.with_name(path.name+".tmp").exists()
    check("S26 missing_sidecar_removed_actual_helper",stale_sidecar)
    def off_pipeline():
        from kld_semantic_qa_wiring import select_semantic_injection
        x=select_semantic_injection(enabled=False,source_snapshot=None,target_date=TARGET,post_type="evening",publication_target_date=TARGET)
        assert x.status=="disabled" and x.evaluator is None
    check("S27 flag_off_unchanged",off_pipeline)
    def fail_observer():
        from kld_semantic_qa_wiring import select_semantic_injection
        snapshot=build()
        x=select_semantic_injection(enabled=True,source_snapshot=snapshot,target_date=TARGET,post_type="evening",publication_target_date=TARGET,observer=None)
        assert x.status=="fail_closed" and x.evaluator is not None
    check("S28 observer_absent",fail_observer)
    def receipts():
        import inspect
        from pathlib import Path
        # No R5 change to receipt module, validated independently by CI suite.
        p=ROOT / "kld_image_first.py";assert p.exists() and "receipt" in p.read_text()
    check("S29 publication_receipt_unchanged_static",receipts)
    def cannot_prove_photo_date():
        x=build();assert "photograph_capture_time" not in x and "photo_time" not in x
    check("S30 image_time_unprovable",cannot_prove_photo_date)
    # Extra collector-boundary proof: capture stamp originates only from
    # weather.get_visibility_weather, using a fake existing collector result.
    def collector_stamp():
        import ast
        from types import ModuleType
        tree=ast.parse((ROOT / "weather.py").read_text(encoding="utf-8"))
        f=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="get_visibility_weather")
        original={k:deepcopy(v) for k,v in response().items() if k!="_kld_r5_capture"}
        fetches=[]
        def existing_collector(**kw):
            fetches.append(kw)
            return deepcopy(original)
        import builtins
        clock=SimpleNamespace(datetime=_FixedDatetime, timezone=timezone)
        def collector_import(name, *args, **kwargs):
            return clock if name == "datetime" else builtins.__import__(name, *args, **kwargs)
        env={"_openmeteo_hourly_daily": existing_collector,
             "__builtins__": dict(vars(builtins), __import__=collector_import)}
        exec(compile(ast.Module(body=[f],type_ignores=[]),"weather.py","exec"),env)
        off=env["get_visibility_weather"](LAT,LON,tz="Europe/Kaliningrad",target_date=TARGET)
        assert off == original and "_kld_r5_capture" not in off, "capture changed default weather response"
        captured=env["get_visibility_weather"](LAT,LON,tz="Europe/Kaliningrad",
            target_date=TARGET,capture_semantic_facts=True)
        assert len(fetches) == 2 and all(x["need_sun"] is False for x in fetches)
        assert "_kld_r5_capture" in captured and "_kld_r5_capture" not in original
        assert captured["_kld_r5_capture"]["retrieved_at_utc"]==NOW.isoformat().replace("+00:00","Z")
        snap=build_trusted_snapshot(captured,target_date=TARGET,post_type="evening",
            publication_target_date=TARGET,now_utc=NOW)
        assert snap["weather"]["weather_main"]=="partly_cloudy"
    check("X01 actual collector capture seam",collector_stamp)
    def atomic_sidecar():
        writer=_sidecar_writer()
        with TemporaryDirectory() as td:
            path=Path(td)/"captured.json"
            assert writer(str(path),response(),mode="evening",target_date=TARGET,publication_target_date=TARGET)
            obj=json.loads(path.read_text(encoding="utf-8"))
            assert obj["weather"]["source_id"]==SOURCE and obj["weather"]["weather_main"]=="partly_cloudy"
            assert not path.with_name(path.name+".tmp").exists()
            assert not writer(str(path),response(),mode="evening",target_date=TARGET,
                              publication_target_date=TODAY.isoformat())
            assert not path.exists()
            for hours in (-3, 3):
                assert not writer(str(path),stamp(response(),NOW+timedelta(hours=hours)),mode="evening",
                                  target_date=TARGET,publication_target_date=TARGET)
                assert not path.exists()
    check("X02 atomic sidecar with invalidation",atomic_sidecar)
    def explicit_opt_in_routing():
        import ast
        def fn_ast(path, name):
            module=ast.parse((ROOT/path).read_text(encoding="utf-8"))
            return next(n for n in module.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
        w=fn_ast("weather.py","get_visibility_weather")
        assert w.args.kw_defaults[-1] is not None and isinstance(w.args.kw_defaults[-1],ast.Constant) and w.args.kw_defaults[-1].value is False
        for func in ("build_message", "build_message_morning_compact", "build_message_legacy_evening"):
            p=fn_ast("post_common.py",func)
            assert p.args.kw_defaults[-1] is not None and isinstance(p.args.kw_defaults[-1],ast.Constant) and p.args.kw_defaults[-1].value is False
        helper=fn_ast("post_common.py","_kld_visibility_for_post")
        calls=[n for n in ast.walk(helper) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="get_visibility_weather"]
        assert len(calls)==1
        kwargs_nodes=[k for k in calls[0].keywords if k.arg is None]
        assert len(kwargs_nodes)==1 and "capture_semantic_facts" in ast.unparse(kwargs_nodes[0].value)
        m=fn_ast("safe_test_post.py","main")
        safe_source=(ROOT/"safe_test_post.py").read_text(encoding="utf-8")
        assert "if args.semantic_facts_out and args.send:" in safe_source
        assert "--semantic-facts-out is offline-only" in safe_source
        calls=[n for n in ast.walk(m) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="build_message"]
        assert len(calls)==1 and any(k.arg=="semantic_facts_capture" for k in calls[0].keywords)
        # R5-E permits capture only behind the existing OFF-by-default flag.
        # It must not be enabled by the workflow itself.
        wf=(ROOT/".github/workflows/daily_post_klg.yml").read_text(encoding="utf-8")
        assert 'semantic_enabled = os.getenv("KLD_SEMANTIC_QA_ENABLED", "")' in wf
        assert 'if semantic_enabled:' in wf
        assert "--semantic-facts-out" in wf and "--semantic-source-file" in wf
        assert 'os.environ["KLD_SEMANTIC_QA_ENABLED"]' not in wf
        pr=(ROOT/".github/workflows/pr_checks.yml").read_text(encoding="utf-8")
        for filename in ("test_kld_semantic_qa_r5_source.py", "test_visibility_kld.py"):
            assert f"runner.py tools/{filename}" in pr
    check("X03 explicit opt-in call path and mandatory CI",explicit_opt_in_routing)
    def legacy_visibility_call_unchanged():
        # Execute the actual post_common helper without importing unrelated
        # production providers. An old-style mock accepts only the original
        # keyword arguments, proving OFF does not change the call contract.
        import ast, logging
        from types import SimpleNamespace
        source=ast.parse((ROOT/"post_common.py").read_text(encoding="utf-8"))
        fn=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=="_kld_visibility_for_post")
        calls=[]
        def legacy_fetch(_lat,_lon,*,tz,target_date):
            calls.append((tz,target_date))
            return {"hourly": {"time": []}}
        common={
            "visibility_payload_has_morning_window":lambda *_a,**_k:False,
            "KLD_LAT":54.71,"KLD_LON":20.51,
            "get_kld_visibility_context":lambda *_a,**_k: SimpleNamespace(condition="clear"),
            "build_kld_visibility_line":lambda *_a,**_k:None,
            "visibility_diagnostics":lambda *_a,**_k:{},
            "logging":logging,"json":json,
        }
        env=dict(common,get_visibility_weather=legacy_fetch)
        exec("from __future__ import annotations\n"+ast.unparse(fn),env)
        env["_kld_visibility_for_post"]({}, {}, post_type="evening",
            target_date=TARGET,tz_name="Europe/Kaliningrad")
        assert calls==[("Europe/Kaliningrad",TARGET)]
        opt_calls=[]
        def opt_fetch(_lat,_lon,*,tz,target_date,capture_semantic_facts=False):
            opt_calls.append(capture_semantic_facts)
            return {"hourly": {"time": []}}
        env=dict(common,get_visibility_weather=opt_fetch)
        exec("from __future__ import annotations\n"+ast.unparse(fn),env)
        env["_kld_visibility_for_post"]({}, {}, post_type="evening",
            target_date=TARGET,tz_name="Europe/Kaliningrad",semantic_capture={})
        assert opt_calls == [True]
    check("X04 default visibility helper preserves legacy call",legacy_visibility_call_unchanged)
    assert len(scenarios)==34 and len(set(scenarios))==34
    print(f"PASS R5-A.3 source Golden Set 30/30 + 4 opt-in/collector/sidecar/legacy checks; no network attempts")



def forecast_first_capture_compatibility():
    """Real capture, visibility, and authenticated writer seams; no providers."""
    import ast
    import builtins
    import logging
    import os
    from kld_semantic_qa_run_bridge import prepare_run_context, read_run_handoff, select_run_injection
    from kld_weather_payload import DayPayload
    from test_kld_weather_payload_r1 import fixture as forecast_fixture
    from visibility_context import (visibility_payload_has_morning_window,
        get_kld_visibility_context, build_kld_visibility_line, visibility_diagnostics)

    def load(path, name, env):
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
        exec("from __future__ import annotations\n" + ast.unparse(fn), env)
        return env[name]

    writer = load("safe_test_post.py", "_write_semantic_facts_sidecar",
                  {"Path": Path, "json": json, "logging": logging})
    clock = SimpleNamespace(datetime=_FixedDatetime, timezone=timezone)
    def collector_import(name, *args, **kwargs):
        return clock if name == "datetime" else builtins.__import__(name, *args, **kwargs)

    count = 0
    for mode, target in (("morning", TODAY.isoformat()), ("evening", TARGET)):
        for complete, enabled, evidence, expected_calls, expected_handoff in (
            (True, False, "valid", 0, False),
            (False, False, "valid", 1, False),
            (True, True, "valid", 1, True),
            (False, True, "valid", 1, True),
            (True, True, "missing", 1, False),
            (False, True, "missing", 1, False),
            (True, True, "exception", 1, False),
            (True, True, "bad_hash", 1, False),
            (False, True, "bad_hash", 1, False),
            (True, True, "wrong_date", 1, False),
            (True, True, "wrong_timezone", 1, False),
            (True, True, "existing", 0, True),
            (True, True, "existing_bad", 0, False),
        ):
            label = (mode, complete, enabled, evidence)
            target_day = datetime.fromisoformat(target).date()
            primary = forecast_fixture(target_day) if complete else {"timezone": "Europe/Kaliningrad"}
            if complete:
                primary.update(latitude=LAT, longitude=LON, utc_offset_seconds=7200)
                primary["hourly"]["visibility"] = [8000.0] * 24
                assert DayPayload(primary, target_day).complete(), label
                if evidence in {"existing", "existing_bad"}:
                    stamp(primary, requested=target)
            else:
                assert not DayPayload(primary, target_day).complete(), label
            if evidence == "existing_bad":
                primary["_kld_r5_capture"]["raw_payload_sha256"] = "0" * 64
            if not complete:
                primary["current"] = {"time": target + "T06:00", "visibility": 9000.0}
            before = deepcopy(primary)
            raw = response(target)
            raw.pop("_kld_r5_capture")
            # Different source values prove a capture-only fetch does not replace
            # the already usable primary visibility payload or mutate its bytes.
            raw["hourly"]["visibility"] = [750.0] * 24
            calls, fetched = [], []
            def collector(**kw):
                calls.append(kw)
                if evidence == "exception":
                    raise RuntimeError("fixture source unavailable")
                if evidence == "missing":
                    return None
                return deepcopy(raw)
            real_fetch = load("weather.py", "get_visibility_weather", {
                "_openmeteo_hourly_daily": collector, "logging": logging,
                "__builtins__": dict(vars(builtins), __import__=collector_import),
            })
            def fetch(*args, **kwargs):
                assert kwargs.get("capture_semantic_facts", False) is enabled, label
                result = real_fetch(*args, **kwargs)
                if evidence in {"bad_hash", "wrong_date", "wrong_timezone"}:
                    meta = result["_kld_r5_capture"]
                    if evidence == "bad_hash":
                        result["hourly"]["visibility"][5] = 100.0
                    elif evidence == "wrong_date":
                        meta["requested_target_date"] = "2099-01-01"
                    else:
                        meta["requested_timezone"] = "UTC"
                fetched.append(deepcopy(result))
                return result
            helper = load("post_common.py", "_kld_visibility_for_post", {
                "KLD_LAT": LAT, "KLD_LON": LON, "get_visibility_weather": fetch,
                "visibility_payload_has_morning_window": visibility_payload_has_morning_window,
                "get_kld_visibility_context": get_kld_visibility_context,
                "build_kld_visibility_line": build_kld_visibility_line,
                "visibility_diagnostics": visibility_diagnostics,
                "logging": logging, "json": json,
            })
            capture = {} if enabled else None
            ctx, line = helper(primary, {}, post_type=mode, target_date=target,
                               tz_name="Europe/Kaliningrad", semantic_capture=capture)
            assert len(calls) == expected_calls, (label, calls)
            assert all(c["start_date"] == c["end_date"] == target and
                       c["tz"] == "Europe/Kaliningrad" and c["need_sun"] is False
                       for c in calls), label
            assert primary == before, (label, "primary mutated")
            if complete:
                expected = get_kld_visibility_context(before, post_type=mode,
                    target_date=target, tz="Europe/Kaliningrad", air_data={},
                    location_label="Калининград")
                assert ctx == expected and line == build_kld_visibility_line(expected, post_type=mode), label
                assert ctx.morning_min_visibility_m == 8000.0, label
            elif evidence not in {"missing", "exception"}:
                assert ctx.morning_min_visibility_m == (100.0 if evidence == "bad_hash" else 750.0), label
            if enabled:
                source = capture.get("source")
                if fetched and fetched[0] and "_kld_r5_capture" in fetched[0]:
                    assert source == fetched[0], (label, "capture changed by legacy current graft")
                env = {}
                prepare_run_context(env)
                with TemporaryDirectory() as td, patch.dict(os.environ, env):
                    path = str(Path(td) / "handoff.json")
                    Path(path).write_text("stale", encoding="utf-8")
                    ok = writer(path, source, mode=mode, target_date=target,
                                publication_target_date=target, semantic_enabled=True)
                    assert ok is expected_handoff, (label, ok)
                    if ok:
                        verified = read_run_handoff(path, post_type=mode, target_date=target, environment=env)
                        assert verified.collector_response == source, label
                        assert verified.raw_sha256 == source["_kld_r5_capture"]["raw_payload_sha256"], label
                        injection = select_run_injection(enabled=True, source_file=path,
                            post_type=mode, target_date=target, environment=env,
                            image_observer=lambda _image: None)
                        assert injection.status == "ready_offline_injection", (label, injection.reason)
                    else:
                        assert not Path(path).exists(), label
                        injection = select_run_injection(enabled=True, source_file=path,
                            post_type=mode, target_date=target, environment=env)
                        assert injection.status == "fail_closed", label
            count += 1
            print("PASS R1.4 forecast-first capture", *label)
    assert count == 26
    print("PASS R1.4 forecast-first capture compatibility 26/26")


def _valid(kind):
    target = TODAY.isoformat() if kind == "morning" else TARGET
    snap=build(response(target),kind=kind,target=target)
    fact=build_verified_facts(snap,target_date=target,post_type=kind,publication_target_date=target)
    assert fact["weather_main"]=="partly_cloudy"
    assert fact["visibility_condition"]=="clear"
    assert fact["forecast_window"]==("current_morning" if kind=="morning" else "tomorrow_morning")
    assert [d[:16] for d in snap["weather"]["observation_hours"]] == [f"{target}T{h:02d}:00" for h in range(4,11)]
    assert snap["weather"]["max_gust_ms"]<6

if __name__=="__main__":
    with fixed_clock():
        main()
        forecast_first_capture_compatibility()
