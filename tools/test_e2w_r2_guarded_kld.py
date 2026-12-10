"""Offline seam tests on exact KLD safety modules and visual payload/cover.
No live transport; historical source and explicitly synthetic mutations only.
"""
from collections import Counter
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tools')]
from format_v2 import (_preserve_kld_morning_warning, _preserve_kld_evening_warning,
                       _KLD_MORNING_STORM_CAUTION, build_format_v2)
from post_safety import sanitize_post_text, split_telegram_text
from tools.e2w_r2_guarded_kld import ARCHIVE_REF, digest, preview_guarded
import tools.e2w_r2_guarded_kld as seam

SOURCE=(ROOT/'tools/fixtures/kld_storm_marine_r2_20261208_source.txt').read_text()
PUBLISHED=(ROOT/'tools/fixtures/kld_storm_marine_r2_20261208_published.txt').read_text()
DAY='2026-12-08'
SYN='SYNTHETIC_GUARD_OUTPUT';ARCH='ARCHIVE_GUARD_REPLAY'
ALERT='⚠️ Штормовое предупреждение: порывы до 25 м/с; дождь до 10 мм/ч; гроза до 80%.'


def guarded(source=SOURCE, raw=PUBLISHED):
    return sanitize_post_text(_preserve_kld_morning_warning(sanitize_post_text(raw).text,source)).text


def synthetic():
    s=SOURCE.replace('порывы — 15','порывы — 25').replace('———\n💱 Курсы',ALERT+'\n\n———\n💱 Курсы',1)
    r=PUBLISHED.replace('порывы до 15 м/с','порывы до 25 м/с').replace('4.8/10','4.0/10')
    return s,guarded(s,r)


def preview(body,source=SOURCE,**kw):
    args=dict(source=source,expected_date=DAY,edition='morning',body_sha256=digest(body),
              source_sha256=digest(source),provenance=ARCH if source==SOURCE else SYN,
              source_ref=ARCHIVE_REF if source==SOURCE else 'fixture:kld-r2-synthetic')
    args.update(kw)
    return preview_guarded(body,**args)


def text_pipeline(source,edition):
    """Existing repo test stubs, real text functions, not a CLI/provider replay."""
    import test_format_v2_evening_kld  # existing dependency stubs, not new mocks
    import safe_test_post as sp
    legacy=sanitize_post_text(source).text
    b=build_format_v2('Калининградская область',edition,legacy)
    b=sp._apply_format_v2_safe_postprocess(b,source,legacy,edition)
    b=sp._finalize_kld_morning_safe_text(sanitize_post_text(b).text,source,legacy,edition)
    if edition=='evening':
        b=_preserve_kld_evening_warning(b,source)
    return sp._kld_apply_hashtag_taxonomy(b,edition)


