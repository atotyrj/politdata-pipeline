# PolitData Pipeline

[![CI](https://github.com/atotyrj/politdata-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/atotyrj/politdata-pipeline/actions/workflows/ci.yml)

**Мова / Language:** [Українська](#українська) · [English](#english)

## Українська

Щотижневе завантаження, нормалізація та публікація даних звітності політичних партій з реєстру НАЗК PolitData у вигляді 17 таблиць Excel.

### Завантажити актуальні таблиці Excel

Посилання нижче завжди ведуть на відповідний файл у
[`Latest Release`](https://github.com/atotyrj/politdata-pipeline/releases/latest).
Після успішного щотижневого оновлення вони автоматично відкриватимуть нову
версію файлу без ручної зміни README.

| Файл | Вміст |
|---|---|
| [01_party_information.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/01_party_information.xlsx) | Відомості про партію або осередок за кожним відібраним звітом: адреса, керівник, сайт і працівники. |
| [02_properties__intangible.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/02_properties__intangible.xlsx) | Нематеріальні активи та інше майно партій і осередків. |
| [03_properties__movable.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/03_properties__movable.xlsx) | Рухоме майно, крім транспортних засобів. |
| [04_properties__property_moneys.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/04_properties__property_moneys.xlsx) | Грошові активи, залишки та рух коштів, відображені у майновій частині звітів. |
| [05_properties__realty.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/05_properties__realty.xlsx) | Об'єкти нерухомості партій і осередків. |
| [06_properties__paper.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/06_properties__paper.xlsx) | Цінні папери, зазначені у відібраних звітах. |
| [07_properties__transport.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/07_properties__transport.xlsx) | Транспортні засоби партій і осередків. |
| [08_payments__other_contributions.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/08_payments__other_contributions.xlsx) | Негрошові внески майном, роботами або послугами. |
| [09_payments__monetary_contributions.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/09_payments__monetary_contributions.xlsx) | Приватні грошові внески фізичних та юридичних осіб. |
| [10_payments__state_funding.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/10_payments__state_funding.xlsx) | Надходження коштів державного фінансування. |
| [11_payments__other_incomes.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/11_payments__other_incomes.xlsx) | Інші надходження та внутрішньопартійні перерахування, які не є приватними внесками або державним фінансуванням. |
| [12_payments__budget_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/12_payments__budget_expenses.xlsx) | Витрати коштів державного фінансування. |
| [13_payments__outgoing_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/13_payments__outgoing_expenses.xlsx) | Інші вихідні платежі та витрати приватних коштів, включно з аналітично перекласифікованими операціями. |
| [14_payments__return_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/14_payments__return_expenses.xlsx) | Повернення помилкових або інших надходжень. |
| [15_payments__transfer_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/15_payments__transfer_expenses.xlsx) | Перекази коштів між рахунками та внутрішньопартійні трансфери цього типу. |
| [16_obligations__obligations.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/16_obligations__obligations.xlsx) | Фінансові зобов'язання партій і осередків. |
| [17_organizations__reporting_history.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/17_organizations__reporting_history.xlsx) | Матриця наявності відібраних звітів за організаціями та звітними періодами. |


Попередні версії таблиць доступні в розділі
[`Releases`](https://github.com/atotyrj/politdata-pipeline/releases).

### Як це працює

Щопонеділка о 01:37 UTC (03:37 за Києвом узимку, 04:37 улітку) workflow
[`PolitData update`](.github/workflows/update.yml) виконує три кроки.

1. **Ingest.** Паралельно (6 потоків) завантажує з API НАЗК список партій,
   картки всіх ~9 900 організацій, їхні списки звітів і деталі тих звітів, які
   з'явилися або змінилися. Уже завантажені незмінні звіти повторно не
   завантажуються. Сирі відповіді API зберігаються в окремому службовому
   релізі `raw-store` (чотири файли Parquet). Прогрес зберігається кожні
   10 хвилин і навіть після збою. Якщо запуск не встиг завершити цикл, workflow
   сам запускає продовження.
2. **Build.** Щоразу повністю перераховує всі таблиці з сирих даних:
   нормалізація → довідники → збагачення → 17 файлів Excel. Жодних
   інкрементальних шарів, які можуть розійтися з даними.
3. **QA і публікація.** Реліз публікується тільки тоді, коли:
   - кожен відібраний звіт потрапив у таблиці, і на шляху «сирі дані →
     нормалізовані таблиці → Excel» не загубився жоден рядок;
   - порівняно з попереднім опублікованим релізом кількість рядків, звітів,
     організацій і суми платежів у жодному файлі не впала більш ніж на 2 %.

   Додатково, без блокування публікації, у QA-звіт і підсумок запуску
   потрапляють попередження:
   - **незалежний вибірковий аудит**: 200 випадкових організацій заново
     завантажуються з API окремим мінімальним кодом, і кількість рядків
     кожного звіту звіряється з таблицями Excel;
   - **фінансова узгодженість**: залишок на кінець кварталу проти залишку на
     початок наступного, рівняння руху коштів по рахунку, суми платежів проти
     надходжень і витрат рахунків. Попередження з'являється, коли частка
     розривів зростає більш ніж на 2 відсоткові пункти;
   - **розбіжності джерела**: організації, для яких API заявляє більше звітів,
     ніж повертає, і періоди лише з непідписаними звітами.

   Якщо зменшення даних справжнє (наприклад, НАЗК видалив звіти), його можна
   опублікувати вручну: запустіть workflow з полем `allow_drop` і вкажіть
   причину. Вона потрапить в опис релізу.

Щодня окремий workflow [`Data freshness check`](.github/workflows/freshness.yml) перевіряє, що останній реліз даних не старший за 8 днів, і падає (з повідомленням від GitHub), якщо оновлення не відбулося.

Зберігаються останні 8 релізів даних. Релізи попереднього пайплайна (`politdata-data-*`) видаляються автоматично після першої успішної публікації нового релізу.

### Ручні перевизначення вибору звіту

За замовчуванням для кожної організації й періоду аналізується єдиний
підписаний звіт (або останній із кількох підписаних). Обґрунтовані винятки
записуються в [`src/politdata/config/analysis_overrides.json`](src/politdata/config/analysis_overrides.json)
і проходять звичайний перегляд змін у Git. Якщо перевизначений звіт зник із
джерела, використовується офіційний вибір, а QA-звіт показує попередження.

### Локальний запуск

```bash
python -m pip install -e ".[test]"
python -m pytest -q

politdata ingest --store data/raw-store          # завантаження (можна переривати)
politdata build  --store data/raw-store --workdir data/work
politdata audit  --workdir data/work --sample 200
politdata gate   --workdir data/work --previous path/to/build_summary.json
```

`restore-raw`, `save-raw` і `publish` працюють із GitHub Releases і читають токен
лише зі змінної `GITHUB_TOKEN`.

### Структура коду

| Модуль | Призначення |
|---|---|
| `source.py` | HTTP-клієнт API НАЗК: повтори, пагінація, свій `Session` на потік |
| `rawstore.py` | Сховище сирих відповідей (Parquet) і стан циклу завантаження |
| `ingest.py` | Відновлюваний паралельний цикл завантаження з бюджетом часу |
| `selection.py`, `report_selection.py`, `reports.py`, `discovery.py` | Які звіти аналізуються |
| `build.py` | Повний перерахунок: сирі дані → 17 Excel + `build_summary.json` |
| `normalization/`, `enrichment/`, `reference.py`, `pipeline.py`, `qa.py` | Доменна логіка нормалізації та збагачення |
| `analytical_excel.py`, `expense_classification.py` | Формат таблиць Excel і класифікація витрат |
| `qa_gate.py` | Запобіжник публікації |
| `audit.py`, `finance_checks.py` | Незалежний вибірковий аудит і фінансові перевірки |
| `github.py`, `cli.py` | GitHub Releases і команди `politdata …` |

---

## English

Weekly download, normalization and publication of political party financial reports from the NACP PolitData registry (Ukraine's National Agency on Corruption Prevention) as 17 Excel tables.

### Download the current Excel tables

The links below always point to the corresponding file in the
[`Latest Release`](https://github.com/atotyrj/politdata-pipeline/releases/latest).
After each successful weekly update they automatically open the new version
of the file, with no manual change to this README.

| File | Contents |
|---|---|
| [01_party_information.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/01_party_information.xlsx) | Details of the party or local branch for each selected report: address, head, website and staff. |
| [02_properties__intangible.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/02_properties__intangible.xlsx) | Intangible assets and other property of parties and local branches. |
| [03_properties__movable.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/03_properties__movable.xlsx) | Movable property other than vehicles. |
| [04_properties__property_moneys.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/04_properties__property_moneys.xlsx) | Monetary assets, balances and cash flows reported in the property section of the reports. |
| [05_properties__realty.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/05_properties__realty.xlsx) | Real estate of parties and local branches. |
| [06_properties__paper.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/06_properties__paper.xlsx) | Securities listed in the selected reports. |
| [07_properties__transport.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/07_properties__transport.xlsx) | Vehicles of parties and local branches. |
| [08_payments__other_contributions.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/08_payments__other_contributions.xlsx) | Non-monetary contributions in property, work or services. |
| [09_payments__monetary_contributions.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/09_payments__monetary_contributions.xlsx) | Private monetary contributions from individuals and legal entities. |
| [10_payments__state_funding.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/10_payments__state_funding.xlsx) | Receipts of state funding. |
| [11_payments__other_incomes.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/11_payments__other_incomes.xlsx) | Other receipts and intra-party transfers that are neither private contributions nor state funding. |
| [12_payments__budget_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/12_payments__budget_expenses.xlsx) | Spending of state funding. |
| [13_payments__outgoing_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/13_payments__outgoing_expenses.xlsx) | Other outgoing payments and spending of private funds, including analytically reclassified transactions. |
| [14_payments__return_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/14_payments__return_expenses.xlsx) | Refunds of erroneous or other receipts. |
| [15_payments__transfer_expenses.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/15_payments__transfer_expenses.xlsx) | Transfers between accounts and intra-party transfers of this type. |
| [16_obligations__obligations.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/16_obligations__obligations.xlsx) | Financial obligations of parties and local branches. |
| [17_organizations__reporting_history.xlsx](https://github.com/atotyrj/politdata-pipeline/releases/latest/download/17_organizations__reporting_history.xlsx) | Matrix of selected reports by organization and reporting period. |


Earlier versions of the tables are available under
[`Releases`](https://github.com/atotyrj/politdata-pipeline/releases).

### How it works

Every Monday at 01:37 UTC (03:37 Kyiv time in winter, 04:37 in summer) the
[`PolitData update`](.github/workflows/update.yml) workflow runs three steps.

1. **Ingest.** Downloads from the NACP API, in parallel (6 threads), the list
   of parties, the cards of all ~9,900 organizations, their report lists and
   the details of the reports that are new or have changed. Reports already
   downloaded and unchanged are not downloaded again. The raw API responses
   are kept in a separate internal release, `raw-store` (four Parquet files).
   Progress is saved every 10 minutes and also after a failure. If a run does
   not finish the cycle, the workflow starts a continuation by itself.
2. **Build.** Recomputes every table from the raw data each time:
   normalization → reference data → enrichment → 17 Excel files. No
   incremental layers that could drift away from the data.
3. **QA and publication.** A release is published only when:
   - every selected report has reached the tables, and not a single row was
     lost on the way "raw data → normalized tables → Excel";
   - compared with the previously published release, the number of rows,
     reports, organizations and the payment totals have not fallen by more
     than 2 % in any file.

   In addition, without blocking publication, the QA report and the run
   summary include warnings from:
   - an **independent sample audit**: 200 random organizations are downloaded
     again from the API by separate minimal code, and the row count of every
     report is checked against the Excel tables;
   - **financial consistency checks**: the closing balance of a quarter
     against the opening balance of the next one, the cash-flow equation of
     each account, and payment totals against account receipts and spending.
     A warning appears when the share of breaks rises by more than
     2 percentage points;
   - **source discrepancies**: organizations for which the API declares more
     reports than it returns, and periods with only unsigned reports.

   If a drop in the data is genuine (for example, the NACP removed reports),
   it can be published manually: run the workflow with the `allow_drop` field
   and give the reason. It goes into the release description.

Every day a separate workflow, [`Data freshness check`](.github/workflows/freshness.yml), checks that the latest data release is at most 8 days old, and fails (with a notification from GitHub) if an update did not happen.

The 8 most recent data releases are kept. Releases of the previous pipeline (`politdata-data-*`) are deleted automatically after the first successful publication of a new release.

### Manual overrides of report selection

By default, for each organization and period the single signed report (or
the latest of several signed ones) is analysed. Justified exceptions are
recorded in [`src/politdata/config/analysis_overrides.json`](src/politdata/config/analysis_overrides.json)
and go through the usual review of changes in Git. If an overridden report
disappears from the source, the official selection is used and the QA report
shows a warning.

### Running locally

```bash
python -m pip install -e ".[test]"
python -m pytest -q

politdata ingest --store data/raw-store          # download (can be interrupted)
politdata build  --store data/raw-store --workdir data/work
politdata audit  --workdir data/work --sample 200
politdata gate   --workdir data/work --previous path/to/build_summary.json
```

`restore-raw`, `save-raw` and `publish` work with GitHub Releases and read the
token only from the `GITHUB_TOKEN` variable.

### Code layout

| Module | Purpose |
|---|---|
| `source.py` | HTTP client for the NACP API: retries, pagination, one `Session` per thread |
| `rawstore.py` | Store of raw responses (Parquet) and the state of the download cycle |
| `ingest.py` | Resumable parallel download cycle with a time budget |
| `selection.py`, `report_selection.py`, `reports.py`, `discovery.py` | Which reports are analysed |
| `build.py` | Full recomputation: raw data → 17 Excel files + `build_summary.json` |
| `normalization/`, `enrichment/`, `reference.py`, `pipeline.py`, `qa.py` | Domain logic of normalization and enrichment |
| `analytical_excel.py`, `expense_classification.py` | Excel table layout and expense classification |
| `qa_gate.py` | Publication gate |
| `audit.py`, `finance_checks.py` | Independent sample audit and financial checks |
| `github.py`, `cli.py` | GitHub Releases and the `politdata …` commands |
