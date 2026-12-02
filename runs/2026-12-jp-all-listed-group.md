# 月次計測 2026-12（jp-all-listed-group）

- 母集団: `jp-all-listed-group`
- 状態: **partial**
- 集計時刻: 2026-12-02T06:13:19+00:00
- 警告: 17 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 1810 | 1282 | 0 | 4 | 4888.083 |
| p2_candidates ドメイン候補生成 | success | 1282 | 1282 | 0 | 0 | 383.011 |
| p3_domains メールドメイン確定 | partial | 4049 | 1568 | 17 | 2481 | 611.979 |
| p4_measure DNS計測 | success | 1538 | 1538 | 0 | 0 | 1124.455 |
| p5_parse パース | success | 89986 | 1568 | 0 | 0 | 90.545 |
| p6_infer 推察 | success | 1568 | 3990 | 0 | 0 | 0.723 |
| p7_aggregate 集計 | success | 1568 | 2 | 0 | 0 | 0.392 |
| p8_publish 公開 | success | 673 | 1347 | 0 | 0 | 0.117 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 1282 | 1282 | 0 |
| p2_candidates | p3_domains | 1282 | 4049 | 2767 |
| p3_domains | p4_measure | 1568 | 1538 | -30 |
| p4_measure | p5_parse | 1538 | 89986 | 88448 |
| p5_parse | p6_infer | 1568 | 1568 | 0 |
| p6_infer | p7_aggregate | 3990 | 1568 | -2422 |
| p7_aggregate | p8_publish | 2 | 673 | 671 |

## P1 の起点ドメインの内訳

- `group`: rows 9,300・found 1,810・from_wikidata 526・from_co_jp_guess 119・parent_not_listed 2・listed_company 222・listed_domain 132・duplicate_number 25・many_parents 143・group_site 4・entities 1,282
- `group_co_jp_guess`: targets 4,549・attempted 4,469・cache_hit 0・found 118・no_parent_mention 129・deferred 0・no_reading 80・gbizinfo.attempted 4,549・gbizinfo.cache_hit 0・gbizinfo.error 0・gbizinfo.with_reading 4,469・guesser.attempted 4,469・guesser.no_english_name 8・guesser.from_kana 4,418・guesser.found_from_kana 236・guesser.core_too_short 61・guesser.no_guess_exists 3,576・guesser.page_unreachable 115・guesser.name_not_on_page 462・guesser.found 247・guesser.found_by_cert_org 0・guesser.cert_lookups 0・guesser.found_other_tld 79・guesser.meta_refresh_followed 87・guesser.dns_queries 24,705・guesser.pages_fetched 3,220

## 警告

### p2_candidates

- `DOMAIN_SHARED_BY_ENTITIES` ×30: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×94: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる

### p3_domains

- `ACCEPTANCE_ENTITIES_WITHOUT_CONFIRMED`: confirmed ドメインを持たない企業が 16.7% で閾値 15.0% を超えている。手動確認の候補

### p4_measure

- `RESUME_FOUND_NOTHING`: --resume を指定したが、続きから測れる bronze が無かった。最初から測っている（bronze が消えている可能性がある）
- `WILDCARD_DNS` ×5: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある

### p5_parse

- `DKIM_WILDCARD_SUSPECT` ×5: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED` ×2: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE`: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MX_UNREACHABLE` ×12: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED` ×3: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `NO_INFERENCE_RATE_HIGH` ×348: 推定が付かないドメインが 22.2% で受け入れ基準（20% 未満）を超えている。unknown_mx_hosts から辞書を拡充する
- `UNKNOWN_MX_HOSTS` ×79: 辞書に無い MX ホストが 79 種、185 ドメインぶんある。**全部を一覧に出している。****自社ドメイン配下の MX 328 ドメイン（242 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 19 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×1233: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 948件、self_hosted_mx 282件、spf_flattened 3件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×1506: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×291: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_OTHER_POPULATIONS_KEPT` ×148: 同じ月の gold にあった他の母集団の行を残した: jp-all-listed, jp-nikkei225

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

