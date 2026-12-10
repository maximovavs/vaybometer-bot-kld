"""E2W-R2 completion: KLD astro-background scoping, production sanitizer layout
and the OFF-by-default offline hook. Existing fixtures; no network/provider.

"⚠️ Общий фон:" is exempt from the unknown-warning block only when the existing
format_v2 section logic places it inside the astro section of both the source
and the body and the existing astro extractor reads exactly that source row.
It is never moved and never becomes a signal. Every other warning still blocks.
"""
from collections import Counter
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]
from post_safety import sanitize_post_text  # noqa: E402
from tools.e2_weather_event_first_kld import Signal, build_preview, digest  # noqa: E402
import tools.e2w_r2_guarded_kld as seam  # noqa: E402
from test_e2w_r2_guarded_kld import SOURCE, guarded, preview, text_pipeline  # noqa: E402
from test_format_v2_evening_kld import STORM_REAL_EVENING  # noqa: E402

BG = '⚠️ Общий фон: неблагоприятный день.'
EDAY = '2026-07-03'
ASTRO = '🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>'
# Non-secret flags of .github/workflows/daily_post_klg.yml (read-only copy).
PROD = {name: '1' for name in (
    'FORMAT_V2', 'FORMAT_V2_MORNING_SPACING', 'MORNING_FEELS_LIKE', 'MORNING_BEST_WINDOW',
    'MORNING_SMART_PLAN', 'MORNING_VAYBOMETER_SCORE', 'EVENING_VAYBOMETER_SCORE', 'FORMAT_V2_POLISH',
    'FORMAT_V2_SCORE_CONCLUSION', 'FORMAT_V2_SENSOR_LINE', 'FORMAT_V2_REASON_CONCLUSION',
    'FORMAT_V2_MAIN_NUANCE', 'FORMAT_V2_ASTRO_CLEANUP', 'FORMAT_V2_CONFIDENCE_POLISH')}


def evening(source=STORM_REAL_EVENING):
    return text_pipeline(source, 'evening')


def epreview(body, source=STORM_REAL_EVENING, **kw):
    return preview(body, source, edition='evening', expected_date=EDAY, **kw)


def astro_block(text):
    rows = text.split('\n')
    start = rows.index(ASTRO)
    end = next(i for i in range(start, len(rows)) if not rows[i].strip())
    return rows[start:end]


