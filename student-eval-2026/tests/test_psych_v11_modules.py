"""Pure offline regression; expected results were captured from the old worktree."""
import ast
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import travel_style_diagnosis as diagnosis
import travel_cluster_matcher_legacy as legacy
import psychological_prompt_v11 as rules
import psychological_context as context

REFERENCE = json.loads((ROOT / 'tests/fixtures/psych_v11_legacy_reference.json').read_text(encoding='utf-8'))
AXES = tuple(diagnosis.PSYCHOLOGICAL_DIMENSION_LABELS)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def canonical_ast(node):
    """Ignore Python 3.12+'s empty type_params, not any algorithm statements."""
    if isinstance(node, ast.AST):
        return {'kind': type(node).__name__, **{key: canonical_ast(value)
                for key, value in ast.iter_fields(node) if key != 'type_params'}}
    if isinstance(node, list):
        return [canonical_ast(value) for value in node]
    return node


def record(answers):
    result = context.analyze_travel_style(answers)
    profile, match = result['psychological_profile'], result['legacy_matched_cluster']
    return dict(ui=profile, tags=result['legacy_tag_counts'],
                behavior=result['legacy_behavior_vector'], internal=result['legacy_cluster_internal_scores'],
                match=match, focus=rules.select_psychological_focus_v11(profile),
                prompt=rules.build_psychological_prompt_v11(profile),
                cluster_prompt=rules.build_matched_cluster_prompt_v11(match))


class DiagnosisTests(unittest.TestCase):
    def test_extracted_algorithms_ast_are_identical(self):
        for filename in ['travel_style_diagnosis.py', 'psychological_prompt_v11.py']:
            tree = ast.parse((ROOT / 'src' / filename).read_text(encoding='utf-8'))
            for node in tree.body:
                if not isinstance(node, ast.FunctionDef):
                    continue
                if node.name == '_calculate_legacy_profile':
                    node.name = 'calculate_psychological_profile'
                elif filename == 'travel_style_diagnosis.py':
                    continue
                if node.name in REFERENCE['legacy_symbol_ast_sha256']:
                    actual = digest(canonical_ast(node))
                    self.assertEqual(actual, REFERENCE['legacy_symbol_ast_sha256'][node.name], node.name)

    def test_questionnaire_weights_are_frozen(self):
        self.assertEqual(digest(diagnosis.TRAVEL_STYLE_QUESTIONS), REFERENCE['questionnaire_digest'])
        self.assertEqual([len(q['options']) for q in diagnosis.TRAVEL_STYLE_QUESTIONS],
                         [3, 3, 4, 4, 4, 3, 4, 3, 4, 4, 3, 4])

    def test_all_43_options_and_four_patterns_match_old_worktree(self):
        self.assertEqual(len(REFERENCE['cases']), 47)
        for case in REFERENCE['cases']:
            with self.subTest(case=case['name']):
                self.assertEqual(digest(record(case['answers'])), case['expected_digest'])

    def test_1000_seeded_full_results_match_old_worktree(self):
        rng = random.Random(REFERENCE['random_seed'])
        actual = []
        for _ in range(REFERENCE['random_case_count']):
            answers = [rng.randrange(len(q['options'])) for q in diagnosis.TRAVEL_STYLE_QUESTIONS]
            actual.append(digest(record(answers)))
        self.assertEqual(digest(actual), REFERENCE['random_expected_digest'])

    def test_ui_formula_and_two_axis_definitions(self):
        profile = diagnosis.calculate_psychological_profile([0] * 12)
        self.assertEqual(list(profile.values()), [.617, .255, .294, .217, .283, .607])
        internal = legacy.compute_user_trait_scores(legacy.build_tag_counts([0] * 12))
        self.assertEqual(internal['planning'], 1)
        self.assertEqual(internal['relaxation'], 0)
        self.assertNotEqual(profile, internal)
        for axis in AXES:
            answers = [max(range(len(q['options'])), key=lambda i: q['options'][i]['weights'].get(axis, 0))
                       for q in diagnosis.TRAVEL_STYLE_QUESTIONS]
            self.assertEqual(diagnosis.calculate_psychological_profile(answers)[axis], 1)

    def test_invalid_answers_rejected_without_mutation(self):
        for value in [None, [], [0] * 11, [0] * 13, '0' * 12,
                      [-1] + [0] * 11, [3] + [0] * 11,
                      [True] + [0] * 11, ['0'] + [0] * 11, [0.0] + [0] * 11]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                context.analyze_travel_style(value)
        answers = [0] * 12
        copy = diagnosis.validate_answers(answers)
        self.assertEqual(copy, answers)
        self.assertIsNot(copy, answers)


