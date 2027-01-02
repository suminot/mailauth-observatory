# 変更履歴

計測方法や集計定義の変更を記録する。数字が前月と比べて動いたとき、
**実態が変わったのか計測が変わったのか**を区別できるようにするためである。

この一覧は `mailauth changelog` が生成している（2027-01-02T08:00:57+00:00）。
版の変化は機械が検出するが、**それが数字にどう影響したかは人が書く。**
「解釈」の欄が空いている月は、まだ書かれていないということである。

## 2027-01

### 計測側の変更

- `p1_population` の mailauth: `(なし)` → `0.1.0`
- `p2_candidates` の mailauth: `(なし)` → `0.1.0`
- `p3_domains` の mailauth: `(なし)` → `0.1.0`
- `p4_measure` の mailauth: `(なし)` → `0.1.0`
- `p5_parse` の mailauth: `(なし)` → `0.1.0`
- `p5_parse` の parser: `(なし)` → `1.7.0`
- `p6_infer` の fingerprints: `(なし)` → `dmarc_rua_vendors.yaml=2026-11-01;esp.yaml=2026-09-29;platforms.yaml=2026-11-11;security_gw.yaml=2026-11-01;verification_txt.yaml=2026-08-01`
- `p6_infer` の inference: `(なし)` → `1.0.0`
- `p6_infer` の mailauth: `(なし)` → `0.1.0`
- `p1_population` の設定が変わった （(なし) → `sha256:81aed79a127c…`）
- `p2_candidates` の設定が変わった （(なし) → `sha256:7053a6d2726e…`）
- `p3_domains` の設定が変わった （(なし) → `sha256:7053a6d2726e…`）
- `p4_measure` の設定が変わった （(なし) → `sha256:14eab23a7290…`）
- `p5_parse` の設定が変わった （(なし) → (なし)）
- `p6_infer` の設定が変わった （(なし) → (なし)）

> 解釈: 

### 主要指標の増減

| 母集団 | 指標 | 前月 | 当月 | 差 |
|---|---|---|---|---|
| jp-all-listed | total_entities | 3811 | 3817 | +6 |
| jp-all-listed | total_domains | 7365 | 7707 | +342 |
| jp-all-listed | observed_domains | 7365 | 7707 | +342 |
| jp-all-listed | entities_with_domains | 3794 | 3799 | +5 |
| jp-all-listed | spf_adopted_domains | 5644 | 5806 | +162 |
| jp-all-listed | dmarc_adopted_domains | 4186 | 4332 | +146 |
| jp-all-listed | dmarc_enforced_domains | 1071 | 1126 | +55 |
| jp-all-listed | enforced_reject_domains | 387 | 413 | +26 |
| jp-all-listed | dkim_detected_domains | 2959 | 3039 | +80 |
| jp-all-listed | parked_hardened | 22 | 25 | +3 |
| jp-all-listed | parked_neglected | 1352 | 1524 | +172 |
| jp-all-listed-group | total_entities | 1282 | 1277 | -5 |
| jp-all-listed-group | total_domains | 1646 | 1378 | -268 |
| jp-all-listed-group | observed_domains | 1646 | 1378 | -268 |
| jp-all-listed-group | entities_with_domains | 1280 | 1276 | -4 |
| jp-all-listed-group | spf_adopted_domains | 1327 | 1150 | -177 |
| jp-all-listed-group | dmarc_adopted_domains | 964 | 830 | -134 |
| jp-all-listed-group | dmarc_enforced_domains | 240 | 201 | -39 |
| jp-all-listed-group | enforced_reject_domains | 97 | 86 | -11 |
| jp-all-listed-group | dkim_detected_domains | 617 | 557 | -60 |
| jp-all-listed-group | parked_neglected | 237 | 157 | -80 |
| jp-nikkei225 | total_domains | 2091 | 2134 | +43 |
| jp-nikkei225 | observed_domains | 2091 | 2134 | +43 |
| jp-nikkei225 | spf_adopted_domains | 977 | 983 | +6 |
| jp-nikkei225 | dmarc_adopted_domains | 709 | 717 | +8 |
| jp-nikkei225 | dmarc_enforced_domains | 334 | 339 | +5 |
| jp-nikkei225 | enforced_reject_domains | 165 | 171 | +6 |
| jp-nikkei225 | dkim_detected_domains | 402 | 407 | +5 |
| jp-nikkei225 | parked_hardened | 9 | 10 | +1 |
| jp-nikkei225 | parked_neglected | 972 | 1008 | +36 |
| jp-nikkei225-group | total_entities | 224 | 223 | -1 |
| jp-nikkei225-group | total_domains | 276 | 238 | -38 |
| jp-nikkei225-group | observed_domains | 276 | 238 | -38 |
| jp-nikkei225-group | entities_with_domains | 224 | 223 | -1 |
| jp-nikkei225-group | spf_adopted_domains | 219 | 184 | -35 |
| jp-nikkei225-group | dmarc_adopted_domains | 176 | 144 | -32 |
| jp-nikkei225-group | dmarc_enforced_domains | 52 | 45 | -7 |
| jp-nikkei225-group | enforced_reject_domains | 29 | 24 | -5 |
| jp-nikkei225-group | dkim_detected_domains | 102 | 83 | -19 |
| jp-nikkei225-group | parked_neglected | 45 | 44 | -1 |

