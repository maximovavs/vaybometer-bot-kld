"""Synthetic offline-only regression for the winter Evening landmark illustration."""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import curated_fallback_kld as cf
from kld_informative_cover import (
    extract_kld_cover_facts, render_kld_informative_cover, validate_kld_cover_semantics,
)

DRIZZLE = """<b>Калининградская область завтра (02.01.2027)</b>
🏙 Калининград — 6/3 °C • 🌦 морось • 💨 6 м/с • порывы до 14 м/с
"""
SCENARIO = "winter_drizzle_landmark"
ASSET = "kld_kant_island_winter_evening_01"

class WinterDrizzleLandmark(unittest.TestCase):
    def select(self, text, mode="evening", **overrides):
        md = extract_kld_cover_facts(text, post_type=mode)
        md.update(overrides)
        return cf.scenario_for_metadata(md, post_type=mode, source_text=text)

    def test_confirmed_drizzle_only(self):
        self.assertEqual(self.select(DRIZZLE), SCENARIO)
        for text, mode in (
            (DRIZZLE, "morning"),
            (DRIZZLE.replace("02.01.2027", "02.07.2027"), "evening"),
            (DRIZZLE.replace("02.01.2027", "31.02.2027"), "evening"),
            (DRIZZLE.replace("02.01.2027", ""), "evening"),
            (DRIZZLE.replace("🌦 морось", "дождь"), "evening"),
            (DRIZZLE.replace("🌦 морось", "🌥 пасмурно"), "evening"),
            (DRIZZLE.replace("🌦 морось", "снег и морось"), "evening"),
            (DRIZZLE.replace("🌦 морось", "гроза"), "evening"),
            (DRIZZLE.replace("🌦 морось", "ледяная морось"), "evening"),
            (DRIZZLE.replace("🌦 морось", "🌦 морось; туман"), "evening"),
            (DRIZZLE.replace("6/3", "6/0"), "evening"),
            (DRIZZLE.replace("6/3", "6/-1"), "evening"),
            (DRIZZLE.replace("14 м/с", "15 м/с"), "evening"),
            (DRIZZLE.replace("14 м/с", "18 м/с"), "evening"),
            (DRIZZLE.replace("6 м/с", "10 м/с"), "evening"),
            (DRIZZLE.replace(" • порывы до 14 м/с", ""), "evening"),
            (DRIZZLE + "⚠️ предупреждение\n", "evening"),
            (DRIZZLE + "Погодные данные неполные\n", "evening"),
        ):
            with self.subTest(text=text, mode=mode):
                try:
                    self.assertNotEqual(self.select(text, mode), SCENARIO)
                except RuntimeError as err:
                    self.assertIn("KLD curated background unavailable", str(err))
        md=extract_kld_cover_facts(DRIZZLE,post_type="evening")
        for flag,value in (("actual_precipitation",False),("drizzle",False),("weather_main","unknown"),
                           ("reduced_visibility",True),("mixed_visibility",True),("hazard_reasons",["гроза"]),
                           ("storm_gust",True),("wind_hazard",True)):
            with self.subTest(flag=flag):
                override=copy.deepcopy(md["weather"]); override[flag]=value
                self.assertNotEqual(self.select(DRIZZLE,weather=override),SCENARIO)

    def test_native_preview_provenance_and_semantics(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"cover.png"
            result=render_kld_informative_cover(DRIZZLE,post_type="evening",output_path=out)
            self.assertEqual((result["curated_asset_id"],result["curated_scenario"]),(ASSET,SCENARIO))
            self.assertTrue(validate_kld_cover_semantics(DRIZZLE,result,post_type="evening")["valid"])
            self.assertEqual(result["facts"],["МОРОСЬ МЕСТАМИ","+6° / +3°","ВЕТЕР 6 М/С · ПОРЫВЫ 14 М/С"])
            attr=result["archive_attribution"]
            self.assertEqual(attr["sha256"],hashlib.sha256((cf.ASSET_ROOT/attr["file"]).read_bytes()).hexdigest())
            self.assertEqual(attr["author"],"Vasilii Martynov")
            self.assertEqual(attr["license"],"CC BY-SA 4.0")
            self.assertIn("не снимок дня",attr["on_image_adaptation"])
            for block in result["fact_layout"]:
                self.assertEqual(" ".join(block["lines"]),block["source_fact"])
            for credit in result["archive_credit_layout"]:
                l,t,r,b=credit["bbox"]
                self.assertTrue(42<=l<r<=1038 and 144<=t<b<=1206)
            tampered=dict(result,curated_asset_id="kld_rain_evening_01")
            self.assertFalse(validate_kld_cover_semantics(DRIZZLE,tampered,post_type="evening")["valid"])

    def test_native_delivery_and_persistent_dedup(self):
        from tools import kld_visual_fixture_image as delivery
        from tools.test_kld_image_first import _args
        from kld_visual_dedup import load_kld_visual_history
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); args=_args(root,post_type="evening"); args.qualified_photo_only=True
            generator=Mock(side_effect=AssertionError("provider called"))
            send=Mock(return_value=111)
            payload=delivery.build_payload(DRIZZLE,"test",post_type="evening")
            kwargs=dict(args=args,message=DRIZZLE,initial_payload=payload,visibility_context=None,
                        history_path=root/"history.json",generate_image=generator,
                        secondary_generate_image=generator,send_photo=send)
            result=delivery.execute_image_delivery(**kwargs)
            self.assertTrue(result["telegram_image_sent"],result)
            caption=send.call_args.args[1]
            self.assertIn("Vasilii Martynov",caption)
            self.assertIn("creativecommons.org/licenses/by-sa/4.0",caption)
            self.assertIn("Изменения:",caption)
            self.assertIn("не снимок дня",caption)
            self.assertEqual(len(load_kld_visual_history(root/"history.json")),1)
            result=delivery.execute_image_delivery(**kwargs)
            self.assertFalse(result["telegram_image_sent"])
            self.assertEqual(send.call_count,1)
            self.assertEqual(len(load_kld_visual_history(root/"history.json")),1)
            generator.assert_not_called()

    def test_no_archive_for_hazard(self):
        from tools import kld_visual_fixture_image as delivery
        from tools.test_kld_image_first import _args
        for text in (DRIZZLE.replace("14 м/с","18 м/с")+"⚠️ Штормовое предупреждение\n",
                     DRIZZLE.replace("🌦 морось","🌫 туман"),
                     DRIZZLE.replace("🌦 морось","ледяная морось")):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as d:
                root=Path(d); args=_args(root,post_type="evening"); args.qualified_photo_only=True
                generator=Mock(side_effect=AssertionError("provider called")); send=Mock(); record=Mock()
                r=delivery.execute_image_delivery(args=args,message=text,
                    initial_payload=delivery.build_payload(text,"test",post_type="evening"),
                    visibility_context=None,history_path=root/"history.json",generate_image=generator,
                    secondary_generate_image=generator,send_photo=send,record_publication=record)
                self.assertFalse(r["telegram_image_sent"],r)
                generator.assert_not_called(); send.assert_not_called(); record.assert_not_called()

    def test_tampered_photo_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); attr=cf._MANIFEST["archive_assets"][ASSET]
            (root/attr["file"]).write_bytes(b"not an authorized photo")
            with patch.object(cf,"ASSET_ROOT",root):
                with self.assertRaisesRegex(RuntimeError,"hash mismatch"):
                    cf.render_curated_cover(extract_kld_cover_facts(DRIZZLE,post_type="evening"),
                        source_text=DRIZZLE,post_type="evening",output_path=root/"no.png")
                self.assertFalse((root/"no.png").exists())

if __name__=="__main__": unittest.main()
