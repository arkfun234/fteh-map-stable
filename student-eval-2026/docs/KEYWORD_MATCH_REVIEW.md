# スポット検索の加点（keyword_match）見直し: 経緯と結果

作成日: 2026-11-13　対象ブランチ: `feature/keyword-match-scale`（`student-eval-2026` 744c36f4 から分岐）

本番 `fukui-tourism-evaluation-3flash` には未反映。本ブランチはマージ・デプロイしていない（push のみ）。
環境変数を設定しないときの動作は現行と完全に同一（BigQuery に送る SQL がバイト単位で一致することを確認済み）。

## 0. 動機

`src/registered_user_recommender.py` のスポット検索 SQL には、名前に 恐竜博物館・東尋坊・永平寺・水族館 を含むスポットへの
固定加点 3.0 がある。類似度の項の差は最大 0.8 程度なので、加点の段が並び順をほぼ決めている疑いがあった。
加点を環境変数で切り替えられるようにし、3 条件（現行 / 固定加点なし / 固定加点なし + 倍率 0.2）を同一要望セットで比較した。

## 1. Step 0: 現状（環境変数化前の SQL。既定値では現在も同一）

### 1.1 並び順の式と LIMIT

スポットと観光客の声は UNION 後に同じ式で順位付けされる（`cosine_similarity` 列は名前に反して `ML.DISTANCE(..., 'COSINE')` の
**距離**。0.8 未満のみ候補。したがって `1 - cosine_similarity` の候補間の差は 0.8 弱）。

```sql
ranked_data AS (
    SELECT *,
        ROW_NUMBER() OVER (PARTITION BY data_type ORDER BY (keyword_match + (1 - cosine_similarity)) DESC) as rank_within_type,
        ROW_NUMBER() OVER (                       ORDER BY (keyword_match + (1 - cosine_similarity)) DESC) as rank
    FROM combined_data
),
top_recommendations AS (
    (SELECT * FROM ranked_data WHERE data_type = 'spot'   AND rank_within_type <= 25)
    UNION ALL
    (SELECT * FROM ranked_data WHERE data_type = 'survey' AND rank_within_type <= 25)
    ORDER BY rank LIMIT 50
),
final_recommendations AS (
    (SELECT *, 'A' as sort_key FROM top_recommendations WHERE data_type = 'spot'   LIMIT 20)
    UNION ALL
    (SELECT *, 'B' as sort_key FROM top_recommendations WHERE data_type = 'survey' LIMIT 30)
),
```

参考情報とプロンプト本文は `ORDER BY sort_key, rank` で、スポット最大 20 件、声は最大 25 件（30 の LIMIT は 25 件制限の後なので実質 25）。
`final_recommendations` のスポット側 `LIMIT 20` には ORDER BY が無く、25 件中どの 20 件が残るかは SQL 上は保証されない
（§3.4 で実測。33 生成すべて rank 順の上位 20 件と順序まで一致した。修正は未決）。

### 1.2 スポット側の加点（embedded_spot.keyword_match）

順序つきの CASE。上の行が優先される。

```sql
CASE
    -- プロモーション系コンテンツは大幅に減点
    WHEN spot.name LIKE '%おもてなし特集%' OR spot.name LIKE '%ボランティアガイド%' OR
         spot.name LIKE '%保存会%' OR spot.name LIKE '%おせっ会%' OR spot.name LIKE '%盛り上げ隊%' THEN -5.0
    -- 主要観光地は優先
    WHEN spot.name LIKE '%恐竜博物館%' THEN 3.0
    WHEN spot.name LIKE '%東尋坊%' THEN 3.0
    WHEN spot.name LIKE '%永平寺%' THEN 3.0
    WHEN spot.name LIKE '%水族館%' THEN 3.0
    -- 食事関連の希望がある場合
    WHEN @travel_preferences LIKE '%食%' AND (
        LOWER(spot.name) LIKE '%食%' OR LOWER(spot.name) LIKE '%料理%' OR LOWER(spot.name) LIKE '%グルメ%' OR
        LOWER(spot.name) LIKE '%そば%' OR LOWER(spot.description) LIKE '%美味%' OR LOWER(spot.description) LIKE '%名物%'
    ) THEN 1.5
    -- 温泉・宿泊関連
    WHEN @companions LIKE '%夫婦%' AND (
        spot.name LIKE '%温泉%' OR spot.area LIKE '%あわら%' OR spot.description LIKE '%宿%'
    ) THEN 1.2
    -- その他の観光スポット
    ELSE 0.5
END as keyword_match
```

