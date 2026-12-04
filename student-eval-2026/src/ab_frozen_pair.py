"""Offline paired-prompt contract and verified historical replay loader.

Uses the current V1.1 extension and teacher-generated frozen baseline prompt.
There is deliberately no cloud executor or retrieval fallback in this module.
"""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from psychological_context import prepare_psychological_prompt
from trip_constraints import validate_generated_text
from web_ab_experiment import BASELINE_MODE, PSYCHOLOGICAL_MODE

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def render_extension(answers):
    """Same restricted SQL literal rendering as the reviewed Phase 3E freeze.

    Never executes SQL. Fail closed on an unfamiliar extension expression.
    """
    prompt = prepare_psychological_prompt(dict(use_psychological_cluster=True,
        travel_style_answers=answers, allow_unreviewed_legacy_cluster=False))
    fragment = prompt.sql_fragment()
    values = dict(prompt.parameter_values())
    pattern = r"CASE WHEN @(psychological_profile|matched_cluster) != ''\s+THEN CONCAT\('((?:\\.|[^'])*)', @\1\)\s+ELSE ''\s+END,"

    def literals(chunk):
        result = []
        for line in chunk.splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"\s*('(?:\\.|[^'])*'),\s*", line)
            if not match:
                raise ValueError('Unrecognized V1.1 SQL expression')
            result.append(ast.literal_eval(match[1]))
        return ''.join(result)

    parts, cursor = [], 0
    matches = list(re.finditer(pattern, fragment))
    if len(matches) != 2 or values['matched_cluster'] or prompt.legacy_cluster_included:
        raise ValueError('Unexpected cluster/extension contract')
    for match in matches:
        parts.append(literals(fragment[cursor:match.start()]))
        if values[match[1]]:
            parts.append(ast.literal_eval("'" + match[2] + "'") + values[match[1]])
        cursor = match.end()
    parts.append(literals(fragment[cursor:]))
    return ''.join(parts)


def freeze_pair(shared, answers):
    """Freeze once, then vary only the reviewed V1.1 extension.

    shared includes the fully rendered baseline prompt, ordered reference,
    grounding and hotel payloads, model configuration and traveler input.
    Suitable for a future explicit one-shot backend; not a generation request.
    """
    shared = deepcopy(shared)
    required = ('baseline_prompt', 'reference_info', 'grounding_text', 'hotels_data',
                'model_config', 'model_params', 'input', 'validator_sha256')
    if any(key not in shared for key in required):
        raise ValueError('Incomplete shared snapshot')
    config = shared['model_config']
    if config['model_path'] != 'fukui-tourism.llm_dataset.gemini_model_3_8_flash':
        raise ValueError('Unexpected model resource')
    settings = json.loads(shared['model_params'])['generation_config']
    if (settings['temperature'] != config['temperature'] or
        settings['max_output_tokens'] != config['max_output_tokens'] or
        settings['thinking_config']['thinking_level'] != config['thinking_level']):
        raise ValueError('Model parameter/config mismatch')
    base = shared['baseline_prompt']
    anchor = '\n\n【宿泊施設情報】'
    if base.count(anchor) != 1 or '【心理・旅行傾向】' in base or '【補助的な旅行スタイル】' in base:
        raise ValueError('Not an unmodified baseline prompt')
    for key in ('grounding_text', 'hotels_data'):
        if not shared[key] or shared[key] not in base:
            raise ValueError('Missing ordered snapshot in base prompt: ' + key)
    extension = render_extension(answers)
    psych = base.replace(anchor, extension + anchor, 1)
    if psych.count(extension) != 1 or psych.replace(extension, '', 1) != base:
        raise ValueError('Non-psychological prompt difference')
    return dict(shared=shared, answers=list(answers), extension=extension,
                prompts={BASELINE_MODE: base, PSYCHOLOGICAL_MODE: psych},
                snapshot_sha256=digest(canonical(shared)), cluster_included=False)