class GuardedSeam(unittest.TestCase):
    def assert_preview(self,b,p):
        self.assertEqual('PREVIEW_ONLY',p.state,p.reason)
        self.assertFalse(p.production_eligible)
        self.assertEqual(Counter(b.split('\n')),Counter(p.body.split('\n')))
        self.assertEqual(p.lead,p.body.splitlines()[1])
        self.assertEqual(p.body,sanitize_post_text(p.body).text)
        self.assertEqual(p.lead,split_telegram_text(p.body)[0].splitlines()[1])
        self.assertEqual(tuple(range(len(p.body.split('\n')))),p.read60)

    def assert_blocked(self,b,p):
        self.assertEqual('BLOCKED',p.state,p.reason)
        self.assertEqual(b,p.body)
        self.assertFalse(p.production_eligible)

    def test_archive_lower_tier_from_real_guard(self):
        b=guarded();p=preview(b);self.assert_preview(b,p)
        self.assertEqual(_KLD_MORNING_STORM_CAUTION,p.lead)
        self.assertNotIn('Штормовое предупреждение:',p.body)
        self.assertIn('4.8/10',p.body)
        self.assertIn('3140 м',p.body)

    def test_archive_formatter_guard_pipeline(self):
        b=guarded(SOURCE,build_format_v2('Калининградская область','morning',sanitize_post_text(SOURCE).text))
        p=preview(b);self.assert_preview(b,p)
        self.assertEqual(_KLD_MORNING_STORM_CAUTION,p.lead)

    def test_archive_final_text_pipeline(self):
        b=text_pipeline(SOURCE,'morning');p=preview(b)
        self.assert_preview(b,p)
        self.assertEqual(_KLD_MORNING_STORM_CAUTION,p.lead)

    def test_synthetic_evening_marine_stops(self):
        from test_format_v2_evening_kld import STORM_REAL_EVENING
        # Independent synthetic scenario with no astro-background line. The
        # unchanged original fixture is separately checked below as blocked.
        s='\n'.join(l for l in STORM_REAL_EVENING.split('\n') if not l.startswith('⚠️ Общий фон:'))
        b=text_pipeline(s,'evening')
        p=preview(b,s,edition='evening',expected_date='2026-07-03');self.assert_preview(b,p)
        self.assertEqual('⚠️ Штормовое предупреждение: порывы до 19 м/с.',p.lead)
        self.assertIn('SUP: выход не рекомендован',p.body)
        self.assertIn('Сёрф: выход не рекомендован',p.body)
        self.assertIn('н/д — опасные погодные явления',p.body)

    def test_original_evening_with_proven_astro_warning_preserves_section(self):
        from test_format_v2_evening_kld import STORM_REAL_EVENING
        s=STORM_REAL_EVENING;b=text_pipeline(s,'evening')
        p=preview(b,s,edition='evening',expected_date='2026-07-03');self.assert_preview(b,p)
        self.assertIn('⚠️ Общий фон:',p.body)
        self.assertIn('SUP: выход не рекомендован',p.body)
        # Same body but no matching source astro row is still blocked.
        bad='\n'.join(row for row in s.split('\n') if not row.startswith('⚠️ Общий фон:'))
        self.assert_blocked(b,preview(b,bad,edition='evening',expected_date='2026-07-03'))

    def test_synthetic_severe_warning(self):
        s,b=synthetic();p=preview(b,s);self.assert_preview(b,p)
        self.assertEqual(ALERT,p.lead);self.assertIn('VayboMeter: н/д',p.body)
        self.assertNotIn('4.0/10',p.body);self.assertNotIn('для обычных дел нормально',p.body)
        self.assertIn('прогулки и поездки к морю отложить',p.body)

    def test_visibility_without_storm(self):
        s=SOURCE.replace('• шторм •','• без шторма •')
        b=guarded(s,PUBLISHED)
        p=preview(b,s);self.assert_preview(b,p)
        self.assertTrue(p.lead.startswith('🌫 Видимость:'))
        self.assertIn('3140 м',p.lead)

    def test_visibility_not_in_source_not_promoted(self):
        s=SOURCE.replace('• шторм •','• без шторма •')
        s='\n'.join(l for l in s.split('\n') if not l.startswith('🌫 Видимость:'))
        b=guarded(s,PUBLISHED);p=preview(b,s)
        self.assertEqual('NO_QUALIFIED_LEAD',p.state,p.reason);self.assertEqual(b,p.body)

    def test_visibility_explicit_wrong_date_not_promoted(self):
        s=SOURCE.replace('• шторм •','• без шторма •').replace('утром местами снижена','09.12.2026 утром местами снижена')
        r=PUBLISHED.replace('утром местами снижена','09.12.2026 утром местами снижена')
        b=guarded(s,r);p=preview(b,s)
        self.assertEqual('NO_QUALIFIED_LEAD',p.state,p.reason);self.assertEqual(b,p.body)

    def test_duplicate_source_visibility_not_promoted(self):
        s=SOURCE.replace('• шторм •','• без шторма •')
        row=next(l for l in s.splitlines() if l.startswith('🌫 Видимость:'))
        s=s.replace(row,row+'\n'+row.replace('3140','1500'))
        b=guarded(s,PUBLISHED);p=preview(b,s)
        self.assertEqual('NO_QUALIFIED_LEAD',p.state,p.reason);self.assertEqual(b,p.body)

    def test_archive_cannot_take_unproven_visual_snapshot(self):
        b=guarded();self.assert_blocked(b,preview(b,visibility_context={}))

    def test_idempotence(self):
        b=guarded();p=preview(b);self.assert_preview(b,p)
        self.assertEqual('PREVIEW_ONLY',preview(p.body).state)
        self.assertEqual(p.body,preview(p.body).body)

    def test_unsafe_body(self):
        s,b=synthetic();bad=b.replace('VayboMeter: н/д — опасные погодные явления.','VayboMeter: 9.0/10 — отлично.')
        self.assert_blocked(bad,preview(bad,s))

    def test_forged_warning(self):
        b=guarded().replace(_KLD_MORNING_STORM_CAUTION,ALERT)
        self.assert_blocked(b,preview(b))

    def test_ambiguous_warning_blocks(self):
        b=guarded().replace('#Калининград','⚠️ Непроверенное предупреждение.\n#Калининград')
        self.assert_blocked(b,preview(b))

    def test_unpinned_archive(self):
        s=SOURCE.replace('3140','3150');b=guarded(s,PUBLISHED)
        self.assert_blocked(b,preview(b,s,provenance=ARCH,source_ref=ARCHIVE_REF))

    def test_wrong_date(self):
        b=guarded();self.assert_blocked(b,preview(b,expected_date='2026-12-09'))

    def test_source_and_body_digest(self):
        b=guarded();self.assert_blocked(b,preview(b,source_sha256='0'*64))
        self.assert_blocked(b,preview(b,body_sha256='0'*64))

    def test_no_production_mode(self):
        b=guarded();self.assert_blocked(b,preview(b,provenance='PRODUCTION'))

    def test_visual_mismatch_is_noop(self):
        b=guarded()
        with patch.object(seam,'_visual_parity',return_value=False):
            p=preview(b)
        self.assert_blocked(b,p);self.assertIn('visual',p.reason)

    def test_transport_mismatch_is_noop(self):
        b=guarded()
        with patch.object(seam,'split_telegram_text',return_value=['broken']):
            p=preview(b)
        self.assert_blocked(b,p);self.assertIn('Telegram',p.reason)


if __name__=='__main__':
    unittest.main(verbosity=2)