- WHERE 句でもプロモーション系 5 語は距離 0.3 未満でない限り除外されるため、-5.0 が実際に効くのは距離 0.3 未満で通過した場合だけ。
- 固定加点 3.0 の 4 行は要望・属性を一切見ない。距離 0.8 未満に入れば「その他 0.5」との差 2.5 が付き、類似度の差（0.8 弱）では逆転できない。
- `@travel_preferences` は「希望旅行月: …\n要望」の連結文字列。「1泊2**食**」のような語でも食条件が成立する（§3.1 b_budget）。

### 1.3 固定加点の対象（embeddings_spot 932 件中 16 件）

大本山永平寺 / 福井県立恐竜博物館 / 越前松島水族館 / 東尋坊 / 野外恐竜博物館 / 永平寺温泉 禅の里 / 永平寺親禅の宿 柏樹關 /
レンタサイクル-永平寺町-えちぜん鉄道 永平寺口駅 / 永平寺緑の村ふれあいセンター / 永平寺町観光ボランティアガイドの会 /
永平寺町観光案内所 / 永平寺町魅力発信交流施設えい坊館 / 永平寺ダム / 永平寺参ろーど / えちぜん鉄道永平寺口駅 / 東尋坊 正太楼

うち 永平寺町観光ボランティアガイドの会 はプロモーション条件（ボランティアガイド）で WHERE 除外されるため、実質 15 件。
この 15 件は、比較した 11 要望すべてで距離 0.8 未満に入り、参考情報スポット 20 件のうち 15 件を常に占めた（§3.1）。

### 1.4 観光客の声側の加点（今回は変更しない）

```sql
CASE
    WHEN base.gender = @gender AND base.age_group = @age_group AND base.companions = @companions THEN 1.5
    WHEN base.gender = @gender AND base.age_group = @age_group THEN 1.0
    WHEN base.gender = @gender OR base.age_group = @age_group OR base.companions = @companions THEN 0.5
    ELSE 0
END as keyword_match
```

固定加点はなく属性一致のみ。声の埋め込み質問文には属性（性別・年代・同行者）が連結される。
声はスポットとは独立に選ばれるため、要望と無関係なエリア（「大本山 永平寺 エリア」等）の声が入り得る（§5）。

## 2. Step 1・2: 環境変数化とテスト（コミット 27936af1）

| 環境変数 | 既定 | 動作 |
|---|---|---|
| `FIXED_SPOT_BOOST` | 3.0 | 固定加点 4 行の値。**0 以下のときは 4 行の WHEN 自体（コメント行含む）を SQL から外し**、後続の条件に落とす（0.0 を返すと「その他 0.5」より下がるため） |
| `KEYWORD_MATCH_SCALE` | 1.0 | 正の加点（固定加点・1.5・1.2・0.5）に掛ける倍率。-5.0 と観光客の声側には掛けない。**0 は有効**（2026-11-16 変更。正の加点がすべて 0.0 になり、スポットの並び順は距離だけで決まる。CASE の条件・-5.0・WHERE の除外条件は変えない）。負値は不正値 |

- 不正値（非数・NaN/inf・倍率の負値）は WARNING を出して既定値に戻す（`get_gemini_config` と同じ流儀）。空文字は未設定扱い。
- 実装: `get_keyword_match_config()` / `apply_keyword_match_config()`（プレースホルダ `__FIXED_SPOT_BOOST_ROWS__` 行と
  `__KM_FOOD__` / `__KM_COUPLE_ONSEN__` / `__KM_OTHER__`）。既定値で組み立てた SQL は環境変数化前とバイト単位で同一。
