"""Strict KLD R2C pure checks; no invented Kp capture or runtime stubs."""
import ast, os, tempfile, unittest
from pathlib import Path
from collections import Counter
from unittest.mock import patch
from test_e2w_r2_guarded_kld import SOURCE, guarded, preview, synthetic
from tools.e2w_r2_guarded_kld import _astro_background_proof
from tools.e2_weather_event_first_kld import Signal, build_preview, digest
from post_safety import sanitize_post_text
FLAGS={'FORMAT_V2':'1','FORMAT_V2_MORNING_SPACING':'1','POST_MODE':'morning'}
BG='⚠️ Общий фон: неблагоприятный день.'
GEO='🛰 Пик Kp за 24 ч: 6.00 (G2) • 07.12 18:00–07.12 21:00 UTC • полнота COMPLETE (8/8).'

class Strict(unittest.TestCase):
    def test_numeric_score_not_pinned(self):
        with patch.dict(os.environ,FLAGS):
            b=guarded();p=preview(b)
            self.assertEqual('PREVIEW_ONLY',p.state,p.reason);self.assertEqual(p.lead,p.body.splitlines()[1])
            self.assertTrue(p.body.splitlines()[2].startswith('✨ VayboMeter'))
            self.assertEqual(Counter(b.split('\n')),Counter(p.body.split('\n')))

    def test_reviewed_peak_consistency_and_time(self):
        title='<b>🌅 Калининград сегодня (08.12.2026)</b>'
        for row,anchor,valid in [(GEO,'07.12 18:00–07.12 21:00 UTC',True), (GEO.replace('G2','G4'),'07.12 18:00–07.12 21:00 UTC',False),(GEO.replace('COMPLETE (8/8)','PARTIAL (7/8)'),'07.12 18:00–07.12 21:00 UTC',False),(GEO.replace('07.12','01.12'),'01.12 18:00–01.12 21:00 UTC',False),(GEO.replace('21:00','22:00'),'07.12 18:00–07.12 22:00 UTC',False)]:
            b='\n'.join([title,'✨ VayboMeter: н/д.',row,'#Калининград'])
            p=build_preview(b,expected_date='2026-12-08',edition='morning',expected_body_sha256=digest(b),provenance='SYNTHETIC_GUARD_OUTPUT',signals=(Signal('geomag',row,'Калининград',anchor,'fixture:reviewed-synthetic'),))
            self.assertEqual('PREVIEW_ONLY' if valid else 'BLOCKED',p.state,p.reason)

    def test_unreviewed_peak_cannot_override_weather(self):
        with patch.dict(os.environ,FLAGS):
            s,b=synthetic();s=s.replace('#Калининград',GEO+'\n#Калининград',1);b=sanitize_post_text(b.replace('#Калининград',GEO+'\n#Калининград',1)).text
            p=preview(b,source=s);self.assertEqual('PREVIEW_ONLY',p.state,p.reason);self.assertTrue(p.lead.startswith('⚠️ Штормовое предупреждение:'));self.assertEqual(1,p.body.count(GEO))

    def test_adverse_air_without_observation_binding_is_not_promoted(self):
        # Synthetic adverse variant of the existing archived air row. KLD's
        # rendered AQI has no observation timestamp; copying it into both texts
        # does not authenticate a fresh local measurement.
        from test_e2w_r2_guarded_kld import PUBLISHED
        def variant(text):
            return '\n'.join(x.replace('🟢 низкий (AQI 29)','🔴 высокий (AQI 110)')
                              for x in text.splitlines() if not x.startswith('🌫 Видимость:'))
        with patch.dict(os.environ,FLAGS):
            src=variant(SOURCE).replace('• шторм •','• без шторма •')
            body=guarded(src,variant(PUBLISHED));p=preview(body,src)
            self.assertEqual('NO_QUALIFIED_LEAD',p.state,p.reason)
            self.assertEqual(body,p.body)
            self.assertIn('AQI 110',p.body)

    def test_astro_scope_requires_exact_section(self):
        b='🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>\n'+BG+'\n\n#Калининград'
        s='📻 <b>Астрособытия</b>\n'+BG+'\n———\n#Калининград'
        self.assertEqual(frozenset({1}),_astro_background_proof(b,s))
        self.assertEqual(frozenset(),_astro_background_proof(b.replace(BG,BG+'\n'+BG),s))
        self.assertEqual(frozenset(),_astro_background_proof(b,s.replace('Астрособытия','Погода')))
        self.assertEqual(frozenset(),_astro_background_proof(b.replace('Солнце, Луна и ритм завтрашнего дня','Внутри области'),s))

    def test_offline_hook_refuses_actions_even_without_send(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'safe_test_post.py').read_text());n={'os':os};exec(compile(ast.Module(body=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in {'_env_on','_kld_e2w_preview_offline'}],type_ignores=[]),'safe_test_post.py','exec'),n)
        with tempfile.TemporaryDirectory() as tmp:
            on={'KLD_E2W_PREVIEW_OFFLINE':'1','KLD_E2W_PREVIEW_FIXTURE_REF':'fixture:test','KLD_E2W_PREVIEW_DIR':tmp}
            for extra in ({'GITHUB_ACTIONS':'true'},{'GITHUB_EVENT_NAME':'schedule'}):
                with patch.dict(os.environ,{**on,**extra},clear=True):
                    self.assertIsNone(n['_kld_e2w_preview_offline']('body','source','morning','2026-12-08',send=False,use_format_v2=True))
                self.assertEqual([],list(Path(tmp).iterdir()))


