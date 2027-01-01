# 月次計測 2027-01（us-all-listed）

- 母集団: `us-all-listed`
- 状態: **partial**
- 集計時刻: 2027-01-01T18:52:10+00:00
- 警告: 23 件

## 工程

| 工程 | 状態 | 入力 | 成功 | 失敗 | スキップ | 秒 |
|---|---|---|---|---|---|---|
| p1_population 母集団確定 | success | 6010 | 5218 | 0 | 35 | 3183.717 |
| p2_candidates ドメイン候補生成 | partial | 5218 | 5158 | 4709 | 60 | 10855.124 |
| p3_domains メールドメイン確定 | partial | 18867 | 8381 | 191 | 10486 | 2860.182 |
| p4_measure DNS計測 | partial | 8211 | 731 | 0 | 7480 | 547.824 |
| p5_parse パース | success | 43181 | 742 | 0 | 0 | 38.022 |
| p6_infer 推察 | success | 742 | 2988 | 0 | 0 | 2.052 |
| p7_aggregate 集計 | success | 742 | 13 | 0 | 0 | 2.294 |
| p8_publish 公開 | success | 836 | 3257 | 0 | 0 | 0.246 |

## 工程間の件数

どこで何件落ちたかを見るための表である。出力と入力がずれること自体は
正常で（P3 の絞り込みなど）、見るのはその大きさ。
件数の単位はどの工程もドメインで揃えてある。

| 前 | 後 | 前の成功 | 後の入力 | 差 |
|---|---|---|---|---|
| p1_population | p2_candidates | 5218 | 5218 | 0 |
| p2_candidates | p3_domains | 5158 | 18867 | 13709 |
| p3_domains | p4_measure | 8381 | 8211 | -170 |
| p4_measure | p5_parse | 731 | 43181 | 42450 |
| p5_parse | p6_infer | 742 | 742 | 0 |
| p6_infer | p7_aggregate | 2988 | 742 | -2246 |
| p7_aggregate | p8_publish | 13 | 836 | 823 |

## P1 の起点ドメインの内訳

- `wikidata_identity`: bindings 4,302・key_count 3,755・unusable_keys 3・conflicts 403・dropped_ambiguous 0・website 3,513・lei 2,216・cik_count 3,755

## 警告

### p1_population

- `NON_OPERATING_EXCLUDED` ×792: 事業会社でないもの（SPAC・ファンド・ETF）を母集団から外した。**「測れなかった」ではなく「測らないと決めた」**。名前と理由は excluded_entities.parquet に残し、公開する
- `WIKIDATA_NAME_MISMATCH` ×144: ticker で鍵は当たったが社名が一致しない項目を 144 件使わなかった。**別の会社のサイトを紐づけないための歯止めである。**多すぎるなら鍵か国の絞り込みを見直すこと
- `INDUSTRY_NOT_PROVIDED` ×51: 一次情報（SEC）に業種が入っていない企業がある。**写像を足しても直らない。** ファンド・投資信託や ADR の提出者で、SEC 側に業種が無いか 0000 / 8880 が入っている

### p2_candidates

- `SHARED_RUA_DOMAIN_DROPPED` ×7: 複数企業の rua 宛先になっているドメインを候補から落とした。**第三者のレポート処理サービスを企業のドメインとして計測しない。** ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に、本当にグループ共用なら configs/domains/manual_domains.csv に足すこと
- `SUBDOMAIN_LIMIT_REACHED` ×31: 1社あたりのサブドメイン上限 20 を超えた分を捨てた。**apex の枠は減っていない**
- `DOMAIN_SHARED_BY_ENTITIES` ×41: 同一ドメインが複数企業に紐づいている。持株会社・グループ共用の可能性
- `UNALIGNED_RUA_TARGET` ×265: 自社ドメインでない rua 宛先があった。**候補にしていない。** 第三者のレポート処理サービスであり、その企業の送信ドメインではない。ベンダー名が分かれば configs/vendors/dmarc_rua_vendors.yaml に足すと P6 の dmarc_vendor 推定が埋まる
- `CT_FETCH_BUDGET_SPENT` ×4691: CT を取りにいく持ち時間（ct.fetch_budget_minutes）を使い切り、4691 件の起点ドメインはキャッシュに無いまま進めた。**この月の CT 由来の候補はその分欠けている。** 積み残しに書いたので、月のあいだに ct-backfill が取り、同じ run_id の流し直しで使われる