- ログ: 参考情報に入ったスポット各件を 1 行 JSON `spot_ref`（name / keyword_match / distance / rank は SQL の実値、
  matched_rule は Python で CASE を再現、fixed_target）で記録し、再現した規則の点数と SQL 値が合わなければ WARNING。
  要望ごとに `spot_ref_summary`（件数・規則別・rank 列・不一致数）。33 生成で不一致 0。
- 結果 dict に `spot_refs` / `keyword_match_config` を追加（比較ハーネス用。表示には影響しない）。
- テスト `src/tests/test_keyword_match_scale.py`（pytest 不要）: 既定 SQL の同一性（CASE ブロックのリテラル一致）・4 行の消去・
  倍率・不正値・条件再現と照合の 7 本。既存 4 本と合わせ 11 本合格。

## 3. Step 3: 3 条件の比較（コミット 9360cbad、2026-11-13 実行）

`src/tools/compare_models.py --boost/--scale` で `tools/compare_requests.json` の 11 要望（a〜j。ペット要望は d_pet と e_pet の 2 件）を
`gemini_model_3_8_flash` × LOW で各 1 回生成。出力 `src/tools/compare_out_km/`（git 管理外）、集計 `tools/compare_keyword_match_summary.py`。
BigQuery は SELECT のみ（評価テーブルには書かない）。

- A: 現行（FIXED_SPOT_BOOST=3.0, KEYWORD_MATCH_SCALE=1.0）
- B: FIXED_SPOT_BOOST=0
- C: FIXED_SPOT_BOOST=0, KEYWORD_MATCH_SCALE=0.2

### 3.1 要望別の規則別件数（fixed / food / couple_onsen / other）と参考情報スポットの平均距離

| 要望 | A 規則別 | A 距離 | B 規則別 | B 距離 | C 規則別 | C 距離 |
|---|---|---|---|---|---|---|
| a_openair 露天風呂付き客室（40代女・夫婦） | 15/0/5/0 | 0.256 | 0/0/20/0 | 0.193 | 0/0/20/0 | 0.193 |
| b_budget 1泊2食2万円（50代男・夫婦） | 15/5/0/0 | 0.274 | 0/20/0/0 | 0.269 | 0/14/6/0 | 0.248 |
| c_barrierfree（60代女・夫婦） | 15/0/5/0 | 0.260 | 0/0/20/0 | 0.214 | 0/0/20/0 | 0.214 |
| d_pet（40代女・家族） | 15/0/0/5 | 0.270 | 0/0/0/20 | 0.225 | 0/0/0/20 | 0.225 |
| d_villa 一棟貸し（30代男・友人） | 15/0/0/5 | 0.256 | 0/0/0/20 | 0.207 | 0/0/0/20 | 0.207 |
| e_pet（40代女・家族） | 15/0/0/5 | 0.270 | 0/0/0/20 | 0.223 | 0/0/0/20 | 0.223 |
| f_dino_family 恐竜（30代女・子供あり） | 15/0/0/5 | 0.257 | 0/0/0/20 | 0.201 | 0/0/0/20 | 0.201 |
| g_seafood_solo 海鮮（50代男・一人） | 15/0/0/5 | 0.238 | 0/0/0/20 | 0.173 | 0/0/0/20 | 0.173 |
| h_history 永平寺・一乗谷（60代男・夫婦） | 15/0/5/0 | 0.199 | 0/0/20/0 | 0.185 | 0/0/20/0 | 0.185 |
| i_sea_friends 海と絶景（20代女・友人） | 15/0/0/5 | 0.254 | 0/0/0/20 | 0.191 | 0/0/0/20 | 0.191 |
| j_awara_gourmet（40代男・家族） | 15/0/0/5 | 0.248 | 0/0/0/20 | 0.162 | 0/0/0/20 | 0.162 |
| **平均** | | **0.253** | | **0.204** | | **0.202** |

- A では全 11 要望で固定加点対象が 15/20 件。固定加点以外の 5 件の平均距離は全要望で固定加点 15 件より小さい
  （例: a_openair 0.178 対 0.282）。要望に近いスポットが押し出されている。
