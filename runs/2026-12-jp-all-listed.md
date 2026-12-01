# 月次計測 2026-12（jp-all-listed）

- 母集団: `jp-all-listed`
- 状態: **partial**
- 集計時刻: 2026-12-01T22:59:43+00:00
- 警告: 24 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 11470 | 3811 | 0 | 7670 | 73.432 |
| p2_candidates ドメイン候補生成 | partial | 3811 | 3793 | 1738 | 18 | 10454.399 |
| p3_domains メールドメイン確定 | partial | 14964 | 7081 | 160 | 7883 | 2272.607 |
| p4_measure DNS計測 | success | 7038 | 558 | 0 | 6503 | 191.68 |
| p5_parse パース | success | 406890 | 7081 | 0 | 0 | 403.802 |
| p6_infer 推察 | success | 7081 | 20205 | 0 | 0 | 5.895 |
| p7_aggregate 集計 | success | 7081 | 25 | 0 | 0 | 2.298 |
| p8_publish 公開 | success | 597 | 1195 | 0 | 0 | 0.182 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 3811 | 3811 | 0 |
| p2_candidates | p3_domains | 3793 | 14964 | 11171 |
| p3_domains | p4_measure | 7081 | 7038 | -43 |
| p4_measure | p5_parse | 558 | 406890 | 406332 |
| p5_parse | p6_infer | 7081 | 7081 | 0 |
| p6_infer | p7_aggregate | 20205 | 7081 | -13124 |
| p7_aggregate | p8_publish | 25 | 597 | 572 |

## P1 の起点ドメインの内訳

- `co_jp_homepage`: attempted 3・no_english_name 0・from_kana 1・found_from_kana 0・core_too_short 0・no_guess_exists 0・page_unreachable 3・name_not_on_page 0・found 0・found_by_cert_org 0・cert_lookups 2・found_other_tld 0・meta_refresh_followed 0・dns_queries 18・pages_fetched 12・cache_hit 50・missing_before 53・filled 25・still_missing 28
- `wikidata_identity`: bindings 90,661・key_count 87,817・unusable_keys 0・conflicts 700・dropped_ambiguous 0・website 32,979・lei 636・missing_before 1,818・filled 1,204・lei_filled 60・still_missing 614

## 警告

### p1_population

- `ENRICH_SKIPPED_HOUJIN_BANGOU`: MAILAUTH_HOUJIN_BANGOU_APP_ID が未設定のため商号・所在地の裏取りをしていない
- `WIKIDATA_NAME_MISMATCH` ×3: securities_code で鍵は当たったが社名が一致しない項目を 3 件使わなかった。**別の会社のサイトを紐づけないための歯止めである。**多すぎるなら鍵か国の絞り込みを見直すこと

### p2_candidates

- `SHARED_RUA_DOMAIN_DROPPED`: 複数企業の rua 宛先になっているドメインを候補から落とした。**第三者のレポート処理サービスを企業のドメインとして計測しない。** ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に、本当にグループ共用なら configs/domains/manual_domains.csv に足すこと
- `SUBDOMAIN_LIMIT_REACHED` ×15: 1社あたりのサブドメイン上限 20 を超えた分を捨てた。**apex の枠は減っていない**
- `DOMAIN_SHARED_BY_ENTITIES` ×17: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×168: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる
- `CT_FETCH_BUDGET_SPENT` ×1667: CT を取りにいく持ち時間（ct.fetch_budget_minutes）を使い切り、1667 件の起点ドメインはキャッシュに無いまま進めた。**この月の CT 由来の候補はその分欠けている。** 積み残しに書いたので、月のあいだに ct-backfill が取り、同じ run_id の流し直しで使われる

### p4_measure

- `RESUMED_FROM_EXISTING_BRONZE` ×6503: 同じ run の bronze に 6503 ドメインぶんが既にあったため測り直していない。**「観測していない」のではなく「前回の実行で観測済み」である**
- `BRONZE_APPENDED_TO_EXISTING` ×9: 同じ run に既存の bronze があったため、上書きせず新しいパートに追記した（bronze は不変・追記のみ）。--resume なので、既に測り終えたドメインは測り直していない
- `WILDCARD_DNS` ×6: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある

### p5_parse

- `BRONZE_OUTSIDE_MEASURED_SET` ×23: 同じ run の bronze に、いまの P3 が計測対象にしていないドメインがあった（前の試行の残り）。facts に入れていない
- `DKIM_WILDCARD_SUSPECT` ×33: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED`: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE` ×2: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MTA_STS_MX_MISMATCH`: MTA-STS のポリシーの mx に、実際の MX が入っていない。**enforce なら、対応している送り手からのメールが届かない**
- `MX_UNREACHABLE` ×51: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED` ×2: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `NO_INFERENCE_RATE_HIGH` ×1558: 推定が付かないドメインが 22.0% で受け入れ基準（20% 未満）を超えている。unknown_mx_hosts から辞書を拡充する
- `UNKNOWN_MX_HOSTS` ×100: 辞書に無い MX ホストが 244 種、605 ドメインぶんある。**一覧に出しているのは上位 100 種まで**で、ほかに 144 種（157 ドメイン）が載っていない。**自社ドメイン配下の MX 1270 ドメイン（1013 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 72 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×5299: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 4221件、self_hosted_mx 1029件、spf_flattened 49件、tenant_placeholder_mx 6件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `CELL_SUPPRESSED` ×2: 秘匿セルが1つだけだと合計から逆算できるため、次に小さいセル 7（n=5）も秘匿した（2次秘匿）
- `DOMAINS_UNOBSERVED` ×1095: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_FROM_DEGRADED_RUN`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）が、既にある gold より分母が小さくならないので書いた。CT 由来の候補はキャッシュにあった分だけである

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