class AstroBackground(unittest.TestCase):
    def test_proven_astro_background_no_longer_blocks(self):
        b = evening(); p = epreview(b)
        self.assertEqual('PREVIEW_ONLY', p.state, p.reason)
        self.assertFalse(p.production_eligible)
        self.assertEqual('⚠️ Штормовое предупреждение: порывы до 19 м/с.', p.lead)
        self.assertEqual(Counter(b.split('\n')), Counter(p.body.split('\n')))
        self.assertIn(BG, astro_block(p.body))                     # stays in its section
        self.assertEqual(astro_block(b), astro_block(p.body))      # section untouched
        self.assertIn('SUP: выход не рекомендован', p.body)
        self.assertIn('Сёрф: выход не рекомендован', p.body)

    def test_background_moved_out_of_astro_section_blocks(self):
        b = evening(); rows = b.split('\n'); rows.remove(BG)
        rows.insert(rows.index('🌊 <b>Морские города</b>'), BG)
        bad = '\n'.join(rows)
        p = epreview(bad)
        self.assertEqual('BLOCKED', p.state); self.assertEqual(bad, p.body)

    def test_background_in_body_weather_section_blocks(self):
        # After the first section header (core bound passes) but in the factual
        # inland-weather section of the body: only the body proof rejects it.
        b = evening(); rows = b.split('\n'); rows.remove(BG)
        rows.insert(rows.index('🌡 <b>Внутри области</b>') + 1, BG)
        bad = '\n'.join(rows)
        p = epreview(bad)
        self.assertEqual('BLOCKED', p.state); self.assertEqual(frozenset(), seam._astro_background_proof(bad, STORM_REAL_EVENING))

    def test_source_row_not_read_by_astro_extractor_blocks(self):
        # Excluded from the weather projection (Sun/Moon header) but not the row
        # the existing astro extractor reads from the "Астрособытия" section.
        rows = [x for x in STORM_REAL_EVENING.split('\n') if x != BG]
        at = rows.index('🌇 Закат завтра: 21:33')
        rows[at:at] = ['🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>', BG]
        s = '\n'.join(rows)
        self.assertEqual(frozenset(), seam._astro_background_proof(evening(), s))
        self.assertEqual('BLOCKED', epreview(evening(), s).state)

    def test_source_row_after_section_end_blocks(self):
        # The astro extractor keeps reading past "🌍", the weather projection
        # closes the astro section there: the scope is ambiguous, so no exemption.
        s = STORM_REAL_EVENING.replace(BG, '🌍 Сейсмика: спокойно.\n' + BG)
        self.assertEqual(frozenset(), seam._astro_background_proof(evening(), s))
        self.assertEqual('BLOCKED', epreview(evening(), s).state)

    def test_core_exempts_only_background_rows_after_first_header(self):
        b = evening(); rows = b.split('\n')
        alert = '⚠️ Штормовое предупреждение: порывы до 19 м/с.'
        sig = (Signal('hazard', alert, 'Калининград', '03.07.2026', 'fixture:kld-test'),)
        other = rows[:]; other.insert(other.index(BG) + 1, '⚠️ Шторм ночью у берега.')
        body = '\n'.join(other)
        p = build_preview(body, expected_date=EDAY, edition='evening', expected_body_sha256=digest(body),
                          provenance='SYNTHETIC_GUARD_OUTPUT', signals=sig,
                          astro_scoped=frozenset({other.index(BG), other.index('⚠️ Шторм ночью у берега.')}))
        self.assertEqual('BLOCKED', p.state); self.assertIn('astro scope', p.reason)
        early = [x for x in rows if x != BG]; early.insert(3, BG)
        body = '\n'.join(early)
        p = build_preview(body, expected_date=EDAY, edition='evening', expected_body_sha256=digest(body),
                          provenance='SYNTHETIC_GUARD_OUTPUT', signals=sig, astro_scoped=frozenset({3}))
        self.assertEqual('BLOCKED', p.state); self.assertIn('astro scope', p.reason)

    def test_unsanitized_content_blocks_before_guard(self):
        b = guarded(); bad = b.replace('\n#Калининград', '\n———\n———\n#Калининград')
        p = preview(bad)
        self.assertEqual('BLOCKED', p.state); self.assertIn('sanitized', p.reason)

    def test_background_absent_from_source_blocks(self):
        b = evening()
        s = '\n'.join(x for x in STORM_REAL_EVENING.split('\n') if x != BG)
        p = epreview(b, s)
        self.assertEqual('BLOCKED', p.state); self.assertEqual(b, p.body)

    def test_source_row_outside_astro_section_blocks(self):
        b = evening()
        rows = [x for x in STORM_REAL_EVENING.split('\n') if x != BG]
        rows.insert(rows.index('🌊 <b>Морские города</b>'), BG)
        p = epreview(b, '\n'.join(rows))
        self.assertEqual('BLOCKED', p.state)

    def test_changed_background_text_blocks(self):
        b = evening().replace(BG, '⚠️ Общий фон: неблагоприятный день, шторм.')
        p = epreview(b)
        self.assertEqual('BLOCKED', p.state); self.assertIn('unreviewed warning', p.reason)

    def test_other_warning_inside_astro_section_still_blocks(self):
        # The formatter does not copy arbitrary astro rows, so the unknown row is
        # placed in both the source astro section and the body astro section.
        extra = '⚠️ Шторм ночью у берега.'
        s = STORM_REAL_EVENING.replace(BG, BG + '\n' + extra)
        b = evening().replace(BG, BG + '\n' + extra)
        self.assertIn(extra, astro_block(b))
        self.assertEqual(frozenset({b.split('\n').index(BG)}), seam._astro_background_proof(b, s))
        p = epreview(b, s)
        self.assertEqual('BLOCKED', p.state); self.assertIn('unreviewed warning', p.reason)

    def test_duplicate_background_blocks(self):
        b = evening().replace(BG, BG + '\n' + BG)
        self.assertEqual('BLOCKED', epreview(b).state)

    def test_core_rejects_unproven_scope(self):
        b = evening(); rows = b.split('\n')
        alert = '⚠️ Штормовое предупреждение: порывы до 19 м/с.'
        sig = (Signal('hazard', alert, 'Калининград', '03.07.2026', 'fixture:kld-test'),)
        bg = rows.index(BG)
        ok = build_preview(b, expected_date=EDAY, edition='evening', expected_body_sha256=digest(b),
                           provenance='SYNTHETIC_GUARD_OUTPUT', signals=sig, astro_scoped=frozenset({bg}))
        self.assertEqual('PREVIEW_ONLY', ok.state, ok.reason)
        for bad in (frozenset({rows.index(alert)}), frozenset({1}), {bg}, frozenset({len(rows) + 3})):
            p = build_preview(b, expected_date=EDAY, edition='evening', expected_body_sha256=digest(b),
                              provenance='SYNTHETIC_GUARD_OUTPUT', signals=sig, astro_scoped=bad)
            self.assertEqual('BLOCKED', p.state, bad)
        p = build_preview(b, expected_date=EDAY, edition='evening', expected_body_sha256=digest(b),
                          provenance='SYNTHETIC_GUARD_OUTPUT', signals=sig)
        self.assertEqual('BLOCKED', p.state)   # default: no exemption, R1 behaviour

    def test_proof_uses_existing_section_logic(self):
        b = evening()
        self.assertEqual(frozenset({b.split('\n').index(BG)}), seam._astro_background_proof(b, STORM_REAL_EVENING))
        self.assertEqual(frozenset(), seam._astro_background_proof(b, SOURCE))