class LegacyTests(unittest.TestCase):
    def test_audit_covers_48_slots_and_all_144_weights(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        from audit_psych_v11_mapping import build_audit
        actual = build_audit()
        saved = json.loads((ROOT / 'docs/PSYCH_V11_MAPPING_AUDIT.json').read_text(encoding='utf-8'))
        self.assertEqual(actual, saved)
        self.assertEqual(len(actual['option_rows']), 48)
        self.assertEqual(len(actual['weight_rows']), 144)
        self.assertEqual(actual['summary'], {'方向一致': 3, '部分相关': 8, '冲突': 32, '不可达': 5})

    def test_assets_and_full_legacy_source_are_byte_identical(self):
        for name, expected in REFERENCE['source_files_sha256'].items():
            path = ROOT / (name.replace('travel_cluster_matcher.py', 'travel_cluster_matcher_legacy.py'))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected, name)

    def test_actual_24_features_and_exclusions(self):
        self.assertEqual(legacy.get_classification_feature_keys(), REFERENCE['feature_keys'])
        self.assertEqual(len(REFERENCE['feature_keys']), 24)
        generated = set(legacy._generated_behavior_fields(legacy.load_cluster_assets()['tag_weights']))
        self.assertEqual(generated - set(REFERENCE['feature_keys']),
                         {'不便さ', '満足度(商品・サービス)', '満足度', 'エリア訪問回数', '今後の来訪意向'})

    def test_all_tag_weights_and_cluster_assets_are_well_formed(self):
        assets = legacy.load_cluster_assets()
        self.assertEqual(len(assets['tag_weights']), 144)
        ids = {f'cluster_{i}' for i in range(20)}
        for key in ['cluster_profiles', 'trait_profile_map', 'top_place_map']:
            self.assertEqual(set(assets[key]), ids)
        for weights in assets['tag_weights'].values():
            self.assertTrue(all(type(x) in (int, float) and math.isfinite(x) for x in weights.values()))
        for options in assets['q2psych'].values():
            for tags in options.values():
                self.assertTrue(set(tags) <= set(assets['tag_weights']))

    def test_tag_addition_and_55_45_formula(self):
        tags = {'nature_preference': 2}
        vector = legacy.calc_behavior_vector_from_weights(tags)
        self.assertAlmostEqual(vector['訪問目的_花見や紅葉などの自然鑑賞'], 1.4)
        self.assertNotIn('満足度', vector)
        result = legacy.match_travel_cluster([0] * 12)
        for item in result['top5_cluster_similarities']:
            self.assertAlmostEqual(item['similarity'], .55 * item['behavior_similarity'] +
                                   .45 * item['trait_similarity'], delta=1.1e-6)

    def test_uncontested_local_tag_examples_match_frozen_values(self):
        mapping = legacy.load_cluster_assets()['q2psych']
        self.assertEqual(mapping['Q1']['option_3'], ['plan_flexibility', 'adaptive_pacing', 'on_site_adjustment'])
        self.assertEqual(mapping['Q4']['option_4'], ['exploratory_behavior', 'low_goal_constraint', 'opportunistic_activity'])
        self.assertEqual(mapping['Q7']['option_2'], ['nature_preference', 'nature_dominant_preference', 'tranquility_seeking'])
        # Local semantic agreement does not make a full 12-question vector validated.
        self.assertEqual(context.analyze_travel_style([0] * 12)['legacy_mapping_status'], 'pending_semantic_review')

    def test_known_conflicts_remain_explicit_legacy_data(self):
        mapping = legacy.load_cluster_assets()['q2psych']
        self.assertIn('solo_travel', mapping['Q3']['option_4'])
        self.assertIn('no_preplanning', mapping['Q12']['option_4'])
        mismatched = [i for i, q in enumerate(diagnosis.TRAVEL_STYLE_QUESTIONS, 1)
                      if len(q['options']) != len(mapping[f'Q{i}'])]
        self.assertEqual(mismatched, [1, 2, 6, 8, 11])