class VerifiedNoaaFixture(unittest.TestCase):
    """Existing R3 synthetic NOAA rows, real envelope verifier, no transport I/O."""
    def setUp(self):
        from test_geomagnetic_noaa_evidence import rows, AT
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.at = AT; self.day = AT.date().isoformat()
        self.raw_rows = rows([1.0, 2.0, 5.99, 6.67, 2, 1, 2, 0.33])
        self.write_capture(self.raw_rows)

    def write_capture(self, raw_rows, name='complete'):
        import json, hashlib, datetime as dt, logging
        from geomagnetic_noaa_transport import NOAAResponse, NOAA_OBSERVED_3H_URL
        from test_geomagnetic_noaa_evidence import SHA
        from tools.e2w_r2_guarded_kld import NoaaFixtureBinding
        raw = json.dumps(raw_rows, separators=(',', ':')).encode()
        # Execute the existing source function with its real parser/evidence
        # writer and an explicit R3 fixture transport/clock. AST extraction
        # avoids unrelated publisher imports, not a substitute dependency.
        tree=ast.parse((Path(__file__).resolve().parents[1]/'post_common.py').read_text())
        funcs=[node for node in tree.body if isinstance(node,ast.FunctionDef)
               and node.name=='_kld_geomag_24h_peak_line']
        self.assertEqual(1,len(funcs));ns={'dt':dt,'logging':logging}
        exec(compile(ast.Module(body=funcs,type_ignores=[]),'post_common.py','exec'),ns)
        folder=Path(self.tmp.name)/name;calls=[]
        def fixture_transport(url,**kwargs):
            calls.append(url);self.assertEqual(NOAA_OBSERVED_3H_URL,url)
            return NOAAResponse(200,url,raw)
        fixture_env={'KLD_NOAA_EVIDENCE_DIR':str(folder),'KLD_GEOMAG_24H_PEAK_ENABLED':'1',
                     'GITHUB_RUN_ID':'39232459035','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':SHA}
        with patch.dict(os.environ,fixture_env):
            row=ns['_kld_geomag_24h_peak_line'](clock=lambda:self.at,transport=fixture_transport)
        self.assertEqual([NOAA_OBSERVED_3H_URL],calls)
        files=list(folder.glob('kld-noaa-observed3h-*.json'));self.assertEqual(1,len(files))
        path=files[0]
        binding=NoaaFixtureBinding(path, hashlib.sha256(path.read_bytes()).hexdigest(), self.at)
        self.binding=binding;self.row=row
        from test_e2w_r2_guarded_kld import PUBLISHED
        def replace_rows(text):
            lines = [row if x.startswith('🛰 Пик Kp за 24 ч:') else x for x in text.splitlines() if not x.startswith('🌫 Видимость:')]
            return '\n'.join(lines).replace('08.12.2026',self.at.strftime('%d.%m.%Y')).replace('• шторм •','• без шторма •')
        self.source=replace_rows(SOURCE);self.body=guarded(self.source,replace_rows(PUBLISHED))

    def qualify(self, binding=None, source=None, body=None):
        from tools.e2w_r2_guarded_kld import _qualified_noaa_fixture_peak
        from datetime import date
        return _qualified_noaa_fixture_peak(body or self.body, source or self.source,'morning',date.fromisoformat(self.day),'SYNTHETIC_GUARD_OUTPUT','fixture:noaa-r3',binding)

    def test_pinned_complete_peak_promoted_by_existing_guarded_seam(self):
        with patch.dict(os.environ,FLAGS):
            b=sanitize_post_text(self.body).text
            self.assertEqual(self.row,self.qualify(self.binding,body=b)[0].text)
            p=preview(b,self.source,expected_date=self.day,noaa_fixture=self.binding)
            self.assertEqual('PREVIEW_ONLY',p.state,p.reason)
            self.assertEqual(self.row,p.lead);self.assertEqual(self.row,p.body.splitlines()[1])
            self.assertFalse(p.production_eligible);self.assertEqual(Counter(b.split('\n')),Counter(p.body.split('\n')))
            self.assertIn('🧲 Космопогода: спокойно, Kp 1.7.',p.body)

    def test_oldest_completed_slot_is_included_by_existing_24h_contract(self):
        rows=[dict(x) for x in self.raw_rows];rows[0]['Kp']=8.0
        self.write_capture(rows,'oldest-slot')
        signals=self.qualify(self.binding)
        self.assertEqual(1,len(signals));self.assertIn('(G4)',signals[0].text)

    def test_verified_peak_does_not_displace_a_weather_warning(self):
        from test_e2w_r2_guarded_kld import ALERT
        with patch.dict(os.environ,FLAGS):
            src=self.source.replace('———\n💱 Курсы',ALERT+'\n\n———\n💱 Курсы',1)
            b=guarded(src,self.body)
            p=preview(b,src,expected_date=self.day,noaa_fixture=self.binding)
            self.assertEqual('PREVIEW_ONLY',p.state,p.reason)
            self.assertEqual(ALERT,p.lead)
            self.assertEqual(1,p.body.count(self.row))

    def test_no_pin_wrong_digest_and_wrong_clock_are_not_promoted(self):
        from dataclasses import replace
        from datetime import timedelta
        self.assertEqual([],self.qualify())
        self.assertEqual([],self.qualify(replace(self.binding,sha256='0'*64)))
        self.assertEqual([],self.qualify(replace(self.binding,as_of_utc=self.at+timedelta(minutes=1))))

    def test_source_mismatch_duplicate_and_body_mismatch_are_not_promoted(self):
        self.assertEqual([],self.qualify(self.binding,source=self.source.replace(self.row,self.row.replace('G2','G4'))))
        self.assertEqual([],self.qualify(self.binding,source=self.source.replace(self.row,self.row+'\n'+self.row)))
        self.assertEqual([],self.qualify(self.binding,body=self.body.replace(self.row,self.row.replace('G2','G4'))))

    def test_partial_or_tampered_capture_is_not_promoted(self):
        from dataclasses import replace
        import json, hashlib
        partial=self.raw_rows[:];del partial[0];self.write_capture(partial,'partial')
        self.assertEqual([],self.qualify(self.binding))
        self.write_capture(self.raw_rows,'tampered')
        data=json.loads(self.binding.path.read_bytes());data['calculation']['peak_g_level']='G5'
        fake=Path(self.tmp.name)/'tampered.json';fake.write_text(json.dumps(data))
        self.assertEqual([],self.qualify(replace(self.binding,path=fake,sha256=hashlib.sha256(fake.read_bytes()).hexdigest())))

    def test_morning_fixture_never_qualifies_evening_or_archive(self):
        from datetime import date
        from tools.e2w_r2_guarded_kld import _qualified_noaa_fixture_peak
        d=date.fromisoformat(self.day)
        for mode,provenance in [('evening','SYNTHETIC_GUARD_OUTPUT'),('morning','ARCHIVE_GUARD_REPLAY')]:
            self.assertEqual([],_qualified_noaa_fixture_peak(self.body,self.source,mode,d,provenance,'fixture:noaa-r3',self.binding))



if __name__ == "__main__":
    unittest.main(verbosity=2)