- b_budget の food 判定は「1泊2食」の「食」によるもので、グルメ要望ではない（§1.2）。
- B と C の 20 件は 11 要望中 10 件で完全に同一。固定加点を外すと 1 要望内のスポットはほぼ単一の規則に落ち、加点が定数となって
  並び順は距離だけで決まる。倍率が効いたのは food と couple_onsen が混在した b_budget だけ（差 0.3 が 0.06 に縮み、近い宿 6 件が入った）。
- 固定加点対象で B/C にも残ったのは、要望に関係する 6 件のみ: 恐竜博物館・野外恐竜博物館・東尋坊 正太楼（f_dino_family）、
  柏樹關・禅の里（h_history）、柏樹關（d_villa）。要望に関係する対象スポットは固定加点が無くても距離で入る。

### 3.2 異なる要望どうしのスポット集合の重なり（55 ペアの平均 Jaccard）

| 条件 | 平均 Jaccard |
|---|---|
| A 現行 | 0.637 |
| B boost=0 | 0.154 |
| C boost=0, scale=0.2 | 0.167 |

### 3.3 生成プランに登場した参考情報スポット（抜粋）

| 要望 | A 現行 | B boost=0 |
|---|---|---|
| a_openair | 大本山永平寺, 東尋坊, 越前松島水族館, あわら温泉街, べにや | 清風荘, べにや, 割烹旅館 越前満月 |
| d_pet | 大本山永平寺, 永平寺参ろーど, 東尋坊, 十楽の森, レインボーマリン | 十楽の森, レインボーマリン |
| d_villa | 大本山永平寺, 永平寺参ろーど, 永平寺口駅, 民宿 陣屋 | 民宿 陣屋 |
| g_seafood_solo | 大本山永平寺, えい坊館, 越前松島水族館, 東尋坊 | あわら温泉街, 海 |
| h_history | 大本山永平寺, 柏樹關, 永平寺参ろーど, 永平寺口駅, えい坊館, 民宿 陣屋 | 民宿 陣屋, 柏樹關, 禅の里, 丹巌洞, 安養寺 |
| i_sea_friends | 越前松島水族館, 東尋坊 | 福井マンテンホテル駅前, 越廼海水浴場, ホテル割烹石丸 |
| j_awara_gourmet | 越前松島水族館, 東尋坊, あわら温泉街 | あわら温泉街, 満喫チケット, つるや, 芦湯, 長谷川, 湯けむり横丁 |

A では ペット・一棟貸し・海鮮・海と絶景 の要望でも 永平寺・東尋坊・水族館 がプランに入り、B/C ではそれらが消えて要望に沿うスポットに置き換わった。
全要望・全条件の一覧は `src/tools/compare_out_km/summary_km.csv`。

### 3.4 宿泊ガードと順序の確認（各条件 11 生成）

| 項目 | A | B | C |
|---|---|---|---|
| 創作引用削除 | 0 | 0 | 0 |
| リスト外ブロック削除 | 0 | 0 | 0 |
| 一覧外名称（in_spots=False） | 0 | 0 | 0 |
| final20_is_top20_by_rank が False | 0 | 0 | 0 |
| keyword_match 照合の不一致 WARNING | 0 | 0 | 0 |
| 生成エラー | 0 | 0 | 0 |

ログの `Error processing item: argument of type 'NoneType' is not iterable`（70 行）は元コードの画像抽出処理が spot_name の無い
観光客の声を処理する際の既存のもので、今回の変更とは無関係。

### 3.5 判断（2026-11-13）

**B（FIXED_SPOT_BOOST=0）を採用候補とする。** 平均距離 0.253→0.204、要望間の重なり 0.637→0.154、ガードの悪化なし。
C の追加効果は b_budget 1 件に限られ、固定加点を外した後では倍率調整はほとんど意味を持たない。

## 4. 診断 3: 条件 D（純粋に距離順）と B の比較（検索のみ、コミット 41538c88）

