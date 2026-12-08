// 計測していない月を、黙って飛ばさずに書く。
//
// 月の選択肢は、選んだ母集団に数字がある月だけを並べている。それだけだと
// 2026-10 の国内のように計測しなかった月が、選択肢から**黙って消える**。
// 「10 月が見当たらない」は、読み手には欠落なのか表示の不具合なのか
// 区別がつかない（2026-12-03 に実際にそう問われた）。

/** "YYYY-MM" の次の月。 */
function nextMonth(ym) {
  const [y, m] = ym.split("-").map(Number);
  return m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, "0")}`;
}

/** 数字がある月の、最初と最後の間で抜けている月（古い順）。 */
export function missingMonths(months) {
  const sorted = [...new Set(months)].sort();
  if (sorted.length < 2) return [];
  const have = new Set(sorted);
  const out = [];
  for (let m = nextMonth(sorted[0]); m < sorted[sorted.length - 1]; m = nextMonth(m)) {
    if (!have.has(m)) out.push(m);
  }
  return out;
}

//: 月ごとの但し書き。**計測した時期が月の名前とずれる**ものだけを書く
const MONTH_NOTES = {
  "jp-all-listed": {
    "2026-09": {
      ja: "2026-09 の国内は、9 月中に計測を終えられず、一部（約 4%、128 ドメイン）を 10 月に計測しています。集計は 10 月 24 日です。",
      en: "For the 2026-09 Japan figures, measurement did not finish within September: a small part (about 4%, 128 domains) was measured in October, and the figures were aggregated on 24 October.",
    },
  },
};

/** 選んだ母集団と月について、計測していない月と但し書きを返す（無ければ null）。 */
export function monthNotice(population, months, month, lang = "ja") {
  const gaps = missingMonths(months);
  const parts = [];
  if (gaps.length) {
    parts.push(
      lang === "ja"
        ? `この母集団で計測していない月：${gaps.join("、")}。その月の数字はありません。前後の月を比べるときは、間が空いていることに注意してください。`
        : `Months with no measurement for this population: ${gaps.join(", ")}. There are no figures for those months; keep the gap in mind when comparing the months on either side.`
    );
  }
  const note = MONTH_NOTES[population]?.[month]?.[lang];
  if (note) parts.push(note);
  return parts.length ? parts : null;
}
