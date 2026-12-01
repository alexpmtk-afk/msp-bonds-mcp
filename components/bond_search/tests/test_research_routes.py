import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from msp_bonds_bond_search.research_routes import _FIELDS, build_research_routes, validate_reported_route, review_routed_progress
from msp_bonds_bond_search.routes import EVIDENCE_ROUTES


def fixture():
    # Synthetic registry and plan. No market requests or personal data.
    names = sorted({n for items in EVIDENCE_ROUTES.values() for n in items} | {'context-only'})
    def resource(n):
        return SimpleNamespace(name=n, url='https://example.invalid/', purpose='synthetic',
                               procedure='synthetic procedure', status='synthetic')
    snapshot = SimpleNamespace(resources=[resource(n) for n in names], fingerprint='fixture-v1',
                               assert_fresh=lambda: None)
    checks = [{'code': code, 'planned_source': EVIDENCE_ROUTES[fields[0]][0] if fields else 'context-only'}
              for code, (_, fields) in _FIELDS.items()]
    plan = {'methodology': {'fingerprint': snapshot.fingerprint}, 'checks': checks,
            'source_ledger': [{'source': n} for n in names]}
    return snapshot, plan


class ResearchRoutesTests(unittest.TestCase):
    def test_full_route_coverage_is_not_verification(self):
        s, p = fixture()
        r = build_research_routes(s, p)
        self.assertEqual(len(r['routes']), 27)
        self.assertTrue(all(x['status'] == 'ROUTE_ONLY_NOT_VERIFIED' for x in r['routes']))
        self.assertTrue(all(x['providers'][0]['role'] == 'PRIMARY' for x in r['routes']))
        self.assertTrue(all(y['status'] == 'NOT_QUERIED' for x in r['routes'] for y in x['providers']))

    def test_alternative_source_metadata_from_registry(self):
        s, p = fixture()
        r = build_research_routes(s, p)
        check = next(x for x in r['routes'] if x['code'] == 'issue_rating')
        self.assertEqual(len(check['providers']), 5)
        self.assertEqual(check['providers'][1]['registry_url'], 'https://example.invalid/')
        self.assertEqual(check['providers'][1]['role'], 'ALTERNATIVE_OR_COMPLEMENT')

    def test_missing_alternative_explicit(self):
        s, p = fixture()
        s.resources = [r for r in s.resources if r.name != 'НРА']
        p['source_ledger'] = [r for r in p['source_ledger'] if r['source'] != 'НРА']
        r = build_research_routes(s, p)
        self.assertIn('НРА', next(x for x in r['routes'] if x['code'] == 'issue_rating')['missing_alternatives'])

    def test_missing_primary_fails(self):
        s, p = fixture()
        p['checks'][0]['planned_source'] = 'absent'
        with self.assertRaisesRegex(ValueError, 'PRIMARY_SOURCE_MISSING'):
            build_research_routes(s, p)

    def test_policy_mismatch(self):
        s, p = fixture()
        p['methodology']['fingerprint'] = 'stale'
        with self.assertRaisesRegex(ValueError, 'ROUTE_POLICY_MISMATCH'):
            build_research_routes(s, p)

    def test_ledger_mismatch(self):
        s, p = fixture()
        p['source_ledger'].pop()
        with self.assertRaisesRegex(ValueError, 'LEDGER_MISMATCH'):
            build_research_routes(s, p)

    def test_duplicate_and_unknown_checks(self):
        for change in ('duplicate', 'unknown'):
            s, p = fixture()
            if change == 'duplicate':
                p['checks'].append(p['checks'][0])
            else:
                p['checks'][0]['code'] = 'unknown'
            with self.assertRaisesRegex(ValueError, 'INVALID_ROUTE_CATALOG_OR_CHECKS'):
                build_research_routes(s, p)

    def test_valid_and_unrelated_reported_sources(self):
        s, p = fixture()
        r = build_research_routes(s, p)
        validate_reported_route(r, fingerprint=s.fingerprint, code='issue_rating', source='АКРА')
        with self.assertRaisesRegex(ValueError, 'SOURCE_NOT_ROUTED_FOR_CHECK'):
            validate_reported_route(r, fingerprint=s.fingerprint, code='issue_rating', source='Smart-Lab')

    def test_stale_report_route_rejected(self):
        s, p = fixture()
        r = build_research_routes(s, p)
        with self.assertRaisesRegex(ValueError, 'ROUTE_POLICY_MISMATCH'):
            validate_reported_route(r, fingerprint='old', code='issue_rating', source='АКРА')

    def test_unrouted_sources_explicit(self):
        s, p = fixture()
        r = build_research_routes(s, p)
        self.assertIn('Smart-Lab', r['registry_sources_not_routed'])
        self.assertEqual(next(x for x in r['routes'] if x['code'] == 'risk_conclusion')['scope'], 'DERIVED')

    def test_routed_progress_keeps_report_unverified(self):
        s, p = fixture()
        p['isin'] = 'synthetic-subject'
        row = {'subject': p['isin'], 'policy_fingerprint': s.fingerprint,
               'check_code': 'issue_rating', 'source': 'АКРА', 'outcome': 'EVIDENCE_REPORTED',
               'reference': 'fixture-document', 'locator': 'page 1',
               'observed_at': '2026-01-01T00:00:00+00:00'}
        r = review_routed_progress(s, p, [row], now=datetime(2026, 1, 2, tzinfo=timezone.utc))
        self.assertEqual(r['reported_checks'], 1)
        self.assertEqual(r['verified_checks'], 0)
        self.assertEqual(len(r['not_started']), 26)
        with self.assertRaisesRegex(ValueError, 'SOURCE_NOT_ROUTED_FOR_CHECK'):
            review_routed_progress(s, p, [dict(row, source='Smart-Lab')],
                                   now=datetime(2026, 1, 2, tzinfo=timezone.utc))


if __name__ == '__main__':
    unittest.main()