- 計測側の変更と数字の変化が同じ月に起きている。**この月の増減を実態の変化として読んではいけない。** どちらの寄与かを人が書くこと

## 2026-12

計測側の変更はない。

### 主要指標の増減

| 母集団 | 指標 | 前月 | 当月 | 差 |
|---|---|---|---|---|
| jp-all-listed | total_entities | 3814 | 3811 | -3 |
| jp-all-listed | total_domains | 6203 | 7365 | +1162 |
| jp-all-listed | observed_domains | 6203 | 7365 | +1162 |
| jp-all-listed | entities_with_domains | 3793 | 3794 | +1 |
| jp-all-listed | spf_adopted_domains | 5349 | 5644 | +295 |
| jp-all-listed | dmarc_adopted_domains | 3853 | 4186 | +333 |
| jp-all-listed | dmarc_enforced_domains | 954 | 1071 | +117 |
| jp-all-listed | enforced_reject_domains | 326 | 387 | +61 |
| jp-all-listed | dkim_detected_domains | 2746 | 2959 | +213 |
| jp-all-listed | parked_hardened | 12 | 22 | +10 |
| jp-all-listed | parked_neglected | 537 | 1352 | +815 |
| jp-all-listed-group | total_entities | 1277 | 1282 | +5 |
| jp-all-listed-group | total_domains | 1620 | 1646 | +26 |
| jp-all-listed-group | observed_domains | 1620 | 1646 | +26 |
| jp-all-listed-group | entities_with_domains | 1274 | 1280 | +6 |
| jp-all-listed-group | spf_adopted_domains | 1299 | 1327 | +28 |
| jp-all-listed-group | dmarc_adopted_domains | 906 | 964 | +58 |
| jp-all-listed-group | dmarc_enforced_domains | 228 | 240 | +12 |
| jp-all-listed-group | dkim_detected_domains | 602 | 617 | +15 |
| jp-all-listed-group | parked_hardened | 3 | 6 | +3 |
| jp-all-listed-group | parked_neglected | 242 | 237 | -5 |
| jp-nikkei225 | total_domains | 835 | 2091 | +1256 |
| jp-nikkei225 | observed_domains | 835 | 2091 | +1256 |
| jp-nikkei225 | entities_with_domains | 224 | 225 | +1 |
| jp-nikkei225 | spf_adopted_domains | 584 | 977 | +393 |
| jp-nikkei225 | dmarc_adopted_domains | 436 | 709 | +273 |
| jp-nikkei225 | dmarc_enforced_domains | 209 | 334 | +125 |
| jp-nikkei225 | enforced_reject_domains | 102 | 165 | +63 |
| jp-nikkei225 | dkim_detected_domains | 294 | 402 | +108 |
| jp-nikkei225 | parked_hardened | 3 | 9 | +6 |
| jp-nikkei225 | parked_neglected | 168 | 972 | +804 |
| jp-nikkei225-group | total_entities | 222 | 224 | +2 |
| jp-nikkei225-group | total_domains | 273 | 276 | +3 |
| jp-nikkei225-group | observed_domains | 273 | 276 | +3 |
| jp-nikkei225-group | entities_with_domains | 221 | 224 | +3 |
| jp-nikkei225-group | spf_adopted_domains | 215 | 219 | +4 |
| jp-nikkei225-group | dmarc_adopted_domains | 171 | 176 | +5 |
| jp-nikkei225-group | dmarc_enforced_domains | 51 | 52 | +1 |
| jp-nikkei225-group | enforced_reject_domains | 31 | 29 | -2 |
| jp-nikkei225-group | dkim_detected_domains | 99 | 102 | +3 |
| jp-nikkei225-group | parked_hardened | 0 | 1 | +1 |
| jp-nikkei225-group | parked_neglected | 47 | 45 | -2 |
| us-all-listed | total_entities | 5254 | 5230 | -24 |
| us-all-listed | total_domains | 9739 | 9502 | -237 |
| us-all-listed | observed_domains | 9739 | 9502 | -237 |
| us-all-listed | entities_with_domains | 5200 | 5174 | -26 |
| us-all-listed | spf_adopted_domains | 7404 | 7281 | -123 |
| us-all-listed | dmarc_adopted_domains | 6694 | 6616 | -78 |
| us-all-listed | dmarc_enforced_domains | 5113 | 5132 | +19 |
| us-all-listed | enforced_reject_domains | 3105 | 3137 | +32 |
| us-all-listed | dkim_detected_domains | 4938 | 4917 | -21 |
| us-all-listed | parked_hardened | 114 | 73 | -41 |
| us-all-listed | parked_neglected | 1708 | 1608 | -100 |

