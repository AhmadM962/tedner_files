# JONEPS: tender history 2018–2023, award visibility and attachments

Checked 2026-12-11. Read-only, with no login. The scripts are the ones in `joneps_scripts/`. The new ones written for this task are listed at the end.

## 1. Harvest of fiscal years 2018–2023

**Output:** `harvest_2018_2023.csv`, with **4,324 tenders**, UTF-8 and the same 11 columns as `harvest.csv`. It was built by the unchanged `build_csv.py`.

| Fiscal year | Tenders (list total = rows parsed) |
|---|---|
| 2018 | 424 |
| 2019 | 348 |
| 2020 | 558 |
| 2021 | 522 |
| 2022 | 704 |
| 2023 | 1,768 |

How it was done: `searchFiscalYear=<year>` with `recordCountPerPage=1000` and no deadline range, since the fiscal year overrides it. The script then fetched the general-information tab for every tender, as the original harvest did.

- **Each tender belongs to exactly one fiscal year.** None appeared under two years, and there are no duplicate tender numbers.
- **Deadline ≠ fiscal year.** 103 tenders have 2024 deadlines and 2 have 2025 deadlines. 7 have no deadline. Some FY 2018 tenders close in 2019, and so on.
- **440 of these tenders are also in `harvest.csv`**, mostly FY 2023 tenders with deadlines in 2024 or later. If you combine the files, deduplicate on `tender_no`.
- **Types:** goods 2,046 · medicines 1,122 · services 910 · works 153 · technical services 93.
- **Status** comes from the detail tab. The most common values are `فعال / نشر الإحالة النهائية` 1,696, `فعال / نشر الإحالة المبدئية` 869, `ملغي / دعوة عطاء` 575 and `نشر نتائج فتح العروض / فتح العروض` 415.
- **Coverage:**
  - Sub-type: filled for 4,043. It came from running searches per fiscal year and sub-type, with the goods tab as a fallback.
  - Requesting entity: filled for 2,563. It differs from the procuring entity for 2,259.
  - Real English title: 2,418.
- **One detail fetch failed: `202200021-02`**, which returned an empty tab three times. That row uses the list values only.
- `relevant` is empty, as in `harvest.csv`. The Excel export was skipped because it is unreliable (see `joneps_search_request.md` §6).

## 2. Can a non-logged-in user see the winner and the awarded price?

**Yes, for all five tenders.** Without logging in you can see every bidder with their offered price, and also the winner(s) with the awarded amount. There are three public places, and the final award decision is the most complete.

### Where each piece appears

| Place (how to reach it) | Bidder names | Offered prices | Winner | Awarded price | Notes |
|---|---|---|---|---|---|
| Tab **نتائج فتح العروض** on the detail page<br>`POST /ep/invt/openRsultGoods.do` (same body as the other tabs: `tendNo, tendSeq, frameworkAgreementSeq, tendTypeCd1, searchConditions, isFrameworkAgreementYn=N, _csrf`). The same URL is used for services. | ✅ `[supplierNo] name` | ✅ `اجمالي السعر المقدم`, plus a per-item table (unit price, tax, quantity) | ❌ | ❌ | Also shows the deposit timestamp, the bid-bond amount and the eligibility check (`مؤهل لتقديم تأمين دخول`). Visible as soon as the opening is published. |
| Tab **نتائج الاحالة**<br>`POST /ep/invt/awrdRsultGoods.do` | ❌ | ❌ | ❌ | ❌ | Only the initial-award number (e.g. `2024002541-00-INIT1`, or `تخطي الاحالة المبدئية` when the initial award was skipped) and the award-decision number (e.g. `2024001778-001`). These numbers are the keys for the next two rows. |
| **Initial award** (click the INIT number)<br>page `/ep/awrd/awrdRequestCheck.do?...`, data from `GET /ep/tender/initialReferral/initialInvitationResults?tenderNumber=2024002541&tenderSequence=00&currentPageNo=1&tenderInitialNumber=2024002541-00-INIT1&company.nationalId=&frameworkAgreementSeq=` | ✅ `suplrNm`, `ncNo` | ✅ | ✅ (the rows returned *are* the initial winners) | ✅ `totlPrc`, `totlSubmPrc`, `unitPrc`, `salesTax`, `comparTotlPrc` | **The page itself shows "التقييم غير مكتمل" with 0 results**, because its own request sends `frameworkAgreementSeq=,` (with a trailing comma), which returns `total: 0`. The same GET **without the comma** returns the rows as JSON, running as `ROLE_ANONYMOUS`. They include `tradeNm` (the offered product, e.g. `FortiGate-200F`), `manufctNm`, `awrdReson` (code) and the bidder's remarks. |
| **Final award decision** (click the decision number)<br>`POST /ep/evaw/selectDetailAwardDecsn.do?awrdDcsionNo=2024001778&awrdDcsionSeq=001&tendCategCd=EP1311&dtlTendCategCd=EP1311&tendTypeCd1=EP0011&dtlTendMthodCd=EP0021&tendMthodCd=EP0021`, sent as multipart with the shell page's `frm_detail` fields (`_csrf, screenType, peTypeCd, searchConditions, tendNo, tendSeq, tendMthodCd, frameworkAgreementSeq, cache`) | ✅ | – | ✅ `رقم المناقص` + `اسم المناقص`, also address, phone and fax | ✅ `القيمة الكلية` per awarded item, with unit price, tax, quantity, `سبب الإحالة`, manufacturer, country of origin and product name | The data is in the server HTML, under the "معلومات المواد" sub-tab. There is one block per awarded supplier and item. The publication date is `تاريخ نشر قرار الاحالة`. A plain GET of the same URL returns **HTTP 500** ("القيمة المفتاحية مفقودة"). It must be the form POST. |

