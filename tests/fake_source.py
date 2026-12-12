"""In-memory stand-in for the PolitData API used by ingest/build tests."""

from __future__ import annotations

import copy

import pyarrow as pa

from politdata.schema_contracts import load_normalized_schemas


def _source_row(schema):
    row = {}
    for field in schema:
        if not field.name.startswith("source__"):
            continue
        name = field.name.removeprefix("source__")
        if pa.types.is_integer(field.type):
            value = 1
        elif pa.types.is_floating(field.type):
            value = 1.0
        elif pa.types.is_null(field.type):
            value = None
        else:
            value = "2025-01-01" if "date" in name or name == "created_at" else f"fixture-{name}"
        row[name] = value
    return row


def _payment(report_id, index, amount="100.00"):
    return {
        "id": f"{report_id}-payment-{index}",
        "party_id": "party-1",
        "report_status": 1,
        "payer_name": "ІВАНЕНКО ІВАН",
        "payer_code": "1234567890",
        "payer_type": "Фізична особа",
        "payer_account_iban": "UA263223130000026004000045109",
        "payment_amount": amount,
        "payment_currency": "UAH",
        "payment_operation_date": "2025-02-01",
        "payment_type": "Фінансування статутної діяльності",
        "payment_purpose": "оплата оренди приміщення",
        "receiver_name": "ПОЛІТИЧНА ПАРТІЯ ТЕСТ",
        "receiver_code": "12345678",
        "receiver_type": "Юридична особа",
        "receiver_account_iban": "UA263223130000026004000045109",
    }


def report_detail(report_id, year, quarter, *, payments=1):
    schemas = load_normalized_schemas()
    rows = [_payment(report_id, index) for index in range(payments)]
    return {
        "code": 0,
        "results": {
            "id": report_id,
            "year": year,
            "quarter": quarter,
            "schema_version": 1,
            "report_type": "quarter",
            "signed_date": f"{year}-04-01",
            "payment_info": {
                "incoming": {
                    "monetary_contributions": rows,
                    "other_contributions": copy.deepcopy(rows),
                    "state_funding": copy.deepcopy(rows),
                    "other_incomes": copy.deepcopy(rows),
                },
                "outgoing": {
                    "budget_expenses": copy.deepcopy(rows),
                    "outgoing_expenses": copy.deepcopy(rows),
                    "return_expenses": copy.deepcopy(rows),
                    "transfer_expenses": copy.deepcopy(rows),
                },
            },
            "properties": {
                "moneys": [{
                    "id": f"{report_id}-money",
                    "party_id": "party-1",
                    "report_status": 1,
                    "account_type": "Поточний рахунок",
                    "account_number": "UA263223130000026004000045109",
                    "account_holder": "ПОЛІТИЧНА ПАРТІЯ ТЕСТ",
                    "begin_period_balance": "0.00",
                    "end_period_balance": "100.00",
                    "report_period_income": "100.00",
                    "report_period_used_funds": "0.00",
                    "created_at": f"{year}-04-01",
                }],
                "property_object": [_source_row(schemas["properties/realty"])],
                "property_transport": [_source_row(schemas["properties/transport"])],
                "property_movable": [_source_row(schemas["properties/movable"])],
                "property_intangible_asset": [_source_row(schemas["properties/intangible"])],
                "property_paper": [],
            },
            "obligations": [_source_row(schemas["obligations/obligations"])],
            "head_info": _source_row(schemas["report_state/head_info"]),
            "organizations": [_source_row(schemas["report_state/organizations"])],
            "regional_offices": [_source_row(schemas["report_state/regional_offices"])],
            "employees_by_civil_contract": "1",
            "employees_by_employment_contract": "2",
        },
    }


class FakeSource:
    """Two organizations (a party and its office), one report each by default."""

    def __init__(self):
        self.parties_payload = [{
            "id": "party-1", "code": "12345678",
            "name": "ПОЛІТИЧНА ПАРТІЯ ТЕСТ", "is_active": True,
            "created_at": "2025-01-01", "updated_at": "2025-01-02",
            "regional_offices": [
                {"id": "office-1", "code": "87654321", "name": "ОБЛАСНА ОРГАНІЗАЦІЯ", "is_active": True},
            ],
        }]
        self.reports = {
            "party-1": [self._list_entry("report-1", "party-1", 2025, 1)],
            "office-1": [self._list_entry("report-2", "office-1", 2025, 1)],
        }
        self.details = {
            "report-1": report_detail("report-1", 2025, 1),
            "report-2": report_detail("report-2", 2025, 1),
        }
        self.calls = {"parties": 0, "card": [], "list": [], "detail": []}
        self.fail_details: set[str] = set()

    @staticmethod
    def _list_entry(report_id, organization_id, year, quarter, signed="2025-04-01"):
        return {
            "id": report_id, "party_id": organization_id,
            "is_party_office": organization_id != "party-1", "schema_version": 1,
            "report_type": "quarter", "year": year, "quarter": quarter,
            "signed_date": signed, "created_date": signed,
        }

    def add_report(self, report_id, organization_id, year, quarter, *, payments=1):
        self.reports[organization_id].append(self._list_entry(report_id, organization_id, year, quarter))
        self.details[report_id] = report_detail(report_id, year, quarter, payments=payments)

    # -- Source interface ----------------------------------------------------

    def parties(self):
        self.calls["parties"] += 1
        return copy.deepcopy(self.parties_payload)

    def organization_card(self, organization_id):
        self.calls["card"].append(organization_id)
        is_party = organization_id == "party-1"
        return {"results": {
            "id": organization_id,
            "parent": [] if is_party else [{"id": "party-1"}],
            "code": "12345678" if is_party else "87654321",
            "name": "ПОЛІТИЧНА ПАРТІЯ ТЕСТ" if is_party else "ОБЛАСНА ОРГАНІЗАЦІЯ",
            "is_active": True,
            "created_at": "2025-01-01", "updated_at": "2025-01-02",
            "head_info": {
                "head_last_name": "Іваненко", "head_first_name": "Іван",
                "head_middle_name": "Іванович",
            },
            "register_address": {"country": "Україна", "region": "м. Київ"},
        }}

    def report_list(self, organization_id):
        self.calls["list"].append(organization_id)
        reports = copy.deepcopy(self.reports.get(organization_id, []))
        return {"organization_id": organization_id, "reports": reports, "fetch_metadata": {}}

    def report_detail(self, report_id):
        self.calls["detail"].append(report_id)
        if report_id in self.fail_details:
            raise ConnectionError(f"simulated failure for {report_id}")
        return copy.deepcopy(self.details[report_id])