## 2026-11

### この月の計測方法の変更（人が書いたもの）

- 送信の前段の判定に、Proofpoint・Mimecast・Barracuda・Cisco・Trend Micro などが送信のために SPF に載せる名前を足した（各社の資料にあるものだけ）。米国の送信の前段の企業数はこれで大きく増えている。
- DKIM の CNAME の行き先（SendGrid・HubSpot・Constant Contact・Salesforce など）と、SPF の include（KnowBe4・Mailgun・Oracle・国内の配信サービスなど）の判定を足した。配信サービスの企業数の増加はこれによる。
- 層を持たない推定（配信・DMARC 集計）を「配信に使われているサービス」「DMARC レポートの集計サービス」に分けた。ドメインの所有確認の TXT だけのものは送信の証拠として数えないようにした。
- DMARC の集計レポートの宛先が受け取りを認めるレコードを出しているかを、集計に足した。
- 実基盤の判定に、運営会社の資料で確かめた MX（iCloud+・Seznam・Daum など）を足した。
- SPF で DNS を引く項の数を、include と redirect の先まで引いて数えるようにした。上限 10 を超えるドメインと、先に SPF が無いドメインを集計に足した。
- SPF の最後の `all` の修飾子（-all・~all・?all・+all・無し）ごとの数を集計に足した`redirect=` で任せているものは任せた先の `all` で数える。
- DMARC を公開しているが、レコードが無効（2つある・p= が無いか不正）なドメインの数を、公開しているの内数として足した。
- DKIM を検出したドメインを、見つかった RSA 鍵のうち最も短いものの長さ（2048 以上・1024・1024 未満）で分けて数えるようにした。Ed25519 の鍵は長さを見積もらないようにした。
- DMARC を出しているが集計レポートの宛先（rua）が無いドメインと、そのうち p=none のもの、BIMI のうち証明書の場所を書いているものの数を足した。
- 国内企業の公式サイトの経路に、有価証券報告書の「公告掲載方法」に会社が書いている URL を足した（ページに商号が載っているものだけ）。国内で測れた会社数の増加はこれによる。
- ドメインの候補に、公式サイトのトップページがリンクしている別ドメインのうち、そのページのタイトルに商号があり MX があるものを足した。測るドメイン数の増加はこれによる。
- ドメインの候補に、国内企業が有価証券報告書の公告掲載方法に書いている自社ドメインを足した（公告の掲載を引き受ける事業者のドメインは除く）。
- 国内企業の公式サイトは、有価証券報告書に会社が書いた自社ドメインを優先するようにした。会社のものでないページ（企業情報サイトなど）が公式サイトとして入っていた企業がある。
- 米国企業の公式サイトは、会社が年次報告書に書いたサイトを優先するようにした（社名変更の前のサイトのままの企業があった）。前の公式サイトも候補のドメインとして残す。
- SPF の include・redirect の先のドメインが登録されていないもの、主ドメインの TXT の応答が 1,232 バイトを超える見積りのもの、DKIM の鍵が Ed25519 だけのもの、DMARC に RFC 9989 で無くなったタグがあるものの数を足した。
- 主ドメインの SPF が通すと書いた IPv4 アドレスが 65,536 を超えるドメインの数を足した（include の先は数えない）。
- 送信しているドメインのうち、大口送信者の要件（Gmail・Yahoo・Microsoft）のうち DNS で見られる部分（SPF・DKIM・DMARC）がそろっているものの数を足した。
- DMARC に RFC 9989 で入ったタグ（np=・t=y）があるドメインの数を足した。
- 前の月との差分に、両方の月に観測できた同じドメインでの DMARC の方針の移り変わりと、rua を足した・外した数を足した。pct= が 100 未満の quarantine から none への変化が、後退として数えられていなかったのを直した。
- DMARC の rua の宛先が例示用に予約された名前（example.com など）のドメインと、p=reject で rua があるドメインの数を足した。
- _domainkey.<ドメイン> を引くようにし、試したセレクタでは DKIM が見つからないドメインのうち、その配下に名前があるもの（試していないセレクタの鍵がありそう）の数を足した。
- 会社ごとに、受け取れる MX・SPF の送信元・DKIM の鍵がどこまでそろうかの段階と、公式サイトのドメインではなく別のドメインでメールを受けている会社の数を足した。
- ドメインごとに、会社と対応づけた根拠（会社が自分で書いた・証明書・会社の DNS・公式サイトのリンク先）と、メールに使っている証拠の段階を掛け合わせた数を足した。
- ドメインの候補に、公式サイトのドメインに MX が無い会社の、同じ名前の別の TLD のドメイン（MX があり、トップページのタイトルに商号があるもの）を足した。
- 同じ月の国内上場と米国上場の母集団を並べた表を、総括のページに足した（順位や優劣は示さない）。
- 日経平均株価の構成銘柄（225 社）を、国内上場の計測を測り直さずに別に集計するようにした。一覧は Wikipedia の記事（CC BY-SA 4.0）の証券コードを使う。
- 証明書の組織名でドメインを探す経路を、公式サイトのある会社にも広げた（月のあいだに補充で引いたものを使う）。見つけたサブドメインの数と、そのうち登録ドメインに DMARC があるものの数を足した。
- 国内上場の会社の国内子会社（有価証券報告書の関係会社のうち、gBizINFO に企業サイトの登録があるもの）を、上場会社とは別の母集団として測るようにした。上場会社の数字には混ぜていない。
- SPF に ptr があるドメインと、DMARC に失敗レポートの宛先（ruf）があるドメインの数を足した（宛先は出さない）。
- 公式サイトの証明書の記録（CT）に載っているメール用らしい名前のサブドメイン（news.・mail2. など）を、サブドメインの候補に足した（自分の MX か _dmarc があるものだけ測る）。効くのは次に CT を引く月からで、サブドメインの数はそれより前の月と比べられない。