def load_replay_pair(root=ROOT):
    """Require saved success evidence, hash parity and current V1.1 agreement."""
    root = Path(root)
    def read(name):
        return json.loads((root / name).read_text(encoding='utf-8-sig'))
    def text(name):
        return (root / name).read_text(encoding='utf-8')
    hashes = read('_temp/psych_v11_phase3h/history_hashes.json')
    def verified(name):
        expected = hashes.get(name.replace('/', '\\'), hashes.get(name))
        if not expected or hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Historical evidence hash mismatch: ' + name)
    manifest = read('_temp/psych_v11_phase3e/freeze_manifest.json')
    for name, expected in manifest['B_artifacts_sha256'].items():
        if hashlib.sha256((root / '_temp/psych_v11_phase3e' / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Frozen B artifact changed: ' + name)
    verified('_temp/psych_v11_phase3d/prepared/captures.json')
    captures = read('_temp/psych_v11_phase3d/prepared/captures.json')
    parameters = {p['name']: p['parameterValue'].get('value') for p in captures['A']['parameters']}
    frozen = read('_temp/psych_v11_phase3e/reference_frozen.json')
    verified('_temp/psych_v11_phase3d/prepared/manifest.json')
    cases = read('_temp/psych_v11_phase3d/prepared/manifest.json')['fixtures']['cases']
    fixture = cases[0]
    if cases[0]['profile'] != cases[1]['profile'] or cases[1]['travel_style_answers'] != manifest['answers']:
        raise ValueError('Travel conditions or questionnaire do not match')
    for key in ('model_config', 'model_params'):
        if captures['A'][key] != captures['B'][key] or captures['A'][key] != manifest[key]:
            raise ValueError('Branch generation configuration mismatch')
    b_parameters = {p['name']: p['parameterValue'].get('value') for p in captures['B']['parameters']
                    if p['name'] not in ('psychological_profile', 'matched_cluster')}
    if parameters != b_parameters:
        raise ValueError('Non-psychological parameters differ')
    shared = dict(baseline_prompt=text('_temp/psych_v11_phase3e/Aprime_prompt.txt'),
                  reference_info=frozen['reference_info'], grounding_text=frozen['grounding_text'],
                  hotels_data=parameters['hotels_data'], model_config=manifest['model_config'],
                  model_params=manifest['model_params'], input=fixture['profile'],
                  validator_sha256=hashlib.sha256((root / 'student-eval-2026/src/trip_constraints.py').read_bytes()).hexdigest())
    pair = freeze_pair(shared, manifest['answers'])
    for mode, name, hash_key in [(BASELINE_MODE, 'Aprime_prompt.txt', 'Aprime_prompt_sha256'),
                                 (PSYCHOLOGICAL_MODE, 'B_prompt.txt', 'B_prompt_sha256')]:
        if pair['prompts'][mode] != text('_temp/psych_v11_phase3e/' + name) or digest(pair['prompts'][mode]) != manifest[hash_key]:
            raise ValueError('Replay prompt differs from reviewed freeze')
    results = {}
    for mode, directory, prefix, output in [
        (BASELINE_MODE, 'psych_v11_phase3d', 'A', 'Aprime'),
        (PSYCHOLOGICAL_MODE, 'psych_v11_phase3f', 'B', 'B')]:
        base = '_temp/' + directory + '/'
        for name in ('generate_' + prefix + '.json', output + '_raw.md', output + '_final.md'):
            verified(base + name)
        record = read(base + 'generate_' + prefix + '.json')
        envelope = json.loads(record['formatted_json'])
        if envelope['reference'] != shared['reference_info']:
            raise ValueError('Historical reference snapshot differs')
        answer = envelope['answer']
        if isinstance(answer, str):
            answer = json.loads(answer)
        if record.get('generation_status') != '' or answer.get('model_version') != 'gemini-3.8-flash':
            raise ValueError('Unsuccessful or unverified generation')
        if not answer.get('candidates') or answer['candidates'][0].get('finish_reason') != 'STOP':
            raise ValueError('Generation is incomplete')
        final = text(base + output + '_final.md')
        results[mode] = dict(status='success', text=validate_generated_text(final, fixture['profile']['travel_request']),
                             raw_text=text(base + output + '_raw.md'), archived_final=final,
                             model_version=answer['model_version'], usage=answer.get('usage_metadata'),
                             finish_reason='STOP', source=base, quality_verified=False)
    pair['results'] = results
    pair['data_origin'] = 'historical_replay_not_new_generation'
    return pair