### p4_measure

- `RESUME_FOUND_NOTHING`: --resume を指定したが、続きから測れる bronze が無かった。最初から測っている（bronze が消えている可能性がある）
- `STOPPED_AT_TIME_BUDGET` ×7480: 持ち時間（9.0 分）に達したため、7480 ドメインを測らずに止めた。**「観測できなかった」ではなく「まだ測っていない」**。同じ run_id で --resume を付けて流すと続きから測る
- `WILDCARD_DNS` ×8: 実在しないセレクタに応答したドメイン。何にでも答える DNS のため DKIM の検出結果は偽陽性の可能性がある

### p5_parse

- `DKIM_WILDCARD_SUSPECT` ×8: 対照クエリが応答したドメイン。DKIM の検出は偽陽性の可能性
- `RUA_DOMAIN_UNREGISTERED`: rua の宛先ドメインが未登録。第三者が登録すればレポートが漏洩しうる（Hureau et al., PAM 2024）
- `MTA_STS_POLICY_UNUSABLE` ×2: MTA-STS の TXT はあるが、ポリシーを取れない・読めないドメイン。**送る側の MTA も同じく読めないので、MTA-STS は効いていない**
- `MTA_STS_MX_MISMATCH`: MTA-STS のポリシーの mx に、実際の MX が入っていない。**enforce なら、対応している送り手からのメールが届かない**
- `MX_UNREACHABLE` ×9: どの MX ホストにも宛先が無い（名前が無い、またはアドレスが無い）ドメイン。**このドメイン宛のメールは届かない。** 終わったサービスや綴りの誤りを指したままのものがある

### p6_infer

- `UNKNOWN_MX_HOSTS` ×41: 辞書に無い MX ホストが 41 種、105 ドメインぶんある。**全部を一覧に出している。****自社ドメイン配下の MX 36 ドメイン（18 社）は一覧から外している** ── 辞書に足してもその1社にしか効かない。**名前の無い MX ホスト 12 ドメインぶんも外している**（製品ではない。P5 の MX_UNREACHABLE を見ること）。頻度順の上位を手で辞書に追記すると推定率が上がる（DESIGN.md P6 実装メモ）
- `SECURITY_GATEWAY_UNDETECTABLE` ×531: セキュリティ製品を DNS 上で検出できなかったドメイン。**理由の内訳: api_mode_product 485件、self_hosted_mx 16件、spf_flattened 30件。** どれも「使っていない」と解釈してはならない

### p7_aggregate

- `COMMON12_UNMAPPED` ×51: 共通12分類が付いていない企業は業種別集計から外した。業種不明を1つの業種として扱うと分母が歪む
- `DOMAINS_UNOBSERVED` ×10397: 前月あったが今月観測できなかったドメイン。**消滅ではない。** 差分では判定を保留している
- `GOLD_FROM_DEGRADED_RUN`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）が、既にある gold より分母が小さくならないので書いた。CT 由来の候補はキャッシュにあった分だけである
- `GOLD_BELOW_PREVIOUS_MONTH`: P2 は相手が落ちていた（CT_FETCH_BUDGET_SPENT）うえ、前の月（2026-12）より分母が小さい: us-all-listed（9,502 → 638 ドメイン）。**公開しない**（数字は成果物で見られる）。相手が戻ってから同じ run_id で流し直す

### p8_publish

- `TIER2_DISABLED`: 第2層は無効。個社名付き明細は出力していない。有効化には事前通知から最低 30 日の訂正期間とアクセス制御の設定が必要