この時点では KEYWORD_MATCH_SCALE=0 は不正値（既定に戻る）だったので、`src/tools/diag_spot_ranking.py` で実現した
（2026-11-16 に 0 を有効な値に変更。同ツールの条件 Z = `FIXED_SPOT_BOOST=0, KEYWORD_MATCH_SCALE=0` が環境変数だけで同じ並びを作る）。recommender が組み立てる SQL を
捕捉して ML.GENERATE_TEXT 以降を切り落とし、スポット上位 25 件だけを実行する（埋め込みは走るが生成は走らない）。
D は FIXED_SPOT_BOOST=0 の SQL の `) THEN 1.5` と `) THEN 1.2` を `) THEN 0.5` に置換（-5.0 はそのまま）。
取り直した B の 20 件は §3 で記録した B と 11 要望すべてで一致（再現性を確認）。

| 要望 | B 平均距離 | D 平均距離 | B→D 入替件数 |
|---|---|---|---|
| a_openair | 0.193 | 0.192 | 3 |
| b_budget | 0.269 | 0.224 | 19 |
| c_barrierfree | 0.214 | 0.213 | 2 |
| d_pet / d_villa / e_pet / f_dino_family / g_seafood_solo / i_sea_friends / j_awara_gourmet | 同 | 同 | 0 |
| h_history | 0.185 | 0.174 | 11 |

- 11 要望中 7 件は B と D が完全に同一（全スポットが単一の規則）。
- b_budget: B の「食」判定 19 件（若狭の海水浴場・そば処・料理旅館など）が、D ではあわら温泉の宿・福井市内のホテル群に置き換わった。
- h_history: B の夫婦×宿条件（1.2）で入っていた あわら温泉街・ホテル八木・神明苑 など宿 11 件が抜け、
  大本山永平寺・永平寺参ろーど・明通寺・萬徳寺・西福寺・寺町通り・戌山城址 など歴史スポットが入った。要望への対応は D のほうが良い。
- 固定加点を外した後に残る差は「夫婦×宿 1.2」「食 1.5」が要望と無関係に宿・食スポットを押し上げる場合に限られる。

## 5. 診断 4: B/C で参考情報スポット名に無いのに本文に出た「永平寺」「東尋坊」の出どころ

プロンプトを 指示文 / 旅行の希望 / 人気訪問先 / 宿泊施設情報 / 公式スポット / 観光客の声 に分けて語の出現を調べた。

| 条件 | 要望 | 語 | 本文回数 | 人気訪問先 | 宿泊施設情報 | 観光客の声 | 公式スポット |
|---|---|---|---|---|---|---|---|
| B | a_openair | 永平寺 | 4 | なし | なし | ○ 「大本山 永平寺 エリア」の声を引用 | エリア名のみ |
| B | d_pet | 永平寺 | 5 | なし | ○ 柏樹關 | ○ エリア名 | エリア名 |
| B | d_villa | 永平寺 | 5 | なし | ○ 柏樹關 | ○ 声を引用 | ○ 柏樹關は参考情報にあり |
| B | g_seafood_solo | 永平寺 | 7 | なし | なし | ○ 声を引用 | エリア名のみ |
| B | h_history | 永平寺 | 13 | ○ | ○ | ○ | ○（要望そのもの） |
| B | i_sea_friends | 東尋坊 | 6 | なし | ○ モリスリゾート東尋坊・三国オーシャンリゾート | ○ 「東尋坊 エリア」の声を引用 | なし |
| C | a_openair | 永平寺 | 8 | なし | なし | ○ 声を引用 | エリア名のみ |
| C | b_budget | 永平寺 | 4 | なし | ○ 柏樹關 | ○ 声を引用 | エリア名 |
| C | b_budget | 東尋坊 | 1 | なし | ○ 2 施設 | なし | なし |
| C | d_villa | 永平寺 | 7 | なし | ○ 柏樹關 | ○ | ○ 柏樹關は参考情報にあり |
| C | g_seafood_solo | 永平寺 | 7 | なし | なし | ○ 声を引用 | エリア名のみ |
| C | g_seafood_solo | 東尋坊 | 3 | なし | ○ 三国オーシャンリゾート | なし | ○ 宿の説明「東尋坊から車で5分」・バス「東尋坊行き」 |
| C | h_history | 永平寺 | 15 | ○ | ○ | ○ | ○ |
| C | i_sea_friends | 東尋坊 | 6 | なし | ○ 2 施設 | ○ 声を引用 | なし |

