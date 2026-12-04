# 月次計測 2026-12（jp-all-listed-group）

- 母集団: `jp-all-listed-group`
- 状態: **partial**
- 集計時刻: 2026-12-04T18:51:40+00:00
- 警告: 18 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 1810 | 1282 | 0 | 4 | 1651.578 |
| p2_candidates ドメイン候補生成 | success | 1282 | 1282 | 0 | 0 | 406.666 |
| p3_domains メールドメイン確定 | partial | 4065 | 1579 | 22 | 2486 | 614.159 |
| p4_measure DNS計測 | success | 1547 | 2 | 0 | 1546 | 12.838 |
| p5_parse パース | success | 90576 | 1579 | 0 | 0 | 91.342 |
| p6_infer 推察 | success | 1579 | 4020 | 0 | 0 | 0.962 |
| p7_aggregate 集計 | success | 1579 | 2 | 0 | 0 | 0.525 |
| p8_publish 公開 | success | 773 | 3145 | 0 | 0 | 0.162 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 1282 | 1282 | 0 |
| p2_candidates | p3_domains | 1282 | 4065 | 2783 |
| p3_domains | p4_measure | 1579 | 1547 | -32 |
| p4_measure | p5_parse | 2 | 90576 | 90574 |
| p5_parse | p6_infer | 1579 | 1579 | 0 |
| p6_infer | p7_aggregate | 4020 | 1579 | -2441 |
| p7_aggregate | p8_publish | 2 | 773 | 771 |

## P1 の起点ドメインの内訳

- `group`: rows 9,300・found 1,810・from_wikidata 526・from_co_jp_guess 119・parent_not_listed 2・listed_company 222・listed_domain 132・duplicate_number 25・many_parents 143・group_site 4・entities 1,282
- `group_co_jp_guess`: targets 4,549・attempted 106・cache_hit 4,363・found 118・no_parent_mention 0・deferred 0・no_reading 80・gbizinfo.attempted 4,549・gbizinfo.cache_hit 4,549・gbizinfo.error 0・gbizinfo.with_reading 4,469・guesser.attempted 106・guesser.no_english_name 0・guesser.from_kana 103・guesser.found_from_kana 0・guesser.core_too_short 0・guesser.no_guess_exists 0・guesser.page_unreachable 106・guesser.name_not_on_page 0・guesser.found 0・guesser.found_by_cert_org 0・guesser.cert_lookups 0・guesser.found_other_tld 0・guesser.meta_refresh_followed 0・guesser.dns_queries 582・guesser.pages_fetched 524

## 警告

### p2_candidates

- `DOMAIN_SHARED_BY_ENTITIES` ×30: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×95: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる

### p3_domains

- `ACCEPTANCE_ENTITIES_WITHOUT_CONFIRMED`: confirmed ドメインを持たない企業が 16.7% で閾値 15.0% を超えている。手動確認の候補

### p4_measure

- `RESUMED_FROM_EXISTING_BRONZE` ×1546: 同じ run の bronze に 1546 ドメインぶんが既にあったため測り直していない。**「観測していない」のではなく「前回の実行で観測済み」である**
- `BRONZE_APPENDED_TO_EXISTING` ×6: 同じ run に既存の bronze があったため、上書きせず新しいパートに追記した（bronze は不変・追記のみ）。--resume なので、既に測り終えたドメインは測り直していない

### p5_parse

- `BRONZE_OUTSIDE_MEASURED_SET`: 同じ run の bronze に、いまの P3 が計測対象にしていないドメインがあった（前の試行の残り）。facts に入れていない
- `DKIM_WILDCARD_SUSPECT` ×5: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED` ×2: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE`: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MX_UNREACHABLE` ×12: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED` ×3: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `NO_INFERENCE_RATE_HIGH` ×349: 推定が付かないドメインが 22.1% で受け入れ基準（20% 未満）を超えている。unknown_mx_hosts から辞書を拡充する
- `UNKNOWN_MX_HOSTS` ×79: 辞書に無い MX ホストが 79 種、186 ドメインぶんある。**全部を一覧に出している。****自社ドメイン配下の MX 328 ドメイン（242 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 19 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×1242: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 957件、self_hosted_mx 282件、spf_flattened 3件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×1506: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×289: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_OTHER_POPULATIONS_KEPT` ×248: 同じ月の gold にあった他の母集団の行を残した: jp-all-listed, jp-nikkei225, us-all-listed

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

