# 月次計測 2026-12（jp-all-listed）

- 母集団: `jp-all-listed`
- 状態: **partial**
- 集計時刻: 2026-12-01T08:28:50+00:00
- 警告: 21 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 11470 | 3811 | 0 | 7670 | 1314.689 |
| p2_candidates ドメイン候補生成 | partial | 3811 | 3791 | 3487 | 20 | 10475.281 |
| p3_domains メールドメイン確定 | partial | 13619 | 6076 | 35 | 7543 | 2069.918 |
| p4_measure DNS計測 | partial | 6039 | 4169 | 0 | 1870 | 3243.107 |
| p5_parse パース | success | 261042 | 4203 | 0 | 0 | 233.706 |
| p6_infer 推察 | success | 4203 | 12741 | 0 | 0 | 2.396 |
| p7_aggregate 集計 | success | 4203 | 25 | 0 | 0 | 1.228 |
| p8_publish 公開 | success | 581 | 1163 | 0 | 0 | 0.138 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 3811 | 3811 | 0 |
| p2_candidates | p3_domains | 3791 | 13619 | 9828 |
| p3_domains | p4_measure | 6076 | 6039 | -37 |
| p4_measure | p5_parse | 4169 | 261042 | 256873 |
| p5_parse | p6_infer | 4203 | 4203 | 0 |
| p6_infer | p7_aggregate | 12741 | 4203 | -8538 |
| p7_aggregate | p8_publish | 25 | 581 | 556 |

## P1 の起点ドメインの内訳

- `co_jp_homepage`: attempted 53・no_english_name 0・from_kana 12・found_from_kana 1・core_too_short 3・no_guess_exists 12・page_unreachable 3・name_not_on_page 10・found 25・found_by_cert_org 0・cert_lookups 6・found_other_tld 2・meta_refresh_followed 4・dns_queries 276・pages_fetched 108・cache_hit 0・missing_before 53・filled 25・still_missing 28
- `wikidata_identity`: bindings 90,654・key_count 87,812・unusable_keys 0・conflicts 699・dropped_ambiguous 0・website 32,975・lei 636・missing_before 1,818・filled 1,204・lei_filled 60・still_missing 614

## 警告

### p1_population

- `ENRICH_SKIPPED_HOUJIN_BANGOU`: MAILAUTH_HOUJIN_BANGOU_APP_ID が未設定のため商号・所在地の裏取りをしていない
- `WIKIDATA_NAME_MISMATCH` ×3: securities_code で鍵は当たったが社名が一致しない項目を 3 件使わなかった。**別の会社のサイトを紐づけないための歯止めである。**多すぎるなら鍵か国の絞り込みを見直すこと

### p2_candidates

- `SHARED_RUA_DOMAIN_DROPPED`: 複数企業の rua 宛先になっているドメインを候補から落とした。**第三者のレポート処理サービスを企業のドメインとして計測しない。** ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に、本当にグループ共用なら configs/domains/manual_domains.csv に足すこと
- `DOMAIN_SHARED_BY_ENTITIES` ×12: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×167: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる
- `CT_FETCH_BUDGET_SPENT` ×3436: CT を取りにいく持ち時間（ct.fetch_budget_minutes）を使い切り、3436 件の起点ドメインはキャッシュに無いまま進めた。**この月の CT 由来の候補はその分欠けている。** 積み残しに書いたので、月のあいだに ct-backfill が取り、同じ run_id の流し直しで使われる

### p4_measure

- `RESUME_FOUND_NOTHING`: --resume を指定したが、続きから測れる bronze が無かった。最初から測っている（bronze が消えている可能性がある）
- `STOPPED_AT_TIME_BUDGET` ×1870: 持ち時間（54.0 分）に達したため、1870 ドメインを測らずに止めた。**「観測できなかった」ではなく「まだ測っていない」**。同じ run_id で --resume を付けて流すと続きから測る
- `WILDCARD_DNS` ×12: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある

### p5_parse

- `DKIM_WILDCARD_SUSPECT` ×12: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `MTA_STS_POLICY_UNUSABLE` ×2: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MTA_STS_MX_MISMATCH`: MTA-STS のポリシーの mx に、実際の MX が入っていない。**enforce なら、対応している送り手からのメールが届かない**
- `MX_UNREACHABLE` ×36: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED`: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `UNKNOWN_MX_HOSTS` ×100: 辞書に無い MX ホストが 147 種、338 ドメインぶんある。**一覧に出しているのは上位 100 種まで**で、ほかに 47 種（47 ドメイン）が載っていない。**自社ドメイン配下の MX 779 ドメイン（639 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 52 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×3022: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 2360件、self_hosted_mx 630件、spf_flattened 32件、tenant_placeholder_mx 3件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `CELL_SUPPRESSED` ×2: 秘匿セルが1つだけだと合計から逆算できるため、次に小さいセル 7（n=5）も秘匿した（2次秘匿）
- `DOMAINS_UNOBSERVED` ×3163: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_FROM_DEGRADED_RUN`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）が、既にある gold より分母が小さくならないので書いた。CT 由来の候補はキャッシュにあった分だけである
- `GOLD_BELOW_PREVIOUS_MONTH` ×2: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）うえ、前の月（2026-11）より分母が小さい: jp-all-listed（6,203 → 3,843 ドメイン）、jp-nikkei225（835 → 298 ドメイン）。**公開しない**（数字は成果物で見られる）。相手が戻ってから同じ run_id で流し直す

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

