"""Route reported research needs to registered sources; never verify facts."""
from .routes import EVIDENCE_ROUTES

# Review scopes are engineering metadata, not investment criteria.
# A route identifies possible evidence sources, not interchangeable proofs.
_FIELDS = {
    'issue_identity': ('ISSUE', ('identity',)),
    'issuer_identity': ('ISSUER', ('identity',)),
    'coupon_terms': ('ISSUE', ('coupon_terms',)),
    'principal_amortization': ('ISSUE', ('coupon_terms',)),
    'offers_calls': ('ISSUE', ('coupon_terms',)),
    'seniority_security': ('ISSUE', ('coupon_terms',)),
    'coupon_entitlement': ('ISSUE', ('coupon_terms',)),
    'issue_rating': ('ISSUE', ('rating',)),
    'issuer_rating': ('ISSUER', ('rating',)),
    'rating_history': ('ISSUE_OR_ISSUER', ('rating',)),
    'payment_history': ('ISSUE', ('coupon_terms', 'default_events')),
    'financial_statements': ('ISSUER', ('financial_condition',)),
    'earnings_cashflow': ('ISSUER', ('financial_condition',)),
    'debt_cover': ('ISSUER', ('financial_condition',)),
    'refinancing': ('ISSUER', ('financial_condition',)),
    'covenants': ('ISSUE_OR_ISSUER', ('coupon_terms', 'financial_condition')),
    'default_events': ('ISSUE_OR_ISSUER', ('default_events',)),
    'bankruptcy_cases': ('ISSUER', ('bankruptcy',)),
    'stress_case': ('DERIVED', ('financial_condition',)),
    'float_or_step': ('ISSUE', ('coupon_terms',)),
    'current_quote': ('ISSUE', ('market_price',)),
    'market_depth': ('ISSUE', ('liquidity',)),
    'entry_cost': ('DERIVED', ('market_price',)),
    'cashflow_yield': ('DERIVED', ('coupon_terms', 'yield')),
    'peers_benchmark': ('DERIVED', ('yield',)),
    'macro_context': ('CONTEXT', ()),
    'risk_conclusion': ('DERIVED', ()),
}


def build_research_routes(snapshot, plan):
    """Build bounded routes from a fresh trusted snapshot and server plan.

    Missing alternatives remain explicit. URLs and descriptions are registry
    data, not executable instructions. This function performs no network I/O.
    """
    snapshot.assert_fresh()
    if plan['methodology']['fingerprint'] != snapshot.fingerprint:
        raise ValueError('ROUTE_POLICY_MISMATCH')
    resources = {r.name: r for r in snapshot.resources}
    checks = plan['checks']
    codes = [c['code'] for c in checks]
    if len(resources) != len(snapshot.resources) or len(codes) != len(set(codes)) or set(codes) != set(_FIELDS):
        raise ValueError('INVALID_ROUTE_CATALOG_OR_CHECKS')
    if set(resources) != {r['source'] for r in plan['source_ledger']}:
        raise ValueError('ROUTE_SOURCE_LEDGER_MISMATCH')
    result = []
    for check in checks:
        code, primary = check['code'], check['planned_source']
        if primary not in resources:
            raise ValueError('PRIMARY_SOURCE_MISSING')
        scope, fields = _FIELDS[code]
        names = list(dict.fromkeys([primary] + [name for f in fields for name in EVIDENCE_ROUTES[f]]))
        providers = []
        for name in names:
            if name not in resources:
                continue
            r = resources[name]
            providers.append({'source': name, 'role': 'PRIMARY' if name == primary else 'ALTERNATIVE_OR_COMPLEMENT',
                              'registry_url': r.url, 'registry_purpose': r.purpose,
                              'registry_procedure': r.procedure, 'registry_status': r.status,
                              'status': 'NOT_QUERIED'})
        result.append({'code': code, 'scope': scope, 'providers': providers,
                       'missing_alternatives': [n for n in names if n not in resources],
                       'status': 'ROUTE_ONLY_NOT_VERIFIED'})
    used = {p['source'] for row in result for p in row['providers']}
    return {'status': 'ROUTE_ONLY_NOT_VERIFIED', 'policy_fingerprint': snapshot.fingerprint,
            'routes': result, 'registry_sources_not_routed': sorted(set(resources) - used)}


def validate_reported_route(route_plan, *, fingerprint, code, source):
    """Only a server-built route plan is trusted; a caller report is not."""
    if route_plan['policy_fingerprint'] != fingerprint:
        raise ValueError('ROUTE_POLICY_MISMATCH')
    matches = [r for r in route_plan['routes'] if r['code'] == code]
    if len(matches) != 1 or source not in {p['source'] for p in matches[0]['providers']}:
        raise ValueError('SOURCE_NOT_ROUTED_FOR_CHECK')


def review_routed_progress(snapshot, plan, observations, *, now=None):
    """Reject unrelated sources before returning any reported coverage."""
    from .research_progress import review_progress
    route_plan = build_research_routes(snapshot, plan)
    progress = review_progress(plan, observations, now=now)
    for check in progress['checks']:
        for attempt in check['attempts']:
            validate_reported_route(route_plan, fingerprint=snapshot.fingerprint,
                                    code=check['code'], source=attempt['source'])
    return progress