There is no award amount in the list or in the Excel export. The export only has `تاريخ نشر قرار الإحالة`.

### The five tenders

All were found with `searchTendStatusCd=Final_Awarded` plus a keyword in the title.

| Tender | Title / buyer | Bidders at opening (total offered, JOD) | Winner(s) in the final decision | Awarded (JOD) | Decision no. / published |
|---|---|---|---|---|---|
| **2024002541-00** | جدار ناري. GPD for the Ministry of Industry, Trade and Supply [160100000]. Open tender (المناقصة العامة) | اسناد لتكنولوجيا المعلومات (برو تكنولوجي) 204,823.520 · البحرينية الأردنية للتقنية والاتصالات 28,853.050 · المخضرمين لتكنولوجيا المعلومات 191,328.080 | **Split award:** [200022403] ش البحرينيه الاردنية للتقنيه والاتصالات/ش المجموعه الاولى, and [200123160] شركة المخضرمين لتكنولوجيا المعلومات | 28,853.050 (FortiGate-200F, "أرخص المطابق") + 191,328.080 ("Palo Alto & Fortinet") | 2024001778-001 · 16/02/2025 |
| **1202000360-02** | شراء جهاز جدار ناري بجميع الرخص لمدة ثلاث سنوات من نوع Fortinet fg-1101e-bdl-950-36. GPD for the Department of Lands and Survey [150400000]. Limited tender (الاستدراج). FY 2020 | اوفتك للانظمه المكتبيه والبنكيه 98,936.400 · القزحية للتكنولوجيا 98,832.000 · الخدمات السحابيه لتكنولوجيا المستقبل 81,500.000 | [200162462] الخدمات السحابيه لتكنولوجيا المستقبل | 81,500.000 (2 × 40,750, manufacturer Fortinet) | 1202000360-02-1-000 · 17/03/2025 (the opening was in January 2021) |
| **2026001768-01** | تجديد رخص اوراكل لقواعد البيانات. Department of Lands and Survey, buying for itself | المركز الدولي للتدريب والاستشارات 31,146.000 · الشركة الأهلية للكمبيوتر 31,152.610 | [200027080] المركزالدولي للتدريب والاستشارات | 31,046.000 (after a discount of 100) | 2026001506-001 · 19/07/2026 |
| **2025002805-02** | تجديد اتفاقية رخص اوراكل. GPD, services | المركز الدولي للتدريب والاستشارات 3,200.000 · الشركة الأهلية للكمبيوتر 3,422.000 | [200027080] المركزالدولي للتدريب والاستشارات | 2,400.000 in total: items 2–5 at 400 / 800 / 800 / 400. Item 1 does not appear in the decision. | 2025002926-001 · 14/05/2026 |
| **2026003937-02** | تجديد رخصة جدار ناري. Ministry of Labour [290100000]. Limited tender, initial award skipped | مايا الاولى للبرمجيات 9,700.010 (the only bidder) | [200128015] مايا الاولى للبرمجيات | 9,700.010 (SOPHOS XGS 3300 Xstream renewal, "الوحيد والمطابق") | 2026002650-001 · 28/10/2026 |

