# 月次計測 2027-01（jp-all-listed-group）

- 母集団: `jp-all-listed-group`
- 状態: **partial**
- 集計時刻: 2027-01-01T20:45:45+00:00
- 警告: 16 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 1805 | 1277 | 0 | 13 | 4542.655 |
| p2_candidates ドメイン候補生成 | success | 1277 | 1277 | 0 | 0 | 384.06 |
| p3_domains メールドメイン確定 | partial | 4030 | 1560 | 15 | 2470 | 609.313 |
| p4_measure DNS計測 | success | 1530 | 1530 | 0 | 0 | 1116.499 |
| p5_parse パース | success | 89486 | 1560 | 0 | 0 | 90.657 |
| p6_infer 推察 | success | 1560 | 3977 | 0 | 0 | 0.783 |
| p7_aggregate 集計 | success | 1560 | 2 | 0 | 0 | 0.495 |
| p8_publish 公開 | success | 855 | 1711 | 0 | 0 | 0.147 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 1277 | 1277 | 0 |
| p2_candidates | p3_domains | 1277 | 4030 | 2753 |
| p3_domains | p4_measure | 1560 | 1530 | -30 |
| p4_measure | p5_parse | 1530 | 89486 | 87956 |
| p5_parse | p6_infer | 1560 | 1560 | 0 |
| p6_infer | p7_aggregate | 3977 | 1560 | -2417 |
| p7_aggregate | p8_publish | 2 | 855 | 853 |

## P1 の起点ドメインの内訳

- `group`: rows 9,325・found 1,805・from_wikidata 524・from_co_jp_guess 116・parent_not_listed 4・listed_company 222・listed_domain 131・duplicate_number 25・many_parents 142・group_site 4・entities 1,277
- `group_co_jp_guess`: targets 4,568・attempted 4,489・cache_hit 0・found 115・no_parent_mention 136・deferred 0・no_reading 79・gbizinfo.attempted 4,568・gbizinfo.cache_hit 0・gbizinfo.error 0・gbizinfo.with_reading 4,489・guesser.attempted 4,489・guesser.no_english_name 9・guesser.from_kana 4,438・guesser.found_from_kana 238・guesser.core_too_short 63・guesser.no_guess_exists 3,588・guesser.page_unreachable 111・guesser.name_not_on_page 467・guesser.found 251・guesser.found_by_cert_org 0・guesser.cert_lookups 0・guesser.found_other_tld 85・guesser.meta_refresh_followed 89・guesser.dns_queries 24,817・guesser.pages_fetched 3,171

## 警告

### p2_candidates

- `DOMAIN_SHARED_BY_ENTITIES` ×30: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×95: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる

### p3_domains

- `ACCEPTANCE_ENTITIES_WITHOUT_CONFIRMED`: confirmed ドメインを持たない企業が 16.9% で閾値 15.0% を超えている。手動確認の候補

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

- `NO_INFERENCE_RATE_HIGH` ×345: 推定が付かないドメインが 22.1% で受け入れ基準（20% 未満）を超えている。unknown_mx_hosts から辞書を拡充する
- `UNKNOWN_MX_HOSTS` ×77: 辞書に無い MX ホストが 77 種、181 ドメインぶんある。**全部を一覧に出している。****自社ドメイン配下の MX 320 ドメイン（236 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 19 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×1224: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 945件、self_hosted_mx 275件、spf_flattened 4件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×1500: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×307: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

