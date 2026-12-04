"""Prepare/review Phase 3 artifacts OFFLINE. This program has no cloud executor.

The generated SELECT queries are proposals, not authorization to run them.
Never starts the API/UI, refreshes ADC, submits jobs or writes application tables.
"""
import argparse
from contextlib import ExitStack, redirect_stdout
import hashlib
import importlib
import io
import json
import logging
from pathlib import Path
import random
import re
import socket
import sys
import types
from unittest.mock import patch
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from psychological_api import psychological_generation_fields
from psychological_context import prepare_psychological_prompt

FIXTURE = ROOT / 'tests/fixtures/psych_v11_phase3_cases.json'
OUTER_MARKER = '\n        SELECT\n            TO_JSON_STRING(STRUCT('
INPUT_END = '\n                ),\n                STRUCT('
INPUT_START = '\n                    SELECT CONCAT('


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def denied(*args, **kwargs):
    raise RuntimeError('Phase 3A preparation forbids network/cloud execution')


def load_cases():
    data = json.loads(FIXTURE.read_text(encoding='utf-8'))
    assert data['synthetic_only'] is True
    a, b, c = data['cases']
    assert [a['id'], b['id'], c['id']] == ['A', 'B', 'C']
    assert a['profile'] == b['profile']
    assert a['mode'] == c['mode'] == 'baseline' and b['mode'] == 'psychological_v11'
    for case in data['cases']:
        psychological_generation_fields(case['mode'], case.get('travel_style_answers'))
    return data


def user_data(case):
    profile = case['profile']
    return dict(email_address='phase3-synthetic@example.invalid',
                age_group=profile['age_group'], gender=profile['gender'],
                companions=profile['companions'], preferred_travel_month=profile['travel_month'],
                travel_preferences=profile['travel_request'], recommended_destinations='',
                **psychological_generation_fields(case['mode'], case.get('travel_style_answers')))


def capture_query(case, configuration, seed, replay_response=None):
    """Run only the teacher's local builder, aborting before the first query.

    A BaseException sentinel deliberately bypasses the teacher's exception handler;
    an empty query result must not be mistaken for an executed generation.
    """
    class Captured(BaseException):
        pass
    recorded = []
    class CaptureClient:
        def __init__(self, *args, **kwargs):
            pass
        def query(self, query, job_config=None, **kwargs):
            if replay_response is not None and 'ML.GENERATE_TEXT' not in query:
                return types.SimpleNamespace(result=lambda: [])  # No image network lookups.
            recorded.append({'sql': query,
                             'parameters': [p.to_api_repr() for p in job_config.query_parameters]})
            if replay_response is not None:
                class Row(dict):
                    def __getattr__(self, name):
                        return self[name]
                return types.SimpleNamespace(result=lambda: [Row(replay_response)])
            raise Captured()

    with ExitStack() as stack:
        for owner, name in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'),
                            (socket, 'create_connection'), (socket, 'getaddrinfo')):
            stack.enter_context(patch.object(owner, name, denied))
        from google.cloud import bigquery
        stack.enter_context(patch.object(bigquery, 'Client', CaptureClient))
        generator = importlib.import_module('registered_user_recommender')
        stack.enter_context(patch.object(generator, '_last_gemini_call', 0))
        stack.enter_context(patch.object(generator.random, 'shuffle', random.Random(seed).shuffle))
        stack.enter_context(patch.object(generator.os, 'getenv', lambda name, default=None: configuration.get(name, default)))
        stack.enter_context(patch.object(generator, 'st', types.SimpleNamespace(error=denied)))
        old_level = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        stack.callback(logging.disable, old_level)
        stack.enter_context(redirect_stdout(io.StringIO()))
        result = None
        try:
            result = generator.generate_personalized_recommendations(user_data(case))
        except Captured:
            pass
        assert len(recorded) == 1, 'Expected one intercepted SQL submission'
        assert 'ML.GENERATE_TEXT' in recorded[0]['sql']
        recorded[0]['model_config'] = generator.get_gemini_config()
        recorded[0]['model_params'] = generator.build_model_params(recorded[0]['model_config'])
        if replay_response is not None:
            recorded[0]['replayed_result'] = result
    return recorded[0]