class PromptTests(unittest.TestCase):
    def test_six_single_leaders(self):
        outputs = set()
        for axis in AXES:
            scores = dict.fromkeys(AXES, .3)
            scores[axis] = .9
            self.assertEqual(rules.select_psychological_focus_v11(scores), ([axis], 'focused'))
            text = rules.build_psychological_prompt_v11(scores)
            self.assertNotIn('0.9', text)
            outputs.add(text)
        self.assertEqual(len(outputs), 6)

    def test_ties_boundaries_and_low_absolute_leader(self):
        scores = dict.fromkeys(AXES, .3)
        scores['nature'] = .42
        self.assertEqual(rules.select_psychological_focus_v11(scores), ([], 'balanced'))
        scores.update(nature=.9, relaxation=.86)
        self.assertEqual(len(rules.select_psychological_focus_v11(scores)[0]), 2)
        scores['planning'] = .85
        self.assertEqual(rules.select_psychological_focus_v11(scores), ([], 'balanced'))
        scores = dict.fromkeys(AXES, .01)
        scores['nature'] = .3
        self.assertEqual(rules.select_psychological_focus_v11(scores), (['nature'], 'focused'))

    def test_missing_and_invalid_scores(self):
        for value in [None, [], {}, {'nature': 1}, dict.fromkeys(AXES, True),
                      dict(zip(AXES, [float('nan'), float('inf'), -1, 2, None, 'bad']))]:
            self.assertEqual(rules.select_psychological_focus_v11(value), ([], 'insufficient'))

    def test_baseline_has_no_psychological_content(self):
        prompt = context.prepare_psychological_prompt({'travel_style_answers': 'ignored in baseline'})
        self.assertFalse(prompt.enabled)
        self.assertEqual(prompt.sql_fragment(), '')
        self.assertEqual(prompt.parameter_values(), ())

    def test_default_psychological_is_ui_only_and_does_not_trust_scores(self):
        data = {'use_psychological_cluster': True, 'travel_style_answers': [0] * 12,
                'psychological_profile': {'nature': 999},
                'matched_cluster': {'cluster_id': 'injected', 'related_places': ['INJECTED_PLACE']}}
        prompt = context.prepare_psychological_prompt(data)
        self.assertEqual(prompt.psychological_text, rules.build_psychological_prompt_v11(
            diagnosis.calculate_psychological_profile([0] * 12)))
        self.assertFalse(prompt.legacy_cluster_included)
        self.assertEqual(prompt.cluster_text, '')
        self.assertNotIn('INJECTED', str(prompt.parameter_values()))

    def test_cluster_auxiliary_is_explicit_and_never_top_places(self):
        data = {'use_psychological_cluster': True, 'travel_style_answers': [0] * 12,
                'allow_unreviewed_legacy_cluster': True}
        prompt = context.prepare_psychological_prompt(data)
        self.assertTrue(prompt.legacy_cluster_included)
        match = legacy.match_travel_cluster(data['travel_style_answers'])
        self.assertEqual(prompt.cluster_text, rules.build_matched_cluster_prompt_v11(match))
        for value in [match['cluster_id'], match['cluster_name'], str(match['similarity'])]:
            self.assertNotIn(value, prompt.cluster_text)
        for place in match['related_places']:
            self.assertNotIn(place['place'], prompt.cluster_text)

    def test_explicit_requests_and_format_have_priority(self):
        prompt = context.prepare_psychological_prompt({'use_psychological_cluster': True, 'travel_style_answers': [0] * 12})
        self.assertIn('今回の明確な希望と条件を優先', prompt.psychological_text)
        self.assertIn('既存の安全・事実・施設名の制約', prompt.sql_fragment())
        self.assertIn('分類の内部名称・ID・六軸の数値・分類スコアは出力せず', prompt.sql_fragment())
        self.assertIn('既存の見出し構成', prompt.sql_fragment())

    def test_bad_flags_and_marker_fail_explicitly(self):
        for data in [{'use_psychological_cluster': 'false'}, {'use_psychological_cluster': 1},
                     {'use_psychological_cluster': True},
                     {'use_psychological_cluster': True, 'allow_unreviewed_legacy_cluster': 'true'}]:
            with self.assertRaises(ValueError):
                context.prepare_psychological_prompt(data)
        for query in ['', context.PSYCH_SQL_MARKER * 2]:
            with self.assertRaises(ValueError):
                context.apply_psychological_prompt(query, context.PsychologicalPrompt())


if __name__ == '__main__':
    unittest.main()
