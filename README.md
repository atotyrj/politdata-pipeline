# PolitData Pipeline

[![CI](https://github.com/atotyrj/politdata-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/atotyrj/politdata-pipeline/actions/workflows/ci.yml)

Щотижневе завантаження, нормалізація та публікація даних звітності політичних партій з реєстру НАЗК PolitData у вигляді 17 таблиць Excel.

## Завантажити актуальні таблиці Excel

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

## Як це працює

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

## Ручні перевизначення вибору звіту

За замовчуванням для кожної організації й періоду аналізується єдиний
підписаний звіт (або останній із кількох підписаних). Обґрунтовані винятки
записуються в [`src/politdata/config/analysis_overrides.json`](src/politdata/config/analysis_overrides.json)
і проходять звичайний перегляд змін у Git. Якщо перевизначений звіт зник із
джерела, використовується офіційний вибір, а QA-звіт показує попередження.

## Локальний запуск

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

## Структура коду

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
