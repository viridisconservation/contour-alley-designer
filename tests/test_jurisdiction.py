"""Jurisdiction: invariants JU1 to JU5."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_site_builder as tb
from contour import jurisdiction as ju
from contour import site_builder as sb

PLACE = {'country': 'US', 'state': {'name': 'Teststate', 'geoid': '99'}, 'county': {'name': 'Test County', 'geoid': '99001'},
         'locality': {'name': 'Testville town', 'geoid': '9900112345'}}
ENTRY = {'scope': '99', 'topic': 'species', 'statement': 'The state lists plants that may not be sold or planted; check the current list.',
         'citation': {'title': 'Teststate noxious plant rule', 'url': 'https://example.org/rule'}, 'checked': '2026-12-05', 'reviewed_by': 'A. Reviewer'}


def register(entries):
    td = tempfile.mkdtemp()
    path = Path(td) / 'register.json'
    path.write_text(json.dumps({'schema': ju.REGISTER_SCHEMA, 'entries': entries}))
    return path


class Jurisdiction(unittest.TestCase):
    def test_JU1_every_build_names_its_jurisdiction_or_fails(self):
        out = sb.build(tb.OUTLINE, fetch=tb.Fake(), **tb.ARGS)
        self.assertEqual({k: out['private']['jurisdiction'][k] for k in PLACE}, PLACE)
        self.assertTrue(out['private']['jurisdiction']['source'])
        for edit in (lambda g: {}, lambda g: dict(g, Counties=[]), lambda g: dict(g, States=[{'NAME': 'x'}])):
            with self.assertRaises(sb.SiteBuildError) as cm:
                sb.build(tb.OUTLINE, fetch=tb.Fake(geographies=edit), **tb.ARGS)
            self.assertEqual(cm.exception.source, 'jurisdiction')
        no_town = sb.build(tb.OUTLINE, fetch=tb.Fake(geographies=lambda g: {k: v for k, v in g.items() if k != 'County Subdivisions'}), **tb.ARGS)
        self.assertIsNone(no_town['private']['jurisdiction']['locality'])
        with self.assertRaises(ValueError):
            ju.notice({'country': 'US', 'state': {'name': 'Teststate', 'geoid': '99'}})

    def test_JU2_jurisdiction_is_private_only(self):
        out = sb.build(tb.OUTLINE, fetch=tb.Fake(), **tb.ARGS)
        for part in ('bundle', 'summary'):
            text = json.dumps(out[part])
            for name in ('Teststate', 'Test County', 'Testville', '99001'):
                self.assertNotIn(name, text, part)

    def test_JU3_an_unsourced_or_unreviewed_rule_is_refused(self):
        self.assertEqual(ju.load_register(register([ENTRY])), [ENTRY])
        self.assertEqual(ju.load_register(), [])                                   # the shipped register holds no unreviewed rule
        bad = [{k: v for k, v in ENTRY.items() if k != 'reviewed_by'}, dict(ENTRY, reviewed_by=' '), dict(ENTRY, citation={'title': 'x'}),
               dict(ENTRY, citation={'title': 'x', 'url': 'http://example.org'}), dict(ENTRY, checked='last week'), dict(ENTRY, scope='Vermont'),
               dict(ENTRY, topic='vibes'), dict(ENTRY, statement='short'), dict(ENTRY, extra=1),
               dict(ENTRY, statement='A hedge on the boundary is permitted in every town of this state.')]
        for e in bad:
            with self.assertRaises(ValueError, msg=str(e)[:80]):
                ju.load_register(register([e]))
        with self.assertRaises(ValueError):
            ju.load_register(register('nope'))

    def test_JU4_no_rules_on_file_is_said_in_words(self):
        n = ju.notice(PLACE, entries=[])
        self.assertEqual((n['status'], n['rules'], n['legal_advice']), ('no_local_rules_on_file', [], False))
        self.assertEqual(n['place'], 'Testville town, Test County, Teststate')
        self.assertIn('No reviewed local rules are on file for Testville town, Test County, Teststate.', n['notices'][1])
        self.assertIn('Nothing about this plan has been checked', n['notices'][1])
        national_only = ju.notice(PLACE, entries=[dict(ENTRY, scope='US')])
        self.assertEqual((national_only['status'], len(national_only['rules'])), ('no_local_rules_on_file', 1))

    def test_JU4_rules_match_by_state_county_and_town(self):
        entries = [ENTRY, dict(ENTRY, scope='99001'), dict(ENTRY, scope='9900112345'), dict(ENTRY, scope='98'), dict(ENTRY, scope='99002'), dict(ENTRY, scope='US')]
        n = ju.notice(PLACE, entries=entries)
        self.assertEqual((n['status'], [e['scope'] for e in n['rules']]), ('rules_on_file', ['99', '99001', '9900112345', 'US']))
        self.assertIn('3 reviewed rule(s) are on file', n['notices'][1])
        for e in n['rules']:
            self.assertTrue(e['citation']['url'].startswith('https://') and e['reviewed_by'] and e['checked'])

    def test_JU5_a_notice_never_says_a_plan_is_lawful(self):
        for n in (ju.notice(PLACE, entries=[]), ju.notice(PLACE, entries=[ENTRY])):
            text = ' '.join(n['notices'])
            self.assertIn('not legal advice', text)
            self.assertIn('does not say that this plan is allowed', text)
            self.assertIsNone(ju.FORBIDDEN.search(text))
            self.assertIn('attorney licensed in this state', text)


if __name__ == '__main__':
    unittest.main()