Things to watch when parsing:
- **A decision can name several suppliers.** In 2024002541-00, one firewall line was awarded to two companies, each for a different component. Read every `رقم المناقص` block, not just the first.
- **A decision can leave items out.** In 2025002805-02, 5 items were offered but only 4 appear in the decision. Don't assume the awarded total equals the offered total.
- **Award decisions can come long after the opening.** The FY 2020 Fortinet tender opened in January 2021, but its decision was published in March 2025, which may be when it was entered into the system. Use `تاريخ نشر قرار الاحالة`, not the deadline, as the award date.
- The detail tabs already show the brand and model offered: `tradeNm` / `اسم المادة` (FortiGate-200F, SOPHOS XGS 3300), `الشركة الصانعة` (Fortinet, Oracle, SOPHOS) and free-text remarks.

## 3. Can the attachments be downloaded without login, and do the specs name brands?

### Downloads

The attachments tab (`POST /ep/invt/goods/attachmentDetail.do`; services use the same URL) shows a red notice saying that viewing the documents "requires registration". **In practice the current link format downloads without any login.**

| Link format | Example | Result without login |
|---|---|---|
| `/um/attachment/<uuid>/download` (tenders from 2024 onward in this sample) | `/um/attachment/587fbdb2-dc30-41fd-a6be-c4d0f3a876b2/download` | **HTTP 200 `application/pdf`**, with **no cookies at all** (a fresh `requests.get`, no session and no CSRF). 13 of 13 files downloaded. |
| `/ep/comn/fileDown.do?unikey=<key>&token=` (older; the FY 2020 tender) | `/ep/comn/fileDown.do?unikey=EP0954202101061431369862340_1&token=` | **Not downloadable.** It returns an HTML page with `alertCall("token is invalid")`, both with and without a session. The tab's HTML supplies an empty `token`, and the page's token-setting code is commented out. Whether a logged-in user gets a token was not checked. |

### Brand names in the specs

| Tender | Spec file | Brands named | How they're specified |
|---|---|---|---|
| 2024002541-00 | `الشروط الخاصة` "صناعة وتجارة.pdf" (10 pages) | **Fortinet** (FortiCare, FCSS training), **Palo Alto** (PA-3420, `PAN-PA-3420`, `PAN-SVC-BK…`) | Brand required with exact part numbers: "The firewalls must be from Fortinet…" and "The firewalls must be from PaloAlto, with the following part number…". No "or equivalent" wording was found. |
| 1202000360-02 | `Conditions.pdf` could not be downloaded (see above) | **Fortinet** in the tender **title** itself: "من نوع Fortinet fg-1101e-bdl-950-36" | Brand and model in the title. The winner's manufacturer is Fortinet. |
| 2026001768-01 | "الشروط الخاصة بالعطاء 1.pdf" | **Oracle**: Advanced Security, Database Enterprise Edition, Diagnostics Pack, RAC, Tuning Pack, with CSI# and quantities | A renewal of named Oracle licences on an existing support contract (CSI). Naturally brand-locked. |
| 2025002805-02 | `المواصفات الفنية` "…أوراكل.pdf" | **Oracle** (Database SE / SE2 / 11g, WebLogic 11g, Oracle Enterprise Linux), **Red Hat** | A technical-support agreement for named Oracle and Red Hat installations, listed by product and version. |
| 2026003937-02 | `المواصفات الفنية` "مواصفات.pdf" (2 pages) | **Sophos** (XGS 3300, Xstream Protection bundle, SKU `X33010VQHQCWTD1`, Sophos Central) | Renewal of a named Sophos SKU. |

**Summary:** in all five, the specs (or the title) name the brand, and usually the exact SKU or part number. Renewals are brand-locked by nature, and the 2024 firewall purchase also required specific brands and part numbers. The other PDFs (general conditions, terms of reference, guarantee forms, code of conduct) contain no brand names. Two terms-of-reference files ("الشروط المرجعية.pdf") are scanned images with no text layer, so they would need OCR.

## Scripts written for this task

Copied into `joneps_scripts/`. They reuse `jn.py` and `detail.py`. Each takes the scripts folder as its first argument, then the output folder(s). The downloaded PDFs were left in a temporary folder, not in the project.

- `harvest_fy.py`: lists tenders per fiscal year 2018–2023, maps sub-types by running searches per fiscal year and sub-type, and fetches each detail tab (4 threads). Its output feeds the unchanged `build_csv.py`.
- `awards.py`, `decs2.py`, `init2.py`: fetch the opening-results, award-results and attachment tabs, POST the award decisions, call the initial-award JSON, and test downloads without cookies.
- `brands.py`: extracts the winners and runs `pdftotext` with a brand regex over the downloaded PDFs.
