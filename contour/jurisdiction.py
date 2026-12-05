"""Jurisdiction: which state, county and town a plan sits in, and what local rules are on file for it.

A plan for land has to be read against the law where the land is. This module does two honest things
and no more: it says which jurisdiction a field is in, and it reports the rules a reviewed register
holds for that jurisdiction. Where the register holds none, it says so. It never says a plan is lawful.

    from contour.jurisdiction import notice
    notice(private['jurisdiction'])          # private comes from contour.site_builder.build

Invariants:

JU1  Every site build names its jurisdiction (state, county and, where there is one, the town) or fails.
JU2  A jurisdiction is a coarse position. It is returned only in the site builder's ``private`` part and
     never enters a site bundle, a preview or a Land Package.
JU3  A register entry carries its scope, topic, statement, citation (title and URL), the date it was
     checked and who reviewed it. An entry missing any of these is refused: no unsourced rule.
JU4  With no entry for a jurisdiction the notice says so in words. It is never silent.
JU5  A notice never says a plan is legal, compliant, permitted or approved, and always says it is not
     legal advice.
"""
import json
import re
from pathlib import Path

REGISTER_SCHEMA = 'ContourJurisdictionRegister-1'
NOTICE_SCHEMA = 'ContourJurisdictionNotice-1'
TOPICS = ('planting', 'water_and_wetlands', 'species', 'boundaries_and_setbacks', 'tax_programs', 'easements_and_deeds', 'harvest', 'other')
ENTRY_KEYS = {'scope', 'topic', 'statement', 'citation', 'checked', 'reviewed_by'}
ALWAYS = (
    'Local, state and federal rules can limit where and what you plant. Check with your town office and your state '
    'agriculture or natural resources agency before you plant.',
    'A conservation easement or a restriction on a deed is a legal document. Use an attorney licensed in this state '
    'and a land trust that works here.',
    'This is not legal advice, and it does not say that this plan is allowed.',
)
FORBIDDEN = re.compile(r'\b(is|are|fully)\s+(legal|lawful|compliant|permitted|approved)\b', re.I)      # JU5


def default_register():
    here = Path(__file__).resolve().parent
    for p in (here.parent / 'fixtures' / 'jurisdictions' / 'register.json', here / '_bundled' / 'fixtures' / 'jurisdictions' / 'register.json'):
        if p.is_file():
            return p
    raise FileNotFoundError('the jurisdiction register is not shipped with this install')


def load_register(path=None):
    """The register's entries, each checked (JU3)."""
    data = json.loads(Path(path or default_register()).read_text())
    if not isinstance(data, dict) or data.get('schema') != REGISTER_SCHEMA or not isinstance(data.get('entries'), list):
        raise ValueError(f'jurisdiction register must be {REGISTER_SCHEMA} with an entries list (JU3)')
    for i, e in enumerate(data['entries']):
        where = f'register entry {i}'
        if not isinstance(e, dict) or set(e) != ENTRY_KEYS:
            raise ValueError(f'{where} must have exactly {sorted(ENTRY_KEYS)} (JU3)')
        if not (e['scope'] == 'US' or re.fullmatch(r'\d{2}(\d{3}(\d{5})?)?', str(e['scope']))):
            raise ValueError(f'{where}: scope must be "US" or a state, county or county-subdivision GEOID (JU3)')
        if e['topic'] not in TOPICS:
            raise ValueError(f'{where}: topic must be one of {", ".join(TOPICS)} (JU3)')
        if not isinstance(e['statement'], str) or not 20 <= len(e['statement']) <= 600 or FORBIDDEN.search(e['statement']):
            raise ValueError(f'{where}: statement must be 20 to 600 characters and must not say a plan is legal or approved (JU3, JU5)')
        c = e['citation']
        if not isinstance(c, dict) or not isinstance(c.get('title'), str) or not c['title'].strip() or not str(c.get('url', '')).startswith('https://'):
            raise ValueError(f'{where}: citation needs a title and an https URL (JU3)')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(e['checked'])):
            raise ValueError(f'{where}: checked must be a date, YYYY-MM-DD (JU3)')
        if not isinstance(e['reviewed_by'], str) or not e['reviewed_by'].strip():
            raise ValueError(f'{where}: reviewed_by must name the person who reviewed it (JU3)')
    return data['entries']


def check_jurisdiction(j):
    """A jurisdiction as the site builder returns it (JU1)."""
    ok = isinstance(j, dict) and j.get('country') == 'US' and all(
        isinstance(j.get(k), dict) and isinstance(j[k].get('name'), str) and j[k]['name'] and re.fullmatch(r'\d+', str(j[k].get('geoid', '')))
        for k in ('state', 'county'))
    if not ok or (j.get('locality') is not None and not (isinstance(j['locality'], dict) and j['locality'].get('name') and re.fullmatch(r'\d+', str(j['locality'].get('geoid', ''))))):
        raise ValueError('a jurisdiction names a United States state and county, and a town where there is one (JU1)')
    return j


def notice(jurisdiction, entries=None):
    """What is on file for a jurisdiction, in words a person can act on (JU4, JU5)."""
    j = check_jurisdiction(jurisdiction)
    entries = load_register() if entries is None else entries
    ids = [str(j[k]['geoid']) for k in ('state', 'county', 'locality') if j.get(k)]
    rules = [e for e in entries if e['scope'] == 'US' or str(e['scope']) in ids]
    place = ', '.join(j[k]['name'] for k in ('locality', 'county', 'state') if j.get(k))
    local = [e for e in rules if e['scope'] != 'US']
    lines = [f'This plan is for land in {place}.']
    lines.append(f'{len(local)} reviewed rule(s) are on file for this place; read each at its source.' if local else
                 f'No reviewed local rules are on file for {place}. Nothing about this plan has been checked against its town, county or state rules.')   # JU4
    return {'schema': NOTICE_SCHEMA, 'place': place, 'status': 'rules_on_file' if local else 'no_local_rules_on_file',
            'rules': [dict(e) for e in rules], 'notices': lines + list(ALWAYS), 'legal_advice': False}
