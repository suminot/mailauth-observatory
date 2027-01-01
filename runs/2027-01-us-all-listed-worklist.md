# 未知 MX ホストの作業リスト 2027-01

辞書に一致しなかった MX ホストを、登録ドメイン単位で頻度順に並べています。
**上から順に手で同定して `configs/fingerprints/` に追記すると推定率が上がります。**

連続 3 か月以上未知のままのものには印を付けています。
同定できないと判断したものは
`configs/worklist/unidentified_hosts.yaml` に理由を書いて作業リストから外してください。
**「調べたが分からなかった」は結論であって、無かったことにはしません。**

## 手を付けるもの（41 件）

| 登録ドメイン | 件数 | 連続月 | 例 |
|---|---|---|---|
| `sherwin.com` | 12 | 1 | `emhost62.sherwin.com`, `emhost65.sherwin.com`, `emhost63.sherwin.com` |
| `amazonses.com` | 10 | 1 | `feedback-smtp.us-west-2.amazonses.com`, `feedback-smtp.eu-central-1.amazonses.com`, `feedback-smtp.us-east-1.amazonses.com` |
| `exacttarget.com` | 9 | 1 | `reply.s13.exacttarget.com`, `inbound-reply.s7.exacttarget.com`, `reply.s51.exacttarget.com` |
| `cscdns.net` | 6 | 1 | `custmx.cscdns.net` |
| `name.com` | 6 | 1 | `mx5.name.com`, `mx3.name.com`, `mx8.name.com` |
| `amazon.com` | 4 | 1 | `smtp-0102.amazon.com`, `smtp-2102.amazon.com`, `smtp-2101.amazon.com` |
| `arsmtp.com` | 4 | 1 | `tworivers-bank.mx1.arsmtp.com`, `tworivers-bank.mx2.arsmtp.com`, `firstbankrichmond-com.mx2.arsmtp.com` |
| `gpphosted.com` | 4 | 1 | `mxa-00336402.gslb.gpphosted.com`, `mxb-00336402.gslb.gpphosted.com`, `mxb-00a92601.gslb.gpphosted.com` |
| `morganstanley.com` | 4 | 1 | `mx2.morganstanley.com`, `mx1.morganstanley.com`, `mx4.morganstanley.com` |
| `mailspamprotection.com` | 3 | 1 | `mx20.mailspamprotection.com`, `mx30.mailspamprotection.com`, `mx10.mailspamprotection.com` |
| `sendgrid.net` | 3 | 1 | `mx2.sendgrid.net` |
| `21vianet.com` | 2 | 1 | `bmg03.21vianet.com`, `bmg01.21vianet.com` |
| `adobe.com` | 2 | 1 | `inbound.campaign.adobe.com` |
| `icoremail.net` | 2 | 1 | `mx2.icoremail.net`, `mxmail.icoremail.net` |
| `mkt4332.com` | 2 | 1 | `reply.questdiagnostics.mkt4332.com`, `mail3735.questdiagnostics.mkt4332.com` |
| `mkt5818.com` | 2 | 1 | `reply.clorox-t.mkt5818.com`, `mail5220.clorox-t.mkt5818.com` |
| `namebrightmail.com` | 2 | 1 | `mail1.namebrightmail.com`, `mail2.namebrightmail.com` |
| `outlook.com` | 2 | 1 | `outlook-com.olc.protection.outlook.com` |
| `serverdata.net` | 2 | 1 | `east.smtp.mx.o365.serverdata.net` |
| `sparkpostmail.com` | 2 | 1 | `smtp.sparkpostmail.com`, `smtp.eu.sparkpostmail.com` |
| `wnco.com` | 2 | 1 | `mail02.wnco.com`, `outgoing.wnco.com` |
| `alaskaair.com` | 1 | 1 | `aag.alaskaair.com` |
| `bfi0.com` | 1 | 1 | `dmx1.bfi0.com` |
| `bigfootinteractive.com` | 1 | 1 | `arm.bigfootinteractive.com` |
| `broadcom.com` | 1 | 1 | `mms4.broadcom.com` |
| `complea-hosting.dk` | 1 | 1 | `liqtech-com-mail.complea-hosting.dk` |
| `conversen.com` | 1 | 1 | `ims1.conversen.com` |
| `datapro.co.za` | 1 | 1 | `ironport.datapro.co.za` |
| `en25.com` | 1 | 1 | `mail.en25.com` |
| `eppg.com` | 1 | 1 | `mail.eppg.com` |
| `epsl1.com` | 1 | 1 | `pmx1.epsl1.com` |
| `google.com` | 1 | 1 | `alt5.aspmx.l.google.com` |
| `hknet.com` | 1 | 1 | `riverstone.hknet.com` |
| `o365plugin.com` | 1 | 1 | `sbghw.o365plugin.com` |
| `register.it` | 1 | 1 | `mail.register.it` |
| `rerakukk.sakura.ne.jp` | 1 | 1 | `rerakukk.sakura.ne.jp` |
| `sendcloud.org` | 1 | 1 | `mx.sendcloud.org` |
| `silvergoldbull.com` | 1 | 1 | `mx.silvergoldbull.com` |
| `tompkinstrust.com` | 1 | 1 | `sophos.tompkinstrust.com` |
| `trendmicro-fail-over.akadns.net` | 1 | 1 | `in.eu.mx.trendmicro-fail-over.akadns.net` |
| `webhuset.no` | 1 | 1 | `mx.webhuset.no` |

## 追記のしかた

`configs/fingerprints/*.yaml` に規則を足します。コンソールの
「辞書メンテナンス」画面（画面5）からも追加できます。追加した規則は
**次回の P6 から効きます。過去の月は作り直しません**
（訂正の方針と同じ）。
