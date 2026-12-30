"""Offline-only seasonal archive tests; no provider or Telegram access."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from PIL import Image
import curated_fallback_kld as cf
from kld_informative_cover import (
    extract_kld_cover_facts, render_kld_informative_cover, validate_kld_cover_semantics,
)
from tools.test_kld_winter_partly_cloudy import FIXTURE

CLOUDY = FIXTURE.replace("🌤 переменная облачность", "☁️ пасмурно")
STORM = CLOUDY.replace("☁️ пасмурно", "🌧 дождь и морось").replace("порывы до 7 м/с", "порывы до 16 м/с") + "\n⚠️ Штормовое предупреждение: порывы до 16 м/с.\n"
ASSET = "kld_dona_tower_winter_cloudy_01"
SCENARIO = "winter_overcast_landmark"

class WinterLandmark(unittest.TestCase):
    def scenario(self, text, mode="morning"):
        return cf.scenario_for_metadata(
            extract_kld_cover_facts(text, post_type=mode),
            post_type=mode, source_text=text)

    def test_strict_scope(self):
        self.assertEqual(self.scenario(CLOUDY), SCENARIO)
        self.assertEqual(self.scenario(CLOUDY.replace("🏙 Калининград —", "Погода: 🏙️ Калининград —")), SCENARIO)
        for text, mode in (
                (STORM, "morning"), (STORM, "evening"),
                (CLOUDY.replace("☁️ пасмурно", "☁️ туман"), "morning"),
                (CLOUDY.replace("☁️ пасмурно", "🌧 дождь"), "morning"),
                (CLOUDY.replace("☁️ пасмурно", "снег"), "morning"),
                (CLOUDY.replace("порывы до 7 м/с", "порывы до 12 м/с"), "morning"),
                (CLOUDY.replace(" • порывы до 7 м/с", ""), "morning"),
                (CLOUDY.replace("6/3", "2/-1"), "morning"),
                (CLOUDY.replace("19.12.2026", "19.06.2026"), "morning"),
                (CLOUDY.replace("19.12.2026", "31.02.2026"), "morning"),
                (CLOUDY + "Погодные данные неполные", "morning"),
                (CLOUDY + "⚠️ предупреждение", "morning"),
                (CLOUDY, "evening")):
            with self.subTest(text=text, mode=mode):
                try:
                    self.assertNotEqual(self.scenario(text, mode), SCENARIO)
                except RuntimeError as err:
                    self.assertIn("KLD curated background unavailable", str(err))
        self.assertEqual(self.scenario(FIXTURE), "winter_partly_cloudy")

    def test_provenance_preview_and_semantics(self):
        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / "preview.png"
            result = render_kld_informative_cover(CLOUDY, post_type="morning", output_path=output)
            self.assertEqual(result["curated_asset_id"], ASSET)
            self.assertTrue(validate_kld_cover_semantics(CLOUDY, result, post_type="morning")["valid"])
            attr = result["archive_attribution"]
            source = cf.ROOT / "assets/weekly/kld/kld_winter_dona_tower.jpg"
            self.assertEqual(attr["reviewed_parent_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(attr["sha256"], hashlib.sha256((cf.ASSET_ROOT / attr["file"]).read_bytes()).hexdigest())
            self.assertIn("иллюстрация", attr["on_image_adaptation"])
            self.assertEqual(attr["author"], "Рина Мороз")
            self.assertEqual(attr["license"], "CC BY-SA 4.0")
            with Image.open(output) as im:
                self.assertEqual(im.size, (1080, 1350))
                self.assertEqual(json.loads(im.info["archive_attribution"]), attr)
            for block in result["fact_layout"]:
                self.assertEqual(" ".join(block["lines"]), block["source_fact"])
            for credit in result["archive_credit_layout"]:
                l,t,r,b = credit["bbox"]
                self.assertTrue(42<=l<r<=1038 and 144<=t<b<=1206)
            tampered = dict(result, curated_asset_id="kld_winter_overcast_01")
            self.assertFalse(validate_kld_cover_semantics(CLOUDY, tampered, post_type="morning")["valid"])
            self.assertFalse(validate_kld_cover_semantics(STORM, result, post_type="evening")["valid"])

    def test_real_qualified_delivery_and_no_hazard_image(self):
        from tools import kld_visual_fixture_image as delivery
        from tools.test_kld_image_first import _args
        for msg, mode, accepted in (
                (CLOUDY, "morning", True), (STORM, "morning", False),
                (STORM, "evening", False), (CLOUDY.replace("☁️ пасмурно", "туман"), "morning", False)):
            with self.subTest(mode=mode, accepted=accepted), tempfile.TemporaryDirectory() as d:
                root=Path(d)
                args=_args(root, post_type=mode)
                args.qualified_photo_only=True
                generator=Mock(side_effect=AssertionError("Provider called"))
                send=Mock(return_value=111)
                record=Mock(return_value={})
                payload=delivery.build_payload(msg, "test", post_type=mode)
                result=delivery.execute_image_delivery(
                    args=args,message=msg,initial_payload=payload,
                    visibility_context=None,history_path=root/"history.json",
                    generate_image=generator,secondary_generate_image=generator,
                    send_photo=send,record_publication=record)
                generator.assert_not_called()
                if accepted:
                    self.assertTrue(result["telegram_image_sent"], result)
                    caption = send.call_args.args[1]
                    self.assertIn("Рина Мороз", caption)
                    self.assertIn("creativecommons.org/licenses/by-sa/4.0", caption)
                    self.assertIn("Изменения:", caption)
                else:
                    self.assertFalse(result["telegram_image_sent"], result)
                    send.assert_not_called()
                    record.assert_not_called()

    def test_real_history_prevents_duplicate_archive(self):
        from tools import kld_visual_fixture_image as delivery
        from tools.test_kld_image_first import _args
        from kld_visual_dedup import load_kld_visual_history
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            args=_args(root, post_type="morning")
            args.qualified_photo_only=True
            generator=Mock(side_effect=AssertionError("Provider called"))
            send=Mock(return_value=111)
            payload=delivery.build_payload(CLOUDY, "test", post_type="morning")
            kwargs=dict(args=args,message=CLOUDY,initial_payload=payload,
                        visibility_context=None,history_path=root/"history.json",
                        generate_image=generator,secondary_generate_image=generator,
                        send_photo=send)
            first=delivery.execute_image_delivery(**kwargs)
            self.assertTrue(first["telegram_image_sent"])
            self.assertEqual(len(load_kld_visual_history(root/"history.json")),1)
            second=delivery.execute_image_delivery(**kwargs)
            self.assertFalse(second["telegram_image_sent"])
            self.assertEqual(send.call_count,1)
            self.assertEqual(len(load_kld_visual_history(root/"history.json")),1)
            generator.assert_not_called()

    def test_tamper_hash_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            attr=cf._MANIFEST["archive_assets"][ASSET]
            (root/attr["file"]).write_bytes(b"tampered")
            with patch.object(cf,"ASSET_ROOT",root):
                with self.assertRaisesRegex(RuntimeError,"hash mismatch"):
                    cf.render_curated_cover(extract_kld_cover_facts(CLOUDY,post_type="morning"),
                        source_text=CLOUDY,post_type="morning",output_path=root/"no.png")
                self.assertFalse((root/"no.png").exists())

if __name__=="__main__":
    unittest.main()
