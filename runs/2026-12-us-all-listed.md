# 月次計測 2026-12（us-all-listed）

- 母集団: `us-all-listed`
- 状態: **failed**
- 集計時刻: 2026-12-04T18:04:08+00:00
- 警告: 18 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 6029 | 5230 | 0 | 43 | 837.152 |
| p2_candidates ドメイン候補生成 | failed | 5230 | 0 | 0 | 0 | 2469.004 |
| p3_domains メールドメイン確定 | partial | 24326 | 10568 | 374 | 13758 | 3668.572 |
| p4_measure DNS計測 | success | 10351 | 1 | 0 | 10377 | 22.519 |
| p5_parse パース | success | 563755 | 10568 | 0 | 0 | 886.836 |
| p6_infer 推察 | success | 10568 | 39762 | 0 | 0 | 10.116 |
| p7_aggregate 集計 | success | 10568 | 13 | 0 | 0 | 3.667 |
| p8_publish 公開 | success | 773 | 3145 | 0 | 0 | 0.221 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 5230 | 5230 | 0 |
| p2_candidates | p3_domains | 0 | 24326 | 24326 |
| p3_domains | p4_measure | 10568 | 10351 | -217 |
| p4_measure | p5_parse | 1 | 563755 | 563754 |
| p5_parse | p6_infer | 10568 | 10568 | 0 |
| p6_infer | p7_aggregate | 39762 | 10568 | -29194 |
| p7_aggregate | p8_publish | 13 | 773 | 760 |

## P1 の起点ドメインの内訳

- `wikidata_identity`: bindings 4,300・key_count 3,736・unusable_keys 4・conflicts 405・dropped_ambiguous 0・website 3,499・lei 2,214・cik_count 3,736

## 警告

### p1_population

- `NON_OPERATING_EXCLUDED` ×799: 事業会社でないもの（SPAC・ファンド・ETF）を母集団から外した。**「測れなかった」ではなく「測らないと決めた」**。名前と理由は excluded_entities.parquet に残し、公開する
- `WIKIDATA_NAME_MISMATCH` ×141: ticker で鍵は当たったが社名が一致しない項目を 141 件使わなかった。**別の会社のサイトを紐づけないための歯止めである。**多すぎるなら鍵か国の絞り込みを見直すこと
- `INDUSTRY_NOT_PROVIDED` ×51: 一次情報（SEC）に業種が入っていない企業がある。**写像を足しても直らない。** ファンド・投資信託や ADR の提出者で、SEC 側に業種が無いか 0000 / 8880 が入っている

### p4_measure

- `RESUMED_FROM_EXISTING_BRONZE` ×10377: 同じ run の bronze に 10377 ドメインぶんが既にあったため測り直していない。**「観測していない」のではなく「前回の実行で観測済み」である**
- `BRONZE_APPENDED_TO_EXISTING` ×15: 同じ run に既存の bronze があったため、上書きせず新しいパートに追記した（bronze は不変・追記のみ）。--resume なので、既に測り終えたドメインは測り直していない

### p5_parse

- `BRONZE_OUTSIDE_MEASURED_SET` ×27: 同じ run の bronze に、いまの P3 が計測対象にしていないドメインがあった（前の試行の残り）。facts に入れていない
- `DKIM_WILDCARD_SUSPECT` ×90: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED` ×4: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE` ×28: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MTA_STS_MX_MISMATCH` ×5: MTA-STS のポリシーの mx に、実際の MX が入っていない。**enforce なら、対応している送り手からのメールが届かない**
- `MX_UNREACHABLE` ×119: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED` ×3: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `UNKNOWN_MX_HOSTS` ×100: 辞書に無い MX ホストが 368 種、1615 ドメインぶんある。**一覧に出しているのは上位 100 種まで**で、ほかに 268 種（394 ドメイン）が載っていない。**自社ドメイン配下の MX 775 ドメイン（383 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 192 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×7916: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 7205件、self_hosted_mx 380件、spf_flattened 331件、tenant_placeholder_mx 2件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×51: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×826: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_OTHER_POPULATIONS_KEPT` ×228: 同じ月の gold にあった他の母集団の行を残した: jp-all-listed, jp-all-listed-group, jp-nikkei225, jp-nikkei225-group

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要


## 失敗した工程

- **p2_candidates**: EOFError: EOF
