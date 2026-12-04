"""Reproduce the Chinese option/weight audit from frozen legacy assets.

Review judgments below are semantic reading notes, not learned corrections.
This script only writes the requested audit documents; never modifies assets.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from travel_style_diagnosis import TRAVEL_STYLE_QUESTIONS, PSYCHOLOGICAL_DIMENSION_LABELS
import travel_cluster_matcher_legacy as legacy

# One judgment per real UI option, in exact UI order. Suggested directions
# require researcher confirmation; no replacement label sets/weights are applied.
REVIEWS = [
    [
        ('部分相关', '详尽准备被映射成高密度、多点、快节奏；计划性不等于快游。', '核对已有advance_planning/information_preparedness方向，不能直接交换题号。'),
        ('冲突', '只定地点、现场决定被映射为低密度、住宿停留、慢速；没有表达灵活计划。', '审核balanced_planning/plan_flexibility方向及原问卷。'),
        ('方向一致', '少做计划、随心而行与灵活调整标签一致；未表达全部情绪含义。', '可保留为局部方向一致候选，仍需原始量表确认。'),
    ],
    [
        ('部分相关', '高效周游只部分对应efficiency；预先规划/资料准备不是本选项所问。', '审核已有schedule_density_high/multi_spot_hopping/pace_fast方向。'),
        ('部分相关', '适量且无压力与平衡有交集；机会型活动并非名所偏好。', '确认节奏、名所与灵活性的独立含义。'),
        ('冲突', '单点慢住被映射为现场决定、节奏调整、拥抱体验，缺少慢住核心。', '审核schedule_density_low/stay_based_travel/pace_slow方向。'),
    ],
    [
        ('冲突', '温泉住宿休息被映射成固定同行者、关系稳定与共识。', '核对relaxation_focus等休息方向；不得推断同行关系。'),
        ('冲突', '自然景观被映射成同伴团体、社会协调、共同决策。', '核对nature_preference方向；去除无证据的同行推断需独立审定。'),
        ('冲突', '尝试新体验被映射成灵活同行者/社交适应。', '核对已有novelty_seeking/experience_driven_choice方向。'),
        ('冲突', '地方美食被映射为独行、自主与独立决定，主体完全不同。', '核对consumption_experience方向；不能把美食当成独行。'),
    ],
    [
        ('部分相关', '容易移动/纳入日程与覆盖效率有交集，但不能推断喜爱地标名所。', '核对accessibility_priority/time_optimization方向。'),
        ('冲突', '避拥挤、安静被映射为地方文化、体验驱动、平衡信息。', '核对tranquility_seeking/low_stimulation_need方向。'),
        ('冲突', '自然/上镜景观被映射为减压休息/质量优先，未编码自然。', '核对nature_preference方向；上镜含义不能自行新增标签。'),
        ('方向一致', '未知发现与探索、开放目标、机会活动主方向一致。', '作为局部方向一致保留审核；仍非权重效度验证。'),
    ],
    [
        ('冲突', '地方美食被映射成坚持计划、抵抗变化、控制。', '审核consumption_experience等已有饮食方向。'),
        ('冲突', '按路线安排用餐被映射为弹性/条件调整/风险意识，缺少饮食和路线效率。', '由研究者确认饮食与time_optimization等方向组合。'),
        ('冲突', '景观氛围中慢食被映射为适应变化/情境灵活/平衡计划。', '审核自然、慢住、饮食三个已有方向，组合不得自动决定。'),
        ('冲突', '价格满意平衡被映射为不确定性容忍、风险接受、自发性。', '核对cost_performance_focus/value_comparison方向。'),
    ],
    [
        ('冲突', '积极探索稀有体验被映射为预先规划、信息准备、风险最小化。', '核对exploratory_behavior/novelty_seeking方向。'),
        ('冲突', '名所与小众各半被映射为结构偏好、多来源验证、管理灵活性。', '需要原问卷确定平衡经典与新奇的组合。'),
        ('冲突', '先安心游定番被映射为最少规划、现场决策、弹性结构。', '核对landmark_orientation及安全偏好，不能臆定三标签。'),
    ],
    [
        ('部分相关', '快速短距离与time_optimization相关，但前两标签推断名所取向。', '核对移动效率和可达性方向，不能将名所偏好等同短途。'),
        ('方向一致', '为好景观接受较远路程与自然取向主方向一致；标签未表达距离容忍。', '保留自然主方向候选，距离维度另请研究者确认。'),
        ('冲突', '长停留少移动被映射为消费体验、成本效益、价值寻求。', '核对stay_based_travel/pace_slow方向。'),
        ('部分相关', '现场改目的地与探索有交集，但地方文化/体验/新奇不是灵活选择本身。', '核对plan_flexibility/on_site_adjustment方向。'),
    ],
    [
        ('冲突', '变更后重整计划被映射成严格预算、最低成本、价格敏感。', '审核计划调整标签，恢复原始题号对照。'),
        ('冲突', '换到附近地点被映射成性价比/预算优化/价值比较。', '审核情境调整与移动效率，不据此推断预算。'),
        ('冲突', '接受现场变化被映射为体验投资、质量优先、愿付费。', '核对situational_flexibility/uncertainty_acceptance方向。'),
    ],
    [
        ('冲突', '自然体验被映射成官方信息依赖、权威信任、风险最小化。', '核对nature_preference；不能把兴趣解释为信息渠道。'),
        ('冲突', '历史文化被映射成多源验证、比较、计划灵活。', '核对local_culture_interest/sightseeing_priority等方向。'),
        ('冲突', '手作活动被映射成同伴评价依赖、社会认可需求、社交适应。', '核对体验方向；不推断社会认可需求。'),
        ('冲突', '市场和道之站美食被映射成低信息需求、直觉、现场调整。', '核对consumption_experience方向。'),
    ],
    [
        ('冲突', '温泉休息被映射成城市偏好、高社交、寻求互动。', '核对relaxation_focus/privacy_need等方向。'),
        ('冲突', '住宿位置配合路线被映射成混合环境/平衡/情境社交，未表达位置可达性。', '核对accessibility_priority/time_optimization方向。'),
        ('冲突', '周边饮食散步被映射成自然主导、宁静、隐私，忽略饮食散步且强加隐私。', '确认消费、散步、休闲的真实组合。'),
        ('冲突', '价格满意平衡被映射成环境中性、情境接受、适应反应。', '核对cost_performance_focus/value_seeking方向。'),
    ],
    [
        ('部分相关', '多点高效与理性规划有交集，但控制/计划遵循不表示多点密度。', '核对multi_spot_hopping/efficiency_focus方向。'),
        ('冲突', '定番与发现组合被映射成放松、减压、主观满意。', '确认覆盖经典与探索的组合；不能由本选项推断减压。'),
        ('冲突', '少点深游不意味着求新；当前新奇/拥抱体验未表达少点与深度。', '核对慢住/深度体验的既有定义，不能创造新权重。'),
    ],
    [
        ('冲突', '意外发现被映射成预先计划、计划遵循和控制。', '核对unexpected_reward_value/novelty_based_satisfaction等已有方向。'),
        ('冲突', '疗愈换心情被映射成效率、时间优化、理性评价。', '核对emotional_relaxation_value/stress_free_evaluation方向。'),
        ('部分相关', '主观满意有交集，但情绪/直觉决策不能代表美食；没有饮食标签。', '核对consumption_experience与满意评价的关系。'),
        ('冲突', '按计划完成目的地被映射成自发、无预先规划、低控制，方向相反。', '核对goal_achievement_focus/plan_success_evaluation等已有方向。'),
    ],
]


def build_audit():
    assets = legacy.load_cluster_assets()
    features = legacy.get_classification_feature_keys()
    rows = []
    active_tags = set()
    for i, question in enumerate(TRAVEL_STYLE_QUESTIONS, 1):
        assert len(REVIEWS[i - 1]) == len(question['options'])
        for j in range(4):
            tags = assets['q2psych'][f'Q{i}'][f'option_{j+1}']
            option = question['options'][j] if j < len(question['options']) else None
            status, reason, suggestion = REVIEWS[i - 1][j] if option else (
                '不可达', '映射有第4项，当前UI无此选项，不能给UI自动补造选项。', '请提供原始题干/选项对照；保持legacy记录，不用于当前UI回答。')
            if option:
                active_tags.update(tags)
            counts = dict(Counter(tags))
            vector = legacy.calc_behavior_vector_from_weights(counts)
            rows.append(dict(question_id=f'Q{i}', question=question['question'],
                option_number=j+1, zero_based_index=j, mapping_key=f'option_{j+1}',
                option_text=option['label'] if option else '（当前UI不存在）',
                ui_weights=option['weights'] if option else {}, tags=tags,
                effective_behavior_contribution={k:v for k,v in vector.items() if v},
                cluster_internal_keyword_hits={axis:sum(count*sum(word in tag.lower() for word in words)
                    for tag,count in counts.items()) for axis,words in legacy.TAG_TRAIT_KEYWORDS.items()},
                status=status, reason=reason, suggestion=suggestion))
    weight_rows = []
    for tag, weights in assets['tag_weights'].items():
        if not all(type(value) in (int,float) and math.isfinite(value) for value in weights.values()):
            raise ValueError(f'Invalid numeric weight: {tag}')
        weight_rows.append(dict(tag=tag, reachable_from_current_ui=tag in active_tags,
            effective={k:v for k,v in weights.items() if k in features},
            excluded={k:v for k,v in weights.items() if k not in features}))
    reachable_fields = {k for row in weight_rows if row['reachable_from_current_ui'] for k in row['effective']}
    return dict(status='pending_semantic_review', summary=dict(Counter(row['status'] for row in rows)),
                option_rows=rows, weight_rows=weight_rows, classification_features=features,
                reachable_tag_count=len(active_tags),
                always_zero_features_from_current_ui=sorted(set(features)-reachable_fields),
                assets_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in (ROOT/'data/travel_clusters').glob('*.json')})


def values(mapping):
    return '；'.join(f'{k}={v:g}' for k,v in mapping.items()) or '无'


def markdown(audit):
    lines = ['# Psychological V1.1：12问、标签与行为权重审计', '',
             '来源：旧研究项目实际工作区的冻结副本。以下语义判断来自题干与标签字面含义比较，不是心理测量效度证明。所有原标签和权重保持不变。', '',
             '## 结论', '',
             f"共43个UI选项、48个映射槽位。分类：{audit['summary']}。状态：`pending_semantic_review`。",
             '没有一份完整12题回答可凭局部一致项被认定为整体语义已验证；完整Cluster结果只能验证legacy数值兼容。',
             'UI六轴独立使用选项权重，标签错配不直接改变UI六轴；错配会改变行为向量和Cluster内部六轴，可能改变55:45分数、排名及胜出Cluster，不保证每次都改变胜出簇。',
             '修正建议仅指向已有标签的候选方向，不指定新三标签组合或新权重。必须由研究者提供原始12题、标签定义、选项对照和权重来源后确认。', '',
             '## 逐题逐选项审计', '',
             'UI轴缩写：P=planning，R=relaxation，E=exploration_experience，F=food_value，N=nature，T=efficiency_touring。',
             '内部轴列是此选项标签对关键词的raw命中次数，不能直接当归一化六轴相加。完整回答需要先累计再除以六轴最大值。', '']
    short = dict(zip(PSYCHOLOGICAL_DIMENSION_LABELS, 'PREFNT'))
    for i in range(1, 13):
        rows = [row for row in audit['option_rows'] if row['question_id']==f'Q{i}']
        lines.extend([f"### Q{i}：{rows[0]['question']}", '',
                      '| 选项编号 / 0基索引 / JSON键 | 实际选项 | UI权重 | 原标签 | 判断、影响与建议 |',
                      '|---|---|---|---|---|'])
        for row in rows:
            ui = values({short[k]:v for k,v in row['ui_weights'].items()})
            detail = f"**{row['status']}**：{row['reason']} 建议：{row['suggestion']}"
            lines.append(f"| {row['option_number']} / {row['zero_based_index']} / `{row['mapping_key']}` | {row['option_text']} | {ui} | {', '.join(row['tags'])} | {detail} |")
        lines.extend(['', '| 选项 | 实际24维行为贡献（非零项） | Cluster内部六轴raw命中 |', '|---|---|---|'])
        for row in rows:
            lines.append(f"| {row['option_number']} | {values(row['effective_behavior_contribution'])} | {values({short[k]:v for k,v in row['cluster_internal_keyword_hits'].items()})} |")
        lines.append('')
    lines += ['## 144标签到行为特征的完整核对', '',
              '144条标签定义全部存在、数值有限；权重生成29类字段，与Cluster53个数值字段交集并排除5个事后评价字段后，算法使用24维。下表逐一列出全部144条的有效/排除权重，不重新估计权重。',
              '被排除的字段：不便さ、満足度(商品・サービス)、満足度、エリア訪問回数、今後の来訪意向。',
              f"当前43个UI选项可达{audit['reachable_tag_count']}个不同标签；常为0的分类字段：{audit['always_zero_features_from_current_ui']}。维数仍为24，不能为消除零项而偷偷缩减。", '',
              '| 标签 | 当前UI可达 | 有效24维权重 | 已排除的权重 |', '|---|---|---|---|']
    for row in audit['weight_rows']:
        lines.append(f"| `{row['tag']}` | {'是' if row['reachable_from_current_ui'] else '否'} | {values(row['effective'])} | {values(row['excluded'])} |")
    lines += ['', '### 权重解释仍待确认', '',
              '- “有限数值、键存在、复制一致”不表示权重有经验效度；现有资料不足以证明144→行为的系数校准方法。',
              '- 例：risk_minimization排除事后字段后仍给新干线0.2；solo_travel给同行者0.9。需确认行为字段编码/尺度，不能按标签字面解释成真实出行约束。',
              '- Cluster内部关键词采用子串命中；no_preplanning会命中planning，low_control_need同时命中planning的control与relaxation的low_control。这是legacy事实，未纠正。',
              '- UI六轴中的交叉权重也保持原值。诸如慢住选项附带nature=0.3等系数是既有研究定义，不应把“代码相等”称为已确认其心理学效度。', '',
              '## 实际24个行为字段', '', '```text', *audit['classification_features'], '```', '',
              '## 修正流程', '',
              '1. 取得原始题库（含语言版本和每项ID）、144标签释义、标签到行为权重来源及Cluster字段编码。',
              '2. 逐一确认43个当前选项及5个不可达槽位。疑似Q1/Q2错位也必须逐项核实，不能整体自动换题。',
              '3. 新映射放入独立版本，保留本legacy副本和回归结果；研究者确认前不激活新映射。',
              '4. 分别记录问卷版本、映射版本、权重版本、簇资产hash；不重写历史实验数据，也不混合不同定义的结果。', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT/'docs')
    args = parser.parse_args()
    audit = build_audit()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir/'PSYCH_V11_MAPPING_AUDIT.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    (args.output_dir/'PSYCH_V11_MAPPING_AUDIT.md').write_text(markdown(audit), encoding='utf-8')
    print(json.dumps({k:v for k,v in audit.items() if k not in ('option_rows','weight_rows','assets_sha256','classification_features')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
