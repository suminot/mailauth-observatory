# 月次計測 2026-12（us-all-listed）

- 母集団: `us-all-listed`
- 状態: **partial**
- 集計時刻: 2026-12-04T22:39:07+00:00
- 警告: 25 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 6029 | 5230 | 0 | 43 | 905.793 |
| p2_candidates ドメイン候補生成 | partial | 5230 | 5175 | 18 | 55 | 4795.254 |
| p3_domains メールドメイン確定 | partial | 25882 | 11193 | 432 | 14689 | 3890.39 |
| p4_measure DNS計測 | success | 10968 | 654 | 0 | 10378 | 251.392 |
| p5_parse パース | success | 582123 | 11193 | 0 | 0 | 926.828 |
| p6_infer 推察 | success | 11193 | 40933 | 0 | 0 | 8.395 |
| p7_aggregate 集計 | success | 11193 | 13 | 0 | 0 | 3.388 |
| p8_publish 公開 | success | 775 | 3149 | 0 | 0 | 0.217 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 5230 | 5230 | 0 |
| p2_candidates | p3_domains | 5175 | 25882 | 20707 |
| p3_domains | p4_measure | 11193 | 10968 | -225 |
| p4_measure | p5_parse | 654 | 582123 | 581469 |
| p5_parse | p6_infer | 11193 | 11193 | 0 |
| p6_infer | p7_aggregate | 40933 | 11193 | -29740 |
| p7_aggregate | p8_publish | 13 | 775 | 762 |

## P1 の起点ドメインの内訳

- `wikidata_identity`: bindings 4,300・key_count 3,736・unusable_keys 4・conflicts 405・dropped_ambiguous 0・website 3,499・lei 2,214・cik_count 3,736

## 警告

### p1_population

- `NON_OPERATING_EXCLUDED` ×799: 事業会社でないもの（SPAC・ファンド・ETF）を母集団から外した。**「測れなかった」ではなく「測らないと決めた」**。名前と理由は excluded_entities.parquet に残し、公開する
- `WIKIDATA_NAME_MISMATCH` ×141: ticker で鍵は当たったが社名が一致しない項目を 141 件使わなかった。**別の会社のサイトを紐づけないための歯止めである。**多すぎるなら鍵か国の絞り込みを見直すこと
- `INDUSTRY_NOT_PROVIDED` ×51: 一次情報（SEC）に業種が入っていない企業がある。**写像を足しても直らない。** ファンド・投資信託や ADR の提出者で、SEC 側に業種が無いか 0000 / 8880 が入っている

### p2_candidates

- `SHARED_RUA_DOMAIN_DROPPED` ×7: 複数企業の rua 宛先になっているドメインを候補から落とした。**第三者のレポート処理サービスを企業のドメインとして計測しない。** ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に、本当にグループ共用なら configs/domains/manual_domains.csv に足すこと
- `SUBDOMAIN_LIMIT_REACHED` ×169: 1社あたりのサブドメイン上限 20 を超えた分を捨てた。**apex の枠は減っていない**
- `DOMAIN_SHARED_BY_ENTITIES` ×64: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×263: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる

### p4_measure

- `RESUMED_FROM_EXISTING_BRONZE` ×10378: 同じ run の bronze に 10378 ドメインぶんが既にあったため測り直していない。**「観測していない」のではなく「前回の実行で観測済み」である**
- `TOPPED_UP_NEW_QUERY_TYPES`: 測り終えた 1 ドメインに、後から計画に足した種類の問い合わせだけを引いて足した（測り直してはいない）
- `BRONZE_APPENDED_TO_EXISTING` ×16: 同じ run に既存の bronze があったため、上書きせず新しいパートに追記した（bronze は不変・追記のみ）。--resume なので、既に測り終えたドメインは測り直していない
- `WILDCARD_DNS` ×7: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある

### p5_parse

- `BRONZE_OUTSIDE_MEASURED_SET` ×63: 同じ run の bronze に、いまの P3 が計測対象にしていないドメインがあった（前の試行の残り）。facts に入れていない
- `DKIM_WILDCARD_SUSPECT` ×97: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED` ×4: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE` ×28: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MTA_STS_MX_MISMATCH` ×5: MTA-STS のポリシーの mx に、実際の MX が入っていない。**enforce なら、対応している送り手からのメールが届かない**
- `MX_UNREACHABLE` ×129: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED` ×3: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `NO_INFERENCE_RATE_HIGH` ×2326: 推定が付かないドメインが 20.8% で受け入れ基準（20% 未満）を超えている。unknown_mx_hosts から辞書を拡充する
- `UNKNOWN_MX_HOSTS` ×100: 辞書に無い MX ホストが 390 種、1723 ドメインぶんある。**一覧に出しているのは上位 100 種まで**で、ほかに 290 種（429 ドメイン）が載っていない。**自社ドメイン配下の MX 809 ドメイン（403 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 206 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×8517: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 7761件、self_hosted_mx 403件、spf_flattened 353件、tenant_placeholder_mx 2件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×51: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×303: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_OTHER_POPULATIONS_KEPT` ×228: 同じ月の gold にあった他の母集団の行を残した: jp-all-listed, jp-all-listed-group, jp-nikkei225, jp-nikkei225-group

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