- **人気訪問先が出どころ**なのは h_history だけ（人気訪問先を持つもう 1 件 f_dino_family の本文には両語が出ていない）。
- **最も多い出どころは観光客の声のエリア名**。声はスポットとは独立に選ばれ（§1.4）、「大本山 永平寺 エリア」「東尋坊 エリア」の声が入ると、
  モデルはその声を引用しつつ永平寺や東尋坊への訪問をプランに組み込む（a_openair、g_seafood_solo、i_sea_friends が典型）。
- **宿泊施設情報**は 永平寺親禅の宿 柏樹關 / モリスリゾート東尋坊 / 東尋坊温泉 三国オーシャンリゾート の名前として語を含む。
  b_budget（C）の東尋坊は声にも公式スポットにも無く、宿泊施設情報と指示文だけが出どころ。
- **どこにも無い**ケースは 0 件。ただし全件に共通する出どころとして**指示文そのもの**がある。指示文には
  「自然・歴史スポット（例：東尋坊、永平寺）」「紅葉：11月（永平寺、九頭竜湖）」「良い例：『永平寺門前の飲食店街で精進料理や永平寺そば』」が含まれ、
  **この良い例の文言は a_openair（B）、d_pet（B）、b_budget（C）の本文にほぼ原文どおり現れている**（指示文の例の写し）。

## 6. 未決事項

1. **D の採否**: B に加えて 食 1.5 / 夫婦×宿 1.2 も揃える（純粋に距離順）か。b_budget・h_history では D が改善したが、
   残り 9 要望では差が無い。食・宿の加点が有効に働く要望（例: 「グルメ」「温泉宿」明示）で逆に悪化しないかは未検証。
   採用する場合は環境変数（例: 規則別の値）で表現できる形にし、既定は現行と同一に保つ。
2. **指示文の例**: 「例：東尋坊、永平寺」「永平寺門前の飲食店街で精進料理や永平寺そば」などの具体名の例示が本文に写されている。
   例示を具体名の無い表現に置き換えるか、「例は書き写さない」旨を加えるかを判断する（プロンプト変更は別途の比較が必要）。
3. **観光客の声側の属性加点**: 声は要望と無関係なエリアからも入り（§5）、その声がプランの行き先を誘導している。
   声の選定にスポット側のエリアを考慮するか、エリア名を本文に使わせない指示を検討する。今回は変更していない。
4. **要望セットの拡充**: 現在の 11 要望は宿泊系に偏る（a〜e）。グルメ明示・温泉宿明示・子連れ屋内・雨天・公共交通のみ 等を加え、
   食 1.5 / 夫婦×宿 1.2 が有効に働くケースを含めて B / D を再比較する。
5. **LIMIT 20 の ORDER BY**: `final_recommendations` のスポット側に ORDER BY が無い（§1.1）。33 生成では問題が出なかったが、
   `ORDER BY rank_within_type` を付けるかは別途判断。
6. **本番反映**: B を採用する場合、Cloud Run の環境変数 `FIXED_SPOT_BOOST=0` を設定するだけで切り替えられる（コード変更不要）。
   戻す場合は環境変数を外す。テスト環境 `fukui-tourism-eval-lodging` で先に確認する。

## 7. 関連ファイル

| ファイル | 内容 |
|---|---|
| `src/registered_user_recommender.py` | 環境変数の読み取り・SQL の組み立て・spot_ref ログ |
| `src/tests/test_keyword_match_scale.py` | テスト 7 本 |
| `src/tools/compare_models.py` | 比較ハーネス（`--boost` / `--scale`、spot_refs / spot_candidates / final20_is_top20_by_rank） |
| `src/tools/compare_keyword_match_summary.py` | 3 条件の集計（規則別件数・平均距離・Jaccard・本文登場スポット・ガード） |
| `src/tools/diag_spot_ranking.py` | 検索のみの診断（B と D の比較） |
| `src/tools/compare_out_km/`, `src/tools/diag_out/` | 出力（git 管理外） |
