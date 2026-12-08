# メール基盤・前段

MX / SPF / DKIM の観測から、メールがどの基盤を通っているかを推し量った数字です。

**推察であって、契約の事実ではありません。** DNS から見える痕跡を辞書と
照合しているだけなので、下の「この数字で言えないこと」を必ず合わせて読んでください。

```js
const platforms = FileAttachment("data/stats_platform.json").json();
const meta = FileAttachment("data/meta.json").json();
```

```js
import { rate, pct, populationLabel } from "./components/format.js";
import { monthNotice } from "./components/months.js";
import { table } from "./components/table.js";
import { vendorLabel } from "./components/vendor.js";
```

```js
// **母集団で絞る。** 国内と海外を同じ表に混ぜると、同じベンダーが
// 2行に出るうえ、分母が違うものが並ぶ
const populations = [...new Set(platforms.map((d) => d.population_id))];
const population = view(
  Inputs.select(populations, { label: "母集団", value: populations[0], format: (d) => populationLabel(d, "ja") })
);
```

```js
// **月は、選んだ母集団に数字がある月だけを並べる。** 全体の最新月を既定に
// すると、その月を測っていない母集団（2026-10 は米国だけ）で「この月の
// データはありません」から始まる
const months = [...new Set(platforms.filter((d) => d.population_id === population).map((d) => d.measured_month.slice(0, 7)))].sort().reverse();
const month = view(Inputs.select(months, { label: "月", value: months[0] }));
```

```js
// 計測していない月を黙って飛ばさない（components/months.js）
const notice = monthNotice(population, months, month, "ja");
display(notice ? html`<p class="gap-note">${notice.map((t) => html`${t}<br>`)}</p>` : html``);
```

```js
const rows = platforms.filter(
  (d) => d.population_id === population && d.measured_month === `${month}-01`
);
```

## この数字で言えないこと

<div class="limits">

- **観測できなかったものは、この表に出てきません。** 引けなかったドメインは
  「使っていない」ではなく「分からない」です
- **DNS に痕跡を残さない製品があります。** 配送経路に入らず API で連携する
  ものは、原理的にここには出ません
- **MX が自社ドメイン配下の場合、製品名は分かりません。** 運用はしていて、
  こちらから見えないだけです
- **解約後も消え残る設定があります。** 3か月分の観測が揃うまで、残骸と
  現役を見分けられません
- **契約の有無は分かりません。** メールに使っていない契約はここに出ませんし、
  逆に痕跡だけが残っていることもあります
- **SPF に載っていることは、送ってよいという宣言です。** すべての送信が
  その製品を通っていることまでは分かりません

</div>

## 分母は2つあります

```js
const denom = view(
  Inputs.radio(
    new Map([
      ["判明した分のうち", "identified"],
      ["観測できた全体のうち", "observed"],
    ]),
    { label: "割合の分母", value: "identified" }
  )
);
```

`判明した分` は、その層で基盤を同定できたドメインだけを分母にします。
`観測できた全体` は、同定できなかったものも分母に入れます。
**前者だけだと分母が何か伝わらず、後者だけだと採用が少なく見えます。**

```js
function layerTable(layer, emptyText) {
  const items = rows.filter((d) => d.layer === layer);
  if (!items.length)
    return html`<p class="muted">${emptyText ?? "この月のデータはありません。"}</p>`;
  const total = denom === "identified" ? "identified" : "observed";
  return table(
    items
      .slice()
      .sort((a, b) => b.domains_any - a.domains_any)
      .map((d) => ({
        ベンダー: vendorLabel(d.vendor, "ja"),
        "OEM元": d.engine ?? "—",
        企業数: d.entities_any,
        ドメイン数: d.domains_any,
        "ドメインの割合": pct(rate(d.domains_any, d[`${total}_domains`])),
        "うち受信が向いている": d.domains_receiving,
      })),
    { rows: 30 }
  );
}
```

## 実基盤

メールボックスがある場所です。

```js
display(layerTable("platform"));
```

## 受信の前段

MX を握っている製品です。**この後ろに実基盤があります。**

```js
display(layerTable("inbound_gateway"));
```

## 送信の前段

送信するメールを通している製品です。SPF に、その製品が送信のために
載せるよう案内している名前があるものを数えています。誤送信対策のように
送信だけを扱う製品と、受信の前段の製品が送信も通しているものの両方が
入ります（後者は受信の前段の表にも出ます）。
**`うち受信が向いている` が 0 なのは正常です** ── この層は SPF の痕跡で
数えていて、MX は見ていないためです。

SPF に載っているのは「その製品から送ってよい」という宣言で、**すべての
送信がそこを通っていることまでは分かりません。**

```js
display(layerTable("outbound_gateway"));
```

## 配信に使われているサービス

```js
// この区分は 2026-11 の再集計から数えている。それより前の月には行が無い
const NEW_SECTION = "この区分は 2026-11 の再集計から数えています。この月の表はありません。";
```

メールの配信サービスや、業務システムの通知メールなど、**会社のドメインで
メールを送るために SPF または DKIM に載っているサービス**です。

- 数えているのは **SPF の `include:` と DKIM の CNAME** に、そのサービスが
  案内している名前があるものだけです。ドメインの所有を確かめるための TXT
  レコードだけのものは入れていません（送っている証拠にはならないため）
- **1つのドメインが複数のサービスを使っていることがあり、それぞれに数えます。**
  割合を足すと100%を超えます
- SPF に載っているのは送ってよいという宣言で、実際に送っているかまでは
  分かりません。DKIM は既知のセレクタで見つかった分だけです
- `うち受信が向いている` はこの表では 0 です（MX は見ていません）

```js
display(layerTable("sending_service", NEW_SECTION));
```

## DMARC レポートの集計サービス

DMARC の集計レポート（`rua=`）の宛先が、集計を請け負うサービスになって
いるものです。

- 宛先のドメインからサービスを判別できたものだけです。自社の宛先や、
  判別できない宛先は入っていません
- 1つのドメインが複数の宛先を書いていることがあり、それぞれに数えます
- 宛先を書いていることは、そのサービスと契約していることまでは示しません

```js
display(layerTable("dmarc_report_service", NEW_SECTION));
```

## 読み方の補足

- **同じ企業が3つの層すべてに出ることがあります。** 受信と送信で別の会社を
  使っている例を実際に観測しています
- **同じ層の中では1ドメインにつき1つだけ数えます。** 複数の痕跡があるときは
  証拠の強い方を採ります（両方数えると合計が100%を超えるため）
- **`OEM元` が同じ行は、中身が同じ仕組みです。** 売っている会社は違います
- 5社未満のベンダーは「その他（秘匿）」に束ねています。件数は残しています
