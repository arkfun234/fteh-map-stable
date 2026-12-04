# Legacy Cluster 兼容资产：待语义审核

这五份JSON从旧研究系统的实际工作区原字节复制，未修改任何标签、权重、簇中心或历史实验记录。

- 映射版本：`legacy_positional_q12_psych144_v1`
- 审核状态：`pending_semantic_review`
- 算法入口：`src/travel_cluster_matcher_legacy.py`（与旧模块原字节相同）
- 推荐的严格校验入口：`psychological_context.analyze_travel_style(answers)`
- 资产SHA-256与旧结果基准：`tests/fixtures/psych_v11_legacy_reference.json`
- 完整审计：[12问和144权重审计](../../docs/PSYCH_V11_MAPPING_AUDIT.md)

当前UI有43个选项，映射有48个槽位。存在明确语义冲突；数值兼容不等于研究效度已验证。UI六轴来自独立的选项权重，不使用本目录的标签映射。

默认V1.1 Prompt仅使用UI六轴。只有显式设置 `allow_unreviewed_legacy_cluster=True` 时才把legacy簇特性作为辅助风格；这不是审核通过标记。簇代表地点不进入Prompt，也不替代新版FTEH的Grounding或住宿数据。