def split_query(sql):
    """Fail closed if upstream structure changes; do not silently rewrite prompts."""
    assert sql.count(OUTER_MARKER) == 1
    assert sql.count(INPUT_START) == 1
    assert sql.count(INPUT_END) == 1
    prefix = sql.split(OUTER_MARKER)[0]
    prompt_input = sql[sql.index(INPUT_START):sql.index(INPUT_END)].strip()
    assert prompt_input.endswith('FROM aggregated_data')
    return prefix + '\nSELECT reference_info, grounding_text FROM aggregated_data\n', prompt_input


def parameter_values(parameters):
    values = {}
    for parameter in parameters:
        raw = parameter['parameterValue']
        values[parameter['name']] = ([item['value'] for item in raw['arrayValues']]
                                      if 'arrayValues' in raw else raw.get('value'))
    return values


def selected_parameters(sql, parameters):
    names = set(re.findall(r'@([A-Za-z_][A-Za-z0-9_]*)', sql))
    return [item for item in parameters if item['name'] in names]


def scalar(name, value):
    return {'name': name, 'parameterType': {'type': 'STRING'}, 'parameterValue': {'value': value}}


def prepare_bundle():
    fixtures = load_cases()
    plans = {case['id']: capture_query(case, fixtures['pinned_configuration'], fixtures['hotel_order_seed'])
             for case in fixtures['cases']}
    a, b, c = (plans[key] for key in ('A', 'B', 'C'))
    psych = prepare_psychological_prompt(user_data(fixtures['cases'][1]))
    assert b['sql'].replace(psych.sql_fragment(), '') == a['sql']
    assert a['model_config'] == b['model_config'] == c['model_config']
    a_params, b_params = parameter_values(a['parameters']), parameter_values(b['parameters'])
    assert {k: v for k, v in b_params.items() if k not in ('psychological_profile', 'matched_cluster')} == a_params
    assert b_params['matched_cluster'] == '' and psych.legacy_cluster_included is False
    split = {key: split_query(plan['sql']) for key, plan in plans.items()}
    assert split['A'][0] == split['B'][0]
    frozen = ('WITH aggregated_data AS (SELECT @frozen_reference_info AS reference_info, '
              '@frozen_grounding_text AS grounding_text)')
    extension = psych.sql_fragment().strip().removesuffix(',')
    preview_ab = (f'{frozen},\nbaseline_preview AS ({split["A"][1]}),\n'
                  f'psychological_preview AS ({split["B"][1]}),\n'
                  f'extension_preview AS (SELECT CONCAT({extension}) AS extension)\n'
                  'SELECT baseline_preview.prompt AS baseline_prompt, '
                  'psychological_preview.prompt AS psychological_prompt, '
                  'extension_preview.extension AS psychological_extension\n'
                  'FROM baseline_preview CROSS JOIN psychological_preview CROSS JOIN extension_preview')
    preview_c = frozen + '\n' + split['C'][1]
    model = a['model_config']['model_path']
    # Single input row; exact reviewed preview text will be bound as a parameter.
    generate = (
        'SELECT TO_JSON_STRING(STRUCT(ml_generate_text_result AS answer, '
        '@frozen_reference_info AS reference)) AS formatted_json,\n'
        'ml_generate_text_status AS generation_status\n'
        f'FROM ML.GENERATE_TEXT(MODEL `{model}`,\n'
        '(SELECT @approved_prompt AS prompt),\n'
        f"STRUCT('{a['model_params']}' AS model_params))\n"
    )
    deferred = [scalar('frozen_reference_info', '<bind approved retrieval snapshot>'),
                scalar('frozen_grounding_text', '<bind approved retrieval snapshot>')]
    artifacts = {
        'retrieve_AB': {'sql': split['A'][0], 'parameters': selected_parameters(split['A'][0], a['parameters']), 'paid_model_rows': 2},
        'retrieve_C': {'sql': split['C'][0], 'parameters': selected_parameters(split['C'][0], c['parameters']), 'paid_model_rows': 2},
        'preview_AB': {'sql': preview_ab, 'parameters': selected_parameters(preview_ab, b['parameters'] + deferred), 'paid_model_rows': 0},
        'preview_C': {'sql': preview_c, 'parameters': selected_parameters(preview_c, c['parameters'] + deferred), 'paid_model_rows': 0},
    }
    for key in ('A', 'B', 'C'):
        artifacts['generate_' + key] = {
            'sql': generate,
            'parameters': [scalar('approved_prompt', '<bind reviewed exact preview text>'), deferred[0]],
            'paid_model_rows': 1,
        }
    source_files = ['src/trip_constraints.py', 'src/registered_user_recommender.py', 'src/psychological_context.py',
                    'src/psychological_prompt_v11.py', 'src/travel_style_diagnosis.py',
                    'src/psychological_api.py', 'src/hotel_card_matching.py',
                    'src/hotel_spot_join.py', 'src/closed_spots.py', 'src/lodging_spots.py',
                    'src/hotels.json', 'data/closed_spots.json', 'data/lodging_spots.json',
                    'tests/fixtures/psych_v11_phase3_cases.json', 'scripts/phase3a_prepare.py']
    manifest = {
        'status': 'prepared_offline_not_authorized', 'cloud_calls_executed': 0,
        'has_cloud_executor': False, 'source_sha256': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in source_files},
        'model_config': a['model_config'], 'fixtures': fixtures,
        'maximum_planned_logical_generation_rows': 3,
        'planned_embedding_input_rows': 4, 'planned_query_jobs': 7,
        'metadata_verified': False, 'billing_and_permissions_verified': False,
        'participant_writes': False, 'persistent_destination_table': None,
        'maximum_bytes_billed_proposal_per_job': 1000000000,
        'billing_caveat': 'Byte cap does not cap remote model tokens/cost. No automatic retry planned.',
        'artifacts': {name: {'sql_sha256': digest(item['sql']), 'paid_model_rows': item['paid_model_rows']}
                      for name, item in artifacts.items()},
        'hotels': {key: {'count': len(json.loads(parameter_values(plan['parameters'])['hotels_data'])),
                         'payload_sha256': digest(parameter_values(plan['parameters'])['hotels_data'])}
                   for key, plan in plans.items()},
    }
    return {'manifest': manifest, 'artifacts': artifacts, 'captures': plans}


