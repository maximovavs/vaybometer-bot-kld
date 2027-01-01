"""PORT-09 real weekly overflow and strict production photo route, no network."""
import os, unittest, tempfile
from pathlib import Path
from datetime import date
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
import asyncio
from PIL import Image, ImageDraw
import weekly_cover
import weekly_photo_cover as cover
import send_weekly_forecast as publisher
# Keep the new archive regressions in the existing offline PORT-09 CI entry.
from tools.test_kld_winter_landmark import WinterLandmark
from tools.test_kld_winter_drizzle_landmark import WinterDrizzleLandmark

WEEK=date(2026,12,28)
TEXT="""🗓 Вайб недели: 28 декабря–03 января
✨ Главный фон недели
Опасные явления по прогнозу: штормовые порывы до 16.7 м/с.

🌿 Смысл недели
Прогноз погоды — для Калининграда; условия других районов уточнять отдельно.

🌦 Погода
Опасные явления по прогнозу для Калининграда: штормовые порывы до 16.7 м/с. Температура держится в диапазоне 3–8°C.

🌊 Балтика
Вода 4–6°C (текущая оценка, не прогноз на неделю); у открытой воды ветер ощущается сильнее.

🏄 Вода и спорт
SUP: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.
Кайт/винг/винд: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.
Серф: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.
"""
class Port09(unittest.TestCase):
    def test_real_overflow_and_geometry(self):
        rendered=ImageDraw.Draw(Image.new('RGB',(1080,1350)))
        v=cover._section(TEXT,"🌦 Погода")
        with self.assertRaisesRegex(ValueError,"exceeds glass"):
            cover._fit(rendered,v,cover._font(24),cover._KLD_COLUMN_TEXT_WIDTH,3)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"WEEKLY_PHOTO_COVER_ENABLED":"1"}):
            result=weekly_cover.render_weekly_cover(TEXT,start=WEEK,output_path=Path(d)/'cover.png')
            self.assertEqual(result['weather_fact'],v)
            self.assertEqual(result['archive_kind'],'landmark')
            self.assertEqual(result['asset'],'kld_winter_dona_tower.jpg')
            self.assertTrue(result['archive_license_url'].endswith('/by-sa/4.0/'))
            self.assertEqual(result['temperature_label'],'3–8°C')
            self.assertEqual(result['sea_temperature_label'],'4–6°C')
    def test_stop_no_qualified_or_disabled(self):
        with tempfile.TemporaryDirectory() as d, patch.object(weekly_cover,'_render_legacy_preview',side_effect=AssertionError("legacy")):
            out=Path(d)/'x.png'
            for mode,week in [('0',WEEK),('1',date(2026,10,12))]:
                with patch.dict(os.environ,{"WEEKLY_PHOTO_COVER_ENABLED":mode}), self.assertRaises(ValueError):
                    weekly_cover.render_weekly_cover(TEXT,start=week,output_path=out)
                self.assertFalse(out.exists())
            with patch.dict(os.environ,{"WEEKLY_PHOTO_COVER_ENABLED":"1"}),patch.object(cover,'render_photo_cover',side_effect=ValueError("photo rejected")),self.assertRaises(ValueError):
                weekly_cover.render_weekly_cover(TEXT,start=WEEK,output_path=out)
            self.assertFalse(out.exists())
    def test_full_text_on_unrenderable_warning(self):
        import telegram
        send=AsyncMock(return_value=SimpleNamespace(message_id=7))
        photo=AsyncMock()
        original=TEXT.replace("ветер ощущается сильнее.","опасные волны.")
        with patch.object(telegram,'Bot',return_value=SimpleNamespace(send_message=send,send_photo=photo)),patch.dict(os.environ,{"TELEGRAM_TOKEN_KLG":"dummy","WEEKLY_PHOTO_COVER_ENABLED":"1"}):
            self.assertEqual(asyncio.run(publisher._send(original,"123",WEEK)),7)
        self.assertEqual(send.await_args.kwargs["text"],original)
        photo.assert_not_awaited()
    def test_publisher_positive_archive_receipt(self):
        import telegram
        send=AsyncMock(return_value=SimpleNamespace(message_id=7))
        photo=AsyncMock(return_value=SimpleNamespace(message_id=8))
        import contextlib, io
        with tempfile.TemporaryDirectory() as d:
            old=Path.cwd()
            try:
                os.chdir(d)
                with patch.object(telegram,'Bot',return_value=SimpleNamespace(send_message=send,send_photo=photo)),patch.dict(os.environ,{"TELEGRAM_TOKEN_KLG":"dummy","WEEKLY_PHOTO_COVER_ENABLED":"1"}),contextlib.redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(asyncio.run(publisher._send(TEXT,"123",WEEK)),7)
                self.assertEqual(send.await_args.kwargs["text"],TEXT)
                self.assertIn("Рина Мороз",photo.await_args.kwargs["caption"])
                self.assertIn("creativecommons.org/licenses/by-sa/4.0",photo.await_args.kwargs["caption"])
                self.assertIn('KLD_WEEKLY_PHOTO_RECEIPT:',log.getvalue())
                self.assertIn('"message_id": 8',log.getvalue())
            finally:
                os.chdir(old)

    def test_daily_route_real_archive_and_missing_photo(self):
        from tools import kld_visual_fixture_image as delivery
        from tools.test_kld_winter_partly_cloudy import FIXTURE
        from tools.test_kld_image_first import _args
        from unittest.mock import Mock
        for message, mode, accepted in [(FIXTURE,"morning",True),
                                         (delivery.FIXTURES["drizzle"],"morning",False),
                                         (delivery.FIXTURES["drizzle"],"evening",False)]:
            with self.subTest(mode=mode, accepted=accepted), tempfile.TemporaryDirectory() as d:
                root=Path(d)
                args=_args(root, post_type=mode)
                args.qualified_photo_only=True
                generator=Mock(side_effect=AssertionError("Provider called"))
                send=Mock(return_value=111)
                record=Mock(return_value={})
                payload=delivery.build_payload(message, "test", post_type=mode)
                result=delivery.execute_image_delivery(
                    args=args,message=message,initial_payload=payload,
                    visibility_context=None,history_path=root/"history.json",
                    generate_image=generator,secondary_generate_image=generator,
                    send_photo=send,record_publication=record)
                generator.assert_not_called()
                if accepted:
                    self.assertTrue(result["telegram_image_sent"], result)
                    self.assertIn("Valentina Dyptan",send.call_args.args[1])
                    self.assertIn("creativecommons.org/licenses/by-sa/4.0",send.call_args.args[1])
                else:
                    self.assertFalse(result["telegram_image_sent"], result)
                    send.assert_not_called()
                    record.assert_not_called()

if __name__=="__main__":unittest.main()