class ProductionLayout(unittest.TestCase):
    def test_archive_lower_tier_under_production_sanitizer(self):
        with patch.dict(os.environ, {**PROD, 'POST_MODE': 'morning'}):
            b = guarded(); p = preview(b)
            content = [x for x in sanitize_post_text(p.body).text.split('\n') if x.strip()]
        self.assertEqual('PREVIEW_ONLY', p.state, p.reason)
        rows = p.body.split('\n')
        self.assertEqual(p.lead, rows[1])
        self.assertTrue(rows[2].startswith('✨ VayboMeter'), rows[2])
        with patch.dict(os.environ, {**PROD, 'POST_MODE': 'morning'}):
            self.assertEqual([x for x in seam._promote_vaybometer_after_title(p.body).split('\n') if x.strip()], content)

    def test_without_format_v2_r1_layout_unchanged(self):
        b = guarded(); p = preview(b)
        self.assertEqual('PREVIEW_ONLY', p.state)
        self.assertEqual(p.lead, p.body.split('\n')[1])


class OfflineHook(unittest.TestCase):
    def call(self, env, send=False, v2=True):
        import safe_test_post as sp
        b = guarded()
        with patch.dict(os.environ, env):
            # Model the local fixture-only path inside an isolated unit test.
            # The strict suite separately asserts actual Actions/schedule refusal.
            os.environ.pop("GITHUB_ACTIONS", None)
            os.environ.pop("GITHUB_EVENT_NAME", None)
            for key in ('KLD_E2W_PREVIEW_OFFLINE', 'KLD_E2W_PREVIEW_DIR', 'KLD_E2W_PREVIEW_FIXTURE_REF'):
                if key not in env:
                    os.environ.pop(key, None)
            return sp._kld_e2w_preview_offline(b, SOURCE, 'morning', '2026-12-08', send=send, use_format_v2=v2), b

    def test_off_by_default_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(self.call({'KLD_E2W_PREVIEW_DIR': tmp, 'KLD_E2W_PREVIEW_FIXTURE_REF': 'fixture:x'})[0])
            on = {'KLD_E2W_PREVIEW_OFFLINE': '1', 'KLD_E2W_PREVIEW_DIR': tmp, 'KLD_E2W_PREVIEW_FIXTURE_REF': 'fixture:x'}
            self.assertIsNone(self.call(on, send=True)[0])
            self.assertIsNone(self.call(on, v2=False)[0])
            self.assertIsNone(self.call({**on, 'KLD_E2W_PREVIEW_FIXTURE_REF': 'live:prod'})[0])
            self.assertEqual([], os.listdir(tmp))

    def test_writes_preview_artifacts_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            on = {'KLD_E2W_PREVIEW_OFFLINE': '1', 'KLD_E2W_PREVIEW_DIR': tmp,
                  'KLD_E2W_PREVIEW_FIXTURE_REF': 'fixture:kld-hook'}
            p, b = self.call(on)
            self.assertEqual('PREVIEW_ONLY', p.state, p.reason)
            self.assertFalse(p.production_eligible)
            self.assertEqual(b, Path(tmp, 'before.txt').read_text())
            self.assertEqual({'before.txt', 'after.txt', 'source.txt', 'preview.json'}, set(os.listdir(tmp)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