def verify_prompt_materialization(preview_ab, preview_c, reference_ab, reference_c, bundle):
    """Offline acceptance of future SQL-preview exports; never invoke a model."""
    a, b, extra = (preview_ab[key] for key in ('baseline_prompt', 'psychological_prompt', 'psychological_extension'))
    assert all(isinstance(v, str) and v for v in (a, b, extra, preview_c['prompt']))
    assert b.count(extra) == 1 and b.replace(extra, '', 1) == a, 'A/B differs beyond the approved extension'
    assert '【心理・旅行傾向】' not in a
    expected = parameter_values(bundle['captures']['B']['parameters'])['psychological_profile']
    assert expected in extra and '【補助的な旅行スタイル】' not in extra
    for key, prompt, reference in (('A', a, reference_ab), ('B', b, reference_ab), ('C', preview_c['prompt'], reference_c)):
        assert isinstance(reference.get('grounding_text'), str) and reference['grounding_text'].strip(), 'Missing grounding; stop before inference'
        assert isinstance(reference.get('reference_info'), str) and reference['reference_info'].strip(), 'Missing reference; stop before inference'
        assert reference['grounding_text'] in prompt
        params = parameter_values(bundle['captures'][key]['parameters'])
        assert params['hotels_data'] in prompt and params['travel_preferences'] in prompt
    return {'A': digest(a), 'B': digest(b), 'C': digest(preview_c['prompt']), 'extension': digest(extra)}


def verify_prepared_sources(manifest):
    for name, expected in manifest['source_sha256'].items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT.resolve()) or not path.is_file():
            raise ValueError('Invalid or missing prepared source path')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Prepared source changed: ' + name)
    return True


