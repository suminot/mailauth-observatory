# 月次計測 2027-01（jp-all-listed）

- 母集団: `jp-all-listed`
- 状態: **partial**
- 集計時刻: 2027-01-01T07:29:22+00:00
- 警告: 20 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 11509 | 3817 | 0 | 7698 | 1353.849 |
| p2_candidates ドメイン候補生成 | partial | 3817 | 3798 | 3342 | 19 | 10704.846 |
| p3_domains メールドメイン確定 | partial | 13453 | 5875 | 51 | 7578 | 2046.559 |
| p4_measure DNS計測 | partial | 5837 | 4231 | 0 | 1606 | 3300.716 |
| p5_parse パース | success | 266007 | 4264 | 0 | 0 | 233.875 |
| p6_infer 推察 | success | 4264 | 13060 | 0 | 0 | 2.394 |
| p7_aggregate 集計 | success | 4264 | 25 | 0 | 0 | 1.51 |
| p8_publish 公開 | success | 906 | 1813 | 0 | 0 | 0.154 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 3817 | 3817 | 0 |
| p2_candidates | p3_domains | 3798 | 13453 | 9655 |
| p3_domains | p4_measure | 5875 | 5837 | -38 |
| p4_measure | p5_parse | 4231 | 266007 | 261776 |
| p5_parse | p6_infer | 4264 | 4264 | 0 |
| p6_infer | p7_aggregate | 13060 | 4264 | -8796 |
| p7_aggregate | p8_publish | 25 | 906 | 881 |

## P1 の起点ドメインの内訳

- `co_jp_homepage`: attempted 52・no_english_name 0・from_kana 11・found_from_kana 1・core_too_short 3・no_guess_exists 11・page_unreachable 5・name_not_on_page 11・found 22・found_by_cert_org 0・cert_lookups 10・found_other_tld 2・meta_refresh_followed 4・dns_queries 289・pages_fetched 128・cache_hit 0・missing_before 52・filled 22・still_missing 30
- `wikidata_identity`: bindings 90,813・key_count 87,950・unusable_keys 0・conflicts 717・dropped_ambiguous 0・website 33,083・lei 636・missing_before 1,823・filled 1,203・lei_filled 60・still_missing 620

## 警告

### p1_population

- `ENRICH_SKIPPED_HOUJIN_BANGOU`: MAILAUTH_HOUJIN_BANGOU_APP_ID が未設定のため商号・所在地の裏取りをしていない

### p2_candidates

- `SHARED_RUA_DOMAIN_DROPPED`: 複数企業の rua 宛先になっているドメインを候補から落とした。**第三者のレポート処理サービスを企業のドメインとして計測しない。** ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に、本当にグループ共用なら configs/domains/manual_domains.csv に足すこと
- `DOMAIN_SHARED_BY_ENTITIES` ×13: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×163: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる
- `CT_FETCH_BUDGET_SPENT` ×3334: CT を取りにいく持ち時間（ct.fetch_budget_minutes）を使い切り、3334 件の起点ドメインはキャッシュに無いまま進めた。**この月の CT 由来の候補はその分欠けている。** 積み残しに書いたので、月のあいだに ct-backfill が取り、同じ run_id の流し直しで使われる

### p4_measure

- `RESUME_FOUND_NOTHING`: --resume を指定したが、続きから測れる bronze が無かった。最初から測っている（bronze が消えている可能性がある）
- `STOPPED_AT_TIME_BUDGET` ×1606: 持ち時間（55.0 分）に達したため、1606 ドメインを測らずに止めた。**「観測できなかった」ではなく「まだ測っていない」**。同じ run_id で --resume を付けて流すと続きから測る
- `WILDCARD_DNS` ×8: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある

### p5_parse

- `DKIM_WILDCARD_SUSPECT` ×8: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED`: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE` ×3: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MX_UNREACHABLE` ×26: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED`: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `UNKNOWN_MX_HOSTS` ×100: 辞書に無い MX ホストが 152 種、351 ドメインぶんある。**一覧に出しているのは上位 100 種まで**で、ほかに 52 種（52 ドメイン）が載っていない。**自社ドメイン配下の MX 794 ドメイン（639 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 42 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×3052: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 2377件、self_hosted_mx 643件、spf_flattened 32件、tenant_placeholder_mx 5件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `CELL_SUPPRESSED` ×2: 秘匿セルが1つだけだと合計から逆算できるため、次に小さいセル 7（n=5）も秘匿した（2次秘匿）
- `DOMAINS_UNOBSERVED` ×5634: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_FROM_DEGRADED_RUN`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）が、既にある gold より分母が小さくならないので書いた。CT 由来の候補はキャッシュにあった分だけである
- `GOLD_BELOW_PREVIOUS_MONTH` ×2: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）うえ、前の月（2026-12）より分母が小さい: jp-all-listed（7,365 → 3,856 ドメイン）、jp-nikkei225（2,091 → 287 ドメイン）。**公開しない**（数字は成果物で見られる）。相手が戻ってから同じ run_id で流し直す

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

