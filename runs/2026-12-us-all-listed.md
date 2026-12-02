# 月次計測 2026-12（us-all-listed）

- 母集団: `us-all-listed`
- 状態: **partial**
- 集計時刻: 2026-12-02T04:14:03+00:00
- 警告: 26 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 6029 | 5230 | 0 | 43 | 2622.327 |
| p2_candidates ドメイン候補生成 | partial | 5230 | 5173 | 4902 | 57 | 10730.707 |
| p3_domains メールドメイン確定 | partial | 18609 | 8250 | 153 | 10359 | 2808.573 |
| p4_measure DNS計測 | partial | 8071 | 2113 | 0 | 5958 | 2424.99 |
| p5_parse パース | success | 129959 | 2145 | 0 | 0 | 205.648 |
| p6_infer 推察 | success | 2145 | 9115 | 0 | 0 | 1.586 |
| p7_aggregate 集計 | success | 2145 | 13 | 0 | 0 | 1.177 |
| p8_publish 公開 | success | 671 | 2941 | 0 | 0 | 0.147 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 5230 | 5230 | 0 |
| p2_candidates | p3_domains | 5173 | 18609 | 13436 |
| p3_domains | p4_measure | 8250 | 8071 | -179 |
| p4_measure | p5_parse | 2113 | 129959 | 127846 |
| p5_parse | p6_infer | 2145 | 2145 | 0 |
| p6_infer | p7_aggregate | 9115 | 2145 | -6970 |
| p7_aggregate | p8_publish | 13 | 671 | 658 |

## P1 の起点ドメインの内訳

- `wikidata_identity`: bindings 4,300・key_count 3,736・unusable_keys 4・conflicts 404・dropped_ambiguous 0・website 3,499・lei 2,213・cik_count 3,736

## 警告

### p1_population

- `NON_OPERATING_EXCLUDED` ×799: 事業会社でないもの（SPAC・ファンド・ETF）を母集団から外した。**「測れなかった」ではなく「測らないと決めた」**。名前と理由は excluded_entities.parquet に残し、公開する
- `WIKIDATA_NAME_MISMATCH` ×141: ticker で鍵は当たったが社名が一致しない項目を 141 件使わなかった。**別の会社のサイトを紐づけないための歯止めである。**多すぎるなら鍵か国の絞り込みを見直すこと
- `INDUSTRY_NOT_PROVIDED` ×51: 一次情報（SEC）に業種が入っていない企業がある。**写像を足しても直らない。** ファンド・投資信託や ADR の提出者で、SEC 側に業種が無いか 0000 / 8880 が入っている

### p2_candidates

- `SHARED_RUA_DOMAIN_DROPPED` ×6: 複数企業の rua 宛先になっているドメインを候補から落とした。**第三者のレポート処理サービスを企業のドメインとして計測しない。** ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に、本当にグループ共用なら configs/domains/manual_domains.csv に足すこと
- `SUBDOMAIN_LIMIT_REACHED` ×11: 1社あたりのサブドメイン上限 20 を超えた分を捨てた。**apex の枠は減っていない**
- `DOMAIN_SHARED_BY_ENTITIES` ×43: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×263: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる
- `CT_FETCH_BUDGET_SPENT` ×4817: CT を取りにいく持ち時間（ct.fetch_budget_minutes）を使い切り、4817 件の起点ドメインはキャッシュに無いまま進めた。**この月の CT 由来の候補はその分欠けている。** 積み残しに書いたので、月のあいだに ct-backfill が取り、同じ run_id の流し直しで使われる

### p4_measure

- `RESUME_FOUND_NOTHING`: --resume を指定したが、続きから測れる bronze が無かった。最初から測っている（bronze が消えている可能性がある）
- `STOPPED_AT_TIME_BUDGET` ×5958: 持ち時間（21.0 分）に達したため、5958 ドメインを測らずに止めた。**「観測できなかった」ではなく「まだ測っていない」**。同じ run_id で --resume を付けて流すと続きから測る
- `WILDCARD_DNS` ×19: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある
- `TCP53_UNAVAILABLE`: UDP応答が truncated なクエリで TCP/53 への切り替えが失敗した。レコードが無いのではなく取れていない。実行環境を確認すること

### p5_parse

- `DKIM_WILDCARD_SUSPECT` ×19: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED`: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE` ×3: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MTA_STS_MX_MISMATCH` ×2: MTA-STS のポリシーの mx に、実際の MX が入っていない。**enforce なら、対応している送り手からのメールが届かない**
- `MX_UNREACHABLE` ×22: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある
- `MX_DOMAIN_UNREGISTERED`: MX ホストの登録ドメインが未登録。**第三者が登録すれば、その企業のドメイン宛のメールを受け取れる**（rua の未登録と同じ形）

### p6_infer

- `UNKNOWN_MX_HOSTS` ×100: 辞書に無い MX ホストが 102 種、314 ドメインぶんある。**一覧に出しているのは上位 100 種まで**で、ほかに 2 種（2 ドメイン）が載っていない。**自社ドメイン配下の MX 162 ドメイン（90 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 32 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×1467: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 1313件、self_hosted_mx 81件、spf_flattened 73件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×51: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×8670: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_FROM_DEGRADED_RUN`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）が、既にある gold より分母が小さくならないので書いた。CT 由来の候補はキャッシュにあった分だけである
- `GOLD_BELOW_PREVIOUS_MONTH`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）うえ、前の月（2026-11）より分母が小さい: us-all-listed（9,739 → 1,848 ドメイン）。**公開しない**（数字は成果物で見られる）。相手が戻ってから同じ run_id で流し直す
- `GOLD_OTHER_POPULATIONS_KEPT` ×148: 同じ月の gold にあった他の母集団の行を残した: jp-all-listed, jp-nikkei225

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