def review_metadata(export):
    """Inspect future read-only API exports. No authority/account/token disclosure."""
    model, embedding = export.get('generation_model', {}), export.get('embedding_model', {})
    dataset, connection, billing = (export.get(key, {}) for key in ('dataset', 'connection', 'billing'))
    remote = model.get('remoteModelInfo', {})
    endpoint = remote.get('endpoint')
    # Project-number alias observed via the project-ID connection GET in Phase 3B-1.
    projects = {'fukui-tourism', '274495012074'}
    def normalize_connection(value):
        if not isinstance(value, str):
            return None
        dotted = re.fullmatch(r'([A-Za-z0-9-]+)\.([A-Za-z0-9-]+)\.([A-Za-z0-9_-]+)', value)
        if dotted:
            value = 'projects/{}/locations/{}/connections/{}'.format(*dotted.groups())
        match = re.fullmatch(r'projects/([^/]+)/locations/([^/]+)/connections/([^/]+)', value)
        if not match or match[1] not in projects:
            return None
        return ('fukui-tourism', match[2].lower(), match[3])
    uri = urlparse(endpoint) if isinstance(endpoint, str) else urlparse('')
    expected_path = 'projects/fukui-tourism/locations/global/publishers/google/models/gemini-3.8-flash'
    safe_endpoint = endpoint == expected_path or (
        uri.scheme == 'https' and uri.netloc == 'aiplatform.googleapis.com'
        and not uri.query and not uri.fragment and uri.path == '/v1/' + expected_path)
    def resource_matches(resource, model_id):
        ref = resource.get('modelReference', {})
        return ref == {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset', 'modelId': model_id}
    locations = [str(item.get('location', '')).lower() for item in (model, embedding, dataset)]
    connection_name = connection.get('name', '')
    normalized_connection = normalize_connection(connection_name)
    checks = {
        'generation_model_identity': resource_matches(model, 'gemini_model_3_8_flash'),
        'embedding_model_identity': resource_matches(embedding, 'embedding'),
        'dataset_identity': dataset.get('datasetReference') == {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset'},
        'same_bigquery_location': bool(locations[0]) and len(set(locations)) == 1,
        'connection_matches_model': normalized_connection == ('fukui-tourism', 'us', 'llm_connection') and normalize_connection(remote.get('connection')) == normalized_connection,
        'connection_location_matches_dataset': bool(normalized_connection) and normalized_connection[1] == locations[2],
        'expected_endpoint_in_export': bool(safe_endpoint),
        'billing_enabled_for_project': billing.get('name') == 'projects/fukui-tourism/billingInfo' and billing.get('billingEnabled') is True,
    }
    return {'source': 'provided_metadata_export_not_a_live_check', 'cloud_calls_executed': 0,
            'remote_endpoint': endpoint if safe_endpoint else None,
            'bigquery_location': locations[0] if re.fullmatch('[a-z0-9-]{1,40}', locations[0]) else None,
            'checks': checks, 'export_checks_complete': all(checks.values()),
            'iam_query_and_inference_permissions': 'not_verified_by_metadata',
            'approved_for_inference': False}


def read_single_row(path):
    value = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(value, list):
        if len(value) != 1:
            raise ValueError('Expected exactly one exported query row')
        value = value[0]
    if not isinstance(value, dict):
        raise ValueError('Expected one JSON object')
    return value


def audit_generation(export, reference_info, hotel_payload, case_id='C'):
    """Review a future exported row locally using original output guards/cards.

    This does not claim the API or actual Streamlit renderer has been exercised.
    """
    from registered_user_recommender import extract_usage_metadata, extract_generation_info
    from hotel_card_matching import match_hotels, find_unlisted_section_names
    parsed = json.loads(export['formatted_json'])
    assert parsed.get('reference') == reference_info, 'Response/reference snapshot mismatch'
    answer = parsed.get('answer')
    if isinstance(answer, str):
        answer = json.loads(answer)
    if not isinstance(answer, dict):
        raise ValueError('Missing model answer object')
    info = extract_generation_info(answer)
    usage = extract_usage_metadata(answer)
    status = export.get('generation_status')
    text = answer.get('text')
    if text is None:
        try:
            text = ''.join(part.get('text', '') for part in answer['candidates'][0]['content']['parts'])
        except (KeyError, IndexError, TypeError):
            text = None
    if status != '' or not isinstance(text, str) or not text.strip():
        return {'passed': False, 'reason': 'model_error_or_empty_response', 'generation_status': status,
                'usage': usage, **info}
    fixtures = load_cases()
    case = next(case for case in fixtures['cases'] if case['id'] == case_id)
    replay = capture_query(case, fixtures['pinned_configuration'], fixtures['hotel_order_seed'], export)
    assert json.loads(parameter_values(replay['parameters'])['hotels_data']) == hotel_payload, 'Hotel fixture changed'
    result = replay['replayed_result']
    from psychological_ui_state import is_successful_generation
    if not is_successful_generation(result):
        return {'passed': False, 'reason': 'upstream_parser_or_guard_failed', 'usage': usage, **info}
    cleaned = result['text']
    # Match the actual page's full local hotel list, then identify out-of-payload cards.
    hotels = json.loads((ROOT / 'src/hotels.json').read_text(encoding='utf-8'))
    cards, fallback = match_hotels(cleaned, hotels)
    payload_names = {h['name'] for h in hotel_payload}
    unlisted = find_unlisted_section_names(cleaned, hotels)
    return {'passed': False, 'review_required': True, 'generation_status': status,
            'usage': usage, **info, 'text_after_guards': cleaned,
            'model_name': result.get('model_name'),
            'fabricated_quotes_removed': result.get('fabricated_quotes_removed', []),
            'unlisted_blocks_removed': result.get('unlisted_blocks_removed', []),
            'lodging_heading_found': not fallback, 'card_names': [h['name'] for h in cards],
            'cards_outside_injected_payload': [h['name'] for h in cards if h['name'] not in payload_names],
            'section_names_without_local_cards': unlisted,
            'note': 'Manual checks required: day count, hotel/section/card alignment, grounding attribution and endpoint.'}


def write_bundle(bundle, directory):
    directory = directory.resolve()
    if not directory.is_relative_to((ROOT.parent / '_temp').resolve()):
        raise ValueError('Prepared prompts/reference artifacts must stay under workspace _temp/')
    directory.mkdir(parents=True, exist_ok=True)
    for name, item in bundle['artifacts'].items():
        (directory / (name + '.sql')).write_text(item['sql'], encoding='utf-8')
        (directory / (name + '.parameters.json')).write_text(json.dumps(item['parameters'], ensure_ascii=False, indent=2), encoding='utf-8')
    (directory / 'manifest.json').write_text(json.dumps(bundle['manifest'], ensure_ascii=False, indent=2), encoding='utf-8')
    # Captures are evidence of the unchanged production template; NOT runnable test jobs.
    (directory / 'captures.json').write_text(json.dumps(bundle['captures'], ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT.parent / '_temp/psych_v11_phase3a/prepared')
    parser.add_argument('--metadata-export', type=Path, help='Review a provided metadata JSON locally; no cloud calls')
    parser.add_argument('--results-dir', type=Path, help='Review future query exports locally against the prepared bundle')
    args = parser.parse_args()
    if not __debug__:
        parser.error('Do not disable contract checks with Python -O')
    if args.metadata_export:
        print(json.dumps(review_metadata(read_single_row(args.metadata_export)), ensure_ascii=False, indent=2))
        return
    if args.results_dir:
        bundle = {'manifest': read_single_row(args.output / 'manifest.json'),
                  'captures': read_single_row(args.output / 'captures.json')}
        verify_prepared_sources(bundle['manifest'])
        values = {name: read_single_row(args.results_dir / (name + '.json'))
                  for name in ('preview_AB', 'preview_C', 'reference_AB', 'reference_C')}
        hashes = verify_prompt_materialization(values['preview_AB'], values['preview_C'],
                                               values['reference_AB'], values['reference_C'], bundle)
        audits = {}
        for case in ('A', 'B', 'C'):
            payload = json.loads(parameter_values(bundle['captures'][case]['parameters'])['hotels_data'])
            reference = values['reference_' + ('AB' if case in ('A', 'B') else 'C')]['reference_info']
            audits[case] = audit_generation(read_single_row(args.results_dir / ('generation_' + case + '.json')), reference, payload, case)
        output = args.output.resolve()
        if not output.is_relative_to((ROOT.parent / '_temp').resolve()):
            parser.error('Review results must remain in workspace _temp/')
        (output / 'local_result_review.json').write_text(json.dumps({'prompt_sha256': hashes, 'cases': audits}, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'status': 'local_review_complete_manual_acceptance_required', 'cloud_calls_executed': 0}))
        return
    bundle = prepare_bundle()
    write_bundle(bundle, args.output)
    print(json.dumps({'status': 'prepared_offline_not_authorized', 'cloud_calls_executed': 0,
                      'planned_generation_rows': 3, 'planned_embedding_rows': 4,
                      'model_config': bundle['manifest']['model_config'],
                      'hotels': bundle['manifest']['hotels']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
