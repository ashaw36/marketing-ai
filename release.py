"""Cumulative, explicit schema for local releases. Safe to import during offline restores."""
LEVEL = 11
VERSION = '0.7.1'
MODULES = {
    3: ('prospect',),
    4: ('projects','publishing'),
    5: ('nurture',),
    6: ('documents','services','avatars','geo'),
    7: ('presenter',),
    8: ('remix','planner'),
    9: ('browser_publish',),
    10: ('growth',),
    11: ('knowledge_policy',),
}
TABLES = {
    3: 'prospect_plans prospect_candidates prospect_plays prospect_queries',
    4: 'project_assets video_projects project_exports publish_bindings publish_results',
    5: 'nurture_plans nurture_targets nurture_costs nurture_calls nurture_routes',
    6: 'doc_policies doc_history org_units doc_gaps service_cases service_events avatar_profiles avatar_runs geo_brands geo_questions geo_observations geo_posts',
    7: 'presenter_files presenter_voices presenter_jobs presenter_registry',
    8: 'remix_analysis remix_items creative_plans creative_days creative_references creative_deliveries',
    9: 'browser_publish_profiles browser_publish_runs browser_publish_steps',
    10: 'crm_lifecycle crm_sources growth_marks growth_records growth_receipts',
    11: 'doc_libraries doc_library_history',
}


def modules():
    from importlib import import_module
    return [import_module(name) for v in range(3, LEVEL+1) for name in MODULES[v]]


def tables(version):
    return {table for v in range(3, version+1) for table in TABLES[v].split()}