### 計測側の変更

- **業種の分類集合が変わった**（前月との比較が成立しない）

> 解釈: 

### 主要指標の増減

| 母集団 | 指標 | 前月 | 当月 | 差 |
|---|---|---|---|---|
| us-all-listed | total_entities | 5267 | 5254 | -13 |
| us-all-listed | total_domains | 4877 | 9739 | +4862 |
| us-all-listed | observed_domains | 4877 | 9739 | +4862 |
| us-all-listed | entities_with_domains | 4869 | 5200 | +331 |
| us-all-listed | spf_adopted_domains | 4616 | 7404 | +2788 |
| us-all-listed | dmarc_adopted_domains | 4156 | 6694 | +2538 |
| us-all-listed | dmarc_enforced_domains | 3087 | 5113 | +2026 |
| us-all-listed | enforced_reject_domains | 1690 | 3105 | +1415 |
| us-all-listed | dkim_detected_domains | 3748 | 4938 | +1190 |
| us-all-listed | parked_hardened | 4 | 114 | +110 |
| us-all-listed | parked_neglected | 140 | 1708 | +1568 |

- 前月 2026-10 の manifest が無いため、計測側の変更を検出していない。初回の月か、実行記録が失われている
- 業種の分類集合が変わっている。**写像の版が変わると前月との比較が成立しない。** 同一版で再集計するか、比較しない旨を明記すること
- 計測側の変更と数字の変化が同じ月に起きている。**この月の増減を実態の変化として読んではいけない。** どちらの寄与かを人が書くこと

## 2026-10

計測側の変更はない。

- 前月 2026-09 の manifest が無いため、計測側の変更を検出していない。初回の月か、実行記録が失われている

## 2026-09

計測側の変更はない。

- 前月 2026-08 の manifest が無いため、計測側の変更を検出していない。初回の月か、実行記録が失われている

## 記録の方針

集計定義を変えた場合、その月の数字と前月の数字は直接比較できない。
過去の集計は遡って作り直さず、履歴として残す。
